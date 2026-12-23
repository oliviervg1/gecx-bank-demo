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

"""Synchronize canonical CXAS callbacks, controller helpers, rewards modules, and persona snapshots.

Preserves standalone per-agent callback files and single-file Python controllers under
``cxas_app/Cloudbank/`` for 100% ``cxas pull`` / ``import_app`` compatibility while keeping
a single source of truth in ``cxas_shared/`` and ``shared/``.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any

import yaml

CLOUDBANK_DIR = Path(__file__).resolve().parent.parent
SHARED_DIR = CLOUDBANK_DIR / "shared"
SHARED_CALLBACKS_DIR = CLOUDBANK_DIR / "cxas_shared" / "callbacks"
SHARED_PROMPTS_DIR = CLOUDBANK_DIR / "cxas_shared" / "prompts"
SHARED_REWARDS_DIR = CLOUDBANK_DIR / "cxas_shared" / "rewards"
CONTROLLER_COMMON_PATH = CLOUDBANK_DIR / "cxas_shared" / "controller_common.py"
OFFICIAL_HELP_HOSTS_PATH = SHARED_DIR / "official_help_hosts.json"
REWARDS_MERCHANTS_PATH = SHARED_DIR / "rewards_merchants.json"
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
REWARDS_SAMPLE_EXAMPLES_PATH = SHARED_PROMPTS_DIR / "rewards_sample_demo_examples.txt"
REWARDS_PILOT_EXAMPLES_PATH = SHARED_PROMPTS_DIR / "rewards_pilot_examples.txt"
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
    ("before_model_guard.py", "before_model_callbacks/before_model_guard/python_code.py"),
    ("after_model_guard.py", "after_model_callbacks/after_model_guard/python_code.py"),
)

REWARDS_SOURCE_MODULES = (
    "entrypoint.py",
    "geo_and_urls.py",
    "mcp_client.py",
    "hours_and_verification.py",
    "origin_and_catalog.py",
    "itinerary_planner.py",
    "speech_rendering.py",
    "handlers.py",
)

# Update this stdlib import header if a new runtime import is added to
# cxas_shared/rewards/*.py or cxas_shared/controller_common.py.
_REWARDS_IMPORTS = """\
import json
import logging
import math
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo"""

COMMON_BEGIN = "# BEGIN SYNCED_CONTROLLER_COMMON"
COMMON_END = "# END SYNCED_CONTROLLER_COMMON"
HOSTS_BEGIN = "# BEGIN SYNCED_OFFICIAL_HELP_HOSTS"
HOSTS_END = "# END SYNCED_OFFICIAL_HELP_HOSTS"
REWARDS_BEGIN = "# BEGIN SYNCED_REWARDS_MERCHANTS"
REWARDS_END = "# END SYNCED_REWARDS_MERCHANTS"

_STANDARD_COMMON_SESSION_KEYS = frozenset(
    {"persona_id", "first_name", "demo_date", "time_of_day", "customer_snapshot"}
)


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


def _collect_runtime_imports(tree: ast.Module, source_label: str) -> set[tuple[str, str]]:
    """Collect top-level non-internal runtime imports as (module, symbol) pairs."""
    imports: set[tuple[str, str]] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    raise RuntimeError(f"Unsupported aliased import in {source_label}: {alias.name}")
                imports.add((alias.name, ""))
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module:
                raise RuntimeError(f"Unsupported relative import in {source_label}")
            if node.module == "__future__":
                raise RuntimeError(
                    f"Disallowed __future__ import in CXAS sandbox source {source_label}"
                )
            if node.module.startswith(("cxas_shared", "proxy")):
                continue
            for alias in node.names:
                if alias.asname:
                    raise RuntimeError(f"Unsupported aliased import in {source_label}: {alias.name}")
                imports.add((node.module, alias.name))
    return imports


def _strip_module_header(
    source_text: str, source_label: str
) -> tuple[str, set[tuple[str, str]]]:
    """Strip module docstring, top-level imports, and TYPE_CHECKING blocks from source_text."""
    tree = ast.parse(source_text, filename=source_label)
    runtime_imports = _collect_runtime_imports(tree, source_label)
    skip_lines: set[int] = set()
    for idx, node in enumerate(tree.body):
        is_docstring = (
            idx == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )
        is_type_checking = (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        )
        if is_docstring or is_type_checking or isinstance(node, (ast.Import, ast.ImportFrom)):
            skip_lines.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    lines = source_text.splitlines()
    body = "\n".join(
        line for line_no, line in enumerate(lines, start=1) if line_no not in skip_lines
    ).strip()
    return body, runtime_imports


def render_controller_common_block(
    source_text: str,
) -> tuple[str, set[tuple[str, str]]]:
    """Render the stripped controller_common.py helper body inside sync markers and return its runtime imports."""
    body, runtime_imports = _strip_module_header(source_text, str(CONTROLLER_COMMON_PATH))
    return "\n".join([COMMON_BEGIN, body, COMMON_END]), runtime_imports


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


def _load_rewards_merchants_payload() -> dict[str, Any]:
    """Load shared/rewards_merchants.json payload."""
    if not REWARDS_MERCHANTS_PATH.is_file():
        raise FileNotFoundError(f"Missing {REWARDS_MERCHANTS_PATH}")
    return json.loads(REWARDS_MERCHANTS_PATH.read_text(encoding="utf-8"))


def _render_rewards_merchants_block(payload: dict[str, Any]) -> str:
    """Render deterministic Python literals from shared/rewards_merchants.json."""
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


def assemble_assist_rewards(
    common_block: str,
    rewards_block: str,
    common_imports: set[tuple[str, str]] | None = None,
) -> str:
    """Assemble standalone assist_rewards controller from cxas_shared/rewards/*.py + shared blocks."""
    module_bodies: dict[str, str] = {}
    used_imports: set[tuple[str, str]] = set(common_imports or ())
    for filename in REWARDS_SOURCE_MODULES:
        mod_path = SHARED_REWARDS_DIR / filename
        if not mod_path.is_file():
            raise FileNotFoundError(f"Missing rewards source module: {mod_path}")
        body, mod_imports = _strip_module_header(
            mod_path.read_text(encoding="utf-8"), str(mod_path)
        )
        module_bodies[filename] = body
        used_imports.update(mod_imports)

    declared_imports = _collect_runtime_imports(
        ast.parse(_REWARDS_IMPORTS, filename="_REWARDS_IMPORTS"), "_REWARDS_IMPORTS"
    )
    missing_imports = sorted(used_imports - declared_imports)
    if missing_imports:
        raise RuntimeError(
            f"assist_rewards source modules use runtime import(s) missing from _REWARDS_IMPORTS "
            f"in scripts/sync_shared.py: {missing_imports!r}"
        )

    header = (
        "# AUTO-GENERATED by scripts/sync_shared.py — edit cxas_shared/rewards/*.py instead.\n\n"
        f"{_REWARDS_IMPORTS}\n\n"
    )
    parts = [
        # entrypoint.py MUST appear first so assist_rewards is the first FunctionDef (CXAS lint T004).
        f"# --- module: entrypoint.py ---\n{module_bodies['entrypoint.py']}",
        rewards_block,
        common_block,
    ]
    for filename in REWARDS_SOURCE_MODULES[1:]:
        parts.append(f"# --- module: {filename} ---\n{module_bodies[filename]}")

    assembled = header + "\n\n\n".join(parts) + "\n"

    # Fail loudly if assembly breaks AST validity, T004 ordering, or leaks internal imports.
    parsed = ast.parse(assembled, filename="assist_rewards/python_code.py")
    top_funcs = [n.name for n in parsed.body if isinstance(n, ast.FunctionDef)]
    if not top_funcs or top_funcs[0] != "assist_rewards":
        raise RuntimeError(
            f"Assembled assist_rewards must define assist_rewards first (got {top_funcs[:3]!r})"
        )
    for node in ast.walk(parsed):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(("cxas_shared", "proxy")):
            raise RuntimeError(f"Disallowed internal import in assembled assist_rewards: {node.module}")
    return assembled


def _sync_rewards_instruction_examples(raw_instruction: str, catalog_mode: str) -> str:
    """Splice the static catalog_mode-matched <examples> file into rewards_agent/instruction.txt."""
    examples_path = (
        REWARDS_SAMPLE_EXAMPLES_PATH
        if catalog_mode == "sample_demo"
        else REWARDS_PILOT_EXAMPLES_PATH
    )
    if not examples_path.is_file():
        raise FileNotFoundError(f"Missing rewards prompt examples file: {examples_path}")
    examples_body = examples_path.read_text(encoding="utf-8").strip()
    start = raw_instruction.find("<examples>")
    end = raw_instruction.find("</examples>")
    if start == -1 or end == -1 or end <= start:
        raise RuntimeError(
            f"Missing <examples>...</examples> block in {REWARDS_INSTRUCTION_PATH}"
        )
    end_after = end + len("</examples>")
    replacement = f"<examples>\n{examples_body}\n</examples>"
    return raw_instruction[:start] + replacement + raw_instruction[end_after:]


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
    params: dict[str, Any] = {
        "persona_id": persona_id,
        "first_name": str(snapshot["user"]["first_name"]),
        "demo_date": str(existing_params.get("demo_date") or "2026-11-24"),
        "time_of_day": str(existing_params.get("time_of_day") or "afternoon"),
        "customer_snapshot": snapshot,
    }
    for extra_key in sorted(
        k for k in existing_params if k not in _STANDARD_COMMON_SESSION_KEYS
    ):
        params[extra_key] = existing_params[extra_key]
    pad = " " * base_indent
    dumped = yaml.safe_dump(
        {header_key: params},
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=None,
        width=1000,
    )
    return [f"{pad}{line}" if line else "" for line in dumped.splitlines()]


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
    """Compare or write all synced callbacks, controllers, prompts, and eval snapshots."""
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
    common_block, common_imports = render_controller_common_block(
        CONTROLLER_COMMON_PATH.read_text(encoding="utf-8")
    )
    hosts_block = _render_official_help_hosts_block()
    rewards_payload = _load_rewards_merchants_payload()
    catalog_mode = str(rewards_payload["catalog_mode"])
    rewards_block = _render_rewards_merchants_block(rewards_payload)

    for ctrl_name in CONTROLLER_NAMES:
        ctrl_path = BUNDLE_TOOLS_DIR / ctrl_name / "python_function" / "python_code.py"
        if ctrl_name == "assist_rewards":
            original_ctrl = ctrl_path.read_text(encoding="utf-8") if ctrl_path.is_file() else ""
            updated_ctrl = assemble_assist_rewards(
                common_block, rewards_block, common_imports=common_imports
            )
        else:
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
        if updated_ctrl != original_ctrl:
            drifted.append(str(ctrl_path.relative_to(CLOUDBANK_DIR)))
            if write:
                ctrl_path.parent.mkdir(parents=True, exist_ok=True)
                ctrl_path.write_text(updated_ctrl, encoding="utf-8")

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

    if not REWARDS_INSTRUCTION_PATH.is_file():
        raise FileNotFoundError(f"Missing rewards instruction: {REWARDS_INSTRUCTION_PATH}")
    original_rew_inst = REWARDS_INSTRUCTION_PATH.read_text(encoding="utf-8")
    expected_rew_inst = _sync_rewards_instruction_examples(
        original_rew_inst, catalog_mode
    )
    if expected_rew_inst != original_rew_inst:
        drifted.append(str(REWARDS_INSTRUCTION_PATH.relative_to(CLOUDBANK_DIR)))
        if write:
            REWARDS_INSTRUCTION_PATH.write_text(expected_rew_inst, encoding="utf-8")

    personas = load_personas()
    for golden_path in sorted(GOLDENS_DIR.glob("*.yaml")):
        original = golden_path.read_text(encoding="utf-8")
        expected = _rewrite_yaml_session_blocks(
            original, "common_session_parameters", personas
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
        description="Synchronize canonical callbacks, controller helpers, rewards modules, and persona fixtures.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Verify all callbacks, controller blocks, prompts, and eval snapshots match canonical sources.",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Write canonical callbacks, controller blocks, prompts, and persona snapshots into bundle and eval files.",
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
