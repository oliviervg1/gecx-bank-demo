# `assist_rewards` Specification

- Owning Agent: `rewards_agent`
- Implementation: [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py) (thin entrypoint `assist_rewards` delegating to `_dispatch_rewards`)
- Manifest: [assist_rewards.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/assist_rewards.json) (calls detached native MCP toolset [google_maps.json](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/google_maps.json))

## 1. Overview and Architectural Principles

`assist_rewards` powers two local retail rewards journeys on CX Agent Studio (CXAS): finding participating independent local businesses nearby with live walking or driving times and day-specific opening hours, and building ordered weekend high street day-out itineraries with street-level walking polylines, inter-stop walking durations, weekend weather forecasts, and estimated combined savings.

Core invariants:

- Single-key return: always returns `{"agent_action": "..."}` and catches unexpected errors cleanly without crashing the conversation.
- Detached native Google Maps MCP toolset: `google_maps` (`https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, `serviceAccountAuthConfig` with `maps-platform.mapstools` scope, `toolFakeConfig.enableFakeMode: true`) is never attached directly to `rewards_agent`. `assist_rewards` calls `search_places`, `compute_routes`, and `lookup_weather` strictly asynchronously via `async_tools` through `_execute_mcp_batch`, degrading cleanly to local catalogue fallbacks when Maps MCP calls are unavailable or fail.
- Deterministic location precedence: resolves the customer's active origin in strict order:
  1. Explicit spoken `location_override` persisted in `rewards_state["override_location"]`. Exact city overrides matching `_REWARDS_CITIES` keys or `display_name` resolve directly from `_REWARDS_CITIES` without a `search_places` geocode call, whereas neighbourhoods, street addresses, UK postcodes, and non-catalogue cities geocode via `search_places`.
  2. Sticky `override_location` from an earlier turn, unless cleared by a fresh browser geolocation grant carrying a new `clear_override_id`.
  3. Opt-in session-only browser geolocation in `context.state["customer_location"]` (`source: "browser"`, rounded to 4 decimal places by `cloudbank/proxy`).
  4. Customer persona's UK city anchor from `cloudbank/shared/rewards_merchants.json` (`Manchester`, `Leeds`, `Bristol`, or `London`).
- Out-of-area honesty and UK corroboration: when the resolved origin lies more than 25 km (`_OUT_OF_AREA_METERS`) from the nearest participating city, `assist_rewards` states honestly that no participating partners are listed near that area yet and names the nearest participating city rather than pretending distant venues are nearby. Non-UK geocodes and ambiguous UK place matches (>50 km apart) are rejected or clarified cleanly.
- Verified place matching and strict attribution retention: `_verify_place_match` accepts either an exact pinned `place_id` match (when `place_id` is configured on a merchant) or, when unpinned, 250 m coordinate proximity corroborated by significant venue tokens and street or postcode tokens before trusting live Google Maps hours. Live hours, routes, and weather are emitted only when accompanied by validated Google Maps or Google Search attribution links in `ui_view_state["maps_sources"]` (up to 16 entries), paired with a plain-English Google Maps data disclosure in `agent_action`.
- Wall-clock weekend weather and rate-neutral offers: weekend forecasts are requested using wall-clock `Europe/London` dates from platform `current_date` (never the statement `demo_date` in November 2026) and omitted silently when unavailable rather than invented. Discount percentages and estimated savings (`_half_up`) are computed dynamically from the synced merchant catalogue (`_REWARDS_CATALOG_MODE`, `_REWARDS_CITIES`, `_REWARDS_MERCHANTS`), returning assertive bulleted responses and human-readable Google Maps route attribution labels for the Rewards panel.

## 2. Complete Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_rewards(query_type, category, location_override, travel_mode, day_preference, merchant_name, switch_intent)"] --> Switch{"switch_intent != ''?"}
    Switch -->|"EVERYDAY_BANKING / SAVINGS / MORTGAGES"| Stage["Clear handoff_context and stage target_agent (with loop guard)"]
    Switch -->|"NAVIGATE_HOME / NAVIGATE_PROFILE / CAPABILITIES / FAREWELL"| LocalNav["_handle_switch_intent() locally"]
    Switch -->|"Empty"| Source{"query_type == source_info?"}
    Source -->|"Yes"| SrcReply["Explain curated offers and live Google Maps data"]
    Source -->|"No"| Origin["Resolve origin: spoken override > browser GPS > persona city"]
    Origin --> Ambig{"Ambiguous or unmatched override?"}
    Ambig -->|"Yes"| Clarify["Ask concise UK clarification without inventing venues"]
    Ambig -->|"No"| Out{"Origin > 25 km from nearest city?"}
    Out -->|"Yes"| OutArea["Emit out-of-area note and nearest participating city"]
    Out -->|"No"| Mode{"query_type"}
    Mode -->|"nearby_offers"| Nearby["Concurrent search_places + compute_routes -> emit Rewards nearby UI"]
    Mode -->|"weekend_itinerary"| Itin["Select 3-4 open slots + concurrent places, WALK polylines, weather -> emit itinerary UI"]
    Mode -->|"merchant_details"| Detail["Verify single venue place + route -> emit selected venue UI"]
    Mode -->|"Unclear"| Unclear["_handle_unclear() (2-strike non-terminating ladder)"]
```

## 3. Tool Signature and Parameters

```python
def assist_rewards(
    query_type: Literal[
        "",
        "nearby_offers",
        "weekend_itinerary",
        "merchant_details",
        "source_info",
    ] = "",
    category: Literal[
        "",
        "all",
        "food_and_drink",
        "florists",
        "shops",
        "activities",
    ] = "",
    location_override: str = "",
    travel_mode: Literal["", "walking", "driving"] = "",
    day_preference: Literal["", "today", "saturday", "sunday", "weekend"] = "",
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
| `query_type` | `Literal[...]` | No (default `""`) | Rewards action (`"nearby_offers"`, `"weekend_itinerary"`, `"merchant_details"`, or `"source_info"`). |
| `category` | `Literal[...]` | No (default `""`) | Optional category filter (`"all"`, `"food_and_drink"`, `"florists"`, `"shops"`, or `"activities"`). |
| `location_override` | `str` | No (default `""`) | Spoken UK city, neighbourhood, street address, or postcode overriding browser or default location. |
| `travel_mode` | `Literal["", "walking", "driving"]` | No (default `""`) | Requested travel mode for nearby or arrival routing (`"walking"` or `"driving"`); itinerary inter-stop legs always use walking routes. |
| `day_preference` | `Literal[...]` | No (default `""`) | Target day spoken by the caller (`"today"`, `"saturday"`, `"sunday"`, or `"weekend"`). |
| `merchant_name` | `str` | No (default `""`) | Participating business name spoken by the caller for `"merchant_details"`. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"EVERYDAY_BANKING"`, `"SAVINGS"`, `"MORTGAGES"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Sub-Flow Details and Session State Reads/Writes

### Helper Index ([python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py))

- `_clean_text_input`, `_parse_strict_https_url`, `_is_valid_maps_attribution_url`, `_haversine_meters`, and `_resolve_target_day`: input sanitisation, strict HTTPS Google Maps and Search attribution URL validation, great-circle distance calculation, and wall-clock `Europe/London` date resolution.
- `_build_place_search_request`, `_build_route_request`, `_build_weather_request`, and `_execute_mcp_batch`: documented Maps MCP payload builders and launch-all / resolve-all concurrent invocation strictly via `async_tools`, with local catalogue degradation and outage accounting.
- `_verify_place_match`, `_parse_route_result`, and `_parse_weather_result`: strict venue corroboration, exact-day opening-hours extraction, bounded route and `encodedPolyline` parsing, and nested weather forecast parsing with mandatory attribution checks.
- `_build_rewards_ui_payload`, `_handle_switch_intent`, and `_handle_unclear`: monotonic `ui_view_state` emission for `page: "rewards"`, spoke-local navigation, guarded cross-spoke pivots, and non-terminating 2-strike unclear recovery.

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_location` | Read | Optional session-scoped browser coordinates `{lat, lng, source: "browser", clear_override_id?}` forwarded by `cloudbank/proxy` when the customer opts in. |
| `persona_id` / `first_name` | Read | Resolves default UK city anchor and personalises farewells. |
| `current_date` | Read | Platform wall-clock date used for `Europe/London` day-of-week hours and weekend weather forecasts. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4` prevents ping-pong loops). |
| `rewards_state` | Read / Write | Tracks sticky `override_location` and `last_cleared_override_id` so explicit browser-location refreshes supersede prior spoken overrides cleanly without re-resetting on reconnects. |
| `ui_view_state` | Read / Write | Emits `page: "rewards"` with `rewards_view`, `rewards_category`, `rewards_city`, `rewards_area_label`, `rewards_location_source`, `rewards_travel_mode`, `rewards_sample_offers`, `rewards_merchant_ids`, `rewards_items`, `rewards_itinerary_legs`, `rewards_weather`, `rewards_out_of_area_note`, and `maps_sources`. |
| `target_agent` | Write | Stages `everyday_banking_agent`, `savings_agent`, or `mortgage_agent` on cross-spoke pivots. |
| `unclear_count` | Read / Write | Shared 2-strike non-terminating unclear counter. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |

---

## 5. Operator Runbook: Swapping the Merchant List for a Private Partner Pilot

The public `main` branch keeps `cloudbank/shared/rewards_merchants.json` strictly Cloudbank-branded with `catalog_mode: "sample_demo"` (enforced by `make hygiene`). To run a private customer pilot with partner-supplied independent businesses without modifying code, isolate both Git history and cloud infrastructure carefully:

> Important: A local Git branch alone does NOT isolate the shared production CXAS application, Cloud Run service, or IAP audience. Always deploy a partner pilot to a dedicated private CXAS app UUID (in a separate private GCP project or a dedicated `dev_deployed_app_id` app target), pass that exact same app UUID explicitly to both CXAS push and Cloud Run `--app-id` (because `deploy_cloud_run.sh` defaults to `deployed_app_id`, never `dev_deployed_app_id`), deploy a fresh Cloud Run `--service`, and confirm an explicitly restricted IAP audience. Remember that building the web container embeds `cloudbank/shared/rewards_merchants.json` into `cloudbank/web/dist`, so every IAP-authorized browser user can read the active partner catalogue.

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

2. Replace `cloudbank/shared/rewards_merchants.json` with your partner cities and merchants, setting `"catalog_mode": "partner_pilot"`, rate-neutral `offer_title` strings, and integer `discount_pct` values conforming to `cloudbank/shared/rewards_merchants.schema.json`.
3. Synchronize the catalogue across `assist_rewards`, the Google Maps toolset fake, `rewards_agent/instruction.txt` example outputs, and `evals/goldens/rewards_journeys.yaml`:

```bash
(cd cloudbank && uv run --locked python scripts/sync_shared.py --write)
```

Note that `sync_shared.py` updates `evals/goldens/rewards_journeys.yaml` dynamically for your swapped catalogue, whereas the two `sample_demo_only`-tagged scenarios in `cloudbank/evals/simulations/multi_product_simulations.yaml` assert the public sample cities and venues; filter out `sample_demo_only` or adapt those simulation criteria to your pilot cities when running `SimulationEvals`.

4. Run the offline verification gates (bundle, schema, controller, proxy Static Maps allowlist, and web tests adapt dynamically to any valid `partner_pilot` catalogue; only `make hygiene` intentionally checks that public `main` stays on `sample_demo`):

```bash
(cd cloudbank && uv run --locked cxas lint && uv run --locked python scripts/audit_agent.py --workspace=cxas_app/Cloudbank --report && uv run --locked pytest -v)
(cd cloudbank/proxy && uv run --locked pytest -v)
(cd cloudbank/web && npm test && npm run typecheck && npm run lint && npm run build)
```

5. **Pre-overwrite stop gate (backup + evaluation inventory):** Before overwriting the dedicated pilot CXAS app, export a verified backup into a private unique directory using `cxas pull`, inspect existing evaluations and confirm no active evaluation runs are in progress (use `cxas export` for any custom evaluations you want saved), and stop immediately if backup fails. `manage_app.py push` overwrites the target app, `run_golden_evals.py sync` deletes existing server evaluations on that target before recreating them, and `run_golden_evals.py run` cancels unrelated active evaluation runs on that target:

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

./cloudbank/scripts/deploy_cloud_run.sh \
  --project "${PILOT_PROJECT_ID}" \
  --location "${PILOT_LOCATION}" \
  --app-id "${PILOT_APP_ID}" \
  --region "${REGION}" \
  --service "${SERVICE_NAME}" \
  --service-account "${SA_EMAIL}" \
  --maps-static-api-key-secret "${STATIC_KEY_SECRET}" \
  --iap-members "${IAP_MEMBERS}" \
  --yes

gcloud iap web get-iam-policy \
  --project="${PILOT_PROJECT_ID}" \
  --resource-type=cloud-run \
  --region="${REGION}" \
  --service="${SERVICE_NAME}"
```
