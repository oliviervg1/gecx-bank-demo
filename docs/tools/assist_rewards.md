# `assist_rewards` Specification

- Owning Agent: `rewards_agent`
- Implementation: assembled deterministically into [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py) from modular sources under `cloudbank/cxas_shared/rewards/` (`entrypoint.py`, `geo_and_urls.py`, `mcp_client.py`, `hours_and_verification.py`, `origin_and_catalog.py`, `itinerary_planner.py`, `speech_rendering.py`, `handlers.py`) and `cloudbank/cxas_shared/controller_common.py` via `cloudbank/scripts/sync_shared.py`.
- Manifest: [assist_rewards.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/assist_rewards.json) (calls detached native MCP toolset [google_maps.json](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/google_maps.json))

## 1. Overview and Architectural Principles

`assist_rewards` powers Cloudbank's conversational-first local retail rewards experience on CX Agent Studio (CXAS): guiding customers through location confirmation and city-specific category selection across a 68-venue UK independent catalogue (7 categories and 5 strictly disjoint reward variants), updating the multi-category Rewards screen with live walking or driving times and natural 12-hour spoken opening hours, and offering either specific venue details or a complete walkable street-level itinerary (defaulting to today unless Saturday, Sunday, or the weekend is requested, bounded to a walkable 2.6 km radius around the active area or hub, preserving active itineraries across browsing side-questions, and computing an arrival leg from the starting point to Stop 1 plus every inter-stop walking leg, local weather forecast, and integer-pence estimated savings).

Core invariants:

