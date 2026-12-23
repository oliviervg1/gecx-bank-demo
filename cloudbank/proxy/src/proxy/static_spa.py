"""Static production SPA serving with server-owned security headers."""
from __future__ import annotations

import mimetypes
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.responses import PlainTextResponse

from .middleware import static_peer_allowed

PRODUCTION_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://maps.googleapis.com; "
    "font-src 'self' data:; "
    "worker-src 'self' blob:; "
    "frame-src 'self'; "
    "child-src 'self' blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

STATIC_SECURITY_HEADERS: Mapping[str, str] = {
    "Content-Security-Policy": PRODUCTION_CSP,
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=(self)",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
}

_EXPLICIT_ASSET_MEDIA_TYPES: Mapping[str, str] = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".json": "application/json",
    ".wasm": "application/wasm",
}


@dataclass(frozen=True, slots=True)
class StaticBundle:
    index_bytes: bytes
    assets_root: Path


def load_static_bundle(raw_static_dir: str) -> StaticBundle:
    """Validate that PROXY_STATIC_DIR points to a built non-symlink production SPA directory."""
    try:
        static_root = Path(raw_static_dir).resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            f"PROXY_STATIC_DIR does not exist: {raw_static_dir!r}"
        ) from exc
    if not static_root.is_dir():
        raise RuntimeError("PROXY_STATIC_DIR must point to a directory")

    raw_index = static_root / "index.html"
    if raw_index.is_symlink() or not raw_index.is_file():
        raise RuntimeError("PROXY_STATIC_DIR is missing a regular index.html file")
    index_path = raw_index.resolve(strict=True)
    if not index_path.is_relative_to(static_root):
        raise RuntimeError("Static index.html must reside inside PROXY_STATIC_DIR")

    raw_assets = static_root / "assets"
    if raw_assets.is_symlink() or not raw_assets.is_dir():
        raise RuntimeError("PROXY_STATIC_DIR is missing a regular assets directory")
    assets_root = raw_assets.resolve(strict=True)
    if not assets_root.is_relative_to(static_root):
        raise RuntimeError("Static assets directory must reside inside PROXY_STATIC_DIR")

    index_bytes = index_path.read_bytes()
    index_html = index_bytes.decode("utf-8")
    if "script-src 'self' 'unsafe-inline'" in index_html or "connect-src 'self' ws:" in index_html:
        raise RuntimeError(
            "Refusing unbuilt dev index.html in PROXY_STATIC_DIR (build with Vite first)"
        )
    return StaticBundle(
        index_bytes=index_bytes,
        assets_root=assets_root,
    )


def _resolve_asset_media_type(asset_file: Path) -> str:
    explicit = _EXPLICIT_ASSET_MEDIA_TYPES.get(asset_file.suffix.lower())
    if explicit is not None:
        return explicit
    guessed, _ = mimetypes.guess_type(asset_file.name)
    return guessed or "application/octet-stream"


def _static_not_found() -> PlainTextResponse:
    return PlainTextResponse(
        "Not Found",
        status_code=404,
        headers={**STATIC_SECURITY_HEADERS, "Cache-Control": "no-store"},
    )


def register_static_spa_routes(fastapi_app: FastAPI, static_dir_raw: str) -> None:
    def _active_bundle(request: Request) -> StaticBundle:
        bound: StaticBundle | None = request.app.state.static_bundle
        if bound is not None:
            return bound
        return load_static_bundle(static_dir_raw)

    @fastapi_app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_spa_index(request: Request) -> Response:
        if not static_peer_allowed(request):
            return PlainTextResponse(
                "Forbidden", status_code=403, headers={"Cache-Control": "no-store"}
            )
        bundle = _active_bundle(request)
        headers = {
            **STATIC_SECURITY_HEADERS,
            "Cache-Control": "no-cache",
            "Content-Length": str(len(bundle.index_bytes)),
        }
        return Response(
            content=b"" if request.method == "HEAD" else bundle.index_bytes,
            media_type="text/html",
            headers=headers,
        )

    @fastapi_app.api_route(
        "/assets/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    def serve_spa_asset(asset_path: str, request: Request) -> Response:
        if not static_peer_allowed(request):
            return PlainTextResponse(
                "Forbidden", status_code=403, headers={"Cache-Control": "no-store"}
            )
        bundle = _active_bundle(request)

        if (
            not asset_path
            or "\x00" in asset_path
            or "\\" in asset_path
            or asset_path.startswith("/")
        ):
            return _static_not_found()

        segments = asset_path.split("/")
        if any(not seg or seg.startswith(".") for seg in segments):
            return _static_not_found()

        cursor = bundle.assets_root
        for seg in segments:
            cursor = cursor / seg
            if cursor.is_symlink():
                return _static_not_found()

        try:
            resolved = cursor.resolve(strict=True)
        except OSError:
            return _static_not_found()

        if not resolved.is_relative_to(bundle.assets_root) or not resolved.is_file():
            return _static_not_found()

        return FileResponse(
            resolved,
            media_type=_resolve_asset_media_type(resolved),
            headers={
                **STATIC_SECURITY_HEADERS,
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )
