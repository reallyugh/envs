from env_expand import expand


def test_basic():
    assert expand("host=${HOST}", {"HOST": "db"}) == "host=db"
