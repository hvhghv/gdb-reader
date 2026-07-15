from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT / "build" / "ci"

sys.path.insert(0, str(ROOT))

from gdb_reader.decompiler import decompiler_status, external_decompile  # noqa: E402
from gdb_reader.mi import GdbError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Check external decompiler engines.")
    parser.add_argument("--require-ghidra", action="store_true")
    parser.add_argument("--require-radare2", action="store_true")
    parser.add_argument("--require-rizin", action="store_true")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()

    binary = compile_debuggee()
    check_ghidra(binary, args.require_ghidra, args.timeout)
    check_radare_like("r2pdc", binary, args.require_radare2, args.timeout)
    check_radare_like("rizin-pdc", binary, args.require_rizin, args.timeout)
    print("external engine checks completed")
    return 0


def compile_debuggee() -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    suffix = ".exe" if os.name == "nt" else ""
    binary = BUILD_DIR / f"debuggee-engine{suffix}"
    source = ROOT / "tests" / "fixtures" / "debuggee.c"
    compiler = shutil.which("gcc")
    if compiler is None:
        raise RuntimeError("gcc is required for external engine checks")
    completed = subprocess.run(
        [compiler, "-g", "-O0", "-fno-omit-frame-pointer", str(source), "-o", str(binary)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"gcc failed:\nstdout:\n{completed.stdout}\nstderr:\n{completed.stderr}")
    return binary


def check_ghidra(binary: Path, required: bool, timeout: int) -> None:
    status = decompiler_status("ghidra")
    selected = status.get("selected")
    if not selected:
        message = f"Ghidra not available: {status}"
        if required:
            raise RuntimeError(message)
        print(f"SKIP: {message}")
        return

    try:
        result = external_decompile(str(binary), name="main", tool="ghidra", timeout=timeout)
    except GdbError as exc:
        if required:
            raise RuntimeError(f"Ghidra decompile failed: {exc}") from exc
        print(f"SKIP: Ghidra failed: {exc}")
        return
    pseudo = result.get("pseudo_c", "")
    if "main" not in pseudo and "debuggee" not in pseudo and len(pseudo.strip()) < 20:
        raise RuntimeError(f"Ghidra returned suspiciously small output: {pseudo[:200]!r}")
    print(f"OK: Ghidra decompiled main with {selected.get('executable')}")


def check_radare_like(tool: str, binary: Path, required: bool, timeout: int) -> None:
    status = decompiler_status(tool)
    selected = status.get("selected")
    if not selected:
        message = f"{tool} not available: {status}"
        if required:
            raise RuntimeError(message)
        print(f"SKIP: {message}")
        return

    try:
        result = external_decompile(str(binary), name="main", tool=tool, timeout=timeout)
    except GdbError as exc:
        if required:
            raise RuntimeError(f"{tool} failed: {exc}") from exc
        print(f"SKIP: {tool} failed: {exc}")
        return
    pseudo = result.get("pseudo_c", "")
    if len(pseudo.strip()) < 10:
        raise RuntimeError(f"{tool} returned suspiciously small output: {pseudo!r}")
    print(f"OK: {tool} produced output with {selected.get('executable')}")


if __name__ == "__main__":
    raise SystemExit(main())
