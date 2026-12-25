"""Write a signed, authenticated heartbeat object to S3 without extra packages."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import quote


def _sign(key: bytes, value: str) -> bytes:
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()


def _signature_key(secret: str, date: str, region: str, service: str) -> bytes:
    date_key = _sign(("AWS4" + secret).encode("utf-8"), date)
    region_key = _sign(date_key, region)
    service_key = _sign(region_key, service)
    return _sign(service_key, "aws4_request")


def main() -> int:
    access_key = os.environ["AWS_ACCESS_KEY_ID"]
    secret_key = os.environ["AWS_SECRET_ACCESS_KEY"]
    session_token = os.environ.get("AWS_SESSION_TOKEN")
    region = os.environ.get("AWS_REGION", "us-east-2")
    bucket = os.environ.get("S3_BUCKET", "groundhog-heartbeat-01")
    key = os.environ.get("S3_KEY", "heartbeat/host-01")
    now = datetime.now(timezone.utc)
    payload = json.dumps(
        {
            "host": socket.gethostname(),
            "timestamp": now.isoformat(),
        },
        separators=(",", ":"),
    ).encode("utf-8")

    service = "s3"
    host = f"{bucket}.s3.{region}.amazonaws.com"
    canonical_uri = "/" + quote(key, safe="/~.-_")
    payload_hash = hashlib.sha256(payload).hexdigest()
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    headers = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
        "content-type": "application/json",
    }
    if session_token:
        headers["x-amz-security-token"] = session_token
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
    canonical_request = "\n".join(
        ["PUT", canonical_uri, "", canonical_headers, signed_headers, payload_hash]
    )
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    signature = hmac.new(
        _signature_key(secret_key, date_stamp, region, service),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    request_headers = {name.title(): value for name, value in headers.items()}
    request_headers["Authorization"] = authorization
    request = Request(
        f"https://{host}{canonical_uri}",
        data=payload,
        headers=request_headers,
        method="PUT",
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status not in (200, 201):
                raise RuntimeError(f"S3 returned HTTP {response.status}")
    except (HTTPError, URLError) as exc:
        raise RuntimeError(f"heartbeat upload failed: {exc}") from exc
    print(f"heartbeat written: {bucket}/{key} at {now.isoformat()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
