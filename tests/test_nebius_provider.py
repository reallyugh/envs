"""Offline tests for the Nebius provider, the SigV4 presigner and the shared cost guard (scripts/nebius, scripts/compute).
No network, no `nebius` CLI, no VM: the CLI is a fake runner."""
from __future__ import annotations

import datetime as dt
import json
import socket
import subprocess

import pytest

from scripts.compute.provider import BudgetError, CostPlan, JobHandle, Price, PriceUnavailable, check_budget
from scripts.compute.spec import CodeRef, GpuSpec, JobSpec
from scripts.nebius import s3presign as s3
from scripts.nebius.provider import LaunchUnresolved, NebiusProvider, NebiusTarget

SHA = "c" * 40


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "getaddrinfo", deny)


class FakeCli:
    """Records argv; answers `create` with an instance id and `get` with a state."""

    def __init__(self, create_stdout=None, by_name: dict | None = None):
        self.calls: list[list[str]] = []
        self.states: dict[str, str] = {}
        self.create_stdout = create_stdout          # None: the normal JSON with metadata.id
        self.by_name = by_name or {}                 # instance name -> id that `get-by-name` finds

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        verb = argv[3] if len(argv) > 3 else ""
        out, rc, err = "", 0, ""
        if verb == "create":
            self.states["computeinstance-1"] = "RUNNING"
            out = json.dumps({"metadata": {"id": "computeinstance-1"}}) if self.create_stdout is None else self.create_stdout
        elif verb == "get-by-name":
            name = argv[argv.index("--name") + 1]
            if name in self.by_name:
                out = json.dumps({"metadata": {"id": self.by_name[name]}, "status": {"state": "RUNNING"}})
            else:
                rc, err = 1, f"rpc error: NotFound: instance {name} not found"
        elif verb == "get":
            iid = argv[argv.index("--id") + 1]
            if iid in self.states:
                out = json.dumps({"metadata": {"id": iid}, "status": {"state": self.states[iid]}})
            else:
                rc, err = 1, f"rpc error: NotFound: instance {iid} not found"
        elif verb in ("stop", "delete"):
            iid = argv[argv.index("--id") + 1]
            if verb == "stop":
                self.states[iid] = "STOPPED"
            else:
                self.states.pop(iid, None)
        return subprocess.CompletedProcess(argv, rc, out, err)


# -- SigV4 presigning ----------------------------------------------------------------------------------------------------------
def test_presign_matches_aws_documentation_example():
    # "Authenticating Requests: Using Query Parameters (AWS Signature Version 4)", Amazon S3 API reference: GET test.txt from
    # examplebucket, 2013-05-24, 86400 s. The documented example credentials, assembled at runtime.
    creds = s3.Credentials("AKIA" + "IOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/" + "bPxRfiCYEXAMPLEKEY")
    url = s3.presign("GET", "https://s3.amazonaws.com", "examplebucket", "test.txt", creds, region="us-east-1", expires=86400,
                     now=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc), host_style="virtual")
    assert url.startswith("https://examplebucket.s3.amazonaws.com/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256")
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_presign_limits_and_redaction():
    creds = s3.Credentials("id", "zzsecretvaluezz")
    with pytest.raises(ValueError):
        s3.presign("GET", "https://storage.eu-north1.nebius.cloud", "b", "k", creds, region="eu-north1", expires=8 * 86400)
    with pytest.raises(ValueError):
        s3.presign("GET", "https://storage.eu-north1.nebius.cloud", "b", "../k", creds, region="eu-north1", expires=60)
    url = s3.presign("PUT", "https://storage.eu-north1.nebius.cloud", "b", "runs/x/snap-a.tgz", creds, region="eu-north1",
                     expires=60)
    assert url.startswith("https://storage.eu-north1.nebius.cloud/b/runs/x/snap-a.tgz?")
    assert s3.redact_url(url) == "https://storage.eu-north1.nebius.cloud/b/runs/x/snap-a.tgz?<presigned>"
    assert "zzsecretvaluezz" not in repr(creds)


def test_http_error_hides_the_query_string():
    def urlopen(req, timeout=None):
        raise OSError("boom " + req.full_url)
    with pytest.raises(s3.HttpError) as e:
        s3.http("GET", "https://h/b/k?X-Amz-Signature=deadbeef", urlopen=urlopen)
    assert "deadbeef" not in str(e.value)


def test_credentials_from_env_or_aws_profile(tmp_path):
    assert s3.load_credentials({"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b"}).access_key == "a"
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "credentials").write_text("[p]\naws_access_key_id = x\naws_secret_access_key = y\n")
    assert s3.load_credentials({}, profile="p", home=tmp_path).secret_key == "y"
    with pytest.raises(RuntimeError, match="no object storage key"):
        s3.load_credentials({}, profile="missing", home=tmp_path)


