from wal_store import JournalStore


def test_basic_set_and_recover(tmp_path):
    store = JournalStore(tmp_path / "wal.bin")
    store.set("a", 1)
    assert store.recover() == {"a": 1}
