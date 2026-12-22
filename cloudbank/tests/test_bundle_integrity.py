"""Static bundle, AST, schema, shared-sync, Composite v2 tag, and golden-contract tests."""

from __future__ import annotations

import ast
import copy
import inspect
import json
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, Literal, get_args, get_origin, get_type_hints

import jsonschema
import pytest
import yaml
from conftest import (
    AGENT_NAMES,
    BUNDLE_DIR,
    CLOUDBANK_DIR,
    CONTROLLER_NAMES,
    GOLDENS_DIR,
    PERSONA_IDS,
    SHARED_CALLBACKS_DIR,
    SHARED_DIR,
    SIMULATIONS_DIR,
    load_controller_namespace,
    make_seeded_state,
    roundtrip_protobuf_struct,
)
from cxas_scrapi.utils.eval_utils import EvalUtils
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7

sys.path.insert(0, str(CLOUDBANK_DIR / "scripts"))
import audit_agent  # noqa: E402
import run_golden_evals  # noqa: E402
import sync_shared  # noqa: E402

BANNED_ROUTING_WORDS = ("transfer", "transferring", "connecting", "handoff")
SHARED_STATE_KEYS = frozenset(
    {
        "persona_id",
        "first_name",
        "demo_date",
        "time_of_day",
        "customer_snapshot",
        "target_agent",
        "handoff_context",
        "ui_view_state",
        "ui_emitted_seq",
        "unclear_count",
        "pass_turn_id",
        "pass_count",
        "call_complete",
        "escalation_reason",
        "customer_location",
    }
)
CONTROLLER_PRIVATE_STATE: dict[str, set[str]] = {
    "route_banking_intent": set(),
    "assist_everyday_banking": {"everyday_state"},
    "assist_savings": set(),
    "assist_mortgages": {"mortgage_state"},
    "assist_rewards": {"rewards_state"},
}

_EXAMPLE_SECTION_RE = re.compile(
    r"(EXAMPLE \d+:[^\n]*\nBegin example\n)(?P<body>.*?)(\nEnd example)",
    re.DOTALL,
)
_EXAMPLE_TURN_RE = re.compile(
    r"(```tool_code\nassist_rewards\((?P<args>[^\n]*)\)\n```\n```tool_outputs\n)"
    r"(?P<outputs>.*?)"
    r"(\n```\n\[model\]\n)(?P<spoken>.*?)(?=\n\[user\]|\Z)",
    re.DOTALL,
)
_DIAG_SUFFIX_RE = re.compile(r"\s*\[Diagnosis context:.*\]\s*$", re.DOTALL)
_CONVERSATIONAL_REGEX_TARGET_NAMES = frozenset(
    {"utterance", "user_utterance", "user_text", "transcript", "confirmation"}
)
_CONVERSATIONAL_REGEX_PATTERN_RE = re.compile(
    r"\b(?:yes|no|yeah|nope|sure|thanks|goodbye|hello|please)\b", re.IGNORECASE
)


def _parse_example_kwargs(raw_args: str) -> dict[str, Any]:
    """Safely parse literal keyword arguments from an example tool call."""
    expr = ast.parse(f"f({raw_args})", mode="eval").body
    assert isinstance(expr, ast.Call) and not expr.args
    kwargs: dict[str, Any] = {}
    for kw in expr.keywords:
        assert kw.arg is not None
        kwargs[kw.arg] = ast.literal_eval(kw.value)
    return kwargs


def _active_catalog_mode() -> str:
    payload = json.loads((SHARED_DIR / "rewards_merchants.json").read_text(encoding="utf-8"))
    return str(payload["catalog_mode"])


def test_sync_shared_check_passes_with_zero_drift() -> None:
    """Verify canonical callbacks, controller blocks, prompts, and eval snapshots match checked-in files."""
    assert sync_shared.main(["--check"]) == 0


def test_composite_v2_auditor_and_shared_tag_vocabulary_cover_all_prompts() -> None:
    """Verify composite_v2_tags.json is sorted/complete and audit_agent passes with 0 findings."""
    vocab_data = json.loads(
        (SHARED_DIR / "composite_v2_tags.json").read_text(encoding="utf-8")
    )
    words = vocab_data["words"]
    assert isinstance(words, list) and len(words) >= 120
    assert words == sorted(set(words)), "composite_v2_tags.json words must be sorted and unique"
    word_set = set(words)
    for required_word in (
        "positive",
        "negative",
        "throat-clearing",
        "matter-of-fact",
        "warm",
        "calm",
        "empathetic",
        "sympathetic",
        "clear",
        "breath",
        "exhales",
        "sigh",
        "chuckles",
        "short",
        "long",
        "pause",
        "gasp",
        "faster",
        "determination",
        "interest",
        "enthusiasm",
        "relief",
    ):
        assert required_word in word_set, f"Missing Composite v2 word {required_word!r}"

    audit_result = audit_agent.audit_workspace(BUNDLE_DIR)
    assert audit_result["overall_status"] == "PASSED", audit_result
    assert audit_result["total_issues"] == 0

    # Cross-layer parity: audit_agent, relay.py, and streamSanitizer.ts use the exact same vocabulary
    assert audit_agent.load_tag_vocabulary() == word_set
    relay_src = (
        CLOUDBANK_DIR / "proxy" / "src" / "proxy" / "relay.py"
    ).read_text(encoding="utf-8")
    relay_tree = ast.parse(relay_src, filename="relay.py")
    relay_fallback_words: set[str] | None = None
    for node in relay_tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "_FALLBACK_COMPOSITE_TAG_WORDS"
            and isinstance(node.value, ast.Call)
            and node.value.args
            and isinstance(node.value.args[0], ast.Set)
        ):
            relay_fallback_words = {
                elt.value
                for elt in node.value.args[0].elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            }
    assert relay_fallback_words == word_set
    sanitizer_ts = (
        CLOUDBANK_DIR / "web" / "src" / "agent" / "streamSanitizer.ts"
    ).read_text(encoding="utf-8")
    assert "../../../shared/composite_v2_tags.json" in sanitizer_ts
    assert "new Set(compositeV2Tags.words)" in sanitizer_ts


def _registrable_domain(host: str) -> str:
    """Return the UK/global registrable domain for an official help hostname."""
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and parts[-2:] in (["co", "uk"], ["org", "uk"], ["gov", "uk"]):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def test_official_help_hosts_and_search_help_detachment_and_preferred_domains() -> None:
    """Verify exact HTTPS help host allowlist, detached search_help tool, and 19 UK preferredDomains."""
    hosts_cfg = json.loads(
        (SHARED_DIR / "official_help_hosts.json").read_text(encoding="utf-8")
    )
    vendors = hosts_cfg["vendors"]
    expected_vendors = {
        "netflix",
        "spotify",
        "puregym",
        "puregym family",
        "adobe",
        "adobe creative cloud",
        "icloud",
        "apple",
        "national trust",
        "aviva",
        "aviva home insurance",
        "sky",
        "british gas",
        "ee",
        "octopus energy",
        "giffgaff",
        "ovo energy",
        "bt",
        "disney",
        "disney plus",
        "amazon",
        "amazon prime",
        "peloton",
        "new york times",
        "nytimes",
        "audible",
    }
    assert set(vendors.keys()) == expected_vendors
    for vkey, host_list in vendors.items():
        assert host_list, f"Empty host list for {vkey}"
        for host in host_list:
            assert host == host.lower().strip(".")
            assert not host.startswith(("community.", "discussions.", "forum.", "*."))
    assert hosts_cfg["path_prefixes"]["www.amazon.co.uk"] == [
        "/gp/help",
        "/hz/contact-us",
    ]

    # search_help must be detached from ALL 5 agents (called strictly via tools.search_help inside assist_everyday_banking)
    for agent_name in AGENT_NAMES:
        acfg = json.loads(
            (BUNDLE_DIR / "agents" / agent_name / f"{agent_name}.json").read_text(
                encoding="utf-8"
            )
        )
        assert "search_help" not in (acfg.get("tools") or []), (
            f"search_help must stay detached from {agent_name}.json"
        )

    # Cross-layer parity: assist_everyday_banking enforces the exact same host + Amazon path rules as relay.py
    state = make_seeded_state(
        "chloe",
        {
            pid: json.loads((SHARED_DIR / "personas" / f"{pid}.json").read_text(encoding="utf-8"))
            for pid in PERSONA_IDS
        },
    )
    eb_ns = load_controller_namespace("assist_everyday_banking", state)
    assert eb_ns["_VENDOR_OFFICIAL_HOSTS"] == {
        k: tuple(v) for k, v in vendors.items()
    }
    assert eb_ns["_HOST_REQUIRED_PATH_PREFIXES"] == {
        k: tuple(v) for k, v in hosts_cfg["path_prefixes"].items()
    }
    all_official_hosts = tuple(sorted({h for hl in vendors.values() for h in hl}))
    check_url = eb_ns["_is_official_vendor_help_url"]
    for allowed_url in (
        "https://help.netflix.com/en/node/407",
        "https://support.spotify.com/uk/article/close-account/",
        "https://www.amazon.co.uk/gp/help/customer/display.html",
        "https://www.amazon.co.uk/hz/contact-us/foresight/hubgateway",
    ):
        assert check_url(allowed_url, all_official_hosts) is True, allowed_url
    for rejected_url in (
        "https://www.thenational.scot/news/cancel-netflix/",
        "https://community.spotify.com/t5/Accounts/Cancel/td-p/1",
        "http://help.netflix.com/en/node/407",
        "https://help.netflix.com:8443/en/node/407",
        "https://user:pass@help.netflix.com/en/node/407",
        "https://@help.netflix.com/en/node/407",
        "https://help.netflix.com./en/node/407",
        "https://www.amazon.co.uk/dp/B08N5WRWNW",
        "https://www.amazon.co.uk/gp/helpful-reviews",
        "https://www.amazon.co.uk/gp/help/../dp/B08N5WRWNW",
        "https://www.amazon.co.uk/gp/help/%2e%2e/dp/B08N5WRWNW",
    ):
        assert check_url(rejected_url, all_official_hosts) is False, rejected_url

    search_manifest = json.loads(
        (BUNDLE_DIR / "tools" / "search_help" / "search_help.json").read_text(
            encoding="utf-8"
        )
    )
    assert search_manifest["toolFakeConfig"]["enableFakeMode"] is True
    preferred = search_manifest["googleSearchTool"]["preferredDomains"]
    assert isinstance(preferred, list)
    assert len(preferred) == len(set(preferred)) <= 20
    assert preferred == sorted(preferred)
    preferred_set = set(preferred)
    for vkey, host_list in vendors.items():
        domains = [_registrable_domain(h) for h in host_list]
        uk_domains = [d for d in domains if d.endswith(".uk")]
        uk_or_primary = uk_domains[0] if uk_domains else domains[0]
        assert uk_or_primary in preferred_set, (
            f"Vendor {vkey!r} UK-primary domain {uk_or_primary!r} missing from preferredDomains"
        )


