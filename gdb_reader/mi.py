from __future__ import annotations

import collections
import dataclasses
import locale
import os
import shutil
import subprocess
import threading
import time
from typing import Any


class GdbError(RuntimeError):
    """Raised when GDB fails to execute a command."""


class GdbTimeoutError(GdbError):
    """Raised when a GDB/MI command does not complete in time."""


@dataclasses.dataclass(slots=True)
class MIRecord:
    token: int | None
    record_type: str
    message: str
    payload: dict[str, Any] | str | None
    raw: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "type": self.record_type,
            "message": self.message,
            "payload": self.payload,
            "raw": self.raw,
        }


class _ValueParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.index = 0

    def at_end(self) -> bool:
        return self.index >= len(self.text)

    def peek(self) -> str:
        return "" if self.at_end() else self.text[self.index]

    def consume(self, expected: str | None = None) -> str:
        if self.at_end():
            raise ValueError("unexpected end of MI value")
        ch = self.text[self.index]
        if expected is not None and ch != expected:
            raise ValueError(f"expected {expected!r}, got {ch!r}")
        self.index += 1
        return ch

    def skip_spaces(self) -> None:
        while self.peek() in (" ", "\t"):
            self.index += 1

    def parse_results(self, end: str | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while not self.at_end():
            self.skip_spaces()
            if end and self.peek() == end:
                break
            key = self.parse_identifier()
            self.consume("=")
            value = self.parse_value()
            self._merge_key(result, key, value)
            self.skip_spaces()
            if self.peek() == ",":
                self.consume(",")
                continue
            break
        return result

    def parse_identifier(self) -> str:
        start = self.index
        while not self.at_end():
            ch = self.peek()
            if ch.isalnum() or ch in ("_", "-", "."):
                self.index += 1
                continue
            break
        if self.index == start:
            raise ValueError(f"expected MI identifier at {self.index}")
        return self.text[start : self.index]

    def parse_value(self) -> Any:
        self.skip_spaces()
        ch = self.peek()
        if ch == '"':
            return self.parse_c_string()
        if ch == "{":
            self.consume("{")
            value = self.parse_results("}")
            self.consume("}")
            return value
        if ch == "[":
            return self.parse_list()
        return self.parse_bare()

    def parse_list(self) -> list[Any]:
        items: list[Any] = []
        self.consume("[")
        while not self.at_end():
            self.skip_spaces()
            if self.peek() == "]":
                self.consume("]")
                return items

            mark = self.index
            if self._next_is_result():
                key = self.parse_identifier()
                self.consume("=")
                items.append({key: self.parse_value()})
            else:
                self.index = mark
                items.append(self.parse_value())

            self.skip_spaces()
            if self.peek() == ",":
                self.consume(",")
                continue
            if self.peek() == "]":
                self.consume("]")
                return items
            raise ValueError(f"unexpected MI list character {self.peek()!r}")
        raise ValueError("unterminated MI list")

    def parse_bare(self) -> str:
        start = self.index
        while not self.at_end() and self.peek() not in ",]}":
            self.index += 1
        return self.text[start : self.index].strip()

    def parse_c_string(self) -> str:
        self.consume('"')
        chars: list[str] = []
        while not self.at_end():
            ch = self.consume()
            if ch == '"':
                return normalize_mi_text("".join(chars))
            if ch != "\\":
                chars.append(ch)
                continue
            chars.append(self._parse_escape())
        raise ValueError("unterminated MI string")

    def _parse_escape(self) -> str:
        if self.at_end():
            return "\\"
        ch = self.consume()
        mapping = {
            "a": "\a",
            "b": "\b",
            "f": "\f",
            "n": "\n",
            "r": "\r",
            "t": "\t",
            "v": "\v",
            "\\": "\\",
            '"': '"',
        }
        if ch in mapping:
            return mapping[ch]
        if ch == "x":
            digits = self._consume_while(lambda c: c.lower() in "0123456789abcdef", 2)
            return chr(int(digits or "0", 16))
        if ch in "01234567":
            digits = ch + self._consume_while(lambda c: c in "01234567", 2)
            return chr(int(digits, 8))
        return ch

    def _consume_while(self, predicate: Any, limit: int) -> str:
        chars: list[str] = []
        while not self.at_end() and len(chars) < limit and predicate(self.peek()):
            chars.append(self.consume())
        return "".join(chars)

    def _next_is_result(self) -> bool:
        mark = self.index
        try:
            self.parse_identifier()
            return self.peek() == "="
        except ValueError:
            return False
        finally:
            self.index = mark

    @staticmethod
    def _merge_key(target: dict[str, Any], key: str, value: Any) -> None:
        if key not in target:
            target[key] = value
            return
        current = target[key]
        if isinstance(current, list):
            current.append(value)
        else:
            target[key] = [current, value]


def parse_mi_line(line: str) -> MIRecord | None:
    raw = line.rstrip("\r\n")
    if not raw or raw == "(gdb)":
        return None

    index = 0
    while index < len(raw) and raw[index].isdigit():
        index += 1
    token = int(raw[:index]) if index else None
    if index >= len(raw):
        return MIRecord(token, "unknown", "", None, raw)

    prefix = raw[index]
    body = raw[index + 1 :]
    if prefix in ("~", "@", "&"):
        stream_type = {"~": "console", "@": "target", "&": "log"}[prefix]
        payload = _ValueParser(body).parse_c_string() if body.startswith('"') else body
        return MIRecord(token, stream_type, stream_type, payload, raw)

    record_types = {
        "^": "result",
        "*": "exec",
        "+": "status",
        "=": "notify",
    }
    record_type = record_types.get(prefix, "unknown")
    if "," in body:
        message, rest = body.split(",", 1)
        payload = _ValueParser(rest).parse_results()
    else:
        message, payload = body, {}
    return MIRecord(token, record_type, message, payload, raw)


def quote_mi(value: str | int | None) -> str:
    text = "" if value is None else str(value)
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


class GdbMi:
    def __init__(self, gdb_path: str = "gdb", cwd: str | None = None) -> None:
        self.gdb_path = gdb_path or "gdb"
        self.cwd = cwd or None
        self._process: subprocess.Popen[str] | None = None
        self._records: collections.deque[tuple[int, MIRecord]] = collections.deque(maxlen=1000)
        self._sequence = 0
        self._condition = threading.Condition()
        self._command_lock = threading.Lock()
        self._token = 1
        self._reader: threading.Thread | None = None

    def start(self) -> None:
        if self.is_running:
            return
        resolved_gdb = resolve_executable(self.gdb_path)
        if resolved_gdb is None:
            raise GdbError(
                f"找不到 GDB 可执行文件: {self.gdb_path!r}。"
                "请安装 GDB，或在页面的 GDB 输入框填写 gdb.exe 的完整路径。"
            )
        self._process = subprocess.Popen(
            [resolved_gdb, "--quiet", "--interpreter=mi2"],
            cwd=self.cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._reader = threading.Thread(target=self._reader_loop, name="gdb-mi-reader", daemon=True)
        self._reader.start()

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def close(self) -> None:
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            try:
                self.command("-gdb-exit", timeout=2, check=False)
            except GdbError:
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
        self._process = None
        with self._condition:
            self._condition.notify_all()

    def command(self, command: str, timeout: float = 10, check: bool = True) -> dict[str, Any]:
        if not self.is_running:
            raise GdbError("GDB is not running")

        with self._command_lock:
            token = self._next_token()
            start_time = time.monotonic()
            start_sequence = self._current_sequence()
            process = self._process
            assert process is not None and process.stdin is not None
            process.stdin.write(f"{token}{command}\n")
            process.stdin.flush()

            result: MIRecord | None = None
            records: list[MIRecord] = []
            while time.monotonic() - start_time < timeout:
                with self._condition:
                    records = [record for sequence, record in self._records if sequence >= start_sequence]
                    for record in records:
                        if record.token == token and record.record_type == "result":
                            result = record
                            break
                    if result is not None:
                        break
                    remaining = max(0.05, timeout - (time.monotonic() - start_time))
                    self._condition.wait(timeout=min(0.25, remaining))

            if result is None:
                raise GdbTimeoutError(f"GDB command timed out: {command}")

            payload = result.payload if isinstance(result.payload, dict) else {}
            response = {
                "class": result.message,
                "payload": payload,
                "records": [record.to_dict() for record in records],
                "console": "".join(
                    str(record.payload)
                    for record in records
                    if record.record_type == "console" and isinstance(record.payload, str)
                ),
                "raw": result.raw,
            }
            if check and result.message == "error":
                message = payload.get("msg") or payload.get("message") or result.raw
                raise GdbError(str(message))
            return response

    def console(self, command: str, timeout: float = 10, check: bool = True) -> dict[str, Any]:
        return self.command(f"-interpreter-exec console {quote_mi(command)}", timeout=timeout, check=check)

    def recent_records(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._condition:
            records = [record for _, record in list(self._records)[-limit:]]
        return [record.to_dict() for record in records]

    def _reader_loop(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            return
        for line in process.stdout:
            try:
                record = parse_mi_line(line)
            except ValueError as exc:
                record = MIRecord(None, "parse-error", "parse-error", str(exc), line.rstrip("\r\n"))
            if record is None:
                continue
            with self._condition:
                self._records.append((self._sequence, record))
                self._sequence += 1
                self._condition.notify_all()
        with self._condition:
            self._condition.notify_all()

    def _next_token(self) -> int:
        token = self._token
        self._token += 1
        return token

    def _current_sequence(self) -> int:
        with self._condition:
            return self._sequence


def resolve_executable(path: str) -> str | None:
    value = (path or "").strip()
    if not value:
        return None
    expanded = os.path.expandvars(os.path.expanduser(value.strip("\"'")))
    if any(separator in expanded for separator in ("\\", "/")):
        return expanded if os.path.isfile(expanded) else None
    return shutil.which(expanded)


def normalize_mi_text(text: str) -> str:
    if not text or not any(0x80 <= ord(ch) <= 0xFF for ch in text):
        return text
    if any(ord(ch) > 0xFF for ch in text):
        return text

    raw = bytes(ord(ch) for ch in text)
    encodings = ["utf-8", locale.getpreferredencoding(False), "gb18030", "cp936"]
    seen: set[str] = set()
    for encoding in encodings:
        normalized = encoding.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            decoded = raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
        if encoding.lower() == "utf-8" or _contains_cjk(decoded):
            return decoded
    return text


def _contains_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)
