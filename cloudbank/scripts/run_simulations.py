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

"""Preflight and execute client-side goal-based simulation evaluations on CXAS apps.

``preflight`` is strictly offline (zero ADC lookup, zero RPCs, zero cost).
``run <target> [FAKE|REAL]`` executes live client-side CES ``RunSession`` turns
against ``<target>`` (creating live sessions even in ``FAKE`` mode) and sends
conversation traces to Vertex AI Gemini (``vertex_location="global"`` by default
in ``cxas_scrapi``, independent of EU CES) for simulated-user and expectation
judging. Running simulations requires ADC permissions for both CES sessions and
Vertex AI and incurs API usage, while ``run_on_platform=False`` guarantees it
never calls ``push_to_platform`` and never mutates remote CES evaluation
resources.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any, TypeGuard

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gecx_workspace import (  # noqa: E402
    DEFAULT_CATALOG_MODE,
    add_config_argument,
    load_workspace,
    resolve_catalog_mode,
    resolve_workspace_root,
)
from manage_app import resolve_app_resource  # noqa: E402

DEFAULT_TOOL_CALL_BEHAVIOUR = "FAKE"
TOOL_CALL_BEHAVIOURS = ("FAKE", "REAL")
MODALITIES = ("text", "audio")
_SAMPLE_DEMO_ONLY_TAG = "sample_demo_only"
_DEFAULT_CATALOG_MODE = DEFAULT_CATALOG_MODE
_PROTECTED_SESSION_VARS = frozenset({"persona_id", "first_name", "customer_snapshot"})

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def active_catalog_mode(
    simulations_dir: Path | None = None,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
) -> str:
    """Resolve active rewards catalog_mode strictly from the configured app workspace."""
    return resolve_catalog_mode(
        app_dir=app_dir,
        workspace_root=workspace_root,
        evals_dir=simulations_dir,
    )


def _load_declared_variables(
    app_dir: Path | None,
    *,
    workspace_root: Path | None = None,
) -> set[str]:
    """Load declared app.json session variable names; fail closed if manifest is missing."""
    resolved_app_dir = (
        Path(app_dir).resolve()
        if app_dir is not None
        else resolve_workspace_root(workspace_root=workspace_root)
        / "cxas_app"
        / "Cloudbank"
    )
    app_json = resolved_app_dir / "app.json"
    if not app_json.is_file():
        raise ValueError(
            f"Missing required app manifest at {app_json}; cannot validate simulation session_parameters."
        )
    try:
        payload = json.loads(app_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Failed to parse app manifest {app_json}: {exc}") from exc
    decls = payload.get("variableDeclarations")
    if not isinstance(decls, list) or not decls:
        raise ValueError(
            f"App manifest {app_json} has missing or empty variableDeclarations."
        )
    return {
        str(decl["name"])
        for decl in decls
        if isinstance(decl, dict) and decl.get("name")
    }


def _load_canonical_personas(
    simulations_dir: Path | None = None,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Load canonical persona JSON snapshots from the active app workspace; fail closed if missing."""
    root = resolve_workspace_root(
        app_dir=app_dir,
        workspace_root=workspace_root,
        evals_dir=simulations_dir,
    )
    pdir = root / "shared" / "personas"
    if not pdir.is_dir():
        raise ValueError(
            f"Missing canonical personas directory at {pdir}; cannot validate simulation personas."
        )
    personas = {
        p.stem: json.loads(p.read_text(encoding="utf-8"))
        for p in sorted(pdir.glob("*.json"))
    }
    if not personas:
        raise ValueError(f"No canonical persona JSON files found in {pdir}.")
    return personas


def _is_positive_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _has_sample_demo_only_tag(tags: Any) -> bool:
    return isinstance(tags, list) and any(
        isinstance(t, str) and t.strip() == _SAMPLE_DEMO_ONLY_TAG for t in tags
    )


