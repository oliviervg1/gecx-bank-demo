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

"""Synchronize canonical CXAS callbacks, controller helpers, help hosts, rewards catalogue, and persona snapshots.

Preserves standalone per-agent callback files and single-file Python controllers under
``cxas_app/Cloudbank/`` for 100% ``cxas pull`` / ``import_app`` compatibility while keeping
a single source of truth in ``cxas_shared/`` and ``shared/`` (including syncing
``shared/rewards_merchants.json`` into ``assist_rewards``, the Google Maps toolset fake,
and ``rewards_agent/instruction.txt`` example outputs).
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import re
import sys
import types
from pathlib import Path
from typing import Any

import cxas_scrapi.utils.callback_libs as callback_libs
import yaml

CLOUDBANK_DIR = Path(__file__).resolve().parent.parent
SHARED_DIR = CLOUDBANK_DIR / "shared"
SHARED_CALLBACKS_DIR = CLOUDBANK_DIR / "cxas_shared" / "callbacks"
CONTROLLER_COMMON_PATH = CLOUDBANK_DIR / "cxas_shared" / "controller_common.py"
POLYLINE_UTILS_PATH = CLOUDBANK_DIR / "cxas_shared" / "polyline_utils.py"
OFFICIAL_HELP_HOSTS_PATH = SHARED_DIR / "official_help_hosts.json"
REWARDS_MERCHANTS_PATH = SHARED_DIR / "rewards_merchants.json"
MAPS_STATIC_URL_PATH = CLOUDBANK_DIR / "proxy" / "src" / "proxy" / "maps_static_url.py"
BUNDLE_DIR = CLOUDBANK_DIR / "cxas_app" / "Cloudbank"
BUNDLE_AGENTS_DIR = BUNDLE_DIR / "agents"
BUNDLE_TOOLS_DIR = BUNDLE_DIR / "tools"
BUNDLE_TOOLSETS_DIR = BUNDLE_DIR / "toolsets"
MAPS_FAKE_CODE_PATH = (
    BUNDLE_TOOLSETS_DIR
    / "google_maps"
    / "tool_fake_config"
    / "code_block"
    / "python_code.py"
)
REWARDS_INSTRUCTION_PATH = BUNDLE_AGENTS_DIR / "rewards_agent" / "instruction.txt"
REWARDS_GOLDEN_PATH = CLOUDBANK_DIR / "evals" / "goldens" / "rewards_journeys.yaml"
PERSONAS_DIR = SHARED_DIR / "personas"
GOLDENS_DIR = CLOUDBANK_DIR / "evals" / "goldens"
SIMULATIONS_DIR = CLOUDBANK_DIR / "evals" / "simulations"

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

CALLBACK_TARGETS = (
    ("capture_utterance.py", "before_model_callbacks/capture_utterance/python_code.py"),
    ("release_line.py", "after_model_callbacks/release_line/python_code.py"),
)

COMMON_BEGIN = "# BEGIN SYNCED_CONTROLLER_COMMON"
COMMON_END = "# END SYNCED_CONTROLLER_COMMON"
POLYLINE_BEGIN = "# BEGIN SYNCED_POLYLINE_UTILS"
POLYLINE_END = "# END SYNCED_POLYLINE_UTILS"
HOSTS_BEGIN = "# BEGIN SYNCED_OFFICIAL_HELP_HOSTS"
HOSTS_END = "# END SYNCED_OFFICIAL_HELP_HOSTS"
REWARDS_BEGIN = "# BEGIN SYNCED_REWARDS_MERCHANTS"
REWARDS_END = "# END SYNCED_REWARDS_MERCHANTS"
_SYNC_EXAMPLE_CURRENT_DATE = "2026-12-21"
_REWARDS_EXAMPLE_SECTION_RE = re.compile(
    r"(EXAMPLE \d+:[^\n]*\nBegin example\n)(?P<body>.*?)(\nEnd example)",
    re.DOTALL,
)
_REWARDS_EXAMPLE_TURN_RE = re.compile(
    r"(```tool_code\nassist_rewards\((?P<args>[^\n]*)\)\n```\n```tool_outputs\n)"
    r"(?P<outputs>.*?)"
    r"(\n```\n\[model\]\n)(?P<spoken>.*?)(?=\n\[user\]|\Z)",
    re.DOTALL,
)


def _extract_marked_block(text: str, begin_marker: str, end_marker: str, source_label: str) -> str:
    """Extract inclusive marked region [begin_marker .. end_marker] from text."""
    start = text.find(begin_marker)
    if start == -1:
        raise RuntimeError(f"Missing {begin_marker!r} in {source_label}")
    end_pos = text.find(end_marker, start)
    if end_pos == -1:
        raise RuntimeError(f"Missing {end_marker!r} in {source_label}")
    end = end_pos + len(end_marker)
    return text[start:end]


def _replace_marked_block(
    text: str,
    begin_marker: str,
    end_marker: str,
    replacement_block: str,
    target_label: str,
) -> str:
    """Replace inclusive marked region [begin_marker .. end_marker] inside text."""
    start = text.find(begin_marker)
    if start == -1:
        raise RuntimeError(f"Missing {begin_marker!r} in {target_label}")
    end_pos = text.find(end_marker, start)
    if end_pos == -1:
        raise RuntimeError(f"Missing {end_marker!r} in {target_label}")
    end = end_pos + len(end_marker)
    return text[:start] + replacement_block + text[end:]


def _render_official_help_hosts_block() -> str:
    """Render deterministic Python constants from shared/official_help_hosts.json."""
    if not OFFICIAL_HELP_HOSTS_PATH.is_file():
        raise FileNotFoundError(f"Missing {OFFICIAL_HELP_HOSTS_PATH}")
    payload = json.loads(OFFICIAL_HELP_HOSTS_PATH.read_text(encoding="utf-8"))
    vendors: dict[str, list[str]] = payload["vendors"]
    path_prefixes: dict[str, list[str]] = payload.get("path_prefixes") or {}

    lines = [
        HOSTS_BEGIN,
        "_VENDOR_OFFICIAL_HOSTS: dict[str, tuple[str, ...]] = {",
    ]
    for vendor in sorted(vendors):
        hosts = tuple(str(h) for h in vendors[vendor])
        tuple_literal = (
            f"({json.dumps(hosts[0])},)"
            if len(hosts) == 1
            else "(" + ", ".join(json.dumps(h) for h in hosts) + ")"
        )
        lines.append(f"    {json.dumps(vendor)}: {tuple_literal},")
    lines.append("}")
    lines.append("_HOST_REQUIRED_PATH_PREFIXES: dict[str, tuple[str, ...]] = {")
    for host in sorted(path_prefixes):
        prefixes = tuple(str(p) for p in path_prefixes[host])
        tuple_literal = (
            f"({json.dumps(prefixes[0])},)"
            if len(prefixes) == 1
            else "(" + ", ".join(json.dumps(p) for p in prefixes) + ")"
        )
        lines.append(f"    {json.dumps(host)}: {tuple_literal},")
    lines.append("}")
    lines.append(HOSTS_END)
    return "\n".join(lines)


def _render_python_literal(value: Any, indent: int = 0) -> str:
    """Format JSON-compatible data deterministically as readable Python literals."""
    pad = " " * indent
    inner_pad = " " * (indent + 4)
    if isinstance(value, bool):
        return "True" if value else "False"
    if value is None:
        return "None"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, tuple):
        if not value:
            return "()"
        items = [f"{inner_pad}{_render_python_literal(item, indent + 4)}," for item in value]
        return "(\n" + "\n".join(items) + f"\n{pad})"
    if isinstance(value, list):
        if not value:
            return "[]"
        if all(isinstance(item, (str, int, float, bool)) for item in value):
            inline = ", ".join(_render_python_literal(item, 0) for item in value)
            if len(inline) <= 72:
                return f"[{inline}]"
        items = [f"{inner_pad}{_render_python_literal(item, indent + 4)}," for item in value]
        return "[\n" + "\n".join(items) + f"\n{pad}]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        items = [
            f"{inner_pad}{json.dumps(str(k), ensure_ascii=False)}: {_render_python_literal(v, indent + 4)},"
            for k, v in value.items()
        ]
        return "{\n" + "\n".join(items) + f"\n{pad}" + "}"
    raise TypeError(f"Unsupported literal type: {type(value)!r}")


def _render_rewards_merchants_block() -> str:
    """Render deterministic Python literals from shared/rewards_merchants.json."""
    if not REWARDS_MERCHANTS_PATH.is_file():
        raise FileNotFoundError(f"Missing {REWARDS_MERCHANTS_PATH}")
    payload = json.loads(REWARDS_MERCHANTS_PATH.read_text(encoding="utf-8"))
    catalog_mode = str(payload["catalog_mode"])
    cities: dict[str, dict[str, Any]] = payload["cities"]
    merchants: tuple[dict[str, Any], ...] = tuple(payload["merchants"])

    return "\n".join(
        [
            REWARDS_BEGIN,
            f"_REWARDS_CATALOG_MODE: str = {json.dumps(catalog_mode, ensure_ascii=False)}",
            f"_REWARDS_CITIES: dict[str, dict[str, Any]] = {_render_python_literal(cities, 0)}",
            f"_REWARDS_MERCHANTS: tuple[dict[str, Any], ...] = {_render_python_literal(merchants, 0)}",
            REWARDS_END,
        ]
    )


def _parse_assist_rewards_kwargs(raw_args: str) -> dict[str, Any]:
    """Safely parse literal keyword arguments from an assist_rewards(...) example call."""
    expr = ast.parse(f"f({raw_args})", mode="eval").body
    if not isinstance(expr, ast.Call) or expr.args:
        raise RuntimeError(f"Unsupported assist_rewards example call: {raw_args!r}")
    kwargs: dict[str, Any] = {}
    for kw in expr.keywords:
        if kw.arg is None:
            raise RuntimeError(f"Unsupported **kwargs in assist_rewards example: {raw_args!r}")
        kwargs[kw.arg] = ast.literal_eval(kw.value)
    return kwargs


def _build_in_memory_rewards_runner(
    rewards_ctrl_src: str,
    maps_fake_src: str,
    persona_snapshot: dict[str, Any],
    *,
    persona_id: str = "chloe",
    demo_date: str = "2026-11-24",
    time_of_day: str = "afternoon",
    current_date: str = _SYNC_EXAMPLE_CURRENT_DATE,
) -> tuple[Any, dict[str, Any]]:
    """Compile in-memory assist_rewards and google_maps fake for deterministic sync."""
    fake_ns: dict[str, Any] = {
        "CallbackContext": callback_libs.CallbackContext,
        "Tool": callback_libs.Tool,
    }
    exec(compile(maps_fake_src, str(MAPS_FAKE_CODE_PATH), "exec"), fake_ns)
    fake_fn = fake_ns["fake_tool_call"]

    def _call_fake(op_name: str, inp: dict[str, Any]) -> dict[str, Any] | None:
        tool_meta = callback_libs.Tool(name=f"google_maps_{op_name}", description="Maps MCP")
        return fake_fn(tool_meta, inp, callback_libs.CallbackContext())

    tools_ns = types.SimpleNamespace(
        google_maps_search_places=lambda inp: _call_fake("search_places", inp),
        google_maps_compute_routes=lambda inp: _call_fake("compute_routes", inp),
        google_maps_lookup_weather=lambda inp: _call_fake("lookup_weather", inp),
    )
    async_tools_ns = types.SimpleNamespace(
        google_maps_search_places=lambda inp: (lambda: _call_fake("search_places", inp)),
        google_maps_compute_routes=lambda inp: (lambda: _call_fake("compute_routes", inp)),
        google_maps_lookup_weather=lambda inp: (lambda: _call_fake("lookup_weather", inp)),
    )

    state: dict[str, Any] = {
        "persona_id": persona_id,
        "first_name": str(persona_snapshot["user"]["first_name"]),
        "demo_date": demo_date,
        "time_of_day": time_of_day,
        "current_date": current_date,
        "customer_snapshot": json.loads(json.dumps(persona_snapshot)),
    }
    tool_ctx = callback_libs.ToolContext()
    tool_ctx.state = state
    ctrl_ns: dict[str, Any] = {
        "__name__": "cxas_tool_assist_rewards_sync",
        "context": tool_ctx,
        "tools": tools_ns,
        "async_tools": async_tools_ns,
    }
    exec(compile(rewards_ctrl_src, "assist_rewards/python_code.py", "exec"), ctrl_ns)
    return ctrl_ns["assist_rewards"], state


def _sync_rewards_instruction_examples(
    raw_instruction: str,
    rewards_ctrl_src: str,
    maps_fake_src: str,
    personas: dict[str, dict[str, Any]],
) -> str:
    """Replay every EXAMPLE block statefully with independent structural delimiter validation."""
    chloe_snap = personas["chloe"]
    examples_start = raw_instruction.find("<examples>")
    examples_end = raw_instruction.find("</examples>")
    if examples_start == -1 or examples_end == -1 or examples_end <= examples_start:
        raise RuntimeError(
            f"Missing <examples>...</examples> block in {REWARDS_INSTRUCTION_PATH}"
        )
    examples_region = raw_instruction[examples_start:examples_end]
    header_count = len(re.findall(r"(?m)^EXAMPLE \d+:", examples_region))
    begin_count = len(re.findall(r"(?m)^Begin example\s*$", examples_region))
    end_count = len(re.findall(r"(?m)^End example\s*$", examples_region))
    if header_count < 1 or not (header_count == begin_count == end_count):
        raise RuntimeError(
            f"Unbalanced EXAMPLE delimiters in {REWARDS_INSTRUCTION_PATH}: "
            f"headers={header_count}, begins={begin_count}, ends={end_count}"
        )

    total_examples = 0

    def _replace_section(sec_match: re.Match[str]) -> str:
        nonlocal total_examples
        total_examples += 1
        body = sec_match.group("body")
        if (
            re.search(r"(?m)^EXAMPLE \d+:", body)
            or re.search(r"(?m)^Begin example\s*$", body)
            or re.search(r"(?m)^End example\s*$", body)
        ):
            raise RuntimeError(
                f"Crossed or nested EXAMPLE delimiter detected inside example {total_examples} "
                f"of {REWARDS_INSTRUCTION_PATH}"
            )
        user_turns = len(re.findall(r"(?m)^\[user\]\s*$", body))
        tool_code_blocks = len(re.findall(r"(?m)^```tool_code\s*$", body))
        tool_output_blocks = len(re.findall(r"(?m)^```tool_outputs\s*$", body))
        if user_turns < 1 or not (user_turns == tool_code_blocks == tool_output_blocks):
            raise RuntimeError(
                f"Turn structure mismatch in example {total_examples} of {REWARDS_INSTRUCTION_PATH}: "
                f"users={user_turns}, tool_code={tool_code_blocks}, tool_outputs={tool_output_blocks}"
            )
        runner, _ = _build_in_memory_rewards_runner(
            rewards_ctrl_src, maps_fake_src, chloe_snap
        )

        def _replace_turn(turn_match: re.Match[str]) -> str:
            kwargs = _parse_assist_rewards_kwargs(turn_match.group("args"))
            out = runner(**kwargs)
            json_line = json.dumps(out, ensure_ascii=False)
            spoken_line = f"<warm> {out['agent_action']}"
            return (
                f"{turn_match.group(1)}{json_line}{turn_match.group(4)}{spoken_line}"
            )

        updated_body, replaced_turns = _REWARDS_EXAMPLE_TURN_RE.subn(
            _replace_turn, body
        )
        if replaced_turns != user_turns:
            raise RuntimeError(
                f"Turn-count mismatch in example {total_examples} of {REWARDS_INSTRUCTION_PATH}: "
                f"replaced {replaced_turns}, expected {user_turns}"
            )
        return f"{sec_match.group(1)}{updated_body}{sec_match.group(3)}"

    updated_region, section_count = _REWARDS_EXAMPLE_SECTION_RE.subn(
        _replace_section, examples_region
    )
    if section_count != header_count:
        raise RuntimeError(
            f"Example section count mismatch in {REWARDS_INSTRUCTION_PATH}: "
            f"matched {section_count}, expected {header_count}"
        )
    return (
        raw_instruction[:examples_start]
        + updated_region
        + raw_instruction[examples_end:]
    )


_DIAG_CONTEXT_RE = re.compile(r"\s*\[Diagnosis context:.*\]\s*$", re.DOTALL)
_STANDARD_COMMON_SESSION_KEYS = frozenset(
    {"persona_id", "first_name", "demo_date", "time_of_day", "customer_snapshot"}
)


def _find_yaml_mapping_value(node: yaml.MappingNode, key: str) -> yaml.Node | None:
    """Return the child node for an exact scalar key in a PyYAML MappingNode."""
    for key_node, val_node in node.value:
        if isinstance(key_node, yaml.ScalarNode) and key_node.value == key:
            return val_node
    return None


def _select_turn_agent_scalar_node(
    turn_node: yaml.Node,
    conv_idx: int,
    turn_idx: int,
    raw_text: str,
) -> tuple[yaml.ScalarNode, int | None]:
    """Locate the exact spoken reply ScalarNode for a turn's ``agent`` field."""
    if not isinstance(turn_node, yaml.MappingNode):
        raise RuntimeError(
            f"Unsupported turn node in conversation {conv_idx + 1}, turn {turn_idx + 1}"
        )
    agent_node = _find_yaml_mapping_value(turn_node, "agent")
    if agent_node is None:
        raise RuntimeError(
            f"Missing agent field in conversation {conv_idx + 1}, turn {turn_idx + 1}"
        )
    if isinstance(agent_node, yaml.ScalarNode):
        target_node = agent_node
        seq_idx: int | None = None
    elif isinstance(agent_node, yaml.SequenceNode):
        spoken_entries = [
            (idx, item)
            for idx, item in enumerate(agent_node.value)
            if not (isinstance(item, yaml.ScalarNode) and item.value == "# silent")
        ]
        if len(spoken_entries) != 1 or not isinstance(spoken_entries[0][1], yaml.ScalarNode):
            raise RuntimeError(
                f"Unsupported multi-segment agent layout in conversation {conv_idx + 1}, "
                f"turn {turn_idx + 1}: expected exactly one spoken scalar reply"
            )
        seq_idx, target_node = spoken_entries[0]
    else:
        raise RuntimeError(
            f"Unsupported agent YAML node type {type(agent_node).__name__} in "
            f"conversation {conv_idx + 1}, turn {turn_idx + 1}"
        )

    if target_node.style in ("|", ">"):
        raise RuntimeError(
            f"Unsupported block-scalar agent style {target_node.style!r} in "
            f"conversation {conv_idx + 1}, turn {turn_idx + 1}; use a quoted YAML string"
        )
    start = target_node.start_mark.index
    end = target_node.end_mark.index
    if target_node.style is None and "\n" in raw_text[start:end]:
        raise RuntimeError(
            f"Unsupported multiline plain agent scalar in conversation {conv_idx + 1}, "
            f"turn {turn_idx + 1}; use a quoted YAML string"
        )
    return target_node, seq_idx


