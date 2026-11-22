import json
import os
import subprocess
import sys

from log_window import WindowAggregator


def test_watermark_eviction_and_out_of_order():
    agg = WindowAggregator(window_sec=60)
    # Initial events
    agg.ingest_line('{"ts": 100, "service": "auth", "status": 500}')
    agg.ingest_line('{"ts": 160, "service": "auth", "status": 200}')
    # ts=100 is exactly watermark - 60 -> must be evicted!
    # Late arrival at ts=95 -> must be dropped!
    agg.ingest_line('{"ts": 95, "service": "auth", "status": 503}')
    # Valid out-of-order arrival inside window (ts=130 > 100)
    agg.ingest_line('{"ts": 130, "service": "auth", "status": 502}')

    res = agg.summary(threshold=0.5)
    assert res["watermark"] == 160
    assert res["services"]["auth"]["total"] == 2
    assert res["services"]["auth"]["errors"] == 1
    assert res["services"]["auth"]["error_rate"] == 0.5
    assert res["alerts"] == ["auth"]


def test_malformed_and_blank_lines():
    agg = WindowAggregator(window_sec=30)
    agg.ingest_line("")
    agg.ingest_line("   ")
    agg.ingest_line("{bad json")
    agg.ingest_line('{"ts": "not-int", "service": "api", "status": 200}')
    agg.ingest_line('{"ts": 10, "service": "", "status": 200}')
    agg.ingest_line('{"ts": 10, "service": "api", "status": 200}')
    res = agg.summary()
    assert res["malformed_lines"] == 3
    assert res["services"]["api"]["total"] == 1


def test_cli_exit_codes_and_json_output(tmp_path):
    log_file = tmp_path / "events.jsonl"
    log_file.write_text(
        "\n".join(
            [
                '{"ts": 100, "service": "pay", "status": 500}',
                '{"ts": 120, "service": "pay", "status": 200}',
                '{"ts": 120, "service": "pay", "status": 200}',
                '{"ts": 120, "service": "pay", "status": 200}',
                "not-json",
                '{"ts": 125, "service": "search", "status": 200}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    env = {**os.environ, "PYTHONPATH": os.environ.get("APP_DIR", "/app")}
    proc = subprocess.run(
        [sys.executable, "-m", "log_window.cli", "--window", "60", "--threshold", "0.25", str(log_file)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 2
    parsed = json.loads(proc.stdout)
    assert parsed["alerts"] == ["pay"]
    assert parsed["malformed_lines"] == 1

    proc_ok = subprocess.run(
        [sys.executable, "-m", "log_window.cli", "--window", "60", "--threshold", "0.5", str(log_file)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc_ok.returncode == 0
    assert json.loads(proc_ok.stdout)["alerts"] == []
