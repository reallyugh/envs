from dockaudit import audit


def test_good_dockerfile_is_clean():
    text = "FROM python:3.12-slim\nUSER app\n"
    assert audit(text) == []
