"""HTTP security gates, Host/Origin/Peer/Token enforcement, CLI startup, route auth, and static SPA tests."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocketDisconnect

from conftest import (
    DEFAULT_ORIGIN,
    LoopbackTestClient,
    invoke_asgi,
    recv_error_payload,
    sync_settings,
)
from iap_helpers import (
    PRODUCTION_INDEX_HTML,
    TEST_IAP_AUDIENCE,
    TEST_IAP_HOST,
    TEST_IAP_ORIGIN,
    generate_p256_keypair,
    sign_es256_jwt,
)
from proxy import __main__ as cli_entry
from proxy import config, iap, main, middleware
from proxy.main import app

client = LoopbackTestClient(app)


def test_health_route_registered_and_openapi_docs_disabled() -> None:
    assert not issubclass(middleware.ProxyTrustedHostMiddleware, TrustedHostMiddleware)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert "/ws/agent" in [
        route.path for route in app.routes if isinstance(route, WebSocketRoute)
    ]

    for disabled_path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(disabled_path).status_code == 404


def test_trusted_host_middleware_accepts_local_ipv6_and_rejects_untrusted_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)
    monkeypatch.delenv("CODESPACE_NAME", raising=False)

    sync_settings()
    for valid_host in (
        "localhost",
        "localhost:8765",
        "127.0.0.1",
        "127.0.0.1:8080",
        "[::1]",
        "[::1]:8765",
    ):
        resp = client.get("/health", headers={"host": valid_host})
        assert resp.status_code == 200, valid_host

    assert "testserver" not in app.state.settings.allowed_hosts
    assert config.is_ip_loopback("testclient") is False
    assert client.get("/health", headers={"host": "testserver"}).status_code == 400
    assert client.get("/health", headers={"host": "testclient"}).status_code == 400

    for bad_host in (
        "evil.example",
        "dns-rebind.attacker.example:8765",
        "[::1",
        "[::1]:notaport",
        "localhost:notaport",
    ):
        resp = client.get("/health", headers={"host": bad_host})
        assert resp.status_code == 400, bad_host
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws/agent",
                headers={"host": bad_host, "origin": DEFAULT_ORIGIN},
            ):
                pass

    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", "custom.internal.example")
    sync_settings()
    assert (
        client.get("/health", headers={"host": "custom.internal.example:8765"}).status_code
        == 200
    )
    assert client.get("/health", headers={"host": "localhost"}).status_code == 400


@pytest.mark.asyncio
async def test_asgi_websocket_invalid_host_never_emits_http_response_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_HOSTS", raising=False)
    bad_headers = [
        (b"host", b"evil.rebind.example:8765"),
        (b"origin", DEFAULT_ORIGIN.encode("ascii")),
    ]

    ext_events = await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=bad_headers,
        extensions={"websocket.http.response": {}},
    )
    assert not any(e["type"].startswith("http.") for e in ext_events)
    assert [e["type"] for e in ext_events] == [
        "websocket.http.response.start",
        "websocket.http.response.body",
    ]
    assert ext_events[0]["status"] == 400
    assert ext_events[1]["body"] == b"Invalid host header"

    no_ext_events = await invoke_asgi(app, "websocket", "/ws/agent", headers=bad_headers)
    assert not any(e["type"].startswith("http.") for e in no_ext_events)
    assert no_ext_events == [{"type": "websocket.close", "code": 1008}]


@pytest.mark.asyncio
async def test_loopback_peer_enforcement_and_fail_closed_remote_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for loopback in (
        "127.0.0.1",
        "127.0.0.5",
        "::1",
        "[::1]",
        "::ffff:127.0.0.1",
        "localhost",
    ):
        assert config.is_ip_loopback(loopback) is True
    assert config.is_ip_loopback("testclient") is False

    for remote in ("192.168.1.25", "10.0.0.8", "203.0.113.5", "0.0.0.0", "", "not-an-ip"):  # noqa: S104
        assert config.is_ip_loopback(remote) is False

    base_headers = [
        (b"host", b"localhost:8765"),
        (b"origin", DEFAULT_ORIGIN.encode("ascii")),
    ]

    monkeypatch.delenv("PROXY_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    sync_settings()
    assert await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=base_headers,
        client_addr=("203.0.113.10", 51234),
        ws_disconnect_after_connect=True,
    ) == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    assert await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=base_headers,
        client_addr=None,
        ws_disconnect_after_connect=True,
    ) == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    sync_settings()
    with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
        config.validate_runtime_security_config()
    with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
        with LoopbackTestClient(app):
            pass
    assert await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=base_headers,
        client_addr=("203.0.113.10", 51234),
        ws_disconnect_after_connect=True,
    ) == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-remote-token")
    sync_settings()
    config.validate_runtime_security_config()
    assert await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=base_headers,
        client_addr=("203.0.113.10", 51234),
        ws_disconnect_after_connect=True,
    ) == [{"type": "websocket.close", "code": 1008, "reason": ""}]

    events_allowed = await invoke_asgi(
        app,
        "websocket",
        "/ws/agent",
        headers=[*base_headers, (b"x-proxy-token", b"s3cr3t-remote-token")],
        client_addr=("203.0.113.10", 51234),
        ws_disconnect_after_connect=True,
    )
    assert events_allowed[0]["type"] == "websocket.accept"


def test_optional_proxy_auth_token_header_enforcement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-local-token")
    sync_settings()

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent", headers={"origin": DEFAULT_ORIGIN}):
            pass

    for bad_headers in (
        {"origin": DEFAULT_ORIGIN, "authorization": "Bearer wrong-token"},
        {"origin": DEFAULT_ORIGIN, "authorization": "Basic s3cr3t-local-token"},
        {"origin": DEFAULT_ORIGIN, "x-proxy-token": "wrong-token"},
    ):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent", headers=bad_headers):
                pass

    for valid_headers in (
        {"origin": DEFAULT_ORIGIN, "authorization": "Bearer s3cr3t-local-token"},
        {"origin": DEFAULT_ORIGIN, "x-proxy-token": "s3cr3t-local-token"},
    ):
        with client.websocket_connect("/ws/agent", headers=valid_headers) as ws:
            ws.send_text("not json")
            assert "malformed" in recv_error_payload(ws)["message"]


def test_rejects_missing_or_empty_origin() -> None:
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_text("probe")
            ws.receive_text()

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent", headers={"origin": ""}) as ws:
            ws.send_text("probe")
            ws.receive_text()


@pytest.mark.parametrize(
    "bad_origin",
    [
        "https://evil.example",
        "http://localhost:5173/",
        "http://localhost:5173?x=1",
        "http://localhost:9999",
        "https://fluffy-space-1234-5173.app.github.dev",
        "https://5173-myworkspace.ws-eu01.gitpod.io",
        "https://5173-cs-123.devpreview.example",
        "https://5173-abc.cluster.cloudworkstations.dev",
    ],
)
def test_rejects_disallowed_and_wildcard_suffix_origins(
    bad_origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("WEB_HOST", raising=False)
    monkeypatch.delenv("CODESPACE_NAME", raising=False)
    settings = sync_settings()
    assert not settings.origin_allowed(bad_origin)
    assert not settings.origin_allowed("http://localhost:5173\n")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agent", headers={"origin": bad_origin}) as ws:
            ws.send_text("probe")
            ws.receive_text()


def test_proxy_allowed_origins_override_has_zero_fallthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", "https://workbench.internal.example")
    monkeypatch.setenv("CODESPACE_NAME", "my-space")
    monkeypatch.setenv("WEB_HOST", "my-host.devpreview.example")
    sync_settings()

    with client.websocket_connect(
        "/ws/agent", headers={"origin": "https://workbench.internal.example"}
    ) as ws:
        ws.send_text("not json")
        assert "malformed" in recv_error_payload(ws)["message"]

    for rejected in (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://my-space-5173.app.github.dev",
        "https://my-host.devpreview.example",
    ):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/agent", headers={"origin": rejected}) as ws:
                ws.send_text("probe")
                ws.receive_text()


def test_single_workspace_codespace_and_web_host_origins_work_over_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PROXY_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setenv("CODESPACE_NAME", "team-demo-abc")
    monkeypatch.setenv("WEB_HOST", "5173-workspace.devpreview.example")
    sync_settings()

    for allowed_origin in (
        "https://team-demo-abc-5173.app.github.dev",
        "https://5173-workspace.devpreview.example",
    ):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": allowed_origin}
        ) as ws:
            ws.send_text("not json")
            assert "malformed" in recv_error_payload(ws)["message"]

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/agent", headers={"origin": "https://attacker-xyz-5173.app.github.dev"}
        ) as ws:
            ws.receive_text()


def test_gcp_resource_env_overrides_and_regex_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    missing_cfg = tmp_path / "absent.json"
    monkeypatch.setenv("GECX_CONFIG", str(missing_cfg))
    monkeypatch.setenv("CLOUDBANK_GCP_PROJECT_ID", "example.com:my-bank-proj-01")
    monkeypatch.delenv("CLOUDBANK_LOCATION", raising=False)
    monkeypatch.setenv("CLOUDBANK_APP_ID", "app_abc-123")
    resource, loc = config.load_app_resource()
    assert loc == "eu"
    assert resource == "projects/example.com:my-bank-proj-01/locations/eu/apps/app_abc-123"

    cfg_file = tmp_path / "gecx-config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "gcp_project_id": "cfg-project-01",
                "location": "us-central1",
                "deployed_app_id": "cfg-app-99",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("GECX_CONFIG", str(cfg_file))
    monkeypatch.delenv("CLOUDBANK_GCP_PROJECT_ID", raising=False)
    monkeypatch.delenv("CLOUDBANK_APP_ID", raising=False)
    assert config.load_app_resource() == (
        "projects/cfg-project-01/locations/us-central1/apps/cfg-app-99",
        "us-central1",
    )

    bad_configs = [
        {"gcp_project_id": "<your-gcp-project-id>", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "UpperCaseProj", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "trailing-hyphen-", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "ab", "location": "eu", "deployed_app_id": "app-1"},
        {"gcp_project_id": "valid-proj-1", "location": "eu/../../evil", "deployed_app_id": "app-1"},
        {"gcp_project_id": "valid-proj-1", "location": "eu", "deployed_app_id": "<your-deployed-app-uuid>"},
        {"gcp_project_id": "valid-proj-1", "location": "eu", "deployed_app_id": "../escape"},
    ]
    for bad in bad_configs:
        cfg_file.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ValueError):
            config.load_app_resource()


def test_cli_entrypoint_binds_loopback_8765_and_refuses_unauthenticated_remote_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("PROXY_HOST", "PROXY_PORT", "PROXY_ALLOW_REMOTE", "PROXY_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)

    with patch("proxy.__main__.uvicorn.run") as mock_run:
        cli_entry.main()
    mock_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    monkeypatch.setenv("PROXY_HOST", "0.0.0.0")  # noqa: S104
    with patch("proxy.__main__.uvicorn.run") as blocked_run:
        with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN"):
            cli_entry.main()
    blocked_run.assert_not_called()

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "s3cr3t-bind-token")
    with patch("proxy.__main__.uvicorn.run") as authed_run:
        cli_entry.main()
    authed_run.assert_called_once_with(
        "proxy.main:app",
        host="0.0.0.0",  # noqa: S104
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    assert cli_entry._parse_port("8080") == 8080
    assert cli_entry._parse_port("invalid") == 8765
    assert cli_entry._parse_port("70000") == 8765


def test_cli_port_fallback_honors_port_only_when_k_service_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "PROXY_HOST",
        "PROXY_PORT",
        "PROXY_ALLOW_REMOTE",
        "PROXY_AUTH_TOKEN",
        "PROXY_IAP_AUDIENCE",
        "K_SERVICE",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("PORT", "8080")
    with patch("proxy.__main__.uvicorn.run") as local_run:
        cli_entry.main()
    local_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8765,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    monkeypatch.setenv("K_SERVICE", "cloudbank")
    with patch("proxy.__main__.uvicorn.run") as cr_run:
        cli_entry.main()
    cr_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=8080,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )

    monkeypatch.setenv("PROXY_PORT", "9090")
    with patch("proxy.__main__.uvicorn.run") as explicit_run:
        cli_entry.main()
    explicit_run.assert_called_once_with(
        "proxy.main:app",
        host="127.0.0.1",
        port=9090,
        ws_max_size=1_048_576,
        proxy_headers=False,
    )


def test_static_spa_serving_methods_mime_traversal_and_csp_startup_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(PRODUCTION_INDEX_HTML, encoding="utf-8")
    (dist_dir / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    (assets_dir / "index-abc123.js").write_text("export const x = 1;\n", encoding="utf-8")
    (assets_dir / "brand-font.woff2").write_bytes(b"wOF2\x00\x01\x00\x00")
    (assets_dir / "styles.css").write_text("body{margin:0}\n", encoding="utf-8")
    (assets_dir / ".hidden.json").write_text('{"secret":true}\n', encoding="utf-8")

    outside_secret = tmp_path / "outside_secret.js"
    outside_secret.write_text("secret = true;\n", encoding="utf-8")
    (assets_dir / "symlink-escape.js").symlink_to(outside_secret)

    monkeypatch.setenv("PROXY_STATIC_DIR", str(dist_dir))
    static_app = main.create_app()

    with LoopbackTestClient(static_app) as static_client:
        for method in ("GET", "HEAD"):
            r_root = static_client.request(method, "/")
            assert r_root.status_code == 200
            assert r_root.headers["cache-control"] == "no-cache"
            assert r_root.headers["content-type"].startswith("text/html")
            assert r_root.headers["content-security-policy"].endswith("; frame-ancestors 'none'")
            assert (
                r_root.headers["permissions-policy"]
                == "microphone=(self), camera=(), geolocation=(self)"
            )
            assert r_root.headers["x-content-type-options"] == "nosniff"
            assert r_root.headers["referrer-policy"] == "strict-origin-when-cross-origin"
            assert r_root.headers["x-frame-options"] == "DENY"
            if method == "GET":
                assert '<div id="root"></div>' in r_root.text
            else:
                assert r_root.content == b""

            r_js = static_client.request(method, "/assets/index-abc123.js")
            assert r_js.status_code == 200
            assert r_js.headers["content-type"].startswith("text/javascript")
            assert r_js.headers["cache-control"] == "public, max-age=31536000, immutable"
            assert r_js.headers["x-content-type-options"] == "nosniff"

            r_woff2 = static_client.request(method, "/assets/brand-font.woff2")
            assert r_woff2.status_code == 200
            assert r_woff2.headers["content-type"] == "font/woff2"
            assert r_woff2.headers["cache-control"] == "public, max-age=31536000, immutable"

        for must_404 in (
            "/assets/missing.js",
            "/assets/.hidden.json",
            "/assets/symlink-escape.js",
            "/assets/%2e%2e/index.html",
            "/assets/..%5cindex.html",
            "/index.html",
            "/robots.txt",
            "/favicon.ico",
            "/spending",
            "/docs",
            "/redoc",
            "/openapi.json",
            "/ws/agent",
            "/health/",
        ):
            r_404 = static_client.get(must_404, follow_redirects=False)
            assert r_404.status_code == 404, must_404
            assert '<div id="root"></div>' not in r_404.text

    with LoopbackTestClient(main.create_app()) as maps_client:
        r_maps_root = maps_client.get("/")
        assert r_maps_root.status_code == 200
        assert (
            "img-src 'self' data: https://maps.googleapis.com"
            in r_maps_root.headers["content-security-policy"]
        )
        assert "script-src 'self';" in r_maps_root.headers["content-security-policy"]
        assert "connect-src 'self';" in r_maps_root.headers["content-security-policy"]

    bad_html_cases = [
        PRODUCTION_INDEX_HTML.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'"),
        PRODUCTION_INDEX_HTML.replace("connect-src 'self'", "connect-src 'self' ws: wss:"),
    ]
    for idx, bad_html in enumerate(bad_html_cases):
        bad_dist = tmp_path / f"bad_dist_{idx}"
        (bad_dist / "assets").mkdir(parents=True)
        (bad_dist / "index.html").write_text(bad_html, encoding="utf-8")
        monkeypatch.setenv("PROXY_STATIC_DIR", str(bad_dist))
        with pytest.raises(RuntimeError):
            config.validate_runtime_security_config()
        with pytest.raises(RuntimeError):
            with LoopbackTestClient(main.create_app()):
                pass

    monkeypatch.setenv("PROXY_STATIC_DIR", str(dist_dir))
    (dist_dir / "index.html").write_text(bad_html_cases[0], encoding="utf-8")
    with pytest.raises(RuntimeError):
        config.validate_runtime_security_config()
    with pytest.raises(RuntimeError):
        with LoopbackTestClient(main.create_app()):
            pass


def test_explicit_route_auth_policies_origin_vs_ping_all_modes_and_host_before_iap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET/HEAD /api/auth/ping allows no Origin while POST /api/maps/static-url and WS /ws/agent require exact Origin across all 4 auth modes."""
    priv_ec, pub_pem = generate_p256_keypair()

    async def _certs() -> dict[str, str]:
        return {"kid-route-auth": pub_pem}

    local_app = main.create_app(iap_verifier=iap.IapVerifier(cert_fetcher=_certs))
    tc = LoopbackTestClient(local_app)

    r_local_ping = tc.get("/api/auth/ping")
    assert r_local_ping.status_code == 200
    assert r_local_ping.headers["cache-control"] == "no-store"
    assert r_local_ping.json() == {"authenticated": True, "auth_mode": "local"}

    r_local_post_no_origin = tc.post(
        "/api/maps/static-url",
        content=b"{}",
        headers={"content-type": "application/json"},
    )
    assert r_local_post_no_origin.status_code == 403
    assert r_local_post_no_origin.headers["cache-control"] == "no-store"

    with pytest.raises(WebSocketDisconnect) as ws_no_origin:
        with tc.websocket_connect("/ws/agent"):
            pass
    assert ws_no_origin.value.code == 1008

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "secret-route-tok")
    sync_settings(local_app)
    assert tc.get("/api/auth/ping").status_code == 401
    r_tok_ping = tc.get(
        "/api/auth/ping", headers={"authorization": "Bearer secret-route-tok"}
    )
    assert r_tok_ping.status_code == 200
    assert r_tok_ping.headers["cache-control"] == "no-store"
    assert r_tok_ping.json() == {"authenticated": True, "auth_mode": "token"}
    assert (
        tc.post(
            "/api/maps/static-url",
            content=b"{}",
            headers={
                "content-type": "application/json",
                "authorization": "Bearer secret-route-tok",
            },
        ).status_code
        == 403
    )
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)

    monkeypatch.setenv("PROXY_IAP_AUDIENCE", TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_IAP_AUTH_MODE", "iam")
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    sync_settings(local_app)
    tok_iam = sign_es256_jwt(priv_ec, kid="kid-route-auth")

    r_bad_host = tc.get("/api/auth/ping", headers={"host": "evil.example.com"})
    assert r_bad_host.status_code == 400
    assert r_bad_host.headers["cache-control"] == "no-store"

    r_iam_ping = tc.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_iam},
    )
    assert r_iam_ping.status_code == 200
    assert r_iam_ping.headers["cache-control"] == "no-store"
    assert r_iam_ping.json() == {"authenticated": True, "auth_mode": "iam"}

    r_iam_post_no_origin = tc.post(
        "/api/maps/static-url",
        content=b"{}",
        headers={
            "host": TEST_IAP_HOST,
            "content-type": "application/json",
            "x-goog-iap-jwt-assertion": tok_iam,
        },
    )
    assert r_iam_post_no_origin.status_code == 403
    assert r_iam_post_no_origin.headers["cache-control"] == "no-store"

    monkeypatch.setenv("PROXY_IAP_AUTH_MODE", "gcip")
    monkeypatch.setenv("PROXY_IAP_GCIP_PROJECT_ID", "demo-proj")
    monkeypatch.setenv("PROXY_IAP_GCIP_TENANT_ID", "tenant-abc")
    monkeypatch.setenv("PROXY_IAP_ALLOWED_EMAILS", "alice@partner.example")
    sync_settings(local_app)
    gcip_prefix = "securetoken.google.com/demo-proj/tenant-abc:"
    tok_gcip = sign_es256_jwt(
        priv_ec,
        kid="kid-route-auth",
        iss="https://cloud.google.com/iap",
        sub=f"{gcip_prefix}uid-1",
        email=f"{gcip_prefix}alice@partner.example",
        extra_claims={
            "identity_source": "GCIP",
            "gcip": {
                "sub": "uid-1",
                "email": "alice@partner.example",
                "email_verified": True,
                "firebase": {"tenant": "tenant-abc", "sign_in_provider": "password"},
            },
        },
    )
    r_gcip_ping = tc.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip},
    )
    assert r_gcip_ping.status_code == 200
    assert r_gcip_ping.headers["cache-control"] == "no-store"
    assert r_gcip_ping.json() == {"authenticated": True, "auth_mode": "gcip"}


