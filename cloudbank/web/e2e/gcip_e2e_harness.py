# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Loopback GCIP Direct IAP harness wrapping the real `proxy.main:app`.

Runs the real FastAPI proxy in `PROXY_IAP_AUTH_MODE=gcip` with a synthetic
P-256 EC keypair, behind a tiny ASGI IAP edge shim on an ephemeral loopback
port. Starts each browser with a disallowed identity (`denied@other.example`)
so the REAL Step 1 proxy renders its 403 HTML denial page with the real
`/?gcp-iap-mode=GCIP_SIGNOUT` recovery link; clicking that link triggers the
IAP sign-out shim, clears/switches the simulated IAP session cookie to an
allowlisted identity (`allowed@partner.example`), and redirects back to `/`.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import uvicorn
import websockets
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from google.auth import crypt as google_crypt
from google.auth import jwt as google_jwt
from starlette.types import Receive, Scope, Send
from websockets.asyncio.server import ServerConnection

_WEB_DIST = Path(__file__).resolve().parents[1] / "dist"
_SIM_HOST = "cloudbank-gcip-e2e.example"
_SIM_AUDIENCE = "/projects/123456789012/locations/europe-west1/services/cloudbank"
_SIM_GCIP_PROJECT = "demo-bank-gcip"
_SIM_GCIP_TENANT = "cloudbank-ExtDemo-AbC12"
_ALLOWED_EMAIL = "allowed@partner.example"
_DENIED_EMAIL = "denied@other.example"

# Configure isolated synthetic GCIP environment BEFORE importing proxy.main.
for _k in list(os.environ):
    if _k.startswith("PROXY_"):
        os.environ.pop(_k, None)

os.environ["CLOUDBANK_GCP_PROJECT_ID"] = "cloudbank-e2e-test"
os.environ["CLOUDBANK_LOCATION"] = "eu"
os.environ["CLOUDBANK_APP_ID"] = "00000000-0000-4000-8000-000000000001"
os.environ["PROXY_STATIC_DIR"] = str(_WEB_DIST)
os.environ["PROXY_ALLOW_REMOTE"] = "1"
os.environ["PROXY_IAP_AUDIENCE"] = _SIM_AUDIENCE
os.environ["PROXY_IAP_AUTH_MODE"] = "gcip"
os.environ["PROXY_IAP_GCIP_PROJECT_ID"] = _SIM_GCIP_PROJECT
os.environ["PROXY_IAP_GCIP_TENANT_ID"] = _SIM_GCIP_TENANT
os.environ["PROXY_IAP_ALLOWED_EMAILS"] = _ALLOWED_EMAIL
os.environ["PROXY_IAP_ALLOWED_PROVIDERS"] = "password,google.com"
os.environ["PROXY_ALLOWED_HOSTS"] = _SIM_HOST
os.environ["PROXY_ALLOWED_ORIGINS"] = f"https://{_SIM_HOST}"
os.environ["PROXY_WARM_CREDENTIALS"] = "0"

from proxy import iap as proxy_iap  # noqa: E402
from proxy import main as proxy_main  # noqa: E402


def _create_ephemeral_ec_signer() -> tuple[google_crypt.Signer, dict[str, str]]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    signer = google_crypt.ES256Signer.from_string(priv_pem, key_id="e2e-kid-1")
    return signer, {"e2e-kid-1": pub_pem}


def _mint_gcip_iap_jwt(signer: google_crypt.Signer, *, email: str, uid: str) -> bytes:
    now = int(time.time())
    prefix = f"securetoken.google.com/{_SIM_GCIP_PROJECT}/{_SIM_GCIP_TENANT}"
    payload = {
        "iss": proxy_iap.IAP_ISSUER,
        "aud": _SIM_AUDIENCE,
        "iat": now,
        "exp": now + 600,
        "sub": f"{prefix}:{uid}",
        "email": f"{prefix}:{email}",
        "identity_source": "GCIP",
        "gcip": {
            "sub": uid,
            "email": email,
            "email_verified": True,
            "firebase": {
                "tenant": _SIM_GCIP_TENANT,
                "sign_in_provider": "password",
            },
        },
    }
    return google_jwt.encode(
        signer,
        payload,
        header={"alg": "ES256", "kid": "e2e-kid-1", "typ": "JWT"},
    )


def _cookie_value(headers: Sequence[tuple[bytes, bytes]], name: str) -> str | None:
    for key, val in headers:
        if key.lower() != b"cookie":
            continue
        for part in val.decode("latin-1").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
    return None


