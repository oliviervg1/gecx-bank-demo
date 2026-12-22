"""Shared synthetic IAP JWT signing fixtures for proxy test suites."""
from __future__ import annotations

import base64
import json
import time
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

TEST_IAP_AUDIENCE = "/projects/123456789012/locations/europe-west1/services/cloudbank"
TEST_IAP_HOST = "cloudbank-123456789012.europe-west1.run.app"
TEST_IAP_ORIGIN = f"https://{TEST_IAP_HOST}"

PRODUCTION_INDEX_HTML = (
    "<!doctype html>\n"
    '<html lang="en-GB"><head><meta charset="UTF-8" />'
    '<meta http-equiv="Content-Security-Policy" content="'
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; worker-src 'self' blob:; "
    "frame-src 'self'; child-src 'self' blob:; connect-src 'self'; "
    "object-src 'none'; base-uri 'self'; form-action 'self'"
    '" /><title>Cloudbank</title></head><body><div id="root"></div></body></html>\n'
)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_p256_keypair() -> tuple[ec.EllipticCurvePrivateKey, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = (
        priv.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    return priv, pub_pem


def sign_es256_jwt(
    private_key: ec.EllipticCurvePrivateKey,
    *,
    kid: str = "kid-1",
    alg: str | None = "ES256",
    aud: Any = TEST_IAP_AUDIENCE,
    iss: Any = "https://cloud.google.com/iap",
    sub: Any = "accounts.google.com:100001",
    email: Any = "alice@example.com",
    iat: Any | None = None,
    exp: Any | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    header: dict[str, Any] = {"typ": "JWT"}
    if alg is not None:
        header["alg"] = alg
    if kid != "__OMIT__":
        header["kid"] = kid

    payload: dict[str, Any] = {
        "iss": iss,
        "aud": aud,
        "iat": (now - 5) if iat is None else iat,
        "exp": (now + 300) if exp is None else exp,
    }
    if sub != "__OMIT__":
        payload["sub"] = sub
    if email != "__OMIT__":
        payload["email"] = email
    if extra_claims:
        payload.update(extra_claims)

    signing_input = (
        f"{b64url(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{b64url(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    der_sig = private_key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
    r_int, s_int = utils.decode_dss_signature(der_sig)
    raw_sig = r_int.to_bytes(32, "big") + s_int.to_bytes(32, "big")
    return f"{signing_input}.{b64url(raw_sig)}"
