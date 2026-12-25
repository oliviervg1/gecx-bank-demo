#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Preflight, synchronize, and execute server-side platform golden evaluations on CXAS apps.

The goldens directory and journey prefixes come from the workspace's
``gecx-config.json`` (``goldens_dir``, ``golden_prefixes``); see
``gecx_workspace.py``.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
import time
import types as py_types
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gecx_workspace import (  # noqa: E402
    DEFAULT_CATALOG_MODE,
    SAMPLE_DEMO_ONLY_TAG,
    Workspace,
    add_config_argument,
    confirm_action,
    has_sample_demo_only_tag,
    load_canonical_personas,
    load_declared_variables,
    load_workspace,
    positive_int_arg,
    resolve_catalog_mode,
)
from manage_app import (  # noqa: E402
    ensure_no_active_runs,
    evaluations_client,
    is_golden_evaluation,
    list_active_evaluation_runs,
    resolve_app_resource,
)

# Default to server-side tool fakes so the golden gate isolates app regressions
# from external backend availability; pass REAL to test live endpoints.
DEFAULT_TOOL_CALL_BEHAVIOUR = "FAKE"
TOOL_CALL_BEHAVIOURS = ("FAKE", "REAL")

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

_SYSTEM_TOOL_ACTIONS = frozenset({"end_session"})
_PROTECTED_SESSION_VARS = frozenset({"persona_id", "first_name", "customer_snapshot"})


def hydrate_golden_session_parameters(
    session_params: dict[str, Any],
    personas: dict[str, dict[str, Any]],
    *,
    declared_vars: set[str] | None = None,
    source_label: str = "golden",
) -> dict[str, Any]:
    """Validate and hydrate canonical first_name and customer_snapshot from shared/personas/."""
    hydrated = copy.deepcopy(session_params)
    raw_pid = hydrated.get("persona_id")
    if not isinstance(raw_pid, str) or not raw_pid.strip():
        raise ValueError(
            f"{source_label}: session parameters must declare a canonical 'persona_id'."
        )
    pid = raw_pid.strip()
    if pid not in personas:
        raise ValueError(f"{source_label}: unknown persona_id {pid!r}.")
    expected_snap = personas[pid]
    expected_first = str(expected_snap["user"]["first_name"])
    if "first_name" in hydrated and hydrated["first_name"] != expected_first:
        raise ValueError(
            f"{source_label}: first_name {hydrated['first_name']!r} does not match persona {pid!r}."
        )
    if "customer_snapshot" in hydrated and hydrated["customer_snapshot"] != expected_snap:
        raise ValueError(
            f"{source_label}: customer_snapshot drifted from shared/personas/{pid}.json."
        )
    hydrated["persona_id"] = pid
    hydrated["first_name"] = expected_first
    hydrated["customer_snapshot"] = copy.deepcopy(expected_snap)
    if declared_vars is not None:
        undeclared = sorted(k for k in hydrated if k not in declared_vars)
        if undeclared:
            raise ValueError(
                f"{source_label}: undeclared session parameter key(s): {undeclared}."
            )
    return hydrated


def _make_turn_processor(personas: dict[str, dict[str, Any]] | None) -> Any:
    """Return a bound-compatible turn compiler using explicit canonical personas."""

    def _process(
        eval_utils: Any,
        turn: Any,
        session_params: dict[str, Any],
        params_injected: bool,
    ) -> dict[str, Any]:
        return build_ordered_turn_steps(
            eval_utils,
            turn,
            session_params,
            params_injected,
            personas=personas,
        )

    return _process


def active_catalog_mode(
    goldens_dir: Path | None = None,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
) -> str:
    """Resolve active rewards catalog_mode strictly from the configured app workspace."""
    return resolve_catalog_mode(
        app_dir=app_dir,
        workspace_root=workspace_root,
        evals_dir=goldens_dir,
    )


def _iter_validated_golden_documents(
    goldens_dir: Path,
) -> list[tuple[Path, dict[str, Any], list[tuple[str, dict[str, Any]]]]]:
    """Load golden YAMLs and validate top-level structure, unique conversation names, and optional tags."""
    gdir = Path(goldens_dir)
    golden_files = sorted(gdir.glob("*.yaml"))
    if not golden_files:
        raise ValueError(f"No golden YAML files found in '{gdir}'.")

    documents: list[tuple[Path, dict[str, Any], list[tuple[str, dict[str, Any]]]]] = []
    seen_names: dict[str, str] = {}
    for gf in golden_files:
        raw_text = gf.read_text(encoding="utf-8")
        if not raw_text.strip():
            raise ValueError(f"{gf.name}: golden YAML file is empty.")
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise ValueError(f"{gf.name}: invalid YAML syntax: {exc}") from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("conversations"), list)
            or not data["conversations"]
        ):
            raise ValueError(
                f"{gf.name}: expected a YAML mapping with a non-empty 'conversations' list."
            )
        entries: list[tuple[str, dict[str, Any]]] = []
        for idx, conv in enumerate(data["conversations"], start=1):
            if not isinstance(conv, dict):
                raise ValueError(f"{gf.name}: conversation #{idx} must be a mapping.")
            name = conv.get("conversation")
            if (
                not isinstance(name, str)
                or not name.strip()
                or name != name.strip()
                or name == "Imported_Eval"
            ):
                raise ValueError(
                    f"{gf.name}: conversation #{idx} must declare a valid non-empty 'conversation' name "
                    "with no leading or trailing whitespace."
                )
            if name in seen_names:
                raise ValueError(
                    f"{gf.name}: duplicate golden display name {name!r} "
                    f"(already declared in {seen_names[name]})."
                )
            seen_names[name] = gf.name
            raw_tags = conv.get("tags")
            if raw_tags is not None and (
                not isinstance(raw_tags, list)
                or not all(isinstance(t, str) for t in raw_tags)
            ):
                raise ValueError(
                    f"{gf.name} ({name}): optional 'tags' must be a list of strings."
                )
            entries.append((name, conv))
        documents.append((gf, data, entries))
    return documents


