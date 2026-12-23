"""Static production SPA serving and strict CSP meta validation."""
from __future__ import annotations

import functools
import mimetypes
import os
from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.responses import PlainTextResponse

from .middleware import static_peer_allowed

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
    static_root: Path
    index_path: Path
    assets_root: Path
    security_headers: Mapping[str, str]


class _CspMetaParser(HTMLParser):
    """Extract `<meta http-equiv="Content-Security-Policy" content="...">` values."""

    def __init__(self) -> None:
        super().__init__()
        self.csp_values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attr_map = {key.lower(): (val or "") for key, val in attrs}
        if attr_map.get("http-equiv", "").strip().lower() == "content-security-policy":
            self.csp_values.append(attr_map.get("content", ""))


def extract_and_validate_production_csp(index_html: str) -> str:
    """Derive hardened HTTP CSP from built `dist/index.html` and append `frame-ancestors 'none'`."""
    parser = _CspMetaParser()
    parser.feed(index_html)
    if not parser.csp_values:
        raise RuntimeError(
            'Static index.html is missing <meta http-equiv="Content-Security-Policy">'
        )
    if len(parser.csp_values) > 1:
        raise RuntimeError(
            "Static index.html contains multiple Content-Security-Policy meta tags"
        )

    raw_csp = parser.csp_values[0].strip()
    if not raw_csp or "\r" in raw_csp or "\n" in raw_csp:
        raise RuntimeError(
            "Static index.html Content-Security-Policy meta content is invalid"
        )

    directives: dict[str, list[str]] = {}
    ordered_parts: list[str] = []
    for chunk in raw_csp.split(";"):
        cleaned = " ".join(chunk.strip().split())
        if not cleaned:
            continue
        tokens = cleaned.split(" ")
        name = tokens[0].lower()
        if name in directives:
            raise RuntimeError(
                f"Duplicate CSP directive {name!r} in static index.html"
            )
        values = tokens[1:]
        directives[name] = values
        ordered_parts.append(cleaned)

    for required in ("default-src", "script-src", "connect-src", "img-src"):
        if required not in directives or not directives[required]:
            raise RuntimeError(
                f"Static index.html CSP is missing required directive {required!r}"
            )

    script_tokens = {tok.lower() for tok in directives["script-src"]}
    if (
        "'unsafe-inline'" in script_tokens
        or "'unsafe-eval'" in script_tokens
        or "*" in script_tokens
    ):
        raise RuntimeError(
            "Refusing static index.html with unsafe script-src CSP (dev or unhardened build)"
        )

    connect_tokens = [tok.lower() for tok in directives["connect-src"]]
    if connect_tokens != ["'self'"]:
        raise RuntimeError(
            "Refusing static index.html whose connect-src is not strict same-origin 'self'"
        )

    img_tokens = {tok.lower() for tok in directives["img-src"]}
    allowed_img_tokens = {"'self'", "data:", "https://maps.googleapis.com"}
    if "'self'" not in img_tokens or not img_tokens.issubset(allowed_img_tokens):
        raise RuntimeError(
            "Refusing static index.html whose img-src permits unauthorized image origins"
        )

    for dir_values in directives.values():
        lowered_vals = {tok.lower() for tok in dir_values}
        if "ws:" in lowered_vals or "wss:" in lowered_vals:
            raise RuntimeError(
                "Refusing static index.html containing bare ws: or wss: in CSP"
            )

    if "frame-ancestors" in directives:
        if [tok.lower() for tok in directives["frame-ancestors"]] != ["'none'"]:
            raise RuntimeError("Static index.html CSP frame-ancestors must be 'none'")
    else:
        ordered_parts.append("frame-ancestors 'none'")

    return "; ".join(ordered_parts)


