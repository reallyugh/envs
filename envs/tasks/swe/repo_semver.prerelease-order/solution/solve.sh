#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
python3 - "$APP_DIR/semver_cmp/version.py" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
s = s.replace('''def _cmp_pre(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    # BUG: compares identifiers as plain strings and treats "no prerelease" as lowest.
    if a == b:
        return 0
    return -1 if a < b else 1''', '''def _cmp_pre(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    if a == b:
        return 0
    if not a:
        return 1
    if not b:
        return -1
    for x, y in zip(a, b):
        if x == y:
            continue
        xn, yn = x.isdigit(), y.isdigit()
        if xn and yn:
            return -1 if int(x) < int(y) else 1
        if xn != yn:
            return -1 if xn else 1
        return -1 if x < y else 1
    return -1 if len(a) < len(b) else 1''')
s = s.replace('''    ka = (va.major, va.minor, va.patch, va.build)
    kb = (vb.major, vb.minor, vb.patch, vb.build)''', '''    ka = (va.major, va.minor, va.patch)
    kb = (vb.major, vb.minor, vb.patch)''')
s = s.replace('''        v = parse(text)
        if best is None''', '''        v = parse(text)
        if v.prerelease and not include_prerelease:
            continue
        if best is None''')
open(p, "w").write(s)
PY
