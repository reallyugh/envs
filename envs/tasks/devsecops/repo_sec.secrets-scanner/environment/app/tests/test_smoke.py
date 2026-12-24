from keyscan import scan


def test_clean_config_has_no_findings():
    assert scan("DEBUG=true\nPORT=8080\n") == []


def test_simple_password_assignment():
    assert scan("DB_PASSWORD=hunter2\n") == [(1, 13, "KS002")]
