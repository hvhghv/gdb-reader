from __future__ import annotations

import dataclasses
import os
import re
import threading
from typing import Any

from .decompiler import external_decompile
from .mi import GdbError, GdbMi, quote_mi, resolve_executable


@dataclasses.dataclass(slots=True)
class SessionConfig:
    gdb_path: str = "gdb"
    executable: str = ""
    target: str = "127.0.0.1:2345"
    remote_mode: str = "remote"
    remote_executable: str = ""
    arguments: str = ""
    cwd: str = ""
    sysroot: str = ""
    solib_search_path: str = ""
    init_commands: list[str] = dataclasses.field(default_factory=list)

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> "SessionConfig":
        init_commands = value.get("init_commands", [])
        if isinstance(init_commands, str):
            init_commands = [line.strip() for line in init_commands.splitlines() if line.strip()]
        return cls(
            gdb_path=str(value.get("gdb_path") or "gdb"),
            executable=str(value.get("executable") or ""),
            target=str(value.get("target") or ""),
            remote_mode=str(value.get("remote_mode") or "remote"),
            remote_executable=str(value.get("remote_executable") or ""),
            arguments=str(value.get("arguments") or ""),
            cwd=str(value.get("cwd") or ""),
            sysroot=str(value.get("sysroot") or ""),
            solib_search_path=str(value.get("solib_search_path") or ""),
            init_commands=list(init_commands),
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


class GdbSession:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._gdb: GdbMi | None = None
        self._config: SessionConfig | None = None
        self._last_error = ""

    @property
    def active(self) -> bool:
        return self._gdb is not None and self._gdb.is_running

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self.active,
                "config": self._config.to_dict() if self._config else None,
                "last_error": self._last_error,
                "tooling": tooling_status(self._config.gdb_path if self._config else "gdb"),
            }

    def connect(self, config: SessionConfig) -> dict[str, Any]:
        with self._lock:
            self.disconnect()
            gdb = GdbMi(config.gdb_path, cwd=config.cwd or None)
            try:
                gdb.start()
                self._configure_gdb(gdb, config)
            except Exception as exc:
                gdb.close()
                self._last_error = str(exc)
                raise
            self._gdb = gdb
            self._config = config
            self._last_error = ""
            return self.status()

    def disconnect(self) -> dict[str, Any]:
        with self._lock:
            if self._gdb is not None:
                self._gdb.close()
            self._gdb = None
            return self.status()

    def control(self, action: str) -> dict[str, Any]:
        if action == "restart":
            return self.restart()
        command_map = {
            "continue": "-exec-continue",
            "interrupt": "-exec-interrupt",
            "step": "-exec-step",
            "next": "-exec-next",
            "finish": "-exec-finish",
            "stepi": "-exec-step-instruction",
            "nexti": "-exec-next-instruction",
        }
        if action not in command_map:
            raise GdbError(f"unsupported control action: {action}")
        return self._require_gdb().command(command_map[action], timeout=5, check=False)

    def restart(self) -> dict[str, Any]:
        gdb = self._require_gdb()
        config = self._config
        if config is None:
            raise GdbError("GDB session is not connected")
        if config.remote_mode != "extended-remote":
            raise GdbError(
                "重启应用需要 extended-remote。请在目标端使用 "
                "`gdbserver --multi :2345`，页面模式选择 extended-remote，"
                "并在重启配置里填写远端程序路径和参数。普通 remote 模式只能调试已由 gdbserver 启动的进程。"
            )

        setup_results: list[dict[str, Any]] = []
        if config.remote_executable:
            setup_results.append(gdb.console(f"set remote exec-file {config.remote_executable}", timeout=10, check=False))
        if config.arguments:
            setup_results.append(gdb.console(f"set args {config.arguments}", timeout=10, check=False))

        interrupt_result = gdb.command("-exec-interrupt", timeout=3, check=False)
        kill_result = gdb.console("kill", timeout=10, check=False)
        run_result = gdb.command("-exec-run", timeout=30, check=False)
        if run_result["class"] == "error":
            raise GdbError(
                _result_error(run_result)
                + "。如果目标端不是 --multi gdbserver，请用 "
                "`gdbserver --multi :2345` 重新启动目标端，并填写远端程序路径。"
            )
        return {
            "class": run_result["class"],
            "setup": setup_results,
            "interrupt": interrupt_result,
            "kill": kill_result,
            "run": run_result,
        }

    def execute(self, command: str, mode: str = "console") -> dict[str, Any]:
        gdb = self._require_gdb()
        if mode == "mi":
            return gdb.command(command, timeout=30, check=False)
        return gdb.console(command, timeout=30, check=False)

    def disassemble(self, address: str = "$pc", count: int = 32, direction: str = "forward") -> dict[str, Any]:
        count = max(1, min(int(count), 512))
        command = build_disassemble_command(address or "$pc", count, direction)
        response = self._require_gdb().console(command, timeout=15, check=False)
        lines = _split_console(response["console"])
        return {
            "address": address or "$pc",
            "count": count,
            "direction": "backward" if direction == "backward" else "forward",
            "text": response["console"],
            "lines": lines,
            "instructions": parse_disassembly_lines(lines),
            "result": response,
        }

    def decompile(
        self,
        address: str = "",
        name: str = "",
        count: int = 256,
        tool: str = "auto",
        tool_path: str = "",
        timeout: int = 90,
    ) -> dict[str, Any]:
        target = (address or name or "").strip()
        if not target:
            raise GdbError("function address or name is required")
        if any(ch.isspace() for ch in target):
            raise GdbError(f"decompile target must not contain whitespace: {target}")

        count = max(16, min(int(count), 2048))
        gdb = self._require_gdb()
        config = self._config
        external_error = ""
        if (tool or "auto").strip().lower() not in {"internal", "heuristic", "builtin"}:
            try:
                if config is None:
                    raise GdbError("GDB session is not connected")
                external = external_decompile(
                    config.executable,
                    address,
                    name,
                    tool=tool,
                    tool_path=tool_path,
                    timeout=timeout,
                )
                return {
                    "address": address,
                    "name": name,
                    "count": count,
                    "source": external["source"],
                    "command": external["command"],
                    "lines": [],
                    "instructions": [],
                    "pseudo_c": external["pseudo_c"],
                    "decompiler": external,
                    "result": {"class": "done", "payload": {}},
                }
            except GdbError as exc:
                external_error = str(exc)

        command = f"disassemble /r {target}"
        response = gdb.console(command, timeout=30, check=False)
        source = "function"
        lines = _split_console(response["console"])
        instructions = parse_disassembly_lines(lines)
        if response["class"] == "error" or not instructions:
            command = build_disassemble_command(target, count, "forward")
            response = gdb.console(command, timeout=20, check=False)
            source = "linear"
            lines = _split_console(response["console"])
            instructions = parse_disassembly_lines(lines)

        function_name = name or _function_name_from_instructions(instructions) or target
        return {
            "address": address,
            "name": name,
            "count": count,
            "source": source,
            "command": command,
            "lines": lines,
            "instructions": instructions,
            "pseudo_c": pseudo_c_from_instructions(instructions, function_name),
            "decompiler": {
                "tool": "internal",
                "source": f"internal-{source}",
                "external_error": external_error,
            },
            "result": response,
        }

    def memory(self, address: str, count: int = 128) -> dict[str, Any]:
        if not address:
            raise GdbError("address is required")
        count = max(1, min(int(count), 65536))
        response = self._require_gdb().command(
            f"-data-read-memory-bytes {quote_mi(address)} {count}",
            timeout=15,
            check=False,
        )
        payload = response["payload"]
        memory = payload.get("memory", []) if isinstance(payload, dict) else []
        contents = ""
        if memory and isinstance(memory, list):
            first = memory[0]
            if isinstance(first, dict):
                contents = str(first.get("contents") or "")
        return {
            "address": address,
            "count": count,
            "hex": contents,
            "rows": _hex_rows(contents, address),
            "result": response,
        }

    def registers(self) -> dict[str, Any]:
        gdb = self._require_gdb()
        names_response = gdb.command("-data-list-register-names", timeout=10, check=False)
        values_response = gdb.command("-data-list-register-values x", timeout=10, check=False)
        names = names_response["payload"].get("register-names", [])
        values = values_response["payload"].get("register-values", [])
        registers = []
        if isinstance(values, list):
            for item in values:
                if not isinstance(item, dict):
                    continue
                number = int(item.get("number", -1))
                name = names[number] if isinstance(names, list) and 0 <= number < len(names) else str(number)
                registers.append(
                    {
                        "number": number,
                        "name": name,
                        "value": item.get("value", ""),
                    }
                )
        return {
            "registers": registers,
            "names_result": names_response,
            "values_result": values_response,
        }

    def symbols(self, kind: str = "functions", query: str = "", limit: int = 300) -> dict[str, Any]:
        allowed = {"functions", "variables", "types", "address"}
        if kind not in allowed:
            raise GdbError(f"unsupported symbol kind: {kind}")
        limit = max(1, min(int(limit), 5000))
        if kind == "address":
            if not query:
                raise GdbError("query is required for info address")
            command = f"info address {query}"
        else:
            command = f"info {kind}"
            if query:
                command += f" {query}"
        response = self._require_gdb().console(command, timeout=30, check=False)
        lines = _split_console(response["console"])
        symbols = parse_symbol_lines(lines)
        return {
            "kind": kind,
            "query": query,
            "lines": lines[:limit],
            "symbols": symbols[:limit],
            "truncated": len(lines) > limit,
            "result": response,
        }

    def stack(self) -> dict[str, Any]:
        response = self._require_gdb().command("-stack-list-frames", timeout=10, check=False)
        stack = response["payload"].get("stack", [])
        frames = []
        if isinstance(stack, list):
            for item in stack:
                if isinstance(item, dict) and "frame" in item:
                    frames.append(item["frame"])
                elif isinstance(item, dict):
                    frames.append(item)
        return {"frames": frames, "result": response}

    def breakpoints(self) -> dict[str, Any]:
        response = self._require_gdb().command("-break-list", timeout=10, check=False)
        table = response["payload"].get("BreakpointTable", {})
        body = table.get("body", []) if isinstance(table, dict) else []
        breakpoints = []
        if isinstance(body, list):
            for item in body:
                if isinstance(item, dict) and "bkpt" in item:
                    breakpoints.append(item["bkpt"])
                elif isinstance(item, dict):
                    breakpoints.append(item)
        return {"breakpoints": breakpoints, "result": response}

    def add_breakpoint(self, request: dict[str, Any]) -> dict[str, Any]:
        kind = str(request.get("kind") or "software")
        location = str(request.get("location") or "").strip()
        condition = str(request.get("condition") or "").strip()
        temporary = bool(request.get("temporary", False))
        if kind in {"watch-write", "watch-read", "watch-access"}:
            return self._add_watchpoint(kind, location, condition)
        if not location:
            raise GdbError("breakpoint location is required")

        args = ["-break-insert"]
        if temporary:
            args.append("-t")
        if kind == "hardware":
            args.append("-h")
        elif kind not in {"software", "conditional"}:
            raise GdbError(f"unsupported breakpoint kind: {kind}")
        if condition:
            args.extend(["-c", quote_mi(condition)])
        args.append(quote_mi(location))
        return self._require_gdb().command(" ".join(args), timeout=10, check=False)

    def delete_breakpoint(self, number: str) -> dict[str, Any]:
        return self._require_gdb().command(f"-break-delete {quote_mi(number)}", timeout=10, check=False)

    def set_breakpoint_enabled(self, number: str, enabled: bool) -> dict[str, Any]:
        command = "-break-enable" if enabled else "-break-disable"
        return self._require_gdb().command(f"{command} {quote_mi(number)}", timeout=10, check=False)

    def set_breakpoint_condition(self, number: str, condition: str) -> dict[str, Any]:
        return self._require_gdb().command(
            f"-break-condition {quote_mi(number)} {quote_mi(condition)}",
            timeout=10,
            check=False,
        )

    def events(self, limit: int = 200) -> dict[str, Any]:
        return {"records": self._require_gdb().recent_records(limit=max(1, min(int(limit), 1000)))}

    def _configure_gdb(self, gdb: GdbMi, config: SessionConfig) -> None:
        gdb.command("-gdb-set pagination off", timeout=5)
        gdb.command("-gdb-set confirm off", timeout=5)
        gdb.command("-gdb-set print pretty on", timeout=5, check=False)
        gdb.command("-gdb-set target-async on", timeout=5, check=False)
        if config.sysroot:
            gdb.command(f"-gdb-set sysroot {quote_mi(config.sysroot)}", timeout=5)
        if config.solib_search_path:
            gdb.command(f"-gdb-set solib-search-path {quote_mi(config.solib_search_path)}", timeout=5)
        if config.executable:
            if not os.path.isfile(os.path.expandvars(os.path.expanduser(config.executable))):
                raise GdbError(f"找不到 ELF/符号文件: {config.executable}")
            gdb.command(f"-file-exec-and-symbols {quote_mi(config.executable)}", timeout=10)
        if config.arguments:
            gdb.console(f"set args {config.arguments}", timeout=10, check=False)
        for command in config.init_commands:
            command = command.strip()
            if not command:
                continue
            if command.startswith("-"):
                gdb.command(command, timeout=15, check=False)
            else:
                gdb.console(command, timeout=15, check=False)
        if config.target:
            mode = "extended-remote" if config.remote_mode == "extended-remote" else "remote"
            gdb.command(build_target_select_command(mode, config.target), timeout=20)
        if config.remote_executable:
            gdb.console(f"set remote exec-file {config.remote_executable}", timeout=10, check=False)

    def _add_watchpoint(self, kind: str, expression: str, condition: str) -> dict[str, Any]:
        if not expression:
            raise GdbError("watchpoint expression is required")
        args = ["-break-watch"]
        if kind == "watch-read":
            args.append("-r")
        elif kind == "watch-access":
            args.append("-a")
        args.append(quote_mi(expression))
        response = self._require_gdb().command(" ".join(args), timeout=10, check=False)
        if condition:
            number = _breakpoint_number(response)
            if number:
                condition_response = self.set_breakpoint_condition(number, condition)
                response["condition_result"] = condition_response
        return response

    def _require_gdb(self) -> GdbMi:
        if self._gdb is None or not self._gdb.is_running:
            raise GdbError("GDB session is not connected")
        return self._gdb


