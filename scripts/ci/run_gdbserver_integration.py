from __future__ import annotations

import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT / "build" / "ci"
LOG_DIR = BUILD_DIR / "logs"


def main() -> int:
    if os.name == "nt":
        raise SystemExit("gdbserver integration test is intended for Linux/macOS runners")
    require_tool("gcc")
    require_tool("gdb")
    require_tool("gdbserver")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    binary = compile_debuggee()
    server_port = find_free_port()
    gdb_port = find_free_port()

    server = start_server(server_port)
    gdbserver = start_gdbserver(gdb_port, binary)
    api = ApiClient(f"http://127.0.0.1:{server_port}")
    try:
        api.wait_ready()
        wait_for_gdbserver_ready(gdbserver)

        connect = api.post(
            "/api/session/connect",
            {
                "gdb_path": shutil.which("gdb") or "gdb",
                "executable": str(binary),
                "target": f"127.0.0.1:{gdb_port}",
                "remote_mode": "remote",
            },
        )
        assert_equal(connect.get("active"), True, "session active after connect")

        main_breakpoint = add_breakpoint(api, "software", "main")
        add_and_delete_breakpoint(api, "hardware", "main")
        conditional_breakpoint = add_breakpoint(api, "conditional", "helper", "v == 2")
        for kind in ("watch-write", "watch-read", "watch-access"):
            add_and_delete_breakpoint(api, kind, "watched_value")

        control(api, "continue")
        wait_for_frame(api, "main")
        delete_breakpoint(api, conditional_breakpoint)

        symbols = api.get("/api/symbols?kind=functions&query=main&limit=200")
        assert any("main" in item.get("name", "") for item in symbols.get("symbols", [])), "main symbol not found"

        disasm = api.get("/api/disassemble?address=main&count=24")
        assert disasm.get("instructions"), "disassembly returned no instructions"

        memory = api.get("/api/memory?address=$sp&count=32")
        assert memory.get("rows"), "stack memory read returned no rows"

        registers = api.get("/api/registers")
        assert registers.get("registers"), "register list is empty"

        stack = api.get("/api/stack")
        assert stack.get("frames"), "stack frame list is empty"

        pseudo = api.get("/api/decompile?address=main&name=main&count=64&tool=internal")
        assert "void" in pseudo.get("pseudo_c", ""), "internal pseudo C output missing function body"

        for action in ("stepi", "nexti", "step", "next"):
            control_and_wait(api, action)

        control(api, "continue")
        time.sleep(0.3)
        interrupt_and_wait(api)

        command = api.post("/api/command", {"mode": "console", "command": "set variable spin_guard = 1"})
        assert_not_error(command, "set spin_guard")
        control_and_wait(api, "finish", allow_exit=True)

        delete_breakpoint(api, main_breakpoint)
        api.post("/api/session/disconnect", {})
        print("gdbserver integration test passed")
        return 0
    finally:
        stop_process(gdbserver)
        stop_process(server)


class ApiClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def wait_ready(self) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                self.get("/api/health")
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("server did not become ready")

    def get(self, path: str, expected_status: int = 200) -> dict[str, Any]:
        return self.request("GET", path, None, expected_status)

    def post(self, path: str, body: dict[str, Any], expected_status: int = 200) -> dict[str, Any]:
        return self.request("POST", path, body, expected_status)

    def delete(self, path: str, expected_status: int = 200) -> dict[str, Any]:
        return self.request("DELETE", path, None, expected_status)

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        expected_status: int,
    ) -> dict[str, Any]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                status = int(response.status)
                payload = response.read()
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            payload = exc.read()
        if status != expected_status:
            raise AssertionError(f"{method} {path} returned HTTP {status}: {payload[:1000]!r}")
        return json.loads(payload.decode("utf-8"))


def compile_debuggee() -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    binary = BUILD_DIR / "debuggee"
    source = ROOT / "tests" / "fixtures" / "debuggee.c"
    run(["gcc", "-g", "-O0", "-fno-omit-frame-pointer", str(source), "-o", str(binary)])
    return binary


def start_server(port: int) -> subprocess.Popen[str]:
    stdout = open(LOG_DIR / "gdb-reader.out.log", "w", encoding="utf-8")
    stderr = open(LOG_DIR / "gdb-reader.err.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "gdb_reader.server", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        stdout=stdout,
        stderr=stderr,
        text=True,
    )


def start_gdbserver(port: int, binary: Path) -> subprocess.Popen[str]:
    stdout = open(LOG_DIR / "gdbserver.out.log", "w", encoding="utf-8")
    stderr = open(LOG_DIR / "gdbserver.err.log", "w", encoding="utf-8")
    return subprocess.Popen(
        ["gdbserver", f"127.0.0.1:{port}", str(binary), "ci-arg"],
        cwd=ROOT,
        stdout=stdout,
        stderr=stderr,
        text=True,
    )


