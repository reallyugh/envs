#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
mkdir -p "$(dirname "$APP_DIR/claimguard/claims.py")"
cat > "$APP_DIR/claimguard/claims.py" <<'PYEOF'
"""Validate registered JWT claims on an already-decoded payload."""


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(claims, *, now, issuer=None, audience=None, leeway=0, max_age=None, required=("exp",)):
    errors = []
    for name in required:
        if name not in claims:
            errors.append("missing:" + name)

    if "exp" in claims:
        exp = claims["exp"]
        if not _is_number(exp):
            errors.append("invalid:exp")
        elif now >= exp + leeway:
            errors.append("expired")

    if "nbf" in claims:
        nbf = claims["nbf"]
        if not _is_number(nbf):
            errors.append("invalid:nbf")
        elif now < nbf - leeway:
            errors.append("not_yet_valid")

    if "iat" in claims:
        iat = claims["iat"]
        if not _is_number(iat):
            errors.append("invalid:iat")
        else:
            if iat > now + leeway:
                errors.append("issued_in_future")
            if max_age is not None and now - iat > max_age + leeway:
                errors.append("too_old")
    elif max_age is not None and "iat" not in required:
        errors.append("missing:iat")

    if issuer is not None and claims.get("iss") != issuer:
        errors.append("bad_issuer")

    if audience is not None:
        aud = claims.get("aud")
        if isinstance(aud, str):
            ok = aud == audience
        elif isinstance(aud, list):
            ok = audience in aud
        else:
            ok = False
        if not ok:
            errors.append("bad_audience")

    return errors


def is_valid(claims, **kwargs):
    return validate(claims, **kwargs) == []
PYEOF
