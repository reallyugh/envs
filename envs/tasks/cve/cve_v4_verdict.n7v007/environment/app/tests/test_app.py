import app


def test_status():
    assert app.status('https://example.test/health') == 200


def test_banner_0():
    assert app.banner_0() == '<red>ok'


def test_banner_1():
    assert app.banner_1() == '<red>ok'
