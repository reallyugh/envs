import os
from unittest.mock import patch

from wal_store import JournalStore


def test_delete_and_overwrite(tmp_path):
    wal = tmp_path / "store.wal"
    store = JournalStore(wal)
    store.set("x", 1)
    store.set("y", 2)
    store.set("x", 10)
    store.delete("y")
    store.delete("nonexistent")
    assert store.recover() == {"x": 10}


def test_truncated_tail_is_recovered_and_truncated(tmp_path):
    wal = tmp_path / "store.wal"
    store = JournalStore(wal)
    store.set("k1", "v1")
    good_size = wal.stat().st_size
    store.set("k2", "v2")
    raw = wal.read_bytes()
    # Chop off last 5 bytes of second record
    wal.write_bytes(raw[:-5])

    assert store.recover() == {"k1": "v1"}
    assert wal.stat().st_size == good_size

    # Subsequent appends should still work cleanly
    store.set("k3", "v3")
    assert store.recover() == {"k1": "v1", "k3": "v3"}


def test_corrupted_crc_stops_recovery_and_truncates(tmp_path):
    wal = tmp_path / "store.wal"
    store = JournalStore(wal)
    store.set("a", 1)
    good_size = wal.stat().st_size
    store.set("b", 2)
    raw = bytearray(wal.read_bytes())
    raw[-1] ^= 0xFF  # Corrupt payload byte
    wal.write_bytes(bytes(raw))

    assert store.recover() == {"a": 1}
    assert wal.stat().st_size == good_size


def test_compact_uses_atomic_replace_and_shrinks_file(tmp_path):
    wal = tmp_path / "store.wal"
    store = JournalStore(wal)
    for i in range(50):
        store.set("counter", i)
    store.set("temp", "gone")
    store.delete("temp")
    before = wal.stat().st_size

    replace_calls = []
    real_replace = os.replace

    def spy_replace(src, dst):
        replace_calls.append((str(src), str(dst)))
        return real_replace(src, dst)

    with patch("os.replace", side_effect=spy_replace):
        count = store.compact()

    assert count == 1
    assert len(replace_calls) == 1
    assert replace_calls[0][1] == str(wal)
    assert wal.stat().st_size < before
    assert store.recover() == {"counter": 49}
    # No stray temp files left behind
    assert [p.name for p in tmp_path.iterdir()] == ["store.wal"]