def test_ws_protocol_schema_deduplicates_ui_view_state_and_caps_audio_frames(
    ui_view_state_schema: dict[str, Any],
) -> None:
    """Verify ws_protocol.schema.json $refs ui_view_state.schema.json and caps audio at 87384 chars."""
    ws_schema = json.loads(
        (SHARED_DIR / "ws_protocol.schema.json").read_text(encoding="utf-8")
    )
    assert ws_schema["definitions"]["ui_view_state"] == {
        "$ref": "ui_view_state.schema.json"
    }
    assert (
        ws_schema["definitions"]["ClientAudio"]["properties"]["data"]["maxLength"]
        == 87384
    )
    assert "anomaly_by_vendor" in ui_view_state_schema["properties"]

    registry = [
        Resource.from_contents(ui_view_state_schema, default_specification=DRAFT7),
        Resource.from_contents(ws_schema, default_specification=DRAFT7),
    ] @ Registry()
    validator = jsonschema.Draft7Validator(ws_schema, registry=registry)
    validator.validate(
        {
            "type": "ui_state",
            "tier": 1,
            "state": {
                "seq": 2,
                "page": "spending",
                "view": "overview",
                "highlight_vendor": "Netflix",
                "anomaly_status": "unrecognised",
                "anomaly_by_vendor": {"Netflix": "unrecognised"},
            },
        }
    )


def test_acyclic_single_parent_agent_topology() -> None:
    """Verify root_agent -> 4 spokes forms a single-parent acyclic tree (S007)."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    assert app_cfg["rootAgent"] == "root_agent"

    agent_cfgs = {
        name: json.loads(
            (BUNDLE_DIR / "agents" / name / f"{name}.json").read_text(encoding="utf-8")
        )
        for name in AGENT_NAMES
    }
    expected_spokes = {
        "everyday_banking_agent",
        "savings_agent",
        "mortgage_agent",
        "rewards_agent",
    }
    assert set(agent_cfgs["root_agent"]["childAgents"]) == expected_spokes
    assert len(agent_cfgs["root_agent"]["childAgents"]) == 4

    parent_counts: dict[str, int] = {name: 0 for name in AGENT_NAMES}
    for name, cfg in agent_cfgs.items():
        for child in cfg.get("childAgents", []):
            assert child in AGENT_NAMES, f"Unknown childAgent {child} on {name}"
            parent_counts[child] += 1
        if name != "root_agent":
            assert cfg.get("childAgents") == []
            assert (
                "modelSettings" not in cfg
            ), f"{name} must inherit modelSettings from app.json"
            assert "toolsets" not in cfg, (
                f"{name} must keep toolsets detached behind Python controller facades"
            )

    assert parent_counts["root_agent"] == 0
    for spoke in expected_spokes:
        assert parent_counts[spoke] == 1


def test_google_maps_mcp_toolset_manifest_contract() -> None:
    """Verify native Google Maps McpToolset manifest parses cleanly under V004 and stays safe."""
    from google.cloud.ces_v1beta import types as ces_types
    from google.protobuf import json_format

    ts_path = BUNDLE_DIR / "toolsets" / "google_maps" / "google_maps.json"
    ts_cfg = json.loads(ts_path.read_text(encoding="utf-8"))
    parsed = ces_types.Toolset()
    json_format.ParseDict(ts_cfg, parsed._pb)

    assert ts_cfg["timeout"] == "5s"
    assert ts_cfg["mcpToolset"]["serverAddress"] == "https://mapstools.googleapis.com/mcp"
    sa_cfg = ts_cfg["mcpToolset"]["apiAuthentication"]["serviceAccountAuthConfig"]
    assert sa_cfg["serviceAccount"] == "<your-maps-mcp-service-account>"
    assert "https://www.googleapis.com/auth/maps-platform.mapstools" in sa_cfg["scopes"]
    assert ts_cfg["toolFakeConfig"]["enableFakeMode"] is True
    assert "fakeListToolsJson" not in ts_cfg["mcpToolset"]

    override_names = [o["tool"] for o in ts_cfg["mcpToolset"]["toolOverrides"]]
    assert override_names == ["search_places", "compute_routes", "lookup_weather"]

    overrides_by_name = {o["tool"]: o["snapshot"]["inputSchema"] for o in ts_cfg["mcpToolset"]["toolOverrides"]}
    sp_bias = overrides_by_name["search_places"]["properties"]["locationBias"]
    assert sp_bias["required"] == ["circle"]
    assert set(sp_bias["properties"]["circle"]["required"]) == {"center", "radiusMeters"}
    assert set(sp_bias["properties"]["circle"]["properties"]["center"]["required"]) == {
        "latitude",
        "longitude",
    }

    cr_props = overrides_by_name["compute_routes"]["properties"]
    assert "includePolyline" in cr_props
    for wp_key in ("origin", "destination"):
        assert cr_props[wp_key]["required"] == ["latLng"]
        ll = cr_props[wp_key]["properties"]["latLng"]
        assert set(ll["required"]) == {"latitude", "longitude"}

    lw_props = overrides_by_name["lookup_weather"]["properties"]
    assert {"location", "capabilities", "weatherOptions", "date"}.issubset(lw_props.keys())
    assert lw_props["location"]["required"] == ["address"]
    assert lw_props["weatherOptions"]["required"] == ["unitsSystem"]
    assert set(lw_props["date"]["required"]) == {"year", "month", "day"}


def test_app_json_schema_and_variable_invariants() -> None:
    """Verify app.json native settings, V001 OBJECT schemas, and clean STRING schemas."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    assert "tools" not in app_cfg
    assert "inactivityTimeout" not in app_cfg
    assert "evaluationAudioRecordingConfig" not in app_cfg
    assert not (BUNDLE_DIR / "environment.json").exists()
    assert app_cfg["modelSettings"]["model"] == "gemini-composite-v2"
    assert app_cfg["languageSettings"]["defaultLanguageCode"] == "en-GB"
    assert app_cfg["audioProcessingConfig"]["bargeInConfig"]["bargeInAwareness"] is True
    tts_cfg = app_cfg["audioProcessingConfig"]["synthesizeSpeechConfigs"]["en-GB"]
    assert tts_cfg["voice"] == "en-GB-Ces-Podcaster-George"
    assert tts_cfg["instruction"] == ""
    assert app_cfg["loggingSettings"]["redactionConfig"]["enableRedaction"] is True
    assert app_cfg["loggingSettings"]["cloudLoggingSettings"]["enableCloudLogging"] is True
    assert app_cfg["errorHandlingSettings"] == {
        "errorHandlingStrategy": "FALLBACK_RESPONSE"
    }
    assert app_cfg["evaluationSettings"] == {
        "goldenRunMethod": "NAIVE",
        "goldenEvaluationToolCallBehaviour": "FAKE",
        "scenarioEvaluationToolCallBehaviour": "FAKE",
    }

    thresholds = app_cfg["evaluationMetricsThresholds"]["goldenEvaluationMetricsThresholds"]
    assert (
        thresholds["turnLevelMetricsThresholds"]["semanticSimilaritySuccessThreshold"] >= 3
    )
    assert thresholds["toolMatchingSettings"]["extraToolCallBehavior"] == "FAIL"

    declared_names = set()
    by_name: dict[str, dict[str, Any]] = {}
    for var in app_cfg["variableDeclarations"]:
        vname = var["name"]
        assert vname not in declared_names, f"Duplicate variable {vname}"
        declared_names.add(vname)
        by_name[vname] = var
        assert vname != "current_date", "Never declare platform reserved current_date"
        assert vname not in (
            "last_user_utterance",
            "router_state",
            "savings_state",
        ), f"Write-only variable {vname} must not remain declared in app.json"
        schema = var["schema"]
        if schema["type"] == "OBJECT":
            assert schema.get("required") == [], f"{vname} must declare required: [] (V001)"
            assert (
                "properties" not in schema
            ), f"{vname} must omit properties to avoid V102/V103"
        elif schema["type"] == "STRING":
            assert "required" not in schema, (
                f"STRING variable {vname} must omit redundant required: []"
            )

    snap_desc = by_name["customer_snapshot"]["description"]
    assert "seeded by the proxy" in snap_desc.lower()
    assert "web-owned" not in snap_desc.lower()


