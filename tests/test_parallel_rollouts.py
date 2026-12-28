"""Regression checks for bounded rollout scheduling and concurrent capture sessions."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request

from pi_coevolve.capture_proxy import CaptureProxyServer, CapturedTurn
from pi_coevolve.colab_sandbox import ColabRolloutRecord


DRIVER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "coevolve_loop.py"
spec = importlib.util.spec_from_file_location("coevolve_loop", DRIVER_PATH)
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)


def record(task_dir, task_index, rollout_index, **kwargs):
    return ColabRolloutRecord(
        task_name=task_dir.name,
        task_index=task_index,
        rollout_index=rollout_index,
        session_id=f"{task_index}-{rollout_index}",
        env_reward=1.0,
        shaped_reward=1.0,
        tool_call_count=2,
        blocked_tool_call_count=0,
        timed_out=False,
    )


class ParallelRolloutTests(unittest.TestCase):
    def test_bounded_parallelism_flushes_completed_rows_before_slow_attempt_finishes(self):
        release_slow = threading.Event()
        first_pair = threading.Barrier(2)
        lock = threading.Lock()
        active = peak = 0

        def rollout(**kwargs):
            nonlocal active, peak
            index = kwargs["rollout_index"]
            with lock:
                active += 1
                peak = max(active, peak)
            try:
                if index < 2:
                    first_pair.wait(timeout=5)
                if index == 0:
                    if not release_slow.wait(timeout=5):
                        raise RuntimeError("test did not release the first attempt")
                return record(**kwargs)
            finally:
                with lock:
                    active -= 1

        with tempfile.TemporaryDirectory() as temp, patch.object(driver, "run_colab_pi_rollout", rollout):
            path = Path(temp) / "traces.jsonl"
            with ThreadPoolExecutor(max_workers=1) as coordinator:
                result = coordinator.submit(driver.collect_rollouts, [Path("a")], 6, 2, path)
                try:
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        if path.exists() and path.read_text().strip():
                            break
                        time.sleep(0.01)
                    rows_on_disk = [json.loads(line) for line in path.read_text().splitlines()]
                    self.assertTrue(rows_on_disk)
                    self.assertNotIn(0, [row["rollout_index"] for row in rows_on_disk])
                    self.assertFalse(result.done())
                finally:
                    release_slow.set()
                rows = result.result(timeout=5)
            self.assertEqual(peak, 2)
            self.assertEqual([row["rollout_index"] for row in rows], list(range(6)))
            self.assertEqual(len(path.read_text().splitlines()), 6)

    def test_serial_mode_preserves_task_and_rollout_indices(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(driver, "run_colab_pi_rollout", record):
            path = Path(temp) / "traces.jsonl"
            rows = driver.collect_rollouts([Path("a"), Path("b")], 2, 1, path)
            self.assertEqual(
                [(row["task_name"], row["task_index"], row["rollout_index"]) for row in rows],
                [("a", 0, 0), ("a", 0, 1), ("b", 1, 0), ("b", 1, 1)],
            )
            self.assertEqual(rows, [json.loads(line) for line in path.read_text().splitlines()])

    def test_failure_drains_running_attempt_and_stops_submitting(self):
        started = threading.Barrier(2)
        finished = threading.Event()
        calls = []

        def rollout(**kwargs):
            index = kwargs["rollout_index"]
            calls.append(index)
            started.wait(timeout=5)
            if index == 0:
                raise RuntimeError("rollout failed")
            time.sleep(0.1)
            finished.set()
            return record(**kwargs)

        with tempfile.TemporaryDirectory() as temp, patch.object(driver, "run_colab_pi_rollout", rollout):
            path = Path(temp) / "traces.jsonl"
            with self.assertRaisesRegex(RuntimeError, "rollout failed"):
                driver.collect_rollouts([Path("a")], 10, 2, path)
            self.assertTrue(finished.is_set())
            self.assertCountEqual(calls, [0, 1])
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([row["rollout_index"] for row in rows], [1])

    def test_invalid_concurrency_fails_before_launch(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(driver, "run_colab_pi_rollout") as rollout:
            with self.assertRaisesRegex(ValueError, "at least 1"):
                driver.collect_rollouts([Path("a")], 1, 0, Path(temp) / "traces.jsonl")
            rollout.assert_not_called()

    def test_concurrent_proxy_sessions_keep_tokens_separate(self):
        ready = threading.Barrier(2)

        def upstream(payload, session_id):
            ready.wait(timeout=5)
            token = int(session_id)
            return {
                "model": "test",
                "prompt_token_ids": [token],
                "choices": [{
                    "token_ids": [token + 1],
                    "logprobs": {"content": [{"token": f"token_id:{token + 1}", "logprob": -0.1}]},
                    "message": {"role": "assistant", "content": session_id},
                    "finish_reason": "stop",
                }],
            }

        proxy = CaptureProxyServer("http://unused", port=0, upstream=upstream)
        try:
            proxy.start()
        except PermissionError:
            self.skipTest("this execution environment disallows local HTTP listeners")
        try:
            def request(session_id):
                proxy.register_session(session_id)
                for _ in range(2):
                    req = urllib.request.Request(
                        proxy.base_url + "/chat/completions",
                        data=json.dumps({"model": "test", "messages": []}).encode(),
                        headers={"Authorization": f"Bearer {session_id}", "Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req, timeout=5) as response:
                        self.assertEqual(response.status, 200)
                return proxy.pop_session_turns(session_id)

            with ThreadPoolExecutor(max_workers=2) as workers:
                futures = [workers.submit(request, session) for session in ("101", "202")]
                for session, future in zip((101, 202), futures):
                    turns = future.result(timeout=10)
                    self.assertEqual([turn.turn_index for turn in turns], [0, 1])
                    self.assertEqual([turn.prompt_token_ids for turn in turns], [[session], [session]])
                    self.assertEqual([turn.completion_token_ids for turn in turns], [[session + 1], [session + 1]])
        finally:
            proxy.stop()

    def test_concurrent_capture_storage_is_session_scoped(self):
        proxy = CaptureProxyServer("http://unused", port=0)
        ready = threading.Barrier(4)

        def capture(session_id):
            proxy.register_session(session_id)
            ready.wait(timeout=5)
            for token in range(20):
                proxy._record_turn(session_id, CapturedTurn(
                    turn_index=-1,
                    model=session_id,
                    prompt_token_ids=[int(session_id)],
                    completion_token_ids=[token],
                ))
            return proxy.pop_session_turns(session_id)

        with ThreadPoolExecutor(max_workers=4) as workers:
            futures = [workers.submit(capture, str(session)) for session in range(4)]
            for session, future in enumerate(futures):
                turns = future.result(timeout=5)
                self.assertEqual([turn.turn_index for turn in turns], list(range(20)))
                self.assertTrue(all(turn.prompt_token_ids == [session] for turn in turns))
                self.assertTrue(all(turn.model == str(session) for turn in turns))
        self.assertEqual(proxy._sessions, {})


if __name__ == "__main__":
    unittest.main()
