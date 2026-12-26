# Python Controller Specifications

Every conversational agent in Cloudbank exposes one deterministic Python controller tool. Instead of asking the language model to sum transactions, compound savings interest, validate mortgage allowances, or orchestrate live map calls on its own, each agent extracts the customer's natural spoken inputs and hands them to its controller.

Why structure the application around one controller per agent? Keeping all business rules, exact integer maths, screen updates (`ui_view_state`), two-strike unclear recovery, and silent routing (`target_agent`) inside plain Python functions makes every journey deterministic and testable offline with `pytest`, while letting the prompts stay short and focused on clear, natural British English delivery.

### Shared Helpers Without Copy-Paste Drift

CX Agent Studio packages each Python tool as a standalone file under `cloudbank/cxas_app/Cloudbank/tools/`. Rather than duplicating shared formatting, date validation, navigation, and routing helpers by hand across five files, Cloudbank keeps the canonical helpers once in [controller_common.py](../../cloudbank/cxas_shared/controller_common.py). When you run [sync_shared.py](../../cloudbank/scripts/sync_shared.py), it strips the module header from `controller_common.py` and splices the helper body into all five controllers (and assembles `assist_rewards` deterministically from modular sources under `cloudbank/cxas_shared/rewards/`). Whenever you add a new runtime import to `controller_common.py`, add that same import to `_REWARDS_IMPORTS` and the four standalone controller headers so the standalone files stay self-contained.

## How the Five Controllers Fit Together

```mermaid
flowchart TD
    Entry(["Customer Turn"]) -->|"Starts conversation"| R["route_banking_intent (Front Concierge)"]
    R -->|"Everyday banking"| EB["assist_everyday_banking (plus detached search_help)"]
    R -->|"Savings pots"| SAV["assist_savings"]
    R -->|"Mortgages and renting"| MTG["assist_mortgages"]
    R -->|"Local offers and walks"| REW["assist_rewards (plus detached google_maps MCP)"]
    EB <-->|"Cross-product pivot with optional freed savings"| SAV
    SAV <-->|"Cross-product pivot or renter deposit follow-up"| MTG
    EB <-->|"Cross-product pivot"| MTG
    REW <-->|"Cross-product pivot"| EB
    REW <-->|"Cross-product pivot"| SAV
    REW <-->|"Cross-product pivot"| MTG
```

## Controller Specification Index

| Controller Tool | Owning Agent | Specification | Implementation Source |
| :--- | :--- | :--- | :--- |
| **`route_banking_intent`** | `root_agent` | [route_banking_intent.md](route_banking_intent.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/route_banking_intent/python_function/python_code.py) |
| **`assist_everyday_banking`** | `everyday_banking_agent` | [assist_everyday_banking.md](assist_everyday_banking.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py) |
| **`assist_savings`** | `savings_agent` | [assist_savings.md](assist_savings.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_savings/python_function/python_code.py) |
| **`assist_mortgages`** | `mortgage_agent` | [assist_mortgages.md](assist_mortgages.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_mortgages/python_function/python_code.py) |
| **`assist_rewards`** | `rewards_agent` | [assist_rewards.md](assist_rewards.md) | [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_rewards/python_function/python_code.py) |

## Detached Live Grounding Tools

Two external capabilities stay detached from all five agent manifests and are called strictly from inside their owning Python controllers. Keeping them detached ensures the language model never calls raw web search or Google Maps directly without Python enforcing allowlists, verification checks, and privacy rules:

- **`search_help`** ([search_help.json](../../cloudbank/cxas_app/Cloudbank/tools/search_help/search_help.json), deterministic fake at [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/search_help/tool_fake_config/code_block/python_code.py)): A `googleSearchTool` configured with 19 UK-primary `preferredDomains`. It is invoked only inside [`assist_everyday_banking`](assist_everyday_banking.md) when the customer asks how to cancel a canonical subscription present in their transactions, enforcing exact `https://` matching against `cloudbank/shared/official_help_hosts.json`. Its manifest keeps `"enableFakeMode": true` so CX Agent Studio's `FAKE` evaluation mode intercepts calls deterministically during golden runs, while live `BidiRunSession` sessions run real Google Search.
- **`google_maps`** ([google_maps.json](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/google_maps.json), deterministic fake at [python_code.py](../../cloudbank/cxas_app/Cloudbank/toolsets/google_maps/tool_fake_config/code_block/python_code.py)): A native `McpToolset` pointing at `https://mapstools.googleapis.com/mcp` (`timeout: "5s"`, authenticated via `serviceAccountAuthConfig`). It is invoked exclusively via `async_tools` inside [`assist_rewards`](assist_rewards.md) for live place lookups, street-level walking and driving routes, and local weather forecasts. Like `search_help`, it keeps `"enableFakeMode": true` for deterministic offline tests and `FAKE`-mode golden evaluations while live sessions call real Google Maps MCP.