def _sync_rewards_golden_yaml(
    raw_text: str,
    rewards_ctrl_src: str,
    maps_fake_src: str,
    personas: dict[str, dict[str, Any]],
) -> str:
    """Replay assist_rewards turns in rewards_journeys.yaml and sync expected agent strings."""
    for event in yaml.parse(raw_text):
        if isinstance(event, yaml.AliasEvent):
            raise RuntimeError(
                "Unsupported YAML alias in rewards golden file; expand aliases explicitly"
            )
        if isinstance(event, yaml.NodeEvent) and event.anchor is not None:
            raise RuntimeError(
                "Unsupported YAML anchor in rewards golden file; remove anchors before sync"
            )

    loaded = yaml.safe_load(raw_text)
    root_node = yaml.compose(raw_text)
    if not isinstance(root_node, yaml.MappingNode):
        raise RuntimeError("Rewards golden YAML root must be a mapping")
    convs_node = _find_yaml_mapping_value(root_node, "conversations")
    if not isinstance(convs_node, yaml.SequenceNode):
        raise RuntimeError("Rewards golden YAML must contain a conversations sequence")

    common = loaded["common_session_parameters"]
    pid = str(common["persona_id"])
    persona_snap = personas[pid]
    conversations = loaded.get("conversations") or []
    if len(convs_node.value) != len(conversations):
        raise RuntimeError("Conversations AST length mismatch during rewards golden sync")

    span_edits: list[tuple[int, int, str]] = []
    expected_loaded = copy.deepcopy(loaded)
    seen_node_ids: set[int] = set()

    for conv_idx, (conv, conv_node) in enumerate(
        zip(conversations, convs_node.value, strict=True)
    ):
        if not isinstance(conv_node, yaml.MappingNode):
            raise RuntimeError(f"Conversation {conv_idx + 1} must be a YAML mapping")
        turns_node = _find_yaml_mapping_value(conv_node, "turns")
        turns = conv.get("turns") or []
        if not isinstance(turns_node, yaml.SequenceNode) or len(turns_node.value) != len(turns):
            raise RuntimeError(f"Conversation {conv_idx + 1} turns AST mismatch")

        runner, state = _build_in_memory_rewards_runner(
            rewards_ctrl_src,
            maps_fake_src,
            persona_snap,
            persona_id=pid,
            demo_date=str(common.get("demo_date") or "2026-11-24"),
            time_of_day=str(common.get("time_of_day") or "afternoon"),
        )
        for k, v in common.items():
            if k not in _STANDARD_COMMON_SESSION_KEYS:
                state[k] = json.loads(json.dumps(v))
        conv_sp = conv.get("session_parameters") or {}
        for k, v in conv_sp.items():
            state[k] = json.loads(json.dumps(v))

        for turn_idx, (turn, turn_node) in enumerate(
            zip(turns, turns_node.value, strict=True)
        ):
            for k, v in (turn.get("variables") or {}).items():
                state[k] = json.loads(json.dumps(v))
            last_rewards_reply: str | None = None
            for tc in turn.get("tool_calls") or []:
                action = tc.get("action")
                if action != "assist_rewards":
                    continue
                call_kwargs = {
                    k: ("" if isinstance(v, dict) and "$matchType" in v else v)
                    for k, v in (tc.get("args") or {}).items()
                }
                if call_kwargs.get("switch_intent"):
                    continue
                out = runner(**call_kwargs)
                last_rewards_reply = _DIAG_CONTEXT_RE.sub("", out["agent_action"]).strip()
            if last_rewards_reply is None:
                continue

            target_node, seq_idx = _select_turn_agent_scalar_node(
                turn_node, conv_idx, turn_idx, raw_text
            )
            if id(target_node) in seen_node_ids:
                raise RuntimeError("Duplicate YAML node reference detected during sync")
            seen_node_ids.add(id(target_node))
            span_edits.append(
                (
                    target_node.start_mark.index,
                    target_node.end_mark.index,
                    json.dumps(last_rewards_reply, ensure_ascii=False),
                )
            )
            exp_turn = expected_loaded["conversations"][conv_idx]["turns"][turn_idx]
            if seq_idx is None:
                exp_turn["agent"] = last_rewards_reply
            else:
                exp_turn["agent"][seq_idx] = last_rewards_reply

    if not span_edits:
        return raw_text

    ordered_edits = sorted(span_edits, key=lambda item: item[0], reverse=True)
    prev_start: int | None = None
    for start, end, _ in ordered_edits:
        if start < 0 or end < start or (prev_start is not None and end > prev_start):
            raise RuntimeError("Overlapping or invalid YAML source spans during sync")
        prev_start = start

    updated = raw_text
    for start, end, replacement in ordered_edits:
        updated = updated[:start] + replacement + updated[end:]

    verified = yaml.safe_load(updated)
    if verified != expected_loaded:
        raise RuntimeError(
            "Post-sync YAML verification failed: edits modified fields outside intended turn agent replies"
        )
    return updated


