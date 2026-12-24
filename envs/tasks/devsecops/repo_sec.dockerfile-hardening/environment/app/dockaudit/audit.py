"""Lint Dockerfiles for insecure configuration."""

SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN")


def audit(text):
    findings = []
    user_line = 0
    for no, line in enumerate(text.splitlines(), 1):
        parts = line.split()
        if not parts:
            continue
        inst = parts[0]
        if inst == "FROM":
            if ":" not in parts[1]:
                findings.append((no, "DH004"))
        elif inst == "USER":
            user_line = no
        elif inst == "ADD" and parts[1].startswith("http://"):
            findings.append((no, "DH002"))
        elif inst == "ENV":
            name = parts[1].split("=")[0]
            if any(w in name for w in SECRET_WORDS):
                findings.append((no, "DH003"))
    if not user_line:
        findings.append((0, "DH001"))
    return findings


def harden(text, user="app"):
    if any(rule == "DH001" for _, rule in audit(text)):
        return text + "USER " + user
    return text