def test_frozen_settings_single_snapshot_static_dir_override_and_redacted_repr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """create_app freezes one settings snapshot across lifespan and redacts sensitive fields in repr()."""
    bad_dist = tmp_path / "env_dist"
    (bad_dist / "assets").mkdir(parents=True)
    (bad_dist / "index.html").write_text("unbuilt script-src 'self' 'unsafe-inline'", encoding="utf-8")
    monkeypatch.setenv("PROXY_STATIC_DIR", str(bad_dist))
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("PROXY_IAP_AUDIENCE", raising=False)

    app_no_static = main.create_app(static_dir="")
    assert app_no_static.state.settings.static_dir == ""

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "post-boot-token-ignored")
    with LoopbackTestClient(app_no_static) as tc_frozen:
        assert tc_frozen.get("/").status_code == 404
        r_ping = tc_frozen.get("/api/auth/ping")
        assert r_ping.status_code == 200
        assert r_ping.json() == {"authenticated": True, "auth_mode": "local"}

    signing_b64 = base64.urlsafe_b64encode(b"0123456789abcdef01234567").decode("ascii")
    sensitive_settings = config.ProxySettings.from_env(
        {
            "PROXY_AUTH_TOKEN": "super-secret-bearer-token",
            "PROXY_MAPS_STATIC_API_KEY": "AIzaSyReprSecretMapsKey123",
            "PROXY_MAPS_STATIC_SIGNING_SECRET": signing_b64,
            "PROXY_IAP_AUDIENCE": TEST_IAP_AUDIENCE,
            "PROXY_IAP_AUTH_MODE": "gcip",
            "PROXY_IAP_GCIP_PROJECT_ID": "demo-proj",
            "PROXY_IAP_GCIP_TENANT_ID": "tenant-abc",
            "PROXY_IAP_ALLOWED_EMAILS": "secret-reviewer@partner.example",
            "PROXY_IAP_ALLOWED_DOMAINS": "secret-domain.example",
            "PROXY_IAP_DENIED_EMAILS": "denied-reviewer@partner.example",
            "PROXY_ALLOWED_HOSTS": TEST_IAP_HOST,
            "PROXY_ALLOWED_ORIGINS": TEST_IAP_ORIGIN,
        }
    )
    rendered = f"{sensitive_settings!r} {sensitive_settings.iap_gcip_policy!r}"
    for secret_str in (
        "super-secret-bearer-token",
        "AIzaSyReprSecretMapsKey123",
        signing_b64,
        "0123456789abcdef",
        "secret-reviewer@partner.example",
        "secret-domain.example",
        "denied-reviewer@partner.example",
    ):
        assert secret_str not in rendered