def _split_console(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines() if line.rstrip()]


def _hex_rows(contents: str, address: str) -> list[dict[str, Any]]:
    data = contents.strip()
    if not data:
        return []
    try:
        base = int(address, 0)
    except ValueError:
        base = 0
    rows = []
    for offset in range(0, len(data), 32):
        chunk = data[offset : offset + 32]
        bytes_text = [chunk[i : i + 2] for i in range(0, len(chunk), 2)]
        ascii_text = "".join(chr(int(byte, 16)) if 32 <= int(byte, 16) <= 126 else "." for byte in bytes_text)
        rows.append(
            {
                "address": f"0x{base + offset // 2:016x}" if base else "",
                "bytes": bytes_text,
                "ascii": ascii_text,
            }
        )
    return rows


def _breakpoint_number(response: dict[str, Any]) -> str:
    payload = response.get("payload", {})
    if not isinstance(payload, dict):
        return ""
    bkpt = payload.get("bkpt") or payload.get("wpt") or payload.get("hw-awpt") or payload.get("hw-rwpt")
    if isinstance(bkpt, dict):
        return str(bkpt.get("number") or "")
    return ""


def _result_error(response: dict[str, Any]) -> str:
    payload = response.get("payload", {})
    if isinstance(payload, dict):
        message = payload.get("msg") or payload.get("message")
        if message:
            return str(message)
    return str(response.get("raw") or "GDB command failed")