class _IapEdgeShimApp:
    """ASGI wrapper simulating Cloud Run Direct IAP in front of the real `proxy.main:app`."""

    def __init__(self, inner_app: Any, signer: google_crypt.Signer) -> None:
        self._inner = inner_app
        self._signer = signer
        self.signout_transitions = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type == "lifespan":
            await self._inner(scope, receive, send)
            return

        path = str(scope.get("path") or "/")
        query_str = bytes(scope.get("query_string") or b"").decode("ascii", errors="ignore")
        query = parse_qs(query_str)

        if scope_type == "http" and path == "/__sim_state":
            body = json.dumps({"signout_transitions": self.signout_transitions}).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"cache-control", b"no-store"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        # Simulate IAP intercepting `/?gcp-iap-mode=GCIP_SIGNOUT`, clearing the denied user
        # and switching the simulated session cookie to the allowlisted user, then redirecting to `/`.
        if (
            scope_type == "http"
            and path == "/"
            and query.get("gcp-iap-mode") == ["GCIP_SIGNOUT"]
        ):
            self.signout_transitions += 1
            await send(
                {
                    "type": "http.response.start",
                    "status": 302,
                    "headers": [
                        (b"location", b"/"),
                        (b"cache-control", b"no-store"),
                        (
                            b"set-cookie",
                            b"SIM_IAP_IDENTITY=allowed; Path=/; HttpOnly; SameSite=Lax",
                        ),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": b""})
            return

        raw_headers: Sequence[tuple[bytes, bytes]] = scope.get("headers") or ()
        orig_headers: list[tuple[bytes, bytes]] = list(raw_headers)
        identity = _cookie_value(orig_headers, "SIM_IAP_IDENTITY")
        if identity == "allowed":
            jwt_bytes = _mint_gcip_iap_jwt(
                self._signer, email=_ALLOWED_EMAIL, uid="uid-allowed-e2e"
            )
        else:
            jwt_bytes = _mint_gcip_iap_jwt(
                self._signer, email=_DENIED_EMAIL, uid="uid-denied-e2e"
            )

        rewritten_headers: list[tuple[bytes, bytes]] = []
        for k, v in orig_headers:
            kl = k.lower()
            if kl in (b"host", b"origin", b"x-goog-iap-jwt-assertion"):
                continue
            rewritten_headers.append((k, v))
        rewritten_headers.append((b"host", _SIM_HOST.encode("ascii")))
        if scope_type == "websocket":
            rewritten_headers.append((b"origin", f"https://{_SIM_HOST}".encode("ascii")))
        rewritten_headers.append((b"x-goog-iap-jwt-assertion", jwt_bytes))

        forwarded_scope = dict(scope)
        forwarded_scope["headers"] = rewritten_headers
        await self._inner(forwarded_scope, receive, send)


async def _noop_bidi_upstream(conn: ServerConnection) -> None:
    try:
        async for _raw in conn:
            continue
    except websockets.exceptions.ConnectionClosed:
        return


class _OfflineTokenProvider:
    async def get_token(self) -> str:
        return "e2e-gcip-loopback-bearer-token"


async def _serve() -> None:
    signer, cert_map = _create_ephemeral_ec_signer()
    real_ws_connect = websockets.connect

    async def _fake_fetch_certs() -> dict[str, str]:
        return dict(cert_map)

    proxy_app = proxy_main.create_app(
        iap_verifier=proxy_iap.IapVerifier(cert_fetcher=_fake_fetch_certs),
        token_provider=_OfflineTokenProvider(),  # type: ignore[arg-type]
    )

    async with websockets.serve(
        _noop_bidi_upstream,
        host="127.0.0.1",
        port=0,
        max_size=1_048_576,
    ) as upstream_server:
        upstream_port = int(list(upstream_server.sockets)[0].getsockname()[1])
        loopback_uri = f"ws://127.0.0.1:{upstream_port}/ws/bidi"

        def _redirected_connect(uri: str, *args: Any, **kwargs: Any) -> Any:
            target = loopback_uri if uri.startswith("wss://ces.googleapis.com/") else uri
            return real_ws_connect(target, *args, **kwargs)

        proxy_main.websockets.connect = _redirected_connect  # type: ignore[assignment]

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        port = int(sock.getsockname()[1])

        wrapper = _IapEdgeShimApp(proxy_app, signer)
        config = uvicorn.Config(
            wrapper,
            host="127.0.0.1",
            port=port,
            ws_max_size=1_048_576,
            log_level="warning",
        )
        server = uvicorn.Server(config)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, server.handle_exit, sig, None)

        async def _announce_when_ready() -> None:
            while not server.started:
                await asyncio.sleep(0.05)
            print(f"READY http://127.0.0.1:{port}", flush=True)

        announce_task = asyncio.create_task(_announce_when_ready())
        try:
            await server.serve(sockets=[sock])
        finally:
            announce_task.cancel()
            sock.close()


def main() -> None:
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
