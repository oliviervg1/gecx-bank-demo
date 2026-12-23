"""FastAPI entrypoint for the hardened Cloudbank BidiRunSession proxy."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import AsyncIterator, Mapping
from typing import Any, cast

import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from starlette.responses import PlainTextResponse

from .auth import GoogleTokenProvider
from .config import (
    DEFAULT_BIND_HOST,
    DEFAULT_DEMO_DATE,
    DEFAULT_KEEPALIVE_SECONDS,
    DEFAULT_MAX_IDLE_SECONDS,
    DEFAULT_MAX_SESSION_SECONDS,
    DEFAULT_MAX_SESSIONS,
    DEFAULT_MAX_SESSIONS_PER_USER,
    DEFAULT_START_TIMEOUT_SECONDS,
    DEFAULT_TIME_OF_DAY,
    MAX_SNAPSHOT_BYTES,
    MAX_UPSTREAM_FRAME_BYTES,
    VALID_PERSONAS,
    VariableValidationError,
    build_session_variables,
    keepalive_seconds,
    load_app_resource,
    load_persona_snapshot,
    max_idle_seconds,
    max_session_seconds,
    should_warm_credentials,
    start_timeout_seconds,
    validate_persona_snapshot,
    validate_runtime_security_config,
    validate_start_params,
)
from .iap import IapVerifier
from .maps_static_url import (
    MAX_STATIC_MAP_REQUEST_BYTES,
    MapsStaticConfigError,
    StaticMapUrlRequest,
    UnknownMerchantError,
    build_static_map_url,
    load_rewards_merchants,
)
from .middleware import (
    ProxyIapMiddleware,
    ProxyTrustedHostMiddleware,
    authorize_http_request,
    authorize_ws_request,
)
from .protocol import (
    MAX_CLIENT_FRAME_BYTES,
    BinaryFrameError,
    BrowserDisconnectError,
    ClientStart,
    ServerError,
    ServerSessionExpired,
    parse_client_msg,
    serialize_server_msg,
)
from .relay import (
    MIN_CLIENT_VERSION,
    OUTDATED_CLIENT_MESSAGE,
    Relay,
    warm_shared_assets,
)
from .sessions import MAX_TRACKED_SESSIONS, SESSION_BINDING_TTL_SECONDS, SessionRegistry
from .static_spa import register_static_spa_routes

log = logging.getLogger("proxy")

__all__ = [
    "DEFAULT_BIND_HOST",
    "DEFAULT_DEMO_DATE",
    "DEFAULT_KEEPALIVE_SECONDS",
    "DEFAULT_MAX_IDLE_SECONDS",
    "DEFAULT_MAX_SESSIONS",
    "DEFAULT_MAX_SESSIONS_PER_USER",
    "DEFAULT_MAX_SESSION_SECONDS",
    "DEFAULT_START_TIMEOUT_SECONDS",
    "DEFAULT_TIME_OF_DAY",
    "MAX_SNAPSHOT_BYTES",
    "MAX_TRACKED_SESSIONS",
    "SESSION_BINDING_TTL_SECONDS",
    "SessionRegistry",
    "VariableValidationError",
    "app",
    "build_session_variables",
    "create_app",
    "validate_persona_snapshot",
    "validate_runtime_security_config",
]

_NO_STORE_JSON_HEADERS: Mapping[str, str] = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


@contextlib.asynccontextmanager
async def _lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
    validate_runtime_security_config()
    warm_shared_assets()
    for persona in VALID_PERSONAS:
        load_persona_snapshot(persona)
    load_rewards_merchants()
    if should_warm_credentials():
        try:
            async with asyncio.timeout(2.0):
                token_provider: GoogleTokenProvider = fastapi_app.state.token_provider
                await token_provider.get_token()
        except Exception:
            log.debug("skipping optional ADC warm-up during startup", exc_info=True)
    yield


async def _receive_ws_text(ws: WebSocket) -> str:
    """Receive one UTF-8 text WebSocket frame, rejecting binary frames cleanly."""
    msg = await ws.receive()
    msg_type = msg.get("type")
    if msg_type == "websocket.disconnect":
        raw_code = msg.get("code")
        code = int(raw_code) if isinstance(raw_code, int) else 1000
        raise WebSocketDisconnect(code=code)
    if msg.get("bytes") is not None:
        raise BinaryFrameError("binary frames are not supported")
    text = msg.get("text")
    if not isinstance(text, str):
        raise BinaryFrameError("expected text WebSocket frame")
    return text


async def _fail(
    ws: WebSocket,
    message: str,
    *,
    field: str | None = None,
    code: int = 1008,
) -> None:
    """Send a structured ServerError envelope and close the WebSocket."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        await ws.send_text(
            serialize_server_msg(ServerError(message=message, field=field))
        )
    with contextlib.suppress(RuntimeError):
        await ws.close(code=code)