def build_disassemble_command(address: str, count: int, direction: str = "forward") -> str:
    safe_count = max(1, min(int(count), 512))
    repeat = f"-{safe_count}" if direction == "backward" else str(safe_count)
    safe_address = (address or "$pc").strip()
    if not safe_address:
        safe_address = "$pc"
    if any(ch.isspace() for ch in safe_address):
        raise GdbError(f"disassembly address must not contain whitespace: {address}")
    return f"x/{repeat}i {safe_address}"


def parse_disassembly_lines(lines: list[str]) -> list[dict[str, Any]]:
    instructions: list[dict[str, Any]] = []
    for line in lines:
        match = re.match(r"^\s*(?:=>\s*)?(0x[0-9a-fA-F]+)(?:\s+<([^>]+)>)?:\s*(.*)$", line)
        if not match:
            continue
        instruction_text = _strip_opcode_bytes(match.group(3))
        mnemonic, operands = _parse_instruction_text(instruction_text)
        instructions.append(
            {
                "address": match.group(1),
                "symbol": match.group(2) or "",
                "instruction": instruction_text,
                "mnemonic": mnemonic,
                "operands": operands,
                "raw": line,
            }
        )
    return instructions


def pseudo_c_from_instructions(instructions: list[dict[str, Any]], function_name: str = "") -> str:
    display_name = function_name or _function_name_from_instructions(instructions) or "unknown"
    c_name = _safe_c_identifier(display_name, "subroutine")
    branch_targets = _branch_targets(instructions)
    lines = [
        "/*",
        " * 启发式伪 C：由 GDB 反汇编转换，不等同于真实源码。",
        " * 每行右侧保留原始汇编，便于核对控制流和寄存器含义。",
        " */",
        f"void {c_name}(void)",
        "{",
    ]
    if display_name and display_name != c_name:
        lines.append(f"    /* 原始符号: {display_name} */")

    last_compare: tuple[str, str] | None = None
    for instruction in instructions:
        address = str(instruction.get("address") or "")
        if address in branch_targets:
            lines.append(f"  {_label_for_address(address)}:")

        statement, next_compare = _instruction_to_pseudo(instruction, last_compare)
        if next_compare is not None:
            last_compare = next_compare
        elif _is_control_flow(str(instruction.get("mnemonic") or "")):
            last_compare = None

        asm = str(instruction.get("instruction") or instruction.get("raw") or "").strip()
        if not statement:
            lines.append(f"    /* {address}: {asm} */")
            continue
        if len(statement) <= 58:
            lines.append(f"    {statement:<58} // {address}: {asm}")
        else:
            lines.append(f"    {statement}  // {address}: {asm}")

    if not instructions:
        lines.append("    /* 无可解析的反汇编输出。 */")
    lines.append("}")
    return "\n".join(lines)