def _validate_simulation_entry(
    entry: Any,
    idx: int,
    source_name: str,
    seen_names: dict[str, str],
    declared_vars: set[str],
    personas: dict[str, dict[str, Any]],
) -> str:
    """Strictly validate one simulation YAML scenario dict and return its canonical name."""
    if not isinstance(entry, dict):
        raise ValueError(f"{source_name}: eval #{idx} must be a YAML mapping.")

    raw_name = entry.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError(
            f"{source_name}: eval #{idx} must declare an explicit non-empty 'name'."
        )
    if raw_name != raw_name.strip():
        raise ValueError(
            f"{source_name}: eval #{idx} name {raw_name!r} must not have leading or trailing whitespace."
        )
    name = raw_name
    if name in seen_names:
        raise ValueError(
            f"{source_name}: duplicate simulation name {name!r} (already declared in {seen_names[name]})."
        )
    seen_names[name] = source_name

    tags = entry.get("tags")
    if not isinstance(tags, list) or not tags or not all(
        isinstance(t, str) and bool(t.strip()) for t in tags
    ):
        raise ValueError(
            f"{source_name} ({name}): 'tags' must be a non-empty list of non-empty strings."
        )

    if not _is_positive_int(entry.get("max_turns")):
        raise ValueError(
            f"{source_name} ({name}): 'max_turns' must be a positive integer."
        )

    if not isinstance(entry.get("use_tool_fakes"), bool):
        raise ValueError(
            f"{source_name} ({name}): 'use_tool_fakes' must be an explicit boolean."
        )

    sp = entry.get("session_parameters")
    if not isinstance(sp, dict):
        raise ValueError(
            f"{source_name} ({name}): 'session_parameters' must be a mapping."
        )
    undeclared = sorted(k for k in sp if k not in declared_vars)
    if undeclared:
        raise ValueError(
            f"{source_name} ({name}): undeclared session_parameters key(s): {undeclared}."
        )
    raw_pid = sp.get("persona_id")
    if not isinstance(raw_pid, str) or not raw_pid.strip():
        raise ValueError(
            f"{source_name} ({name}): session_parameters must declare a canonical 'persona_id'."
        )
    pid = raw_pid.strip()
    if pid not in personas:
        raise ValueError(
            f"{source_name} ({name}): unknown persona_id {pid!r}."
        )
    expected_snap = personas[pid]
    if sp.get("first_name") != expected_snap["user"]["first_name"]:
        raise ValueError(
            f"{source_name} ({name}): first_name {sp.get('first_name')!r} does not match persona {pid!r}."
        )
    if sp.get("customer_snapshot") != expected_snap:
        raise ValueError(
            f"{source_name} ({name}): customer_snapshot drifted from shared/personas/{pid}.json."
        )

    steps = entry.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError(
            f"{source_name} ({name}): 'steps' must be a non-empty list."
        )
    for step_idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise ValueError(
                f"{source_name} ({name}) step #{step_idx}: must be a mapping."
            )
        goal = step.get("goal")
        criteria = step.get("success_criteria")
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError(
                f"{source_name} ({name}) step #{step_idx}: 'goal' must be a non-blank string."
            )
        if not isinstance(criteria, str) or not criteria.strip():
            raise ValueError(
                f"{source_name} ({name}) step #{step_idx}: 'success_criteria' must be a non-blank string."
            )
        if "max_turns" in step and not _is_positive_int(step["max_turns"]):
            raise ValueError(
                f"{source_name} ({name}) step #{step_idx}: optional 'max_turns' must be a positive integer."
            )
        if "inject_variables" in step:
            inject_vars = step["inject_variables"]
            if not isinstance(inject_vars, dict):
                raise ValueError(
                    f"{source_name} ({name}) step #{step_idx}: 'inject_variables' must be a mapping."
                )
            bad_inject = sorted(k for k in inject_vars if k not in declared_vars)
            if bad_inject:
                raise ValueError(
                    f"{source_name} ({name}) step #{step_idx}: undeclared inject_variables key(s): {bad_inject}."
                )
            protected_inject = sorted(
                k for k in inject_vars if k in _PROTECTED_SESSION_VARS
            )
            if protected_inject:
                raise ValueError(
                    f"{source_name} ({name}) step #{step_idx}: inject_variables cannot override "
                    f"server-owned identity/snapshot key(s): {protected_inject}."
                )

    expectations = entry.get("expectations")
    if not isinstance(expectations, list) or not expectations or not all(
        isinstance(exp, str) and bool(exp.strip()) for exp in expectations
    ):
        raise ValueError(
            f"{source_name} ({name}): 'expectations' must be a non-empty list of non-blank strings."
        )

    return name