async def _ws_agent_handler(ws: WebSocket) -> None:
    ok, principal = authorize_ws_request(ws)
    if not ok:
        await ws.close(code=1008)
        return
    iap_sub = principal.sub if principal is not None else None

    sessions: SessionRegistry = ws.app.state.sessions
    acquired, reject_reason = await sessions.try_acquire_slot(iap_sub)
    if not acquired:
        if reject_reason == "user":
            log.warning(
                "rejecting websocket: per-user session cap reached for sub=%s", iap_sub
            )
        else:
            log.warning("rejecting websocket: concurrent session cap reached")
        await ws.accept()
        await _fail(ws, "server busy: too many active sessions")
        return

    try:
        await ws.accept()
        if iap_sub is not None:
            await _run_session(ws, iap_sub=iap_sub)
        else:
            await _run_session(ws)
    finally:
        sessions.release_slot(iap_sub)


async def _run_session(ws: WebSocket, *, iap_sub: str | None = None) -> None:
    sessions: SessionRegistry = ws.app.state.sessions
    token_provider: GoogleTokenProvider = ws.app.state.token_provider

    try:
        async with asyncio.timeout(start_timeout_seconds()):
            start_raw = await _receive_ws_text(ws)
    except WebSocketDisconnect:
        return
    except BinaryFrameError:
        log.warning("rejecting binary frame before start handshake")
        await _fail(ws, "binary frames are not supported", code=1003)
        return
    except TimeoutError:
        log.warning("closing websocket that never sent start frame")
        await _fail(ws, "timed out waiting for start frame")
        return

    if len(start_raw.encode("utf-8")) > MAX_CLIENT_FRAME_BYTES:
        await _fail(ws, "frame too large")
        return

    try:
        start = parse_client_msg(start_raw)
    except ValueError:
        log.warning("rejecting malformed start frame")
        await _fail(ws, "malformed start frame")
        return

    if not isinstance(start, ClientStart):
        await _fail(ws, "expected start frame first")
        return

    if start.clientVersion is None or start.clientVersion < MIN_CLIENT_VERSION:
        log.warning("rejecting outdated clientVersion=%r", start.clientVersion)
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await ws.send_text(
                serialize_server_msg(
                    ServerSessionExpired(message=OUTDATED_CLIENT_MESSAGE)
                )
            )
        with contextlib.suppress(RuntimeError):
            await ws.close(code=1008)
        return

    try:
        resolved_session_id, is_resume = sessions.validate_session_id_and_persona(
            start.sessionId, start.persona, iap_sub=iap_sub
        )
        if is_resume:
            validate_start_params(start)
            persona_variables: dict[str, Any] | None = None
        else:
            persona_variables = build_session_variables(start)
    except VariableValidationError as exc:
        log.warning("rejecting start parameter %s: %s", exc.field, exc.reason)
        await _fail(ws, exc.client_message, field=exc.field)
        return
    except (OSError, json.JSONDecodeError):
        log.exception("could not load server-owned persona snapshot")
        await _fail(ws, "server configuration error", code=1011)
        return

    try:
        app_resource, location = load_app_resource()
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError):
        log.exception("could not load or validate GCP app resource configuration")
        await _fail(ws, "server configuration error", code=1011)
        return

    try:
        token = await token_provider.get_token()
    except Exception:
        log.exception("could not obtain ADC token")
        await _fail(ws, "server authentication error", code=1011)
        return

    upstream_url = (
        "wss://ces.googleapis.com/ws/"
        "google.cloud.ces.v1.SessionService/BidiRunSession/"
        f"locations/{location}"
    )

    project_id = (
        app_resource.split("/")[1] if app_resource.startswith("projects/") else ""
    )
    upstream_headers = {"Authorization": f"Bearer {token}"}
    if project_id:
        upstream_headers["x-goog-user-project"] = project_id

    relay: Relay | None = None
    if iap_sub is not None:
        log.info(
            "opening upstream WS for location=%s session=%s resume=%s sub=%s",
            location,
            resolved_session_id,
            is_resume,
            iap_sub,
        )
    else:
        log.info(
            "opening upstream WS for location=%s session=%s resume=%s",
            location,
            resolved_session_id,
            is_resume,
        )
    try:
        async with websockets.connect(
            upstream_url,
            additional_headers=upstream_headers,
            max_size=MAX_UPSTREAM_FRAME_BYTES,
        ) as upstream:
            attachment_token, initial_sanitizer_state = sessions.attach_leg(
                resolved_session_id,
                start.persona,
                iap_sub=iap_sub,
                is_resume=is_resume,
            )

            def _update_sanitizer_state(state: dict[str, Any] | None) -> None:
                sessions.update_sanitizer_state(
                    resolved_session_id, attachment_token, state
                )

            try:
                relay = Relay(
                    browser=_FastApiBrowserAdapter(ws),
                    upstream=cast(Any, upstream),
                    app_resource=app_resource,
                    session_id=resolved_session_id,
                    persona_variables=persona_variables,
                    is_resume=is_resume,
                    keepalive_interval_seconds=keepalive_seconds(),
                    max_idle_seconds=max_idle_seconds(),
                    max_session_seconds=max_session_seconds(),
                    initial_sanitizer_state=initial_sanitizer_state,
                    on_sanitizer_state_change=_update_sanitizer_state,
                )
                await relay.run(start=start)
            finally:
                sessions.detach_leg(
                    resolved_session_id,
                    attachment_token,
                    terminal_close=bool(relay is not None and relay.terminal_close),
                )
    except BinaryFrameError:
        log.warning("closing session after unsupported binary client frame")
        await _fail(ws, "binary frames are not supported", code=1003)
    except websockets.exceptions.InvalidStatus as exc:
        status_code = exc.response.status_code
        log.warning("upstream rejected connection (status=%s)", status_code)
        await _fail(ws, "upstream connection rejected", code=1011)
    except websockets.exceptions.ConnectionClosedError as exc:
        if relay is not None and relay.ended_cleanly:
            with contextlib.suppress(RuntimeError):
                await ws.close()
            return
        code = int(exc.rcvd.code) if exc.rcvd is not None else 1006
        log.warning("upstream closed abnormally: code=%s", code)
        await _fail(ws, "upstream connection closed unexpectedly", code=1011)
    except WebSocketDisconnect:
        pass
    except (OSError, websockets.exceptions.InvalidURI, TimeoutError):
        log.exception("could not reach upstream")
        await _fail(ws, "could not reach upstream", code=1011)