def _strip_opcode_bytes(text: str) -> str:
    parts = text.strip().split()
    if not parts:
        return ""
    index = 0
    while index < len(parts) - 1 and re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,8}", parts[index]):
        index += 1
    return " ".join(parts[index:])


def _parse_instruction_text(text: str) -> tuple[str, list[str]]:
    match = re.match(r"^([A-Za-z.][A-Za-z0-9_.]*)\s*(.*)$", text.strip())
    if not match:
        return "", []
    return match.group(1).lower(), _split_operands(match.group(2))


def _split_operands(text: str) -> list[str]:
    operands: list[str] = []
    current: list[str] = []
    depths = {"[": 0, "(": 0, "{": 0, "<": 0}
    pairs = {"]": "[", ")": "(", "}": "{", ">": "<"}
    for ch in text:
        if ch in depths:
            depths[ch] += 1
        elif ch in pairs:
            depths[pairs[ch]] = max(0, depths[pairs[ch]] - 1)
        if ch == "," and not any(depths.values()):
            operand = "".join(current).strip()
            if operand:
                operands.append(operand)
            current = []
            continue
        current.append(ch)
    operand = "".join(current).strip()
    if operand:
        operands.append(operand)
    return operands


def _instruction_to_pseudo(
    instruction: dict[str, Any],
    last_compare: tuple[str, str] | None,
) -> tuple[str, tuple[str, str] | None]:
    mnemonic = _normalize_mnemonic(str(instruction.get("mnemonic") or ""))
    operands = [str(operand) for operand in instruction.get("operands") or []]
    if not mnemonic:
        return "", None

    if mnemonic in {"nop", "hint"}:
        return "/* no-op */", None
    if mnemonic in {"ret", "retq", "eret"}:
        return "return;", None
    if mnemonic in {"svc", "swi", "syscall"}:
        return f"syscall({_operand_list(operands)});", None

    if mnemonic in {"push", "pushq", "pushl"}:
        return f"stack_push({_register_list(operands)});", None
    if mnemonic in {"pop", "popq", "popl"}:
        registers = _register_items(operands)
        if any(register.lower() in {"pc", "lr"} for register in registers):
            return "return;", None
        if len(registers) == 1:
            return f"{registers[0]} = stack_pop();", None
        return f"stack_pop_many({', '.join(registers)});", None

    if mnemonic in {"cmp", "cmpq", "cmpl", "cmpw", "cmpb"} and len(operands) >= 2:
        lhs, rhs = _compare_operands(operands)
        return f"flags = compare({lhs}, {rhs});", (lhs, rhs)
    if mnemonic == "cmn" and len(operands) >= 2:
        lhs = f"{_c_expr(operands[0])} + {_c_expr(operands[1])}"
        return f"flags = compare({lhs}, 0);", (lhs, "0")
    if mnemonic in {"tst", "test", "testq", "testl", "testw", "testb"} and len(operands) >= 2:
        lhs, rhs = _compare_operands(operands)
        value = f"({lhs} & {rhs})"
        return f"flags = test({value});", (value, "0")

    if mnemonic in {"cbz", "cbnz"} and len(operands) >= 2:
        condition = "==" if mnemonic == "cbz" else "!="
        return f"if ({_c_expr(operands[0])} {condition} 0) goto {_target_label(operands[1])};", None
    if mnemonic in {"tbz", "tbnz"} and len(operands) >= 3:
        condition = "==" if mnemonic == "tbz" else "!="
        bit = _c_expr(operands[1])
        return f"if (({_c_expr(operands[0])} & (1u << {bit})) {condition} 0) goto {_target_label(operands[2])};", None

    if _is_call_mnemonic(mnemonic):
        return _call_statement(operands), None
    if mnemonic in {"bx", "br", "jr"} and operands:
        target = _c_expr(operands[0])
        if target.lower() in {"lr", "ra"}:
            return "return;", None
        return f"goto *{target};", None
    if _is_branch_mnemonic(mnemonic):
        condition = _branch_condition(mnemonic, last_compare)
        target = _target_label(operands[-1]) if operands else "unknown_target"
        if condition:
            return f"if ({condition}) goto {target};", None
        return f"goto {target};", None

    if mnemonic in {"mov", "movs", "movw", "movt", "movq", "movl", "movb", "movz", "movk"} and len(operands) >= 2:
        dst, src = _assignment_operands(operands)
        if mnemonic == "movt":
            return f"{dst} = ({dst} & 0xffff) | ({src} << 16);", None
        return f"{dst} = {src};", None
    if mnemonic in {"mvn"} and len(operands) >= 2:
        return f"{_c_expr(operands[0])} = ~{_c_expr(operands[1])};", None
    if mnemonic in {"adr", "adrp"} and len(operands) >= 2:
        op = "&" if mnemonic == "adr" else "page_address("
        suffix = "" if mnemonic == "adr" else ")"
        return f"{_c_expr(operands[0])} = {op}{_call_or_data_name(operands[1])}{suffix};", None
    if mnemonic in {"mrs"} and len(operands) >= 2:
        return f"{_c_expr(operands[0])} = read_system_register({_c_expr(operands[1])});", None
    if mnemonic in {"msr"} and len(operands) >= 2:
        return f"write_system_register({_c_expr(operands[0])}, {_c_expr(operands[1])});", None

    if mnemonic in {"ldr", "ldrb", "ldrh", "ldrsb", "ldrsh", "ldrq", "ldrl"} and len(operands) >= 2:
        src = operands[1]
        if src.strip().startswith("="):
            return f"{_c_expr(operands[0])} = {_c_expr(src[1:])};", None
        return f"{_c_expr(operands[0])} = *({_load_type(mnemonic)} *)({_memory_expr(src)});", None
    if mnemonic in {"str", "strb", "strh", "strq", "strl"} and len(operands) >= 2:
        return f"*({_store_type(mnemonic)} *)({_memory_expr(operands[1])}) = {_c_expr(operands[0])};", None
    if mnemonic == "ldp" and len(operands) >= 3:
        return f"{_c_expr(operands[0])}, {_c_expr(operands[1])} = load_pair({_memory_expr(operands[2])});", None
    if mnemonic == "stp" and len(operands) >= 3:
        return f"store_pair({_memory_expr(operands[2])}, {_c_expr(operands[0])}, {_c_expr(operands[1])});", None

    arithmetic = {
        "add": "+",
        "adds": "+",
        "adc": "+",
        "sub": "-",
        "subs": "-",
        "sbc": "-",
        "mul": "*",
        "muls": "*",
        "and": "&",
        "ands": "&",
        "orr": "|",
        "eor": "^",
        "xor": "^",
        "lsl": "<<",
        "lsr": ">>",
        "asr": ">>",
        "addq": "+",
        "addl": "+",
        "subq": "-",
        "subl": "-",
        "andq": "&",
        "orq": "|",
        "xorq": "^",
        "shl": "<<",
        "shr": ">>",
        "sal": "<<",
        "sar": ">>",
    }
    if mnemonic in arithmetic and len(operands) >= 2:
        return _arithmetic_statement(operands, arithmetic[mnemonic]), None

    return "", None


