from planpolicy import check_plan, summarize


def rc(address, typ, after, actions=("create",)):
    return {"address": address, "type": typ, "change": {"actions": list(actions), "after": after}}


def plan(*changes):
    return {"resource_changes": list(changes)}


def sg(*ingress):
    return {"name": "web", "ingress": list(ingress)}


def ing(lo, hi, v4=None, v6=None, protocol="tcp"):
    entry = {"protocol": protocol, "from_port": lo, "to_port": hi}
    if v4 is not None:
        entry["cidr_blocks"] = v4
    if v6 is not None:
        entry["ipv6_cidr_blocks"] = v6
    return entry


WORLD = ["0.0.0.0/0"]


def test_bucket_acls():
    p = plan(rc("cloud_bucket.a", "cloud_bucket", {"acl": "public-read"}),
             rc("cloud_bucket.b", "cloud_bucket", {"acl": "private"}),
             rc("cloud_bucket.c", "cloud_bucket", {"acl": "public-read-write"}),
             rc("cloud_object.d", "cloud_object", {"acl": "public-read"}))
    assert check_plan(p) == [
        ("cloud_bucket.a", "TP001", "bucket acl is public-read"),
        ("cloud_bucket.c", "TP001", "bucket acl is public-read-write"),
    ]


def test_block_public_access_overrides_acl():
    p = plan(rc("cloud_bucket.a", "cloud_bucket", {"acl": "public-read", "block_public_access": True}),
             rc("cloud_bucket.b", "cloud_bucket", {"acl": "public-read", "block_public_access": False}))
    assert check_plan(p) == [("cloud_bucket.b", "TP001", "bucket acl is public-read")]


def test_actions_filter():
    vol = {"size": 10}
    p = plan(rc("cloud_volume.u", "cloud_volume", vol, ["update"]),
             rc("cloud_volume.r1", "cloud_volume", vol, ["delete", "create"]),
             rc("cloud_volume.r2", "cloud_volume", vol, ["create", "delete"]),
             rc("cloud_volume.n", "cloud_volume", vol, ["no-op"]),
             rc("cloud_volume.rd", "cloud_volume", vol, ["read"]),
             rc("cloud_volume.d", "cloud_volume", None, ["delete"]))
    assert [f[0] for f in check_plan(p)] == ["cloud_volume.r1", "cloud_volume.r2", "cloud_volume.u"]


def test_volume_encryption():
    p = plan(rc("cloud_volume.a", "cloud_volume", {"encrypted": False}),
             rc("cloud_volume.b", "cloud_volume", {"encrypted": True}),
             rc("cloud_volume.c", "cloud_volume", {"size": 20}))
    assert check_plan(p) == [
        ("cloud_volume.a", "TP003", "volume is not encrypted"),
        ("cloud_volume.c", "TP003", "volume is not encrypted"),
    ]


def test_ingress_port_ranges():
    p = plan(rc("cloud_security_group.web", "cloud_security_group", sg(
        ing(443, 443, WORLD),
        ing(0, 65535, WORLD),
        ing(3300, 3310, WORLD),
        ing(6380, 6390, WORLD),
        ing(22, 22, ["10.0.0.0/8"]),
    )))
    assert check_plan(p) == [
        ("cloud_security_group.web", "TP002", "ingress from 0.0.0.0/0 to ports 0-65535"),
        ("cloud_security_group.web", "TP002", "ingress from 0.0.0.0/0 to ports 3300-3310"),
    ]


def test_all_traffic_protocol():
    p = plan(rc("cloud_security_group.any", "cloud_security_group",
                sg(ing(0, 0, WORLD, protocol="-1"), ing(0, 0, ["192.168.0.0/16"], protocol="-1"))))
    assert check_plan(p) == [("cloud_security_group.any", "TP002", "ingress from 0.0.0.0/0 to all ports")]


def test_ipv6_world_ingress():
    p = plan(rc("cloud_security_group.v6", "cloud_security_group", sg(
        ing(22, 22, v6=["::/0"]),
        ing(5432, 5432, ["10.0.0.0/8"], ["::/0"]),
        ing(3389, 3389, WORLD, ["::/0"]),
        ing(22, 22, v6=["2001:db8::/32"]),
    )))
    assert check_plan(p) == [
        ("cloud_security_group.v6", "TP002", "ingress from ::/0 to ports 22-22"),
        ("cloud_security_group.v6", "TP002", "ingress from ::/0 to ports 5432-5432"),
        ("cloud_security_group.v6", "TP002", "ingress from 0.0.0.0/0 to ports 3389-3389"),
    ]


def test_same_address_findings_keep_ingress_order():
    p = plan(rc("cloud_security_group.admin", "cloud_security_group",
                sg(ing(3389, 3389, WORLD), ing(22, 22, WORLD))))
    assert check_plan(p) == [
        ("cloud_security_group.admin", "TP002", "ingress from 0.0.0.0/0 to ports 3389-3389"),
        ("cloud_security_group.admin", "TP002", "ingress from 0.0.0.0/0 to ports 22-22"),
    ]


def test_sorted_by_address_then_rule():
    p = plan(rc("module.z.cloud_volume.data", "cloud_volume", {}),
             rc("cloud_security_group.b", "cloud_security_group", sg(ing(22, 22, WORLD))),
             rc("cloud_bucket.a", "cloud_bucket", {"acl": "public-read"}))
    assert [(a, r) for a, r, _ in check_plan(p)] == [
        ("cloud_bucket.a", "TP001"),
        ("cloud_security_group.b", "TP002"),
        ("module.z.cloud_volume.data", "TP003"),
    ]


def test_empty_inputs():
    assert check_plan({}) == []
    assert check_plan(plan(rc("cloud_security_group.e", "cloud_security_group", {"name": "e"}))) == []


def test_summarize_counts_every_rule():
    p = plan(rc("cloud_security_group.admin", "cloud_security_group",
                sg(ing(3389, 3389, WORLD), ing(22, 22, v6=["::/0"]))),
             rc("cloud_volume.c", "cloud_volume", {}, ["update"]))
    assert summarize(check_plan(p)) == {"TP001": 0, "TP002": 2, "TP003": 1}
