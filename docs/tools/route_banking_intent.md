# `route_banking_intent` Specification

- **Owning Agent:** `root_agent`
- **Implementation:** [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/route_banking_intent/python_function/python_code.py)
- **Manifest:** [route_banking_intent.json](../../cloudbank/cxas_app/Cloudbank/tools/route_banking_intent/route_banking_intent.json)

## 1. Purpose and Design Rationale

`route_banking_intent` is the Front Concierge controller attached to `root_agent`. Every new conversation begins here. Its job is to answer simple top-level turns directly (greetings, opening the Home or Profile screens, explaining what Cloudbank can help with, and saying goodbye) while silently handing product-specific requests off to the matching specialist (`everyday_banking_agent`, `savings_agent`, `mortgage_agent`, or `rewards_agent`).

Why route through a dedicated Front Concierge controller instead of letting the root prompt call `transfer_to_agent` directly? Staging the destination in session state lets the `before_model_guard` callback validate the agent name against an allowlist and execute the handoff silently right after the tool returns. The customer never hears awkward "transferring you now" filler and never has to repeat their opening question.

Core design invariants:

- **Single-key, fail-safe contract:** Always returns `{"agent_action": "..."}` and catches unexpected exceptions gracefully so an error never drops the live session.
- **Silent specialist handoffs:** Stages `context.state["target_agent"]` for specialist intents without ever using the words `"transfer"`, `"transferring"`, or `"connecting"`.
- **Consistent navigation and voice silence:** Greetings, Home or Profile navigation, capabilities summaries, and farewells share the same British English helpers used across all four spokes (`controller_common.py`). Because `route_banking_intent` runs locally in milliseconds, `root_agent` invokes it silently with zero pre-call filler in both voice and text modes.
- **Patient two-strike unclear handling:** Background noise or an ambiguous opener should not end a banking conversation. On Strike 1, `route_banking_intent` sets `unclear_count = "1"` and asks a short clarifying question. On Strike 2, it resets `unclear_count = "0"`, clears stale handoff context, opens the **Home** screen, lists all four banking areas, and keeps the session open.

## 2. Workflow Flowchart

```mermaid
flowchart TD
    Entry["route_banking_intent(intent, topic_hint)"] -->|"Checks closing"| Farewell{"intent == FAREWELL?"}
    Farewell -->|"Yes"| HFarewell["Latch call_complete = true and escalation_reason = CALL_COMPLETED"]
    Farewell -->|"No"| Domain{"Product specialist intent?"}
    Domain -->|"Yes"| HStage["Reset unclear_count and stage target_agent"]
    Domain -->|"No"| Greet{"intent == GREETING?"}
    Greet -->|"Yes"| HGreet["Reset unclear_count, open Home, build personalised greeting"]
    Greet -->|"No"| Nav{"NAVIGATE_HOME or NAVIGATE_PROFILE?"}
    Nav -->|"Yes"| HNav["Reset unclear_count, clear handoff_context, open Home or Profile"]
    Nav -->|"No"| Cap{"intent == CAPABILITIES?"}
    Cap -->|"Yes"| HCap["Reset unclear_count and list four banking areas"]
    Cap -->|"No"| HUnclear["Unclear ladder: Strike 1 asks again; Strike 2 opens Home and stays open"]
```

## 3. Tool Signature and Parameters

```python
def route_banking_intent(
    intent: Literal[
        "",
        "GREETING",
        "EVERYDAY_BANKING",
        "SAVINGS",
        "MORTGAGES",
        "REWARDS",
        "NAVIGATE_HOME",
        "NAVIGATE_PROFILE",
        "CAPABILITIES",
        "UNCLEAR",
        "FAREWELL",
    ] = "",
    topic_hint: str = "",
) -> dict:
```

| Parameter | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `intent` | `Literal[...]` | No (default `""`) | High-level banking intent spoken by the customer (`"GREETING"`, `"EVERYDAY_BANKING"`, `"SAVINGS"`, `"MORTGAGES"`, `"REWARDS"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, `"UNCLEAR"`, or `"FAREWELL"`). |
| `topic_hint` | `str` | No (default `""`) | Short summary of the customer's specific question, or `""` when none was given. |

## 4. Internal Structure and Session State

### Helper Reference

| Helper Group | Functions in [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/route_banking_intent/python_function/python_code.py) | Role |
| :--- | :--- | :--- |
| Entry and dispatch | `route_banking_intent`, `_dispatch_route` | Thin public entrypoint and top-level intent dispatcher. |
| Specialist routing | `_stage_domain_route` | Resets `unclear_count` and writes the chosen specialist to `target_agent`. |
| Greetings and local navigation | `_build_greeting`, `_shared_navigation_response`, `_capabilities_message`, `_emit_ui_view` | Builds time-of-day greetings, opens `home` or `profile` (clearing stale `handoff_context`), and increments `ui_view_state.seq`. |
| Unclear and farewell handling | `_handle_unclear`, `_increment_unclear`, `_unclear_reset_home_response`, `_farewell_response` | Runs the non-terminating two-strike unclear ladder and latches `call_complete = "true"` on farewell so `before_model_guard` closes cleanly. |

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `first_name` | Read | Personalises greetings and farewells (derived server-side by `cloudbank/proxy`). |
| `time_of_day` | Read | Chooses `"Good morning"`, `"Good afternoon"`, or `"Good evening"`. |
| `handoff_context` | Write | Cleared to `{}` on Home/Profile navigation, Strike 2 reset, and farewell. |
| `target_agent` | Write | Stages silent handoff for `before_model_guard`. |
| `ui_view_state` | Read / Write | Increments `seq` when opening `home` or `profile` (and on Strike 2 reset). |
| `unclear_count` | Read / Write | Tracks `"0"` or `"1"` across hub and spokes without ending the call on Strike 2. |
| `call_complete` | Write | Set to `"true"` on `FAREWELL`. |
| `escalation_reason` | Write | Set to `"CALL_COMPLETED"` on `FAREWELL`. |