def wait_for_gdbserver_ready(process: subprocess.Popen[str], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    out_path = LOG_DIR / "gdbserver.out.log"
    err_path = LOG_DIR / "gdbserver.err.log"
    last_text = ""
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"gdbserver exited early with {process.returncode}: {last_text}")
        chunks = []
        for path in (out_path, err_path):
            if path.exists():
                chunks.append(path.read_text(encoding="utf-8", errors="replace"))
        last_text = "\n".join(chunks)
        if "Listening on port" in last_text or "Listening on" in last_text:
            return
        time.sleep(0.1)
    raise RuntimeError(f"timed out waiting for gdbserver readiness: {last_text}")


def add_breakpoint(api: ApiClient, kind: str, location: str, condition: str = "") -> str:
    response = api.post(
        "/api/breakpoints",
        {
            "kind": kind,
            "location": location,
            "condition": condition,
        },
    )
    assert_not_error(response, f"add {kind} breakpoint")
    number = breakpoint_number(response)
    assert number, f"{kind} breakpoint did not return a number"
    return number


def add_and_delete_breakpoint(api: ApiClient, kind: str, location: str) -> None:
    number = add_breakpoint(api, kind, location)
    delete_breakpoint(api, number)


def delete_breakpoint(api: ApiClient, number: str) -> None:
    response = api.delete(f"/api/breakpoints/{number}")
    assert_not_error(response, f"delete breakpoint {number}")


def breakpoint_number(response: dict[str, Any]) -> str:
    payload = response.get("payload", {})
    if not isinstance(payload, dict):
        return ""
    for key in ("bkpt", "wpt", "hw-awpt", "hw-rwpt", "watchpoint"):
        item = payload.get(key)
        if isinstance(item, dict) and item.get("number"):
            return str(item["number"])
    return ""


def control(api: ApiClient, action: str) -> None:
    response = api.post("/api/control", {"action": action})
    assert_not_error(response, f"control {action}")


def control_and_wait(api: ApiClient, action: str, allow_exit: bool = False) -> None:
    previous = stop_or_exit_count(api)
    control(api, action)
    wait_for_new_stop(api, previous, allow_exit=allow_exit)


def interrupt_and_wait(api: ApiClient) -> None:
    previous = stop_or_exit_count(api)
    control(api, "interrupt")
    try:
        wait_for_new_stop(api, previous, timeout=4)
        return
    except AssertionError:
        stack = api.get("/api/stack")
        if stack.get("frames"):
            return
        raise


def wait_for_frame(api: ApiClient, function_name: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last_stack: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        try:
            stack = api.get("/api/stack")
            last_stack = stack
            for frame in stack.get("frames", []):
                if function_name in str(frame.get("func", "")):
                    return
        except Exception:
            pass
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for frame {function_name}: {last_stack}")


def wait_for_new_stop(api: ApiClient, previous_count: int, timeout: float = 10.0, allow_exit: bool = False) -> None:
    deadline = time.monotonic() + timeout
    last_events: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        try:
            events = api.get("/api/events?limit=200")
            last_events = events
            count = count_stop_or_exit(events, allow_exit=allow_exit)
            if count > previous_count:
                return
        except Exception:
            pass
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for target stop: {last_events}")


def stop_or_exit_count(api: ApiClient, allow_exit: bool = True) -> int:
    try:
        return count_stop_or_exit(api.get("/api/events?limit=200"), allow_exit=allow_exit)
    except Exception:
        return 0


def count_stop_or_exit(events: dict[str, Any], allow_exit: bool) -> int:
    raw = "\n".join(str(item.get("raw", "")) for item in events.get("records", []))
    count = raw.count("*stopped")
    if allow_exit:
        count += raw.count("exited")
    return count


def wait_for_port(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.settimeout(0.2)
            try:
                sock.connect((host, port))
                return
            except OSError as exc:
                last_error = exc
        time.sleep(0.1)
    raise RuntimeError(f"timed out waiting for {host}:{port}: {last_error}")


def find_free_port() -> int:
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def require_tool(name: str) -> None:
    if shutil.which(name) is None:
        raise RuntimeError(f"required tool not found: {name}")


def run(args: list[str]) -> None:
    completed = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(
            f"command failed ({completed.returncode}): {' '.join(args)}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )


def assert_not_error(response: dict[str, Any], label: str) -> None:
    if response.get("class") == "error":
        raise AssertionError(f"{label} failed: {response}")


def assert_equal(actual: Any, expected: Any, label: str) -> None:
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def stop_process(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
