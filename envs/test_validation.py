"""Exercise the two validation controls without Docker or a cluster."""
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from envs.sandbox import ExecResult

from envs import runner


class ValidationTests(unittest.TestCase):
    def test_controls(self):
        passed = runner.Verdict(True, 1, "PASS", 0)
        failed = runner.Verdict(False, 0, "FAIL", 0)
        timeout = runner.Verdict(False, 0, "", 1, "verifier timed out")
        for baseline, reference, expected in [
            (failed, passed, True),
            (passed, passed, False),
            (failed, failed, False),
            (timeout, passed, False),
            (failed, timeout, False),
        ]:
            with (
                self.subTest(baseline=baseline, reference=reference),
                patch.object(runner, "open_sandbox", return_value=nullcontext()),
                patch.object(runner, "prepare"),
                patch.object(runner, "apply_oracle"),
                patch.object(runner, "verify", side_effect=[baseline, reference]),
            ):
                result = runner.validate(SimpleNamespace(id="k8s/example", family="k8s", path=Path(__file__).parent), "kind")
                self.assertEqual(result["ok"], expected)
                if timeout in (baseline, reference):
                    self.assertIn("timed out", result["error"])

    def test_wrong_repair_must_apply_and_be_rejected(self):
        task = SimpleNamespace(id="k8s/example", family="k8s", layout="ops", verify_timeout_s=10,
                               path=Path(__file__).parent / "tasks/k8s/config-secret-mounts")
        for apply_rc, verifier_rc, expected in [(0, 1, True), (0, 0, False), (1, 1, False), (0, 2, False)]:
            sandbox = Mock()
            sandbox.run_script.side_effect = [
                ExecResult("", rc, 0) for rc in [1, apply_rc, verifier_rc, 0, 0]
            ]
            with (
                self.subTest(apply=apply_rc, verify=verifier_rc),
                patch.object(runner, "open_sandbox", return_value=nullcontext(sandbox)) as opened,
                patch.object(runner, "prepare"),
            ):
                result = runner.validate(task, "kind")
                self.assertEqual(result["ok"], expected, result)
                if expected:
                    self.assertEqual(result["fixes"], {"wrong.sh": "rejected"})
                    self.assertEqual(opened.call_count, 3)
                else:
                    self.assertTrue(result["error"])
