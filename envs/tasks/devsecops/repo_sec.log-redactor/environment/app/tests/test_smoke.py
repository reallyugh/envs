from redact import redact


def test_plain_line_unchanged():
    assert redact("GET /health 200") == "GET /health 200"
