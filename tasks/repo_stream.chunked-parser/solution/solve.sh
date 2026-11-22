#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
cat <<'EOF' > "${APP_DIR}/stream_codec/chunked.py"
"""Incremental HTTP/1.1 chunked transfer-encoding decoder."""

from __future__ import annotations


class ChunkedDecodeError(ValueError):
    """Raised when the chunked byte stream violates RFC 9112 framing."""


class ChunkedDecoder:
    """State-machine decoder supporting arbitrary splits, extensions, and trailers."""

    _STATE_SIZE = 0
    _STATE_DATA = 1
    _STATE_DATA_CRLF = 2
    _STATE_TRAILERS = 3
    _STATE_DONE = 4

    def __init__(self) -> None:
        self._buf = bytearray()
        self._state = self._STATE_SIZE
        self._remaining = 0
        self.done: bool = False
        self.trailers: dict[str, str] = {}

    def feed(self, data: bytes) -> bytes:
        if self.done:
            if data:
                raise ChunkedDecodeError("Received data after end of chunked stream")
            return b""

        if data:
            self._buf.extend(data)
        out = bytearray()

        while True:
            if self._state == self._STATE_SIZE:
                crlf = self._buf.find(b"\r\n")
                if crlf == -1:
                    break
                raw_line = bytes(self._buf[:crlf])
                del self._buf[: crlf + 2]
                try:
                    line = raw_line.decode("ascii")
                except UnicodeDecodeError as exc:
                    raise ChunkedDecodeError("Non-ASCII chunk size line") from exc
                size_part = line.split(";", 1)[0].strip()
                if not size_part:
                    raise ChunkedDecodeError("Empty chunk size")
                try:
                    size = int(size_part, 16)
                except ValueError as exc:
                    raise ChunkedDecodeError(f"Invalid hex chunk size: {size_part!r}") from exc
                if size < 0:
                    raise ChunkedDecodeError("Negative chunk size")
                if size == 0:
                    self._state = self._STATE_TRAILERS
                else:
                    self._remaining = size
                    self._state = self._STATE_DATA

            elif self._state == self._STATE_DATA:
                if not self._buf:
                    break
                take = min(len(self._buf), self._remaining)
                out.extend(self._buf[:take])
                del self._buf[:take]
                self._remaining -= take
                if self._remaining == 0:
                    self._state = self._STATE_DATA_CRLF

            elif self._state == self._STATE_DATA_CRLF:
                if len(self._buf) < 2:
                    break
                if self._buf[:2] != b"\r\n":
                    raise ChunkedDecodeError("Missing CRLF after chunk payload")
                del self._buf[:2]
                self._state = self._STATE_SIZE

            elif self._state == self._STATE_TRAILERS:
                crlf = self._buf.find(b"\r\n")
                if crlf == -1:
                    break
                raw_line = bytes(self._buf[:crlf])
                del self._buf[: crlf + 2]
                if raw_line == b"":
                    self._state = self._STATE_DONE
                    self.done = True
                    if self._buf:
                        raise ChunkedDecodeError("Trailing bytes after final CRLF")
                    break
                try:
                    line = raw_line.decode("latin-1")
                except UnicodeDecodeError as exc:
                    raise ChunkedDecodeError("Invalid trailer line encoding") from exc
                if ":" not in line:
                    raise ChunkedDecodeError(f"Malformed trailer header: {line!r}")
                name, value = line.split(":", 1)
                key = name.strip().lower()
                if not key:
                    raise ChunkedDecodeError("Empty trailer header name")
                self.trailers[key] = value.strip()

            else:
                break

        return bytes(out)
EOF
