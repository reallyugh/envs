from kselect import matches


def test_match_labels():
    assert matches({"matchLabels": {"app": "web"}}, {"app": "web", "tier": "fe"})
    assert not matches({"matchLabels": {"app": "web"}}, {"app": "db"})