def _normalize_mnemonic(mnemonic: str) -> str:
    value = mnemonic.strip().lower()
    if "." not in value:
        return value
    base, suffix = value.split(".", 1)
    if suffix in {"n", "w", "s"} or suffix.isdigit() or suffix in {"32", "64"}:
        return base
    return value


def _assignment_operands(operands: list[str]) -> tuple[str, str]:
    if _looks_like_att_syntax(operands):
        return _c_expr(operands[-1]), _c_expr(operands[0])
    return _c_expr(operands[0]), _c_expr(operands[1])


def _compare_operands(operands: list[str]) -> tuple[str, str]:
    if _looks_like_att_syntax(operands):
        return _c_expr(operands[1]), _c_expr(operands[0])
    return _c_expr(operands[0]), _c_expr(operands[1])


def _arithmetic_statement(operands: list[str], operator: str) -> str:
    if _looks_like_att_syntax(operands):
        dst = _c_expr(operands[-1])
        src = _c_expr(operands[0])
        return f"{dst} = {dst} {operator} {src};"
    if len(operands) >= 3:
        return f"{_c_expr(operands[0])} = {_c_expr(operands[1])} {operator} {_c_expr(operands[2])};"
    return f"{_c_expr(operands[0])} = {_c_expr(operands[0])} {operator} {_c_expr(operands[1])};"


