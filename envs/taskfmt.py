"""Task format and loader for SWE-harness and terminal-bench-style ops tasks.

Two on-disk layouts load into one ``Task`` object.

1. Harbor layout (family ``swe``), the same as the repo's existing ``tasks/``::

       <task>/task.toml            # [metadata], [verifier], [agent], [environment]
       <task>/instruction.md
       <task>/environment/Dockerfile   (+ app/ build context; the buggy repo lands in /app)
       <task>/tests/test.sh        # hidden; writes /logs/verifier/reward.txt
       <task>/solution/solve.sh    # oracle

2. Ops layout (families ``k8s``, ``sysadmin``, ``docker``)::

       <task>/task.toml      # [task] family, title, difficulty, backend, images, expected_signals
       <task>/instruction.md # may use $NS for the k8s namespace
       <task>/setup.sh       # breaks the environment; run as root in the sandbox, then removed
       <task>/verify.sh      # hidden until the agent stops; exit 0 = pass
       <task>/solution.sh    # oracle fix, used by `envs.runner validate`
       <task>/files/         # optional; copied to /task in the sandbox before setup.sh
                             # (k8s: copied into the toolbox; manifests live here)

The agent never sees task.toml, verify.sh, solution.sh or tests/.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOTS = (REPO_ROOT / "tasks", REPO_ROOT / "envs" / "tasks")
FAMILIES = ("swe", "k8s", "sysadmin", "docker")
DEFAULT_BACKEND = {"swe": "docker", "sysadmin": "docker", "docker": "dind", "k8s": "kubeconfig"}


@dataclass
class Task:
    id: str  # "<family>/<slug>"; Harbor tasks keep their dir name as slug
    family: str
    title: str
    path: Path
    instruction: str
    layout: str  # "harbor" | "ops"
    difficulty: str = "medium"
    backend: str = "docker"
    image: str | None = None  # base image for docker sandboxes (ops layout)
    images: list[str] = field(default_factory=list)  # images to preload into dind / cluster
    expected_signals: list[str] = field(default_factory=list)  # k8s: what kmon should flag
    agent_timeout_s: float = 900.0
    verify_timeout_s: float = 180.0
    max_steps: int = 40
    tags: list[str] = field(default_factory=list)

    @property
    def slug(self) -> str:
        return self.id.split("/", 1)[1]

    def render_instruction(self, namespace: str | None = None) -> str:
        text = self.instruction
        if namespace:
            text = text.replace("$NS", namespace)
        return text.strip() + "\n"

    def file(self, rel: str) -> Path:
        return self.path / rel


def _read_toml(p: Path) -> dict:
    with p.open("rb") as f:
        return tomllib.load(f)


def load_task(task_dir: Path) -> Task:
    task_dir = Path(task_dir).resolve()
    meta = _read_toml(task_dir / "task.toml")
    instruction = (task_dir / "instruction.md").read_text(encoding="utf-8")
    # Drop the Harbor canary comment line from what the agent sees.
    instruction = "\n".join(l for l in instruction.splitlines() if "harbor-canary" not in l)

    if (task_dir / "environment" / "Dockerfile").exists() and (task_dir / "tests" / "test.sh").exists():
        md = meta.get("metadata", {})
        title = next((l.lstrip("# ").strip() for l in instruction.splitlines() if l.startswith("#")), task_dir.name)
        return Task(
            id=f"swe/{task_dir.name}",
            family="swe",
            title=title,
            path=task_dir,
            instruction=instruction,
            layout="harbor",
            difficulty=md.get("difficulty", "medium"),
            backend="docker",
            agent_timeout_s=float(meta.get("agent", {}).get("timeout_sec", 1800.0)),
            verify_timeout_s=float(meta.get("verifier", {}).get("timeout_sec", 180.0)),
            tags=list(md.get("tags", [])),
        )

    t = meta.get("task", {})
    family = t["family"]
    if family not in FAMILIES:
        raise ValueError(f"{task_dir}: unknown family {family!r}")
    for required in ("setup.sh", "verify.sh", "solution.sh"):
        if not (task_dir / required).exists():
            raise ValueError(f"{task_dir}: missing {required}")
    return Task(
        id=f"{family}/{task_dir.name}",
        family=family,
        title=t.get("title", task_dir.name),
        path=task_dir,
        instruction=instruction,
        layout="ops",
        difficulty=t.get("difficulty", "medium"),
        backend=t.get("backend", DEFAULT_BACKEND[family]),
        image=t.get("image"),
        images=list(t.get("images", [])),
        expected_signals=list(t.get("expected_signals", [])),
        agent_timeout_s=float(t.get("agent_timeout_sec", 900.0)),
        verify_timeout_s=float(t.get("verify_timeout_sec", 180.0)),
        max_steps=int(t.get("max_steps", 40)),
        tags=list(t.get("tags", [])),
    )


def discover(roots: tuple[Path, ...] | list[Path] = DEFAULT_ROOTS) -> list[Task]:
    tasks: list[Task] = []
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        for toml in sorted(root.rglob("task.toml")):
            if _read_toml(toml).get("metadata", {}).get("docker_free_only"):
                continue  # needs environment/setup.sh on the host (and maybe a host-local service); no Docker backend
            tasks.append(load_task(toml.parent))
    ids = [t.id for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate task ids: {sorted(dupes)}")
    return tasks


def select(tasks: list[Task], families: list[str] | None = None, ids: list[str] | None = None) -> list[Task]:
    out = tasks
    if families:
        out = [t for t in out if t.family in families]
    if ids:
        wanted = set(ids)
        out = [t for t in out if t.id in wanted or t.slug in wanted]
    return out
