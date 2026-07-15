from __future__ import annotations

import dataclasses
import glob
import os
import pathlib
import re
import subprocess
import tempfile
import time
from typing import Any

from .mi import GdbError, resolve_executable


ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINES_ROOT = ROOT / "engines"
GHIDRA_SCRIPT_DIR = ROOT / "scripts" / "ghidra"
GHIDRA_SCRIPT_NAME = "GdbReaderDecompile.java"
GHIDRA_BEGIN = "GDB_READER_DECOMPILE_BEGIN"
GHIDRA_END = "GDB_READER_DECOMPILE_END"
GHIDRA_ERROR = "GDB_READER_DECOMPILE_ERROR:"


@dataclasses.dataclass(slots=True)
class DecompilerTool:
    tool: str
    executable: str
    command: str
    label: str


def external_decompile(
    executable: str,
    address: str = "",
    name: str = "",
    tool: str = "auto",
    tool_path: str = "",
    timeout: int = 90,
) -> dict[str, Any]:
    binary = _normalize_binary_path(executable)
    target = _normalize_target(address, name)
    timeout = max(5, min(int(timeout), 600))
    requested = _normalize_tool(tool)
    errors: list[str] = []

    for candidate in _candidate_tools(requested):
        try:
            resolved = _resolve_tool(candidate, tool_path)
            return _run_tool(resolved, binary, target, name, timeout)
        except GdbError as exc:
            errors.append(f"{candidate}: {exc}")

    message = "；".join(errors) if errors else f"unsupported decompiler tool: {tool}"
    raise GdbError(f"外部反编译失败: {message}")


def decompiler_status(tool: str = "auto", tool_path: str = "") -> dict[str, Any]:
    requested = _normalize_tool(tool)
    tools = []
    selected = None
    for candidate in _candidate_tools(requested):
        try:
            resolved = _resolve_tool(candidate, tool_path)
            item = dataclasses.asdict(resolved)
            item["available"] = True
            if selected is None:
                selected = item
        except GdbError as exc:
            item = {
                "tool": candidate,
                "executable": "",
                "command": _tool_command(candidate),
                "label": _tool_label(candidate),
                "available": False,
                "error": str(exc),
            }
        tools.append(item)
    return {
        "requested_tool": requested,
        "requested_path": tool_path,
        "engine_root": str(ENGINES_ROOT),
        "selected": selected,
        "tools": tools,
    }


def _run_tool(tool: DecompilerTool, binary: str, target: str, name: str, timeout: int) -> dict[str, Any]:
    started = time.monotonic()
    if tool.tool == "ghidra":
        result = _run_ghidra(tool.executable, binary, target, name, timeout)
    elif tool.tool in {"r2ghidra", "r2pdc", "rizin-ghidra", "rizin-pdc"}:
        result = _run_radare_like(tool, binary, target, timeout)
    else:
        raise GdbError(f"unsupported decompiler tool: {tool.tool}")
    result["elapsed_sec"] = round(time.monotonic() - started, 3)
    return result


def _run_ghidra(headless: str, binary: str, target: str, name: str, timeout: int) -> dict[str, Any]:
    if not GHIDRA_SCRIPT_DIR.is_dir():
        raise GdbError(f"找不到 Ghidra 脚本目录: {GHIDRA_SCRIPT_DIR}")

    with tempfile.TemporaryDirectory(prefix="gdb-reader-ghidra-") as tmp:
        project_dir = pathlib.Path(tmp) / "project"
        project_dir.mkdir(parents=True, exist_ok=True)
        project_name = "gdb_reader"
        args = [
            headless,
            str(project_dir),
            project_name,
            "-import",
            binary,
            "-scriptPath",
            str(GHIDRA_SCRIPT_DIR),
            "-postScript",
            GHIDRA_SCRIPT_NAME,
            target,
            name or "",
            "-deleteProject",
        ]
        completed = _run_process(args, timeout=timeout, cwd=tmp)
    output = (completed.stdout or "") + ("\n" + completed.stderr if completed.stderr else "")
    if completed.returncode != 0:
        raise GdbError(f"Ghidra 返回 {completed.returncode}: {_tail(output)}")
    pseudo_c = _extract_ghidra_c(output)
    return {
        "tool": "ghidra",
        "tool_path": headless,
        "source": "external-ghidra",
        "command": _display_command(args),
        "pseudo_c": pseudo_c,
        "raw_output": output,
    }


