"""Exercise the two validation controls without Docker or a cluster."""
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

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
                result = runner.validate(SimpleNamespace(id="k8s/example"), "kind")
                self.assertEqual(result["ok"], expected)
                if timeout in (baseline, reference):
                    self.assertIn("timed out", result["error"])