def preflight_simulations(
    simulations_dir: Path,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
) -> list[dict[str, Any]]:
    """Strictly validate every simulation YAML file offline (zero RPCs) and return active scenarios."""
    sdir = Path(simulations_dir)
    sim_files = sorted(sdir.glob("*.yaml"))
    if not sim_files:
        raise ValueError(f"No simulation YAML files found in '{sdir}'.")

    mode = catalog_mode or active_catalog_mode(
        simulations_dir=sdir, app_dir=app_dir, workspace_root=workspace_root
    )
    skip_sample_demo = mode != _DEFAULT_CATALOG_MODE and not include_sample_demo
    declared_vars = _load_declared_variables(app_dir, workspace_root=workspace_root)
    personas = _load_canonical_personas(
        simulations_dir=sdir, app_dir=app_dir, workspace_root=workspace_root
    )

    seen_names: dict[str, str] = {}
    active_cases: list[dict[str, Any]] = []
    skipped_count = 0

    for sf in sim_files:
        raw_text = sf.read_text(encoding="utf-8")
        if not raw_text.strip():
            raise ValueError(f"{sf.name}: simulation YAML file is empty.")
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise ValueError(f"{sf.name}: invalid YAML syntax: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{sf.name}: expected a YAML mapping at top level.")

        evals = data.get("evals")
        if not isinstance(evals, list) or not evals:
            raise ValueError(f"{sf.name}: expected a non-empty 'evals' list.")

        for idx, entry in enumerate(evals, start=1):
            _validate_simulation_entry(
                entry,
                idx,
                sf.name,
                seen_names,
                declared_vars,
                personas,
            )
            if skip_sample_demo and _has_sample_demo_only_tag(entry.get("tags")):
                skipped_count += 1
                continue
            active_cases.append(copy.deepcopy(entry))

    if not active_cases:
        raise ValueError(
            f"No active simulation scenarios remained in '{sdir}' under catalog_mode={mode!r}."
        )

    skipped_note = (
        f" (skipped {skipped_count} {_SAMPLE_DEMO_ONLY_TAG} scenario(s) for catalog_mode={mode})"
        if skipped_count
        else ""
    )
    logger.info(
        "Preflight verified %d simulation scenario(s) across %d YAML file(s) with zero RPCs%s.",
        len(active_cases),
        len(sim_files),
        skipped_note,
    )
    return active_cases


