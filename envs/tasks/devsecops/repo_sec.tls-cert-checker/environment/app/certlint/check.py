"""Hostname and validity-period checks for parsed TLS certificates."""

from datetime import datetime, timezone
from fnmatch import fnmatch


def _parse_time(s):
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def hostname_matches(cert, hostname):
    hostname = hostname.lower()
    names = [cert["subject_cn"]] if cert.get("subject_cn") else []
    for entry in cert.get("san", []):
        _, _, value = entry.partition(":")
        names.append(value)
    return any(fnmatch(hostname, name.lower()) for name in names)


def check_cert(cert, hostname, now, warn_days=30):
    problems = []
    not_before = _parse_time(cert["not_before"])
    not_after = _parse_time(cert["not_after"])
    if now < not_before:
        problems.append("not yet valid")
    if now > not_after:
        problems.append("expired")
    else:
        days = (not_after - now).total_seconds() / 86400
        if days < warn_days:
            problems.append("expires in %d days" % round(days))
    if not hostname_matches(cert, hostname):
        problems.append("hostname mismatch")
    return problems
