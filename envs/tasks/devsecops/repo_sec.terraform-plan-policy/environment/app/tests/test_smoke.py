from planpolicy import check_plan, summarize


def test_private_bucket_is_clean():
    plan = {"resource_changes": [{"address": "cloud_bucket.logs", "type": "cloud_bucket",
                                  "change": {"actions": ["create"], "after": {"acl": "private"}}}]}
    assert check_plan(plan) == []
    assert summarize([]) == {"TP001": 0, "TP002": 0, "TP003": 0}