# -- command construction --------------------------------------------------------------------------------------------------------
def provider(cli=None, **kw):
    t = NebiusTarget(project_id="project-e00x", subnet_id="vpcsubnet-e00y", pricing_policy_id="pricingpolicy-1",
                     max_gpu_price=1.3, **kw)
    return NebiusProvider(t, runner=cli or FakeCli())


def test_create_argv_preemptible_h100_cuda13():
    argv = provider().create_argv("job-x", "#cloud-config\nsecret-ish\n")
    a = " ".join(argv)
    for flag, value in (("--resources-platform", "gpu-h100-sxm"), ("--resources-preset", "1gpu-16vcpu-200gb"),
                        ("--boot-disk-managed-disk-source-image-family-image-family", "ubuntu24.04-cuda13.0"),
                        ("--preemptible-on-preemption", "stop"), ("--recovery-policy", "fail"),
                        ("--spot-pricing-policy-id", "pricingpolicy-1"), ("--parent-id", "project-e00x"),
                        ("--boot-disk-managed-disk-size-gibibytes", "200")):
        assert argv[argv.index(flag) + 1] == value
    assert "--follows-spot-price" not in a
    nics = json.loads(argv[argv.index("--network-interfaces") + 1])
    assert nics[0]["subnet_id"] == "vpcsubnet-e00y" and "public_ip_address" in nics[0]
    shown = NebiusProvider.printable(argv)
    assert "secret-ish" not in " ".join(shown) and "bytes" in shown[shown.index("--cloud-init-user-data") + 1]


def test_on_demand_has_no_preemptible_flags_and_list_price():
    p = NebiusProvider(NebiusTarget(project_id="p", subnet_id="s", on_demand=True), runner=FakeCli())
    argv = p.create_argv("job-x", "u")
    assert "--preemptible-on-preemption" not in argv and p.price().gpu_hour == 4.50


def test_target_problems():
    assert any("pricing-policy" in x for x in NebiusTarget(project_id="p", subnet_id="s").problems())
    assert any("max-gpu-price" in x for x in NebiusTarget(project_id="p", subnet_id="s", pricing_policy_id="x").problems())
    assert NebiusTarget(project_id="p", subnet_id="s", pricing_policy_id="x", max_gpu_price=1.0).problems() == []
    with pytest.raises(PriceUnavailable):
        NebiusProvider(NebiusTarget(project_id="p", subnet_id="s"), runner=FakeCli()).price()


def test_launch_status_stop_delete_with_a_fake_cli():
    cli = FakeCli()
    p = provider(cli)
    job = JobSpec(name="job-x", toolchain="img", gpu=GpuSpec("gpu-h100-sxm"), cap_minutes=60, max_dollars=5.0,
                  entry=("bash", "run.sh"), code=CodeRef(sha=SHA))
    h = p.launch(job, deadline_epoch=1_800_000_000, user_data="#cloud-config\n")
    assert h == JobHandle("nebius", "computeinstance-1", "job-x", 1_800_000_000)
    assert p.status(h).state == "RUNNING"
    assert p.stop(h).state == "STOPPED"
    assert p.delete(h).state == "MISSING"
    assert [c[3] for c in cli.calls] == ["create", "get", "stop", "get", "delete", "get"]


# -- cost guard ---------------------------------------------------------------------------------------------------------------
def plan(hours, price, prior=0.0, max_dollars=20.0, credit=100.0, headroom=5.0, bounded=True):
    return CostPlan(hours=hours, gpu_count=1, price=Price(price, 0.118 / 730, "test", bounded), disk_gib=200, stopped_hours=24,
                    prior_dollars=prior, max_dollars=max_dollars, credit=credit, headroom=headroom)


def test_cost_guard():
    ok = check_budget(plan(14, 1.30))
    assert 18 < ok.total_dollars < 20
    with pytest.raises(BudgetError, match="above --max-dollars"):
        check_budget(plan(14, 1.50))
    with pytest.raises(BudgetError, match="above --max-dollars"):
        check_budget(plan(10, 1.30, prior=8.0))               # earlier launches count
    with pytest.raises(BudgetError, match="leaves less than"):
        check_budget(plan(1, 1.0, max_dollars=95.5))          # the headroom of the credit stays unspent
    check_budget(plan(1, 1.0, max_dollars=95.0))
    with pytest.raises(PriceUnavailable):
        check_budget(plan(1, 1.0, bounded=False))