def _yaml_scalar(value: Any) -> str:
    """Format a JSON scalar as an unambiguous YAML scalar literal."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"Unsupported scalar type: {type(value)!r}")


def _render_yaml_mapping(mapping: dict[str, Any], indent: int) -> list[str]:
    """Render nested snapshot dicts and lists in deterministic readable YAML."""
    pad = " " * indent
    lines: list[str] = []
    for key, val in mapping.items():
        if key == "transactions" and isinstance(val, list):
            lines.append(f"{pad}transactions:")
            tx_pad = " " * (indent + 2)
            for tx in val:
                pairs = ", ".join(f"{k}: {_yaml_scalar(v)}" for k, v in tx.items())
                lines.append(f"{tx_pad}- {{ {pairs} }}")
        elif isinstance(val, dict):
            lines.append(f"{pad}{key}:")
            lines.extend(_render_yaml_mapping(val, indent + 2))
        elif isinstance(val, list):
            lines.append(f"{pad}{key}:")
            item_pad = " " * (indent + 2)
            for item in val:
                if isinstance(item, dict):
                    first = True
                    for ik, iv in item.items():
                        prefix = f"{item_pad}- " if first else f"{item_pad}  "
                        lines.append(f"{prefix}{ik}: {_yaml_scalar(iv)}")
                        first = False
                else:
                    lines.append(f"{item_pad}- {_yaml_scalar(item)}")
        else:
            lines.append(f"{pad}{key}: {_yaml_scalar(val)}")
    return lines


def _render_session_parameters_block(
    header_key: str,
    base_indent: int,
    existing_params: dict[str, Any],
    personas: dict[str, dict[str, Any]],
) -> list[str]:
    """Build deterministic YAML lines for common_session_parameters or session_parameters."""
    persona_id = str(existing_params["persona_id"])
    if persona_id not in personas:
        raise KeyError(f"Unknown persona_id {persona_id!r}")
    snapshot = personas[persona_id]
    first_name = str(snapshot["user"]["first_name"])
    demo_date = str(existing_params.get("demo_date") or "2026-11-24")
    time_of_day = str(existing_params.get("time_of_day") or "afternoon")

    pad = " " * base_indent
    child_pad = " " * (base_indent + 2)
    lines = [
        f"{pad}{header_key}:",
        f"{child_pad}persona_id: {_yaml_scalar(persona_id)}",
        f"{child_pad}first_name: {_yaml_scalar(first_name)}",
        f"{child_pad}demo_date: {_yaml_scalar(demo_date)}",
        f"{child_pad}time_of_day: {_yaml_scalar(time_of_day)}",
        f"{child_pad}customer_snapshot:",
    ]
    lines.extend(_render_yaml_mapping(snapshot, base_indent + 4))
    for extra_key in sorted(
        k for k in existing_params if k not in _STANDARD_COMMON_SESSION_KEYS
    ):
        extra_val = existing_params[extra_key]
        if isinstance(extra_val, dict):
            if not extra_val:
                lines.append(f"{child_pad}{extra_key}: {{}}")
            else:
                lines.append(f"{child_pad}{extra_key}:")
                lines.extend(_render_yaml_mapping(extra_val, base_indent + 4))
        elif isinstance(extra_val, list):
            lines.extend(_render_yaml_mapping({extra_key: extra_val}, base_indent + 2))
        else:
            lines.append(f"{child_pad}{extra_key}: {_yaml_scalar(extra_val)}")
    return lines


def _rewrite_yaml_session_blocks(
    raw_text: str,
    header_key: str,
    personas: dict[str, dict[str, Any]],
) -> str:
    """Replace every header_key block in raw_text while keeping conversations/steps verbatim."""
    loaded = yaml.safe_load(raw_text)
    if header_key == "common_session_parameters":
        param_blocks = [loaded["common_session_parameters"]]
    else:
        param_blocks = [entry["session_parameters"] for entry in loaded["evals"]]

    src_lines = raw_text.splitlines()
    out_lines: list[str] = []
    block_idx = 0
    idx = 0
    total = len(src_lines)

    while idx < total:
        line = src_lines[idx]
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if stripped == f"{header_key}:":
            if block_idx >= len(param_blocks):
                raise RuntimeError(f"Unexpected extra {header_key} block at line {idx + 1}")
            replacement = _render_session_parameters_block(
                header_key, indent, param_blocks[block_idx], personas
            )
            out_lines.extend(replacement)
            block_idx += 1
            idx += 1
            trailing_blanks = 0
            while idx < total:
                cand = src_lines[idx]
                if not cand.strip():
                    trailing_blanks += 1
                    idx += 1
                    continue
                cand_indent = len(cand) - len(cand.lstrip(" "))
                if cand_indent <= indent:
                    break
                idx += 1
            if trailing_blanks > 0:
                out_lines.extend([""] * trailing_blanks)
            continue
        out_lines.append(line)
        idx += 1

    if block_idx != len(param_blocks):
        raise RuntimeError(
            f"Expected {len(param_blocks)} {header_key} block(s), found {block_idx}"
        )

    rendered = "\n".join(out_lines) + "\n"
    verified = yaml.safe_load(rendered)
    if header_key == "common_session_parameters":
        cp = verified["common_session_parameters"]
        pid = cp["persona_id"]
        if (
            cp["customer_snapshot"] != personas[pid]
            or cp["first_name"] != personas[pid]["user"]["first_name"]
        ):
            raise RuntimeError(f"Post-render YAML verification failed for persona {pid!r}")
    else:
        for item in verified["evals"]:
            sp = item["session_parameters"]
            pid = sp["persona_id"]
            if (
                sp["customer_snapshot"] != personas[pid]
                or sp["first_name"] != personas[pid]["user"]["first_name"]
            ):
                raise RuntimeError(
                    f"Post-render YAML verification failed for simulation {item['name']!r}"
                )
    return rendered


def load_personas() -> dict[str, dict[str, Any]]:
    """Load all canonical persona JSON snapshots from cloudbank/shared/personas/."""
    personas: dict[str, dict[str, Any]] = {}
    for path in sorted(PERSONAS_DIR.glob("*.json")):
        personas[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    if not personas:
        raise FileNotFoundError(f"No persona fixtures found in {PERSONAS_DIR}")
    return personas


def sync_all(write: bool) -> list[str]:
    """Compare or write all synced callbacks, controllers, and eval YAMLs, returning drifted paths."""
    drifted: list[str] = []

    for src_name, rel_dest in CALLBACK_TARGETS:
        src_path = SHARED_CALLBACKS_DIR / src_name
        if not src_path.is_file():
            raise FileNotFoundError(f"Missing canonical callback source: {src_path}")
        canonical_text = src_path.read_text(encoding="utf-8")
        for agent in AGENT_NAMES:
            dest_path = BUNDLE_AGENTS_DIR / agent / rel_dest
            current_text = dest_path.read_text(encoding="utf-8") if dest_path.is_file() else ""
            if current_text != canonical_text:
                drifted.append(str(dest_path.relative_to(CLOUDBANK_DIR)))
                if write:
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    dest_path.write_text(canonical_text, encoding="utf-8")

    if not CONTROLLER_COMMON_PATH.is_file():
        raise FileNotFoundError(f"Missing canonical controller common: {CONTROLLER_COMMON_PATH}")
    common_block = _extract_marked_block(
        CONTROLLER_COMMON_PATH.read_text(encoding="utf-8"),
        COMMON_BEGIN,
        COMMON_END,
        str(CONTROLLER_COMMON_PATH),
    )
    if not POLYLINE_UTILS_PATH.is_file():
        raise FileNotFoundError(f"Missing canonical polyline utils: {POLYLINE_UTILS_PATH}")
    polyline_block = _extract_marked_block(
        POLYLINE_UTILS_PATH.read_text(encoding="utf-8"),
        POLYLINE_BEGIN,
        POLYLINE_END,
        str(POLYLINE_UTILS_PATH),
    )
    hosts_block = _render_official_help_hosts_block()
    rewards_block = _render_rewards_merchants_block()

    rewards_ctrl_src = ""
    for ctrl_name in CONTROLLER_NAMES:
        ctrl_path = BUNDLE_TOOLS_DIR / ctrl_name / "python_function" / "python_code.py"
        if not ctrl_path.is_file():
            raise FileNotFoundError(f"Missing controller file: {ctrl_path}")
        original_ctrl = ctrl_path.read_text(encoding="utf-8")
        updated_ctrl = _replace_marked_block(
            original_ctrl,
            COMMON_BEGIN,
            COMMON_END,
            common_block,
            str(ctrl_path),
        )
        if ctrl_name == "assist_everyday_banking":
            updated_ctrl = _replace_marked_block(
                updated_ctrl,
                HOSTS_BEGIN,
                HOSTS_END,
                hosts_block,
                str(ctrl_path),
            )
        if ctrl_name == "assist_rewards":
            updated_ctrl = _replace_marked_block(
                updated_ctrl,
                REWARDS_BEGIN,
                REWARDS_END,
                rewards_block,
                str(ctrl_path),
            )
            updated_ctrl = _replace_marked_block(
                updated_ctrl,
                POLYLINE_BEGIN,
                POLYLINE_END,
                polyline_block,
                str(ctrl_path),
            )
            rewards_ctrl_src = updated_ctrl
        if updated_ctrl != original_ctrl:
            drifted.append(str(ctrl_path.relative_to(CLOUDBANK_DIR)))
            if write:
                ctrl_path.write_text(updated_ctrl, encoding="utf-8")

    if not MAPS_STATIC_URL_PATH.is_file():
        raise FileNotFoundError(f"Missing Maps Static URL builder: {MAPS_STATIC_URL_PATH}")
    original_static = MAPS_STATIC_URL_PATH.read_text(encoding="utf-8")
    updated_static = _replace_marked_block(
        original_static,
        POLYLINE_BEGIN,
        POLYLINE_END,
        polyline_block,
        str(MAPS_STATIC_URL_PATH),
    )
    if updated_static != original_static:
        drifted.append(str(MAPS_STATIC_URL_PATH.relative_to(CLOUDBANK_DIR)))
        if write:
            MAPS_STATIC_URL_PATH.write_text(updated_static, encoding="utf-8")

    if not MAPS_FAKE_CODE_PATH.is_file():
        raise FileNotFoundError(f"Missing Maps fake code: {MAPS_FAKE_CODE_PATH}")
    original_fake = MAPS_FAKE_CODE_PATH.read_text(encoding="utf-8")
    updated_fake = _replace_marked_block(
        original_fake,
        REWARDS_BEGIN,
        REWARDS_END,
        rewards_block,
        str(MAPS_FAKE_CODE_PATH),
    )
    if updated_fake != original_fake:
        drifted.append(str(MAPS_FAKE_CODE_PATH.relative_to(CLOUDBANK_DIR)))
        if write:
            MAPS_FAKE_CODE_PATH.write_text(updated_fake, encoding="utf-8")

    personas = load_personas()

    if not REWARDS_INSTRUCTION_PATH.is_file():
        raise FileNotFoundError(f"Missing rewards instruction: {REWARDS_INSTRUCTION_PATH}")
    original_rew_inst = REWARDS_INSTRUCTION_PATH.read_text(encoding="utf-8")
    expected_rew_inst = _sync_rewards_instruction_examples(
        original_rew_inst,
        rewards_ctrl_src,
        updated_fake,
        personas,
    )
    if expected_rew_inst != original_rew_inst:
        drifted.append(str(REWARDS_INSTRUCTION_PATH.relative_to(CLOUDBANK_DIR)))
        if write:
            REWARDS_INSTRUCTION_PATH.write_text(expected_rew_inst, encoding="utf-8")

    for golden_path in sorted(GOLDENS_DIR.glob("*.yaml")):
        original = golden_path.read_text(encoding="utf-8")
        expected = _rewrite_yaml_session_blocks(
            original, "common_session_parameters", personas
        )
        if golden_path == REWARDS_GOLDEN_PATH:
            expected = _sync_rewards_golden_yaml(
                expected, rewards_ctrl_src, updated_fake, personas
            )
        if original != expected:
            drifted.append(str(golden_path.relative_to(CLOUDBANK_DIR)))
            if write:
                golden_path.write_text(expected, encoding="utf-8")

    for sim_path in sorted(SIMULATIONS_DIR.glob("*.yaml")):
        original = sim_path.read_text(encoding="utf-8")
        expected = _rewrite_yaml_session_blocks(
            original, "session_parameters", personas
        )
        if original != expected:
            drifted.append(str(sim_path.relative_to(CLOUDBANK_DIR)))
            if write:
                sim_path.write_text(expected, encoding="utf-8")

    return drifted


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for sync_shared.py."""
    parser = argparse.ArgumentParser(
        prog="sync_shared.py",
        description="Synchronize canonical callbacks, controller helpers, and persona fixtures into the CXAS bundle and evals.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify all callbacks, controller blocks, and eval YAML snapshots match canonical sources.",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Write canonical callbacks, controller blocks, and persona snapshots into bundle and eval files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run sync_shared CLI and return process exit status."""
    args = build_parser().parse_args(argv)
    drifted = sync_all(write=args.write)
    if args.check:
        if drifted:
            for rel in drifted:
                print(f"drift: {rel}", file=sys.stderr)
            print(
                f"{len(drifted)} file(s) out of sync. Run: uv run --locked python scripts/sync_shared.py --write",
                file=sys.stderr,
            )
            return 1
        num_callbacks = len(CALLBACK_TARGETS) * len(AGENT_NAMES)
        num_controllers = len(CONTROLLER_NAMES)
        num_evals = len(list(GOLDENS_DIR.glob("*.yaml"))) + len(
            list(SIMULATIONS_DIR.glob("*.yaml"))
        )
        print(
            f"All {num_callbacks} agent callbacks, {num_controllers} controller shared blocks, "
            f"Google Maps fake + rewards examples, and {num_evals} evaluation files are in sync."
        )
        return 0

    if drifted:
        for rel in drifted:
            print(f"updated: {rel}")
        print(f"Synchronized {len(drifted)} file(s).")
    else:
        print("Already up to date (0 files modified).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
