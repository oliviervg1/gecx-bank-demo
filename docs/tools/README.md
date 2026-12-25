# Python Controller Specifications

Every agent in Cloudbank exposes one deterministic Python controller tool. Controllers own all `customer_snapshot` normalisation, exact integer-pence and basis-point math, local rewards catalogue resolution and Google Maps MCP orchestration, monotonic `ui_view_state` screen updates, 2-strike unclear recovery, and silent cross-agent routing via `context.state["target_agent"]`. Shared controller helpers (`_parse_iso_date_strict`, `_parse_demo_date`, `_emit_ui_view`, `_SPOKE_TARGETS`, `_stage_spoke_transfer`, `_dispatch_spoke_switch`, `_format_gbp`, `_format_bps`, `_half_up`, `_to_pence` using exact `Decimal` half-up rounding, `_capabilities_message`, `_farewell_response`, `_shared_navigation_response`, `_increment_unclear`, `_unclear_reset_home_response`) live in `cloudbank/cxas_shared/controller_common.py`; `cloudbank/scripts/sync_shared.py` strips its module header (`imports`/`TYPE_CHECKING`/docstring) and copies the shared helper body into every controller (with `assist_rewards` assembled deterministically from `cloudbank/cxas_shared/rewards/*.py`; any new runtime import in `controller_common.py` must also be declared in `_REWARDS_IMPORTS` and the four standalone controller headers).

## Controller Progression Across a Multi-Product Session

```mermaid
flowchart TD
    Entry(["Caller Turn"])
    R["route_banking_intent (root_agent)"]
    EB["assist_everyday_banking (everyday_banking_agent + detached allowlisted search_help)"]
    SAV["assist_savings (savings_agent)"]
    MTG["assist_mortgages (mortgage_agent)"]
    REW["assist_rewards (rewards_agent + detached google_maps MCP)"]

    Entry -->|"Initial hub turn"| R
    R -->|"target_agent = everyday_banking_agent"| EB
    R -->|"target_agent = savings_agent"| SAV
    R -->|"target_agent = mortgage_agent"| MTG
    R -->|"target_agent = rewards_agent"| REW
    EB <-->|"switch_intent + handoff_context"| SAV
    SAV <-->|"switch_intent + confirm_pivot"| MTG
    EB <-->|"switch_intent"| MTG
    REW <-->|"switch_intent"| EB
    REW <-->|"switch_intent"| SAV
    REW <-->|"switch_intent"| MTG
```

## Controller Specification Index

| Controller Tool | Owning Agent | Specification | Implementation Source |
| :--- | :--- | :--- | :--- |
| **`route_banking_intent`** | `root_agent` | [route_banking_intent.md](route_banking_intent.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/route_banking_intent/python_function/python_code.py) |
| **`assist_everyday_banking`** | `everyday_banking_agent` | [assist_everyday_banking.md](assist_everyday_banking.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py) |
| **`assist_savings`** | `savings_agent` | [assist_savings.md](assist_savings.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_savings/python_function/python_code.py) |
| **`assist_mortgages`** | `mortgage_agent` | [assist_mortgages.md](assist_mortgages.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_mortgages/python_function/python_code.py) |
| **`assist_rewards`** | `rewards_agent` | [assist_rewards.md](assist_rewards.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py) |

### Supporting Wrapped Grounding Tools

- **`search_help`** ([search_help.json](../../cloudbank/cxas_app/Cloudbank/tools/search_help/search_help.json), deterministic fake at [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/search_help/tool_fake_config/code_block/python_code.py)): detached `googleSearchTool` (with 19 UK-primary `preferredDomains` and never listed in any agent's `"tools"` array) invoked exclusively inside [`assist_everyday_banking`](assist_everyday_banking.md) when `query_type == "cancel_subscription"` matches a canonical subscription merchant in `snapshot["transactions"]`, enforcing the exact `https://` official help-host allowlist in `cloudbank/shared/official_help_hosts.json`. `search_help.json` retains `"enableFakeMode": true` (`ToolFakeConfig`) because CX Agent Studio requires per-tool `enableFakeMode` opt-in for `EvaluationToolCallBehaviour.FAKE` to intercept `tools.search_help` deterministically during NAIVE golden runs, while live `BidiRunSession` traffic executes real Google Search.
- **`google_maps`** ([google_maps.json](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/google_maps.json), deterministic fake at [python_code.py](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/tool_fake_config/code_block/python_code.py)): detached native `McpToolset` (`https://mapstools.googleapis.com/mcp`, `timeout: "5s"`, `serviceAccountAuthConfig`) invoked exclusively via `async_tools` inside [`assist_rewards`](assist_rewards.md) for `search_places`, `compute_routes` (with `includePolyline`), and `lookup_weather`. Retains `"enableFakeMode": true` (`ToolFakeConfig`) for offline tests and deterministic `FAKE`-mode NAIVE goldens while executing real Google Maps MCP calls in live sessions.
