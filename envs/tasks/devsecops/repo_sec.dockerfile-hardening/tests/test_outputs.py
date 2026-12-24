from dockaudit import audit, harden

MULTI = """\
# build stage
from golang:1.22 AS builder
USER builder
RUN go build \\
    -o /out/app .

FROM builder
ADD https://example.com/tool.tgz /tmp/
add ./local /src
ENV A=1 DB_PASSWORD=hunter2
Env GITHUB_TOKEN abc
ARG API_KEY
arg Api_Key=xyz
ENV PATH=/usr/bin
FROM registry:5000/app
"""


def test_multistage_findings():
    assert audit(MULTI) == [
        (0, "DH001"),
        (8, "DH002"),
        (10, "DH003"),
        (11, "DH003"),
        (13, "DH003"),
        (15, "DH004"),
    ]


def test_root_user_in_final_stage():
    text = "FROM python:3.12\nUSER app\nRUN x\nUSER root\n"
    assert audit(text) == [(4, "DH001")]
    text2 = "FROM python:3.12\nUSER 0:0\nUSER app\n"
    assert audit(text2) == []


def test_tags_and_digests():
    text = ("FROM python\nFROM python:latest\nFROM python@sha256:" + "a" * 64 +
            "\nFROM scratch\nFROM ghcr.io/org/img:1.2\nUSER app\n")
    assert audit(text) == [(1, "DH004"), (2, "DH004")]


def test_continuation_reports_first_line():
    text = "FROM python:3.12\nENV FOO=1 \\\n    SECRET_KEY=abc\nUSER app\n"
    assert audit(text) == [(2, "DH003")]


def test_blank_and_comment_lines_inside_continuation():
    text = "FROM python:3.12\nENV FOO=1 \\\n\n# note\n    SECRET_KEY=abc\nUSER app\n"
    assert audit(text) == [(2, "DH003")]


def test_harden_appends_user_once():
    text = "FROM python:3.12\nRUN pip install x\n\n"
    out = harden(text, user="svc")
    assert out == "FROM python:3.12\nRUN pip install x\nUSER svc\n"
    assert audit(out) == []
    assert harden(out) == out
