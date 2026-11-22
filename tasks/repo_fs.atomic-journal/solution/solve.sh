#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
cat <<'EOF' > "${APP_DIR}/wal_store/journal.py"
"""Append-only crash-consistent write-ahead journal store."""

from __future__ import annotations

import json
import os
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Any

HEADER_FMT = ">II"
HEADER_SIZE = struct.calcsize(HEADER_FMT)


class JournalStore:
    """Crash-consistent WAL store with CRC verification, tail truncation, and atomic compaction."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _encode_record(self, record: dict[str, Any]) -> bytes:
        payload = json.dumps(record, sort_keys=True).encode("utf-8")
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        return struct.pack(HEADER_FMT, len(payload), crc) + payload

    def _append_record(self, record: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        encoded = self._encode_record(record)
        with self.path.open("ab") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())

    def set(self, key: str, value: Any) -> None:
        self._append_record({"op": "set", "key": key, "value": value})

    def delete(self, key: str) -> None:
        self._append_record({"op": "del", "key": key})

    def recover(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}

        data = self.path.read_bytes()
        offset = 0
        valid_offset = 0
        state: dict[str, Any] = {}

        while offset < len(data):
            if offset + HEADER_SIZE > len(data):
                break
            length, expected_crc = struct.unpack(HEADER_FMT, data[offset : offset + HEADER_SIZE])
            payload_start = offset + HEADER_SIZE
            payload_end = payload_start + length
            if payload_end > len(data):
                break
            payload = data[payload_start:payload_end]
            actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
            if actual_crc != expected_crc:
                break
            try:
                rec = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                break
            if not isinstance(rec, dict) or "op" not in rec or "key" not in rec:
                break

            op = rec["op"]
            if op == "set":
                state[rec["key"]] = rec.get("value")
            elif op == "del":
                state.pop(rec["key"], None)
            else:
                break

            offset = payload_end
            valid_offset = payload_end

        if valid_offset < len(data):
            with self.path.open("r+b") as fh:
                fh.truncate(valid_offset)
                fh.flush()
                os.fsync(fh.fileno())

        return state

    def compact(self) -> int:
        state = self.recover()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                for key in sorted(state):
                    fh.write(self._encode_record({"op": "set", "key": key, "value": state[key]}))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return len(state)
EOF
