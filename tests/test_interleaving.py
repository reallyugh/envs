from pi_coevolve.interleaving import cap_per_family, interleave_tasks_by_family, task_family


def test_task_family_extraction():
    assert task_family("repo_stream.chunked-parser") == "repo_stream"
    assert task_family("repo_fs.atomic-journal") == "repo_fs"
    assert task_family("termgrade-001") == "termgrade-001"


def test_cap_per_family():
    tasks = [f"repoA.t{i}" for i in range(5)] + ["repoB.t0", "repoB.t1"]
    capped = cap_per_family(tasks, max_per_family=2)
    assert capped == ["repoA.t0", "repoA.t1", "repoB.t0", "repoB.t1"]


def test_interleave_tasks_by_family_mixes_repos():
    tasks = [
        "repoA.t1",
        "repoA.t2",
        "repoA.t3",
        "repoB.t1",
        "repoB.t2",
        "termgrade_solo",
    ]
    ordered = interleave_tasks_by_family(tasks, max_per_family=40)
    # Round 1 picks one from each family (largest first: repoA, repoB, termgrade_solo)
    assert ordered[:3] == ["repoA.t1", "repoB.t1", "termgrade_solo"]
    assert ordered[3:5] == ["repoA.t2", "repoB.t2"]
    assert ordered[5] == "repoA.t3"
