"""Where traces live on disk (or a mounted Google Drive) and how they're written.

Layout under a store root (for example /content/drive/MyDrive/demo-traces):

    <root>/INDEX.jsonl                                   one line per run event, append-only
    <root>/<family>/<source>/<model>/<run-id>/
        manifest.json                                    what the run is, counts, cost, sha256 of every file
        raw.jsonl.gz                                     every trajectory (schema traces/schema.py, v1)
        sft.jsonl.gz                                     verified passes only, chat format (after traces.filter)
        rl.jsonl.gz                                      token ids + rewards (traces.filter --rl, Tinker SDK runs)
        filter_report.json, run.json

<family> is swe | k8s | sysadmin | docker, or "mixed" when a run spans several. <model> is the
model id with "/" replaced by "__". Everything written goes through redact() first.

Reading needs only the standard library (see traces/STORAGE.md):

    import gzip, json
    rows = [json.loads(l) for l in gzip.open(path, "rt", encoding="utf-8")]
"""

from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable, Iterator

COMPRESS = ("gzip", "zstd", "none")
SUFFIX = {"gzip": ".gz", "zstd": ".zst", "none": ""}
MANIFEST_VERSION = 1
INDEX_NAME = "INDEX.jsonl"
REDACTED = "[REDACTED]"

# --------------------------------------------------------------------------- redaction

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),          # OpenAI / Anthropic style
    re.compile(r"\bhf_[A-Za-z0-9]{30,}"),                            # Hugging Face
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),                     # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),                     # AWS access key id
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                    # Slack
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                         # Google API key
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}"),                        # Google OAuth access token
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
]
# key=value / "key": "value" / Authorization: Bearer x  -> keep the name, drop the value
_ASSIGN = re.compile(
    r"(?i)((?:api[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret|auth[_-]?token|access[_-]?token|"
    r"refresh[_-]?token|password|passwd|bearer|x-api-key|authorization)[\"']?\s*[:=]?\s*[\"']?(?:bearer\s+)?)"
    r"([A-Za-z0-9._~+/=-]{12,})")
_SECRET_ENV = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)")


def env_secrets(environ: dict[str, str] | None = None) -> list[str]:
    """Values of env vars that look like secrets (TINKER_API_KEY, HF_TOKEN, ...), longest first."""
    environ = os.environ if environ is None else environ
    vals = {v for k, v in environ.items() if _SECRET_ENV.search(k) and v and len(v) >= 8}
    return sorted(vals, key=len, reverse=True)