def _run_radare_like(tool: DecompilerTool, binary: str, target: str, timeout: int) -> dict[str, Any]:
    decompile_command = tool.command
    args = [
        tool.executable,
        "-q",
        "-2",
        "-e",
        "scr.color=false",
        "-A",
        "-c",
        f"s {target}",
        "-c",
        decompile_command,
        binary,
    ]
    completed = _run_process(args, timeout=timeout)
    output = _strip_ansi((completed.stdout or "") + ("\n" + completed.stderr if completed.stderr else ""))
    if completed.returncode != 0:
        raise GdbError(f"{tool.label} 返回 {completed.returncode}: {_tail(output)}")
    if not output.strip():
        raise GdbError(f"{tool.label} 没有输出")
    lowered = output.lower()
    if "unknown command" in lowered or "invalid command" in lowered or "command not found" in lowered:
        raise GdbError(f"{tool.label} 命令不可用: {_tail(output)}")
    return {
        "tool": tool.tool,
        "tool_path": tool.executable,
        "source": f"external-{tool.tool}",
        "command": _display_command(args),
        "pseudo_c": output.strip(),
        "raw_output": output,
    }


def _run_process(args: list[str], timeout: int, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    run_args = list(args)
    if os.name == "nt" and pathlib.Path(run_args[0]).suffix.lower() in {".bat", ".cmd"}:
        run_args = [os.environ.get("ComSpec", "cmd.exe"), "/c", *run_args]
    try:
        return subprocess.run(
            run_args,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + ("\n" + exc.stderr if exc.stderr else "")
        raise GdbError(f"外部反编译超时 {timeout}s: {_tail(str(output))}") from exc
    except OSError as exc:
        raise GdbError(str(exc)) from exc


def _extract_ghidra_c(output: str) -> str:
    error_match = re.search(rf"^{re.escape(GHIDRA_ERROR)}\s*(.+)$", output, flags=re.MULTILINE)
    if error_match:
        raise GdbError(error_match.group(1).strip())
    start = output.find(GHIDRA_BEGIN)
    end = output.find(GHIDRA_END, start + len(GHIDRA_BEGIN))
    if start < 0 or end < 0:
        raise GdbError(f"Ghidra 输出中没有反编译标记: {_tail(output)}")
    text = output[start + len(GHIDRA_BEGIN) : end].strip()
    if not text:
        raise GdbError("Ghidra 反编译输出为空")
    return text


def _resolve_tool(tool: str, tool_path: str = "") -> DecompilerTool:
    command = _tool_command(tool)
    label = _tool_label(tool)
    if tool == "ghidra":
        executable = _find_executable(tool, tool_path, _ghidra_script_names(), _ghidra_candidates())
    elif tool in {"r2ghidra", "r2pdc"}:
        executable = _find_executable(tool, tool_path, ["r2", "r2.exe"], _radare_candidates())
    elif tool in {"rizin-ghidra", "rizin-pdc"}:
        executable = _find_executable(tool, tool_path, ["rizin", "rizin.exe"], _rizin_candidates())
    else:
        raise GdbError(f"unsupported decompiler tool: {tool}")
    return DecompilerTool(tool=tool, executable=executable, command=command, label=label)


def _find_executable(tool: str, explicit: str, names: list[str], fixed: list[str]) -> str:
    if explicit:
        resolved = _resolve_explicit_path(tool, explicit, names)
        if resolved:
            return resolved
        raise GdbError(f"找不到外部反编译器: {explicit}")
    for path in fixed:
        if os.path.isfile(path):
            return path
    for name in names:
        resolved = resolve_executable(name)
        if resolved:
            return resolved
    raise GdbError("未安装或未配置路径")


def _resolve_explicit_path(tool: str, explicit: str, names: list[str]) -> str:
    value = os.path.expandvars(os.path.expanduser(explicit.strip().strip("\"'")))
    if not value:
        return ""
    path = pathlib.Path(value)
    if not path.is_absolute():
        path = ROOT / path
    if path.is_file():
        return str(path)
    if path.is_dir():
        candidates = [path / name for name in names]
        if tool == "ghidra":
            candidates.extend(path / "support" / name for name in _ghidra_script_names())
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    resolved = resolve_executable(value)
    return resolved or ""


def _normalize_binary_path(executable: str) -> str:
    value = os.path.expandvars(os.path.expanduser((executable or "").strip().strip("\"'")))
    if not value:
        raise GdbError("外部反编译需要连接配置中的本机 ELF/符号文件路径")
    if not os.path.isfile(value):
        raise GdbError(f"找不到 ELF/符号文件: {value}")
    return value


def _normalize_target(address: str, name: str) -> str:
    target = (address or name or "").strip()
    if not target:
        raise GdbError("function address or name is required")
    if any(ch.isspace() for ch in target):
        raise GdbError(f"decompile target must not contain whitespace: {target}")
    return target


def _normalize_tool(tool: str) -> str:
    value = (tool or "auto").strip().lower().replace("_", "-")
    aliases = {
        "ghidra-headless": "ghidra",
        "radare2-ghidra": "r2ghidra",
        "radare2-pdc": "r2pdc",
        "r2-ghidra": "r2ghidra",
        "r2-pdc": "r2pdc",
        "rizin-ghidra": "rizin-ghidra",
        "rizin-pdc": "rizin-pdc",
        "heuristic": "internal",
        "builtin": "internal",
    }
    return aliases.get(value, value)


def _candidate_tools(tool: str) -> list[str]:
    if tool == "auto":
        return ["ghidra", "r2ghidra", "r2pdc", "rizin-ghidra", "rizin-pdc"]
    if tool == "internal":
        return []
    return [tool]


def _tool_command(tool: str) -> str:
    return {
        "ghidra": "headless-script",
        "r2ghidra": "pdg",
        "r2pdc": "pdc",
        "rizin-ghidra": "pdg",
        "rizin-pdc": "pdc",
    }.get(tool, "")


def _tool_label(tool: str) -> str:
    return {
        "ghidra": "Ghidra Headless",
        "r2ghidra": "radare2 r2ghidra",
        "r2pdc": "radare2 pdc",
        "rizin-ghidra": "rizin ghidra",
        "rizin-pdc": "rizin pdc",
    }.get(tool, tool)


def _ghidra_candidates() -> list[str]:
    script_names = _ghidra_script_names()
    local_patterns = [
        *(str(ENGINES_ROOT / "ghidra" / "support" / name) for name in script_names),
        *(str(ENGINES_ROOT / "ghidra*" / "support" / name) for name in script_names),
        *(str(ENGINES_ROOT / "*ghidra*" / "support" / name) for name in script_names),
    ]
    system_patterns = [
        r"C:\software\ghidra*\support\analyzeHeadless.bat",
        r"C:\Program Files\Ghidra*\support\analyzeHeadless.bat",
        r"C:\Program Files (x86)\Ghidra*\support\analyzeHeadless.bat",
    ]
    values = []
    for pattern in local_patterns:
        values.extend(glob.glob(pattern))
    env = os.environ.get("GHIDRA_HEADLESS") or os.environ.get("GHIDRA_INSTALL_DIR")
    if env:
        resolved = _resolve_explicit_path("ghidra", env, ["analyzeHeadless", "analyzeHeadless.bat"])
        if resolved:
            values.append(resolved)
    for pattern in system_patterns:
        values.extend(glob.glob(pattern))
    return _dedupe(values)


def _ghidra_script_names() -> list[str]:
    if os.name == "nt":
        return ["analyzeHeadless.bat", "analyzeHeadless"]
    return ["analyzeHeadless", "analyzeHeadless.bat"]


def _radare_candidates() -> list[str]:
    values = [
        ENGINES_ROOT / "radare2" / "bin" / "r2.exe",
        ENGINES_ROOT / "radare2" / "r2.exe",
        ENGINES_ROOT / "r2" / "bin" / "r2.exe",
        ENGINES_ROOT / "r2" / "r2.exe",
        ENGINES_ROOT / "radare2" / "bin" / "r2",
        ENGINES_ROOT / "radare2" / "r2",
        ENGINES_ROOT / "r2" / "bin" / "r2",
        ENGINES_ROOT / "r2" / "r2",
        r"C:\Program Files\radare2\bin\r2.exe",
        r"C:\Program Files (x86)\radare2\bin\r2.exe",
        r"C:\tools\radare2\bin\r2.exe",
    ]
    patterns = [
        str(ENGINES_ROOT / "radare*" / "bin" / "r2.exe"),
        str(ENGINES_ROOT / "radare*" / "bin" / "r2"),
        str(ENGINES_ROOT / "*r2*" / "bin" / "r2.exe"),
        str(ENGINES_ROOT / "*r2*" / "bin" / "r2"),
    ]
    for pattern in patterns:
        values.extend(pathlib.Path(path) for path in glob.glob(pattern))
    return _dedupe(path for path in values if os.path.isfile(path))


def _rizin_candidates() -> list[str]:
    values = [
        ENGINES_ROOT / "rizin" / "bin" / "rizin.exe",
        ENGINES_ROOT / "rizin" / "rizin.exe",
        ENGINES_ROOT / "rizin" / "bin" / "rizin",
        ENGINES_ROOT / "rizin" / "rizin",
        r"C:\Program Files\rizin\bin\rizin.exe",
        r"C:\Program Files (x86)\rizin\bin\rizin.exe",
        r"C:\tools\rizin\bin\rizin.exe",
    ]
    patterns = [
        str(ENGINES_ROOT / "rizin*" / "bin" / "rizin.exe"),
        str(ENGINES_ROOT / "rizin*" / "bin" / "rizin"),
    ]
    for pattern in patterns:
        values.extend(pathlib.Path(path) for path in glob.glob(pattern))
    return _dedupe(path for path in values if os.path.isfile(path))


def _dedupe(values: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = str(value).lower()
        if key and key not in seen:
            result.append(str(value))
            seen.add(key)
    return result


def _strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _tail(text: str, limit: int = 1200) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[-limit:]


def _display_command(args: list[str]) -> list[str]:
    return list(args)
