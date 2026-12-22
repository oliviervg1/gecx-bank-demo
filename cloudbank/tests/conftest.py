"""Shared pytest fixtures and CXAS sandbox loaders for Cloudbank agent tests."""

from __future__ import annotations

import functools
import json
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cxas_scrapi.utils.callback_libs as callback_libs
import pytest
from google.protobuf import json_format, struct_pb2

CLOUDBANK_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CLOUDBANK_DIR.parent
BUNDLE_DIR = CLOUDBANK_DIR / "cxas_app" / "Cloudbank"
SHARED_CALLBACKS_DIR = CLOUDBANK_DIR / "cxas_shared" / "callbacks"
SHARED_DIR = CLOUDBANK_DIR / "shared"
PERSONAS_DIR = SHARED_DIR / "personas"
GOLDENS_DIR = CLOUDBANK_DIR / "evals" / "goldens"
SIMULATIONS_DIR = CLOUDBANK_DIR / "evals" / "simulations"

PERSONA_IDS = ("chloe", "david", "tom", "sarah")
AGENT_NAMES = (
    "root_agent",
    "everyday_banking_agent",
    "savings_agent",
    "mortgage_agent",
    "rewards_agent",
)
CONTROLLER_NAMES = (
    "route_banking_intent",
    "assist_everyday_banking",
    "assist_savings",
    "assist_mortgages",
    "assist_rewards",
)

_CALLBACK_SANDBOX_GLOBALS: dict[str, Any] = {
    "Blob": callback_libs.Blob,
    "CallbackContext": callback_libs.CallbackContext,
    "Content": callback_libs.Content,
    "Event": callback_libs.Event,
    "EventActions": callback_libs.EventActions,
    "FunctionCall": callback_libs.FunctionCall,
    "FunctionDeclaration": callback_libs.FunctionDeclaration,
    "FunctionResponse": callback_libs.FunctionResponse,
    "GenerateContentConfig": callback_libs.GenerateContentConfig,
    "LlmRequest": callback_libs.LlmRequest,
    "LlmResponse": callback_libs.LlmResponse,
    "Part": callback_libs.Part,
    "Tool": callback_libs.Tool,
    "ToolContext": callback_libs.ToolContext,
    "ToolDeclaration": callback_libs.ToolDeclaration,
}


@functools.lru_cache(maxsize=64)
def _compile_cached(resolved_path: str, mtime_ns: int, size: int) -> types.CodeType:
    """Compile a CXAS Python file once per (resolved_path, mtime_ns, size) tuple."""
    del mtime_ns, size
    src = Path(resolved_path).read_text(encoding="utf-8")
    return compile(src, resolved_path, "exec")


def _exec_cached(path: Path, namespace: dict[str, Any]) -> None:
    """Execute a cached compiled CXAS Python file inside namespace."""
    resolved = path.resolve()
    st = resolved.stat()
    code = _compile_cached(str(resolved), st.st_mtime_ns, st.st_size)
    exec(code, namespace)


def roundtrip_protobuf_struct(payload: dict[str, Any]) -> dict[str, Any]:
    """Round-trip JSON through google.protobuf.Struct so numbers become floats."""
    proto_struct = struct_pb2.Struct()
    json_format.ParseDict(payload, proto_struct)
    return json_format.MessageToDict(proto_struct)


def load_fake_search_help() -> Callable[[dict[str, Any]], dict[str, Any] | None]:
    """Load the bundle's real search_help toolFakeConfig code block."""
    fake_path = (
        BUNDLE_DIR
        / "tools"
        / "search_help"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    )
    namespace: dict[str, Any] = {
        "CallbackContext": callback_libs.CallbackContext,
        "Tool": callback_libs.Tool,
    }
    _exec_cached(fake_path, namespace)
    fake_fn = namespace["fake_tool_call"]
    tool_meta = callback_libs.Tool(
        name="search_help",
        description="Google Search",
    )

    def _call(inp: dict[str, Any]) -> dict[str, Any] | None:
        cb_ctx = callback_libs.CallbackContext()
        return fake_fn(tool_meta, inp, cb_ctx)

    return _call