- Single-key return: always returns `{"agent_action": "..."}` and catches unexpected errors cleanly without crashing the conversation.
- Conversational 4-stage discovery state machine: Stage 1 confirms the customer's UK location (unless already answered by a valid in-area spoken location or active browser geolocation), recording `confirmed_origin_key` in the working `rewards_state` and saving it once dispatch returns cleanly; Stage 2 suggests only the categories available in that city; Stage 3 updates the multi-category Rewards view and returns concise British English prose covering up to four matching venues (`top_items = enriched[:4]`) with the lead venue's walking time and natural 12-hour opening hours (`_format_spoken_hours`), or a non-list fallback if none are listed; Stage 4 offers deeper venue details or converts the selected offers into a walking itinerary. Immediate intents (`switch_intent`, `source_info`, and `merchant_details`) always bypass Stage 1 and Stage 2 prompts.
- Direct concise prose, voice/text modality split, prosody pacing & pre-call rules: `assist_rewards` (`speech_rendering.py`) emits concise spoken British English prose directly (naming the lead venue's travel time and hours, preserving every venue's exact offer and spend threshold, and pointing to the Rewards panel for full hours and supported source links) plus optional validated `[Diagnosis context: Pronunciation: ...]` notes sourced from `pronunciation_hint` metadata on `cloudbank/shared/rewards_merchants.json` (used for voice speech normalization and stripped from chat text by `after_model_guard` and `relay.py`). In voice mode only, `rewards_agent` may speak one brief varied pacing phrase before slow live Google Maps lookups (`nearby_offers` with area and categories ready, `weekend_itinerary`, `add_itinerary_stop`, or `merchant_details`), keeping pre-call speech silent on area or category confirmation turns, `source_info`, `switch_intent`, and all text-mode turns (using `105%` pacing for routine and single-stop turns, and `90%` resetting to `100%` for multi-stop itineraries).
- Detached native Google Maps MCP toolset: `google_maps` (`https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, `serviceAccountAuthConfig` with `maps-platform.mapstools` scope, `toolFakeConfig.enableFakeMode: true`) is never attached directly to `rewards_agent`. `assist_rewards` calls `search_places`, `compute_routes`, and `lookup_weather` strictly asynchronously via `async_tools` through `_execute_mcp_batch`, degrading cleanly to local catalogue fallbacks when Maps MCP calls are unavailable or fail.
- Deterministic location precedence, 3-decimal quantization, and browser grant correlation: resolves the active origin in strict order:
  1. Explicit spoken `location_override` persisted in `rewards_state["override_location"]`. Exact city overrides matching `_REWARDS_CITIES` keys or `display_name` resolve directly from `_REWARDS_CITIES` without a `search_places` geocode call, whereas neighbourhoods, street addresses, UK postcodes, and non-catalogue cities geocode via `search_places`.
  2. Sticky `override_location` from an earlier turn, unless cleared by a fresh browser geolocation grant carrying a strictly newer `grant_id` (tracked in `rewards_state["last_browser_grant_id"]`).
  3. Opt-in session-only browser geolocation in `context.state["customer_location"]` (`source: "browser"`, quantized to 3 decimal places (~110 m) via exact Decimal half-up arithmetic and carrying an exact integral `grant_id`).
  4. Customer persona's UK city anchor from `cloudbank/shared/rewards_merchants.json` (`Manchester`, `Leeds`, `Bristol`, or `London`).
  Before calling `compute_routes` on any origin, `_quantize_coord_3dp` coarsens coordinates to 3 decimal places (~110 m) so route calculations, attribution URLs, and arrival polylines never expose fine-grained coordinates. For browser origins (`rewards_location_source == "browser"`), `assist_rewards` echoes `rewards_location_grant_id` and never emits `rewards_origin_coords`; for confirmed `"spoken"` or `"persona"` origins, it emits the coarse 3-decimal `rewards_origin_coords` anchor so the itinerary map plots the starting point automatically.
- Slot-ordered greedy itinerary planning, today default, and additive follow-up day-parts: `_select_itinerary_plan` plans up to 4 open stops strictly within the customer's selected categories using explicit chronological roles (`morning`, `late_morning`, `lunch`, `afternoon`, `dinner`) derived by `_build_slot_roles`, reserving constrained meal slots (`dinner` then `lunch`) and scarce before-noon openers before filling optional roles via `_is_eligible_for_role`, `_dinner_rank`, and `_pick_best_for_slot` to avoid back-to-back food stops when non-food venues are available, avoid scheduling wellness after lunch or dinner, honour evening hours (`_is_dinner_suitable`) for `dinner` roles, maximise category variety and overview carryover, and favour shorter walking distances from the 3-decimal origin across stops. Every itinerary defaults to today in `Europe/London` unless the caller explicitly requests Saturday, Sunday, or the weekend. Every stop emits `itinerary_role` on `ui_view_state["rewards_items"]` and groups stops naturally by day-part role in speech (`morning at ...`, `afternoon at ...`). When an itinerary is already active and the caller asks to add a meal, stop, or between-meal activity, `query_type="add_itinerary_stop"` merges the requested day-part or category with `rewards_state["itinerary"]["roles"]`, locks existing `rewards_state["itinerary"]["stop_ids"]` when under the 4-stop cap (or prioritises existing stops while replanning one slot when a day-part-only follow-up arrives at the 4-stop cap), inherits the active day and travel mode, and uses `_auto_add_day_part_categories` to add an open matching category when needed (or speaks honestly via `_missing_meals_note` when no venue qualifies for dinner on that day). Passing `query_type="weekend_itinerary"` replaces the plan cleanly. When an unfiltered city has fewer than 3 participating stops, `_sparse_city_note` notes the small catalogue honestly.
- Complete walking-path itineraries with Hop 2b closure bridging and proxy-side RDP compaction: itinerary routes always compute both `rewards_arrival_leg` (Origin to Stop 1) and every adjacent `rewards_itinerary_legs` segment (`Stop i` to `Stop i+1`) with `travelMode: "WALK"` and `includePolyline: true` (computing driving arrival duration separately when `travel_mode="driving"`). If live place verification reveals that Stop 1 or a middle stop is closed, `_bridge_closed_itinerary_routes` runs a bounded Hop 2b `compute_routes` batch to compute the replacement arrival leg and any newly adjacent inter-stop legs. `_is_valid_polyline` verifies structural varint completeness and the `1,800`-character wire-length bound on raw polylines in `assist_rewards` (omitting invalid or over-length geometry from UI legs rather than forwarding malformed paths), while `cloudbank/proxy/src/proxy/maps_static_url.py` and `cloudbank/proxy/src/proxy/polyline_utils.py` serve as the sole bounded-error Ramer-Douglas-Peucker compaction layer when a Static Maps URL approaches the 8,192-character cap.
- Out-of-area honesty and UK corroboration: when the resolved origin lies more than 25 km (`_OUT_OF_AREA_METERS`) from the nearest participating city or matches a catalogue city with zero offers, `_handle_unavailable_area` states honestly that no participating partners are listed near that area yet, names the nearest participating city, and remembers it in `rewards_state["pending"]["proposed_city"]` (`awaiting_proposed_city`) so replying "yes" opens that city cleanly. Non-UK geocodes (Crown Dependency postcodes such as Jersey, Guernsey, and the Isle of Man do not corroborate UK residency) and ambiguous UK place matches (>50 km apart) are rejected or clarified without wiping prior confirmed context.
- Verified place matching and strict attribution retention: `_verify_place_match` accepts either an exact pinned `place_id` match (when `place_id` is configured on a merchant) or, when unpinned, 250 m coordinate proximity corroborated by whole-token venue name matching together with either a matching postcode or whole-token street address (rejecting conflicting street numbers) before trusting live Google Maps hours. Live hours, routes, and weather are emitted only when accompanied by validated Google Maps or Google Search attribution links in `ui_view_state["maps_sources"]` (up to 16 entries), paired with a plain-English Google Maps data disclosure in `agent_action`.
- Wall-clock local weather and separated reward summaries: forecasts are requested using wall-clock `Europe/London` dates from platform `current_date` (never the statement `demo_date` in November 2026) and omitted silently when unavailable. Estimated savings (`_merchant_saving_pence` using integer `_half_up`) and separated discount vs cashback catalogue summaries (`_catalogue_spoken_summary`) are derived dynamically from the synced catalogue across all 5 disjoint reward variants (`percentage_off`, `cashback`, `fixed_off`, `free_perk`, and `two_for_one`).

## 2. Complete Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_rewards(query_type, categories, location_override, location_confirmed, travel_mode, day_preference, day_parts, stop_count, merchant_name, switch_intent)"] --> Switch{"switch_intent != ''?"}
    Switch -->|"EVERYDAY_BANKING / SAVINGS / MORTGAGES"| Stage["Clear transient rewards stage + handoff_context and stage target_agent"]
    Switch -->|"NAVIGATE_HOME / NAVIGATE_PROFILE / CAPABILITIES / FAREWELL"| LocalNav["_handle_switch_intent() locally"]
    Switch -->|"Empty"| Immediate{"source_info or merchant_details?"}
    Immediate -->|"Yes"| Direct["Answer provenance or single-venue details immediately (bypasses Stage 1/2)"]
    Immediate -->|"No"| Origin["Resolve 3dp origin: spoken override > browser GPS (grant_id) > persona city"]
    Origin --> Out{"Unmatched or > 25 km away?"}
    Out -->|"Yes"| OutArea["Clarify UK area or propose nearest city (awaiting_proposed_city)"]
    Out -->|"No"| LocGate{"Stage 1: Location confirmed?"}
    LocGate -->|"No"| AskLoc["Persist pending slots, emit preview, ask location (awaiting_location)"]
    LocGate -->|"Yes"| CatGate{"Stage 2: Categories selected?"}
    CatGate -->|"No"| AskCat["Persist confirmed_origin_key, suggest city categories (awaiting_categories)"]
    CatGate -->|"Yes"| Exec{"Effective intent?"}
    Exec -->|"nearby_offers"| Nearby["Stage 3: Concurrent places + routes -> multi-category UI + 12h overview + Stage 4 offer"]
    Exec -->|"weekend_itinerary"| Itin["Stage 4: Plan role-labelled greedy walkable stops -> places + arrival & inter-stop WALK polylines + Hop 2b bridging + weather"]
```

## 3. Tool Signature and Parameters

```python
def assist_rewards(
    query_type: Literal[
        "",
        "nearby_offers",
        "weekend_itinerary",
        "add_itinerary_stop",
        "merchant_details",
        "source_info",
    ] = "",
    categories: str = "",
    location_override: str = "",
    location_confirmed: Literal["", "yes", "no"] = "",
    travel_mode: Literal["", "walking", "driving"] = "",
    day_preference: Literal["", "today", "saturday", "sunday", "weekend"] = "",
    day_parts: str = "",
    stop_count: Literal["", "2", "3", "4"] = "",
    merchant_name: str = "",
    switch_intent: Literal[
        "",
        "EVERYDAY_BANKING",
        "SAVINGS",
        "MORTGAGES",
        "NAVIGATE_HOME",
        "NAVIGATE_PROFILE",
        "CAPABILITIES",
        "FAREWELL",
    ] = "",
) -> dict:
```

| Parameter | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `query_type` | `Literal[...]` | No (default `""`) | Rewards action (`"nearby_offers"`, `"weekend_itinerary"`, `"add_itinerary_stop"`, `"merchant_details"`, or `"source_info"`). Use `"add_itinerary_stop"` to append a nearby, named, or category stop onto an active walking itinerary without losing existing stops when under the 4-stop cap, or to replan one slot for a newly requested day-part while prioritising existing stops when already at 4 stops. |
| `categories` | `str` | No (default `""`) | Comma-separated canonical category slugs (`"coffee_and_bakery"`, `"dining"`, `"food_markets"`, `"shops"`, `"florists"`, `"wellness"`, `"activities"`), or `"all"` / `"mix"` for all local categories. |
| `location_override` | `str` | No (default `""`) | Spoken UK city, neighbourhood, street address, or postcode overriding browser or default location. |
| `location_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | Confirmation response (`"yes"` or `"no"`) to a Stage 1 location prompt or an out-of-area proposed-city prompt. |
| `travel_mode` | `Literal["", "walking", "driving"]` | No (default `""`) | Requested travel mode for nearby or arrival duration (`"walking"` or `"driving"`); itinerary map polylines and inter-stop legs always use walking routes. |
| `day_preference` | `Literal[...]` | No (default `""`) | Target day spoken by the caller (`"today"`, `"saturday"`, `"sunday"`, or `"weekend"`). Itineraries default to today unless Saturday, Sunday, or the weekend is requested. |
| `day_parts` | `str` | No (default `""`) | Optional comma-separated meal or time-of-day parts requested for an itinerary (`"morning"`, `"late_morning"`, `"lunch"`, `"afternoon"`, `"dinner"`), for example `"lunch,dinner"` or `"lunch,afternoon,afternoon,dinner"` for two stops between meals. Pair with `query_type="add_itinerary_stop"` to add a part onto an active itinerary, or `query_type="weekend_itinerary"` to start or replace a plan. |
| `stop_count` | `Literal["", "2", "3", "4"]` | No (default `""`) | Optional desired total stop count (`"2"`, `"3"`, or `"4"`). Pass `"4"` when the caller asks for multiple stops between meals or a full 4-stop walk; omit for automatic pacing. |
| `merchant_name` | `str` | No (default `""`) | Participating business name spoken by the caller for `"merchant_details"` or `"add_itinerary_stop"`. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"EVERYDAY_BANKING"`, `"SAVINGS"`, `"MORTGAGES"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Sub-Flow Details and Session State Reads/Writes

### Helper Index (`cloudbank/cxas_shared/rewards/` -> assembled [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py))

- `geo_and_urls.py`: `_clean_text_input`, `_matches_maps_url`, `_is_valid_maps_attribution_url`, `_haversine_meters`, `_quantize_coord_3dp`, `_is_valid_polyline`, and `_resolve_target_day` (input sanitisation, strict HTTPS Google Maps and Search attribution URL validation, great-circle distance calculation, exact Decimal half-up 3-decimal quantization, structural polyline varint and length validation, and wall-clock `Europe/London` date resolution).
- `mcp_client.py`: `_build_place_search_request`, `_build_route_request`, `_build_weather_request`, and `_execute_mcp_batch` (documented Maps MCP payload builders and launch-all / resolve-all concurrent invocation strictly via `async_tools`, with local catalogue degradation and outage accounting).
- `hours_and_verification.py`, `origin_and_catalog.py`, & `speech_rendering.py`: `_verify_place_match`, `_format_spoken_hours`, `_format_itinerary_saving_and_walk_sentence`, `_format_itinerary_weather_clause`, `_format_rewards_outage_note`, `_format_pronunciation_diagnosis`, `_render_nearby_speech`, `_render_itinerary_speech`, `_parse_route_result`, `_parse_weather_result`, `_parse_stop_count_arg`, `_merchant_saving_pence`, `_catalogue_spoken_summary`, `_build_rewards_ui_payload`, and `_emit_rewards_view` (strict venue corroboration, exact-day opening-hours extraction and natural 12-hour British English formatting, concise spoken prose rendering with bounded `pronunciation_hint` notes, bounded route and `encodedPolyline` parsing, nested weather forecast parsing, 5-variant integer-pence savings calculation, separated discount vs cashback catalogue summaries, and centralized monotonic `ui_view_state` emission for `page: "rewards"`).
- `itinerary_planner.py` & `handlers.py`: `_dispatch_rewards`, `_prepare_dispatch_context`, `_resolve_in_area_origin`, `_dispatch_confirmed_rewards`, `_make_plan`, `_save_pending`, `_merge_category_filters`, `_resolve_effective_intent`, `_resolve_effective_slots`, `_auto_add_day_part_categories`, `_expand_active_roles_for_stop_count`, `_filter_walkable_open_merchants`, `_handle_location_decline`, `_handle_unavailable_area`, `_build_slot_roles`, `_is_eligible_for_role`, `_dinner_rank`, `_pick_best_for_slot`, `_select_itinerary_plan`, `_sparse_city_note`, `_missing_meals_note`, `_bridge_closed_itinerary_routes`, `_handle_switch_intent`, and `_handle_unclear_in_stage` (4-stage conversational discovery state machine, active-itinerary preservation across browsing turns, additive stop/day-part expansion with stop locking, 2.6 km walkable radius filtering, slot-ordered greedy itinerary planning with 5 day-part roles, Hop 2b closure bridging, single normal-return `rewards_state` persistence, spoke-local navigation, guarded cross-spoke pivots, and stage-aware 2-strike unclear recovery).

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_location` | Read | Optional session-scoped browser coordinates `{lat, lng, source: "browser", grant_id}` quantized to 3 decimal places (~110 m) and forwarded by `cloudbank/proxy` when the customer opts in. |
| `persona_id` / `first_name` | Read | Resolves default UK city anchor and personalises farewells. |
| `current_date` | Read | Platform wall-clock date used for `Europe/London` day-of-week hours and local weather forecasts. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4` prevents ping-pong loops). |
| `rewards_state` | Read / Write | Tracks 8 keys: `stage` (`awaiting_location`, `awaiting_proposed_city`, `awaiting_categories`, `offers_shown`, `itinerary_shown`), `confirmed_origin_key`, `last_browser_grant_id`, sticky `override_location`, `selected_categories`, `overview` (`day_key`, `day_pref`, `stop_ids`), `pending` (transient intent/day/mode/categories/day_parts/stop_count/proposed_city/from_browser slots), and `itinerary` (`day_key`, `day_pref`, `travel_mode`, `categories`, `roles`, `stop_ids`). |
| `ui_view_state` | Read / Write | Emits `page: "rewards"` with `rewards_view`, `rewards_categories`, `rewards_city`, `rewards_area_label`, `rewards_location_source`, `rewards_location_grant_id` (browser origins only), `rewards_origin_coords` (coarse 3dp non-browser origins only), `rewards_travel_mode`, `rewards_sample_offers`, `rewards_merchant_ids`, `rewards_items` (including per-stop `itinerary_role` on itinerary views), `rewards_arrival_leg`, `rewards_itinerary_legs`, `rewards_weather`, `rewards_out_of_area_note`, and `maps_sources`. |
| `target_agent` | Write | Stages `everyday_banking_agent`, `savings_agent`, or `mortgage_agent` on cross-spoke pivots. |
| `unclear_count` | Read / Write | Shared 2-strike non-terminating unclear counter. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |

---

## 5. Operator Runbook: Swapping the Merchant List for a Private Partner Pilot

The public `main` branch keeps `cloudbank/shared/rewards_merchants.json` strictly Cloudbank-branded with `catalog_mode: "sample_demo"` (enforced by `make hygiene`). To run a private customer pilot with partner-supplied independent businesses without modifying code, isolate both Git history and cloud infrastructure carefully:

> Important: A local Git branch alone does NOT isolate the shared production CXAS application, Cloud Run service, or IAP audience. Always deploy a partner pilot to a dedicated private CXAS app UUID (in a separate private GCP project or a dedicated `dev_deployed_app_id` app target), pass that exact same app UUID explicitly to both CXAS push and Cloud Run `--app-id` (because `deploy_cloud_run.py` defaults to `deployed_app_id`, never `dev_deployed_app_id`), deploy a fresh Cloud Run `--service`, and confirm an explicitly restricted IAP audience. Remember that building the web container embeds `cloudbank/shared/rewards_merchants.json` into `cloudbank/web/dist`, so every IAP-authorized browser user can read the active partner catalogue.

> Never commit or publish ANY partner-populated file to public Git branches or pull requests: keep `cloudbank/shared/rewards_merchants.json`, generated `assist_rewards/python_code.py`, generated `google_maps` fake `python_code.py`, `rewards_agent/instruction.txt`, `evals/goldens/rewards_journeys.yaml`, and compiled `cloudbank/web/dist` artifacts strictly inside your private pilot copy or private repository.

1. Create an isolated private working copy outside public Git remotes and pin one dedicated private pilot GCP project, CXAS location, CXAS app UUID, and Maps MCP service account in your shell (do not reuse the shared public demo app UUID):

```bash
set -euo pipefail
PILOT_PROJECT_ID="your-private-pilot-project"
PILOT_LOCATION="eu"
PILOT_APP_ID="your-private-pilot-app-uuid"
PILOT_MAPS_SA="cloudbank-maps-mcp@${PILOT_PROJECT_ID}.iam.gserviceaccount.com"
PILOT_APP_RESOURCE="projects/${PILOT_PROJECT_ID}/locations/${PILOT_LOCATION}/apps/${PILOT_APP_ID}"

export CLOUDBANK_GCP_PROJECT_ID="${PILOT_PROJECT_ID}"
export CLOUDBANK_LOCATION="${PILOT_LOCATION}"
export CLOUDBANK_APP_ID="${PILOT_APP_ID}"
export CLOUDBANK_MAPS_MCP_SERVICE_ACCOUNT="${PILOT_MAPS_SA}"

# Verify the exact CXAS app resource before making any changes
(cd cloudbank && uv run --locked python scripts/manage_app.py resolve-resource "${PILOT_APP_ID}")
```

2. Replace `cloudbank/shared/rewards_merchants.json` with your partner cities and merchants, setting `"catalog_mode": "partner_pilot"`, canonical category slugs (`coffee_and_bakery`, `dining`, `food_markets`, `shops`, `florists`, `wellness`, `activities`), rate-neutral `offer_title` strings, and one strictly disjoint `oneOf` reward variant per merchant (`percentage_off`, `cashback`, `fixed_off`, `free_perk`, or `two_for_one`) conforming to `cloudbank/shared/rewards_merchants.schema.json`.
3. Synchronize the catalogue across `assist_rewards`, the Google Maps toolset fake, and `rewards_agent/instruction.txt` (which automatically swaps in `cloudbank/cxas_shared/prompts/rewards_pilot_examples.txt` with zero sample demo venues when `catalog_mode != "sample_demo"`):

```bash
(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)
```

Because every conversation in `cloudbank/evals/goldens/rewards_journeys.yaml` and the two sample rewards scenarios in `cloudbank/evals/simulations/multi_product_simulations.yaml` are tagged `sample_demo_only`, both `run_golden_evals.py` (`preflight`, `sync`, `run`) and `run_simulations.py` (`preflight`, `run`) automatically filter out `sample_demo_only` entries per conversation/scenario when `catalog_mode != "sample_demo"`. You can optionally add pilot-specific golden or simulation cases alongside them (untagged) without modifying code.

4. Run the offline verification gates (bundle, schema, controller, proxy Static Maps allowlist, and web tests adapt dynamically to any valid `partner_pilot` catalogue within the 256 KiB post-sync CXAS tool-source byte limit; only `make hygiene` intentionally checks that public `main` stays on `sample_demo`):

```bash
(cd cloudbank && uv run --locked cxas lint && uv run --locked pytest -v)
(cd cloudbank/proxy && uv run --locked pytest -v)
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)
```

5. **Pre-overwrite stop gate (backup + evaluation inventory):** Before overwriting the dedicated pilot CXAS app, export a verified backup into a private unique directory using `cxas pull`, inspect existing evaluations and confirm no active evaluation runs are in progress (use `cxas export` for any custom evaluations you want saved), and stop immediately if backup fails. `manage_app.py push` blocks while `RUNNING`/`QUEUED` evaluation runs exist (unless `--force-active-runs` is passed) and overwrites the target app, `run_golden_evals.py sync <target>` validates goldens offline first and replaces only matched managed golden evaluations (aborting on non-golden display-name collisions or active runs), and `run_golden_evals.py run <target>` never cancels unrelated active evaluation runs (use explicit `cleanup-runs <target>` when cancelling stale runs intentionally):

```bash
BACKUP_DIR="$(mktemp -d "${HOME}/cloudbank-pilot-backup.XXXXXX")"
chmod 700 "${BACKUP_DIR}"
(cd cloudbank && uv run --locked cxas pull --target-dir "${BACKUP_DIR}" --app-dir-name Cloudbank "${PILOT_APP_RESOURCE}")
test -f "${BACKUP_DIR}/Cloudbank/app.json" || { echo "Backup verification failed; stopping before overwrite." >&2; exit 1; }
```

6. Push the updated bundle to the exact pinned pilot UUID and verify all NAIVE golden evaluations pass as separate guarded commands; do **not** proceed to Step 7 unless both commands succeed:

```bash
(cd cloudbank && ./push.sh "${PILOT_APP_ID}" --yes) || { echo "Pilot CXAS push failed; stopping before evaluation and Cloud Run deploy." >&2; exit 1; }
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py run "${PILOT_APP_ID}" FAKE) || { echo "Pilot golden evaluation failed; stopping before Cloud Run deploy." >&2; exit 1; }
```

7. Rebuild and deploy a **fresh** dedicated Cloud Run service pinned to the exact same `--project`, `--location`, and `--app-id`, clearing any inherited `IAP_DOMAINS` environment variable so only the explicit `--iap-members` audience receives access. Because Cloud Run IAP IAM bindings are additive, always deploy a new pilot `--service` name or audit existing bindings with `gcloud iap web get-iam-policy` and remove unintended principals before sharing the URL:

```bash
unset IAP_DOMAINS
SERVICE_NAME="cloudbank-pilot-ui"
REGION="europe-west1"
SA_EMAIL="cloudbank-pilot-sa@${PILOT_PROJECT_ID}.iam.gserviceaccount.com"
STATIC_KEY_SECRET="cloudbank-pilot-maps-static-key"
IAP_MEMBERS="user:pilot-reviewer@example.com"

(cd cloudbank && uv run --locked python scripts/deploy_cloud_run.py \
  --project "${PILOT_PROJECT_ID}" \
  --location "${PILOT_LOCATION}" \
  --app-id "${PILOT_APP_ID}" \
  --region "${REGION}" \
  --service "${SERVICE_NAME}" \
  --service-account "${SA_EMAIL}" \
  --maps-static-api-key-secret "${STATIC_KEY_SECRET}" \
  --iap-members "${IAP_MEMBERS}" \
  --yes)

gcloud iap web get-iam-policy \
  --project="${PILOT_PROJECT_ID}" \
  --resource-type=cloud-run \
  --region="${REGION}" \
  --service="${SERVICE_NAME}"
```