def select_simulations(
    cases: list[dict[str, Any]],
    *,
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    names: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Filter active simulation scenarios by tag, exclude-tag, and name."""
    want_tags = {t.strip() for t in (tags or []) if t.strip()}
    drop_tags = {t.strip() for t in (exclude_tags or []) if t.strip()}
    want_names = {n.strip() for n in (names or []) if n.strip()}

    selected: list[dict[str, Any]] = []
    for case in cases:
        case_name = str(case["name"])
        case_tags = {str(t).strip() for t in (case.get("tags") or [])}
        if want_names and case_name not in want_names:
            continue
        if want_tags and not (case_tags & want_tags):
            continue
        if drop_tags and (case_tags & drop_tags):
            continue
        selected.append(case)

    if not selected:
        raise ValueError(
            "No simulation scenarios matched the requested filters "
            f"(tags={sorted(want_tags)}, exclude_tags={sorted(drop_tags)}, names={sorted(want_names)})."
        )
    return selected


def prepare_cases_for_run(
    cases: list[dict[str, Any]],
    behaviour: str,
) -> list[dict[str, Any]]:
    """Deep-copy scenarios and apply explicit CLI FAKE|REAL override to use_tool_fakes."""
    if behaviour not in TOOL_CALL_BEHAVIOURS:
        raise ValueError(
            f"behaviour must be one of {TOOL_CALL_BEHAVIOURS}, got {behaviour!r}."
        )
    use_fakes = behaviour == "FAKE"
    prepared: list[dict[str, Any]] = []
    for case in cases:
        copied = copy.deepcopy(case)
        copied["use_tool_fakes"] = use_fakes
        prepared.append(copied)
    return prepared


def _normalize_expectation_label(text: Any) -> str:
    """Normalize whitespace on an expectation text string for multiset identity comparison."""
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())


def validate_simulation_results(
    selected_cases: list[dict[str, Any]],
    results: Any,
    runs: int,
) -> list[str]:
    """Enforce exact 1-to-1 (name, run) coverage and exact multiset expectation identity scoring."""
    errors: list[str] = []
    if not isinstance(results, list) or not results:
        return ["Simulation runner returned no result rows."]

    expected_exp_counters: dict[str, Counter[str]] = {
        str(case["name"]): Counter(
            _normalize_expectation_label(exp) for exp in (case.get("expectations") or [])
        )
        for case in selected_cases
    }
    expected_keys = {
        (str(case["name"]), run_idx)
        for case in selected_cases
        for run_idx in range(1, runs + 1)
    }
    seen_keys: set[tuple[str, int]] = set()

    for idx, row in enumerate(results, start=1):
        if not isinstance(row, dict):
            errors.append(f"Result row #{idx} is not a dict ({type(row).__name__}).")
            continue
        name = str(row.get("name") or "")
        run_num = row.get("run")
        if not _is_positive_int(run_num):
            errors.append(
                f"Result row #{idx} for {name!r} has invalid run index {run_num!r}."
            )
            continue
        key = (name, int(run_num))
        if key not in expected_keys:
            errors.append(f"Unexpected simulation result row for {name!r} run {run_num}.")
            continue
        if key in seen_keys:
            errors.append(f"Duplicate simulation result row for {name!r} run {run_num}.")
            continue
        seen_keys.add(key)

        if row.get("error"):
            errors.append(f"{name} run {run_num}: execution error: {row['error']}.")
            continue
        if row.get("inconclusive") or row.get("inconclusive_reason"):
            errors.append(
                f"{name} run {run_num}: inconclusive result "
                f"({row.get('inconclusive_reason') or 'inconclusive'})."
            )
            continue
        if row.get("passed") is not True:
            errors.append(f"{name} run {run_num}: marked failed (passed={row.get('passed')!r}).")

        expected_counter = expected_exp_counters[name]
        expected_exp_count = sum(expected_counter.values())
        details = row.get("expectation_details")
        if not isinstance(details, list) or len(details) != expected_exp_count:
            got = len(details) if isinstance(details, list) else type(details).__name__
            errors.append(
                f"{name} run {run_num}: expectation_details count mismatch "
                f"(got {got}, expected {expected_exp_count})."
            )
            continue
        returned_counter: Counter[str] = Counter()
        for exp_idx, detail in enumerate(details, start=1):
            if not isinstance(detail, dict):
                errors.append(
                    f"{name} run {run_num} expectation #{exp_idx}: detail is not a dict."
                )
                continue
            status = str(detail.get("status") or "").strip().lower()
            if status != "met":
                errors.append(
                    f"{name} run {run_num} expectation #{exp_idx}: status={status or 'MISSING'!r} (expected 'Met')."
                )
            exp_label = _normalize_expectation_label(detail.get("expectation"))
            if not exp_label:
                errors.append(
                    f"{name} run {run_num} expectation #{exp_idx}: missing non-blank 'expectation' label."
                )
            else:
                returned_counter[exp_label] += 1

        if returned_counter != expected_counter:
            missing_exps = sorted((expected_counter - returned_counter).elements())
            extra_exps = sorted((returned_counter - expected_counter).elements())
            errors.append(
                f"{name} run {run_num}: expectation_details identity mismatch "
                f"(missing={missing_exps!r}, unexpected_or_duplicate={extra_exps!r})."
            )

    for missing_name, missing_run in sorted(expected_keys - seen_keys):
        errors.append(
            f"Missing simulation result row for {missing_name!r} run {missing_run}."
        )
    return errors


def simulation_evals_client(app_resource: str) -> Any:
    """Create a live client-side SimulationEvals runner bound to app_resource."""
    from cxas_scrapi.evals.simulation_evals import SimulationEvals

    return SimulationEvals(app_name=app_resource)


def run_live_simulations(
    app_resource: str,
    simulations_dir: Path,
    app_dir: Path | None = None,
    *,
    workspace_root: Path | None = None,
    behaviour: str = DEFAULT_TOOL_CALL_BEHAVIOUR,
    runs: int = 1,
    parallel: int = 1,
    modality: str = "text",
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    names: list[str] | None = None,
    include_sample_demo: bool = False,
    catalog_mode: str | None = None,
    verbose: bool = False,
) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """Preflight, filter, and execute client-side simulations (never calling push_to_platform)."""
    if behaviour not in TOOL_CALL_BEHAVIOURS:
        raise ValueError(
            f"behaviour must be one of {TOOL_CALL_BEHAVIOURS}, got {behaviour!r}."
        )
    if not _is_positive_int(runs):
        raise ValueError(f"runs must be >= 1, got {runs!r}.")
    if not _is_positive_int(parallel):
        raise ValueError(f"parallel must be >= 1, got {parallel!r}.")
    if modality not in MODALITIES:
        raise ValueError(f"modality must be one of {MODALITIES}, got {modality!r}.")

    active = preflight_simulations(
        simulations_dir,
        app_dir=app_dir,
        workspace_root=workspace_root,
        include_sample_demo=include_sample_demo,
        catalog_mode=catalog_mode,
    )
    selected = select_simulations(
        active, tags=tags, exclude_tags=exclude_tags, names=names
    )
    prepared = prepare_cases_for_run(selected, behaviour)

    logger.info(
        "==> Running %d client-side simulation scenario(s) on %s "
        "(behaviour=%s, runs=%d, parallel=%d, modality=%s, run_on_platform=False)...",
        len(prepared),
        app_resource,
        behaviour,
        runs,
        parallel,
        modality,
    )
    sim_client = simulation_evals_client(app_resource)
    raw_results = sim_client.run_simulations(
        prepared,
        runs=runs,
        parallel=parallel,
        modality=modality,
        verbose=verbose,
        use_tool_fakes=(behaviour == "FAKE"),
        run_on_platform=False,
    )
    errors = validate_simulation_results(prepared, raw_results, runs)
    if errors:
        for err in errors:
            logger.error("  ❌ %s", err)
        return False, errors, raw_results if isinstance(raw_results, list) else []

    logger.info(
        "✅ All %d simulation run(s) across %d scenario(s) passed with full expectation coverage.",
        len(prepared) * runs,
        len(prepared),
    )
    return True, [], raw_results


USAGE_LINE = (
    "Usage: python run_simulations.py [--config <gecx-config.json>] "
    "preflight [--include-sample-demo] | "
    "run <target> [FAKE|REAL] [--runs N] [--parallel P] [--modality text|audio] "
    "[--tag T ...] [--exclude-tag T ...] [--name N ...] [--include-sample-demo] [--verbose]\n"
    "  preflight: strictly offline YAML/manifest/persona validation (zero ADC, zero RPCs, zero cost).\n"
    "  run: executes live client-side CES RunSession turns (even in FAKE mode) and sends traces to "
    "Vertex AI Gemini (vertex_location='global' by default, independent of EU CES) for judging; "
    "requires CES + Vertex AI ADC permissions and incurs API usage, while never mutating remote "
    "CES evaluation resources (run_on_platform=False)."
)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {value}")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser for client-side simulation preflight and execution."""
    parser = argparse.ArgumentParser(
        add_help=False, prog="run_simulations.py", allow_abbrev=False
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

    p_run = sub.add_parser("run", add_help=False, allow_abbrev=False)
    p_run.add_argument("target")
    p_run.add_argument(
        "behaviour",
        nargs="?",
        type=str.upper,
        choices=TOOL_CALL_BEHAVIOURS,
        default=DEFAULT_TOOL_CALL_BEHAVIOUR,
    )
    p_run.add_argument("--runs", type=_positive_int, default=1)
    p_run.add_argument("--parallel", type=_positive_int, default=1)
    p_run.add_argument("--modality", choices=MODALITIES, default="text")
    p_run.add_argument("--tag", action="append", dest="tags", default=None)
    p_run.add_argument(
        "--exclude-tag", action="append", dest="exclude_tags", default=None
    )
    p_run.add_argument("--name", action="append", dest="names", default=None)
    p_run.add_argument(
        "--include-sample-demo",
        dest="include_sample_demo",
        action="store_true",
        default=False,
    )
    p_run.add_argument("--verbose", action="store_true", default=False)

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
        preflight_simulations(
            ws.simulations_dir,
            app_dir=ws.app_dir,
            workspace_root=ws.root,
            include_sample_demo=bool(args.include_sample_demo),
        )
        return

    app_resource = resolve_app_resource(ws, args.target)
    passed, _, _ = run_live_simulations(
        app_resource,
        ws.simulations_dir,
        app_dir=ws.app_dir,
        workspace_root=ws.root,
        behaviour=args.behaviour,
        runs=args.runs,
        parallel=args.parallel,
        modality=args.modality,
        tags=args.tags,
        exclude_tags=args.exclude_tags,
        names=args.names,
        include_sample_demo=bool(args.include_sample_demo),
        verbose=bool(args.verbose),
    )
    if not passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
