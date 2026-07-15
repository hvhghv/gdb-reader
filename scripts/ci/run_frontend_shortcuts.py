from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
LOG_DIR = ROOT / "build" / "ci" / "logs"


async def main() -> int:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover - exercised only when CI deps are missing
        raise SystemExit("playwright is required: python -m pip install -r requirements-ci.txt") from exc

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    port = find_free_port()
    server = start_server(port)
    base_url = f"http://127.0.0.1:{port}"
    actions: list[str] = []
    disasm_requests: list[str] = []
    try:
        wait_for_port("127.0.0.1", port)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            page = await browser.new_page()

            async def api_route(route):
                request = route.request
                if request.url.endswith("/api/control"):
                    body = json.loads(request.post_data or "{}")
                    actions.append(str(body.get("action") or ""))
                    await route.fulfill(status=200, content_type="application/json", body='{"class":"done","payload":{}}')
                    return
                if request.url.endswith("/api/session"):
                    await route.fulfill(
                        status=200,
                        content_type="application/json",
                        body='{"active":false,"config":null,"last_error":"","tooling":{"gdb_available":false}}',
                    )
                    return
                if "/api/tooling" in request.url:
                    await route.fulfill(
                        status=200,
                        content_type="application/json",
                        body='{"requested_gdb":"gdb","resolved_gdb":"","gdb_available":false,"gdb_candidates":[]}',
                    )
                    return
                if "/api/events" in request.url:
                    await route.fulfill(status=200, content_type="application/json", body='{"records":[]}')
                    return
                if "/api/symbols" in request.url:
                    await route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(
                            {
                                "kind": "functions",
                                "query": "",
                                "lines": ["23: int main(int, char **);"],
                                "symbols": [
                                    {
                                        "address": "",
                                        "name": "main",
                                        "line": "23",
                                        "section": "tests/fixtures/debuggee.c",
                                        "raw": "23: int main(int, char **);",
                                    }
                                ],
                                "truncated": False,
                            }
                        ),
                    )
                    return
                if "/api/disassemble" in request.url:
                    from urllib.parse import parse_qs, urlparse

                    query = parse_qs(urlparse(request.url).query)
                    disasm_requests.append(query.get("address", [""])[-1])
                    await route.fulfill(
                        status=200,
                        content_type="application/json",
                        body='{"lines":["0x00001000 <main>: ret"],"instructions":[]}',
                    )
                    return
                await route.continue_()

            await page.route("**/api/**", api_route)
            await page.goto(base_url + "/", wait_until="networkidle")

            cases = [
                ("F5", "continue"),
                ("Shift+F5", "interrupt"),
                ("F7", "step"),
                ("F8", "next"),
                ("F10", "next"),
                ("F11", "step"),
                ("Shift+F11", "finish"),
                ("Control+F7", "stepi"),
                ("Control+F8", "nexti"),
            ]
            for key, expected in cases:
                actions.clear()
                await page.keyboard.press(key)
                await wait_for_action(actions, expected)

            await page.click("#symbolRefresh")
            await page.dblclick("#symbolList .symbol-row")
            await wait_for_disasm_request(disasm_requests, "main")

            await browser.close()
        print("frontend shortcut test passed")
        return 0
    finally:
        stop_process(server)


async def wait_for_action(actions: list[str], expected: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if actions and actions[-1] == expected:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected shortcut action {expected!r}, got {actions!r}")


async def wait_for_disasm_request(requests: list[str], expected: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if expected in requests:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected disassembly request for {expected!r}, got {requests!r}")


def start_server(port: int) -> subprocess.Popen[str]:
    stdout = open(LOG_DIR / "frontend-shortcuts-server.out.log", "w", encoding="utf-8")
    stderr = open(LOG_DIR / "frontend-shortcuts-server.err.log", "w", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "gdb_reader.server", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        stdout=stdout,
        stderr=stderr,
        text=True,
    )


def wait_for_port(host: str, port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.settimeout(0.2)
            try:
                sock.connect((host, port))
                return
            except OSError:
                time.sleep(0.1)
    raise RuntimeError(f"timed out waiting for {host}:{port}")


def find_free_port() -> int:
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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
    raise SystemExit(asyncio.run(main()))
