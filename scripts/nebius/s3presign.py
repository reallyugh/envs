"""Stdlib S3 (AWS Signature Version 4) query-string presigning and plain HTTP transfer, for Nebius Object Storage.

Why presigned URLs: the VM gets one URL per object and verb (GET the code tarball, PUT its result snapshots, GET and DELETE the
short-lived token object), each expiring, instead of a storage key that could read or write the whole bucket. The launcher signs
them locally with the user's access key; the key never leaves the laptop.

Endpoint: https://storage.<region>.nebius.cloud (docs.nebius.com/object-storage/interfaces/aws-cli). Path-style addressing
(https://<endpoint>/<bucket>/<key>) and SigV4 query presigning are standard S3; that Nebius accepts both is UNVERIFIED until
a real PUT/GET/DELETE round trip has been done against it.

No boto3: the signing is ~40 lines and is checked in the tests against the worked example of the AWS SigV4 documentation.
"""
from __future__ import annotations

import configparser
import datetime as dt
import hashlib
import hmac
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MAX_EXPIRES = 7 * 24 * 3600          # SigV4 presigned URLs are valid for at most 7 days
UNSIGNED = "UNSIGNED-PAYLOAD"


@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str

    def __repr__(self) -> str:                      # never print the secret, even by accident
        return f"Credentials(access_key={self.access_key[:4]}..., secret_key=<redacted>)"


def endpoint_for(region: str) -> str:
    return f"https://storage.{region}.nebius.cloud"


def load_credentials(environ=None, profile: str = "", home: Path | None = None) -> Credentials:
    """AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY from the environment, else the [profile] of ~/.aws/credentials (the file
    `aws configure` writes, as the Nebius aws-cli guide sets it up). Raises if neither is complete."""
    env = os.environ if environ is None else environ
    if env.get("AWS_ACCESS_KEY_ID") and env.get("AWS_SECRET_ACCESS_KEY"):
        return Credentials(env["AWS_ACCESS_KEY_ID"], env["AWS_SECRET_ACCESS_KEY"])
    name = profile or env.get("AWS_PROFILE") or "default"
    path = (home or Path.home()) / ".aws" / "credentials"
    cp = configparser.ConfigParser()
    if path.is_file():
        cp.read(path)
    if cp.has_section(name) and cp.get(name, "aws_access_key_id", fallback="") and cp.get(name, "aws_secret_access_key", fallback=""):
        return Credentials(cp.get(name, "aws_access_key_id"), cp.get(name, "aws_secret_access_key"))
    raise RuntimeError(f"no object storage key: set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or run `aws configure` "
                       f"(profile {name!r})")


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _quote(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


def presign(method: str, endpoint: str, bucket: str, key: str, creds: Credentials, *, region: str, expires: int,
            now: dt.datetime | None = None, service: str = "s3", host_style: str = "path") -> str:
    """A SigV4 presigned URL for one request. ``host_style="virtual"`` puts the bucket in the host name (used by the AWS
    documentation example the tests reproduce); the default path style is what the Nebius endpoint is called with here."""
    if not 1 <= int(expires) <= MAX_EXPIRES:
        raise ValueError(f"expires must be 1..{MAX_EXPIRES} seconds")
    if not bucket or not key or key.startswith("/") or ".." in key.split("/"):
        raise ValueError("bucket and a relative key without '..' are required")
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    parsed = urllib.parse.urlsplit(endpoint)
    if host_style == "virtual":
        host, path = f"{bucket}.{parsed.netloc}", "/" + _quote(key, safe="-_.~/")
    else:
        host, path = parsed.netloc, f"/{_quote(bucket)}/" + _quote(key, safe="-_.~/")
    scope = f"{day}/{region}/{service}/aws4_request"
    query = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{creds.access_key}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(int(expires)),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
    canonical = "\n".join([method.upper(), path, canonical_query, f"host:{host}\n", "host", UNSIGNED])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _hmac(("AWS4" + creds.secret_key).encode(), day)
    for part in (region, service, "aws4_request"):
        k = _hmac(k, part)
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"{parsed.scheme}://{host}{path}?{canonical_query}&X-Amz-Signature={signature}"


def redact_url(url: str) -> str:
    """For logs: scheme, host and path only (the query string is the credential)."""
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path}?<presigned>"


class HttpError(RuntimeError):
    """A failed request; ``code`` is the HTTP status (None for a network error). The message never holds the query string."""

    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


def http(method: str, url: str, data: bytes | None = None, *, timeout: float = 120, urlopen=urllib.request.urlopen) -> bytes:
    """One request to a presigned URL; raises on a non-2xx status. Errors name the redacted URL only."""
    return http_ex(method, url, data, timeout=timeout, urlopen=urlopen)[0]


def http_ex(method: str, url: str, data: bytes | None = None, *, headers: dict | None = None, timeout: float = 120,
            urlopen=urllib.request.urlopen) -> tuple[bytes, dict]:
    """`http` that also sends extra headers (e.g. If-Match / If-None-Match, which a presigned URL does not sign) and returns
    the response headers, lower-cased. A failed precondition is HttpError with code 412 (or 409 for a concurrent update)."""
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Length", str(len(data)))
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urlopen(req, timeout=timeout) as r:
            return r.read(), {k.lower(): v for k, v in (getattr(r, "headers", None) or {}).items()}
    except Exception as exc:                       # urllib's HTTPError message includes the URL: do not pass it on
        code = getattr(exc, "code", None)
        raise HttpError(f"{method} {redact_url(url)} failed: {type(exc).__name__}{f' {code}' if code else ''}", code) from None
