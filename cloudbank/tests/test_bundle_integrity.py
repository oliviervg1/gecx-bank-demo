"""Static bundle, AST, schema, shared-sync, Composite v2 tag, and golden-contract tests."""

from __future__ import annotations

import ast
import copy
import inspect
import json
import re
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


def test_sync_shared_check_passes_with_zero_drift() -> None:
    """Verify canonical callbacks, controller blocks, and persona YAMLs match checked-in files."""
    assert sync_shared.sync_all(write=False) == []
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


def test_official_help_hosts_and_search_help_fake_mode_contracts() -> None:
    """Verify exact HTTPS help host allowlist and search_help enableFakeMode platform contract."""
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

    # Cross-layer parity: assist_everyday_banking enforces the exact same host + Amazon path rules as relay.py
    state = make_seeded_state("chloe", {pid: json.loads((SHARED_DIR / "personas" / f"{pid}.json").read_text(encoding="utf-8")) for pid in PERSONA_IDS})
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

    # Verified CXAS platform contract: ToolFakeConfig.enable_fake_mode = true is the
    # per-tool opt-in required for RunEvaluationRequest.config.tool_call_behaviour = FAKE
    # to intercept tools.search_help(...) during NAIVE golden runs, while live
    # BidiRunSession traffic executes real Google Search.
    search_manifest = json.loads(
        (BUNDLE_DIR / "tools" / "search_help" / "search_help.json").read_text(
            encoding="utf-8"
        )
    )
    assert search_manifest["toolFakeConfig"]["enableFakeMode"] is True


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
    """Verify app.json settings, V001 OBJECT schemas, and removal of write-only variables."""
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
        assert schema.get("required") == [], f"{vname} must declare required: [] (V001)"
        if schema["type"] == "OBJECT":
            assert (
                "properties" not in schema
            ), f"{vname} must omit properties to avoid V102/V103"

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


def test_callbacks_byte_for_byte_identical_across_four_agents() -> None:
    """Enforce unified 2-callback chain (8 synced files) and confirm agent_transfer is removed."""
    assert not (SHARED_CALLBACKS_DIR / "agent_transfer.py").exists()
    rel_paths = (
        ("capture_utterance.py", "before_model_callbacks/capture_utterance/python_code.py"),
        ("release_line.py", "after_model_callbacks/release_line/python_code.py"),
    )
    for canonical_name, rel in rel_paths:
        canonical_bytes = (SHARED_CALLBACKS_DIR / canonical_name).read_bytes()
        for agent in AGENT_NAMES:
            assert not (
                BUNDLE_DIR / "agents" / agent / "after_model_callbacks" / "agent_transfer"
            ).exists()
            agent_bytes = (BUNDLE_DIR / "agents" / agent / rel).read_bytes()
            assert agent_bytes == canonical_bytes, (
                f"Callback drift detected between {canonical_name} and {agent}/{rel}"
            )


def test_shared_controller_common_block_synced_across_all_controllers() -> None:
    """Verify cxas_shared/controller_common.py marked region matches all 4 controllers byte-for-byte."""
    canonical_common = sync_shared._extract_marked_block(
        (CLOUDBANK_DIR / "cxas_shared" / "controller_common.py").read_text(
            encoding="utf-8"
        ),
        sync_shared.COMMON_BEGIN,
        sync_shared.COMMON_END,
        "controller_common.py",
    )
    for ctrl in CONTROLLER_NAMES:
        src = (
            BUNDLE_DIR / "tools" / ctrl / "python_function" / "python_code.py"
        ).read_text(encoding="utf-8")
        ctrl_block = sync_shared._extract_marked_block(
            src,
            sync_shared.COMMON_BEGIN,
            sync_shared.COMMON_END,
            ctrl,
        )
        assert ctrl_block == canonical_common, f"controller_common drift in {ctrl}"

    canonical_polyline = sync_shared._extract_marked_block(
        (CLOUDBANK_DIR / "cxas_shared" / "polyline_utils.py").read_text(
            encoding="utf-8"
        ),
        sync_shared.POLYLINE_BEGIN,
        sync_shared.POLYLINE_END,
        "polyline_utils.py",
    )
    for target_label, target_path in (
        (
            "assist_rewards",
            BUNDLE_DIR / "tools" / "assist_rewards" / "python_function" / "python_code.py",
        ),
        (
            "maps_static_url.py",
            CLOUDBANK_DIR / "proxy" / "src" / "proxy" / "maps_static_url.py",
        ),
    ):
        target_block = sync_shared._extract_marked_block(
            target_path.read_text(encoding="utf-8"),
            sync_shared.POLYLINE_BEGIN,
            sync_shared.POLYLINE_END,
            target_label,
        )
        assert target_block == canonical_polyline, f"polyline_utils drift in {target_label}"


