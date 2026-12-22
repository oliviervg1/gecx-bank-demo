import json
from datetime import date
from typing import Any


def _build_geocode_request(query: str) -> dict[str, Any]:
    """Build search_places request payload matching live Google Maps MCP tools/list schema."""
    return {
        "textQuery": f"{query}, UK",
        "languageCode": "en-GB",
        "regionCode": "GB",
        "pageSize": 2,
    }


def _build_place_search_request(merchant: dict[str, Any]) -> dict[str, Any]:
    """Build venue search_places request payload matching live Google Maps MCP tools/list schema."""
    return {
        "textQuery": f"{merchant['name']}, {merchant['address']}, {merchant['postcode']}, UK",
        "languageCode": "en-GB",
        "regionCode": "GB",
        "pageSize": 2,
        "locationBias": {
            "circle": {
                "center": {
                    "latitude": float(merchant["lat"]),
                    "longitude": float(merchant["lng"]),
                },
                "radiusMeters": 500.0,
            }
        },
    }


def _build_route_request(
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
    mode_api: str,
    include_polyline: bool,
) -> dict[str, Any]:
    """Build compute_routes request payload matching live Google Maps MCP tools/list schema."""
    return {
        "origin": {"latLng": {"latitude": origin_lat, "longitude": origin_lng}},
        "destination": {"latLng": {"latitude": dest_lat, "longitude": dest_lng}},
        "travelMode": mode_api,
        "includePolyline": include_polyline,
    }


def _build_weather_request(city_display: str, target_date: date) -> dict[str, Any]:
    """Build lookup_weather request payload matching live Google Maps MCP tools/list schema."""
    return {
        "location": {"address": f"{city_display}, UK"},
        "capabilities": ["WEATHER"],
        "weatherOptions": {"unitsSystem": "METRIC"},
        "date": {
            "year": target_date.year,
            "month": target_date.month,
            "day": target_date.day,
        },
    }


def _start_mcp_call(op_name: str, payload: dict[str, Any]) -> Any:
    """Launch a Google Maps MCP toolset operation asynchronously via injected async_tools."""
    if op_name == "search_places":
        return async_tools.google_maps_search_places(payload)
    if op_name == "compute_routes":
        return async_tools.google_maps_compute_routes(payload)
    if op_name == "lookup_weather":
        return async_tools.google_maps_lookup_weather(payload)
    raise ValueError(f"Unsupported Maps MCP operation: {op_name}")


def _deepest_traceback_location(exc: BaseException) -> tuple[str, int]:
    """Return safe (basename, lineno) for the deepest traceback frame without logging messages."""
    try:
        tb = exc.__traceback__
        if tb is None:
            return "<unknown>", 0
        while tb.tb_next is not None:
            tb = tb.tb_next
        filename = str(tb.tb_frame.f_code.co_filename or "<unknown>")
        basename = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] or "<unknown>"
        return basename, int(tb.tb_lineno or 0)
    except Exception:
        return "<unknown>", 0


def _safe_error_code(raw: Any) -> str:
    """Allow only known canonical symbolic gRPC/HTTP error codes; map everything else safely."""
    if isinstance(raw, str) and raw in _ALLOWED_MCP_ERROR_CODES:
        return raw
    return "UNKNOWN_ERROR_CODE"


def _extract_mcp_error_code(body: dict[str, Any]) -> str:
    """Extract an allowlisted symbolic error code strictly from structured code fields."""
    for key in ("error_code", "errorCode", "code"):
        if key in body:
            return _safe_error_code(body.get(key))
    err_field = body.get("error")
    if isinstance(err_field, dict):
        for key in ("code", "status", "error_code"):
            if key in err_field:
                return _safe_error_code(err_field.get(key))
    return "UNKNOWN_ERROR_CODE"


def _safe_http_status(resp: Any) -> int | None:
    """Read integer HTTP status_code if present on an ExternalResponse without raising."""
    try:
        raw_status = resp.status_code
    except Exception:
        return None
    if isinstance(raw_status, int) and not isinstance(raw_status, bool):
        return raw_status
    return None


