"""Unit and ASGI integration tests for mutual IAP IAM/GCIP mode isolation."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from starlette.types import Message

from iap_helpers import (
    PRODUCTION_INDEX_HTML,
    TEST_IAP_AUDIENCE,
    TEST_IAP_HOST,
    TEST_IAP_ORIGIN,
    generate_p256_keypair,
    sign_es256_jwt,
)
from proxy import config, iap, main

_PROJECT_ID = "demo-bank-proj"
_MIXED_TENANT = "cloudbank-ExtDemo-AbC12"
_PREFIX = f"securetoken.google.com/{_PROJECT_ID}/{_MIXED_TENANT}:"
_OMIT = object()
_DEFAULT = object()


def _build_gcip_token(
    private_key: ec.EllipticCurvePrivateKey,
    *,
    email: str = "Reviewer@Partner.example",
    uid: str = "uid-reviewer-01",
    project_id: str = _PROJECT_ID,
    tenant_id: str = _MIXED_TENANT,
    provider: str = "password",
    email_verified: Any = True,
    as_json_string: bool = False,
    identity_source: Any = "GCIP",
    gcip_email_override: Any = _DEFAULT,
    gcip_sub_override: Any = _DEFAULT,
    gcip_tenant_override: Any = _DEFAULT,
) -> str:
    prefix = f"securetoken.google.com/{project_id}/{tenant_id}:"
    gcip_obj: dict[str, Any] = {
        "email": email if gcip_email_override is _DEFAULT else gcip_email_override,
        "firebase": {
            "tenant": (
                tenant_id if gcip_tenant_override is _DEFAULT else gcip_tenant_override
            ),
            "sign_in_provider": provider,
        },
    }
    if gcip_sub_override is not _OMIT:
        gcip_obj["sub"] = uid if gcip_sub_override is _DEFAULT else gcip_sub_override
    if email_verified is not _OMIT:
        gcip_obj["email_verified"] = email_verified

    gcip_claim: Any = json.dumps(gcip_obj) if as_json_string else gcip_obj
    extra: dict[str, Any] = {"gcip": gcip_claim}
    if identity_source is not _OMIT:
        extra["identity_source"] = identity_source
    return sign_es256_jwt(
        private_key,
        sub=f"{prefix}{uid}",
        email=f"{prefix}{email}",
        extra_claims=extra,
    )


def _set_gcip_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowed_emails: str = "reviewer@partner.example",
    allowed_domains: str = "internal.example",
    denied_emails: str = "",
    allowed_providers: str | None = "password,google.com",
    tenant_id: str = _MIXED_TENANT,
) -> None:
    monkeypatch.setenv("PROXY_IAP_AUDIENCE", TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.setenv("PROXY_IAP_AUTH_MODE", "gcip")
    monkeypatch.setenv("PROXY_IAP_GCIP_PROJECT_ID", _PROJECT_ID)
    monkeypatch.setenv("PROXY_IAP_GCIP_TENANT_ID", tenant_id)
    if allowed_emails:
        monkeypatch.setenv("PROXY_IAP_ALLOWED_EMAILS", allowed_emails)
    else:
        monkeypatch.delenv("PROXY_IAP_ALLOWED_EMAILS", raising=False)
    if allowed_domains:
        monkeypatch.setenv("PROXY_IAP_ALLOWED_DOMAINS", allowed_domains)
    else:
        monkeypatch.delenv("PROXY_IAP_ALLOWED_DOMAINS", raising=False)
    if denied_emails:
        monkeypatch.setenv("PROXY_IAP_DENIED_EMAILS", denied_emails)
    else:
        monkeypatch.delenv("PROXY_IAP_DENIED_EMAILS", raising=False)
    if allowed_providers is not None:
        monkeypatch.setenv("PROXY_IAP_ALLOWED_PROVIDERS", allowed_providers)
    else:
        monkeypatch.delenv("PROXY_IAP_ALLOWED_PROVIDERS", raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)


def _set_iam_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROXY_IAP_AUDIENCE", TEST_IAP_AUDIENCE)
    monkeypatch.setenv("PROXY_ALLOWED_HOSTS", TEST_IAP_HOST)
    monkeypatch.setenv("PROXY_ALLOWED_ORIGINS", TEST_IAP_ORIGIN)
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    monkeypatch.delenv("PROXY_IAP_AUTH_MODE", raising=False)
    for var_name in iap.GCIP_ENV_VARS:
        monkeypatch.delenv(var_name, raising=False)
    monkeypatch.delenv("PROXY_AUTH_TOKEN", raising=False)


def _make_verifier() -> tuple[ec.EllipticCurvePrivateKey, iap.IapVerifier]:
    priv_ec, pem_ec = generate_p256_keypair()

    async def certs() -> dict[str, str]:
        return {"kid-1": pem_ec}

    return priv_ec, iap.IapVerifier(cert_fetcher=certs)


def _default_policy(**overrides: Any) -> iap.IapGcipPolicy:
    base: dict[str, Any] = {
        "project_id": _PROJECT_ID,
        "tenant_id": _MIXED_TENANT,
        "allowed_emails": frozenset({"reviewer@partner.example"}),
        "allowed_domains": frozenset({"internal.example"}),
        "denied_emails": frozenset({"revoked@internal.example"}),
        "allowed_providers": frozenset({"password", "google.com"}),
    }
    base.update(overrides)
    return iap.IapGcipPolicy(**base)


# -- Policy & startup configuration validation --


def test_parse_iap_auth_mode_defaults_and_rejects_invalid() -> None:
    assert iap.parse_gcip_policy_from_env({}) == ("iam", None)
    assert iap.parse_gcip_policy_from_env({"PROXY_IAP_AUTH_MODE": "IAM"}) == ("iam", None)
    for bad_mode in ("external", "oauth", "gcip\n", "  "):
        with pytest.raises(ValueError):
            iap.parse_iap_auth_mode(bad_mode)


@pytest.mark.parametrize("var_name", iap.GCIP_ENV_VARS)
def test_iam_mode_rejects_any_gcip_env_var(var_name: str) -> None:
    with pytest.raises(ValueError, match=var_name):
        iap.parse_gcip_policy_from_env({var_name: "some-value"})


def test_gcip_provider_parsing_unset_vs_empty_vs_subset() -> None:
    base = {
        "PROXY_IAP_AUTH_MODE": "gcip",
        "PROXY_IAP_GCIP_PROJECT_ID": _PROJECT_ID,
        "PROXY_IAP_GCIP_TENANT_ID": _MIXED_TENANT,
        "PROXY_IAP_ALLOWED_EMAILS": "Reviewer@Partner.Example",
        "PROXY_IAP_ALLOWED_DOMAINS": "Internal.Example",
        "PROXY_IAP_DENIED_EMAILS": "Revoked@Internal.Example",
    }
    # Omitted -> defaults to both supported providers, preserves mixed-case tenant,
    # and normalizes emails and domains to lowercase
    mode_unset, policy_unset = iap.parse_gcip_policy_from_env(base)
    assert mode_unset == "gcip"
    assert policy_unset is not None
    assert policy_unset.tenant_id == _MIXED_TENANT
    assert policy_unset.allowed_emails == frozenset({"reviewer@partner.example"})
    assert policy_unset.allowed_domains == frozenset({"internal.example"})
    assert policy_unset.denied_emails == frozenset({"revoked@internal.example"})
    assert policy_unset.allowed_providers == frozenset({"password", "google.com"})

    # Explicitly set empty or whitespace-only -> fails closed
    for empty_val in ("", "   "):
        with pytest.raises(ValueError, match="PROXY_IAP_ALLOWED_PROVIDERS"):
            iap.parse_gcip_policy_from_env({**base, "PROXY_IAP_ALLOWED_PROVIDERS": empty_val})

    # Single-provider subset -> exact match
    _, policy_single = iap.parse_gcip_policy_from_env(
        {**base, "PROXY_IAP_ALLOWED_PROVIDERS": "password"}
    )
    assert policy_single is not None
    assert policy_single.allowed_providers == frozenset({"password"})


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"PROXY_IAP_ALLOWED_EMAILS": "*@partner.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": "reviewer@partner.example,"},
        {"PROXY_IAP_ALLOWED_EMAILS": "not-an-email"},
        {"PROXY_IAP_ALLOWED_EMAILS": ".leading@partner.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": "trailing.@partner.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": "double..dot@partner.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": f"{'a' * 65}@partner.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": f"a@{'.'.join(['x' * 50] * 6)}.com"},
        {"PROXY_IAP_ALLOWED_DOMAINS": "*.internal.example"},
        {"PROXY_IAP_ALLOWED_DOMAINS": "@internal.example"},
        {"PROXY_IAP_ALLOWED_DOMAINS": "internal.example,"},
        {"PROXY_IAP_ALLOWED_DOMAINS": f"{'.'.join(['x' * 50] * 6)}.com"},
        {"PROXY_IAP_ALLOWED_EMAILS": "a@b.example", "PROXY_IAP_DENIED_EMAILS": ".bad@b.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": "a@b.example", "PROXY_IAP_DENIED_EMAILS": "a..b@b.example"},
        {"PROXY_IAP_ALLOWED_EMAILS": "a@b.example", "PROXY_IAP_ALLOWED_PROVIDERS": "anonymous"},
        {
            "PROXY_IAP_ALLOWED_EMAILS": "a@b.example",
            "PROXY_IAP_ALLOWED_PROVIDERS": "password,phone",
        },
    ],
)
def test_gcip_policy_rejects_malformed_or_missing_entries(extra: dict[str, str]) -> None:
    env = {
        "PROXY_IAP_AUTH_MODE": "gcip",
        "PROXY_IAP_GCIP_PROJECT_ID": _PROJECT_ID,
        "PROXY_IAP_GCIP_TENANT_ID": _MIXED_TENANT,
        **extra,
    }
    with pytest.raises(ValueError):
        iap.parse_gcip_policy_from_env(env)


def test_startup_validation_enforces_gcip_invariants(monkeypatch: pytest.MonkeyPatch) -> None:
    # GCIP mode without PROXY_IAP_AUDIENCE fails closed
    _set_gcip_env(monkeypatch)
    monkeypatch.delenv("PROXY_IAP_AUDIENCE", raising=False)
    with pytest.raises(RuntimeError, match="PROXY_IAP_AUDIENCE"):
        config.validate_runtime_security_config()

    # GCIP mode with explicit empty PROXY_IAP_ALLOWED_PROVIDERS fails closed
    _set_gcip_env(monkeypatch, allowed_providers="")
    with pytest.raises(RuntimeError, match="PROXY_IAP_ALLOWED_PROVIDERS"):
        config.validate_runtime_security_config()

    # IAM mode with GCIP env vars fails closed
    _set_iam_env(monkeypatch)
    monkeypatch.setenv("PROXY_IAP_ALLOWED_EMAILS", "reviewer@partner.example")
    with pytest.raises(RuntimeError, match="PROXY_IAP_ALLOWED_EMAILS"):
        config.validate_runtime_security_config()

    # Valid GCIP startup succeeds
    _set_gcip_env(monkeypatch)
    config.validate_runtime_security_config()


# -- GCIP token verification (wire shapes, providers, prefix case, overlaps, null/omitted) --


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("as_json_string", "provider", "email", "uid"),
    [
        (False, "password", "Reviewer@Partner.Example", "uid-reviewer-01"),
        (True, "google.com", "Colleague@Internal.Example", "uid-google-02"),
    ],
)
async def test_gcip_accepts_object_and_json_string_wire_shapes_for_allowed_providers(
    as_json_string: bool,
    provider: str,
    email: str,
    uid: str,
) -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()
    token = _build_gcip_token(
        priv_ec,
        email=email,
        uid=uid,
        provider=provider,
        as_json_string=as_json_string,
    )
    principal = await verifier.verify_token(
        token, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
    )
    assert principal == iap.IapPrincipal(sub=f"{_PREFIX}{uid}")
    assert not hasattr(principal, "email")


@pytest.mark.asyncio
async def test_gcip_identity_source_and_nested_sub_omission_vs_null_vs_conflict() -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()

    # True omission of identity_source and gcip.sub is permitted
    tok_omitted = _build_gcip_token(
        priv_ec, identity_source=_OMIT, gcip_sub_override=_OMIT
    )
    principal = await verifier.verify_token(
        tok_omitted, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
    )
    assert principal.sub == f"{_PREFIX}uid-reviewer-01"

    # Explicit JSON null for identity_source fails closed in both modes
    tok_null_src_gcip = _build_gcip_token(priv_ec, identity_source=None)
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(
            tok_null_src_gcip, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )

    tok_null_src_iam = sign_es256_jwt(priv_ec, extra_claims={"identity_source": None})
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(
            tok_null_src_iam, (TEST_IAP_AUDIENCE,), auth_mode="iam"
        )

    # Explicit JSON null or mismatching gcip.sub fails closed
    for bad_sub in (None, "uid-other"):
        tok_bad_sub = _build_gcip_token(priv_ec, uid="uid-a", gcip_sub_override=bad_sub)
        with pytest.raises(iap.IapForbiddenError):
            await verifier.verify_token(
                tok_bad_sub, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
            )


@pytest.mark.asyncio
async def test_gcip_overlapping_grants_and_denylist_precedence() -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy(
        allowed_emails=frozenset({"reviewer@partner.example", "dual@partner.example"}),
        allowed_domains=frozenset({"internal.example"}),
        denied_emails=frozenset({"revoked@internal.example", "dual@partner.example"}),
    )

    # Denied email overrides allowed_domains
    tok_denied_domain = _build_gcip_token(
        priv_ec, email="Revoked@Internal.Example", provider="google.com"
    )
    with pytest.raises(iap.IapForbiddenError) as exc_dom:
        await verifier.verify_token(
            tok_denied_domain, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )
    assert "revoked@internal.example" not in str(exc_dom.value).lower()

    # Denied email overrides direct allowed_emails membership
    tok_denied_direct = _build_gcip_token(
        priv_ec, email="Dual@Partner.Example", provider="password"
    )
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_denied_direct, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )

    # Exact email removed while covering domain remains -> still allowed
    domain_only = _default_policy(
        allowed_emails=frozenset(),
        allowed_domains=frozenset({"partner.example"}),
        denied_emails=frozenset(),
    )
    tok_pw = _build_gcip_token(priv_ec, email="reviewer@partner.example", provider="password")
    assert (
        await verifier.verify_token(
            tok_pw, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=domain_only
        )
    ).sub == f"{_PREFIX}uid-reviewer-01"

    # Unlisted email and domain -> forbidden
    tok_outsider = _build_gcip_token(priv_ec, email="outsider@unlisted.example")
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_outsider, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )


@pytest.mark.asyncio
async def test_gcip_enforces_configured_provider_subset_and_rejects_bad_providers() -> None:
    priv_ec, verifier = _make_verifier()
    password_only = _default_policy(allowed_providers=frozenset({"password"}))

    tok_password = _build_gcip_token(priv_ec, provider="password")
    assert (
        await verifier.verify_token(
            tok_password, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=password_only
        )
    ).sub == f"{_PREFIX}uid-reviewer-01"

    # Valid signed google.com token rejected when policy restricts to password only
    tok_google = _build_gcip_token(priv_ec, provider="google.com")
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_google, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=password_only
        )

    # Unsupported providers rejected even when both standard providers are enabled
    both = _default_policy()
    for bad_provider in ("anonymous", "phone", "oidc.other", ""):
        tok_bad = _build_gcip_token(priv_ec, provider=bad_provider)
        with pytest.raises(iap.IapForbiddenError):
            await verifier.verify_token(
                tok_bad, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=both
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_verified", [_OMIT, False, "true", 1, None])
async def test_gcip_rejects_missing_or_non_true_email_verified(bad_verified: Any) -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()
    tok = _build_gcip_token(priv_ec, email_verified=bad_verified)
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )


@pytest.mark.asyncio
async def test_gcip_case_sensitive_tenant_prefix_and_email_validation() -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()

    # Wrong-case tenant in prefix or nested firebase.tenant fails closed
    tok_wrong_prefix = _build_gcip_token(
        priv_ec, tenant_id=_MIXED_TENANT.lower(), gcip_tenant_override=_MIXED_TENANT
    )
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_wrong_prefix, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )

    tok_wrong_claim = _build_gcip_token(
        priv_ec, tenant_id=_MIXED_TENANT, gcip_tenant_override=_MIXED_TENANT.lower()
    )
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_wrong_claim, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )

    # Malformed dot-atom emails in claims fail closed with IapAuthError
    for bad_email in (".lead@partner.example", "trail.@partner.example", "a..b@partner.example"):
        tok_bad_email = _build_gcip_token(priv_ec, email=bad_email)
        with pytest.raises(iap.IapAuthError):
            await verifier.verify_token(
                tok_bad_email, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
            )

    # Mismatched gcip.email vs IAP top-level email fails closed
    tok_mismatch = _build_gcip_token(
        priv_ec, email="reviewer@partner.example", gcip_email_override="other@partner.example"
    )
    with pytest.raises(iap.IapForbiddenError):
        await verifier.verify_token(
            tok_mismatch, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_gcip",
    [{}, "", "not-json", "[]", '"double-encoded"', "true", "42", [1, 2], 123],
)
async def test_gcip_rejects_malformed_gcip_claim_shapes(bad_gcip: Any) -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()
    tok = sign_es256_jwt(
        priv_ec,
        sub=f"{_PREFIX}uid-1",
        email=f"{_PREFIX}reviewer@partner.example",
        extra_claims={"gcip": bad_gcip, "identity_source": "GCIP"},
    )
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(
            tok, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )


def test_decode_gcip_claim_translates_encoding_size_and_recursion_errors() -> None:
    with pytest.raises(iap.IapAuthError, match="encoding"):
        iap._decode_gcip_claim("\ud800")

    oversized_claim = '{"pad":"' + ("x" * iap.MAX_GCIP_CLAIM_BYTES) + '"}'
    assert len(oversized_claim.encode("utf-8")) > iap.MAX_GCIP_CLAIM_BYTES
    with pytest.raises(iap.IapAuthError, match="oversized"):
        iap._decode_gcip_claim(oversized_claim)

    # Even within the size cap, deeply nested arrays trigger RecursionError -> IapAuthError
    nested_in_cap = "[" * 2000 + "]" * 2000
    assert len(nested_in_cap.encode("utf-8")) <= iap.MAX_GCIP_CLAIM_BYTES
    with pytest.raises(iap.IapAuthError):
        iap._decode_gcip_claim(nested_in_cap)


@pytest.mark.asyncio
async def test_mutual_mode_isolation_rejects_opposite_mode_signed_assertions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    priv_ec, verifier = _make_verifier()
    policy = _default_policy()

    tok_iam = sign_es256_jwt(
        priv_ec, sub="accounts.google.com:100001", email="alice@internal.example"
    )
    with pytest.raises(iap.IapAuthError):
        await verifier.verify_token(
            tok_iam, (TEST_IAP_AUDIENCE,), auth_mode="gcip", gcip_policy=policy
        )

    gcip_like_for_iam = [
        _build_gcip_token(priv_ec, provider="password"),
        _build_gcip_token(priv_ec, provider="google.com", as_json_string=True),
        sign_es256_jwt(priv_ec, extra_claims={"gcip": {}}),
        sign_es256_jwt(priv_ec, extra_claims={"identity_source": "GCIP"}),
        sign_es256_jwt(priv_ec, sub=f"{_PREFIX}uid-1", email="alice@internal.example"),
        sign_es256_jwt(priv_ec, sub="accounts.google.com:100001", email=f"{_PREFIX}alice@internal.example"),
    ]
    with caplog.at_level(logging.WARNING):
        for bad_tok in gcip_like_for_iam:
            with pytest.raises(iap.IapAuthError):
                await verifier.verify_token(bad_tok, (TEST_IAP_AUDIENCE,), auth_mode="iam")
    assert "reviewer@partner.example" not in caplog.text.lower()


# -- ASGI HTTP, HTML 403 recovery page, WebSocket, and /api/auth/ping tests --


@pytest.mark.asyncio
async def test_asgi_mutual_isolation_and_html_403_recovery_page(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    priv_ec, verifier = _make_verifier()

    static_dir = tmp_path / "dist"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text(PRODUCTION_INDEX_HTML, encoding="utf-8")
    monkeypatch.setenv("PROXY_STATIC_DIR", str(static_dir))
    local_app = main.create_app(static_dir=str(static_dir), iap_verifier=verifier)
    client = TestClient(local_app)

    tok_iam = sign_es256_jwt(
        priv_ec, sub="accounts.google.com:100001", email="alice@internal.example"
    )
    tok_gcip_allowed = _build_gcip_token(priv_ec, email="reviewer@partner.example")
    tok_gcip_denied = _build_gcip_token(priv_ec, email="outsider@unlisted.example")

    async def invoke_ws(token: str, *, with_http_ext: bool) -> list[dict[str, Any]]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "websocket.connect"})
        scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "wss",
            "path": "/ws/agent",
            "raw_path": b"/ws/agent",
            "query_string": b"",
            "headers": [
                (b"host", TEST_IAP_HOST.encode("ascii")),
                (b"origin", TEST_IAP_ORIGIN.encode("ascii")),
                (b"x-goog-iap-jwt-assertion", token.encode("ascii")),
            ],
            "client": ("169.254.8.1", 51000),
            "subprotocols": [],
        }
        if with_http_ext:
            scope["extensions"] = {"websocket.http.response": {}}

        async def receive() -> Message:
            return await inbox.get()

        async def send(msg: Message) -> None:
            sent.append(dict(msg))

        await local_app(scope, receive, send)
        return sent

    # IAM mode rejects signed GCIP assertions on /, /api/auth/ping, and /ws/agent
    _set_iam_env(monkeypatch)
    local_app.state.settings = config.ProxySettings.from_env(static_dir=str(static_dir))
    assert client.get(
        "/", headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip_allowed}
    ).status_code == 401
    assert client.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip_allowed},
    ).status_code == 401
    ws_gcip_in_iam = await invoke_ws(tok_gcip_allowed, with_http_ext=True)
    assert not any(e["type"] == "websocket.accept" for e in ws_gcip_in_iam)
    assert ws_gcip_in_iam[0]["status"] == 401

    r_iam_ping = client.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_iam},
    )
    assert r_iam_ping.status_code == 200
    assert r_iam_ping.headers["cache-control"] == "no-store"
    assert r_iam_ping.json() == {"authenticated": True, "auth_mode": "iam"}

    # GCIP mode rejects signed IAM assertions on /, /api/auth/ping, and /ws/agent
    _set_gcip_env(monkeypatch)
    local_app.state.settings = config.ProxySettings.from_env(static_dir=str(static_dir))
    assert client.get(
        "/", headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_iam}
    ).status_code == 401
    assert client.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_iam},
    ).status_code == 401
    ws_iam_in_gcip = await invoke_ws(tok_iam, with_http_ext=True)
    assert not any(e["type"] == "websocket.accept" for e in ws_iam_in_gcip)
    assert ws_iam_in_gcip[0]["status"] == 401

    # Bad Host on /api/auth/ping returns 400 with Cache-Control: no-store
    r_bad_host = client.get("/api/auth/ping", headers={"host": "evil.example"})
    assert r_bad_host.status_code == 400
    assert r_bad_host.headers["cache-control"] == "no-store"

    # Disallowed top-level navigation -> zero-script HTML 403 with GCIP_SIGNOUT link
    r_nav_403 = client.get(
        "/",
        headers={
            "host": TEST_IAP_HOST,
            "accept": "text/html,application/xhtml+xml",
            "sec-fetch-mode": "navigate",
            "sec-fetch-dest": "document",
            "x-goog-iap-jwt-assertion": tok_gcip_denied,
        },
    )
    assert r_nav_403.status_code == 403
    assert r_nav_403.headers["content-type"].startswith("text/html")
    assert r_nav_403.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in r_nav_403.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r_nav_403.headers["content-security-policy"]
    assert r_nav_403.headers["x-frame-options"] == "DENY"
    assert "/?gcp-iap-mode=GCIP_SIGNOUT" in r_nav_403.text
    assert "<script" not in r_nav_403.text.lower()
    assert "outsider@unlisted.example" not in r_nav_403.text.lower()

    # Iframe navigation and XHR /api/auth/ping stay plain text 403
    r_iframe = client.get(
        "/",
        headers={
            "host": TEST_IAP_HOST,
            "accept": "text/html",
            "sec-fetch-mode": "navigate",
            "sec-fetch-dest": "iframe",
            "x-goog-iap-jwt-assertion": tok_gcip_denied,
        },
    )
    assert r_iframe.status_code == 403
    assert r_iframe.headers["content-type"].startswith("text/plain")

    r_xhr = client.get(
        "/api/auth/ping",
        headers={
            "host": TEST_IAP_HOST,
            "accept": "text/html",
            "x-requested-with": "XMLHttpRequest",
            "x-goog-iap-jwt-assertion": tok_gcip_denied,
        },
    )
    assert r_xhr.status_code == 403
    assert r_xhr.headers["content-type"].startswith("text/plain")
    assert r_xhr.headers["cache-control"] == "no-store"

    # Disallowed GCIP WebSocket rejected before accept
    ws_denied_ext = await invoke_ws(tok_gcip_denied, with_http_ext=True)
    assert not any(e["type"] == "websocket.accept" for e in ws_denied_ext)
    assert ws_denied_ext[0]["status"] == 403
    assert await invoke_ws(tok_gcip_denied, with_http_ext=False) == [
        {"type": "websocket.close", "code": 1008}
    ]

    # Allowed GCIP user succeeds on / and /api/auth/ping
    assert client.get(
        "/", headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip_allowed}
    ).status_code == 200
    r_gcip_ping = client.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip_allowed},
    )
    assert r_gcip_ping.status_code == 200
    assert r_gcip_ping.headers["cache-control"] == "no-store"
    assert r_gcip_ping.json() == {"authenticated": True, "auth_mode": "gcip"}

    # IAP + token dual enforcement on /api/auth/ping
    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dual-secret-token")
    local_app.state.settings = config.ProxySettings.from_env(static_dir=str(static_dir))
    assert client.get(
        "/api/auth/ping",
        headers={"host": TEST_IAP_HOST, "x-goog-iap-jwt-assertion": tok_gcip_allowed},
    ).status_code == 401
    assert client.get(
        "/api/auth/ping",
        headers={
            "host": TEST_IAP_HOST,
            "x-goog-iap-jwt-assertion": tok_gcip_allowed,
            "x-proxy-token": "dual-secret-token",
        },
    ).status_code == 200
    assert client.get(
        "/api/auth/ping",
        headers={
            "host": TEST_IAP_HOST,
            "x-goog-iap-jwt-assertion": tok_iam,
            "x-proxy-token": "dual-secret-token",
        },
    ).status_code == 401


@pytest.mark.asyncio
async def test_auth_ping_local_and_token_only_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var_name in (
        "PROXY_IAP_AUDIENCE",
        "PROXY_IAP_AUTH_MODE",
        "PROXY_AUTH_TOKEN",
        "PROXY_ALLOW_REMOTE",
        "PROXY_HOST",
        "PROXY_ALLOWED_HOSTS",
        "PROXY_ALLOWED_ORIGINS",
        *iap.GCIP_ENV_VARS,
    ):
        monkeypatch.delenv(var_name, raising=False)

    local_app = main.create_app(static_dir="")

    async def call_ping(
        client_host: str,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        sent: list[dict[str, Any]] = []
        inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        await inbox.put({"type": "http.request", "body": b"", "more_body": False})
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/auth/ping",
            "raw_path": b"/api/auth/ping",
            "query_string": b"",
            "headers": [(b"host", b"127.0.0.1:8765"), *(extra_headers or [])],
            "client": (client_host, 50000),
        }

        async def receive() -> Message:
            return await inbox.get()

        async def send(msg: Message) -> None:
            sent.append(dict(msg))

        await local_app(scope, receive, send)
        status = int(sent[0]["status"])
        hdrs = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in sent[0]["headers"]
        }
        body = b"".join(e.get("body", b"") for e in sent[1:])
        return status, hdrs, body

    status, hdrs, body = await call_ping("127.0.0.1")
    assert status == 200
    assert hdrs["cache-control"] == "no-store"
    assert json.loads(body) == {"authenticated": True, "auth_mode": "local"}

    status_rem, hdrs_rem, _ = await call_ping("203.0.113.10")
    assert status_rem == 403
    assert hdrs_rem["cache-control"] == "no-store"

    monkeypatch.setenv("PROXY_HOST", "198.51.100.10")
    local_app.state.settings = config.ProxySettings.from_env(static_dir="")
    status_bind, _, _ = await call_ping("127.0.0.1")
    assert status_bind == 403
    monkeypatch.delenv("PROXY_HOST", raising=False)

    monkeypatch.setenv("PROXY_AUTH_TOKEN", "dev-only-token")
    local_app.state.settings = config.ProxySettings.from_env(static_dir="")
    status_no_tok, hdrs_no_tok, _ = await call_ping("127.0.0.1")
    assert status_no_tok == 401
    assert hdrs_no_tok["cache-control"] == "no-store"

    assert (await call_ping("127.0.0.1", [(b"x-proxy-token", b"wrong")]))[0] == 401
    status_hdr, hdrs_ok, body_ok = await call_ping(
        "127.0.0.1", [(b"x-proxy-token", b"dev-only-token")]
    )
    assert status_hdr == 200
    assert hdrs_ok["cache-control"] == "no-store"
    assert json.loads(body_ok) == {"authenticated": True, "auth_mode": "token"}

    status_bearer, _, body_bearer = await call_ping(
        "127.0.0.1", [(b"authorization", b"Bearer dev-only-token")]
    )
    assert status_bearer == 200
    assert json.loads(body_bearer) == {"authenticated": True, "auth_mode": "token"}

    assert (await call_ping("203.0.113.10", [(b"x-proxy-token", b"dev-only-token")]))[0] == 403
    monkeypatch.setenv("PROXY_ALLOW_REMOTE", "1")
    local_app.state.settings = config.ProxySettings.from_env(static_dir="")
    assert (await call_ping("203.0.113.10", [(b"x-proxy-token", b"dev-only-token")]))[0] == 200