def test_ast_safety_thin_entrypoints_math_and_private_state_isolation() -> None:
    """Enforce semantic bundle layout, thin entrypoints, and AST bans across bundle and shared code."""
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
        entry_fn = fn_defs[0]
        assert entry_fn.end_lineno is not None
        body_start = entry_fn.body[0].lineno
        if (
            isinstance(entry_fn.body[0], ast.Expr)
            and isinstance(entry_fn.body[0].value, ast.Constant)
            and isinstance(entry_fn.body[0].value.value, str)
            and len(entry_fn.body) > 1
        ):
            body_start = entry_fn.body[1].lineno
        body_lines = entry_fn.end_lineno - body_start + 1
        assert body_lines <= 50, (
            f"Controller entrypoint {ctrl} body has {body_lines} lines (keep thin <= 50)"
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
    assert py_files, "Expected bundle and shared callback Python files"

    for py_path in py_files:
        src = py_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_path))
        is_controller = "python_function" in py_path.parts
        tool_name = py_path.parts[-3] if is_controller else ""

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                pytest.fail(f"Banned __future__ import in {py_path}")
            if is_controller and isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "re", f"Controllers must not import re: {py_path}"
            if is_controller and isinstance(node, ast.ImportFrom):
                assert node.module != "re", f"Controllers must not import from re: {py_path}"
            if isinstance(node, ast.FunctionDef):
                assert node.name not in ("_sget", "_iget"), (
                    f"Banned state helper {node.name} in {py_path}"
                )
            if isinstance(node, ast.Attribute):
                assert node.attr != "thought", f"Banned .thought access in {py_path}"
                assert node.attr != "pop", f"Banned .pop() mutation in {py_path}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in ("getattr", "hasattr", "_sget", "_iget"), (
                    f"Banned dynamic reflection or state wrapper {node.func.id} in {py_path}"
                )
            if isinstance(node, ast.Delete):
                for target in node.targets:
                    assert not isinstance(target, ast.Subscript), (
                        f"Banned del subscript on state in {py_path}"
                    )
            if isinstance(node, ast.Assign):
                if isinstance(node.value, ast.Constant) and node.value.value is None:
                    for target in node.targets:
                        assert not isinstance(target, ast.Subscript), (
                            f"Banned subscript = None assignment in {py_path}"
                        )
                if is_controller:
                    for target in node.targets:
                        if (
                            isinstance(target, ast.Subscript)
                            and isinstance(target.value, ast.Attribute)
                            and target.value.attr == "state"
                            and isinstance(target.slice, ast.Constant)
                            and isinstance(target.slice.value, str)
                        ):
                            key = target.slice.value
                            allowed = SHARED_STATE_KEYS | CONTROLLER_PRIVATE_STATE[tool_name]
                            assert key in declared_vars, (
                                f"Undeclared state key {key} in {tool_name}"
                            )
                            assert key in allowed, (
                                f"{tool_name} mutated foreign private state {key!r}"
                            )

        if tool_name in ("assist_savings", "assist_mortgages"):
            for node in ast.walk(tree):
                assert not isinstance(node, ast.Div), f"Banned float '/' in {tool_name}"
                assert not isinstance(node, ast.Pow), f"Banned '**' in {tool_name}"
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    assert node.func.id != "round", f"Banned round() in {tool_name}"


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
    """Verify every tool_outputs JSON in instruction.txt matches real Chloe output."""
    state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
    r_ns = load_controller_namespace("route_banking_intent", state)
    e_ns = load_controller_namespace("assist_everyday_banking", state)
    s_ns = load_controller_namespace("assist_savings", state)
    m_ns = load_controller_namespace("assist_mortgages", state)

    # Replay rewards_agent examples per EXAMPLE block statefully (matching sync_shared.py)
    rew_inst_text = (BUNDLE_DIR / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
    )
    rewards_expected: list[dict[str, Any]] = []
    for sec in sync_shared._REWARDS_EXAMPLE_SECTION_RE.finditer(rew_inst_text):
        ex_state = make_seeded_state("chloe", struct_fixtures, current_date="2026-12-21")
        ex_ns = load_controller_namespace("assist_rewards", ex_state)
        for turn in sync_shared._REWARDS_EXAMPLE_TURN_RE.finditer(sec.group("body")):
            kwargs = sync_shared._parse_assist_rewards_kwargs(turn.group("args"))
            rewards_expected.append(ex_ns["assist_rewards"](**kwargs))
    assert len(rewards_expected) >= 5

    e_ns["assist_everyday_banking"](query_type="overview", period="this_month")
    expected_by_agent = {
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
        "rewards_agent": rewards_expected,
    }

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
    diag_re = re.compile(r"\s*\[Diagnosis context:.*\]\s*$", re.DOTALL)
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
        current_date="2026-12-21",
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
            last_action_text = diag_re.sub("", out["agent_action"]).strip()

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
    """Verify verbatim fixture parity in goldens and simulations, step order, and speech match."""
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    declared_vars = {v["name"] for v in app_cfg["variableDeclarations"]}
    agent_tools_map = _load_agent_tools_map()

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

        for conv in data["conversations"]:
            turn_states = _replay_golden_conversation(
                conv,
                common,
                struct_fixtures,
                declared_vars,
                agent_tools_map,
                gf.name,
            )
            if gf.name == "rewards_journeys.yaml":
                rewards_turn_states_by_conv[conv["conversation"]] = turn_states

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

    # Assert Everyday->Rewards (with armed pending anomaly) and Mortgages->Rewards state cleanup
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
    sim_files = sorted(SIMULATIONS_DIR.glob("*.yaml"))
    assert sim_files, "Expected SimulationEvals YAML under evals/simulations/"
    for sf in sim_files:
        sdata = yaml.safe_load(sf.read_text(encoding="utf-8"))
        assert sdata.get("evals"), f"Empty evals in {sf.name}"
        for item in sdata["evals"]:
            name = item.get("name")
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
            if "rewards" in item["tags"]:
                assert "sample_demo_only" in item["tags"], (
                    f"Rewards simulation {name!r} must declare sample_demo_only tag"
                )
    assert seen_sim_personas == set(PERSONA_IDS)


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

    # 1. Invalid Literal intent value (e.g. non-existent LOCAL_REWARDS) fails before execution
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

    # 2. Mismatched transfer_to_agent target vs staged target_agent fails loudly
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

    # 3. Unstaged transfer fails loudly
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

    # 4. Calling a tool not owned by the currently active agent fails loudly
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

    # 5. Dangling unconsumed target_agent at end of turn fails loudly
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

    # 6. Unknown tool kwarg fails loudly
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


def test_sync_rewards_golden_yaml_uses_ast_marks_handles_common_extras_and_rejects_bad_layouts(
    tmp_path: Path,
    raw_fixtures: dict[str, dict[str, Any]],
    struct_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify AST-based golden sync seeds common extras + turn clears, ignores args.agent, and rejects aliases/blocks."""
    rewards_ctrl_src = (
        BUNDLE_DIR / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ).read_text(encoding="utf-8")
    maps_fake_src = (
        BUNDLE_DIR
        / "toolsets"
        / "google_maps"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    ).read_text(encoding="utf-8")
    app_cfg = json.loads((BUNDLE_DIR / "app.json").read_text(encoding="utf-8"))
    declared_vars = {v["name"] for v in app_cfg["variableDeclarations"]}
    agent_tools_map = _load_agent_tools_map()

    # Common customer_location in Turn 1, then cleared to {} in Turn 2 (catalogue-independent oracle)
    sample_yaml = (
        "common_session_parameters:\n"
        '  persona_id: "chloe"\n'
        '  first_name: "Chloe"\n'
        '  demo_date: "2026-11-24"\n'
        '  time_of_day: "afternoon"\n'
        "  customer_location:\n"
        "    lat: 51.4816\n"
        "    lng: -3.1791\n"
        '    source: "browser"\n'
        '    clear_override_id: "common-cardiff-1"\n'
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
        '          - "stale-turn-1"\n'
        '      - user: "Try my default city this Saturday."\n'
        "        variables:\n"
        "          customer_location: {}\n"
        "        tool_calls:\n"
        "          - action: assist_rewards\n"
        "            args:\n"
        '              query_type: "nearby_offers"\n'
        '              categories: "all"\n'
        '              day_preference: "saturday"\n'
        '        agent: "stale-turn-2"\n'
        '      - user: "Yes, check my default city."\n'
        "        tool_calls:\n"
        "          - action: assist_rewards\n"
        "            args:\n"
        '              location_confirmed: "yes"\n'
        '        agent: "stale-turn-3"\n'
    )
    with_snap = sync_shared._rewrite_yaml_session_blocks(
        sample_yaml, "common_session_parameters", raw_fixtures
    )
    synced = sync_shared._sync_rewards_golden_yaml(
        with_snap, rewards_ctrl_src, maps_fake_src, raw_fixtures
    )
    parsed = yaml.safe_load(synced)
    conv = parsed["conversations"][0]
    # Transfer target args.agent MUST remain completely untouched
    assert conv["turns"][0]["tool_calls"][1]["args"]["agent"] == "rewards_agent"
    assert conv["turns"][0]["agent"][1] != "stale-turn-1"
    assert conv["turns"][1]["agent"] != "stale-turn-2"

    # Compiled CXAS steps via run_golden_evals.build_ordered_turn_steps must carry common extra & clear
    tmp_yaml = tmp_path / "common_location_clear.yaml"
    tmp_yaml.write_text(synced, encoding="utf-8")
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
    assert c_turns[0]["steps"][0]["userInput"]["variables"]["customer_location"]["lat"] == 51.4816
    assert c_turns[1]["steps"][0]["userInput"]["variables"]["customer_location"] == {}

    # Replay helper must seed common extras, observe browser->persona transition, and match synced speech
    turn_states = _replay_golden_conversation(
        conv,
        parsed["common_session_parameters"],
        struct_fixtures,
        declared_vars,
        agent_tools_map,
        "common_location_clear.yaml",
    )
    assert turn_states[0]["customer_location"]["clear_override_id"] == "common-cardiff-1"
    assert turn_states[0]["ui_view_state"]["rewards_location_source"] == "browser"
    assert turn_states[1]["customer_location"] == {}
    assert turn_states[1]["ui_view_state"]["rewards_location_source"] == "persona"
    active_catalog = json.loads(
        (SHARED_DIR / "rewards_merchants.json").read_text(encoding="utf-8")
    )
    chloe_city = next(
        slug
        for slug, meta in active_catalog["cities"].items()
        if "chloe" in meta.get("default_for_personas", [])
    )
    if any(m["city"] == chloe_city for m in active_catalog["merchants"]):
        assert not turn_states[1]["ui_view_state"].get("rewards_out_of_area_note")

    # Isolated Cardiff-centred partner_pilot oracle: Cardiff browser location is IN-AREA,
    # while an Aberdeen browser location is OUT-OF-AREA until cleared back to Cardiff on Turn 2.
    cardiff_block = "\n".join(
        [
            sync_shared.REWARDS_BEGIN,
            '_REWARDS_CATALOG_MODE: str = "partner_pilot"',
            "_REWARDS_CITIES: dict[str, dict[str, Any]] = "
            + sync_shared._render_python_literal(
                {
                    "cardiff": {
                        "display_name": "Cardiff",
                        "area_label": "City Centre, Cardiff",
                        "center_lat": 51.4816,
                        "center_lng": -3.1791,
                        "default_for_personas": ["chloe", "david", "tom", "sarah"],
                    }
                },
                0,
            ),
            "_REWARDS_MERCHANTS: tuple[dict[str, Any], ...] = "
            + sync_shared._render_python_literal(
                (
                    {
                        "id": "cardiff-bute-beans",
                        "name": "Bute Beans",
                        "city": "cardiff",
                        "neighbourhood": "Castle Quarter",
                        "address": "10 High Street, Cardiff",
                        "postcode": "CF10 1AX",
                        "lat": 51.4812,
                        "lng": -3.1802,
                        "category": "coffee_and_bakery",
                        "offer_title": "coffee and Welsh cakes",
                        "discount_pct": 15,
                        "typical_spend_pence": 1200,
                        "fallback_hours_by_day": {
                            "weekday": "08:00-17:00",
                            "saturday": "09:00-17:00",
                            "sunday": "10:00-16:00",
                        },
                        "indoor": True,
                        "short_blurb": "Independent Cardiff roastery.",
                        "itinerary_slot": "morning",
                    },
                ),
                0,
            ),
            sync_shared.REWARDS_END,
        ]
    )
    cardiff_ctrl_src = sync_shared._replace_marked_block(
        rewards_ctrl_src,
        sync_shared.REWARDS_BEGIN,
        sync_shared.REWARDS_END,
        cardiff_block,
        "cardiff_ctrl",
    )
    cardiff_fake_src = sync_shared._replace_marked_block(
        maps_fake_src,
        sync_shared.REWARDS_BEGIN,
        sync_shared.REWARDS_END,
        cardiff_block,
        "cardiff_fake",
    )
    cardiff_in_area = yaml.safe_load(
        sync_shared._sync_rewards_golden_yaml(
            with_snap, cardiff_ctrl_src, cardiff_fake_src, raw_fixtures
        )
    )
    assert "Bute Beans" in cardiff_in_area["conversations"][0]["turns"][0]["agent"][1]
    assert (
        "no participating Cloudbank local partner offers"
        not in cardiff_in_area["conversations"][0]["turns"][0]["agent"][1]
    )

    aberdeen_yaml = with_snap.replace("lat: 51.4816", "lat: 57.1497").replace(
        "lng: -3.1791", "lng: -2.0943"
    )
    cardiff_out_then_clear = yaml.safe_load(
        sync_shared._sync_rewards_golden_yaml(
            aberdeen_yaml, cardiff_ctrl_src, cardiff_fake_src, raw_fixtures
        )
    )
    t1_reply = cardiff_out_then_clear["conversations"][0]["turns"][0]["agent"][1]
    t2_reply = cardiff_out_then_clear["conversations"][0]["turns"][1]["agent"]
    t3_reply = cardiff_out_then_clear["conversations"][0]["turns"][2]["agent"]
    assert "aren't any participating Cloudbank local partner offers" in t1_reply
    assert "Cardiff" in t1_reply
    assert "Are you around City Centre, Cardiff today" in t2_reply
    assert "Bute Beans" in t3_reply
    assert "aren't any participating Cloudbank local partner offers" not in t3_reply

    # Unsupported YAML alias must fail loudly
    alias_yaml = with_snap.replace(
        'agent: "stale-turn-2"',
        'agent: &shared_reply "stale-turn-2"',
    )
    with pytest.raises(RuntimeError, match="anchor|alias"):
        sync_shared._sync_rewards_golden_yaml(
            alias_yaml, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )

    # Unsupported block scalar style on agent must fail loudly
    block_yaml = with_snap.replace(
        'agent: "stale-turn-2"',
        "agent: |\n          stale-turn-2",
    )
    with pytest.raises(RuntimeError, match="block-scalar"):
        sync_shared._sync_rewards_golden_yaml(
            block_yaml, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )


def test_sync_rewards_instruction_examples_middle_turn_repair_and_turn_count_guard(
    raw_fixtures: dict[str, dict[str, Any]],
) -> None:
    """Verify stateful multi-turn example sync repairs stale middle turns idempotently and rejects malformed turns."""
    rewards_ctrl_src = (
        BUNDLE_DIR / "tools" / "assist_rewards" / "python_function" / "python_code.py"
    ).read_text(encoding="utf-8")
    maps_fake_src = (
        BUNDLE_DIR
        / "toolsets"
        / "google_maps"
        / "tool_fake_config"
        / "code_block"
        / "python_code.py"
    ).read_text(encoding="utf-8")
    canonical_inst = (
        BUNDLE_DIR / "agents" / "rewards_agent" / "instruction.txt"
    ).read_text(encoding="utf-8")

    # Corrupt Turn 3 (middle turn of EXAMPLE 1) and prove sync restores byte-for-byte canonical output
    turn_idx = 0

    def _corrupt_middle(m: re.Match[str]) -> str:
        nonlocal turn_idx
        turn_idx += 1
        if turn_idx == 3:
            return f'{m.group(1)}{{"agent_action": "STALE_MIDDLE_TURN"}}{m.group(4)}<warm> STALE_MIDDLE_TURN'
        return m.group(0)

    corrupted = sync_shared._REWARDS_EXAMPLE_TURN_RE.sub(_corrupt_middle, canonical_inst)
    assert "STALE_MIDDLE_TURN" in corrupted
    repaired = sync_shared._sync_rewards_instruction_examples(
        corrupted, rewards_ctrl_src, maps_fake_src, raw_fixtures
    )
    assert repaired == canonical_inst
    # Idempotence: second pass produces identical text
    assert (
        sync_shared._sync_rewards_instruction_examples(
            repaired, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )
        == canonical_inst
    )

    # Malformed turn without tool_outputs fails loudly via independent structural turn validation
    malformed = canonical_inst.replace("```tool_outputs\n", "```broken_outputs\n", 1)
    with pytest.raises(RuntimeError, match="Turn structure mismatch|Turn-count mismatch"):
        sync_shared._sync_rewards_instruction_examples(
            malformed, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )

    # F7: Missing End example on EXAMPLE 1 merges two sessions and MUST fail loudly
    missing_end = canonical_inst.replace("\nEnd example\n", "\n", 1)
    with pytest.raises(RuntimeError, match="Unbalanced EXAMPLE delimiters|Crossed or nested"):
        sync_shared._sync_rewards_instruction_examples(
            missing_end, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )

    # F7: Broken/indented assist_rewards call in a middle turn MUST fail loudly
    indented_call = canonical_inst.replace(
        '```tool_code\nassist_rewards(categories="shops,coffee_and_bakery")',
        '```tool_code\n  assist_rewards(categories="shops,coffee_and_bakery")',
        1,
    )
    with pytest.raises(RuntimeError, match="Turn-count mismatch"):
        sync_shared._sync_rewards_instruction_examples(
            indented_call, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )

    # F7: Second example with missing Begin example MUST fail loudly
    broken_second = canonical_inst.replace("Begin example\n", "Broken begin\n", 2).replace(
        "Broken begin\n", "Begin example\n", 1
    )
    with pytest.raises(RuntimeError, match="Unbalanced EXAMPLE delimiters"):
        sync_shared._sync_rewards_instruction_examples(
            broken_second, rewards_ctrl_src, maps_fake_src, raw_fixtures
        )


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
    assert "mentioning source links only when agent_action includes or conditionally notes them" in global_voice
    for required_term in (
        "UNITOM",
        "HOME Manchester",
        "Siop Shop",
        "AER",
        "ERC",
        "TfGM Metrolink",
    ):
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
            kwargs = sync_shared._parse_assist_rewards_kwargs(raw_args)
            qtype = str(kwargs.get("query_type") or "")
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

    # Tool docstrings for paced tools must qualify pre-call pacing as voice-mode only.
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


def test_rewards_agent_modality_constraints_and_example_parity() -> None:
    """Verify rewards_agent VOICE-only constraints, source-link/demo honesty, and per-turn modality parity."""
    rew_raw = (BUNDLE_DIR / "agents" / "rewards_agent" / "instruction.txt").read_text(
        encoding="utf-8"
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
    t_constraints = text_constraints_blocks[0]

    pacing_line = next(
        (line for line in v_constraints.splitlines() if "ONLY when calling" in line),
        "",
    )
    assert pacing_line, "Missing voice pre-call pacing constraint line in rewards_agent"
    allow_clause, _, silent_clause = pacing_line.partition("Keep pre-call speech silent on")
    assert silent_clause, "Missing silent pre-call clause in rewards_agent VOICE constraints"
    for allowed in ("nearby_offers", "weekend_itinerary", "add_itinerary_stop", "merchant_details"):
        assert allowed in allow_clause, (
            f"Missing {allowed!r} in rewards_agent voice pre-call allowlist clause"
        )
    assert "add_itinerary_stop" not in silent_clause, (
        "add_itinerary_stop must not be in rewards_agent silent exclusion clause"
    )
    for excluded in ("source_info", "switch_intent"):
        assert excluded in silent_clause, (
            f"Missing silent pre-call exclusion {excluded!r} in VOICE constraints"
        )
    assert "only as supported by agent_action" in v_constraints
    assert "preserve any source attribution even during a partial outage or empty result" in v_constraints
    assert "sample-demo disclosure" in v_constraints
    assert "sample-demo disclosures" in t_constraints

    raw_24h_re = re.compile(r"\b\d{2}:\d{2}\b")
    voice_block_re = re.compile(r"\{@startModalityVOICE\}\n(.*?)\n\{@endModalityVOICE\}", re.DOTALL)
    text_block_re = re.compile(r"\{@startModalityTEXT\}\n(.*?)\n\{@endModalityTEXT\}", re.DOTALL)
    opening_re = re.compile(r'^<prosody rate="\d+%"><warm>\s*')
    checked_turns = 0
    for sec in sync_shared._REWARDS_EXAMPLE_SECTION_RE.finditer(rew_raw):
        for turn in sync_shared._REWARDS_EXAMPLE_TURN_RE.finditer(sec.group("body")):
            checked_turns += 1
            expected_action = json.loads(turn.group("outputs").strip())["agent_action"]
            spoken = turn.group("spoken")
            v_match = voice_block_re.search(spoken)
            t_match = text_block_re.search(spoken)
            assert v_match is not None and t_match is not None
            v_body = v_match.group(1)
            t_body = t_match.group(1)
            assert t_body == expected_action
            assert ("\n- " in t_body) == ("\n- " in expected_action)
            assert "\n- " not in v_body
            assert not raw_24h_re.search(v_body)
            assert opening_re.match(v_body), f"Expected prosody-first opening in {v_body!r}"
            mid_tags = _INLINE_AUDIO_TAG_RE.findall(opening_re.sub("", v_body, count=1))
            assert len(mid_tags) <= 1, f"Too many mid-turn tags in rewards VOICE: {mid_tags}"
    assert checked_turns >= 5
