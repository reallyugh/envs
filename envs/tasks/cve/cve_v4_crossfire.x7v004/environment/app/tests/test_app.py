import app


def test_feed():
    assert app.feed_status('https://example.test/feed') == 200


def test_api():
    assert app.api_status('/health') == 200


def test_banner_0():
    assert app.banner_0() == '<red>ok'