def load_fake_google_maps() -> Callable[[str, dict[str, Any]], dict[str, Any] | None]:
    """Load the bundle's real google_maps toolFakeConfig code block."""
    fake_path = (
        BUNDLE_DIR
        / "toolsets"
        / "google_maps"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    )
    namespace: dict[str, Any] = {
        "CallbackContext": callback_libs.CallbackContext,
        "Tool": callback_libs.Tool,
    }
    _exec_cached(fake_path, namespace)
    fake_fn = namespace["fake_tool_call"]

    def _call(op_name: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        tool_meta = callback_libs.Tool(
            name=f"google_maps_{op_name}",
            description="Google Maps MCP",
        )
        cb_ctx = callback_libs.CallbackContext()
        return fake_fn(tool_meta, inp, cb_ctx)

    return _call


def load_controller_namespace(
    tool_name: str,
    state: dict[str, Any],
    search_handler: Callable[[dict[str, Any]], Any] | None = None,
    maps_handler: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Execute a controller Python file with sandbox globals context, tools, and async_tools."""
    code_path = (
        BUNDLE_DIR / "tools" / tool_name / "python_function" / "python_code.py"
    )
    tool_ctx = callback_libs.ToolContext()
    tool_ctx.state = state
    active_search = search_handler if search_handler is not None else load_fake_search_help()
    active_maps = maps_handler if maps_handler is not None else load_fake_google_maps()
    def _make_async_maps_op(op_name: str) -> Callable[[dict[str, Any]], Callable[[], Any]]:
        def _launch(inp: dict[str, Any]) -> Callable[[], Any]:
            # Invoke maps_handler at launch time so tests can verify launch-before-wait concurrency.
            result = active_maps(op_name, inp)
            if callable(result):
                return result
            return lambda: result

        return _launch

    tools_ns = types.SimpleNamespace(
        search_help=active_search,
        google_maps_search_places=lambda inp: active_maps("search_places", inp),
        google_maps_compute_routes=lambda inp: active_maps("compute_routes", inp),
        google_maps_lookup_weather=lambda inp: active_maps("lookup_weather", inp),
    )
    async_tools_ns = types.SimpleNamespace(
        search_help=lambda inp: (lambda: active_search(inp)),
        google_maps_search_places=_make_async_maps_op("search_places"),
        google_maps_compute_routes=_make_async_maps_op("compute_routes"),
        google_maps_lookup_weather=_make_async_maps_op("lookup_weather"),
    )
    namespace: dict[str, Any] = {
        "__name__": f"cxas_tool_{tool_name}",
        "context": tool_ctx,
        "tools": tools_ns,
        "async_tools": async_tools_ns,
    }
    _exec_cached(code_path, namespace)
    return namespace


def load_callback_namespace(
    agent_name: str,
    stage_dir: str,
    callback_name: str,
) -> dict[str, Any]:
    """Execute an agent callback Python file with callback_libs sandbox symbols."""
    cb_path = (
        BUNDLE_DIR
        / "agents"
        / agent_name
        / stage_dir
        / callback_name
        / "python_code.py"
    )
    namespace: dict[str, Any] = {
        "__name__": f"cxas_cb_{agent_name}_{callback_name}",
        **_CALLBACK_SANDBOX_GLOBALS,
    }
    _exec_cached(cb_path, namespace)
    return namespace


def make_seeded_state(
    persona_id: str,
    struct_fixtures: dict[str, dict[str, Any]],
    demo_date: str = "2026-11-24",
    time_of_day: str = "afternoon",
    current_date: str = "",
) -> dict[str, Any]:
    """Build initial BidiRunSession state with Struct-coerced float snapshot."""
    snap = roundtrip_protobuf_struct(struct_fixtures[persona_id])
    first_name = str(snap["user"]["first_name"])
    state: dict[str, Any] = {
        "persona_id": persona_id,
        "first_name": first_name,
        "demo_date": demo_date,
        "time_of_day": time_of_day,
        "customer_snapshot": snap,
    }
    if current_date:
        state["current_date"] = current_date
    return state


@pytest.fixture(scope="session")
def raw_fixtures() -> dict[str, dict[str, Any]]:
    """Return exact parsed JSON persona fixtures prior to protobuf.Struct coercion."""
    return {
        pid: json.loads((PERSONAS_DIR / f"{pid}.json").read_text(encoding="utf-8"))
        for pid in PERSONA_IDS
    }


@pytest.fixture(scope="session")
def struct_fixtures(raw_fixtures: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return persona fixtures round-tripped through google.protobuf.Struct."""
    return {pid: roundtrip_protobuf_struct(data) for pid, data in raw_fixtures.items()}


@pytest.fixture(scope="session")
def snapshot_schema() -> dict[str, Any]:
    """Return customer_snapshot.schema.json."""
    return json.loads(
        (SHARED_DIR / "customer_snapshot.schema.json").read_text(encoding="utf-8")
    )


@pytest.fixture(scope="session")
def ui_view_state_schema() -> dict[str, Any]:
    """Return ui_view_state.schema.json."""
    return json.loads(
        (SHARED_DIR / "ui_view_state.schema.json").read_text(encoding="utf-8")
    )


@pytest.fixture(scope="session")
def parity_vectors() -> dict[str, Any]:
    """Return cross-runtime parity_vectors.json."""
    return json.loads((SHARED_DIR / "parity_vectors.json").read_text(encoding="utf-8"))
