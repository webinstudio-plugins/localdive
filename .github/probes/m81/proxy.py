"""Keep what localdive sends to Ollama and what Ollama answers.

Ollama listens on the upstream port. The proxy owns localdive's default address, so a task runs
with the configuration a user has. Pictures are written to a folder instead of into the log.

Usage: python proxy.py --upstream 127.0.0.1:11435 --listen 127.0.0.1:11434 --log requests.jsonl
"""

from __future__ import annotations

import argparse
import base64
import binascii
import http.client
import json
import re
import socketserver
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

#: Headers that belong to one connection and are not passed on.
HOP_BY_HOP = {
    "accept-encoding",
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
ENCODED = re.compile(r"\A[A-Za-z0-9+/=\s]{1000,}\Z")
MAGIC = ((b"\x89PNG", "png"), (b"\xff\xd8", "jpg"), (b"GIF8", "gif"), (b"RIFF", "webp"))
#: Paths whose answer is a long stream of progress lines. Only its end is kept.
STREAMS = {"/api/pull", "/api/push", "/api/create", "/api/copy", "/api/delete", "/api/load"}
KEPT = 4_000_000


class Recorder:
    """Number the requests, keep their pictures apart from the log, and append one line each."""

    def __init__(self, log: Path, images: Path, status: Path | None = None) -> None:
        self.log = log
        self.images = images
        self.status = status
        self._lock = threading.Lock()
        self.count = 0
        self.pictures = 0
        self.running = 0

    def tally(self, change: int) -> None:
        """Count the requests that are with Ollama, where the probe can wait for zero."""
        with self._lock:
            self.running += change
            running = self.running
        if self.status is not None:
            temporary = self.status.with_suffix(".tmp")
            temporary.write_text(f"{running}\n")
            temporary.replace(self.status)

    def next(self) -> int:
        with self._lock:
            self.count += 1
            return self.count

    def redact(self, value: Any, number: int) -> Any:
        """Replace every encoded picture by a note that names its file."""
        if isinstance(value, dict):
            return {key: self.redact(item, number) for key, item in value.items()}
        if isinstance(value, list):
            return [self.redact(item, number) for item in value]
        if isinstance(value, str):
            return self._picture(value, number)
        return value

    def _picture(self, text: str, number: int) -> Any:
        head, comma, rest = text.partition(",")
        if comma and head.startswith("data:"):
            text = rest
        if not ENCODED.fullmatch(text):
            return text
        try:
            data = base64.b64decode("".join(text.split()), validate=True)
        except (binascii.Error, ValueError):
            return text[:80]
        kind = next((name for magic, name in MAGIC if data.startswith(magic)), "bin")
        with self._lock:
            self.pictures += 1
            name = f"{number:03d}-{self.pictures:03d}.{kind}"
        (self.images / name).write_bytes(data)
        note: dict[str, Any] = {"picture": name, "bytes": len(data)}
        if kind == "png" and len(data) >= 24:
            note["size"] = list(struct.unpack(">II", data[16:24]))
        return note

    def write(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock, self.log.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


class Proxy(BaseHTTPRequestHandler):
    """Pass every request on as it is, and keep a copy of it and of its answer."""

    protocol_version = "HTTP/1.1"
    server_version = "m81-proxy/1.0"
    recorder: Recorder
    upstream: tuple[str, int] = ("127.0.0.1", 11435)
    timeout = 1800.0

    def do_GET(self) -> None:
        self.relay()

    def do_HEAD(self) -> None:
        self.relay()

    def do_POST(self) -> None:
        self.relay()

    def do_DELETE(self) -> None:
        self.relay()

    def log_message(self, *args: object) -> None:
        return

    def relay(self) -> None:
        number = self.recorder.next()
        begun = time.monotonic()
        entry: dict[str, Any] = {
            "n": number,
            "time": time.strftime("%H:%M:%S"),
            "method": self.command,
            "path": self.path,
        }
        body = self._body()
        if body:
            entry["request"] = self.recorder.redact(_json(body), number)
        kept = bytearray()
        tail = bytearray()
        stream = self.path.split("?")[0] in STREAMS
        state, status = "ok", 0
        self.recorder.tally(1)
        connection = http.client.HTTPConnection(*self.upstream, timeout=self.timeout)
        try:
            connection.request(
                self.command, self.path, body=body or None, headers=self._headers(len(body))
            )
            answer = connection.getresponse()
            status = answer.status
            if stream:
                self._start(answer)
                while chunk := answer.read1(65536):
                    tail.extend(chunk)
                    del tail[:-65536]
                    self.wfile.write(chunk)
                    self.wfile.flush()
            else:
                # Answers are small. Read one whole before replying, so the copy stays complete
                # also when localdive stopped waiting for it.
                data = answer.read()
                kept.extend(data[:KEPT])
                self._start(answer)
                if self.command != "HEAD":
                    self.wfile.write(data)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError) as error:
            state = f"the client went away ({type(error).__name__})"
        except OSError as error:
            state = f"Ollama did not answer ({error})"
            status = 502
            self._refuse(str(error))
        finally:
            connection.close()
            self.recorder.tally(-1)
        entry.update(status=status, seconds=round(time.monotonic() - begun, 2), state=state)
        entry["answer"] = self._answer(stream, tail if stream else kept)
        self.recorder.write(entry)

    def _start(self, answer: http.client.HTTPResponse) -> None:
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in HOP_BY_HOP:
                self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _refuse(self, error: str) -> None:
        try:
            payload = json.dumps({"error": f"proxy: {error}"}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True
        except OSError:
            return

    def _body(self) -> bytes:
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            parts = []
            while size := int(self.rfile.readline().split(b";")[0] or b"0", 16):
                parts.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(parts)
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _headers(self, length: int) -> dict[str, str]:
        headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in HOP_BY_HOP and name.lower() != "expect"
        }
        if length:
            headers["Content-Length"] = str(length)
        return headers

    def _answer(self, stream: bool, kept: bytearray) -> Any:
        if not stream:
            return _json(bytes(kept))
        lines = bytes(kept).splitlines()
        return {"kept_lines": len(lines), "last": _json(lines[-1]) if lines else None}


def _json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except ValueError:
        return {"text": data[:4000].decode("utf-8", "replace")}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        """Bind without looking up the host's name.

        That lookup can make a macOS runner ask whether Python may find devices on the local
        network, and the question stays above every window until somebody answers it.
        """
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = host, port


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--listen", default="127.0.0.1:11434")
    parser.add_argument("--upstream", default="127.0.0.1:11435")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--status", type=Path, help="holds the number of requests still running")
    options = parser.parse_args()
    options.images.mkdir(parents=True, exist_ok=True)
    options.log.parent.mkdir(parents=True, exist_ok=True)
    Proxy.recorder = Recorder(options.log, options.images, options.status)
    Proxy.upstream = _address(options.upstream)
    server = Server(_address(options.listen), Proxy)
    print(f"proxy {options.listen} -> {options.upstream}", flush=True)
    server.serve_forever()


def _address(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    return host or "127.0.0.1", int(port)


if __name__ == "__main__":
    main()
