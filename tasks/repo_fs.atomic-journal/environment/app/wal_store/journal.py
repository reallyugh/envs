"""Append-only write-ahead journal store."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from typing import Any

HEADER_FMT = ">II"
HEADER_SIZE = struct.calcsize(HEADER_FMT)


class JournalStore:
    """Buggy baseline WAL store."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _encode_record(self, record: dict[str, Any]) -> bytes:
        payload = json.dumps(record, sort_keys=True).encode("utf-8")
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        return struct.pack(HEADER_FMT, len(payload), crc) + payload

    def set(self, key: str, value: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as fh:
            fh.write(self._encode_record({"op": "set", "key": key, "value": value}))

    def delete(self, key: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("ab") as fh:
            fh.write(self._encode_record({"op": "del", "key": key}))

    def recover(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        data = self.path.read_bytes()
        offset = 0
        state: dict[str, Any] = {}
        while offset < len(data):
            # BUG 1: crashes on truncated header/payload and skips CRC check + truncation
            length, _crc = struct.unpack(HEADER_FMT, data[offset : offset + HEADER_SIZE])
            offset += HEADER_SIZE
            payload = data[offset : offset + length]
            offset += length
            rec = json.loads(payload.decode("utf-8"))
            if rec.get("op") == "set":
                state[rec["key"]] = rec["value"]
            # BUG 2: ignores "del" records
        return state

    def compact(self) -> int:
        state = self.recover()
        # BUG 3: non-atomic in-place overwrite
        with self.path.open("wb") as fh:
            for key in sorted(state):
                fh.write(self._encode_record({"op": "set", "key": key, "value": state[key]}))
        return len(state)
