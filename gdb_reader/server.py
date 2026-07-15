from __future__ import annotations

import argparse
import json
import mimetypes
import os
import pathlib
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .decompiler import decompiler_status
from .mi import GdbError
from .session import GdbSession, SessionConfig, tooling_status
from .updater import DEFAULT_REPOSITORY, check_github_update


ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"


class ApiHandler(BaseHTTPRequestHandler):
    session = GdbSession()
    server_version = f"gdb-reader/{__version__}"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path.startswith("/api/"):
                self._handle_api("GET", parsed.path, _query(parsed.query))
            else:
                self._serve_static(parsed.path)
        except Exception as exc:
            self._send_error(exc)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if not parsed.path.startswith("/api/"):
                self._json({"error": "not found"}, status=404)
                return
            body = self._read_json()
            self._handle_api("POST", parsed.path, _query(parsed.query), body)
        except Exception as exc:
            self._send_error(exc)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        try:
            self._handle_api("DELETE", parsed.path, _query(parsed.query))
        except Exception as exc:
            self._send_error(exc)

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _handle_api(
        self,
        method: str,
        path: str,
        query: dict[str, str],
        body: dict[str, Any] | None = None,
    ) -> None:
        body = body or {}
        session = self.session

        if method == "GET" and path == "/api/health":
            self._json({"ok": True, "version": __version__})
            return
        if method == "GET" and path == "/api/session":
            self._json(session.status())
            return
        if method == "GET" and path == "/api/tooling":
            self._json(tooling_status(query.get("gdb_path", "gdb")))
            return
        if method == "GET" and path == "/api/decompiler/tooling":
            self._json(decompiler_status(query.get("tool", "auto"), query.get("tool_path", "")))
            return
        if method == "GET" and path == "/api/update/check":
            include_prerelease = query.get("include_prerelease", "").lower() in {"1", "true", "yes", "y"}
            self._json(
                check_github_update(
                    query.get("repo", DEFAULT_REPOSITORY),
                    __version__,
                    include_prerelease=include_prerelease,
                )
            )
            return
        if method == "POST" and path == "/api/session/connect":
            self._json(session.connect(SessionConfig.from_mapping(body)))
            return
        if method == "POST" and path == "/api/session/disconnect":
            self._json(session.disconnect())
            return
        if method == "POST" and path == "/api/control":
            self._json(session.control(str(body.get("action") or "")))
            return
        if method == "POST" and path == "/api/command":
            self._json(session.execute(str(body.get("command") or ""), str(body.get("mode") or "console")))
            return
        if method == "GET" and path == "/api/disassemble":
            self._json(
                session.disassemble(
                    query.get("address", "$pc"),
                    int(query.get("count", "32")),
                    query.get("direction", "forward"),
                )
            )
            return
        if method == "GET" and path == "/api/decompile":
            self._json(
                session.decompile(
                    query.get("address", ""),
                    query.get("name", ""),
                    int(query.get("count", "256")),
                    query.get("tool", "auto"),
                    query.get("tool_path", ""),
                    int(query.get("timeout", "90")),
                )
            )
            return
        if method == "GET" and path == "/api/memory":
            self._json(session.memory(query.get("address", ""), int(query.get("count", "128"))))
            return
        if method == "GET" and path == "/api/registers":
            self._json(session.registers())
            return
        if method == "GET" and path == "/api/symbols":
            self._json(
                session.symbols(
                    query.get("kind", "functions"),
                    query.get("query", ""),
                    int(query.get("limit", "300")),
                )
            )
            return
        if method == "GET" and path == "/api/stack":
            self._json(session.stack())
            return
        if method == "GET" and path == "/api/events":
            self._json(session.events(int(query.get("limit", "200"))))
            return
        if path == "/api/breakpoints":
            if method == "GET":
                self._json(session.breakpoints())
                return
            if method == "POST":
                self._json(session.add_breakpoint(body))
                return
        if path.startswith("/api/breakpoints/"):
            parts = [unquote(part) for part in path.split("/") if part]
            if len(parts) >= 3:
                number = parts[2]
                if method == "DELETE" and len(parts) == 3:
                    self._json(session.delete_breakpoint(number))
                    return
                if method == "POST" and len(parts) == 4 and parts[3] == "enable":
                    self._json(session.set_breakpoint_enabled(number, True))
                    return
                if method == "POST" and len(parts) == 4 and parts[3] == "disable":
                    self._json(session.set_breakpoint_enabled(number, False))
                    return
                if method == "POST" and len(parts) == 4 and parts[3] == "condition":
                    self._json(session.set_breakpoint_condition(number, str(body.get("condition") or "")))
                    return
        self._json({"error": "not found"}, status=404)

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        candidate = (WEB_ROOT / path.lstrip("/")).resolve()
        if WEB_ROOT.resolve() not in candidate.parents and candidate != WEB_ROOT.resolve():
            self._json({"error": "invalid path"}, status=403)
            return
        if not candidate.exists() or not candidate.is_file():
            self._json({"error": "not found"}, status=404)
            return
        content = candidate.read_bytes()
        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        if not raw.strip():
            return {}
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError("JSON body must be an object")
        return value

    def _json(self, payload: dict[str, Any], status: int = 200) -> None:
        content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _send_error(self, exc: Exception) -> None:
        status = 400 if isinstance(exc, (GdbError, ValueError, json.JSONDecodeError)) else 500
        self._json({"error": str(exc), "type": exc.__class__.__name__}, status=status)


def _query(raw: str) -> dict[str, str]:
    parsed = parse_qs(raw, keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def run(host: str, port: int, open_browser: bool = False) -> None:
    server = ThreadingHTTPServer((host, port), ApiHandler)
    url = f"http://{host}:{port}/"
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    print(f"gdb-reader {__version__} listening on {url}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ApiHandler.session.disconnect()
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the browser based GDB/gdbserver panel.")
    parser.add_argument("--host", default=os.environ.get("GDB_READER_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("GDB_READER_PORT", "8765")))
    parser.add_argument("--open", action="store_true", help="open the panel in the default browser")
    args = parser.parse_args(argv)
    run(args.host, args.port, args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
