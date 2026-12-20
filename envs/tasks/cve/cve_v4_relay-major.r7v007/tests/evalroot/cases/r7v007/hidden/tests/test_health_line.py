import app


def test_health_line():
    assert app.health_line('https://example.test/health') == 'ok 200'