# -- launch safety: the priced configuration is the launched one, and a launch never returns without an instance id ----------
def job(gpu=GpuSpec("gpu-h100-sxm"), name="job-x"):
    return JobSpec(name=name, toolchain="img", gpu=gpu, cap_minutes=60, max_dollars=5.0, entry=("bash", "run.sh"),
                   code=CodeRef(sha=SHA))


def test_on_demand_price_is_refused_for_an_unpriced_platform_or_preset():
    for kw in ({"platform": "gpu-h200-sxm"}, {"preset": "8gpu-128vcpu-1600gb"}):
        t = NebiusTarget(project_id="p", subnet_id="s", on_demand=True, **kw)
        with pytest.raises(PriceUnavailable):
            NebiusProvider(t, runner=FakeCli()).price()
        assert any("no on-demand price" in x for x in t.problems())
    with pytest.raises(PriceUnavailable, match="GPU count"):
        provider(preset="custom-preset").price()


def test_launch_refuses_a_job_that_differs_from_the_priced_target():
    cli = FakeCli()
    for gpu in (GpuSpec("gpu-h200-sxm"), GpuSpec("gpu-h100-sxm", 2)):
        with pytest.raises(PriceUnavailable, match="unpriced configuration"):
            provider(cli).launch(job(gpu), deadline_epoch=1, user_data="u")
    assert cli.calls == []                                   # refused before any create


@pytest.mark.parametrize("stdout", ["", "not json", "[]", json.dumps({"metadata": {}}), json.dumps({"metadata": None}),
                                    json.dumps({"metadata": {"id": 7}})])
def test_create_without_a_readable_id_is_reconciled_by_name(stdout):
    cli = FakeCli(create_stdout=stdout, by_name={"job-x": "computeinstance-9"})
    h = provider(cli).launch(job(), deadline_epoch=1, user_data="u")
    assert h.id == "computeinstance-9" and [c[3] for c in cli.calls] == ["create", "get-by-name"]


@pytest.mark.parametrize("stdout", ["", "not json", json.dumps({"metadata": {}})])
def test_create_without_an_id_that_cannot_be_reconciled_is_an_explicit_unresolved_launch(stdout):
    cli = FakeCli(create_stdout=stdout)
    with pytest.raises(LaunchUnresolved) as e:
        provider(cli).launch(job(), deadline_epoch=1, user_data="u")
    assert e.value.name == "job-x" and "billing" in str(e.value)


def test_matching_but_unpriced_on_demand_pair_makes_zero_runner_calls():
    cli = FakeCli()
    p = NebiusProvider(NebiusTarget(project_id="p", subnet_id="s", on_demand=True, platform="gpu-h200-sxm"), runner=cli)
    with pytest.raises(PriceUnavailable, match="no on-demand price"):
        p.launch(job(GpuSpec("gpu-h200-sxm")), deadline_epoch=1, user_data="u")
    assert cli.calls == []


def test_validate_launchable_is_what_price_returns():
    p = provider()
    assert p.validate_launchable(GpuSpec("gpu-h100-sxm")) == p.price()
    with pytest.raises(PriceUnavailable, match="unpriced configuration"):
        p.validate_launchable(GpuSpec("gpu-h100-sxm", 8))


def test_a_lookup_timeout_after_create_is_still_an_unresolved_launch_with_the_name():
    cli = FakeCli(create_stdout="")

    def runner(argv):
        if argv[3] == "get-by-name":
            raise subprocess.TimeoutExpired(argv, 900)
        return cli(argv)
    with pytest.raises(LaunchUnresolved) as e:
        provider(runner).launch(job(), deadline_epoch=1, user_data="u")
    assert e.value.name == "job-x"



@pytest.mark.parametrize("err", ['Error: unknown command "get-by-name" for "nebius compute instance"',
                                 "rpc error: NotFound: project project-e00x not found", "rpc error: Unauthenticated"])
def test_only_an_instance_specific_not_found_counts_as_missing(err):
    def runner(argv):
        return subprocess.CompletedProcess(list(argv), 1, "", err)
    assert provider(runner).resolve_instance("job-x").state == "UNRESOLVED"
    calls = []

    def create_then_fail(argv):
        calls.append(list(argv))
        if argv[3] == "create":
            return subprocess.CompletedProcess(list(argv), 0, "{}", "")
        return subprocess.CompletedProcess(list(argv), 1, "", err)
    with pytest.raises(LaunchUnresolved):
        provider(create_then_fail).launch(job(), deadline_epoch=1, user_data="u")
    assert [c[3] for c in calls] == ["create", "get-by-name"]


def test_an_instance_specific_not_found_is_missing():
    def runner(argv):
        return subprocess.CompletedProcess(list(argv), 1, "", "rpc error: NotFound: instance job-x not found")
    assert provider(runner).resolve_instance("job-x").state == "MISSING"
