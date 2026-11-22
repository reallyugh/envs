from log_window import WindowAggregator


def test_single_event_smoke():
    agg = WindowAggregator(window_sec=60)
    agg.ingest_line('{"ts": 100, "service": "api", "status": 200}')
    out = agg.summary()
    assert out["services"]["api"]["total"] == 1
