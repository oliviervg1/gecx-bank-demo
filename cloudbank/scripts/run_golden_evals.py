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

The goldens directory and the journey prefixes come from the workspace's
``gecx-config.json`` (``goldens_dir``, ``golden_prefixes``); see
``gecx_workspace.py``.
"""

from __future__ import annotations

import argparse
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
    Workspace,
    add_config_argument,
    confirm_action,
    load_workspace,
    resolve_catalog_mode,
)
from manage_app import (  # noqa: E402
    ensure_no_active_runs,
    evaluations_client,
    is_golden_evaluation,
    list_active_evaluation_runs,
    resolve_app_resource,
)

# The golden gate asks the platform to answer tool calls with server-side
# fakes, so a red gate means the app changed rather than a backend the CI
# environment cannot reach (or whose live state should not gate a merge).
# REAL remains available for a deliberate run against the live backends, which
# is the only thing that will notice an endpoint breaking.
DEFAULT_TOOL_CALL_BEHAVIOUR = "FAKE"
TOOL_CALL_BEHAVIOURS = ("FAKE", "REAL")

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


_SYSTEM_TOOL_ACTIONS = frozenset({"end_session"})
_ACTIVE_RUN_STATES = frozenset(
    {"QUEUED", "RUNNING", "EVALUATION_RUN_STATE_UNSPECIFIED"}
)
_TERMINAL_RUN_STATES = frozenset({"COMPLETED", "ERROR", "CANCELLED"})
_SAMPLE_DEMO_ONLY_TAG = "sample_demo_only"
_DEFAULT_CATALOG_MODE = DEFAULT_CATALOG_MODE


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


def _has_sample_demo_only_tag(tags: Any) -> bool:
    """Return True when tags include the sample_demo_only marker."""
    return isinstance(tags, list) and any(
        isinstance(t, str) and t.strip() == _SAMPLE_DEMO_ONLY_TAG for t in tags
    )


def excluded_sample_demo_golden_names(
    goldens_dir: Path,
    *,
    app_dir: Path | None = None,
    workspace_root: Path | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> set[str]:
    """Return golden conversation names excluded because catalog_mode != sample_demo."""
    mode = catalog_mode or active_catalog_mode(
        goldens_dir=goldens_dir, app_dir=app_dir, workspace_root=workspace_root
    )
    if include_sample_demo or mode == _DEFAULT_CATALOG_MODE:
        return set()
    gdir = Path(goldens_dir)
    excluded: set[str] = set()
    for gf in sorted(gdir.glob("*.yaml")):
        raw_text = gf.read_text(encoding="utf-8")
        if not raw_text.strip():
            continue
        data = yaml.safe_load(raw_text)
        if not isinstance(data, dict):
            continue
        for conv in data.get("conversations") or []:
            if isinstance(conv, dict) and _has_sample_demo_only_tag(conv.get("tags")):
                name = str(conv.get("conversation") or "").strip()
                if name:
                    excluded.add(name)
    return excluded


def active_golden_prefixes(
    ws: Workspace,
    *,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> list[str]:
    """Return default journey prefixes excluding any prefix backed solely by excluded sample_demo goldens."""
    configured = golden_prefixes(ws)
    excluded = excluded_sample_demo_golden_names(
        ws.goldens_dir,
        app_dir=ws.app_dir,
        workspace_root=ws.root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    if not excluded:
        return configured

    manifest = preflight_goldens(
        ws.goldens_dir,
        app_dir=ws.app_dir,
        workspace_root=ws.root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    active_names = [name for _, names in manifest for name in names]
    filtered = [
        prefix
        for prefix in configured
        if not prefix
        or any(name.startswith(prefix) for name in active_names)
        or not any(name.startswith(prefix) for name in excluded)
    ]
    return filtered or configured


def _resolve_tool_resource(eval_utils: Any, action: str) -> str:
    """Resolve a golden tool action strictly against app tool_map or explicit system tools."""
    tool_map = getattr(eval_utils, "tool_map", None) or {}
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
    agent_map = getattr(eval_utils, "agent_map", None) or {}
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


def eval_utils_client(app_resource: str) -> Any:
    """Return a live ``EvalUtils`` instance bound to remote tool/agent maps with non-creating expectations."""
    from cxas_scrapi.utils.eval_utils import EvalUtils

    eval_utils = EvalUtils(app_name=app_resource)
    eval_utils._process_dataset_turn = py_types.MethodType(
        build_ordered_turn_steps, eval_utils
    )
    _install_noncreating_expectations_guard(eval_utils)
    return eval_utils


def golden_prefixes(ws: Workspace) -> list[str]:
    """The journey prefixes to run, or one empty prefix meaning every golden evaluation."""
    return list(ws.golden_prefixes) or [""]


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


def build_ordered_turn_steps(
    eval_utils: Any,
    turn: Any,
    session_params: dict[str, Any],
    params_injected: bool,
) -> dict[str, Any]:
    """Compile a golden Turn into CXAS steps in chronological runtime execution order.

    Unlike cxas_scrapi's default ``EvalUtils._process_dataset_turn`` (which emits all
    ``agentResponse`` expectations at the top of the turn before ``toolCall`` and
    ``agentTransfer``), this helper splits the turn into per-agent segments delimited
    by ``transfer_to_agent``. Within each segment it emits:
      1. ``toolCall`` expectations (and ``toolResponse`` if present)
      2. ``agentResponse`` expectation for that agent (unless ``# silent``)
      3. ``agentTransfer`` expectation transitioning to the next agent
    """
    steps: list[dict[str, Any]] = []
    user_input_text = turn.user

    variables: dict[str, Any] = {}
    if not params_injected and session_params:
        variables.update(session_params)
        params_injected = True
    variables.update(turn.variables)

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
        # The YAML spells a transfer either as ``args: {agent: ...}`` or with the
        # SDK's ``agent:`` shorthand on the tool call itself.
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
        action = tool_call.action
        tool_call_id = f"adk-{uuid.uuid4()}"
        tool_resource = _resolve_tool_resource(eval_utils, action)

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

        agent_text = (
            segment_agents[seg_idx] if seg_idx < len(segment_agents) else ""
        )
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
            target_name = transfers[seg_idx]
            agent_resource = _resolve_agent_resource(eval_utils, target_name)
            steps.append(
                {
                    "expectation": {
                        "agentTransfer": {"targetAgent": agent_resource}
                    }
                }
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


def _offline_eval_utils(app_dir: Path | None = None) -> Any:
    """Create a strictly offline EvalUtils instance that never makes network calls."""
    from cxas_scrapi.utils.eval_utils import EvalUtils

    offline_app = "projects/offline-preflight/locations/eu/apps/local"
    eu = EvalUtils.__new__(EvalUtils)
    eu.app_name = offline_app
    eu.tool_map, eu.agent_map = _load_local_bundle_maps(app_dir, offline_app)
    eu._process_dataset_turn = py_types.MethodType(build_ordered_turn_steps, eu)
    _install_noncreating_expectations_guard(eu)
    return eu


def _turn_has_real_assertion(turn: Any) -> bool:
    """Return True when a raw YAML turn asserts at least one tool call or spoken response."""
    if not isinstance(turn, dict):
        return False
    tool_calls = turn.get("tool_calls") or []
    if isinstance(tool_calls, list) and any(
        isinstance(tc, dict) and str(tc.get("action") or "").strip()
        for tc in tool_calls
    ):
        return True
    raw_agent = turn.get("agent")
    if isinstance(raw_agent, str):
        stripped = raw_agent.strip()
        return bool(stripped) and "# silent" not in stripped
    if isinstance(raw_agent, list):
        return any(
            isinstance(item, str)
            and bool(item.strip())
            and "# silent" not in item
            for item in raw_agent
        )
    return False


def _validate_compiled_eval_payload(
    eval_dict: dict[str, Any],
    expected_name: str,
    source_name: str,
) -> None:
    """Verify a compiled golden payload carries real names, steps, and valid Evaluation proto shape."""
    from google.cloud.ces_v1beta import types as ces_types
    from google.protobuf import json_format

    display_name = str(eval_dict.get("displayName") or "").strip()
    if not display_name or display_name == "Imported_Eval" or display_name != expected_name:
        raise ValueError(
            f"{source_name}: compiled displayName {display_name!r} does not match expected {expected_name!r}."
        )
    golden = eval_dict.get("golden")
    if not isinstance(golden, dict):
        raise ValueError(f"{source_name} ({expected_name}): compiled payload missing 'golden' object.")
    turns = golden.get("turns")
    if not isinstance(turns, list) or not turns:
        raise ValueError(f"{source_name} ({expected_name}): compiled payload has no turns.")
    for idx, compiled_turn in enumerate(turns, start=1):
        steps = compiled_turn.get("steps") if isinstance(compiled_turn, dict) else None
        if not isinstance(steps, list) or not steps:
            raise ValueError(
                f"{source_name} ({expected_name}) turn {idx}: compiled turn has no steps."
            )
        has_expectation = any(
            isinstance(step, dict) and "expectation" in step for step in steps
        )
        if not has_expectation:
            raise ValueError(
                f"{source_name} ({expected_name}) turn {idx}: compiled turn has zero expectation steps."
            )
        for step in steps:
            exp = step.get("expectation") if isinstance(step, dict) else None
            if isinstance(exp, dict) and "toolResponse" in exp:
                resp_val = exp["toolResponse"].get("response")
                if resp_val is not None and not isinstance(resp_val, dict):
                    raise ValueError(
                        f"{source_name} ({expected_name}) turn {idx}: toolResponse.response "
                        f"must be a JSON object/mapping, got {type(resp_val).__name__}."
                    )

    # Validate exact wire serialization against google.cloud.ces_v1beta.types.Evaluation
    # (mirrors cxas_scrapi.core.evaluations.Evaluations.create_evaluation before any mutation).
    try:
        eval_message = ces_types.Evaluation()
        json_format.ParseDict(
            eval_dict, eval_message._pb, ignore_unknown_fields=True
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
    """Strictly validate and offline-compile every active golden YAML file with zero remote RPCs.

    When ``catalog_mode != "sample_demo"`` (unless ``include_sample_demo=True``),
    conversations tagged ``sample_demo_only`` are filtered out per conversation
    while still syntax- and schema-validating every conversation in the file.

    Returns ``[(file_path, [display_name, ...]), ...]`` in deterministic order.
    """
    gdir = Path(goldens_dir)
    golden_files = sorted(gdir.glob("*.yaml"))
    if not golden_files:
        raise ValueError(f"No golden YAML files found in '{gdir}'.")

    mode = catalog_mode or active_catalog_mode(
        goldens_dir=gdir, app_dir=app_dir, workspace_root=workspace_root
    )
    skip_sample_demo = mode != _DEFAULT_CATALOG_MODE and not include_sample_demo

    offline_eu = _offline_eval_utils(app_dir=app_dir)
    seen_names: dict[str, str] = {}
    manifest: list[tuple[Path, list[str]]] = []
    skipped_count = 0

    for gf in golden_files:
        raw_text = gf.read_text(encoding="utf-8")
        if not raw_text.strip():
            raise ValueError(f"{gf.name}: golden YAML file is empty.")
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise ValueError(f"{gf.name}: invalid YAML syntax: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{gf.name}: expected a YAML mapping at top level.")

        conversations = data.get("conversations")
        if not isinstance(conversations, list) or not conversations:
            raise ValueError(
                f"{gf.name}: expected a non-empty 'conversations' list."
            )

        active_names: list[str] = []
        for idx, conv in enumerate(conversations, start=1):
            if not isinstance(conv, dict):
                raise ValueError(f"{gf.name}: conversation #{idx} must be a mapping.")
            raw_name = conv.get("conversation")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ValueError(
                    f"{gf.name}: conversation #{idx} must declare an explicit non-empty 'conversation' name."
                )
            if raw_name != raw_name.strip():
                raise ValueError(
                    f"{gf.name}: conversation #{idx} name {raw_name!r} must not have leading or trailing whitespace."
                )
            name = raw_name
            if name == "Imported_Eval":
                raise ValueError(
                    f"{gf.name}: conversation #{idx} must declare an explicit non-empty 'conversation' name."
                )
            if name in seen_names:
                raise ValueError(
                    f"{gf.name}: duplicate golden display name {name!r} "
                    f"(already declared in {seen_names[name]})."
                )
            seen_names[name] = gf.name

            turns = conv.get("turns")
            if not isinstance(turns, list) or not turns:
                raise ValueError(f"{gf.name} ({name}): must declare a non-empty 'turns' list.")
            for turn_idx, turn in enumerate(turns, start=1):
                if not _turn_has_real_assertion(turn):
                    raise ValueError(
                        f"{gf.name} ({name}) turn {turn_idx}: must declare at least one "
                        "tool_calls entry or non-silent agent expectation."
                    )
            if skip_sample_demo and _has_sample_demo_only_tag(conv.get("tags")):
                skipped_count += 1
                continue
            active_names.append(name)

        if not active_names:
            logger.info(
                "Skipping %s (all conversations tagged %s under catalog_mode=%s).",
                gf.name,
                _SAMPLE_DEMO_ONLY_TAG,
                mode,
            )
            continue

        compiled = offline_eu.load_golden_evals_from_yaml(str(gf))
        active_compiled = _filter_compiled_by_names(compiled, active_names, gf.name)
        for eval_dict, expected_name in zip(active_compiled, active_names, strict=True):
            _validate_compiled_eval_payload(eval_dict, expected_name, gf.name)

        manifest.append((gf, active_names))

    if not manifest:
        raise ValueError(
            f"No active golden evaluations remained in '{gdir}' under catalog_mode={mode!r}."
        )

    total = sum(len(names) for _, names in manifest)
    skipped_note = (
        f" (skipped {skipped_count} {_SAMPLE_DEMO_ONLY_TAG} conversation(s) for catalog_mode={mode})"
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
    delete_names: list[str],
    assume_yes: bool,
) -> None:
    """Require --yes for --replace-all and --yes or interactive confirmation for prod syncs."""
    if replace_all:
        if not assume_yes:
            raise RuntimeError(
                f"Refusing --replace-all wipe of {len(delete_names)} evaluation(s) on "
                f"'{app_resource}': explicit --replace-all --yes is required."
            )
        return
    if assume_yes or not is_prod:
        return
    confirm_action(
        f"destructive sync on '{app_resource}'",
        assume_yes=False,
        prompt=(
            f"Confirm replacing {len(delete_names)} managed prod golden evaluation(s) "
            f"on '{app_resource}'? [y/N]: "
        ),
        non_interactive_error=(
            f"Refusing non-interactive destructive sync (managed prod golden evaluations) on '{app_resource}': "
            "pass --yes to confirm."
        ),
        abort_error="Aborted destructive golden evaluation sync.",
    )


def _find_dataset_references(
    eval_client: Any,
    app_resource: str,
    candidates: list[Any],
) -> dict[str, list[str]]:
    """Return {display_name: [dataset_name, ...]} for any planned deletion linked to a dataset."""
    if not candidates:
        return {}
    by_resource = {str(ev.name): str(ev.display_name) for ev in candidates}
    refs: dict[str, set[str]] = {}
    for ev in candidates:
        linked = list(getattr(ev, "evaluation_datasets", None) or [])
        if linked:
            refs.setdefault(str(ev.display_name), set()).update(str(ds) for ds in linked)

    raw_client = getattr(eval_client, "client", None)
    if raw_client is not None and hasattr(raw_client, "list_evaluation_datasets"):
        for ds in raw_client.list_evaluation_datasets(parent=app_resource):
            ds_label = str(getattr(ds, "display_name", "") or getattr(ds, "name", ""))
            for ev_ref in list(getattr(ds, "evaluations", None) or []):
                ev_name = str(ev_ref)
                if ev_name in by_resource:
                    refs.setdefault(by_resource[ev_name], set()).add(ds_label)

    return {k: sorted(v) for k, v in sorted(refs.items())}


def _delete_remote_evaluation(
    eval_client: Any,
    ev: Any,
    *,
    force: bool,
) -> None:
    """Delete one remote evaluation using observed etag and explicit force flag."""
    raw_client = getattr(eval_client, "client", None)
    etag = str(getattr(ev, "etag", "") or "")
    if raw_client is not None and hasattr(raw_client, "delete_evaluation"):
        from google.cloud.ces_v1beta import types

        req = types.DeleteEvaluationRequest(
            name=str(ev.name),
            force=force,
            etag=etag,
        )
        raw_client.delete_evaluation(request=req)
        return
    eval_client.delete_evaluation(ev.name, force=force)


def _validate_live_maps_populated(live_eval_utils: Any, app_resource: str) -> None:
    """Fail closed when EvalUtils silently fell back to empty tool/agent maps."""
    tool_map = getattr(live_eval_utils, "tool_map", None) or {}
    agent_map = getattr(live_eval_utils, "agent_map", None) or {}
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

    # 1. Zero-RPC offline preflight before any remote call.
    manifest = preflight_goldens(
        goldens_dir,
        app_dir=app_dir,
        workspace_root=workspace_root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    managed_order = [name for _, names in manifest for name in names]
    managed_names = set(managed_order)

    # 2. Early active-run check before remote binding work.
    ensure_no_active_runs(
        app_resource,
        force_active_runs=force_active_runs,
        operation_label="golden evaluation sync",
    )

    # 3. Live remote binding BEFORE deleting anything so create_evaluation receives real IDs
    #    (eval_utils_client installs the uniform non-creating expectations guard).
    eval_client = evaluations_client(app_resource)
    live_eval_utils = eval_utils_client(app_resource)
    _validate_live_maps_populated(live_eval_utils, app_resource)
    bound_evals: list[dict[str, Any]] = []
    for gf, expected_names in manifest:
        loaded = live_eval_utils.load_golden_evals_from_yaml(str(gf))
        active_loaded = _filter_compiled_by_names(loaded, expected_names, gf.name)
        for eval_dict, expected_name in zip(active_loaded, expected_names, strict=True):
            _validate_compiled_eval_payload(eval_dict, expected_name, gf.name)
            bound_evals.append(eval_dict)

    # 4. Inspect remote inventory and fail closed on non-golden collisions or dataset references.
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

    dataset_refs = _find_dataset_references(eval_client, app_resource, to_delete)
    if dataset_refs and not replace_all:
        summary = "; ".join(
            f"{ev_name} -> {', '.join(ds_list)}"
            for ev_name, ds_list in dataset_refs.items()
        )
        raise RuntimeError(
            f"Refusing normal sync on '{app_resource}': planned deletion(s) are referenced "
            f"by evaluation dataset(s) ({summary}). Recreating evaluations would break those "
            "dataset links; detach them or pass --replace-all --yes explicitly."
        )
    if dataset_refs and replace_all:
        logger.warning(
            "   --replace-all will force-unlink dataset references for: %s",
            ", ".join(dataset_refs.keys()),
        )

    _confirm_destructive_sync(
        app_resource,
        is_prod=bool(prod_app_resource and app_resource == prod_app_resource),
        replace_all=replace_all,
        delete_names=[str(ev.display_name) for ev in to_delete],
        assume_yes=assume_yes,
    )

    # 5. Final active-run gate immediately before first mutation (after TTY pause / live binding).
    ensure_no_active_runs(
        app_resource,
        force_active_runs=force_active_runs,
        operation_label="golden evaluation sync",
    )

    # 6. Delete strictly scoped evaluations with etag (force=False for normal sync).
    for ev in to_delete:
        _delete_remote_evaluation(eval_client, ev, force=replace_all)
    if to_delete:
        logger.info(
            "   Cleaned %d %s evaluation(s) prior to create.",
            len(to_delete),
            "existing" if replace_all else "managed golden",
        )

    # 7. Upload via create_evaluation (not blind update_evaluation upsert) with recovery logging.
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
        if bool(getattr(res, "invalid", False)):
            raise RuntimeError(
                f"Created golden evaluation '{name}' ({res.name}) was marked invalid by the server."
            )
        uploaded_names.append(name)
        logger.info("   Created: '%s' (%s)", res.display_name, res.name)

    # 8. Post-upload verification against exact remote managed golden name set and validity.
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
        name for name, ev in remote_managed.items() if bool(getattr(ev, "invalid", False))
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
    """Formats a single evaluation failure into readable log lines."""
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
    """Logs a formatted diagnostic box strictly for the current run's failures."""
    if not failures:
        logger.error(
            "❌ Evaluations for prefix '%s' failed (no detailed failure records returned for this run).",
            prefix,
        )
        return

    logger.error(
        "======================================================================="
    )
    logger.error("❌ EVALUATION FAILURE DIAGNOSTICS FOR PREFIX '%s'", prefix)
    logger.error(
        "======================================================================="
    )
    for row in failures:
        for line in format_single_failure(row):
            logger.error(line)
    logger.error(
        "=======================================================================\n"
    )


def resolve_evaluations_by_prefix(
    app_resource: str,
    prefix: str,
    *,
    excluded_names: set[str] | None = None,
) -> list[str]:
    """Lists resource names of active golden evaluations whose display name starts with prefix."""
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
    """Returns the resource name of the evaluation an EvaluationResult belongs to."""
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

    logger.info(
        "Active RUNNING/QUEUED evaluation runs on %s (%d):",
        app_resource,
        len(active),
    )
    for run in active:
        state_name = getattr(getattr(run, "state", None), "name", "UNKNOWN")
        logger.info(
            "  - %s (state=%s, operation=%s)",
            str(run.name).rsplit("/", 1)[-1],
            state_name,
            run.operation or "(none)",
        )

    if not assume_yes:
        if not sys.stdin.isatty():
            raise RuntimeError(
                f"Refusing non-interactive cleanup of {len(active)} active run(s) on "
                f"'{app_resource}': pass --yes to confirm."
            )
        sys.stderr.write(
            f"Cancel and delete {len(active)} active evaluation run(s) on '{app_resource}'? [y/N]: "
        )
        sys.stderr.flush()
        reply = sys.stdin.readline().strip().lower()
        if reply not in ("y", "yes"):
            raise RuntimeError("Aborted active evaluation run cleanup.")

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


@dataclass
class GoldenRunResult:
    """Terminal scored outcome of one golden evaluation batch execution."""

    passed: bool
    failures: list[dict[str, Any]]
    failed_count: int


def _cancel_and_reconcile_owned_run(
    eval_client: Any,
    op_name: str,
    run_name: str | None,
    pending_chunk: list[str],
    completed_by_eval: dict[str, Any],
    *,
    cancel_wait_polls: int = 12,
    poll_interval_seconds: float = 1.0,
) -> list[str]:
    """Cancel an owned stalled run, wait boundedly for terminal state, re-harvest late results, then delete."""
    if op_name:
        try:
            eval_client.client._transport.operations_client.cancel_operation(
                name=op_name
            )
        except Exception as exc:
            raise RuntimeError(
                f"Failed to cancel owned stalled evaluation operation {op_name}; "
                f"refusing to delete or replay: {exc}"
            ) from exc

    if not run_name:
        return pending_chunk

    final_run_obj: Any = None
    stopped = False
    max_polls = max(1, cancel_wait_polls)
    for poll_idx in range(max_polls):
        try:
            final_run_obj = eval_client.client.get_evaluation_run(name=run_name)
        except Exception as exc:
            raise RuntimeError(
                f"Could not verify post-cancel state of owned run {run_name}; "
                f"refusing to delete or replay: {exc}"
            ) from exc
        state_name = str(getattr(getattr(final_run_obj, "state", None), "name", ""))
        if state_name in _TERMINAL_RUN_STATES:
            stopped = True
            break
        if poll_idx + 1 < max_polls and poll_interval_seconds > 0:
            time.sleep(poll_interval_seconds)

    if not stopped or final_run_obj is None:
        raise RuntimeError(
            f"Owned evaluation run {run_name} did not reach a terminal state "
            f"(COMPLETED/ERROR/CANCELLED) after cancel_operation({op_name}); "
            "refusing to delete or replay uncertain state."
        )

    # Re-harvest any late terminal results that finished while async cancellation was in flight.
    remaining, _, final_errs = _harvest_terminal_results(
        eval_client,
        list(final_run_obj.evaluation_results or []),
        pending_chunk,
        completed_by_eval,
    )
    if final_errs:
        raise RuntimeError(
            f"Could not read evaluation result(s) after cancelling owned run {run_name}; "
            f"refusing to delete or replay unknown outcomes: {'; '.join(final_errs)}"
        )

    try:
        eval_client.client.delete_evaluation_run(name=run_name)
    except Exception as exc:
        raise RuntimeError(
            f"Failed to delete stopped owned evaluation run {run_name}: {exc}"
        ) from exc

    return remaining


def _harvest_terminal_results(
    eval_client: Any,
    result_names: list[str],
    pending_chunk: list[str],
    completed_by_eval: dict[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """Fetch each result ID individually, committing terminal outcomes immutably.

    Returns ``(remaining_pending, observed_states, fetch_errors)``.
    """
    observed_states: list[str] = []
    fetch_errors: list[str] = []
    for res_name in result_names:
        try:
            res = eval_client.get_evaluation_result(res_name)
        except Exception as exc:
            fetch_errors.append(f"{res_name}: {exc}")
            continue
        state_name = str(res.execution_state.name)
        observed_states.append(state_name)
        if state_name in ("COMPLETED", "ERROR"):
            ev_id = evaluation_of_result(res)
            if ev_id not in completed_by_eval:
                completed_by_eval[ev_id] = res
    remaining = [ev for ev in pending_chunk if ev not in completed_by_eval]
    return remaining, observed_states, fetch_errors


def _count_failed_terminal_results(ordered_results: list[Any]) -> int:
    """Count every terminal evaluation whose status is not COMPLETED + PASS."""
    failed = 0
    for res in ordered_results:
        exec_state = str(getattr(getattr(res, "execution_state", None), "name", ""))
        eval_status = str(
            getattr(getattr(res, "evaluation_status", None), "name", "")
        )
        if exec_state != "COMPLETED" or eval_status != "PASS":
            failed += 1
    return failed


def attempt_golden_run(
    app_resource: str,
    evaluation_names: list[str],
    tool_call_behaviour: str,
    app_version: str | None = None,
    *,
    poll_interval_seconds: float = 5.0,
    timeout_seconds: float = 600.0,
    stall_poll_threshold: int = 18,
    hard_stall_poll_threshold: int = 36,
    cancel_wait_polls: int = 12,
) -> GoldenRunResult:
    """Run one batch of goldens to completion, harvesting partial terminal results on stalls."""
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
        pending_chunk = list(chunk)
        if len(chunks) > 1:
            logger.info(
                "   Running sub-batch %d/%d (%d evaluation(s))...",
                chunk_idx,
                len(chunks),
                len(pending_chunk),
            )
        for chunk_attempt in (1, 2, 3):
            request = types.RunEvaluationRequest(
                app=app_resource,
                evaluations=pending_chunk,
                run_count=1,
            )
            if version_resource:
                request.app_version = version_resource
            request.golden_run_method = types.GoldenRunMethod.NAIVE
            request.config.tool_call_behaviour = types.EvaluationToolCallBehaviour[
                tool_call_behaviour
            ]
            op = eval_client.client.run_evaluation(request=request)
            op_name = op.operation.name
            run_name = None

            start_time = time.monotonic()
            last_completed_count = 0
            stalled_polls = 0
            run_completed = False

            while time.monotonic() - start_time < timeout_seconds:
                if not run_name:
                    for r in eval_client.client.list_evaluation_runs(
                        parent=app_resource
                    ):
                        if r.operation == op_name:
                            run_name = r.name
                            break
                if run_name:
                    run_obj = eval_client.client.get_evaluation_run(
                        name=run_name
                    )
                    completed_count = run_obj.progress.completed_count
                    if completed_count > last_completed_count:
                        last_completed_count = completed_count
                        stalled_polls = 0
                    else:
                        stalled_polls += 1

                    run_state = run_obj.state.name
                    result_names = list(run_obj.evaluation_results or [])
                    should_inspect = bool(result_names) and (
                        len(result_names) >= len(pending_chunk)
                        or run_state not in _ACTIVE_RUN_STATES
                        or stalled_polls >= stall_poll_threshold
                    )
                    if should_inspect:
                        pending_chunk, states, _ = _harvest_terminal_results(
                            eval_client, result_names, pending_chunk, completed_by_eval
                        )
                        if not pending_chunk:
                            run_completed = True
                            break
                        if run_state not in _ACTIVE_RUN_STATES:
                            break
                        if stalled_polls >= stall_poll_threshold and (
                            ("RUNNING" not in states and "QUEUED" in states)
                            or stalled_polls >= hard_stall_poll_threshold
                        ):
                            logger.warning(
                                "   ⚠️ Sub-batch %d/%d stalled with %d unfinished evaluation(s); "
                                "restarting unfinished subset only...",
                                chunk_idx,
                                len(chunks),
                                len(pending_chunk),
                            )
                            break
                    elif (
                        stalled_polls >= hard_stall_poll_threshold
                        or run_state not in _ACTIVE_RUN_STATES
                    ):
                        logger.warning(
                            "   ⚠️ Sub-batch %d/%d stalled before emitting all result IDs (%d unfinished); "
                            "restarting unfinished subset only...",
                            chunk_idx,
                            len(chunks),
                            len(pending_chunk),
                        )
                        break
                if poll_interval_seconds > 0:
                    time.sleep(poll_interval_seconds)

            if not run_completed:
                if not run_name:
                    _cancel_and_reconcile_owned_run(
                        eval_client,
                        op_name,
                        None,
                        pending_chunk,
                        completed_by_eval,
                        cancel_wait_polls=cancel_wait_polls,
                        poll_interval_seconds=poll_interval_seconds,
                    )
                    raise RuntimeError(
                        f"Sub-batch {chunk_idx}/{len(chunks)} never surfaced an evaluation run ID "
                        f"for operation {op_name}; refusing blind replay."
                    )
                final_run_obj = eval_client.client.get_evaluation_run(name=run_name)
                pending_chunk, _, final_errs = _harvest_terminal_results(
                    eval_client,
                    list(final_run_obj.evaluation_results or []),
                    pending_chunk,
                    completed_by_eval,
                )
                if not pending_chunk:
                    run_completed = True
                elif final_errs:
                    raise RuntimeError(
                        f"Could not read evaluation result(s) for owned run {run_name}; "
                        f"refusing to replay unknown outcomes: {'; '.join(final_errs)}"
                    )

            if run_completed or not pending_chunk:
                break

            pending_chunk = _cancel_and_reconcile_owned_run(
                eval_client,
                op_name,
                run_name,
                pending_chunk,
                completed_by_eval,
                cancel_wait_polls=cancel_wait_polls,
                poll_interval_seconds=poll_interval_seconds,
            )
            if not pending_chunk:
                break
            if chunk_attempt == 3:
                raise TimeoutError(
                    f"Evaluation sub-batch {chunk_idx}/{len(chunks)} left "
                    f"{len(pending_chunk)} unreconciled evaluation(s) after 3 attempts: "
                    f"{pending_chunk}"
                )

    missing_outcomes = [ev for ev in evaluation_names if ev not in completed_by_eval]
    if missing_outcomes:
        raise RuntimeError(
            f"Unreconciled evaluation outcomes for {len(missing_outcomes)} evaluation(s): "
            f"{missing_outcomes}"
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


def _version_kw(app_version: str | None) -> dict[str, Any]:
    """Returns ``{"app_version": app_version}`` only when ``app_version`` is set."""
    return {"app_version": app_version} if app_version else {}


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
        evaluation_names = (
            resolve_evaluations_by_prefix(
                app_resource, prefix, excluded_names=excluded_names
            )
            if excluded_names
            else resolve_evaluations_by_prefix(app_resource, prefix)
        )
    except Exception as e:
        logger.error(
            "   ❌ Could not list evaluations on %s: %s", app_resource, e
        )
        return PrefixOutcome(prefix, passed=False, infra_error=True)

    if not evaluation_names:
        logger.error(
            "   ❌ No golden evaluation matches prefix '%s' on %s.",
            prefix,
            app_resource,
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
            **_version_kw(app_version),
        )
        passed = run_result.passed
        failures = run_result.failures
        first_pass_failed = run_result.failed_count
    except (Exception, SystemExit) as e:
        logger.warning(
            "   ⚠️ Evaluation run for prefix '%s' did not complete: %s",
            prefix,
            e,
        )
        passed, failures = False, []
        first_pass_failed = 0
        infra_error = True

    if passed:
        logger.info("   ✅ Prefix '%s' passed on first attempt!", prefix)
        return PrefixOutcome(
            prefix,
            passed=True,
            total=total,
            seconds=time.monotonic() - started,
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
                **_version_kw(app_version),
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


def run_evaluation_prefix(
    app_resource: str,
    prefix: str,
    tool_call_behaviour: str = DEFAULT_TOOL_CALL_BEHAVIOUR,
    app_version: str | None = None,
) -> bool:
    """Returns whether every golden under `prefix` passed on first attempt."""
    return evaluate_prefix(
        app_resource, prefix, tool_call_behaviour, **_version_kw(app_version)
    ).passed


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
    """Runs every prefix once; with `stop_on_failure` the first red prefix ends the pass."""
    outcomes = []
    for prefix in prefixes:
        extra = {"excluded_names": excluded_names} if excluded_names else {}
        outcome = evaluate_prefix(
            app_resource,
            prefix,
            tool_call_behaviour,
            retry_failed=retry_failed,
            **extra,
            **_version_kw(app_version),
        )
        outcomes.append(outcome)
        if stop_on_failure and not outcome.passed:
            break
    return outcomes


def _log_stability_summary(passes: list[list[PrefixOutcome]]) -> None:
    """Prints one line per pass so first-pass flakiness and infra errors stay distinct."""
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
    """Coordinates running live evaluations across journey prefixes without cancelling other runs."""
    passes: list[list[PrefixOutcome]] = []
    for run_idx in range(1, runs + 1):
        if runs > 1:
            logger.info(
                "==> Evaluation pass %d/%d on %s...", run_idx, runs, app_resource
            )
        extra = {"excluded_names": excluded_names} if excluded_names else {}
        passes.append(
            _run_pass(
                app_resource,
                prefixes,
                tool_call_behaviour,
                stop_on_failure=runs == 1,
                retry_failed=retry_failed,
                **extra,
                **_version_kw(app_version),
            )
        )
        if run_idx < runs and delay_seconds > 0:
            logger.info(
                "   Waiting %ds before next evaluation pass...", delay_seconds
            )
            time.sleep(delay_seconds)

    if runs > 1:
        _log_stability_summary(passes)
    if not all(o.passed for outcomes in passes for o in outcomes):
        sys.exit(1)


USAGE_LINE = (
    "Usage: python run_golden_evals.py [--config <gecx-config.json>] "
    "preflight [--include-sample-demo] | "
    "sync <target> [--yes] [--replace-all] [--force-active-runs] [--include-sample-demo] | "
    "run [target] [FAKE|REAL] [--runs N] [--delay S] [--prefix P ...] "
    "[--app-version V] [--retry-failed] [--include-sample-demo] | cleanup-runs <target> [--yes]"
)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {value}")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Builds the CLI subcommand parser for run_golden_evals.py."""
    parser = argparse.ArgumentParser(
        add_help=False, prog="run_golden_evals.py", allow_abbrev=False
    )
    add_config_argument(parser)
    sub = parser.add_subparsers(dest="action")

    p_pre = sub.add_parser("preflight", add_help=False, allow_abbrev=False)
    p_pre.add_argument(
        "--include-sample-demo",
        dest="include_sample_demo",
        action="store_true",
        default=False,
    )

    for cmd in ("sync", "sync-evals"):
        p_sync = sub.add_parser(cmd, add_help=False, allow_abbrev=False)
        p_sync.add_argument("target")
        p_sync.add_argument(
            "-y", "--yes", dest="assume_yes", action="store_true", default=False
        )
        p_sync.add_argument(
            "--replace-all", dest="replace_all", action="store_true", default=False
        )
        p_sync.add_argument(
            "--force-active-runs",
            dest="force_active_runs",
            action="store_true",
            default=False,
        )
        p_sync.add_argument(
            "--include-sample-demo",
            dest="include_sample_demo",
            action="store_true",
            default=False,
        )

    for cmd in ("run", "run-evals"):
        p_run = sub.add_parser(cmd, add_help=False, allow_abbrev=False)
        p_run.add_argument("target", nargs="?", default=None)
        p_run.add_argument(
            "behaviour",
            nargs="?",
            type=str.upper,
            choices=TOOL_CALL_BEHAVIOURS,
            default=DEFAULT_TOOL_CALL_BEHAVIOUR,
        )
        p_run.add_argument("--runs", type=_positive_int, default=1)
        p_run.add_argument("--delay", type=_non_negative_int, default=0)
        p_run.add_argument(
            "--prefix", action="append", dest="prefixes", default=None
        )
        p_run.add_argument(
            "--app-version", dest="app_version", default=None
        )
        p_run.add_argument(
            "--retry-failed", dest="retry_failed", action="store_true", default=False
        )
        p_run.add_argument(
            "--include-sample-demo",
            dest="include_sample_demo",
            action="store_true",
            default=False,
        )

    p_cleanup = sub.add_parser("cleanup-runs", add_help=False, allow_abbrev=False)
    p_cleanup.add_argument("target")
    p_cleanup.add_argument(
        "-y", "--yes", dest="assume_yes", action="store_true", default=False
    )

    return parser


def main(argv: list[str] | None = None) -> None:
    raw_args = sys.argv[1:] if argv is None else argv
    wants_help = bool(raw_args and raw_args[0] == "help")
    if not raw_args or wants_help or any(a in ("-h", "--help") for a in raw_args):
        logger.info(USAGE_LINE)
        sys.exit(0 if raw_args else 1)

    args = build_parser().parse_args(raw_args)
    if not args.action:
        logger.info(USAGE_LINE)
        sys.exit(1)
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
    if args.action in ("sync", "sync-evals"):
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
        include_sample = bool(args.include_sample_demo)
        excluded = excluded_sample_demo_golden_names(
            ws.goldens_dir,
            app_dir=ws.app_dir,
            workspace_root=ws.root,
            include_sample_demo=include_sample,
        )
        prefixes = args.prefixes or active_golden_prefixes(
            ws, include_sample_demo=include_sample
        )
        extra = {"excluded_names": excluded} if excluded else {}
        run_live_evaluations(
            app_resource,
            prefixes,
            tool_call_behaviour=args.behaviour,
            runs=args.runs,
            delay_seconds=args.delay,
            retry_failed=bool(args.retry_failed),
            **extra,
            **_version_kw(args.app_version),
        )


if __name__ == "__main__":
    main()