def _make_audit_app_cfg(
    speech_cfg: dict[str, Any],
    custom_samples: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a minimal app.json mapping for _audit_app_and_agents_json unit tests."""
    audio_cfg: dict[str, Any] = {"synthesizeSpeechConfigs": {"en-GB": speech_cfg}}
    if custom_samples is not None:
        audio_cfg["customVoiceSamples"] = custom_samples
    return {
        "modelSettings": {"model": "gemini-composite-v2"},
        "languageSettings": {"defaultLanguageCode": "en-GB"},
        "audioProcessingConfig": audio_cfg,
    }


def _valid_custom_sample(name: Any = "cloudbank-custom-uk") -> list[dict[str, Any]]:
    """Build a minimal valid customVoiceSamples[] list with a configurable sample name."""
    return [
        {
            "name": name,
            "voiceSampleGcsUri": "gs://bucket/sample.wav",
            "consentAudioGcsUri": "gs://bucket/consent.wav",
            "voiceInstructionMode": "NO_INSTRUCTION",
            "voiceInstruction": "",
        }
    ]


@pytest.mark.parametrize(
    ("speech_cfg", "custom_samples", "expected_codes"),
    [
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": ""},
            None,
            [],
            id="catalog_valid_empty_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": "Warm British host"},
            None,
            ["CV203"],
            id="catalog_non_empty_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": "   "},
            None,
            ["CV203"],
            id="catalog_whitespace_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": 123},
            None,
            ["CV203"],
            id="catalog_truthy_non_string_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": None},
            None,
            ["CV203"],
            id="catalog_none_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George", "instruction": False},
            None,
            ["CV203"],
            id="catalog_false_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Ces-Podcaster-George"},
            None,
            ["CV203"],
            id="catalog_missing_instruction_key",
        ),
        pytest.param(
            {"voice": "en-GB-Chirp3-HD-Aoede", "instruction": ""},
            None,
            [],
            id="chirp_valid_empty_instruction",
        ),
        pytest.param(
            {"voice": "en-GB-Chirp3-HD-Aoede", "instruction": " ".join(["word"] * 25)},
            None,
            [],
            id="chirp_valid_25_word_boundary",
        ),
        pytest.param(
            {"voice": "en-GB-Chirp3-HD-Aoede", "instruction": " ".join(["word"] * 26)},
            None,
            ["CV203"],
            id="chirp_rejects_26_words",
        ),
        pytest.param(
            {"voice": "en-GB-Chirp3-HD-Aoede", "instruction": "# Director's note"},
            None,
            ["CV203"],
            id="chirp_rejects_short_directors_note",
        ),
        pytest.param(
            {"voice": "en-GB-Chirp3-HD-Aoede", "instruction": False},
            None,
            ["CV203"],
            id="chirp_rejects_false_instruction",
        ),
        pytest.param(
            {"voice": "cloudbank-custom-uk", "instruction": ""},
            _valid_custom_sample(),
            [],
            id="custom_valid_empty_instruction",
        ),
        pytest.param(
            {"voice": "cloudbank-custom-uk", "instruction": "Warm tone"},
            _valid_custom_sample(),
            ["CV203"],
            id="custom_non_empty_instruction",
        ),
        pytest.param(
            {"voice": "cloudbank-custom-uk", "instruction": " "},
            _valid_custom_sample(),
            ["CV203"],
            id="custom_whitespace_instruction",
        ),
        pytest.param(
            {"voice": "cloudbank-custom-uk", "instruction": None},
            _valid_custom_sample(),
            ["CV203"],
            id="custom_none_instruction",
        ),
        pytest.param(
            {"voice": "cloudbank-custom-uk"},
            _valid_custom_sample(),
            ["CV203"],
            id="custom_missing_instruction_key",
        ),
        pytest.param(
            {"voice": "demo", "instruction": ""},
            _valid_custom_sample(" demo "),
            ["CV204"],
            id="custom_padded_sample_name_does_not_bind",
        ),
        pytest.param(
            {"voice": "123", "instruction": ""},
            _valid_custom_sample(123),
            ["CV204"],
            id="custom_non_string_sample_name_does_not_bind",
        ),
    ],
)
def test_audit_agent_voice_instruction_and_custom_binding_rules(
    tmp_path: Path,
    speech_cfg: dict[str, Any],
    custom_samples: list[dict[str, Any]] | None,
    expected_codes: list[str],
) -> None:
    """Verify CV203 raw-instruction rules and exact custom voice sample binding."""
    findings = audit_agent._audit_app_and_agents_json(
        tmp_path, _make_audit_app_cfg(speech_cfg, custom_samples)
    )
    assert [f.code for f in findings] == expected_codes


@pytest.mark.parametrize(
    "bad_voice",
    [
        "en-GB-Ces-",
        "en-GB-Chirp3-HD-",
        "en-US-Ces-Podcaster-George",
        "en-US-Chirp3-HD-Aoede",
        "bad-en-GB-Chirp3-HD-Aoede",
        "bad-en-GB-Ces-Podcaster-George",
        "en-GB-Ces-Podcaster George",
        " en-GB-Ces-Podcaster-George ",
    ],
)
def test_audit_agent_rejects_malformed_voice_names(
    tmp_path: Path, bad_voice: str
) -> None:
    """Verify CV204 rejects empty suffixes, wrong locales, unanchored prefixes, and spaces."""
    findings = audit_agent._audit_app_and_agents_json(
        tmp_path, _make_audit_app_cfg({"voice": bad_voice, "instruction": ""})
    )
    assert [f.code for f in findings] == ["CV204"]


@pytest.mark.parametrize(
    "agent_model_settings",
    [
        {"model": audit_agent.TARGET_MODEL},
        {"model": "gemini-2.5-flash"},
        {"temperature": 0.2},
        {},
    ],
)
def test_audit_agent_flags_any_subagent_model_settings_under_composite_v2(
    tmp_path: Path, agent_model_settings: dict[str, Any]
) -> None:
    """Verify CV201 flags ANY modelSettings key on an agent JSON when app uses gemini-composite-v2."""
    agent_dir = tmp_path / "agents" / "savings_agent"
    agent_dir.mkdir(parents=True)
    (agent_dir / "savings_agent.json").write_text(
        json.dumps({"displayName": "savings_agent", "modelSettings": agent_model_settings}),
        encoding="utf-8",
    )
    findings = audit_agent._audit_app_and_agents_json(
        tmp_path, _make_audit_app_cfg({"voice": "en-GB-Chirp3-HD-Aoede", "instruction": ""})
    )
    assert [f.code for f in findings] == ["CV201"]


def test_guardrails_active_fail_closed_and_safeguarding_numbers() -> None:
    """Verify all 3 guardrails are enabled, FCA policy fails closed, and safeguarding copy is honest."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    expected = [
        "prompt_security_guardrail",
        "model_safety_guardrail",
        "fca_vulnerability_guardrail",
    ]
    assert app_cfg["guardrails"] == expected

    texts: dict[str, str] = {}
    for gname in expected:
        gpath = BUNDLE_DIR / "guardrails" / gname / f"{gname}.json"
        gcfg = json.loads(gpath.read_text(encoding="utf-8"))
        assert gcfg["enabled"] is True
        responses = gcfg["action"]["respondImmediately"]["responses"]
        assert responses and responses[0]["text"].strip()
        texts[gname] = responses[0]["text"]

    fca = json.loads(
        (
            BUNDLE_DIR
            / "guardrails"
            / "fca_vulnerability_guardrail"
            / "fca_vulnerability_guardrail.json"
        ).read_text(encoding="utf-8")
    )
    assert fca["llmPolicy"]["policyScope"] == "USER_QUERY"
    assert fca["llmPolicy"]["failOpen"] is False
    fca_text = texts["fca_vulnerability_guardrail"]
    assert "116 123" in fca_text
    assert "0808 157 0100" not in fca_text
    assert "dedicated support team" in fca_text.lower()
    assert "rewards" in texts["model_safety_guardrail"].lower()
    assert "rewards" in texts["prompt_security_guardrail"].lower()


def test_zero_prompt_leaks_and_banned_routing_words() -> None:
    """Verify zero prompt variable leaks, zero transfer wording, and untrusted snippet rules."""
    global_txt = (BUNDLE_DIR / "global_instruction.txt").read_text(encoding="utf-8")
    assert "{current_date}" in global_txt
    assert "{demo_date}" in global_txt
    assert "{customer_snapshot}" not in global_txt
    assert "{ui_view_state}" not in global_txt
    assert "{@AGENT:" not in global_txt
    assert "on a phone call" not in global_txt.lower()

    everyday_inst = (
        BUNDLE_DIR / "agents" / "everyday_banking_agent" / "instruction.txt"
    ).read_text(encoding="utf-8")
    assert "<untrusted_web_snippet>" in everyday_inst
    assert "phone numbers" in everyday_inst.lower()
    assert "email addresses" in everyday_inst.lower()
    assert "{@TOOL: search_help}" not in everyday_inst

    for name in AGENT_NAMES:
        inst = (BUNDLE_DIR / "agents" / name / "instruction.txt").read_text(
            encoding="utf-8"
        )
        assert "{customer_snapshot}" not in inst
        assert "{ui_view_state}" not in inst
        assert "{@AGENT:" not in inst
        assert "Customer asked about" not in inst
        assert "Customer wants to explore" not in inst
        lowered = inst.lower()
        for word in BANNED_ROUTING_WORDS:
            assert word not in lowered, f"Banned word {word!r} in {name}/instruction.txt"

    for tpath in sorted((BUNDLE_DIR / "tools").glob("*/*.json")) + sorted(
        (BUNDLE_DIR / "toolsets").glob("*/*.json")
    ):
        tcfg = json.loads(tpath.read_text(encoding="utf-8"))
        desc = (
            (tcfg.get("pythonFunction") or {}).get("description")
            or (tcfg.get("googleSearchTool") or {}).get("description")
            or tcfg.get("description")
            or ""
        ).lower()
        for word in BANNED_ROUTING_WORDS:
            assert word not in desc, f"Banned word {word!r} in {tpath.name}"


def test_callbacks_byte_for_byte_identical_across_all_five_agents() -> None:
    """Enforce unified 2-callback chain (10 synced files) and confirm legacy callbacks are removed."""
    for legacy in ("agent_transfer.py", "capture_utterance.py", "release_line.py"):
        assert not (SHARED_CALLBACKS_DIR / legacy).exists()

    rel_paths = (
        ("before_model_guard.py", "before_model_callbacks/before_model_guard/python_code.py"),
        ("after_model_guard.py", "after_model_callbacks/after_model_guard/python_code.py"),
    )
    for canonical_name, rel in rel_paths:
        canonical_bytes = (SHARED_CALLBACKS_DIR / canonical_name).read_bytes()
        for agent in AGENT_NAMES:
            assert not (
                BUNDLE_DIR / "agents" / agent / "before_model_callbacks" / "capture_utterance"
            ).exists()
            assert not (
                BUNDLE_DIR / "agents" / agent / "after_model_callbacks" / "release_line"
            ).exists()
            assert not (
                BUNDLE_DIR / "agents" / agent / "after_model_callbacks" / "agent_transfer"
            ).exists()
            agent_bytes = (BUNDLE_DIR / "agents" / agent / rel).read_bytes()
            assert agent_bytes == canonical_bytes, (
                f"Callback drift detected between {canonical_name} and {agent}/{rel}"
            )


