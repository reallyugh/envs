"""Incremental HTTP/1.1 chunked transfer-encoding decoder."""

from __future__ import annotations


class ChunkedDecodeError(ValueError):
    """Raised when the chunked byte stream violates RFC 9112 framing."""


class ChunkedDecoder:
    """Buggy baseline decoder: fails on chunk extensions, split CRLFs, and trailers."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.done: bool = False
        self.trailers: dict[str, str] = {}

    def feed(self, data: bytes) -> bytes:
        if self.done:
            if data:
                raise ChunkedDecodeError("Received data after end of chunked stream")
            return b""

        self._buf.extend(data)
        out = bytearray()

        while not self.done:
            crlf = self._buf.find(b"\r\n")
            if crlf == -1:
                break
            size_line = bytes(self._buf[:crlf]).decode("ascii")
            # BUG 1: does not strip chunk extensions after ';'
            size = int(size_line, 16)
            if size == 0:
                # BUG 3: ignores trailer headers and marks done immediately
                del self._buf[: crlf + 2]
                self.done = True
                break

            # BUG 2: does not validate CRLF or preserve state cleanly when split
            total_needed = crlf + 2 + size + 2
            if len(self._buf) < total_needed:
                break
            chunk = self._buf[crlf + 2 : crlf + 2 + size]
            out.extend(chunk)
            del self._buf[:total_needed]

        return bytes(out)