def _looks_like_att_syntax(operands: list[str]) -> bool:
    return any("%" in operand for operand in operands)


def _is_call_mnemonic(mnemonic: str) -> bool:
    return mnemonic in {"bl", "blx", "blr", "call", "callq", "calll", "jal", "jalr", "rcall"}


def _is_branch_mnemonic(mnemonic: str) -> bool:
    return mnemonic in {
        "b",
        "bal",
        "beq",
        "bne",
        "bge",
        "blt",
        "bgt",
        "ble",
        "bhs",
        "blo",
        "bcs",
        "bcc",
        "bmi",
        "bpl",
        "bvs",
        "bvc",
        "bhi",
        "bls",
        "jmp",
        "j",
        "je",
        "jz",
        "jne",
        "jnz",
        "jg",
        "jnle",
        "jge",
        "jnl",
        "jl",
        "jnge",
        "jle",
        "jng",
        "ja",
        "jae",
        "jb",
        "jbe",
        "jo",
        "jno",
        "js",
        "jns",
    }


def _is_control_flow(mnemonic: str) -> bool:
    normalized = _normalize_mnemonic(mnemonic)
    return _is_call_mnemonic(normalized) or _is_branch_mnemonic(normalized) or normalized in {"ret", "retq", "bx", "br", "jr"}


def _branch_condition(mnemonic: str, last_compare: tuple[str, str] | None) -> str:
    conditions = {
        "beq": "==",
        "bne": "!=",
        "bge": ">=",
        "blt": "<",
        "bgt": ">",
        "ble": "<=",
        "bhs": ">=",
        "bcs": ">=",
        "blo": "<",
        "bcc": "<",
        "bhi": ">",
        "bls": "<=",
        "je": "==",
        "jz": "==",
        "jne": "!=",
        "jnz": "!=",
        "jg": ">",
        "jnle": ">",
        "jge": ">=",
        "jnl": ">=",
        "jl": "<",
        "jnge": "<",
        "jle": "<=",
        "jng": "<=",
        "ja": ">",
        "jae": ">=",
        "jb": "<",
        "jbe": "<=",
    }
    unary_conditions = {
        "bmi": "negative",
        "bpl": "positive_or_zero",
        "bvs": "overflow",
        "bvc": "no_overflow",
        "jo": "overflow",
        "jno": "no_overflow",
        "js": "negative",
        "jns": "positive_or_zero",
    }
    if mnemonic in {"b", "bal", "jmp", "j"}:
        return ""
    if mnemonic in conditions and last_compare:
        lhs, rhs = last_compare
        return f"{lhs} {conditions[mnemonic]} {rhs}"
    if mnemonic in conditions:
        return f"flags {conditions[mnemonic]} 0"
    if mnemonic in unary_conditions:
        return unary_conditions[mnemonic]
    return ""


