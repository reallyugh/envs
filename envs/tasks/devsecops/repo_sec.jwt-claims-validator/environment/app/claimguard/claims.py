"""Validate registered JWT claims on an already-decoded payload."""


def _is_number(value):
    return isinstance(value, (int, float))


def validate(claims, *, now, issuer=None, audience=None, leeway=0, max_age=None, required=("exp",)):
    errors = []
    for name in required:
        if name not in claims:
            errors.append("missing:" + name)

    if "exp" in claims:
        if not _is_number(claims["exp"]):
            errors.append("invalid:exp")
        elif now > claims["exp"]:
            errors.append("expired")

    if "nbf" in claims:
        if not _is_number(claims["nbf"]):
            errors.append("invalid:nbf")
        elif now < claims["nbf"] - leeway:
            errors.append("not_yet_valid")

    if "iat" in claims:
        if not _is_number(claims["iat"]):
            errors.append("invalid:iat")
        elif claims["iat"] > now + leeway:
            errors.append("issued_in_future")
        elif max_age is not None and now - claims["iat"] > max_age:
            errors.append("too_old")

    if issuer is not None and claims.get("iss") != issuer:
        errors.append("bad_issuer")

    if audience is not None and claims.get("aud") != audience:
        errors.append("bad_audience")

    return errors


def is_valid(claims, **kwargs):
    return validate(claims, **kwargs) == []