def _partition_golden_names(
    goldens_dir: Path,
    *,
    app_dir: Path | None = None,
    workspace_root: Path | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> tuple[list[str], set[str]]:
    """Scan golden YAMLs once when pilot filtering is active; short-circuit when filtering is off."""
    mode = catalog_mode or active_catalog_mode(
        goldens_dir=goldens_dir, app_dir=app_dir, workspace_root=workspace_root
    )
    if include_sample_demo or mode == DEFAULT_CATALOG_MODE:
        return [], set()

    active_names: list[str] = []
    excluded: set[str] = set()
    for _, _, entries in _iter_validated_golden_documents(goldens_dir):
        for name, conv in entries:
            if has_sample_demo_only_tag(conv.get("tags")):
                excluded.add(name)
            else:
                active_names.append(name)
    return active_names, excluded


def excluded_sample_demo_golden_names(
    goldens_dir: Path,
    *,
    app_dir: Path | None = None,
    workspace_root: Path | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> set[str]:
    """Return golden conversation names excluded because catalog_mode != sample_demo."""
    _, excluded = _partition_golden_names(
        goldens_dir,
        app_dir=app_dir,
        workspace_root=workspace_root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    return excluded


def golden_prefixes(ws: Workspace) -> list[str]:
    """The journey prefixes to run, or one empty prefix meaning every golden evaluation."""
    return list(ws.golden_prefixes) or [""]


def _filter_prefixes_from_partition(
    configured: list[str],
    active_names: list[str],
    excluded: set[str],
    *,
    goldens_dir: Path,
    mode: str,
) -> list[str]:
    if not excluded:
        return configured
    if not active_names:
        raise ValueError(
            f"No active golden evaluations remained in '{goldens_dir}' under catalog_mode={mode!r}."
        )
    filtered = [
        prefix
        for prefix in configured
        if not prefix
        or any(name.startswith(prefix) for name in active_names)
        or not any(name.startswith(prefix) for name in excluded)
    ]
    if not filtered:
        raise ValueError(
            f"No active golden prefixes remained in '{goldens_dir}' under catalog_mode={mode!r}."
        )
    return filtered


def active_golden_prefixes(
    ws: Workspace,
    *,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> list[str]:
    """Return default journey prefixes excluding any prefix backed solely by excluded sample_demo goldens."""
    prefixes, _ = select_run_targets(
        ws,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    return prefixes


def select_run_targets(
    ws: Workspace,
    *,
    explicit_prefixes: list[str] | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> tuple[list[str], set[str]]:
    """Resolve ``(prefixes, excluded_names)`` for a live run with zero scans when unfiltered and one scan in pilot mode."""
    mode = catalog_mode or active_catalog_mode(
        goldens_dir=ws.goldens_dir, app_dir=ws.app_dir, workspace_root=ws.root
    )
    if include_sample_demo or mode == DEFAULT_CATALOG_MODE:
        return explicit_prefixes or golden_prefixes(ws), set()

    active_names, excluded = _partition_golden_names(
        ws.goldens_dir,
        app_dir=ws.app_dir,
        workspace_root=ws.root,
        include_sample_demo=False,
        catalog_mode=mode,
    )
    prefixes = explicit_prefixes or _filter_prefixes_from_partition(
        golden_prefixes(ws),
        active_names,
        excluded,
        goldens_dir=ws.goldens_dir,
        mode=mode,
    )
    return prefixes, excluded


def _resolve_tool_resource(eval_utils: Any, action: str) -> str:
    """Resolve a golden tool action strictly against app tool_map or explicit system tools."""
    tool_map = eval_utils.tool_map or {}
    if action in tool_map:
        return str(tool_map[action])
    if action in _SYSTEM_TOOL_ACTIONS:
        return f"{eval_utils.app_name}/tools/{action}"
    if action in tool_map.values():
        return action
    raise ValueError(
        f"Unresolved tool reference {action!r}: missing from tool_map for '{eval_utils.app_name}'."
    )


def _resolve_agent_resource(eval_utils: Any, target_name: str) -> str:
    """Resolve a golden agent transfer target strictly against app agent_map."""
    agent_map = eval_utils.agent_map or {}
    if target_name in agent_map:
        return str(agent_map[target_name])
    if target_name in agent_map.values():
        return target_name
    raise ValueError(
        f"Unresolved agent transfer target {target_name!r}: missing from agent_map for '{eval_utils.app_name}'."
    )


def _install_noncreating_expectations_guard(eval_utils: Any) -> None:
    """Reject conversation-level expectations uniformly so compilation never mutates remote state."""

    def _reject_expectations(
        _self: Any,
        expectations: list[Any],
        base_dir: str = "",
        auto_sideload: bool = False,
    ) -> list[str]:
        del _self, base_dir, auto_sideload
        if expectations:
            raise ValueError(
                "Unsupported conversation-level expectations "
                f"({expectations!r}); refusing to auto-create remote expectations. "
                "Use turn-level tool_calls/agent assertions instead."
            )
        return []

    eval_utils._process_conversation_expectations = py_types.MethodType(
        _reject_expectations, eval_utils
    )


def eval_utils_client(
    app_resource: str,
    *,
    personas: dict[str, dict[str, Any]] | None = None,
) -> Any:
    """Return a live ``EvalUtils`` instance bound to remote tool/agent maps."""
    from cxas_scrapi.utils.eval_utils import EvalUtils

    eval_utils = EvalUtils(app_name=app_resource)
    eval_utils._process_dataset_turn = py_types.MethodType(
        _make_turn_processor(personas), eval_utils
    )
    _install_noncreating_expectations_guard(eval_utils)
    return eval_utils


@dataclass
class PrefixOutcome:
    """Result of running every golden under one journey prefix once."""

    prefix: str
    passed: bool
    total: int = 0
    failed: int = 0
    seconds: float = 0.0
    rerun_passed: bool | None = None
    infra_error: bool = False


@dataclass
class GoldenRunResult:
    """Terminal scored outcome of one golden evaluation batch execution."""

    passed: bool
    failures: list[dict[str, Any]]
    failed_count: int


def build_ordered_turn_steps(
    eval_utils: Any,
    turn: Any,
    session_params: dict[str, Any],
    params_injected: bool,
    *,
    personas: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compile a golden Turn into CXAS steps in chronological runtime execution order.

    Hydrates canonical ``first_name`` and ``customer_snapshot`` from
    ``shared/personas/<persona_id>.json`` on the first turn when session
    parameters are present, splits the turn into per-agent segments delimited
    by ``transfer_to_agent``, and emits:
      1. ``toolCall`` expectations (and ``toolResponse`` if present)
      2. ``agentResponse`` expectation for that agent (unless ``# silent``)
      3. ``end_session`` tool call if present
      4. ``agentTransfer`` expectation transitioning to the next agent
    """
    steps: list[dict[str, Any]] = []
    user_input_text = turn.user

    variables: dict[str, Any] = {}
    if not params_injected and session_params:
        active_personas = (
            personas if personas is not None else load_canonical_personas()
        )
        variables.update(
            hydrate_golden_session_parameters(session_params, active_personas)
        )
        params_injected = True
    turn_vars = turn.variables or {}
    protected = sorted(k for k in turn_vars if k in _PROTECTED_SESSION_VARS)
    if protected:
        raise ValueError(
            f"Turn variables cannot override server-owned identity/snapshot key(s): {protected}."
        )
    variables.update(turn_vars)

    if variables:
        steps.append({"userInput": {"variables": variables}})

    if user_input_text is None:
        steps.append({"userInput": {"event": {"event": "welcome"}}})
    else:
        steps.append({"userInput": {"text": str(user_input_text)}})

    segment_tools: list[list[Any]] = [[]]
    transfers: list[str] = []
    for tool_call in turn.tool_calls:
        action = tool_call.action
        if not action:
            continue
        target_name = tool_call.args.get("agent") or tool_call.agent
        if action == "transfer_to_agent":
            if not target_name:
                raise ValueError(
                    "transfer_to_agent tool_call must specify a non-empty target agent "
                    "(args.agent or agent)."
                )
            transfers.append(target_name)
            segment_tools.append([])
        else:
            segment_tools[-1].append(tool_call)

    num_segments = len(segment_tools)
    raw_agents = (
        list(turn.agent)
        if isinstance(turn.agent, list)
        else ([turn.agent] if turn.agent else [])
    )
    if len(raw_agents) == num_segments:
        segment_agents = raw_agents
    elif num_segments > 1 and len(raw_agents) == 1:
        segment_agents = ["# silent"] * (num_segments - 1) + raw_agents
    else:
        segment_agents = raw_agents + ["# silent"] * max(
            0, num_segments - len(raw_agents)
        )

    def _append_tool_expectation(tool_call: Any) -> None:
        tool_call_id = f"adk-{uuid.uuid4()}"
        tool_resource = _resolve_tool_resource(eval_utils, tool_call.action)
        steps.append(
            {
                "expectation": {
                    "toolCall": {
                        "id": tool_call_id,
                        "tool": tool_resource,
                        "args": tool_call.args,
                    }
                }
            }
        )
        if tool_call.output is not None:
            steps.append(
                {
                    "expectation": {
                        "toolResponse": {
                            "id": tool_call_id,
                            "tool": tool_resource,
                            "response": tool_call.output,
                        }
                    }
                }
            )

    for seg_idx in range(num_segments):
        pre_response_tools = [
            tc for tc in segment_tools[seg_idx] if tc.action != "end_session"
        ]
        post_response_tools = [
            tc for tc in segment_tools[seg_idx] if tc.action == "end_session"
        ]
        for tool_call in pre_response_tools:
            _append_tool_expectation(tool_call)

        agent_text = segment_agents[seg_idx] if seg_idx < len(segment_agents) else ""
        if agent_text and "# silent" not in agent_text:
            steps.append(
                {
                    "expectation": {
                        "agentResponse": {
                            "role": "agent",
                            "chunks": [{"text": agent_text}],
                        }
                    }
                }
            )

        for tool_call in post_response_tools:
            _append_tool_expectation(tool_call)

        if seg_idx < len(transfers):
            agent_resource = _resolve_agent_resource(eval_utils, transfers[seg_idx])
            steps.append(
                {"expectation": {"agentTransfer": {"targetAgent": agent_resource}}}
            )

    return {"steps": steps, "params_injected": params_injected}


def _load_local_bundle_maps(
    app_dir: Path | None, app_name: str
) -> tuple[dict[str, str], dict[str, str]]:
    """Build local tool/agent display-name maps without any remote RPCs."""
    tool_map: dict[str, str] = {}
    agent_map: dict[str, str] = {}
    if app_dir is None or not app_dir.is_dir():
        return tool_map, agent_map

    for subdir, kind in (("tools", "tools"), ("toolsets", "toolsets")):
        root = app_dir / subdir
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            manifest = entry / f"{entry.name}.json"
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                display = str(data.get("displayName") or data.get("name") or entry.name)
                tool_map[display] = f"{app_name}/{kind}/{entry.name}"

    agents_root = app_dir / "agents"
    if agents_root.is_dir():
        for entry in sorted(agents_root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            manifest = entry / f"{entry.name}.json"
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                display = str(data.get("displayName") or data.get("name") or entry.name)
                agent_map[display] = f"{app_name}/agents/{entry.name}"

    return tool_map, agent_map


def _offline_eval_utils(
    app_dir: Path | None = None,
    *,
    personas: dict[str, dict[str, Any]] | None = None,
) -> Any:
    """Create a strictly offline EvalUtils instance that never makes network calls."""
    from cxas_scrapi.utils.eval_utils import EvalUtils

    offline_app = "projects/offline-preflight/locations/eu/apps/local"
    eu = EvalUtils.__new__(EvalUtils)
    eu.app_name = offline_app
    eu.tool_map, eu.agent_map = _load_local_bundle_maps(app_dir, offline_app)
    eu._process_dataset_turn = py_types.MethodType(
        _make_turn_processor(personas), eu
    )
    _install_noncreating_expectations_guard(eu)
    return eu


def _validate_compiled_eval_payload(
    eval_dict: dict[str, Any],
    expected_name: str,
    source_name: str,
    *,
    expected_session_vars: dict[str, Any] | None = None,
) -> None:
    """Verify compiled golden payload names, hydrated variables, expectations, and Evaluation proto wire shape."""
    from google.cloud.ces_v1beta import types as ces_types
    from google.protobuf import json_format

    display_name = str(eval_dict.get("displayName") or "").strip()
    if not display_name or display_name == "Imported_Eval" or display_name != expected_name:
        raise ValueError(
            f"{source_name}: compiled displayName {display_name!r} does not match expected {expected_name!r}."
        )
    golden = eval_dict.get("golden")
    turns = golden.get("turns") if isinstance(golden, dict) else None
    if not isinstance(turns, list) or not turns:
        raise ValueError(f"{source_name} ({expected_name}): compiled payload has no turns.")
    for idx, compiled_turn in enumerate(turns, start=1):
        steps = compiled_turn.get("steps") if isinstance(compiled_turn, dict) else None
        if not isinstance(steps, list) or not any(
            isinstance(step, dict) and "expectation" in step for step in steps
        ):
            raise ValueError(
                f"{source_name} ({expected_name}) turn {idx}: compiled turn has zero expectation steps."
            )
    if expected_session_vars is not None:
        first_steps = turns[0].get("steps") or []
        first_vars = (
            first_steps[0].get("userInput", {}).get("variables")
            if first_steps and isinstance(first_steps[0], dict)
            else None
        )
        if not isinstance(first_vars, dict):
            raise ValueError(
                f"{source_name} ({expected_name}): compiled turn 1 is missing hydrated session variables."
            )
        for key in ("persona_id", "first_name", "customer_snapshot"):
            if first_vars.get(key) != expected_session_vars[key]:
                raise ValueError(
                    f"{source_name} ({expected_name}): compiled turn 1 variable {key!r} did not match canonical persona."
                )
    try:
        json_format.ParseDict(
            eval_dict, ces_types.Evaluation()._pb, ignore_unknown_fields=True
        )
    except Exception as exc:
        raise ValueError(
            f"{source_name} ({expected_name}): compiled golden failed Evaluation proto validation: {exc}"
        ) from exc


def _filter_compiled_by_names(
    compiled: list[dict[str, Any]],
    expected_names: list[str],
    source_name: str,
) -> list[dict[str, Any]]:
    """Select compiled evaluations strictly matching expected_names in order."""
    expected_set = set(expected_names)
    selected = [
        ev
        for ev in compiled
        if str(ev.get("displayName") or "").strip() in expected_set
    ]
    if len(selected) != len(expected_names):
        raise ValueError(
            f"{source_name}: compiled {len(selected)} active evaluation(s) matching "
            f"{expected_names!r}, expected {len(expected_names)}."
        )
    return selected


def preflight_goldens(
    goldens_dir: Path,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> list[tuple[Path, list[str]]]:
    """Validate and offline-compile active golden YAML files with zero remote RPCs."""
    gdir = Path(goldens_dir)
    documents = _iter_validated_golden_documents(gdir)

    mode = catalog_mode or active_catalog_mode(
        goldens_dir=gdir, app_dir=app_dir, workspace_root=workspace_root
    )
    skip_sample_demo = mode != DEFAULT_CATALOG_MODE and not include_sample_demo
    declared_vars = load_declared_variables(app_dir, workspace_root=workspace_root)
    personas = load_canonical_personas(
        app_dir=app_dir, workspace_root=workspace_root, evals_dir=gdir
    )

    offline_eu = _offline_eval_utils(app_dir=app_dir, personas=personas)
    manifest: list[tuple[Path, list[str]]] = []
    skipped_count = 0

    for gf, data, entries in documents:
        has_common_params = "common_session_parameters" in data
        raw_common = data.get("common_session_parameters")
        if has_common_params and not isinstance(raw_common, dict):
            raise ValueError(
                f"{gf.name}: 'common_session_parameters' must be a mapping."
            )
        common_params: dict[str, Any] = dict(raw_common) if isinstance(raw_common, dict) else {}

        active_names: list[str] = []
        expected_hydrated_by_name: dict[str, dict[str, Any]] = {}
        for name, conv in entries:

            turns = conv.get("turns")
            if not isinstance(turns, list) or not turns:
                raise ValueError(f"{gf.name} ({name}): must declare a non-empty 'turns' list.")

            has_conv_params = "session_parameters" in conv
            raw_conv_params = conv.get("session_parameters")
            if has_conv_params and not isinstance(raw_conv_params, dict):
                raise ValueError(
                    f"{gf.name} ({name}): 'session_parameters' must be a mapping."
                )
            merged_params = dict(common_params)
            if isinstance(raw_conv_params, dict):
                merged_params.update(raw_conv_params)
            expected_hydrated_by_name[name] = hydrate_golden_session_parameters(
                merged_params,
                personas,
                declared_vars=declared_vars,
                source_label=f"{gf.name} ({name})",
            )

            for turn_idx, raw_turn in enumerate(turns, start=1):
                if not isinstance(raw_turn, dict):
                    continue
                if "variables" in raw_turn:
                    turn_vars = raw_turn["variables"]
                    if not isinstance(turn_vars, dict):
                        raise ValueError(
                            f"{gf.name} ({name}) turn {turn_idx}: 'variables' must be a mapping."
                        )
                    bad_turn_vars = sorted(k for k in turn_vars if k not in declared_vars)
                    if bad_turn_vars:
                        raise ValueError(
                            f"{gf.name} ({name}) turn {turn_idx}: undeclared turn variable(s): {bad_turn_vars}."
                        )
                    protected = sorted(k for k in turn_vars if k in _PROTECTED_SESSION_VARS)
                    if protected:
                        raise ValueError(
                            f"{gf.name} ({name}) turn {turn_idx}: variables cannot override "
                            f"server-owned identity/snapshot key(s): {protected}."
                        )

            if skip_sample_demo and has_sample_demo_only_tag(conv.get("tags")):
                skipped_count += 1
                continue
            active_names.append(name)

        if not active_names:
            logger.info(
                "Skipping %s (all conversations tagged %s under catalog_mode=%s).",
                gf.name,
                SAMPLE_DEMO_ONLY_TAG,
                mode,
            )
            continue

        compiled = offline_eu.load_golden_evals_from_yaml(str(gf))
        active_compiled = _filter_compiled_by_names(compiled, active_names, gf.name)
        for eval_dict, expected_name in zip(active_compiled, active_names, strict=True):
            _validate_compiled_eval_payload(
                eval_dict,
                expected_name,
                gf.name,
                expected_session_vars=expected_hydrated_by_name.get(expected_name),
            )
        manifest.append((gf, active_names))

    if not manifest:
        raise ValueError(
            f"No active golden evaluations remained in '{gdir}' under catalog_mode={mode!r}."
        )

    total = sum(len(names) for _, names in manifest)
    skipped_note = (
        f" (skipped {skipped_count} {SAMPLE_DEMO_ONLY_TAG} conversation(s) for catalog_mode={mode})"
        if skipped_count
        else ""
    )
    logger.info(
        "Preflight verified %d golden evaluation(s) across %d YAML file(s) with zero RPCs%s.",
        total,
        len(manifest),
        skipped_note,
    )
    return manifest


def _confirm_destructive_sync(
    app_resource: str,
    *,
    is_prod: bool,
    replace_all: bool,
    delete_count: int,
    assume_yes: bool,
) -> None:
    """Require --yes for --replace-all and --yes or interactive confirmation for prod syncs."""
    if replace_all:
        if not assume_yes:
            raise RuntimeError(
                f"Refusing --replace-all wipe of {delete_count} evaluation(s) on "
                f"'{app_resource}': explicit --replace-all --yes is required."
            )
        return
    if assume_yes or not is_prod:
        return
    confirm_action(
        f"destructive sync on '{app_resource}'",
        assume_yes=False,
        prompt=(
            f"Confirm replacing {delete_count} managed prod golden evaluation(s) "
            f"on '{app_resource}'? [y/N]: "
        ),
        non_interactive_error=(
            f"Refusing non-interactive destructive sync (managed prod golden evaluations) on '{app_resource}': "
            "pass --yes to confirm."
        ),
        abort_error="Aborted destructive golden evaluation sync.",
    )


def _validate_live_maps_populated(live_eval_utils: Any, app_resource: str) -> None:
    """Fail closed when EvalUtils silently fell back to empty tool/agent maps."""
    tool_map = live_eval_utils.tool_map or {}
    agent_map = live_eval_utils.agent_map or {}
    if not tool_map or not agent_map:
        raise RuntimeError(
            f"Refusing sync on '{app_resource}': live EvalUtils failed to load non-empty "
            f"tool_map ({len(tool_map)}) and agent_map ({len(agent_map)})."
        )


def sync_evals(
    app_resource: str,
    goldens_dir: Path,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
    assume_yes: bool = False,
    replace_all: bool = False,
    force_active_runs: bool = False,
    prod_app_resource: str | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> None:
    """Preflight, live-bind, scope-replace, upload, and verify managed golden evaluations."""
    logger.info("==> Synchronizing golden evaluations to %s...", app_resource)

    manifest = preflight_goldens(
        goldens_dir,
        app_dir=app_dir,
        workspace_root=workspace_root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    managed_names = {name for _, names in manifest for name in names}

    ensure_no_active_runs(
        app_resource,
        force_active_runs=force_active_runs,
        operation_label="golden evaluation sync",
    )

    personas = load_canonical_personas(
        app_dir=app_dir, workspace_root=workspace_root, evals_dir=goldens_dir
    )
    eval_client = evaluations_client(app_resource)
    live_eval_utils = eval_utils_client(app_resource, personas=personas)
    _validate_live_maps_populated(live_eval_utils, app_resource)
    bound_evals: list[dict[str, Any]] = []
    for gf, expected_names in manifest:
        loaded = live_eval_utils.load_golden_evals_from_yaml(str(gf))
        active_loaded = _filter_compiled_by_names(loaded, expected_names, gf.name)
        for eval_dict, expected_name in zip(active_loaded, expected_names, strict=True):
            _validate_compiled_eval_payload(eval_dict, expected_name, gf.name)
            bound_evals.append(eval_dict)

    existing = list(eval_client.list_evaluations(app_resource))
    collisions = [
        ev
        for ev in existing
        if not is_golden_evaluation(ev) and ev.display_name in managed_names
    ]
    if collisions and not replace_all:
        names = ", ".join(sorted(str(ev.display_name) for ev in collisions))
        raise RuntimeError(
            f"Refusing sync on '{app_resource}': remote non-golden evaluation(s) share "
            f"managed golden display name(s): {names}. Rename them or pass --replace-all --yes."
        )

    if replace_all:
        to_delete = list(existing)
        if to_delete:
            logger.warning(
                "   --replace-all inventory on %s (%d evaluation(s)): %s",
                app_resource,
                len(to_delete),
                ", ".join(sorted(str(ev.display_name) for ev in to_delete)),
            )
    else:
        to_delete = [
            ev
            for ev in existing
            if is_golden_evaluation(ev) and ev.display_name in managed_names
        ]

    linked_datasets = {
        str(ev.display_name): [str(ds) for ds in (ev.evaluation_datasets or [])]
        for ev in to_delete
        if ev.evaluation_datasets
    }
    if linked_datasets and not replace_all:
        summary = "; ".join(
            f"{ev_name} -> {', '.join(ds_list)}"
            for ev_name, ds_list in sorted(linked_datasets.items())
        )
        raise RuntimeError(
            f"Refusing normal sync on '{app_resource}': planned deletion(s) are referenced "
            f"by evaluation dataset(s) ({summary}). Detach them or pass --replace-all --yes."
        )

    _confirm_destructive_sync(
        app_resource,
        is_prod=bool(prod_app_resource and app_resource == prod_app_resource),
        replace_all=replace_all,
        delete_count=len(to_delete),
        assume_yes=assume_yes,
    )

    ensure_no_active_runs(
        app_resource,
        force_active_runs=force_active_runs,
        operation_label="golden evaluation sync",
    )

    if to_delete:
        from google.cloud.ces_v1beta import types

        for ev in to_delete:
            eval_client.client.delete_evaluation(
                request=types.DeleteEvaluationRequest(
                    name=str(ev.name),
                    force=replace_all,
                    etag=str(ev.etag or ""),
                )
            )
        logger.info(
            "   Cleaned %d %s evaluation(s) prior to create.",
            len(to_delete),
            "existing" if replace_all else "managed golden",
        )

    uploaded_names: list[str] = []
    for idx, eval_dict in enumerate(bound_evals):
        name = str(eval_dict["displayName"])
        try:
            res = eval_client.create_evaluation(
                evaluation=eval_dict, app_name=app_resource
            )
        except Exception as exc:
            remaining = [str(item["displayName"]) for item in bound_evals[idx:]]
            logger.error(
                "   ❌ Partial golden sync failure on '%s' (%s). Uploaded (%d): %s. "
                "Remaining (%d): %s. Recover by running: "
                "uv run --locked python scripts/run_golden_evals.py sync %s --yes",
                name,
                exc,
                len(uploaded_names),
                ", ".join(uploaded_names) or "(none)",
                len(remaining),
                ", ".join(remaining),
                app_resource,
            )
            raise
        if bool(res.invalid):
            raise RuntimeError(
                f"Created golden evaluation '{name}' ({res.name}) was marked invalid by the server."
            )
        uploaded_names.append(name)
        logger.info("   Created: '%s' (%s)", res.display_name, res.name)

    final_remote = list(eval_client.list_evaluations(app_resource))
    remote_managed = {
        str(ev.display_name): ev
        for ev in final_remote
        if is_golden_evaluation(ev) and str(ev.display_name) in managed_names
    }
    missing = sorted(managed_names - set(remote_managed))
    if missing:
        raise RuntimeError(
            f"Post-sync verification failed on '{app_resource}': missing managed "
            f"golden evaluation(s): {missing}"
        )
    invalid_names = sorted(
        name for name, ev in remote_managed.items() if bool(ev.invalid)
    )
    if invalid_names:
        raise RuntimeError(
            f"Post-sync verification failed on '{app_resource}': server marked managed "
            f"golden evaluation(s) invalid: {invalid_names}"
        )
    logger.info(
        "✅ Golden evaluations synchronized and verified (%d managed golden(s)).",
        len(managed_names),
    )


def format_single_failure(row: dict[str, Any]) -> list[str]:
    """Format a single evaluation failure into readable log lines."""
    lines = [
        f"  Test    : {row.get('display_name')} (Turn {row.get('turn_index') or 'N/A'})",
        f"  Type    : {row.get('failure_type')}",
        f"  Expected: {row.get('expected')}",
        f"  Actual  : {row.get('actual')}",
    ]
    if row.get("score") is not None:
        lines.append(f"  Score   : {row.get('score')}")
    lines.append(
        "  -----------------------------------------------------------------------"
    )
    return lines


def print_failure_diagnostics(
    prefix: str,
    failures: list[dict[str, Any]] | None = None,
) -> None:
    """Log a formatted diagnostic box strictly for the current run's failures."""
    if not failures:
        logger.error(
            "❌ Evaluations for prefix '%s' failed (no detailed failure records returned for this run).",
            prefix,
        )
        return

    logger.error("=======================================================================")
    logger.error("❌ EVALUATION FAILURE DIAGNOSTICS FOR PREFIX '%s'", prefix)
    logger.error("=======================================================================")
    for row in failures:
        for line in format_single_failure(row):
            logger.error(line)
    logger.error("=======================================================================\n")


def resolve_evaluations_by_prefix(
    app_resource: str,
    prefix: str,
    *,
    excluded_names: set[str] | None = None,
) -> list[str]:
    """List resource names of active golden evaluations whose display name starts with prefix."""
    eval_client = evaluations_client(app_resource)
    skip = excluded_names or set()
    return [
        ev.name
        for ev in eval_client.list_evaluations(app_name=app_resource)
        if is_golden_evaluation(ev)
        and ev.display_name.startswith(prefix)
        and ev.display_name not in skip
    ]


def evaluation_of_result(result: Any) -> str:
    """Return the resource name of the evaluation an EvaluationResult belongs to."""
    return str(result.name).rsplit("/results/", 1)[0]


def cleanup_active_runs(
    app_resource: str,
    *,
    assume_yes: bool = False,
) -> int:
    """Explicit opt-in maintenance command to cancel and delete RUNNING/QUEUED runs."""
    active = list_active_evaluation_runs(app_resource)
    if not active:
        logger.info("No active RUNNING/QUEUED evaluation runs on %s.", app_resource)
        return 0

    logger.info("Active RUNNING/QUEUED evaluation runs on %s (%d):", app_resource, len(active))
    for run in active:
        logger.info(
            "  - %s (state=%s, operation=%s)",
            str(run.name).rsplit("/", 1)[-1],
            run.state.name if run.state is not None else "UNKNOWN",
            run.operation or "(none)",
        )

    confirm_action(
        f"cleanup of {len(active)} active run(s) on '{app_resource}'",
        assume_yes=assume_yes,
        prompt=(
            f"Cancel and delete {len(active)} active evaluation run(s) "
            f"on '{app_resource}'? [y/N]: "
        ),
        non_interactive_error=(
            f"Refusing non-interactive cleanup of {len(active)} active run(s) on "
            f"'{app_resource}': pass --yes to confirm."
        ),
        abort_error="Aborted active evaluation run cleanup.",
    )

    ev_client = evaluations_client(app_resource)
    cancelled = 0
    errors: list[str] = []
    for run in active:
        if run.operation:
            try:
                ev_client.client._transport.operations_client.cancel_operation(
                    name=run.operation
                )
            except Exception as exc:
                msg = f"cancel operation {run.operation}: {exc}"
                logger.warning("   Could not %s", msg)
                errors.append(msg)
        try:
            ev_client.client.delete_evaluation_run(name=run.name)
            cancelled += 1
        except Exception as exc:
            msg = f"delete run {run.name}: {exc}"
            logger.warning("   Could not %s", msg)
            errors.append(msg)
    logger.info("Cleaned up %d/%d active evaluation run(s).", cancelled, len(active))
    if errors:
        raise RuntimeError(
            f"Incomplete active evaluation run cleanup on '{app_resource}' "
            f"({cancelled}/{len(active)} deleted; {len(errors)} error(s)): "
            + "; ".join(errors)
        )
    return cancelled


def _count_failed_terminal_results(ordered_results: list[Any]) -> int:
    """Count every terminal evaluation whose status is not COMPLETED + PASS."""
    failed = 0
    for res in ordered_results:
        exec_state = str(res.execution_state.name) if res.execution_state is not None else ""
        eval_status = str(res.evaluation_status.name) if res.evaluation_status is not None else ""
        if exec_state != "COMPLETED" or eval_status != "PASS":
            failed += 1
    return failed


def attempt_golden_run(
    app_resource: str,
    evaluation_names: list[str],
    tool_call_behaviour: str,
    app_version: str | None = None,
    *,
    timeout_seconds: float = 600.0,
) -> GoldenRunResult:
    """Run golden evaluations in batches of 10 via the platform LRO and score every result."""
    import pandas as pd
    from cxas_scrapi.cli.main import filter_metrics_and_assess
    from google.cloud.ces_v1beta import types

    eval_client = evaluations_client(app_resource)
    eval_utils = eval_utils_client(app_resource)
    version_resource = ""
    if app_version:
        version_resource = (
            app_version
            if app_version.startswith("projects/")
            else f"{app_resource}/versions/{app_version}"
        )

    batch_size = 10
    chunks = [
        evaluation_names[i : i + batch_size]
        for i in range(0, len(evaluation_names), batch_size)
    ]
    completed_by_eval: dict[str, Any] = {}

    for chunk_idx, chunk in enumerate(chunks, start=1):
        if len(chunks) > 1:
            logger.info(
                "   Running sub-batch %d/%d (%d evaluation(s))...",
                chunk_idx,
                len(chunks),
                len(chunk),
            )
        request = types.RunEvaluationRequest(
            app=app_resource,
            evaluations=chunk,
            run_count=1,
        )
        if version_resource:
            request.app_version = version_resource
        request.golden_run_method = types.GoldenRunMethod.NAIVE
        request.config.tool_call_behaviour = types.EvaluationToolCallBehaviour[
            tool_call_behaviour
        ]
        op = eval_client.client.run_evaluation(request=request)
        resp = op.result(timeout=timeout_seconds)
        run_name = str(resp.evaluation_run or "").strip() if resp is not None else ""
        if not run_name and op.metadata is not None:
            run_name = str(op.metadata.evaluation_run or "").strip()
        if not run_name:
            raise RuntimeError(
                f"Sub-batch {chunk_idx}/{len(chunks)} completed without returning an evaluation_run resource."
            )

        run_obj = eval_client.client.get_evaluation_run(name=run_name)
        for res_name in list(run_obj.evaluation_results or []):
            res = eval_client.get_evaluation_result(res_name)
            if str(res.execution_state.name) in ("COMPLETED", "ERROR"):
                completed_by_eval.setdefault(evaluation_of_result(res), res)

        missing = [ev for ev in chunk if ev not in completed_by_eval]
        if missing:
            state_label = run_obj.state.name if run_obj.state is not None else "UNKNOWN"
            raise RuntimeError(
                f"Evaluation run {run_name} (state={state_label}) left "
                f"{len(missing)} unreconciled evaluation(s): {missing}"
            )

    ordered_results = [completed_by_eval[ev] for ev in evaluation_names]
    results = eval_utils.evals_to_dataframe(results=ordered_results)
    passed = bool(filter_metrics_and_assess(results, False))
    df_failures = results.get("failures", pd.DataFrame())
    failures = [] if df_failures.empty else df_failures.to_dict(orient="records")
    failed_count = (
        0 if passed else max(1, _count_failed_terminal_results(ordered_results))
    )
    return GoldenRunResult(passed=passed, failures=failures, failed_count=failed_count)


def evaluate_prefix(
    app_resource: str,
    prefix: str,
    tool_call_behaviour: str = DEFAULT_TOOL_CALL_BEHAVIOUR,
    app_version: str | None = None,
    *,
    retry_failed: bool = False,
    excluded_names: set[str] | None = None,
) -> PrefixOutcome:
    """Execute live evaluation for a single prefix, reporting first-pass results honestly."""
    if tool_call_behaviour not in TOOL_CALL_BEHAVIOURS:
        raise ValueError(
            f"tool_call_behaviour must be one of {TOOL_CALL_BEHAVIOURS}, "
            f"got: {tool_call_behaviour!r}"
        )

    logger.info(
        "   Running live evaluations for prefix '%s' under NAIVE method (tool calls: %s)...",
        prefix,
        tool_call_behaviour,
    )
    started = time.monotonic()
    try:
        evaluation_names = resolve_evaluations_by_prefix(
            app_resource, prefix, excluded_names=excluded_names
        )
    except Exception as e:
        logger.error("   ❌ Could not list evaluations on %s: %s", app_resource, e)
        return PrefixOutcome(prefix, passed=False, infra_error=True)

    if not evaluation_names:
        logger.error(
            "   ❌ No golden evaluation matches prefix '%s' on %s.", prefix, app_resource
        )
        return PrefixOutcome(prefix, passed=False)

    total = len(evaluation_names)
    logger.info("   Found %d matching golden evaluation(s).", total)

    failures: list[dict[str, Any]] = []
    first_pass_failed = 0
    infra_error = False
    try:
        run_result = attempt_golden_run(
            app_resource,
            evaluation_names,
            tool_call_behaviour,
            app_version=app_version,
        )
        passed = run_result.passed
        failures = run_result.failures
        first_pass_failed = run_result.failed_count
    except (Exception, SystemExit) as e:
        logger.warning(
            "   ⚠️ Evaluation run for prefix '%s' did not complete: %s", prefix, e
        )
        passed = False
        infra_error = True

    if passed:
        logger.info("   ✅ Prefix '%s' passed on first attempt!", prefix)
        return PrefixOutcome(
            prefix, passed=True, total=total, seconds=time.monotonic() - started
        )

    print_failure_diagnostics(prefix, failures)

    rerun_passed: bool | None = None
    if retry_failed and not infra_error:
        logger.warning(
            "   ↻ --retry-failed set: running separate diagnostic rerun for prefix '%s' "
            "(first-pass failure remains recorded)...",
            prefix,
        )
        try:
            rerun_res = attempt_golden_run(
                app_resource,
                evaluation_names,
                tool_call_behaviour,
                app_version=app_version,
            )
            rerun_passed = bool(rerun_res.passed)
        except (Exception, SystemExit):
            rerun_passed = False
        logger.info(
            "   Diagnostic rerun for prefix '%s': %s (first-pass: FAILED).",
            prefix,
            "PASSED" if rerun_passed else "FAILED",
        )

    return PrefixOutcome(
        prefix,
        passed=False,
        total=total,
        failed=first_pass_failed,
        seconds=time.monotonic() - started,
        rerun_passed=rerun_passed,
        infra_error=infra_error,
    )


def _run_pass(
    app_resource: str,
    prefixes: list[str],
    tool_call_behaviour: str,
    stop_on_failure: bool,
    app_version: str | None = None,
    *,
    retry_failed: bool = False,
    excluded_names: set[str] | None = None,
) -> list[PrefixOutcome]:
    outcomes = []
    for prefix in prefixes:
        outcome = evaluate_prefix(
            app_resource,
            prefix,
            tool_call_behaviour,
            app_version=app_version,
            retry_failed=retry_failed,
            excluded_names=excluded_names,
        )
        outcomes.append(outcome)
        if stop_on_failure and not outcome.passed:
            break
    return outcomes


def _log_stability_summary(passes: list[list[PrefixOutcome]]) -> None:
    """Print one line per pass so first-pass flakiness and infra errors stay distinct."""
    logger.info("==> Stability summary over %d pass(es):", len(passes))
    for idx, outcomes in enumerate(passes, start=1):
        total = sum(o.total for o in outcomes)
        failed = sum(o.failed for o in outcomes if not o.infra_error)
        infra_errored = sum(o.total for o in outcomes if o.infra_error)
        passed = total - failed - infra_errored
        seconds = sum(o.seconds for o in outcomes)
        rate = (100.0 * passed / total) if total else 0.0
        marker = "✅" if all(o.passed for o in outcomes) else "❌"
        notes: list[str] = []
        if infra_errored:
            notes.append(f"infra errors: {infra_errored}")
        if any(o.rerun_passed is not None for o in outcomes):
            rerun_ok = sum(1 for o in outcomes if o.rerun_passed)
            rerun_total = sum(1 for o in outcomes if o.rerun_passed is not None)
            notes.append(f"diagnostic reruns passed: {rerun_ok}/{rerun_total}")
        note_str = f" [{'; '.join(notes)}]" if notes else ""
        logger.info(
            "   %s Pass %d/%d: %d/%d evaluations passed on first attempt (%.1f%%) in %.0fs%s",
            marker,
            idx,
            len(passes),
            passed,
            total,
            rate,
            seconds,
            note_str,
        )


def run_live_evaluations(
    app_resource: str,
    prefixes: list[str],
    tool_call_behaviour: str = DEFAULT_TOOL_CALL_BEHAVIOUR,
    runs: int = 1,
    delay_seconds: int = 0,
    app_version: str | None = None,
    *,
    retry_failed: bool = False,
    excluded_names: set[str] | None = None,
) -> None:
    """Coordinate live evaluations across journey prefixes without cancelling other runs."""
    passes: list[list[PrefixOutcome]] = []
    for run_idx in range(1, runs + 1):
        if runs > 1:
            logger.info("==> Evaluation pass %d/%d on %s...", run_idx, runs, app_resource)
        passes.append(
            _run_pass(
                app_resource,
                prefixes,
                tool_call_behaviour,
                stop_on_failure=runs == 1,
                app_version=app_version,
                retry_failed=retry_failed,
                excluded_names=excluded_names,
            )
        )
        if run_idx < runs and delay_seconds > 0:
            logger.info("   Waiting %ds before next evaluation pass...", delay_seconds)
            time.sleep(delay_seconds)

    if runs > 1:
        _log_stability_summary(passes)
    if not all(o.passed for outcomes in passes for o in outcomes):
        sys.exit(1)


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI subcommand parser for run_golden_evals.py."""
    parser = argparse.ArgumentParser(
        prog="run_golden_evals.py",
        description="Preflight, synchronize, and run CXAS platform golden evaluations.",
        allow_abbrev=False,
    )
    add_config_argument(parser)
    sub = parser.add_subparsers(dest="action", required=True)

    p_pre = sub.add_parser(
        "preflight",
        help="Validate and offline-compile golden YAMLs with zero RPCs.",
        allow_abbrev=False,
    )
    p_pre.add_argument(
        "--include-sample-demo",
        dest="include_sample_demo",
        action="store_true",
        default=False,
    )

    p_sync = sub.add_parser(
        "sync",
        help="Synchronize managed golden evaluations to target.",
        allow_abbrev=False,
    )
    p_sync.add_argument("target")
    p_sync.add_argument("-y", "--yes", dest="assume_yes", action="store_true", default=False)
    p_sync.add_argument("--replace-all", dest="replace_all", action="store_true", default=False)
    p_sync.add_argument(
        "--force-active-runs", dest="force_active_runs", action="store_true", default=False
    )
    p_sync.add_argument(
        "--include-sample-demo", dest="include_sample_demo", action="store_true", default=False
    )

    p_run = sub.add_parser(
        "run",
        help="Run server-side NAIVE golden evaluations on target.",
        allow_abbrev=False,
    )
    p_run.add_argument("target", nargs="?", default=None)
    p_run.add_argument(
        "behaviour",
        nargs="?",
        type=str.upper,
        choices=TOOL_CALL_BEHAVIOURS,
        default=DEFAULT_TOOL_CALL_BEHAVIOUR,
    )
    p_run.add_argument("--runs", type=positive_int_arg, default=1)
    p_run.add_argument("--delay", type=_non_negative_int, default=0)
    p_run.add_argument("--prefix", action="append", dest="prefixes", default=None)
    p_run.add_argument("--app-version", dest="app_version", default=None)
    p_run.add_argument("--retry-failed", dest="retry_failed", action="store_true", default=False)
    p_run.add_argument(
        "--include-sample-demo", dest="include_sample_demo", action="store_true", default=False
    )

    p_cleanup = sub.add_parser(
        "cleanup-runs",
        help="Cancel and delete active RUNNING/QUEUED evaluation runs on target.",
        allow_abbrev=False,
    )
    p_cleanup.add_argument("target")
    p_cleanup.add_argument("-y", "--yes", dest="assume_yes", action="store_true", default=False)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    ws = load_workspace(args.config)
    if args.action == "preflight":
        preflight_goldens(
            ws.goldens_dir,
            app_dir=ws.app_dir,
            workspace_root=ws.root,
            include_sample_demo=bool(args.include_sample_demo),
        )
        return

    app_resource = resolve_app_resource(ws, args.target)
    if args.action == "sync":
        sync_evals(
            app_resource,
            ws.goldens_dir,
            app_dir=ws.app_dir,
            workspace_root=ws.root,
            assume_yes=bool(args.assume_yes),
            replace_all=bool(args.replace_all),
            force_active_runs=bool(args.force_active_runs),
            prod_app_resource=ws.prod_app_resource,
            include_sample_demo=bool(args.include_sample_demo),
        )
    elif args.action == "cleanup-runs":
        cleanup_active_runs(app_resource, assume_yes=bool(args.assume_yes))
    else:
        prefixes, excluded = select_run_targets(
            ws,
            explicit_prefixes=args.prefixes,
            include_sample_demo=bool(args.include_sample_demo),
        )
        run_live_evaluations(
            app_resource,
            prefixes,
            tool_call_behaviour=args.behaviour,
            runs=args.runs,
            delay_seconds=args.delay,
            app_version=args.app_version,
            retry_failed=bool(args.retry_failed),
            excluded_names=excluded or None,
        )


if __name__ == "__main__":
    main()