def _call_statement(operands: list[str]) -> str:
    if not operands:
        return "call_unknown();"
    target = operands[-1]
    if _is_indirect_operand(target):
        return f"call_indirect({_c_expr(target)});"
    return f"{_safe_c_identifier(_call_or_data_name(target), 'subroutine')}();"


def _call_or_data_name(operand: str) -> str:
    angle = re.search(r"<([^>]+)>", operand)
    if angle:
        return angle.group(1).split("+", 1)[0]
    match = re.search(r"0x([0-9a-fA-F]+)", operand)
    if match:
        return f"sub_{match.group(1).lower()}"
    value = _c_expr(operand)
    return value or "unknown"


def _target_label(operand: str) -> str:
    address = _extract_target_address(operand)
    if address:
        return _label_for_address(address)
    return _safe_c_identifier(_call_or_data_name(operand), "loc")


def _extract_target_address(operand: str) -> str:
    match = re.search(r"0x[0-9a-fA-F]+", operand)
    return match.group(0).lower() if match else ""


def _branch_targets(instructions: list[dict[str, Any]]) -> set[str]:
    targets: set[str] = set()
    for instruction in instructions:
        mnemonic = _normalize_mnemonic(str(instruction.get("mnemonic") or ""))
        operands = [str(operand) for operand in instruction.get("operands") or []]
        if mnemonic in {"cbz", "cbnz"} and len(operands) >= 2:
            target = _extract_target_address(operands[1])
        elif mnemonic in {"tbz", "tbnz"} and len(operands) >= 3:
            target = _extract_target_address(operands[2])
        elif _is_branch_mnemonic(mnemonic) and operands:
            target = _extract_target_address(operands[-1])
        else:
            target = ""
        if target:
            targets.add(target)
    return targets


def _label_for_address(address: str) -> str:
    return "loc_" + address.lower().removeprefix("0x")


def _memory_expr(operand: str) -> str:
    value = operand.strip()
    if value.startswith("[") and "]" in value:
        inside = value[1 : value.index("]")]
        parts = [_c_expr(part) for part in _split_operands(inside)]
        if not parts:
            return "unknown_address"
        expr = parts[0]
        for part in parts[1:]:
            if part.startswith("-"):
                expr += f" - {part[1:]}"
            else:
                expr += f" + {part}"
        return expr
    match = re.match(r"^(-?0x[0-9a-fA-F]+|-?\d+)?\((%?[A-Za-z0-9_]+)\)$", value)
    if match:
        offset = match.group(1) or "0"
        base = _c_expr(match.group(2))
        if offset.startswith("-"):
            return f"{base} - {offset[1:]}"
        if offset in {"", "0"}:
            return base
        return f"{base} + {offset}"
    return _c_expr(value)


def _load_type(mnemonic: str) -> str:
    if mnemonic.endswith("b") or mnemonic in {"ldrsb"}:
        return "uint8_t"
    if mnemonic.endswith("h") or mnemonic in {"ldrsh"}:
        return "uint16_t"
    if mnemonic.endswith("q"):
        return "uint64_t"
    return "uint32_t"


def _store_type(mnemonic: str) -> str:
    if mnemonic.endswith("b"):
        return "uint8_t"
    if mnemonic.endswith("h"):
        return "uint16_t"
    if mnemonic.endswith("q"):
        return "uint64_t"
    return "uint32_t"


def _operand_list(operands: list[str]) -> str:
    return ", ".join(_c_expr(operand) for operand in operands)


def _register_list(operands: list[str]) -> str:
    return ", ".join(_register_items(operands))


def _register_items(operands: list[str]) -> list[str]:
    text = ", ".join(operands).strip()
    text = text.strip("{}")
    return [_c_expr(item) for item in _split_operands(text) if item.strip()]


def _c_expr(operand: str) -> str:
    value = operand.strip()
    value = re.sub(r"<([^>]+)>", r"\1", value)
    value = value.strip("{}")
    value = value.replace("%", "")
    value = value.removeprefix("#").removeprefix("$")
    value = value.replace("!", "")
    return value.strip() or "0"


def _is_indirect_operand(operand: str) -> bool:
    value = operand.strip()
    if re.search(r"<[^>]+>", value):
        return False
    if re.search(r"0x[0-9a-fA-F]+", value):
        return False
    if value.startswith(("*", "[", "(")):
        return True
    return _looks_like_register_name(_c_expr(value))


