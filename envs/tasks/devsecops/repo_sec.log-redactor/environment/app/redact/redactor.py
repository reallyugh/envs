"""Scrub secrets from log lines."""

import re

RULES = [
    (re.compile(r"AKIA[0-9A-Z]{12,}"), "[REDACTED:aws_key]"),
    (re.compile(r"Bearer \S+"), "Bearer [REDACTED:bearer]"),
    (re.compile(r"ghp_\w+"), "[REDACTED:github_token]"),
    (re.compile(r"(password|secret|token)=\S+"), r"\1=[REDACTED]"),
    (re.compile(r"[0-9a-f]{32,}"), "[REDACTED:hex]"),
]


def redact(line):
    for pattern, repl in RULES:
        line = pattern.sub(repl, line)
    return line