@functools.lru_cache(maxsize=8)
def load_cached_static_bundle(
    resolved_root_str: str, index_mtime_ns: int
) -> StaticBundle:
    del index_mtime_ns
    static_root = Path(resolved_root_str)
    raw_index = static_root / "index.html"
    if raw_index.is_symlink():
        raise RuntimeError("Static index.html must not be a symlink")
    try:
        index_path = raw_index.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError("Static index.html does not exist") from exc
    if not index_path.is_relative_to(static_root) or not index_path.is_file():
        raise RuntimeError(
            "Static index.html must be a regular file inside PROXY_STATIC_DIR"
        )

    raw_assets = static_root / "assets"
    if raw_assets.is_symlink():
        raise RuntimeError("Static assets directory must not be a symlink")
    try:
        assets_root = raw_assets.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            "Static assets directory does not exist inside PROXY_STATIC_DIR"
        ) from exc
    if not assets_root.is_relative_to(static_root) or not assets_root.is_dir():
        raise RuntimeError(
            "Static assets path must be a directory inside PROXY_STATIC_DIR"
        )

    csp_header = extract_and_validate_production_csp(
        index_path.read_text(encoding="utf-8")
    )
    security_headers: dict[str, str] = {
        "Content-Security-Policy": csp_header,
        "Permissions-Policy": "microphone=(self), camera=(), geolocation=(self)",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "X-Frame-Options": "DENY",
    }
    return StaticBundle(
        static_root=static_root,
        index_path=index_path,
        assets_root=assets_root,
        security_headers=security_headers,
    )


def load_static_bundle(raw_static_dir: str) -> StaticBundle:
    try:
        static_root = Path(raw_static_dir).resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(
            f"PROXY_STATIC_DIR does not exist: {raw_static_dir!r}"
        ) from exc
    if not static_root.is_dir():
        raise RuntimeError("PROXY_STATIC_DIR must point to a directory")
    index_candidate = static_root / "index.html"
    if index_candidate.is_symlink() or not index_candidate.is_file():
        raise RuntimeError("PROXY_STATIC_DIR is missing a regular index.html file")
    stat_res = index_candidate.stat()
    return load_cached_static_bundle(str(static_root), stat_res.st_mtime_ns)


def _resolve_asset_media_type(asset_file: Path) -> str:
    ext = asset_file.suffix.lower()
    explicit = _EXPLICIT_ASSET_MEDIA_TYPES.get(ext)
    if explicit is not None:
        return explicit
    guessed, _ = mimetypes.guess_type(asset_file.name)
    return guessed or "application/octet-stream"


def _static_not_found(bundle: StaticBundle) -> PlainTextResponse:
    return PlainTextResponse(
        "Not Found",
        status_code=404,
        headers={**bundle.security_headers, "Cache-Control": "no-store"},
    )


def register_static_spa_routes(fastapi_app: FastAPI, static_dir_raw: str) -> None:
    @fastapi_app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_spa_index(request: Request) -> Response:
        if not static_peer_allowed(request):
            return PlainTextResponse(
                "Forbidden", status_code=403, headers={"Cache-Control": "no-store"}
            )
        active_dir = os.environ.get("PROXY_STATIC_DIR", "").strip() or static_dir_raw
        bundle = load_static_bundle(active_dir)
        return FileResponse(
            bundle.index_path,
            media_type="text/html",
            headers={**bundle.security_headers, "Cache-Control": "no-cache"},
        )

    @fastapi_app.api_route(
        "/assets/{asset_path:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    def serve_spa_asset(asset_path: str, request: Request) -> Response:
        if not static_peer_allowed(request):
            return PlainTextResponse(
                "Forbidden", status_code=403, headers={"Cache-Control": "no-store"}
            )
        active_dir = os.environ.get("PROXY_STATIC_DIR", "").strip() or static_dir_raw
        bundle = load_static_bundle(active_dir)

        if (
            not asset_path
            or "\x00" in asset_path
            or "\\" in asset_path
            or asset_path.startswith("/")
        ):
            return _static_not_found(bundle)

        segments = asset_path.split("/")
        if any(not seg or seg.startswith(".") for seg in segments):
            return _static_not_found(bundle)

        cursor = bundle.assets_root
        for seg in segments:
            cursor = cursor / seg
            if cursor.is_symlink():
                return _static_not_found(bundle)

        try:
            resolved = cursor.resolve(strict=True)
        except OSError:
            return _static_not_found(bundle)

        if not resolved.is_relative_to(bundle.assets_root) or not resolved.is_file():
            return _static_not_found(bundle)

        return FileResponse(
            resolved,
            media_type=_resolve_asset_media_type(resolved),
            headers={
                **bundle.security_headers,
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )
