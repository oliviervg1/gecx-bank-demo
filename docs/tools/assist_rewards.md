# `assist_rewards` Specification

- **Owning Agent:** `rewards_agent`
- **Implementation:** Assembled deterministically into [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py) from modular Python sources under `cloudbank/cxas_shared/rewards/` and [controller_common.py](../../cloudbank/cxas_shared/controller_common.py) via [sync_shared.py](../../cloudbank/scripts/sync_shared.py).
- **Manifest:** [assist_rewards.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/assist_rewards.json) (calls detached native MCP toolset [google_maps.json](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/google_maps.json))

## 1. Purpose and Design Rationale

`assist_rewards` powers Cloudbank's conversational Local Rewards experience across a 68-venue UK independent merchant catalogue spanning Manchester, Leeds, Bristol, and London (covering 7 categories and 5 disjoint reward types: percentage off, cashback, fixed pounds off, free perks, and 2-for-1 offers).

Reading out dozens of venues in one breath makes a terrible voice experience, and letting an LLM call Google Maps directly risks unverified opening hours, fine-grained GPS leaks, and awkward walks that schedule two restaurants back to back. `assist_rewards` avoids those traps through five core design decisions:

### Four-Stage Conversational Discovery and Voice Pacing

Instead of dumping the entire catalogue up front, the controller guides customers step by step:

1. **Confirm the area (`awaiting_location`):** Unless the customer already named a valid UK area or shared browser location, confirm whether they are in their default city or somewhere else in the UK, reminding them they can also opt in to browser location sharing on the left.
2. **Choose categories (`awaiting_categories`):** Suggest only the categories actually available in that city so the customer can pick one, combine several, or say all.
3. **Overview matching offers (`offers_shown`):** Sync the multi-category Rewards screen and deliver concise British English prose covering up to four highlighted venues, giving the lead venue's travel time and natural 12-hour opening hours alongside every venue's exact offer and spend threshold.
4. **Venue details or walking itinerary (`itinerary_shown`):** Offer deeper details on any venue or turn the selected categories into a walkable day-part itinerary.

Direct requests (`switch_intent`, `source_info`, and `merchant_details`) always skip Stage 1 and Stage 2 prompts immediately. For voice delivery, `assist_rewards` appends validated `[Diagnosis context: Pronunciation: ...]` hints from catalogue metadata (stripped from chat text by `after_model_guard` and `relay.py`), and in voice mode only `rewards_agent` may speak one brief pacing phrase before slow live Google Maps lookups (`nearby_offers` with area and categories ready, `weekend_itinerary`, `add_itinerary_stop`, or `merchant_details`), staying silent on area/category confirmations, `source_info`, `switch_intent`, and all text-mode turns.

### Detached Google Maps MCP and Live Place Verification

`google_maps` (`https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, authenticated via `serviceAccountAuthConfig`) stays off `rewards_agent.json` and is invoked concurrently through `async_tools` inside `_execute_mcp_batch`. If Google Maps is temporarily unavailable, the controller degrades cleanly to local catalogue fallbacks instead of crashing the turn.

Before trusting live Google Maps opening hours, `_verify_place_match` checks either an exact pinned `place_id` match (when configured on the merchant) or 250 m coordinate proximity corroborated by whole-word venue name matching plus either a matching postcode or matching street tokens (rejecting conflicting street numbers). Live opening hours, walking routes, and weather are only emitted alongside validated Google Maps or Search attribution links in `ui_view_state["maps_sources"]` (up to 16 links) and a plain-English Google Maps disclosure in `agent_action`.

### Location Precedence, 3-Decimal Quantization, and Browser Privacy

To respect what the customer says right now while protecting browser GPS precision, origin resolution follows a strict four-level order:

1. Explicit spoken `location_override` (exact catalogue cities resolve directly without a geocode call; neighbourhoods, addresses, UK postcodes, and non-catalogue cities geocode via `search_places`), saved as sticky `override_location`.
2. Earlier sticky `override_location`, automatically superseded if the user clicks **Use my location** with a strictly newer `grant_id` (`last_browser_grant_id`).
3. Opt-in session-only browser geolocation in `customer_location` (already rounded to 3 decimal places, ~110 m, by the proxy and tagged with `grant_id`).
4. The persona's default UK city anchor (`Manchester`, `Leeds`, `Bristol`, or `London`).

Before the customer's origin reaches `compute_routes`, `_quantize_coord_3dp` rounds that origin to 3 decimal places (~110 m), while participating venue coordinates keep their catalogue precision. For browser-sourced locations (`rewards_location_source == "browser"`), `assist_rewards` echoes `rewards_location_grant_id` and never emits `rewards_origin_coords`; for confirmed `"spoken"` or `"persona"` origins, it emits the coarse 3-decimal area anchor so itinerary maps can plot the start area automatically.

### Walkable Day-Part Itinerary Planning and Additive Follow-Ups

Every itinerary defaults to **today** in `Europe/London` (switching to Saturday, Sunday, or the weekend only when requested). When filtering candidates, the planner prefers open stops within a walkable `2.6 km` radius around the active origin; if no local stop qualifies inside that radius, it clusters around the nearest open venue instead, and already-locked stops retained during `add_itinerary_stop` can remain outside the radius.

Why use a slot-ordered greedy planner instead of sorting strictly by distance? Distance-only ordering often puts two restaurants back to back or schedules a fitness class straight after lunch. `_select_itinerary_plan` assigns clear chronological roles (`Morning`, `Late morning`, `Lunch`, `Afternoon`, `Dinner`), fills scarce constrained slots (`Dinner` then `Lunch`, plus before-noon openers) first, prefers shorter walking legs and varied categories, avoids back-to-back food venues or post-meal workouts when non-food options exist, and checks evening opening hours for `Dinner` stops.

Every itinerary fetches both `rewards_arrival_leg` (origin to Stop 1) and all adjacent `rewards_itinerary_legs` (`WALK` mode with `includePolyline: true`, fetching driving arrival duration separately if `travel_mode="driving"`). If live place verification discovers that Stop 1 or a middle stop is closed, a bounded Hop 2b batch (`_bridge_closed_itinerary_routes`) recomputes the replacement arrival or bridging walking leg. Raw polylines are validated for structural completeness and the `1,800`-character limit here, while `cloudbank/proxy` (`maps_static_url.py` and `polyline_utils.py`) acts as the sole bounded-error Ramer-Douglas-Peucker compaction layer if a Static Maps URL nears the `8,192`-character cap.

When an itinerary is already active, `query_type="add_itinerary_stop"` preserves existing stops (locking `stop_ids` when under the 4-stop cap, or prioritising existing stops while replanning one slot when a day-part-only request arrives at 4 stops), inherits the active day and travel mode, and automatically opens matching categories if needed to satisfy a requested meal. Passing `query_type="weekend_itinerary"` replaces the plan cleanly.

### Out-of-Area Honesty, Wall-Clock Weather, and Five Reward Variants

When the resolved origin sits more than `25 km` from the nearest participating city (or matches a city with zero offers), `_handle_unavailable_area` states honestly that no participating partners are listed nearby yet, names the nearest participating city, and stores it in `proposed_city` (`awaiting_proposed_city`) so replying `"yes"` opens that city immediately. Non-UK places (note that Crown Dependency postcodes such as Jersey, Guernsey, and the Isle of Man do not corroborate UK places) and ambiguous UK matches more than `50 km` apart are clarified without wiping prior confirmed context.

Weather forecasts use wall-clock `Europe/London` dates from platform `current_date` (never the November 2026 statement `demo_date`) and are omitted quietly when unavailable. Estimated typical-spend savings (integer `_half_up`) and separated discount vs. cashback catalogue summaries adapt dynamically across all five disjoint reward variants.

## 2. Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_rewards(...)"] -->|"Checks switch"| Switch{"switch_intent != ''?"}
    Switch -->|"EVERYDAY_BANKING, SAVINGS, MORTGAGES"| Stage["Clear transient stage and handoff_context, stage target_agent"]
    Switch -->|"NAVIGATE_HOME, NAVIGATE_PROFILE, CAPABILITIES, FAREWELL"| LocalNav["Handle locally via shared navigation or farewell helper"]
    Switch -->|"Empty"| Immediate{"source_info or merchant_details?"}
    Immediate -->|"Yes"| Direct["Answer provenance or single-venue details immediately"]
    Immediate -->|"No"| Origin["Resolve 3dp origin: spoken override > browser GPS > persona city"]
    Origin -->|"Distance check"| Out{"Unmatched or > 25 km from participating city?"}
    Out -->|"Yes"| OutArea["Clarify UK place or offer nearest city (awaiting_proposed_city)"]
    Out -->|"No"| LocGate{"Stage 1: Location confirmed?"}
    LocGate -->|"No"| AskLoc["Save pending slots, emit preview, ask location (awaiting_location)"]
    LocGate -->|"Yes"| CatGate{"Stage 2: Categories chosen?"}
    CatGate -->|"No"| AskCat["Save confirmed_origin_key, suggest city categories (awaiting_categories)"]
    CatGate -->|"Yes"| Exec{"Effective intent?"}
    Exec -->|"nearby_offers"| Nearby["Stage 3: Concurrent places and routes, sync Rewards, offer details or walk"]
    Exec -->|"weekend_itinerary or add_itinerary_stop"| Itin["Stage 4: Plan day-part walk, fetch polylines, bridge closures, add weather"]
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
| `query_type` | `Literal[...]` | No (default `""`) | Rewards action (`"nearby_offers"`, `"weekend_itinerary"`, `"add_itinerary_stop"`, `"merchant_details"`, or `"source_info"`). Use `"add_itinerary_stop"` to extend an active walking itinerary while preserving existing stops under the 4-stop cap (or replanning one slot for a newly requested day-part at 4 stops), and `"weekend_itinerary"` to start or replace a plan. |
| `categories` | `str` | No (default `""`) | Comma-separated canonical category slugs in listed order (`"coffee_and_bakery"`, `"dining"`, `"food_markets"`, `"shops"`, `"florists"`, `"wellness"`, `"activities"`), or `"all"` / `"mix"` for all local categories. |
| `location_override` | `str` | No (default `""`) | Spoken UK city, neighbourhood, street address, or postcode overriding browser or default location. |
| `location_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` or `"no"` response to a Stage 1 area prompt or out-of-area proposed-city prompt. |
| `travel_mode` | `Literal["", "walking", "driving"]` | No (default `""`) | Requested travel mode for nearby or arrival duration (`"walking"` or `"driving"`); itinerary map polylines and inter-stop legs always use walking routes. |
| `day_preference` | `Literal[...]` | No (default `""`) | Target day (`"today"`, `"saturday"`, `"sunday"`, or `"weekend"`). Itineraries default to today unless Saturday, Sunday, or the weekend is requested. |
| `day_parts` | `str` | No (default `""`) | Optional comma-separated meal or day-part slots (`"morning"`, `"late_morning"`, `"lunch"`, `"afternoon"`, `"dinner"`), such as `"lunch,dinner"` or `"lunch,afternoon,afternoon,dinner"`. |
| `stop_count` | `Literal["", "2", "3", "4"]` | No (default `""`) | Optional desired stop count (`"2"`, `"3"`, or `"4"`), or `""` for automatic pacing. |
| `merchant_name` | `str` | No (default `""`) | Participating business name spoken by the customer for `"merchant_details"` or `"add_itinerary_stop"`. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"EVERYDAY_BANKING"`, `"SAVINGS"`, `"MORTGAGES"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Internal Structure and Session State

### Modular Source Index (`cloudbank/cxas_shared/rewards/`)

Because `assist_rewards` is the richest controller in Cloudbank, its source is split into eight focused modules that [sync_shared.py](../../cloudbank/scripts/sync_shared.py) stitches cleanly into the single-file CXAS tool:

| Module | Responsibility |
| :--- | :--- |
| [entrypoint.py](../../cloudbank/cxas_shared/rewards/entrypoint.py) | Public `assist_rewards` entrypoint, top-level constants, single normal-return `rewards_state` persistence, and exception fallback. |
| [geo_and_urls.py](../../cloudbank/cxas_shared/rewards/geo_and_urls.py) | Input sanitisation, strict HTTPS Google Maps/Search attribution validation, Haversine distance, 3-decimal `Decimal` half-up quantization, structural polyline validation, and wall-clock `Europe/London` date resolution. |
| [mcp_client.py](../../cloudbank/cxas_shared/rewards/mcp_client.py) | Maps MCP request builders (`search_places`, `compute_routes`, `lookup_weather`) and concurrent `async_tools` batch execution with outage accounting. |
| [hours_and_verification.py](../../cloudbank/cxas_shared/rewards/hours_and_verification.py) | UK place corroboration, pinned/250 m venue verification, opening-hours and holiday `[Exception]` parsing, 12-hour spoken formatting, and route/weather parsers. |
| [origin_and_catalog.py](../../cloudbank/cxas_shared/rewards/origin_and_catalog.py) | Origin precedence resolution, category normalization, 5-variant integer-pence savings calculation, catalogue summaries, merchant matching, and centralized `ui_view_state` emission (`_emit_rewards_view`). |
| [itinerary_planner.py](../../cloudbank/cxas_shared/rewards/itinerary_planner.py) | 2.6 km walkable filtering, chronological day-part role planning (`_select_itinerary_plan`), anti-clustering/dinner-hour ranking, and Hop 2b closed-stop route bridging. |
| [speech_rendering.py](../../cloudbank/cxas_shared/rewards/speech_rendering.py) | Concise British English nearby and itinerary prose builders, weather/outage/sparse-city notes, and bounded `pronunciation_hint` diagnosis notes. |
| [handlers.py](../../cloudbank/cxas_shared/rewards/handlers.py) | Four-stage discovery state machine, active-itinerary preservation, additive stop expansion, out-of-area prompts, source/details handlers, spoke navigation, pivots, and stage-aware unclear recovery. |

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_location` | Read | Optional session-scoped browser coordinates `{lat, lng, source: "browser", grant_id}` quantized to 3 decimal places (~110 m). |
| `persona_id` / `first_name` | Read | Resolves default UK city anchor and personalises farewells. |
| `current_date` | Read | Wall-clock date used for `Europe/London` day-of-week hours and weather forecasts. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4`). |
| `handoff_context` | Write | Cleared to `{}` on cross-spoke pivots (`EVERYDAY_BANKING`, `SAVINGS`, `MORTGAGES`), Home/Profile navigation, farewell, and Strike 2 unclear resets. |
| `rewards_state` | Read / Write | Tracks 8 keys: `stage`, `confirmed_origin_key`, `last_browser_grant_id`, sticky `override_location`, `selected_categories`, `overview`, `pending`, and `itinerary`. |
| `ui_view_state` | Read / Write | Emits `page: "rewards"` with view mode, categories, city/area labels, location source, `rewards_location_grant_id` (browser origins only), `rewards_origin_coords` (coarse 3dp non-browser origins only), travel mode, sample-offer flag, merchant IDs, per-stop `rewards_items` (with `itinerary_role`), arrival and inter-stop legs, weather, out-of-area note, and `maps_sources`. |
| `target_agent` | Write | Stages `everyday_banking_agent`, `savings_agent`, or `mortgage_agent` on pivots. |
| `unclear_count` | Read / Write | Shared two-strike non-terminating unclear counter. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |

---

## 5. Operator Runbook: Swapping the Merchant Catalogue for a Private Partner Pilot

The public `main` branch keeps `cloudbank/shared/rewards_merchants.json` strictly on Cloudbank's public sample demo offers (`catalog_mode: "sample_demo"`, pairing synthetic demo offers with named UK independent venues and ONS postcode-centroid coordinates, enforced by `make hygiene`). If you want to run a private customer pilot with partner-supplied local businesses without changing any Python or TypeScript code, you can swap the catalogue cleanly as long as you isolate both Git history and cloud infrastructure.

> [!IMPORTANT]
> **Why isolation matters:** Creating a local Git branch does **not** isolate a shared CX Agent Studio app, Cloud Run service, or IAP audience. Always target a dedicated private CX Agent Studio app UUID (in a private GCP project or dedicated dev target), pass that exact same UUID as the positional target to `./push.sh "${PILOT_APP_ID}"` and via `--app-id "${PILOT_APP_ID}"` to `deploy_cloud_run.py` (because `deploy_cloud_run.py` defaults to `deployed_app_id`, never `dev_deployed_app_id`), deploy a fresh Cloud Run `--service`, and verify both direct and inherited IAP grants before sharing. Remember that building the web container embeds `rewards_merchants.json` inside `cloudbank/web/dist`, so every IAP-authorized browser user can read the active catalogue.
>
> **Never commit partner-populated files to public Git branches or pull requests:** Keep `rewards_merchants.json`, generated `assist_rewards/python_code.py`, generated `google_maps` fake `python_code.py`, `rewards_agent/instruction.txt`, `evals/goldens/rewards_journeys.yaml`, and compiled `cloudbank/web/dist` strictly inside your private working copy or private repository.

### Step-by-Step Pilot Swap

1. **Pin your dedicated private pilot environment** in an isolated working copy outside public Git remotes so no command can accidentally touch the public demo app:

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

# Confirm the exact target CXAS app resource before making any edits
(cd cloudbank && uv run --locked python scripts/manage_app.py resolve-resource "${PILOT_APP_ID}")
```

2. **Replace `cloudbank/shared/rewards_merchants.json`** with your partner cities and merchants, setting `"catalog_mode": "partner_pilot"`, canonical category slugs (`coffee_and_bakery`, `dining`, `food_markets`, `shops`, `florists`, `wellness`, `activities`), rate-neutral `offer_title` strings, and one disjoint `oneOf` reward variant per merchant (`percentage_off`, `cashback`, `fixed_off`, `free_perk`, or `two_for_one`) conforming to [rewards_merchants.schema.json](../../cloudbank/shared/rewards_merchants.schema.json).

3. **Synchronize the catalogue across the bundle:** Running `sync_shared.py --write` updates `assist_rewards`, the Google Maps fake, and `rewards_agent/instruction.txt` (automatically swapping in generic `rewards_pilot_examples.txt` with zero sample demo venues whenever `catalog_mode != "sample_demo"`):

```bash
(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)
```

Sample-only golden conversations and simulation scenarios are tagged `sample_demo_only`, so `run_golden_evals.py` and `run_simulations.py` automatically skip them when `catalog_mode != "sample_demo"`. You can add untagged pilot-specific cases alongside them without changing code.

4. **Run offline verification gates** (bundle size checks ensure the synced tool remains below the 256 KiB CXAS ceiling; note that `make hygiene` intentionally checks that public `main` stays on `sample_demo` and is skipped in private pilot copies):

```bash
(cd cloudbank && uv run --locked cxas lint && uv run --locked pytest -v)
(cd cloudbank/proxy && uv run --locked pytest -v)
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)
```

5. **Pre-overwrite stop gate (inventory, active runs, and verified backup):** Before overwriting the pilot app, inspect the target's existing inventory and confirm no active `RUNNING` or `QUEUED` evaluation runs are in progress (`manage_app.py push` blocks while active runs exist unless `--force-active-runs` is passed). Because `OVERWRITE` import clears **all** remote evaluations on the target app (including custom evaluations outside this repository), pull a verified private backup with `cxas pull` **and** run a verified `cxas export` if there are any custom evaluations you need to preserve. Stop immediately if verification fails:

```bash
# Inspect target inventory before backup/overwrite
(cd cloudbank && uv run --locked python scripts/manage_app.py resolve-resource --show-overwrite-inventory "${PILOT_APP_RESOURCE}")

BACKUP_DIR="$(mktemp -d "${HOME}/cloudbank-pilot-backup.XXXXXX")"
chmod 700 "${BACKUP_DIR}"
(cd cloudbank && uv run --locked cxas pull --target-dir "${BACKUP_DIR}" --app-dir-name Cloudbank "${PILOT_APP_RESOURCE}")
test -f "${BACKUP_DIR}/Cloudbank/app.json" || { echo "Backup verification failed; stopping before overwrite." >&2; exit 1; }
```

6. **Push the bundle interactively to the pinned pilot UUID and run golden evaluations** as two guarded steps (do not proceed to Step 7 unless both succeed; pass the UUID positionally because `./push.sh` rejects `--app-id`, and run interactively without `--yes` so you can verify the target confirmation prompt):

```bash
(cd cloudbank && ./push.sh "${PILOT_APP_ID}") || { echo "Pilot CXAS push failed; stopping before evaluation and Cloud Run deploy." >&2; exit 1; }
(cd cloudbank && uv run --locked python scripts/run_golden_evals.py run "${PILOT_APP_ID}" FAKE) || { echo "Pilot golden evaluation failed; stopping before Cloud Run deploy." >&2; exit 1; }
```

7. **Audit inherited IAP policies, then deploy a fresh dedicated Cloud Run service:** Before deploying partner data (which ships inside the web bundle to every authorized browser user), confirm all required Google Cloud APIs, runtime service account permissions, and optional Static Maps secret prerequisites in the [Cloud Run Direct IAP Deployment & GCIP Operator Guide](../guides/cloud_run_iap_deployment_guide.md), and inspect project, folder, and organization IAM policies for any inherited `roles/iap.httpsResourceAccessor` grants. Stop if broader inherited grants exist that would expose partner data outside your intended reviewers.

   Deploying a fresh `--service` name and passing `unset IAP_DOMAINS` with `--iap-domains ""` prevents inheriting stale *service-level* bindings (note that `gcloud iap web get-iam-policy` lists direct service-level bindings only, not inherited project/folder/org policies):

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
  --iap-domains "" \
  --iap-members "${IAP_MEMBERS}" \
  --yes)

# Verify direct service-level IAP bindings (also confirm inherited project/folder/org policies remain scoped)
gcloud iap web get-iam-policy \
  --project="${PILOT_PROJECT_ID}" \
  --resource-type=cloud-run \
  --region="${REGION}" \
  --service="${SERVICE_NAME}"
```