class Redactor:
    def __init__(self, extra: Iterable[str] = (), environ: dict[str, str] | None = None):
        self.literals = [s for s in [*env_secrets(environ), *extra] if s]
        self.count = 0

    def text(self, s: str) -> str:
        n0 = self.count
        for lit in self.literals:
            if lit in s:
                self.count += s.count(lit)
                s = s.replace(lit, REDACTED)
        for p in _PATTERNS:
            s, n = p.subn(REDACTED, s)
            self.count += n
        s, n = _ASSIGN.subn(lambda m: m.group(1) + REDACTED, s)
        self.count += n
        if self.count != n0:
            s = s.replace(REDACTED + REDACTED, REDACTED)
        return s

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, dict):
            return {k: self(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self(v) for v in obj]
        return obj


# --------------------------------------------------------------------------- files

def jsonl_name(stem: str, compress: str) -> str:
    return f"{stem}.jsonl{SUFFIX[compress]}"


def _zstd():
    try:
        import zstandard  # noqa: PLC0415
    except ImportError as e:  # pragma: no cover - optional
        raise SystemExit("--compress zstd needs `pip install zstandard` (gzip needs nothing)") from e
    return zstandard


def open_text(path: str | Path, mode: str = "r"):
    """Open .jsonl, .jsonl.gz or .jsonl.zst as text. Modes r, w, a (a only for plain and gzip)."""
    p = str(path)
    if p.endswith(".gz"):
        return gzip.open(p, mode + "t", encoding="utf-8")
    if p.endswith(".zst"):
        z = _zstd()
        if mode == "r":
            return io.TextIOWrapper(z.ZstdDecompressor().stream_reader(open(p, "rb"), read_across_frames=True), encoding="utf-8")
        if mode == "w":
            return io.TextIOWrapper(z.ZstdCompressor(level=10).stream_writer(open(p, "wb")), encoding="utf-8")
        raise ValueError("append is not supported for .zst; write gzip and finalize() to zstd")
    return open(p, mode, encoding="utf-8")


def read_jsonl(path: str | Path) -> Iterator[dict]:
    with open_text(path) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def resolve(path: str | Path) -> Path:
    """Accept raw.jsonl, raw.jsonl.gz or raw.jsonl.zst, whichever exists."""
    p = Path(path)
    if p.exists():
        return p
    base = re.sub(r"\.(gz|zst)$", "", str(p))
    for suf in ("", ".gz", ".zst"):
        if Path(base + suf).exists():
            return Path(base + suf)
    return p


class JsonlAppender:
    """Crash-safe append: gzip members are appended one record at a time (still valid gzip).
    finalize() rewrites the file as a single stream in the chosen format and returns its path."""

    def __init__(self, directory: Path, stem: str, compress: str):
        self.dir, self.stem, self.compress = Path(directory), stem, compress
        self.records = 0
        self.path = self.dir / jsonl_name(stem, "none" if compress == "none" else "gzip")

    def write(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        if self.compress == "none":
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line)
        else:
            with gzip.open(self.path, "at", encoding="utf-8") as f:
                f.write(line)
        self.records += 1

    def finalize(self) -> Path | None:
        if not self.path.exists():
            return None
        if self.compress == "none":
            return self.path
        final = self.dir / jsonl_name(self.stem, self.compress)
        tmp = final.with_name(final.name.replace(".jsonl", ".tmp.jsonl"))  # keeps the .gz/.zst suffix
        with open_text(self.path) as src, open_text(tmp, "w") as dst:
            shutil.copyfileobj(src, dst)
        os.replace(tmp, final)
        if final != self.path:
            self.path.unlink()
        self.path = final
        return final


def file_entry(path: Path) -> dict[str, Any]:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    e: dict[str, Any] = {"sha256": h.hexdigest(), "bytes": path.stat().st_size}
    if ".jsonl" in path.name:
        e["records"] = sum(1 for _ in read_jsonl(path))
    return e


# --------------------------------------------------------------------------- layout, manifest, index

def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", model.replace("/", "__")) or "unknown"


def relpath_for(families: list[str], source: str, model: str, run_id: str) -> str:
    fam = families[0] if len(set(families)) == 1 else "mixed"
    return f"{fam}/{source}/{model_slug(model)}/{run_id}"


def git_sha(repo: Path | None = None) -> str | None:
    if os.environ.get("TRACES_GIT_SHA"):
        return os.environ["TRACES_GIT_SHA"]
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo or Path(__file__).parent, capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def write_json(path: Path, obj: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_manifest(run_dir: Path) -> dict | None:
    p = Path(run_dir) / "manifest.json"
    return json.loads(p.read_text()) if p.exists() else None


def refresh_files(manifest: dict, run_dir: Path) -> dict:
    files = {}
    for p in sorted(Path(run_dir).iterdir()):
        if p.is_file() and p.name != "manifest.json" and ".tmp" not in p.name:
            files[p.name] = file_entry(p)
    manifest["files"] = files
    manifest["updated_at"] = now_iso()
    return manifest


def store_root_of(run_dir: Path, manifest: dict) -> Path | None:
    rel = manifest.get("relpath")
    if not rel:
        return None
    root = Path(run_dir).resolve().parents[len(Path(rel).parts) - 1]
    return root if (root / INDEX_NAME).exists() or root.is_dir() else None


def append_index(root: Path, manifest: dict, event: str) -> None:
    line = {
        "run_id": manifest["run_id"], "relpath": manifest.get("relpath"), "event": event, "at": now_iso(),
        "schema_version": manifest.get("schema_version"), "model": manifest.get("model"), "provider": manifest.get("provider"),
        "source": manifest.get("source"), "families": manifest.get("families"),
        "trajectories": manifest.get("trajectories"), "passed": manifest.get("passed"),
        "sft_kept": (manifest.get("sft") or {}).get("kept"), "estimated_cost_usd": manifest.get("estimated_cost_usd"),
        "files": {k: v["sha256"] for k, v in manifest.get("files", {}).items()},
    }
    with open(Path(root) / INDEX_NAME, "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def read_index(root: Path) -> list[dict]:
    """Latest line per run_id wins."""
    p = Path(root) / INDEX_NAME
    latest: dict[str, dict] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                latest[r["run_id"]] = r
    return list(latest.values())
