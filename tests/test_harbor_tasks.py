import json
from pathlib import Path

from pi_coevolve.config import load_recipe_config
from pi_coevolve.validation import discover_harbor_tasks, validate_harbor_task

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_all_harbor_tasks_pass_local_semantic_validation():
    tasks = discover_harbor_tasks(REPO_ROOT / "tasks")
    assert len(tasks) == 4
    for tdir in tasks:
        res = validate_harbor_task(tdir, backend="local")
        assert res.passed, f"{tdir.name} failed validation: {res.errors} rewards={res.rewards}"
        assert res.rewards["oracle_1"] == 1.0
        assert res.rewards["noop"] == 0.0
        assert res.rewards["canary"] == 0.0
        assert res.rewards["oracle_2"] == 1.0


def test_configs_and_colab_notebook_are_valid():
    for name in ("qwen38_27b_pi_grpo.yaml", "colab_single_gpu.yaml", "colab_t4_smoke.yaml"):
        cfg = load_recipe_config(REPO_ROOT / "configs" / name)
        assert cfg.model["name"]
        assert cfg.harness["name"] == "pi"
        assert cfg.harness["api_dialect"] == "openai-completions"

    nb = json.loads((REPO_ROOT / "notebooks" / "colab_qwen38_27b_pi_coevolve.ipynb").read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) >= 6
