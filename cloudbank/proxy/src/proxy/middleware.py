"""ASGI Host/IAP security middleware and explicit per-route authorization checks."""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass

from fastapi import FastAPI, Request, WebSocket
from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import (
    DEFAULT_BIND_HOST,
    allowed_hosts,
    auth_token_valid,
    configured_auth_token,
    extract_host_header_name,
    has_valid_iap_config,
    is_ip_loopback,
    is_loopback_host,
    origin_allowed,
    remote_peers_allowed,
)
from .iap import (
    IapAuthError,
    IapAuthMode,
    IapCertUnavailableError,
    IapForbiddenError,
    IapPrincipal,
    IapVerifier,
    extract_iap_jwt_from_scope,
    parse_gcip_policy_from_env,
    parse_iap_audiences,
)

log = logging.getLogger("proxy")

_FORBIDDEN_GCIP_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Access Not Authorized · Cloudbank</title>
  <style>
    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #f7f6f2; color: #141413; display: flex; min-height: 100vh; align-items: center; justify-content: center; padding: 24px; }
    main { max-width: 440px; width: 100%; background: #ffffff; border: 1px solid #e5e3dc; border-radius: 12px; padding: 32px; }
    h1 { margin: 0 0 12px; font-size: 1.25rem; line-height: 1.3; }
    p { margin: 0 0 24px; font-size: 0.9375rem; line-height: 1.5; color: #52524e; }
    a { display: inline-block; padding: 10px 18px; border-radius: 8px; background: #14532d; color: #ffffff; text-decoration: none; font-size: 0.875rem; font-weight: 600; }
    a:hover, a:focus-visible { background: #166534; }
  </style>
</head>
<body>
  <main>
    <h1>Access not authorized</h1>
    <p>This signed-in account does not have permission to open Cloudbank. Sign out to switch to an authorized account.</p>
    <a href="/?gcp-iap-mode=GCIP_SIGNOUT">Sign out and switch account</a>
  </main>
</body>
</html>
"""

_FORBIDDEN_GCIP_HEADERS: Mapping[str, str] = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


async def reject_asgi_websocket(
    scope: Scope,
    send: Send,
    *,
    http_status: int,
    body: bytes,
    close_code: int = 1008,
) -> None:
    extensions = scope.get("extensions") or {}
    if "websocket.http.response" in extensions:
        await send(
            {
                "type": "websocket.http.response.start",
                "status": http_status,
                "headers": [
                    (b"content-type", b"text/plain; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send(
            {
                "type": "websocket.http.response.body",
                "body": body,
                "more_body": False,
            }
        )
    else:
        await send({"type": "websocket.close", "code": close_code})


class ProxyTrustedHostMiddleware:
    """Standalone ASGI Host-header validator for HTTP and WebSocket scopes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        hostname = extract_host_header_name(headers.get("host", ""))
        allowed = allowed_hosts()
        if hostname is not None and hostname in allowed:
            await self.app(scope, receive, send)
            return

        if scope_type == "websocket":
            await reject_asgi_websocket(
                scope,
                send,
                http_status=400,
                body=b"Invalid host header",
                close_code=1008,
            )
            return

        response = PlainTextResponse(
            "Invalid host header",
            status_code=400,
            headers={"Cache-Control": "no-store"},
        )
        await response(scope, receive, send)


def _is_top_level_browser_navigation(scope: Scope) -> bool:
    """Return True only for top-level HTML browser document navigations."""
    if scope.get("method", "GET") != "GET":
        return False
    path = scope.get("path", "")
    if path.startswith("/api/"):
        return False
    headers = Headers(scope=scope)
    if headers.get("x-requested-with", "").strip().lower() == "xmlhttprequest":
        return False
    sec_fetch_mode = headers.get("sec-fetch-mode", "").strip().lower()
    sec_fetch_dest = headers.get("sec-fetch-dest", "").strip().lower()
    if sec_fetch_mode and sec_fetch_dest:
        return sec_fetch_mode == "navigate" and sec_fetch_dest == "document"
    if sec_fetch_mode or sec_fetch_dest:
        return sec_fetch_mode == "navigate" or sec_fetch_dest == "document"
    return "text/html" in headers.get("accept", "").lower()


class ProxyIapMiddleware:
    """Pure ASGI IAP ES256 JWT validator reading the app-owned IapVerifier."""

    def __init__(
        self, app: ASGIApp, *, fallback_verifier: IapVerifier | None = None
    ) -> None:
        self.app = app
        self._fallback_verifier = fallback_verifier or IapVerifier()

    def _resolve_verifier(self, scope: Scope) -> IapVerifier:
        fastapi_app = scope.get("app")
        if isinstance(fastapi_app, FastAPI):
            verifier = fastapi_app.state.iap_verifier
            if isinstance(verifier, IapVerifier):
                return verifier
        return self._fallback_verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        raw_path = scope.get("raw_path")
        if (
            scope_type == "http"
            and scope.get("path") == "/health"
            and raw_path in (None, b"", b"/health")
        ):
            await self.app(scope, receive, send)
            return

        try:
            auth_mode, gcip_policy = parse_gcip_policy_from_env()
        except ValueError:
            log.warning("rejecting request: malformed IAP auth mode or GCIP policy")
            await self._deny(
                scope_type, scope, receive, send, status=401, body=b"Unauthorized"
            )
            return

        raw_iap = os.environ.get("PROXY_IAP_AUDIENCE")
        if raw_iap is None or raw_iap == "":
            if auth_mode == "gcip":
                log.warning(
                    "rejecting request: PROXY_IAP_AUTH_MODE=gcip requires PROXY_IAP_AUDIENCE"
                )
                await self._deny(
                    scope_type, scope, receive, send, status=401, body=b"Unauthorized"
                )
                return
            await self.app(scope, receive, send)
            return

        try:
            audiences = parse_iap_audiences(raw_iap)
        except ValueError:
            log.warning("rejecting request: malformed PROXY_IAP_AUDIENCE configuration")
            await self._deny(
                scope_type, scope, receive, send, status=401, body=b"Unauthorized"
            )
            return

        try:
            jwt_token = extract_iap_jwt_from_scope(scope)
            verifier = self._resolve_verifier(scope)
            principal = await verifier.verify_token(
                jwt_token,
                audiences,
                auth_mode=auth_mode,
                gcip_policy=gcip_policy,
            )
        except IapCertUnavailableError as exc:
            log.warning("rejecting request: IAP public keys unavailable (%s)", exc)
            await self._deny(
                scope_type,
                scope,
                receive,
                send,
                status=503,
                body=b"IAP verification keys unavailable",
                ws_close_code=1011,
            )
            return
        except IapForbiddenError as exc:
            log.warning("rejecting unauthorized IAP caller: %s", exc)
            await self._deny(
                scope_type,
                scope,
                receive,
                send,
                status=403,
                body=b"Forbidden",
                auth_mode=auth_mode,
            )
            return
        except IapAuthError as exc:
            log.warning("rejecting request with invalid IAP assertion: %s", exc)
            await self._deny(
                scope_type, scope, receive, send, status=401, body=b"Unauthorized"
            )
            return

        if configured_auth_token() and not auth_token_valid(Headers(scope=scope)):
            log.warning("rejecting IAP request missing required proxy auth token")
            await self._deny(
                scope_type, scope, receive, send, status=401, body=b"Unauthorized"
            )
            return

        state_map = scope.setdefault("state", {})
        if isinstance(state_map, dict):
            state_map["iap_principal"] = principal
            state_map["iap_auth_mode"] = auth_mode

        await self.app(scope, receive, send)

    @staticmethod
    async def _deny(
        scope_type: str,
        scope: Scope,
        receive: Receive,
        send: Send,
        *,
        status: int,
        body: bytes,
        ws_close_code: int = 1008,
        auth_mode: IapAuthMode = "iam",
    ) -> None:
        if scope_type == "websocket":
            await reject_asgi_websocket(
                scope,
                send,
                http_status=status,
                body=body,
                close_code=ws_close_code,
            )
            return
        if (
            status == 403
            and auth_mode == "gcip"
            and _is_top_level_browser_navigation(scope)
        ):
            html_response = HTMLResponse(
                _FORBIDDEN_GCIP_HTML,
                status_code=403,
                headers=dict(_FORBIDDEN_GCIP_HEADERS),
            )
            await html_response(scope, receive, send)
            return
        response = PlainTextResponse(
            body.decode("utf-8"),
            status_code=status,
            headers={"Cache-Control": "no-store"},
        )
        await response(scope, receive, send)


def static_peer_allowed(request: Request) -> bool:
    if remote_peers_allowed() and has_valid_iap_config():
        return True
    if request.client is None or not request.client.host:
        return False
    return is_loopback_host(request.client.host)


def ws_peer_allowed(ws: WebSocket) -> bool:
    effective_bind = (
        os.environ.get("PROXY_HOST", DEFAULT_BIND_HOST).strip() or DEFAULT_BIND_HOST
    )
    has_token = bool(configured_auth_token())
    has_iap = has_valid_iap_config()
    has_static = bool(os.environ.get("PROXY_STATIC_DIR", "").strip())

    if not is_ip_loopback(effective_bind):
        if has_static and not has_iap:
            return False
        if not (has_token or has_iap):
            return False
    if remote_peers_allowed():
        if has_static and not has_iap:
            return False
        if not (has_token or has_iap):
            return False
        return True
    if ws.client is None or not ws.client.host:
        return False
    return is_loopback_host(ws.client.host)


@dataclass(frozen=True, slots=True)
class RequestAuthResult:
    ok: bool
    status_code: int = 200
    detail: str = ""
    auth_mode: str = "local"
    principal: IapPrincipal | None = None


def authorize_http_request(
    request: Request, *, require_origin: bool
) -> RequestAuthResult:
    """Authorize HTTP API routes with explicit Origin policy (`POST` requires Origin; `GET/HEAD` ping does not)."""
    if require_origin:
        if not static_peer_allowed(request):
            return RequestAuthResult(ok=False, status_code=403, detail="Forbidden")
        if not origin_allowed(request.headers.get("origin")):
            return RequestAuthResult(ok=False, status_code=403, detail="Forbidden")
        if not auth_token_valid(request.headers):
            return RequestAuthResult(ok=False, status_code=401, detail="Unauthorized")
        raw_iap = os.environ.get("PROXY_IAP_AUDIENCE")
        state_map = request.scope.get("state")
        principal = (
            state_map.get("iap_principal") if isinstance(state_map, Mapping) else None
        )
        if raw_iap is not None and raw_iap != "" and not isinstance(principal, IapPrincipal):
            return RequestAuthResult(ok=False, status_code=401, detail="Unauthorized")
        active_mode = (
            state_map.get("iap_auth_mode") if isinstance(state_map, Mapping) else None
        )
        resolved_mode = (
            str(active_mode)
            if isinstance(principal, IapPrincipal) and active_mode in ("iam", "gcip")
            else ("token" if configured_auth_token() else "local")
        )
        return RequestAuthResult(ok=True, auth_mode=resolved_mode, principal=principal)

    # No-Origin GET/HEAD auth probe (/api/auth/ping) preserves exact mode semantics.
    raw_iap = os.environ.get("PROXY_IAP_AUDIENCE")
    has_iap = raw_iap is not None and raw_iap != ""
    has_token = bool(configured_auth_token())

    if has_iap:
        state_map = request.scope.get("state")
        principal = (
            state_map.get("iap_principal") if isinstance(state_map, Mapping) else None
        )
        active_mode = (
            state_map.get("iap_auth_mode") if isinstance(state_map, Mapping) else None
        )
        if not isinstance(principal, IapPrincipal) or active_mode not in ("iam", "gcip"):
            return RequestAuthResult(ok=False, status_code=401, detail="Unauthorized")
        if has_token and not auth_token_valid(request.headers):
            return RequestAuthResult(ok=False, status_code=401, detail="Unauthorized")
        return RequestAuthResult(ok=True, auth_mode=str(active_mode), principal=principal)

    if has_token:
        peer_ok = remote_peers_allowed() or (
            request.client is not None
            and bool(request.client.host)
            and is_loopback_host(request.client.host)
        )
        if not peer_ok:
            return RequestAuthResult(ok=False, status_code=403, detail="Forbidden")
        if not auth_token_valid(request.headers):
            return RequestAuthResult(ok=False, status_code=401, detail="Unauthorized")
        return RequestAuthResult(ok=True, auth_mode="token")

    effective_bind = (
        os.environ.get("PROXY_HOST", DEFAULT_BIND_HOST).strip() or DEFAULT_BIND_HOST
    )
    if not is_ip_loopback(effective_bind) or remote_peers_allowed():
        return RequestAuthResult(ok=False, status_code=403, detail="Forbidden")
    if (
        request.client is None
        or not request.client.host
        or not is_loopback_host(request.client.host)
    ):
        return RequestAuthResult(ok=False, status_code=403, detail="Forbidden")
    return RequestAuthResult(ok=True, auth_mode="local")


def authorize_ws_request(ws: WebSocket) -> tuple[bool, IapPrincipal | None]:
    """Enforce peer, Origin, auth token, and verified IAP principal on WebSocket upgrade."""
    if not ws_peer_allowed(ws):
        peer_host = ws.client.host if ws.client is not None else None
        log.warning(
            "rejecting disallowed or unauthenticated websocket peer %r", peer_host
        )
        return False, None

    origin = ws.headers.get("origin")
    if not origin_allowed(origin):
        log.warning("rejecting websocket from missing or disallowed origin %r", origin)
        return False, None

    if not auth_token_valid(ws.headers):
        log.warning("rejecting websocket with missing or invalid proxy auth token")
        return False, None

    state_map = ws.scope.get("state")
    raw_principal = (
        state_map.get("iap_principal") if isinstance(state_map, Mapping) else None
    )
    principal = raw_principal if isinstance(raw_principal, IapPrincipal) else None
    raw_iap = os.environ.get("PROXY_IAP_AUDIENCE")
    if raw_iap is not None and raw_iap != "" and principal is None:
        log.warning("rejecting websocket missing verified IAP principal")
        return False, None
    return True, principal
