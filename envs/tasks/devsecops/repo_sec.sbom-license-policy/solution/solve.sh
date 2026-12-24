#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/licgate/policy.py")"
cat > "$APP_DIR/licgate/policy.py" <<'PYEOF'
"""License policy checks for CycloneDX-style SBOMs."""

import re

RANK = {"deny": 0, "unknown": 1, "allow": 2}
TOKEN = re.compile(r"\(|\)|[^\s()]+")
OPS = {"AND", "OR", "WITH"}


def _worse(a, b):
    return a if RANK[a] <= RANK[b] else b


def _better(a, b):
    return a if RANK[a] >= RANK[b] else b


def _single(lic, policy):
    lic = lic.lower()
    if lic in {x.lower() for x in policy.get("deny", [])}:
        return "deny"
    if lic in {x.lower() for x in policy.get("allow", [])}:
        return "allow"
    return "unknown"


class _Parser:
    def __init__(self, expression, policy):
        self.tokens = TOKEN.findall(expression)
        self.pos = 0
        self.policy = policy

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        tok = self.peek()
        if tok is None:
            raise ValueError("unexpected end of expression")
        self.pos += 1
        return tok

    def is_op(self, tok, name):
        return tok is not None and tok.upper() == name

    def parse(self):
        result = self.expr()
        if self.peek() is not None:
            raise ValueError("unexpected token %r" % self.peek())
        return result

    def expr(self):
        result = self.term()
        while self.is_op(self.peek(), "OR"):
            self.take()
            result = _better(result, self.term())
        return result

    def term(self):
        result = self.factor()
        while self.is_op(self.peek(), "AND"):
            self.take()
            result = _worse(result, self.factor())
        return result

    def factor(self):
        tok = self.take()
        if tok == "(":
            result = self.expr()
            if self.take() != ")":
                raise ValueError("expected )")
            return result
        if tok == ")" or tok.upper() in OPS:
            raise ValueError("unexpected token %r" % tok)
        result = _single(tok, self.policy)
        if self.is_op(self.peek(), "WITH"):
            self.take()
            exc = self.take()
            if exc in ("(", ")") or exc.upper() in OPS:
                raise ValueError("WITH needs an exception id")
        return result


def license_verdict(expression, policy):
    return _Parser(expression, policy).parse()


def component_verdict(component, policy):
    entries = component.get("licenses") or []
    if not entries:
        return "unknown"
    result = "allow"
    for entry in entries:
        if "expression" in entry:
            verdict = license_verdict(entry["expression"], policy)
        else:
            lic = entry.get("license") or {}
            verdict = _single(lic["id"], policy) if lic.get("id") else "unknown"
        result = _worse(result, verdict)
    return result


def _walk(components):
    for comp in components or []:
        yield comp
        yield from _walk(comp.get("components"))


def evaluate(sbom, policy):
    results = []
    for comp in _walk(sbom.get("components")):
        verdict = component_verdict(comp, policy)
        if verdict != "allow":
            ref = comp["name"] + ("@" + comp["version"] if comp.get("version") else "")
            results.append((ref, verdict))
    return results


def exit_code(results):
    if any(v == "deny" for _, v in results):
        return 2
    return 1 if results else 0
PYEOF
