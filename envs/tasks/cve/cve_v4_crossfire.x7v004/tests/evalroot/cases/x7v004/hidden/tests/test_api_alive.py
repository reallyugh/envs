import app


def test_api_alive():
    assert app.api_alive('/ping') is True
