from canon_codec import content_digest, dumps_canonical


def test_digest_prefix():
    assert content_digest({"a": 1}).startswith("sha256:")
    assert isinstance(dumps_canonical({"a": 1}), str)