def _looks_like_register_name(value: str) -> bool:
    normalized = value.lower().strip()
    if re.fullmatch(r"[rwxsqdv][0-9]+", normalized):
        return True
    if re.fullmatch(r"e?[abcd]x|[er]?(si|di|bp|sp)|r[0-9]+[bwd]?", normalized):
        return True
    if re.fullmatch(r"[astv][0-9]+|ra|gp|fp|ip|sp|lr|pc|cpsr|xpsr", normalized):
        return True
    return False


def _safe_c_identifier(value: str, fallback: str) -> str:
    text = (value or "").strip()
    text = text.split("(", 1)[0].strip()
    if " " in text:
        text = text.split()[-1]
    text = text.split("+", 1)[0].strip("*& ")
    text = text.replace("::", "_").replace("@", "_").replace("~", "destructor_")
    text = re.sub(r"[^0-9A-Za-z_]", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    if not text:
        text = fallback
    if text[0].isdigit():
        text = f"{fallback}_{text}"
    return text


def _function_name_from_instructions(instructions: list[dict[str, Any]]) -> str:
    for instruction in instructions:
        symbol = str(instruction.get("symbol") or "")
        if symbol:
            return symbol.split("+", 1)[0]
    return ""


def parse_symbol_lines(lines: list[str]) -> list[dict[str, str]]:
    symbols: list[dict[str, str]] = []
    section = ""
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.endswith(":") and not stripped.startswith("0x"):
            section = stripped[:-1]
            continue
        match = re.match(r"^(0x[0-9a-fA-F]+)\s+(.+)$", stripped)
        if match:
            address = match.group(1)
            name = match.group(2).strip()
            if not name:
                continue
            symbols.append(
                {
                    "address": address,
                    "name": name,
                    "section": section,
                    "raw": stripped,
                }
            )
            continue

        debug_match = re.match(r"^(\d+):\s+(.+?);?$", stripped)
        if debug_match:
            signature = debug_match.group(2).strip()
            name = _symbol_name_from_signature(signature)
            if not name:
                continue
            symbols.append(
                {
                    "address": "",
                    "name": name,
                    "signature": signature,
                    "line": debug_match.group(1),
                    "section": section,
                    "raw": stripped,
                }
            )
    return symbols


def _symbol_name_from_signature(signature: str) -> str:
    before_args = signature.split("(", 1)[0].strip()
    if not before_args:
        return ""
    token = before_args.split()[-1]
    return token.strip("*&")


def tooling_status(gdb_path: str = "gdb") -> dict[str, Any]:
    candidates = _gdb_candidates()
    resolved = resolve_executable(gdb_path)
    return {
        "requested_gdb": gdb_path,
        "resolved_gdb": resolved or "",
        "gdb_available": resolved is not None,
        "gdb_candidates": candidates,
    }


def build_target_select_command(mode: str, target: str) -> str:
    normalized_mode = "extended-remote" if mode == "extended-remote" else "remote"
    normalized_target = normalize_remote_target(target)
    if not normalized_target:
        raise GdbError("gdbserver target is required")
    return f"-target-select {normalized_mode} {normalized_target}"


def normalize_remote_target(target: str) -> str:
    normalized = target.strip().strip("\"'")
    if not normalized:
        return ""
    if any(ch.isspace() for ch in normalized):
        raise GdbError(f"gdbserver target must not contain whitespace: {target}")
    if re.match(r"^(tcp|udp|serial|pipe|stdio):", normalized, flags=re.IGNORECASE):
        return normalized
    if re.match(r"^\[[0-9a-fA-F:]+\]:\d+$", normalized):
        return f"tcp:{normalized}"
    if re.match(r"^[A-Za-z0-9_.-]+:\d+$", normalized):
        return f"tcp:{normalized}"
    if re.match(r"^:\d+$", normalized):
        return f"tcp:localhost{normalized}"
    return normalized


def _gdb_candidates() -> list[str]:
    names = [
        "gdb",
        "gdb.exe",
        "arm-none-eabi-gdb",
        "arm-none-eabi-gdb.exe",
        "aarch64-linux-gnu-gdb",
        "aarch64-linux-gnu-gdb.exe",
    ]
    fixed_paths = [
        r"C:\msys64\ucrt64\bin\gdb.exe",
        r"C:\msys64\mingw64\bin\gdb.exe",
        r"C:\msys64\clang64\bin\gdb.exe",
        r"C:\MinGW\bin\gdb.exe",
    ]
    found: list[str] = []
    found_keys: set[str] = set()
    for name in names:
        resolved = resolve_executable(name)
        if resolved and resolved.lower() not in found_keys:
            found.append(resolved)
            found_keys.add(resolved.lower())
    for path in fixed_paths:
        if os.path.isfile(path) and path.lower() not in found_keys:
            found.append(path)
            found_keys.add(path.lower())
    return found
