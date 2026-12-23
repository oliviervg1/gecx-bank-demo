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


def _safe_http_status(resp: Any) -> int | None:
    """Read integer HTTP status_code if present on an ExternalResponse without raising."""
    try:
        raw_status = resp.status_code
    except Exception:
        return None
    if isinstance(raw_status, int) and not isinstance(raw_status, bool):
        return raw_status
    return None


def _log_mcp_warning(op_name: str, reason: str, status_code: int | None) -> None:
    """Log strictly op_name, reason, and integer status_code (never raw error bodies or PII)."""
    logger.warning(
        "assist_rewards %s %s (status=%s)",
        op_name or "mcp",
        reason,
        status_code if status_code is not None else "none",
    )


def _unwrap_mcp_response(
    resp: Any, op_name: str = ""
) -> tuple[dict[str, Any] | None, bool]:
    """Unwrap live CXAS ExternalResponse or fake dict; return (payload_dict, had_error)."""
    if resp is None:
        _log_mcp_warning(op_name, "empty_response", None)
        return None, True
    status_code: int | None = None
    if isinstance(resp, dict):
        body: Any = resp
    else:
        status_code = _safe_http_status(resp)
        if not resp.ok or not resp.text:
            _log_mcp_warning(op_name, "http_error", status_code)
            return None, True
        try:
            body = resp.json()
        except Exception:
            _log_mcp_warning(op_name, "invalid_json", status_code)
            return None, True
    if not isinstance(body, dict):
        _log_mcp_warning(op_name, "non_dict_payload", status_code)
        return None, True
    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_warning(op_name, "error_envelope", status_code)
        return None, True

    text_out = body.get("text_output")
    if isinstance(text_out, list) and text_out:
        first = text_out[0]
        if isinstance(first, dict):
            body = first
        elif isinstance(first, str) and first.strip():
            try:
                parsed = json.loads(first)
            except Exception:
                _log_mcp_warning(op_name, "invalid_text_output_json", status_code)
                return None, True
            if not isinstance(parsed, dict):
                _log_mcp_warning(op_name, "non_dict_text_output", status_code)
                return None, True
            body = parsed
        else:
            _log_mcp_warning(op_name, "empty_text_output", status_code)
            return None, True

    if body.get("status") == "error" or body.get("isError") is True:
        _log_mcp_warning(op_name, "inner_error_envelope", status_code)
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
