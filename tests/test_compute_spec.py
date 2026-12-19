"""Offline tests for scripts/compute (docs/COMPUTE_ABSTRACTION.md): JobSpec validation and Storage.
No network, no cloud provider, nothing is launched."""
from __future__ import annotations

import socket
from pathlib import Path
from unittest import mock

import pytest

from scripts.compute.spec import (CodeRef, GpuSpec, JobSpec, MountedDirStorage, ModalVolumeStorage, SpecError, Storage,
                                  StorageError, StorageMount, StorageUsage, sha256_file)

SHA = "a" * 40


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


def spec(**kw):
    base = dict(name="r1", toolchain="img", gpu=GpuSpec("H200"), cap_minutes=75, max_dollars=8.0, entry=("bash", "x.sh"),
                code=CodeRef(sha=SHA))
    base.update(kw)
    return JobSpec(**base)


# ------------------------------------------------------------------ JobSpec
def test_valid_spec_passes():
    assert spec().validate().name == "r1"


@pytest.mark.parametrize("kw,msg", [
    ({"name": "bad name"}, "name"), ({"toolchain": ""}, "toolchain"), ({"cap_minutes": 0}, "cap_minutes"),
    ({"cap_minutes": 1441}, "cap_minutes"), ({"cap_minutes": True}, "cap_minutes"), ({"cap_minutes": 1.5}, "cap_minutes"),
    ({"max_dollars": 0}, "max_dollars"), ({"max_dollars": float("nan")}, "max_dollars"), ({"entry": ()}, "entry"),
    ({"gpu": GpuSpec("H200", 9)}, "gpu.count"), ({"code": CodeRef(sha="abc")}, "40-hex"),
    ({"code": CodeRef(kind="ftp", sha=SHA)}, "kind"), ({"secrets": ("a b",)}, "secret name"),
    ({"env": {"lower": "x"}}, "env name"),
])
def test_invalid_specs_are_refused(kw, msg):
    with pytest.raises(SpecError, match=msg):
        spec(**kw).validate()


@pytest.mark.parametrize("key", ["HF_TOKEN", "GH_TOKEN", "RUNPOD_API_KEY", "MODAL_TOKEN_SECRET", "DB_PASSWORD"])
def test_credential_looking_env_is_refused(key):
    with pytest.raises(SpecError, match="credential"):
        spec(env={key: "x"}).validate()


def test_placeholders_do_not_belong_in_env():
    with pytest.raises(SpecError, match="placeholders"):
        spec(env={"FOO": "{{ RUNPOD_SECRET_x }}"}).validate()


def test_local_code_needs_no_sha():
    spec(code=CodeRef(kind="local")).validate()


# ------------------------------------------------------------------ Storage
def test_mounted_dir_roundtrip_and_verified_put(tmp_path):
    st = MountedDirStorage(tmp_path / "vol", quota_bytes=1000)
    f = tmp_path / "a.txt"
    f.write_text("hello")
    st.put(f, "runs/r1/a.txt")
    out = tmp_path / "back.txt"
    st.get("runs/r1/a.txt", out)
    assert out.read_text() == "hello"
    assert [e.path for e in st.ls("runs/r1")] == ["runs/r1/a.txt"]
    assert st.usage() == StorageUsage(5, 1000) and st.usage().free_bytes == 995
    st.commit()


def test_put_that_reads_back_wrong_raises(tmp_path, monkeypatch):
    """The silent-quota failure: the write 'succeeds' but the bytes are not there."""
    import shutil
    st = MountedDirStorage(tmp_path / "vol")
    f = tmp_path / "a.txt"
    f.write_text("hello")
    monkeypatch.setattr(shutil, "copyfile", lambda s, d: Path(d).write_bytes(b""))   # a full volume writes 0 bytes
    with pytest.raises(StorageError, match="read-back"):
        st.put(f, "x/a.txt")


def test_unknown_quota_fails_closed(tmp_path):
    st = MountedDirStorage(tmp_path)
    assert st.usage().quota_bytes is None and st.usage().free_bytes is None
    with pytest.raises(StorageError, match="cannot report quota"):
        st.require_free(1)
    MountedDirStorage(tmp_path, quota_bytes=100).require_free(100)
    with pytest.raises(StorageError, match="need 101"):
        MountedDirStorage(tmp_path, quota_bytes=100).require_free(101)


@pytest.mark.parametrize("bad", ["../x", "a/../../x"])
def test_remote_path_cannot_escape(tmp_path, bad):
    with pytest.raises(StorageError):
        MountedDirStorage(tmp_path).get(bad, tmp_path / "o")


class FakeVolume:
    """The shape of modal.Volume that ModalVolumeStorage uses (listdir, batch_upload, read_file, commit)."""
    def __init__(self):
        self.files, self.commits = {}, 0

    def batch_upload(self, force=False):
        vol = self

        class B:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def put_file(self, local, remote): vol.files[remote] = Path(local).read_bytes()
        return B()

    def commit(self): self.commits += 1
    def read_file(self, path): yield self.files[path]

    def listdir(self, path):
        pre = path.rstrip("/") + "/"
        return [mock.Mock(path=k.lstrip("/"), type="FILE", size=len(v)) for k, v in self.files.items() if k.startswith(pre)]


def test_modal_volume_storage_commits_and_verifies(tmp_path):
    vol = FakeVolume()
    st = ModalVolumeStorage(vol)
    f = tmp_path / "a.txt"
    f.write_text("hello")
    st.put(f, "runs/r1/a.txt")
    assert vol.commits == 1 and vol.files["/runs/r1/a.txt"] == b"hello"
    out = tmp_path / "o" / "a.txt"
    st.get("runs/r1/a.txt", out)
    assert out.read_text() == "hello"
    assert [(e.path, e.size) for e in st.ls("runs/r1")] == [("runs/r1/a.txt", 5)]
    st.commit()
    assert vol.commits == 2
    assert st.usage().free_bytes is None            # Modal documents no quota: unknown, never assumed
    with pytest.raises(StorageError):
        st.require_free(1)


def test_modal_put_detects_a_bad_read_back(tmp_path):
    vol = FakeVolume()
    vol.read_file = lambda path: iter([b""])
    f = tmp_path / "a.txt"
    f.write_text("hello")
    with pytest.raises(StorageError, match="read-back"):
        ModalVolumeStorage(vol).put(f, "a.txt")


def test_storage_is_abstract():
    with pytest.raises(TypeError):
        Storage()
