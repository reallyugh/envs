import app


def test_status():
    assert app.status('https://example.test/health') == 200


def test_with_fake():
    from cvlsim_y7v013_umbra import fake_get
    assert fake_get('https://example.test')['status'] == 200


def test_banner_0():
    assert app.banner_0() == '<red>ok'