def _log_mcp_error(
    op_name: str,
    status_code: int | None,
    body: dict[str, Any] | None = None,
    *,
    reason: str = "error",
) -> None:
    """Log strictly safe integer status_code and symbolic error code; never raise."""
    try:
        label = op_name or "mcp"
        status_str = str(status_code) if status_code is not None else "none"
        if body is not None:
            err_code = _extract_mcp_error_code(body)
            logger.warning(
                "assist_rewards %s %s (status_code=%s, error_code=%s)",
                label,
                reason,
                status_str,
                err_code,
            )
        else:
            logger.warning(
                "assist_rewards %s %s (status_code=%s)",
                label,
                reason,
                status_str,
            )
    except Exception:
        pass


def _unwrap_mcp_response(
    resp: Any, op_name: str = ""
) -> tuple[dict[str, Any] | None, bool]:
    """Unwrap live CXAS ExternalResponse or fake dict; return (payload_dict, had_error)."""
    if resp is None:
        _log_mcp_error(op_name, None, reason="empty_response")
        return None, True
    status_code: int | None = None
    if isinstance(resp, dict):
        body: Any = resp
    else:
        status_code = _safe_http_status(resp)
        if not resp.ok or not resp.text:
            _log_mcp_error(op_name, status_code, reason="http_error")
            return None, True
        try:
            body = resp.json()
        except Exception:
            _log_mcp_error(op_name, status_code, reason="invalid_json")
            return None, True
    if not isinstance(body, dict):
        _log_mcp_error(op_name, status_code, reason="non_dict_payload")
        return None, True
    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_error(op_name, status_code, body, reason="error_envelope")
        return None, True

    if isinstance(body.get("structuredContent"), dict):
        body = body["structuredContent"]
    else:
        text_out = body.get("text_output")
        if isinstance(text_out, list) and text_out:
            first = text_out[0]
            if isinstance(first, dict):
                body = first
            elif isinstance(first, str) and first.strip():
                try:
                    parsed = json.loads(first)
                except Exception:
                    _log_mcp_error(op_name, status_code, reason="invalid_text_output_json")
                    return None, True
                if not isinstance(parsed, dict):
                    _log_mcp_error(op_name, status_code, reason="non_dict_text_output")
                    return None, True
                body = parsed
            else:
                _log_mcp_error(op_name, status_code, reason="empty_text_output")
                return None, True
        elif isinstance(body.get("content"), list) and body["content"]:
            first_content = body["content"][0]
            if isinstance(first_content, dict) and isinstance(first_content.get("text"), str):
                try:
                    parsed = json.loads(first_content["text"])
                except Exception:
                    _log_mcp_error(op_name, status_code, reason="invalid_content_json")
                    return None, True
                if not isinstance(parsed, dict):
                    _log_mcp_error(op_name, status_code, reason="non_dict_content")
                    return None, True
                body = parsed

    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_error(op_name, status_code, body, reason="inner_error_envelope")
        return None, True
    return body, False


def _execute_mcp_batch(
    specs: list[tuple[str, str, dict[str, Any]]],
) -> tuple[dict[str, dict[str, Any] | None], int, int]:
    """Launch all MCP futures first, then resolve all; log only safe op and error class names."""
    launched: list[tuple[str, str, Any]] = []
    results: dict[str, dict[str, Any] | None] = {}
    attempted = len(specs)
    failed = 0

    for key, op_name, payload in specs:
        try:
            fut = _start_mcp_call(op_name, payload)
            launched.append((key, op_name, fut))
        except Exception as exc:
            logger.warning("assist_rewards %s launch failed (%s)", op_name, type(exc).__name__)
            failed += 1

    for key, op_name, fut in launched:
        try:
            body, had_err = _unwrap_mcp_response(fut(), op_name=op_name)
        except Exception as exc:
            logger.warning("assist_rewards %s resolve failed (%s)", op_name, type(exc).__name__)
            body, had_err = None, True
        if body is not None:
            results[key] = body
        if had_err:
            failed += 1

    if attempted > 0 and failed == attempted:
        logger.error("assist_rewards: all %d Google Maps MCP calls failed", attempted)
    return results, attempted, failed