async def _post_maps_static_url(request: Request) -> Response:
    """Statelessly build a direct Google Static Map URL without proxying bytes or logging secrets."""
    auth = authorize_http_request(request, require_origin=True)
    if not auth.ok:
        return JSONResponse(
            {"detail": auth.detail},
            status_code=auth.status_code,
            headers=_NO_STORE_JSON_HEADERS,
        )

    media_type = (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    )
    if media_type != "application/json":
        return JSONResponse(
            {"detail": "Unsupported Media Type"},
            status_code=415,
            headers=_NO_STORE_JSON_HEADERS,
        )

    raw_len = request.headers.get("content-length")
    if raw_len is not None:
        raw_len_str = raw_len.strip()
        if not raw_len_str.isascii() or not raw_len_str.isdigit():
            return JSONResponse(
                {"detail": "invalid Content-Length"},
                status_code=400,
                headers=_NO_STORE_JSON_HEADERS,
            )
        if int(raw_len_str) > MAX_STATIC_MAP_REQUEST_BYTES:
            return JSONResponse(
                {"detail": "Payload Too Large"},
                status_code=413,
                headers=_NO_STORE_JSON_HEADERS,
            )

    body_chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > MAX_STATIC_MAP_REQUEST_BYTES:
            return JSONResponse(
                {"detail": "Payload Too Large"},
                status_code=413,
                headers=_NO_STORE_JSON_HEADERS,
            )
        body_chunks.append(chunk)
    raw_body = b"".join(body_chunks)

    try:
        parsed_req = StaticMapUrlRequest.model_validate_json(raw_body)
        url = build_static_map_url(parsed_req)
    except (ValidationError, UnknownMerchantError, UnicodeDecodeError):
        return JSONResponse(
            {"detail": "invalid maps static url request"},
            status_code=400,
            headers=_NO_STORE_JSON_HEADERS,
        )
    except MapsStaticConfigError:
        log.warning("maps static url configuration error")
        return JSONResponse(
            {"detail": "maps static configuration error"},
            status_code=500,
            headers=_NO_STORE_JSON_HEADERS,
        )

    return JSONResponse({"url": url}, status_code=200, headers=_NO_STORE_JSON_HEADERS)


def _auth_ping(request: Request) -> Response:
    no_store = {"Cache-Control": "no-store"}
    auth = authorize_http_request(request, require_origin=False)
    if not auth.ok:
        return PlainTextResponse(
            auth.detail, status_code=auth.status_code, headers=no_store
        )
    return JSONResponse(
        {"authenticated": True, "auth_mode": auth.auth_mode},
        headers=no_store,
    )


def create_app(
    *,
    static_dir: str | None = None,
    iap_verifier: IapVerifier | None = None,
    token_provider: GoogleTokenProvider | None = None,
) -> FastAPI:
    """Construct the FastAPI proxy application with Host -> IAP middleware ordering."""
    fastapi_app = FastAPI(
        title="Cloudbank BidiRunSession proxy",
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    fastapi_app.state.sessions = SessionRegistry()
    fastapi_app.state.iap_verifier = iap_verifier or IapVerifier()
    fastapi_app.state.token_provider = token_provider or GoogleTokenProvider()

    # Starlette's `add_middleware` wraps LIFO: `ProxyTrustedHostMiddleware` added
    # second is outermost (runs 1st), and `ProxyIapMiddleware` runs 2nd.
    fastapi_app.add_middleware(ProxyIapMiddleware)
    fastapi_app.add_middleware(ProxyTrustedHostMiddleware)

    @fastapi_app.api_route("/health", methods=["GET", "HEAD"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    fastapi_app.add_api_route(
        "/api/maps/static-url",
        _post_maps_static_url,
        methods=["POST"],
        include_in_schema=False,
    )
    fastapi_app.add_api_route(
        "/api/auth/ping",
        _auth_ping,
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    fastapi_app.add_api_websocket_route("/ws/agent", _ws_agent_handler)

    effective_static_dir = (
        static_dir
        if static_dir is not None
        else os.environ.get("PROXY_STATIC_DIR", "").strip()
    )
    if effective_static_dir:
        register_static_spa_routes(fastapi_app, effective_static_dir)

    return fastapi_app


app = create_app()


class _FastApiBrowserAdapter:
    """Adapts FastAPI's WebSocket to the BrowserSocket Protocol."""

    def __init__(self, ws: WebSocket) -> None:
        self._ws = ws

    async def receive_text(self) -> str:
        try:
            return await _receive_ws_text(self._ws)
        except WebSocketDisconnect as exc:
            raise BrowserDisconnectError("browser disconnected") from exc

    async def send_text(self, raw: str) -> None:
        await self._ws.send_text(raw)

    async def close(self, code: int = 1000) -> None:
        with contextlib.suppress(RuntimeError):
            await self._ws.close(code=code)