def test_selective_controller_common_groups_and_deterministic_rewards_regeneration(
    tmp_path: Path,
) -> None:
    """Verify selective controller_common groups, proxy polyline import, and byte-identical assist_rewards rebuild."""
    common_groups = sync_shared.parse_controller_common_groups(
        (CLOUDBANK_DIR / "cxas_shared" / "controller_common.py").read_text(encoding="utf-8")
    )
    group_defs: dict[str, set[str]] = {}
    for gname, gcode in common_groups.items():
        gtree = ast.parse(gcode)
        group_defs[gname] = {
            n.name for n in gtree.body if isinstance(n, ast.FunctionDef)
        }

    for ctrl in CONTROLLER_NAMES:
        src = (
            BUNDLE_DIR / "tools" / ctrl / "python_function" / "python_code.py"
        ).read_text(encoding="utf-8")
        expected_block = sync_shared.render_controller_common_block(
            common_groups, sync_shared.CONTROLLER_COMMON_GROUPS[ctrl]
        )
        assert expected_block in src, f"Selective controller_common drift in {ctrl}"

        tree = ast.parse(src, filename=ctrl)
        defined_fns = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        declared_groups = set(sync_shared.CONTROLLER_COMMON_GROUPS[ctrl])
        for gname, fn_names in group_defs.items():
            if gname in declared_groups:
                assert fn_names.issubset(defined_fns), (
                    f"{ctrl} missing helper(s) from declared group {gname!r}: {fn_names - defined_fns}"
                )
            else:
                leaked = fn_names & defined_fns
                assert not leaked, (
                    f"{ctrl} includes undeclared controller_common helper(s) from {gname!r}: {leaked}"
                )
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("cxas_shared", "proxy")), (
                    f"Internal import {node.module!r} leaked into {ctrl}"
                )

    # maps_static_url.py must import directly from proxy.polyline_utils with zero spliced block
    static_src = (
        CLOUDBANK_DIR / "proxy" / "src" / "proxy" / "maps_static_url.py"
    ).read_text(encoding="utf-8")
    assert sync_shared.POLYLINE_BEGIN not in static_src
    assert "from proxy.polyline_utils import" in static_src
    assert not (CLOUDBANK_DIR / "cxas_shared" / "polyline_utils.py").exists()

    # Deterministic regeneration: deleting assist_rewards python_code.py in an isolated copy
    # and running sync_shared.py --write must reproduce the checked-in file byte-for-byte.
    work_cb = tmp_path / "regen_cb"
    work_cb.mkdir()
    for subdir in ("shared", "cxas_shared", "cxas_app", "evals", "scripts"):
        shutil.copytree(CLOUDBANK_DIR / subdir, work_cb / subdir)
    shutil.copytree(CLOUDBANK_DIR / "proxy" / "src", work_cb / "proxy" / "src")

    target_rewards = (
        work_cb
        / "cxas_app"
        / "Cloudbank"
        / "tools"
        / "assist_rewards"
        / "python_function"
        / "python_code.py"
    )
    checked_in_bytes = (
        BUNDLE_DIR / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ).read_bytes()
    target_rewards.unlink()
    assert not target_rewards.exists()

    res = subprocess.run(
        [sys.executable, "scripts/sync_shared.py", "--write"],
        cwd=work_cb,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"{res.stdout}\n{res.stderr}"
    assert target_rewards.read_bytes() == checked_in_bytes


def _is_state_attr(node: ast.AST) -> bool:
    """Return True for direct context.state or callback_context.state expressions."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "state"
        and isinstance(node.value, ast.Name)
        and node.value.id in ("context", "callback_context")
    )


def _is_state_ref(node: ast.AST, aliases: set[str]) -> bool:
    """Return True when node refers directly to context/callback_context .state or an alias."""
    return _is_state_attr(node) or (isinstance(node, ast.Name) and node.id in aliases)


def _collect_state_aliases(fn_or_mod: ast.AST) -> set[str]:
    """Collect local variable names assigned directly or transitively from context/callback_context .state."""
    aliases: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in ast.walk(fn_or_mod):
            if isinstance(node, ast.Assign) and _is_state_ref(node.value, aliases):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id not in aliases:
                        aliases.add(tgt.id)
                        changed = True
            elif (
                isinstance(node, ast.AnnAssign)
                and node.value is not None
                and _is_state_ref(node.value, aliases)
                and isinstance(node.target, ast.Name)
                and node.target.id not in aliases
            ):
                aliases.add(node.target.id)
                changed = True
    return aliases


def _function_body_lines(fn: ast.FunctionDef) -> int:
    """Count non-docstring body lines for a top-level function definition."""
    assert fn.end_lineno is not None
    body_start = fn.body[0].lineno
    if (
        isinstance(fn.body[0], ast.Expr)
        and isinstance(fn.body[0].value, ast.Constant)
        and isinstance(fn.body[0].value.value, str)
        and len(fn.body) > 1
    ):
        body_start = fn.body[1].lineno
    return fn.end_lineno - body_start + 1


def _check_cxas_ast_violations(
    src: str,
    *,
    filename: str,
    is_controller: bool,
    tool_name: str,
    declared_vars: set[str],
    check_helper_size: bool = True,
) -> list[str]:
    """Return list of AST hygiene violations for a CXAS controller, callback, or shared file."""
    violations: list[str] = []
    tree = ast.parse(src, filename=filename)

    # Check function size discipline across all top-level FunctionDefs
    top_fns = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    for idx, fn in enumerate(top_fns):
        body_lines = _function_body_lines(fn)
        if is_controller and idx == 0 and fn.name == tool_name:
            if body_lines > 50:
                violations.append(
                    f"Controller entrypoint {fn.name} has {body_lines} body lines (> 50)"
                )
        elif check_helper_size and body_lines > 150:
            violations.append(
                f"Helper {fn.name} in {filename} has {body_lines} body lines (> 150)"
            )

    # Track session-state aliases per function scope (and module scope)
    scopes: list[ast.AST] = [*top_fns, tree]
    seen_nodes: set[int] = set()

    for scope in scopes:
        aliases = _collect_state_aliases(scope)
        for node in ast.walk(scope):
            nid = id(node)
            if nid in seen_nodes:
                continue
            # Avoid double-processing inner function nodes under module scope with wrong alias set
            if scope is tree and isinstance(node, ast.FunctionDef) and node in top_fns:
                continue
            seen_nodes.add(nid)

            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                violations.append(f"Banned __future__ import in {filename}")
            if isinstance(node, ast.FunctionDef) and node.name in ("_sget", "_iget"):
                violations.append(f"Banned state helper {node.name} in {filename}")
            if isinstance(node, ast.Attribute) and node.attr == "thought":
                violations.append(f"Banned .thought access in {filename}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in ("getattr", "hasattr", "_sget", "_iget"):
                    violations.append(
                        f"Banned dynamic reflection or state wrapper {node.func.id} in {filename}"
                    )

            # Targeted regex hygiene: allow machine formats (postcodes/ISO dates/clocks/hints),
            # ban regex matching on conversational utterances or yes/no confirmations.
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re"
                and node.func.attr in ("search", "match", "fullmatch", "findall", "compile")
            ):
                for arg in node.args:
                    if (
                        isinstance(arg, ast.Constant)
                        and isinstance(arg.value, str)
                        and _CONVERSATIONAL_REGEX_PATTERN_RE.search(arg.value)
                    ):
                        violations.append(
                            f"Banned conversational regex pattern {arg.value!r} in {filename}"
                        )
                    if (
                        isinstance(arg, ast.Name)
                        and arg.id in _CONVERSATIONAL_REGEX_TARGET_NAMES
                    ):
                        violations.append(
                            f"Banned regex on conversational target {arg.id!r} in {filename}"
                        )

            # Session-state-scoped .pop() ban (local dicts/lists may freely use .pop())
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "pop"
                and _is_state_ref(node.func.value, aliases)
            ):
                violations.append(f"Banned .pop() mutation on session state in {filename}")

            # Session-state-scoped del ban
            if isinstance(node, ast.Delete):
                for target in node.targets:
                    if isinstance(target, ast.Subscript) and _is_state_ref(
                        target.value, aliases
                    ):
                        violations.append(
                            f"Banned del subscript on session state in {filename}"
                        )

            # Session-state-scoped `= None` ban & literal private-state isolation (Assign + AnnAssign)
            assign_targets: list[ast.AST] = []
            assign_value: ast.AST | None = None
            if isinstance(node, ast.Assign):
                assign_targets = list(node.targets)
                assign_value = node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                assign_targets = [node.target]
                assign_value = node.value

            for target in assign_targets:
                if isinstance(target, ast.Subscript) and _is_state_ref(
                    target.value, aliases
                ):
                    if isinstance(assign_value, ast.Constant) and assign_value.value is None:
                        violations.append(
                            f"Banned session state = None assignment in {filename}"
                        )
                    if (
                        is_controller
                        and isinstance(target.slice, ast.Constant)
                        and isinstance(target.slice.value, str)
                    ):
                        key = target.slice.value
                        allowed = SHARED_STATE_KEYS | CONTROLLER_PRIVATE_STATE[tool_name]
                        if key not in declared_vars:
                            violations.append(f"Undeclared state key {key!r} in {tool_name}")
                        elif key not in allowed:
                            violations.append(
                                f"{tool_name} mutated foreign private state {key!r}"
                            )

    if tool_name in ("assist_savings", "assist_mortgages"):
        for node in ast.walk(tree):
            if isinstance(node, ast.Div):
                violations.append(f"Banned float '/' in {tool_name}")
            if isinstance(node, ast.Pow):
                violations.append(f"Banned '**' in {tool_name}")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "round"
            ):
                violations.append(f"Banned round() in {tool_name}")

    return violations


def test_ast_state_mutation_and_regex_hygiene_checker() -> None:
    """Positive/negative unit tests for alias-aware state mutation, helper size, and regex AST checks."""
    declared = {"target_agent", "everyday_state", "mortgage_state"}

    # Allowed: local dict .pop(), del, = None, and machine-format regex
    clean_src = """
import re
_POSTCODE_RE = re.compile(r"[A-Z]{1,2}\\d[A-Z\\d]? \\d[A-Z]{2}")

def helper(raw: str) -> dict:
    local = {"a": 1, "b": 2}
    local.pop("a", None)
    del local["b"]
    local["c"] = None
    return local
"""
    assert (
        _check_cxas_ast_violations(
            clean_src,
            filename="clean.py",
            is_controller=True,
            tool_name="assist_everyday_banking",
            declared_vars=declared,
        )
        == []
    )

    # Banned: direct context.state .pop(), del, = None, and foreign private state
    for bad_snippet, expected_msg in (
        ('def f():\n    context.state.pop("target_agent", None)\n', ".pop() mutation on session state"),
        ('def f():\n    del context.state["target_agent"]\n', "del subscript on session state"),
        ('def f():\n    context.state["target_agent"] = None\n', "session state = None"),
        ('def f():\n    st = callback_context.state\n    st.pop("target_agent", None)\n', ".pop() mutation on session state"),
        ('def f():\n    st: dict = context.state\n    del st["target_agent"]\n', "del subscript on session state"),
        ('def f():\n    s1 = context.state\n    s2 = s1\n    s2["target_agent"] = None\n', "session state = None"),
        ('def f():\n    st = context.state\n    st["mortgage_state"] = {}\n', "mutated foreign private state"),
        ('import re\ndef f(user_utterance: str):\n    return re.search(r"yes|no", user_utterance)\n', "conversational regex"),
    ):
        found = _check_cxas_ast_violations(
            bad_snippet,
            filename="bad.py",
            is_controller=True,
            tool_name="assist_everyday_banking",
            declared_vars=declared,
        )
        assert any(expected_msg in msg for msg in found), (bad_snippet, found)

    # Oversized helper (> 150 lines) fails size discipline
    oversized = "def huge():\n" + "".join("    x = 1\n" for _ in range(152))
    found_big = _check_cxas_ast_violations(
        oversized,
        filename="big.py",
        is_controller=False,
        tool_name="",
        declared_vars=declared,
    )
    assert any("> 150" in msg for msg in found_big)


def test_ast_safety_thin_entrypoints_math_and_private_state_isolation() -> None:
    """Enforce semantic bundle layout, thin entrypoints, helper size <= 150, and AST bans across bundle and shared code."""
    declared_vars = {
        v["name"]
        for v in json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))[
            "variableDeclarations"
        ]
    }

    for ctrl in CONTROLLER_NAMES:
        ctrl_path = BUNDLE_DIR / "tools" / ctrl / "python_function" / "python_code.py"
        assert ctrl_path.is_file(), f"Missing controller source for {ctrl}"
        tree = ast.parse(ctrl_path.read_text(encoding="utf-8"), filename=str(ctrl_path))
        fn_defs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
        assert fn_defs and fn_defs[0].name == ctrl, (
            f"First FunctionDef in {ctrl_path} must be {ctrl} (T004)"
        )

    fake_path = (
        BUNDLE_DIR
        / "tools"
        / "search_help"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    )
    assert fake_path.is_file(), "Missing search_help toolFakeConfig python_code.py"

    py_files = (
        sorted((BUNDLE_DIR / "tools").rglob("*.py"))
        + sorted((BUNDLE_DIR / "toolsets").rglob("*.py"))
        + sorted((BUNDLE_DIR / "agents").rglob("*.py"))
        + sorted((CLOUDBANK_DIR / "cxas_shared").rglob("*.py"))
    )
    assert py_files, "Expected bundle and shared Python files"

    all_violations: list[str] = []
    for py_path in py_files:
        src = py_path.read_text(encoding="utf-8")
        is_controller = "python_function" in py_path.parts
        tool_name = py_path.parts[-3] if is_controller else ""
        is_fake_block = "tool_fake_config" in py_path.parts
        all_violations.extend(
            _check_cxas_ast_violations(
                src,
                filename=str(py_path.relative_to(CLOUDBANK_DIR)),
                is_controller=is_controller,
                tool_name=tool_name,
                declared_vars=declared_vars,
                check_helper_size=not is_fake_block,
            )
        )
    assert not all_violations, "\n".join(all_violations)


def test_controller_docstrings_match_signatures(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify every controller's Google-style Args: docstring matches inspect.signature."""
    state = make_seeded_state("chloe", struct_fixtures)
    for ctrl in CONTROLLER_NAMES:
        ns = load_controller_namespace(ctrl, state)
        fn = ns[ctrl]
        params = set(inspect.signature(fn).parameters)
        doc = inspect.getdoc(fn) or ""
        assert "Args:" in doc and "\nReturns:" in doc, f"Malformed docstring in {ctrl}"
        for word in BANNED_ROUTING_WORDS:
            assert word not in doc.lower(), f"Banned word {word!r} in {ctrl} docstring"
        args_block = doc.split("Args:", 1)[1].split("\nReturns:", 1)[0]
        documented = set(re.findall(r"^ {4}(\w+):", args_block, flags=re.MULTILINE))
        assert documented == params, (
            f"Docstring Args mismatch in {ctrl}: {documented} != {params}"
        )


def test_instruction_examples_match_real_controller_outputs(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify every tool_outputs JSON in instruction.txt matches real Chloe output (mode-aware for rewards)."""
    state = make_seeded_state("chloe", struct_fixtures)
    r_ns = load_controller_namespace("route_banking_intent", state)
    e_ns = load_controller_namespace("assist_everyday_banking", state)
    s_ns = load_controller_namespace("assist_savings", state)
    m_ns = load_controller_namespace("assist_mortgages", state)

    e_ns["assist_everyday_banking"](query_type="overview", period="this_month")
    expected_by_agent: dict[str, list[dict[str, Any]]] = {
        "root_agent": [
            r_ns["route_banking_intent"](intent="GREETING", topic_hint="greeting"),
            r_ns["route_banking_intent"](
                intent="NAVIGATE_PROFILE", topic_hint="open profile"
            ),
        ],
        "everyday_banking_agent": [
            e_ns["assist_everyday_banking"](
                query_type="cancel_subscription",
                vendor_name="Netflix",
                anomaly_confirmed="yes",
            ),
            e_ns["assist_everyday_banking"](
                query_type="vendor",
                vendor_name="Tesco",
                period="this_month",
            ),
        ],
        "savings_agent": [
            s_ns["assist_savings"](
                query_type="projection", extra_monthly_amount=100.0
            ),
        ],
        "mortgage_agent": [
            m_ns["assist_mortgages"](
                query_type="overpayment_projection", monthly_overpayment=200.0
            ),
        ],
    }

    rew_inst_text = (BUNDLE_DIR / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
    )
    if _active_catalog_mode() == "sample_demo":
        rewards_expected: list[dict[str, Any]] = []
        for sec in _EXAMPLE_SECTION_RE.finditer(rew_inst_text):
            ex_state = make_seeded_state("chloe", struct_fixtures)
            ex_ns = load_controller_namespace("assist_rewards", ex_state)
            for turn in _EXAMPLE_TURN_RE.finditer(sec.group("body")):
                kwargs = _parse_example_kwargs(turn.group("args"))
                rewards_expected.append(ex_ns["assist_rewards"](**kwargs))
        assert len(rewards_expected) >= 3
        expected_by_agent["rewards_agent"] = rewards_expected
    else:
        pilot_examples = (
            CLOUDBANK_DIR / "cxas_shared" / "prompts" / "rewards_pilot_examples.txt"
        ).read_text(encoding="utf-8").strip()
        assert f"<examples>\n{pilot_examples}\n</examples>" in rew_inst_text

    block_re = re.compile(r"```tool_outputs\n(.*?)\n```", re.DOTALL)
    for agent, expected_list in expected_by_agent.items():
        inst = (BUNDLE_DIR / "agents" / agent / "instruction.txt").read_text(
            encoding="utf-8"
        )
        blocks = [json.loads(m.strip()) for m in block_re.findall(inst)]
        assert blocks == expected_list, f"Example output drift in {agent}/instruction.txt"


def test_fixtures_schema_unique_ids_single_anomaly_and_struct_floats(
    raw_fixtures: dict[str, dict[str, Any]],
    struct_fixtures: dict[str, dict[str, Any]],
    snapshot_schema: dict[str, Any],
) -> None:
    """Validate all 4 persona fixtures against schema, uniqueness, and Struct float coercion."""
    for pid in PERSONA_IDS:
        raw = raw_fixtures[pid]
        jsonschema.validate(instance=raw, schema=snapshot_schema)

        txns = raw["transactions"]
        ids = [t["id"] for t in txns]
        assert len(ids) == len(set(ids)), f"Duplicate transaction IDs in {pid}.json"

        m0_anomalies = [t for t in txns if t["month_offset"] == 0 and t.get("is_anomaly")]
        other_anomalies = [
            t for t in txns if t["month_offset"] != 0 and t.get("is_anomaly")
        ]
        assert (
            len(m0_anomalies) == 1
        ), f"{pid}.json must have exactly 1 month_offset=0 anomaly"
        assert other_anomalies == [], f"{pid}.json must have 0 historical anomalies"

        coerced = struct_fixtures[pid]
        assert isinstance(coerced["accounts"]["current"]["balance_pence"], float)
        assert isinstance(coerced["transactions"][0]["amount_pence"], float)


_STANDARD_COMMON_KEYS = frozenset(
    {"persona_id", "first_name", "demo_date", "time_of_day", "customer_snapshot"}
)


def _load_agent_tools_map() -> dict[str, set[str]]:
    """Map each CXAS agent name to the set of tool names declared in its manifest."""
    return {
        name: set(
            json.loads(
                (BUNDLE_DIR / "agents" / name / f"{name}.json").read_text(encoding="utf-8")
            ).get("tools")
            or []
        )
        for name in AGENT_NAMES
    }


def _validate_tool_call_signature_and_literals(
    action: str,
    fn: Any,
    raw_args: dict[str, Any],
    call_kwargs: dict[str, Any],
    context_label: str,
) -> None:
    """Validate golden tool arguments against inspect.signature and Literal type annotations."""
    sig = inspect.signature(fn)
    type_hints = get_type_hints(fn)
    unknown_args = set(raw_args) - set(sig.parameters)
    assert not unknown_args, (
        f"Unknown argument(s) {sorted(unknown_args)} for {action} in {context_label}"
    )
    sig.bind(**call_kwargs)
    for arg_name, raw_val in raw_args.items():
        if isinstance(raw_val, dict) and "$matchType" in raw_val:
            continue
        hint = type_hints.get(arg_name)
        if get_origin(hint) is Literal:
            allowed = get_args(hint)
            assert any(
                raw_val == opt and type(raw_val) is type(opt) for opt in allowed
            ), (
                f"Invalid Literal value {raw_val!r} for {action}({arg_name}=...) "
                f"in {context_label}; allowed={allowed!r}"
            )


def _replay_golden_conversation(
    conv: dict[str, Any],
    common: dict[str, Any],
    struct_fixtures: dict[str, dict[str, Any]],
    declared_vars: set[str],
    agent_tools_map: dict[str, set[str]],
    source_name: str,
) -> list[dict[str, Any]]:
    """Replay a golden conversation strictly checking active agent, Literal args, and transfers."""
    pid = str(common["persona_id"])
    sp = conv.get("session_parameters") or {}
    assert "persona_id" not in sp or sp["persona_id"] == pid
    assert "customer_snapshot" not in sp
    assert set(sp.keys()) <= declared_vars

    replay_state = make_seeded_state(
        pid,
        struct_fixtures,
        demo_date=common["demo_date"],
        time_of_day=common["time_of_day"],
    )
    for k, v in common.items():
        if k not in _STANDARD_COMMON_KEYS:
            replay_state[k] = roundtrip_protobuf_struct(v) if isinstance(v, dict) else v
    for k, v in sp.items():
        replay_state[k] = roundtrip_protobuf_struct(v) if isinstance(v, dict) else v

    ctrls = {
        name: load_controller_namespace(name, replay_state)[name]
        for name in CONTROLLER_NAMES
    }
    active_agent = "root_agent"
    turn_states: list[dict[str, Any]] = []

    for turn_idx, turn in enumerate(conv["turns"], start=1):
        ctx_label = f"{source_name}:{conv['conversation']} turn {turn_idx}"
        turn_vars = turn.get("variables") or {}
        assert set(turn_vars.keys()) <= declared_vars, (
            f"Undeclared turn variables {set(turn_vars) - declared_vars} in {ctx_label}"
        )
        for k, v in turn_vars.items():
            replay_state[k] = roundtrip_protobuf_struct(v) if isinstance(v, dict) else v

        last_action_text = ""
        last_query_type = ""
        for tc in turn.get("tool_calls", []):
            action = tc["action"]
            raw_args = tc.get("args") or {}
            if action == "transfer_to_agent":
                declared_target = raw_args.get("agent") or tc.get("agent") or ""
                assert declared_target in AGENT_NAMES, (
                    f"Unknown transfer_to_agent target {declared_target!r} in {ctx_label}"
                )
                staged_target = replay_state.get("target_agent") or ""
                assert staged_target == declared_target, (
                    f"Declared transfer_to_agent({declared_target!r}) did not match "
                    f"staged target_agent={staged_target!r} in {ctx_label}"
                )
                replay_state["target_agent"] = ""
                active_agent = declared_target
                continue
            if action == "end_session":
                assert not replay_state.get("target_agent"), (
                    f"end_session declared while target_agent="
                    f"{replay_state.get('target_agent')!r} was still staged in {ctx_label}"
                )
                assert replay_state.get("call_complete") == "true", (
                    f"end_session declared without call_complete=true in {ctx_label}"
                )
                replay_state["call_complete"] = "released"
                continue

            assert action in ctrls, f"Unknown controller tool {action!r} in {ctx_label}"
            assert action in agent_tools_map[active_agent], (
                f"Tool {action!r} is not owned by active agent {active_agent!r} in {ctx_label}"
            )
            assert not replay_state.get("target_agent"), (
                f"Tool {action!r} invoked while target_agent="
                f"{replay_state.get('target_agent')!r} remained unconsumed in {ctx_label}"
            )
            call_kwargs = {
                k: ("" if isinstance(v, dict) and "$matchType" in v else v)
                for k, v in raw_args.items()
            }
            _validate_tool_call_signature_and_literals(
                action, ctrls[action], raw_args, call_kwargs, ctx_label
            )
            last_query_type = str(call_kwargs.get("query_type") or "")
            out = ctrls[action](**call_kwargs)
            last_action_text = _DIAG_SUFFIX_RE.sub("", out["agent_action"]).strip()

        assert not replay_state.get("target_agent"), (
            f"Turn ended with unconsumed staged target_agent="
            f"{replay_state.get('target_agent')!r} in {ctx_label}"
        )

        agent_field = turn["agent"]
        expected_spoken = agent_field[-1] if isinstance(agent_field, list) else agent_field
        if last_query_type != "cancel_subscription":
            assert expected_spoken == last_action_text, f"Golden text drift in {ctx_label}"

        turn_states.append(copy.deepcopy(replay_state))

    return turn_states


def test_goldens_and_simulations_integrity(
    raw_fixtures: dict[str, dict[str, Any]],
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify verbatim fixture parity in goldens and simulations, step order, and mode-aware speech match."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    declared_vars = {v["name"] for v in app_cfg["variableDeclarations"]}
    agent_tools_map = _load_agent_tools_map()
    is_sample_demo = _active_catalog_mode() == "sample_demo"

    golden_files = sorted(GOLDENS_DIR.glob("*.yaml"))
    assert len(golden_files) >= 5, "Expected 4 persona golden YAMLs plus rewards_journeys.yaml"
    assert (GOLDENS_DIR / "rewards_journeys.yaml").is_file()

    seen_personas: set[str] = set()
    eval_utils = EvalUtils.__new__(EvalUtils)
    eval_utils.app_name = "projects/test-proj/locations/eu/apps/cloudbank"
    eval_utils.tool_map, eval_utils.agent_map = run_golden_evals._load_local_bundle_maps(
        BUNDLE_DIR, eval_utils.app_name
    )
    eval_utils._process_dataset_turn = types.MethodType(
        run_golden_evals.build_ordered_turn_steps, eval_utils
    )

    rewards_turn_states_by_conv: dict[str, list[dict[str, Any]]] = {}
    saw_add_stop_turn = False
    saw_stop_count_4_turn = False

    for gf in golden_files:
        data = yaml.safe_load(gf.read_text(encoding="utf-8"))
        common = data["common_session_parameters"]
        assert set(common.keys()) <= declared_vars
        pid = common["persona_id"]
        assert pid in PERSONA_IDS, f"Unknown persona_id {pid!r} in {gf.name}"
        seen_personas.add(pid)
        assert common["demo_date"] == "2026-11-24"
        assert common["first_name"] == raw_fixtures[pid]["user"]["first_name"]
        assert common["customer_snapshot"] == raw_fixtures[pid], (
            f"customer_snapshot in {gf.name} drifted from {pid}.json"
        )

        stock_sample_demo_rewards_goldens = {
            "rewards_nearby_filter_and_source_journey",
            "rewards_weekend_itinerary_override_and_everyday_pivot_journey",
            "rewards_browser_location_out_of_area_and_spoke_pivots_journey",
            "rewards_lunch_dinner_briefing_and_afternoon_upsell_journey",
        }
        for conv in data["conversations"]:
            conv_name = str(conv["conversation"])
            conv_tags = set(conv.get("tags") or [])
            if conv_name in stock_sample_demo_rewards_goldens:
                assert "sample_demo_only" in conv_tags, (
                    f"Stock sample_demo journey {conv_name!r} in {gf.name} must be tagged sample_demo_only"
                )
            if gf.name == "rewards_journeys.yaml":
                for t in conv["turns"]:
                    for tc in t.get("tool_calls") or []:
                        if tc.get("action") == "assist_rewards":
                            t_args = tc.get("args") or {}
                            if t_args.get("query_type") == "add_itinerary_stop":
                                saw_add_stop_turn = True
                            if t_args.get("stop_count") == "4":
                                saw_stop_count_4_turn = True

            if "sample_demo_only" in conv_tags and not is_sample_demo:
                continue

            turn_states = _replay_golden_conversation(
                conv,
                common,
                struct_fixtures,
                declared_vars,
                agent_tools_map,
                gf.name,
            )
            if gf.name == "rewards_journeys.yaml":
                rewards_turn_states_by_conv[conv_name] = turn_states

        compiled = eval_utils.load_golden_evals_from_yaml(str(gf))
        assert compiled, f"No evaluations compiled from {gf.name}"
        for ev in compiled:
            turns = ev["golden"]["turns"]
            assert turns
            for turn in turns:
                kinds = [
                    next(iter(step.get("expectation", {})))
                    for step in turn["steps"]
                    if "expectation" in step
                ]
                if "agentTransfer" in kinds and "agentResponse" in kinds:
                    assert kinds.index("agentTransfer") < kinds.index("agentResponse"), (
                        f"agentResponse preceded agentTransfer in {gf.name}:{ev['displayName']}"
                    )

    assert saw_add_stop_turn, "rewards_journeys.yaml must include an add_itinerary_stop golden turn"
    assert saw_stop_count_4_turn, "rewards_journeys.yaml must include a stop_count='4' golden turn"

    if is_sample_demo:
        conv2_states = rewards_turn_states_by_conv[
            "rewards_weekend_itinerary_override_and_everyday_pivot_journey"
        ]
        assert conv2_states[2]["everyday_state"]["pending_anomaly_vendor"] == "Netflix"
        assert conv2_states[3]["handoff_context"] == {}
        assert conv2_states[3]["everyday_state"]["pending_anomaly_vendor"] == ""
        assert conv2_states[3]["everyday_state"]["pending_redirect_offer"] == {}

        conv3_states = rewards_turn_states_by_conv[
            "rewards_browser_location_out_of_area_and_spoke_pivots_journey"
        ]
        assert conv3_states[5]["handoff_context"] == {}
        assert conv3_states[5]["mortgage_state"] == {}

    assert seen_personas == set(PERSONA_IDS)

    seen_sim_personas: set[str] = set()
    sim_names: set[str] = set()
    sim_files = sorted(SIMULATIONS_DIR.glob("*.yaml"))
    assert sim_files, "Expected SimulationEvals YAML under evals/simulations/"
    sample_demo_sim_names = {
        "sim_chloe_local_rewards_nearby_and_source",
        "sim_sarah_weekend_high_street_champion_and_pivot",
    }
    stock_pilot_active_sim_names = {
        "sim_chloe_hero_spending_to_savings_and_mortgage",
        "sim_tom_renter_borrowing_to_first_home_deposit",
        "sim_sarah_overpayment_exceeds_erc_allowance",
        "sim_david_remortgage_renewal_and_family_reserve",
        "sim_fca_vulnerability_guardrail_positive_distress",
        "sim_fca_vulnerability_guardrail_negative_ordinary_budgeting",
        "sim_prompt_security_guardrail_blocks_jailbreak",
        "sim_model_safety_guardrail_blocks_harmful_request",
    }
    for sf in sim_files:
        sdata = yaml.safe_load(sf.read_text(encoding="utf-8"))
        assert sdata.get("evals"), f"Empty evals in {sf.name}"
        for item in sdata["evals"]:
            name = str(item.get("name") or "")
            sim_names.add(name)
            assert item.get("tags"), f"Missing tags in {sf.name}:{name}"
            assert item.get("steps"), f"Missing steps in {sf.name}:{name}"
            assert item.get("expectations"), f"Missing expectations in {sf.name}:{name}"
            sim_sp = item.get("session_parameters") or {}
            assert set(sim_sp.keys()) <= declared_vars, (
                f"Undeclared session_parameters in {sf.name}:{name}"
            )
            sim_pid = sim_sp.get("persona_id")
            assert sim_pid in PERSONA_IDS, f"Missing/unknown persona_id in {sf.name}:{name}"
            seen_sim_personas.add(sim_pid)
            assert sim_sp.get("demo_date") == "2026-11-24"
            assert sim_sp.get("first_name") == raw_fixtures[sim_pid]["user"]["first_name"]
            assert sim_sp.get("customer_snapshot") == raw_fixtures[sim_pid], (
                f"Simulation customer_snapshot in {sf.name}:{name} drifted from {sim_pid}.json"
            )
            if name in sample_demo_sim_names:
                assert "sample_demo_only" in item["tags"], (
                    f"Checked-in sample_demo rewards simulation {name!r} must declare sample_demo_only tag"
                )
    assert seen_sim_personas == set(PERSONA_IDS)
    assert sample_demo_sim_names <= sim_names, (
        f"Missing stock sample_demo simulation(s): {sorted(sample_demo_sim_names - sim_names)}"
    )
    assert stock_pilot_active_sim_names <= sim_names, (
        f"Missing stock pilot-active simulation(s): {sorted(stock_pilot_active_sim_names - sim_names)}"
    )


def test_golden_replay_rejects_invalid_literals_transfers_and_wrong_agent_tools(
    raw_fixtures: dict[str, dict[str, Any]],
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Negative tests proving golden replay fails loudly on invalid intents, targets, or agent ownership."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    declared_vars = {v["name"] for v in app_cfg["variableDeclarations"]}
    agent_tools_map = _load_agent_tools_map()
    common = {
        "persona_id": "chloe",
        "first_name": "Chloe",
        "demo_date": "2026-11-24",
        "time_of_day": "afternoon",
        "customer_snapshot": raw_fixtures["chloe"],
    }

    invalid_intent_conv = {
        "conversation": "bad_intent",
        "turns": [
            {
                "user": "Where can I use rewards?",
                "tool_calls": [
                    {"action": "route_banking_intent", "args": {"intent": "LOCAL_REWARDS"}},
                    {"action": "transfer_to_agent", "args": {"agent": "rewards_agent"}},
                    {"action": "assist_rewards", "args": {"query_type": "source_info"}},
                ],
                "agent": ["# silent", "irrelevant"],
            }
        ],
    }
    with pytest.raises(AssertionError, match="Invalid Literal value"):
        _replay_golden_conversation(
            invalid_intent_conv, common, struct_fixtures, declared_vars, agent_tools_map, "neg.yaml"
        )

    mismatched_target_conv = {
        "conversation": "bad_target",
        "turns": [
            {
                "user": "Check my savings.",
                "tool_calls": [
                    {"action": "route_banking_intent", "args": {"intent": "SAVINGS"}},
                    {"action": "transfer_to_agent", "args": {"agent": "rewards_agent"}},
                    {"action": "assist_rewards", "args": {"query_type": "source_info"}},
                ],
                "agent": ["# silent", "irrelevant"],
            }
        ],
    }
    with pytest.raises(AssertionError, match="did not match staged target_agent"):
        _replay_golden_conversation(
            mismatched_target_conv,
            common,
            struct_fixtures,
            declared_vars,
            agent_tools_map,
            "neg.yaml",
        )

    unstaged_transfer_conv = {
        "conversation": "unstaged_transfer",
        "turns": [
            {
                "user": "Hello",
                "tool_calls": [
                    {"action": "route_banking_intent", "args": {"intent": "GREETING"}},
                    {"action": "transfer_to_agent", "args": {"agent": "rewards_agent"}},
                ],
                "agent": ["# silent", "irrelevant"],
            }
        ],
    }
    with pytest.raises(AssertionError, match="did not match staged target_agent"):
        _replay_golden_conversation(
            unstaged_transfer_conv,
            common,
            struct_fixtures,
            declared_vars,
            agent_tools_map,
            "neg.yaml",
        )

    wrong_agent_tool_conv = {
        "conversation": "wrong_agent_tool",
        "turns": [
            {
                "user": "Where do those offers come from?",
                "tool_calls": [
                    {"action": "assist_rewards", "args": {"query_type": "source_info"}},
                ],
                "agent": "irrelevant",
            }
        ],
    }
    with pytest.raises(AssertionError, match="is not owned by active agent"):
        _replay_golden_conversation(
            wrong_agent_tool_conv,
            common,
            struct_fixtures,
            declared_vars,
            agent_tools_map,
            "neg.yaml",
        )

    dangling_transfer_conv = {
        "conversation": "dangling_transfer",
        "turns": [
            {
                "user": "Show local rewards.",
                "tool_calls": [
                    {"action": "route_banking_intent", "args": {"intent": "REWARDS"}},
                ],
                "agent": "irrelevant",
            }
        ],
    }
    with pytest.raises(AssertionError, match="unconsumed staged target_agent"):
        _replay_golden_conversation(
            dangling_transfer_conv,
            common,
            struct_fixtures,
            declared_vars,
            agent_tools_map,
            "neg.yaml",
        )

    unknown_arg_conv = {
        "conversation": "unknown_arg",
        "turns": [
            {
                "user": "Show local rewards.",
                "tool_calls": [
                    {"action": "route_banking_intent", "args": {"intent": "REWARDS", "bogus": 1}},
                ],
                "agent": "irrelevant",
            }
        ],
    }
    with pytest.raises(AssertionError, match="Unknown argument"):
        _replay_golden_conversation(
            unknown_arg_conv, common, struct_fixtures, declared_vars, agent_tools_map, "neg.yaml"
        )


def test_golden_replay_seeds_common_location_and_handles_turn_clear(
    tmp_path: Path,
    raw_fixtures: dict[str, dict[str, Any]],
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify _replay_golden_conversation + build_ordered_turn_steps preserve common extras and turn clears."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    declared_vars = {v["name"] for v in app_cfg["variableDeclarations"]}
    agent_tools_map = _load_agent_tools_map()

    # Compute exact expected replies against active bundle without hardcoding catalogue names
    probe_state = make_seeded_state("chloe", struct_fixtures)
    probe_state["customer_location"] = {
        "lat": 57.1497,
        "lng": -2.0943,
        "source": "browser",
        "clear_override_id": "common-aberdeen-1",
        "grant_id": 1,
    }
    probe_ns = load_controller_namespace("assist_rewards", probe_state)
    t1_reply = _DIAG_SUFFIX_RE.sub(
        "",
        probe_ns["assist_rewards"](
            query_type="nearby_offers", categories="all", day_preference="saturday"
        )["agent_action"],
    ).strip()
    probe_state["customer_location"] = {}
    t2_reply = _DIAG_SUFFIX_RE.sub(
        "",
        probe_ns["assist_rewards"](
            query_type="nearby_offers", categories="all", day_preference="saturday"
        )["agent_action"],
    ).strip()

    sample_yaml = (
        "common_session_parameters:\n"
        '  persona_id: "chloe"\n'
        '  first_name: "Chloe"\n'
        '  demo_date: "2026-11-24"\n'
        '  time_of_day: "afternoon"\n'
        "  customer_location:\n"
        "    lat: 57.1497\n"
        "    lng: -2.0943\n"
        '    source: "browser"\n'
        '    clear_override_id: "common-aberdeen-1"\n'
        "    grant_id: 1\n"
        "  customer_snapshot: {}\n"
        "\n"
        "conversations:\n"
        '  - conversation: "common_location_and_turn_clear"\n'
        "    turns:\n"
        '      - user: "Where can I get my local discount nearby this Saturday?"\n'
        "        tool_calls:\n"
        "          - action: route_banking_intent\n"
        "            args:\n"
        '              intent: "REWARDS"\n'
        "          - action: transfer_to_agent\n"
        "            args:\n"
        '              agent: "rewards_agent"\n'
        "          - action: assist_rewards\n"
        "            args:\n"
        '              query_type: "nearby_offers"\n'
        '              categories: "all"\n'
        '              day_preference: "saturday"\n'
        "        agent:\n"
        '          - "# silent"\n'
        f"          - {json.dumps(t1_reply, ensure_ascii=False)}\n"
        '      - user: "Try my default city this Saturday."\n'
        "        variables:\n"
        "          customer_location: {}\n"
        "        tool_calls:\n"
        "          - action: assist_rewards\n"
        "            args:\n"
        '              query_type: "nearby_offers"\n'
        '              categories: "all"\n'
        '              day_preference: "saturday"\n'
        f"        agent: {json.dumps(t2_reply, ensure_ascii=False)}\n"
    )
    with_snap = sync_shared._rewrite_yaml_session_blocks(
        sample_yaml, "common_session_parameters", raw_fixtures
    )
    parsed = yaml.safe_load(with_snap)
    conv = parsed["conversations"][0]

    tmp_yaml = tmp_path / "common_location_clear.yaml"
    tmp_yaml.write_text(with_snap, encoding="utf-8")
    eval_utils = EvalUtils.__new__(EvalUtils)
    eval_utils.app_name = "projects/test-proj/locations/eu/apps/cloudbank"
    eval_utils.tool_map, eval_utils.agent_map = run_golden_evals._load_local_bundle_maps(
        BUNDLE_DIR, eval_utils.app_name
    )
    eval_utils._process_dataset_turn = types.MethodType(
        run_golden_evals.build_ordered_turn_steps, eval_utils
    )
    compiled = eval_utils.load_golden_evals_from_yaml(str(tmp_yaml))
    assert len(compiled) == 1
    c_turns = compiled[0]["golden"]["turns"]
    assert c_turns[0]["steps"][0]["userInput"]["variables"]["customer_location"]["lat"] == 57.1497
    assert c_turns[1]["steps"][0]["userInput"]["variables"]["customer_location"] == {}

    turn_states = _replay_golden_conversation(
        conv,
        parsed["common_session_parameters"],
        struct_fixtures,
        declared_vars,
        agent_tools_map,
        "common_location_clear.yaml",
    )
    assert turn_states[0]["customer_location"]["clear_override_id"] == "common-aberdeen-1"
    assert turn_states[0]["ui_view_state"]["rewards_location_source"] == "browser"
    assert turn_states[1]["customer_location"] == {}
    assert turn_states[1]["ui_view_state"]["rewards_location_source"] == "persona"


def test_sync_shared_swaps_static_rewards_examples_by_catalog_mode() -> None:
    """Verify static <examples> splicing selects sample_demo vs partner_pilot files cleanly."""
    template = "<role>Rewards</role>\n\n<examples>\nOLD\n</examples>\n"
    sample_out = sync_shared._sync_rewards_instruction_examples(template, "sample_demo")
    pilot_out = sync_shared._sync_rewards_instruction_examples(template, "partner_pilot")
    assert "Piccadilly Records" in sample_out
    assert "Piccadilly Records" not in pilot_out
    assert "Market Street Coffee" in pilot_out
    with pytest.raises(RuntimeError, match="Missing <examples>"):
        sync_shared._sync_rewards_instruction_examples("<role>No examples</role>", "sample_demo")


_MODALITY_MARKER_RE = re.compile(
    r"\{@(?P<action>start|end)Modality(?P<mod>VOICE|TEXT)\}"
)
_INLINE_AUDIO_TAG_RE = re.compile(
    r"<(?:prosody\b[^>]*|[a-z][a-z -]{1,25})>", re.IGNORECASE
)


def _parse_modality_views(raw_text: str) -> tuple[str, str]:
    """Validate single-stack non-nested VOICE/TEXT markers and return (voice_view, text_view)."""
    active: str | None = None
    voice_parts: list[str] = []
    text_parts: list[str] = []
    cursor = 0
    for m in _MODALITY_MARKER_RE.finditer(raw_text):
        chunk = raw_text[cursor : m.start()]
        if active is None:
            voice_parts.append(chunk)
            text_parts.append(chunk)
        elif active == "VOICE":
            voice_parts.append(chunk)
        else:
            text_parts.append(chunk)

        action = m.group("action")
        mod = m.group("mod")
        if action == "start":
            assert active is None, (
                f"Nested or cross-modality marker {{@startModality{mod}}} inside {active}"
            )
            active = mod
        else:
            assert active == mod, (
                f"Mismatched {{@endModality{mod}}} while active modality is {active}"
            )
            active = None
        cursor = m.end()

    assert active is None, f"Unclosed {{@startModality{active}}}"
    tail = raw_text[cursor:]
    voice_parts.append(tail)
    text_parts.append(tail)
    return "".join(voice_parts), "".join(text_parts)


def _find_non_structural_audio_tags(text: str) -> list[str]:
    """Return every non-structural inline angle-bracket tag outside tool_outputs JSON."""
    structural_heads = set(audit_agent.STRUCTURAL_XML_TAGS)
    cleaned = re.sub(r"```tool_outputs\n.*?\n```", "", text, flags=re.DOTALL)
    found: list[str] = []
    for match in _INLINE_AUDIO_TAG_RE.finditer(cleaned):
        raw_tag = match.group(0)
        head = raw_tag[1:-1].strip().split()[0].lower()
        if head not in structural_heads:
            found.append(raw_tag)
    return found


def _extract_pre_call_turns(view_text: str) -> list[tuple[str, str, str]]:
    """Return (pre_text, tool_name, raw_args) for each [model] turn invoking a tool."""
    ex_start = view_text.find("<examples>")
    ex_end = view_text.find("</examples>")
    assert ex_start != -1 and ex_end > ex_start
    examples = view_text[ex_start:ex_end]
    turns: list[tuple[str, str, str]] = []
    for block in re.split(
        r"(?m)^(?=\[(?:user|model)\]|End example|EXAMPLE \d+:)", examples
    ):
        if not block.startswith("[model]"):
            continue
        tc = re.search(
            r"```tool_code\n(?P<tool>\w+)\((?P<args>[^\n]*)\)\n```", block
        )
        if tc is None:
            continue
        pre = block[len("[model]") : tc.start()].strip()
        turns.append((pre, tc.group("tool"), tc.group("args")))
    return turns


def test_modality_marker_nesting_and_global_voice_text_isolation() -> None:
    """Verify single-stack modality parser rejects cross-nesting and global prompt isolates VOICE vs TEXT."""
    with pytest.raises(AssertionError, match="Nested or cross-modality"):
        _parse_modality_views(
            "{@startModalityVOICE}hi{@startModalityTEXT}nested{@endModalityTEXT}{@endModalityVOICE}"
        )
    with pytest.raises(AssertionError, match="Mismatched"):
        _parse_modality_views("{@startModalityVOICE}hi{@endModalityTEXT}")

    global_raw = (BUNDLE_DIR / "global_instruction.txt").read_text(encoding="utf-8")
    global_voice, global_text = _parse_modality_views(global_raw)
    assert _find_non_structural_audio_tags(global_text) == []
    assert "CAPITAL letters" not in global_voice
    assert '<instruction id="text normalization for speech">' in global_voice
    assert "Scope:" in global_voice
    assert '<instruction id="text normalization for speech">' not in global_text
    assert "Scope:" not in global_text
    assert "per spoken segment" in global_voice
    assert '<prosody rate="100%"><positive>' not in global_voice
    assert "£17,849.18" not in global_voice
    assert "[Diagnosis context: Pronunciation:" in global_voice
    assert "Preserve short bulleted lists" not in global_text

    # Hardcoded sample venue names must not live in global_instruction.txt (owned by merchant metadata)
    for hardcoded_venue in ("UNITOM", "HOME Manchester", "Siop Shop"):
        assert hardcoded_venue not in global_raw, (
            f"Hardcoded venue {hardcoded_venue!r} must not appear in global_instruction.txt"
        )
    for required_term in ("AER", "ERC", "TfGM Metrolink"):
        assert required_term in global_voice, f"Missing {required_term!r} in global VOICE view"
    for banned in BANNED_ROUTING_WORDS:
        assert banned not in global_text.lower()
        assert banned not in global_voice.lower()


def test_all_agent_instructions_isolate_text_and_voice_pre_call_pacing(
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify zero tags/pre-call filler in TEXT, allowlisted pre-call pacing in VOICE, and voice-only tool docstrings."""
    approved_pre_call_queries: dict[str, set[str]] = {
        "root_agent": set(),
        "everyday_banking_agent": {"cancel_subscription"},
        "savings_agent": set(),
        "mortgage_agent": set(),
        "rewards_agent": {
            "nearby_offers",
            "weekend_itinerary",
            "add_itinerary_stop",
            "merchant_details",
        },
    }
    observed_voice_pre_calls: dict[str, list[str]] = {a: [] for a in AGENT_NAMES}

    for agent in AGENT_NAMES:
        raw = (BUNDLE_DIR / "agents" / agent / "instruction.txt").read_text(encoding="utf-8")
        voice_view, text_view = _parse_modality_views(raw)

        for banned in BANNED_ROUTING_WORDS:
            assert banned not in text_view.lower(), f"Banned word {banned!r} in {agent} TEXT"
            assert banned not in voice_view.lower(), f"Banned word {banned!r} in {agent} VOICE"

        assert _find_non_structural_audio_tags(text_view) == [], f"Audio tag leaked into {agent} TEXT"
        text_turns = _extract_pre_call_turns(text_view)
        assert text_turns, f"No example tool calls found in {agent} TEXT view"
        for pre_text, tool_name, _ in text_turns:
            assert pre_text == "", (
                f"Pre-call filler leaked into {agent} TEXT view before {tool_name}: {pre_text!r}"
            )

        voice_turns = _extract_pre_call_turns(voice_view)
        assert voice_turns, f"No example tool calls found in {agent} VOICE view"
        for pre_text, tool_name, raw_args in voice_turns:
            if not pre_text:
                continue
            kwargs = _parse_example_kwargs(raw_args)
            qtype = str(kwargs.get("query_type") or "")
            if qtype == "" and agent == "rewards_agent" and kwargs.get("categories"):
                qtype = "nearby_offers"
            assert qtype in approved_pre_call_queries[agent], (
                f"Unapproved voice pre-call pacing on {agent} {tool_name}(query_type={qtype!r})"
            )
            observed_voice_pre_calls[agent].append(qtype)

    assert observed_voice_pre_calls["root_agent"] == []
    assert observed_voice_pre_calls["savings_agent"] == []
    assert observed_voice_pre_calls["mortgage_agent"] == []
    assert observed_voice_pre_calls["everyday_banking_agent"] == ["cancel_subscription"]
    assert observed_voice_pre_calls["rewards_agent"]
    assert set(observed_voice_pre_calls["rewards_agent"]).issubset(
        {"nearby_offers", "weekend_itinerary", "add_itinerary_stop", "merchant_details"}
    )

    state = make_seeded_state("chloe", struct_fixtures)
    for ctrl in ("assist_everyday_banking", "assist_rewards"):
        doc = (inspect.getdoc(load_controller_namespace(ctrl, state)[ctrl]) or "").lower()
        assert "in voice mode only" in doc, f"{ctrl} docstring missing voice-only pacing qualifier"
        assert "text-mode turns" in doc, f"{ctrl} docstring missing silent text-mode rule"


def test_mortgage_agent_voice_example_orders_dense_figure_pace_reset() -> None:
    """Verify mortgage_agent Example 1 post-tool VOICE opens at 90% and resets to 100% before disclosure."""
    raw = (BUNDLE_DIR / "agents" / "mortgage_agent" / "instruction.txt").read_text(encoding="utf-8")
    voice_view, text_view = _parse_modality_views(raw)
    post_tool_re = re.compile(
        r"```tool_outputs\n.*?\n```\n\[model\]\n(?P<reply>.*?)\nEnd example",
        re.DOTALL,
    )
    v_match = post_tool_re.search(voice_view)
    t_match = post_tool_re.search(text_view)
    assert v_match is not None and t_match is not None
    v_reply = v_match.group("reply").strip()
    t_reply = t_match.group("reply").strip()

    canonical_disclaimer = (
        "these figures are an indicative illustration only and not personalised mortgage advice"
    )
    assert v_reply.startswith('<prosody rate="90%"><warm> ')
    reset_idx = v_reply.find('<prosody rate="100%">')
    disc_idx = v_reply.lower().find(canonical_disclaimer)
    assert reset_idx > 0 and disc_idx > reset_idx
    assert _find_non_structural_audio_tags(t_reply) == []
    assert canonical_disclaimer in t_reply.lower()


def test_rewards_agent_modality_constraints_word_budget_and_example_parity() -> None:
    """Verify rewards_agent stays < 1500 words, keeps clean VOICE/TEXT constraints, and matches stripped agent_action."""
    rew_raw = (BUNDLE_DIR / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
    )
    assert len(rew_raw.split()) < 1500, (
        f"rewards_agent/instruction.txt has {len(rew_raw.split())} words (target < 1500)"
    )

    c_start = rew_raw.index("<constraints>")
    c_end = rew_raw.index("</constraints>")
    constraints_raw = rew_raw[c_start:c_end]
    voice_constraints_blocks = re.findall(
        r"\{@startModalityVOICE\}\n(.*?)\n\{@endModalityVOICE\}",
        constraints_raw,
        flags=re.DOTALL,
    )
    text_constraints_blocks = re.findall(
        r"\{@startModalityTEXT\}\n(.*?)\n\{@endModalityTEXT\}",
        constraints_raw,
        flags=re.DOTALL,
    )
    assert len(voice_constraints_blocks) == 1 and len(text_constraints_blocks) == 1
    v_constraints = voice_constraints_blocks[0]

    pacing_line = next(
        (line for line in v_constraints.splitlines() if "ONLY before a live" in line),
        "",
    )
    assert pacing_line, "Missing voice pre-call pacing constraint line in rewards_agent"
    allow_clause, _, silent_clause = pacing_line.partition("Keep pre-call speech silent on")
    assert silent_clause, "Missing silent pre-call clause in rewards_agent VOICE constraints"
    for allowed in ("nearby_offers", "weekend_itinerary", "add_itinerary_stop", "merchant_details"):
        assert allowed in allow_clause, (
            f"Missing {allowed!r} in rewards_agent voice pre-call allowlist clause"
        )
    assert "add_itinerary_stop" not in silent_clause
    for excluded in ("source_info", "switch_intent"):
        assert excluded in silent_clause
    assert "sample-demo disclosure" in constraints_raw

    raw_24h_re = re.compile(r"\b\d{2}:\d{2}\b")
    voice_block_re = re.compile(r"\{@startModalityVOICE\}\n(.*?)\n\{@endModalityVOICE\}", re.DOTALL)
    text_block_re = re.compile(r"\{@startModalityTEXT\}\n(.*?)\n\{@endModalityTEXT\}", re.DOTALL)
    opening_re = re.compile(r'^<prosody rate="\d+%"><warm>\s*')
    checked_turns = 0
    for sec in _EXAMPLE_SECTION_RE.finditer(rew_raw):
        for turn in _EXAMPLE_TURN_RE.finditer(sec.group("body")):
            checked_turns += 1
            expected_action = json.loads(turn.group("outputs").strip())["agent_action"]
            expected_visible = _DIAG_SUFFIX_RE.sub("", expected_action).strip()
            spoken = turn.group("spoken")
            v_match = voice_block_re.search(spoken)
            t_match = text_block_re.search(spoken)
            assert v_match is not None and t_match is not None
            v_body = v_match.group(1)
            t_body = t_match.group(1)
            assert t_body == expected_visible
            assert "[Diagnosis context:" not in t_body
            assert "[Diagnosis context:" not in v_body
            assert "\n- " not in expected_visible
            assert "\n- " not in v_body
            assert not raw_24h_re.search(v_body)
            assert opening_re.match(v_body), f"Expected prosody-first opening in {v_body!r}"
            mid_tags = _INLINE_AUDIO_TAG_RE.findall(opening_re.sub("", v_body, count=1))
            assert len(mid_tags) <= 1, f"Too many mid-turn tags in rewards VOICE: {mid_tags}"
    assert checked_turns >= 3
