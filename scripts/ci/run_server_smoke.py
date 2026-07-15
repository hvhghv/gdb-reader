from __future__ import annotations

import contextlib
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "build" / "ci" / "logs"
LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

sys.path.insert(0, str(ROOT))

from gdb_reader.server import ApiHandler  # noqa: E402


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    port = find_free_port()
    process = start_server(port)
    base_url = f"http://127.0.0.1:{port}"
    try:
        wait_for_http(f"{base_url}/api/health", process)
        health = request_json(f"{base_url}/api/health")
        assert_equal(health.get("ok"), True, "health ok")

        session = request_json(f"{base_url}/api/session")
        assert_equal(session.get("active"), False, "initial session state")

        tooling = request_json(f"{base_url}/api/tooling?gdb_path=gdb")
        assert "gdb_available" in tooling, "tooling response missing gdb_available"

        internal = request_json(f"{base_url}/api/decompiler/tooling?tool=internal")
        assert_equal(internal.get("tools"), [], "internal decompiler has no external tools")

        auto = request_json(f"{base_url}/api/decompiler/tooling?tool=auto")
        assert "engine_root" in auto, "auto decompiler tooling missing engine_root"

        index = request_text(f"{base_url}/")
        assert "gdb-reader" in index, "index page did not render"
        assert "app.js?v=" in index, "index page missing cache-busted app.js"

        app = request_text(f"{base_url}/app.js?v=ci")
        assert 'key === "F7") return "step"' in app, "F7 shortcut should step into"
        assert 'key === "F8") return "next"' in app, "F8 shortcut should step over"

        error = request_json(f"{base_url}/api/disassemble?address=$pc&count=1", expected_status=400)
        assert_equal(error.get("type"), "GdbError", "disassemble without session should be a GdbError")

        print("server smoke test passed")
        return 0
    finally:
        stop_process(process)


def start_server(port: int) -> Any:
    if sys.platform == "darwin":
        return InProcessServer(port)
    stdout = open(LOG_DIR / "server-smoke.out.log", "w", encoding="utf-8")
    stderr = open(LOG_DIR / "server-smoke.err.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "gdb_reader.server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=stdout,
        stderr=stderr,
        text=True,
    )


class InProcessServer:
    def __init__(self, port: int) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), ApiHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="server-smoke-httpd", daemon=True)
        self.thread.start()

    def poll(self) -> int | None:
        return None if self.thread.is_alive() else 0

    def terminate(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        self.thread.join(timeout)
        if self.thread.is_alive():
            raise subprocess.TimeoutExpired("server-smoke-httpd", timeout)
        return 0


def find_free_port() -> int:
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_http(url: str, process: subprocess.Popen[str] | None = None, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"server exited before {url} became ready: {server_diagnostics(process)}")
        try:
            request_json(url)
            return
        except Exception as exc:  # pragma: no cover - only used for retry diagnostics
            last_error = exc
            time.sleep(0.1)
    details = f"\n{server_diagnostics(process)}" if process is not None else ""
    raise RuntimeError(f"timed out waiting for {url}: {last_error}{details}")


def server_diagnostics(process: subprocess.Popen[str] | None) -> str:
    return "\n".join(
        [
            f"server returncode: {process.poll() if process is not None else 'unknown'}",
            f"stdout tail:\n{tail_file(LOG_DIR / 'server-smoke.out.log')}",
            f"stderr tail:\n{tail_file(LOG_DIR / 'server-smoke.err.log')}",
        ]
    )


def tail_file(path: Path, limit: int = 4000) -> str:
    if not path.exists():
        return "(missing)"
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return "(empty)"
    return text[-limit:]


def request_json(url: str, expected_status: int = 200) -> dict[str, Any]:
    data = request_raw(url, expected_status)
    return json.loads(data.decode("utf-8"))


def request_text(url: str, expected_status: int = 200) -> str:
    return request_raw(url, expected_status).decode("utf-8")


def request_raw(url: str, expected_status: int = 200) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with LOCAL_OPENER.open(request, timeout=5) as response:
            status = int(response.status)
            body = response.read()
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        body = exc.read()
    if status != expected_status:
        raise AssertionError(f"{url} returned HTTP {status}, expected {expected_status}: {body[:500]!r}")
    return body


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
