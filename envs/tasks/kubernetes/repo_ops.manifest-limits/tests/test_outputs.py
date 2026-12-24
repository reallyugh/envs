import copy

from kubelint import check, check_all, fix

DEFAULTS = {"limits": {"cpu": "500m", "memory": "256Mi"}, "requests": {"cpu": "100m", "memory": "128Mi"}}
FULL = {"limits": {"cpu": "1", "memory": "1Gi"}, "requests": {"cpu": "1", "memory": "1Gi"}}


def deploy():
    return {"kind": "Deployment", "metadata": {"name": "web"}, "spec": {"template": {"spec": {
        "containers": [
            {"name": "app", "resources": {"limits": {"cpu": "2"}}, "readinessProbe": {"httpGet": {"path": "/"}}},
            {"name": "sidecar", "resources": copy.deepcopy(FULL)},
        ],
        "initContainers": [{"name": "migrate"}],
    }}}}


def cron():
    return {"kind": "CronJob", "metadata": {"name": "nightly"}, "spec": {"schedule": "0 3 * * *", "jobTemplate": {"spec": {"template": {"spec": {
        "containers": [{"name": "run", "resources": {"requests": {"cpu": "1", "memory": "1Gi"}}}]}}}}}}


def test_deployment_messages():
    assert check(deploy()) == [
        "Deployment/web app: missing limits.memory",
        "Deployment/web app: missing requests.cpu",
        "Deployment/web app: missing requests.memory",
        "Deployment/web sidecar: missing readinessProbe",
        "Deployment/web migrate: missing limits.cpu",
        "Deployment/web migrate: missing limits.memory",
        "Deployment/web migrate: missing requests.cpu",
        "Deployment/web migrate: missing requests.memory",
    ]


def test_cronjob_nesting_and_no_probe():
    assert check(cron()) == [
        "CronJob/nightly run: missing limits.cpu",
        "CronJob/nightly run: missing limits.memory",
    ]


def test_job_pod_replicaset():
    job = {"kind": "Job", "metadata": {"name": "j"}, "spec": {"template": {"spec": {"containers": [{"name": "c", "resources": copy.deepcopy(FULL)}]}}}}
    pod = {"kind": "Pod", "metadata": {"name": "p"}, "spec": {"containers": [{"name": "c", "resources": copy.deepcopy(FULL)}]}}
    rs = {"kind": "ReplicaSet", "metadata": {"name": "r"}, "spec": {"template": {"spec": {"containers": [{"name": "c", "resources": copy.deepcopy(FULL)}]}}}}
    assert check(job) == []
    assert check(pod) == []
    assert check(rs) == ["ReplicaSet/r c: missing readinessProbe"]


def test_check_all_skips_none():
    assert check_all([None, {"kind": "Service", "metadata": {"name": "s"}}, cron()]) == check(cron())


def test_fix_fills_without_mutating():
    original = deploy()
    snap = copy.deepcopy(original)
    fixed = fix(original, DEFAULTS)
    assert original == snap
    spec = fixed["spec"]["template"]["spec"]
    assert spec["containers"][0]["resources"] == {"limits": {"cpu": "2", "memory": "256Mi"}, "requests": {"cpu": "100m", "memory": "128Mi"}}
    assert spec["containers"][1]["resources"] == FULL
    assert spec["initContainers"][0]["resources"] == DEFAULTS
    assert "readinessProbe" not in spec["containers"][1]
    assert check(fixed) == ["Deployment/web sidecar: missing readinessProbe"]


def test_fix_cronjob_and_defaults_not_shared():
    fixed = fix(cron(), DEFAULTS)
    assert check(fixed) == []
    res = fixed["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["resources"]
    res["limits"]["cpu"] = "9"
    assert DEFAULTS["limits"]["cpu"] == "500m"


def zeros():
    return {"kind": "Deployment", "metadata": {"name": "z"}, "spec": {"template": {"spec": {
        "containers": [{"name": "app", "readinessProbe": {"exec": {"command": ["true"]}},
                        "resources": {"limits": {"cpu": 0, "memory": "0"}, "requests": {"cpu": "0", "memory": None}}}],
        "initContainers": [{"name": "init", "resources": {"limits": {"cpu": 0}, "requests": {"cpu": 0, "memory": 0}}}],
    }}}}


def test_check_zero_values_count_as_set():
    assert check(zeros()) == [
        "Deployment/z app: missing requests.memory",
        "Deployment/z init: missing limits.memory",
    ]


def test_fix_keeps_zero_values():
    fixed = fix(zeros(), DEFAULTS)
    spec = fixed["spec"]["template"]["spec"]
    assert spec["containers"][0]["resources"] == {"limits": {"cpu": 0, "memory": "0"}, "requests": {"cpu": "0", "memory": "128Mi"}}
    assert spec["initContainers"][0]["resources"] == {"limits": {"cpu": 0, "memory": "256Mi"}, "requests": {"cpu": 0, "memory": 0}}
    assert check(fixed) == []
