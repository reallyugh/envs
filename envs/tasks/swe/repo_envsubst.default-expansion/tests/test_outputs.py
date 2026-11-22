import pytest

from env_expand import UnsetVariableError, expand

ENV = {"HOST": "db.internal", "EMPTY": "", "PORT": "5432"}


def test_plain_and_braced():
    assert expand("$HOST:${PORT}", ENV) == "db.internal:5432"
    assert expand("${HOST}_x $HOST_x", ENV) == "db.internal_x "


def test_colon_dash_uses_default_when_unset_or_empty():
    assert expand("${MISSING:-fallback}", ENV) == "fallback"
    assert expand("${EMPTY:-fallback}", ENV) == "fallback"
    assert expand("${HOST:-fallback}", ENV) == "db.internal"


def test_dash_uses_default_only_when_unset():
    assert expand("${MISSING-fallback}", ENV) == "fallback"
    assert expand("[${EMPTY-fallback}]", ENV) == "[]"


def test_unset_without_default():
    assert expand("a${MISSING}b$MISSING", ENV) == "ab"
    with pytest.raises(UnsetVariableError):
        expand("${MISSING}", ENV, strict=True)
    assert expand("${EMPTY}", ENV, strict=True) == ""


def test_dollar_escape_and_literals():
    assert expand("cost $$5 and $${HOST}", ENV) == "cost $5 and ${HOST}"
    assert expand("100% $ sure", ENV) == "100% $ sure"


def test_default_may_contain_references():
    assert expand("${MISSING:-${HOST}:${PORT}}", ENV) == "db.internal:5432"
