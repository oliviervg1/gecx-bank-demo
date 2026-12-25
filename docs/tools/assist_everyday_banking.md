# `assist_everyday_banking` Specification

- **Owning Agent:** `everyday_banking_agent`
- **Implementation:** [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py) (thin entrypoint `assist_everyday_banking` delegating to `_dispatch_everyday`)
- **Manifest:** [assist_everyday_banking.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/assist_everyday_banking.json) (wraps [search_help.json](../../cloudbank/cxas_app/Cloudbank/tools/search_help/search_help.json))

## 1. Overview & Architectural Principles

`assist_everyday_banking` owns current account balances, 3-month statement overviews, category and vendor drilldowns, recurring subscription audits, flagged anomaly confirmations (`yes`/`no`), allowlisted UK subscription cancellation lookups via wrapped `tools.search_help`, and cross-product pivots carrying freed monthly subscription funds into Savings or Mortgages.

Core invariants:
- Exact integer-pence aggregation & natural spoken phrasing: normalises `protobuf.Struct` floats once via `_normalize_snapshot`, sums transactions strictly in integer pence across `month_offset` `0`, `1`, and `2`, uses UK `"totalling"` with trend direction attached to the latest month (`_handle_trend`), and formats `agent_action` with British English contractions and no parentheticals. In voice mode only, `everyday_banking_agent` may speak one brief pacing sentence before `query_type="cancel_subscription"`; all other queries and all text-mode turns stay silent before the tool call.
- Unicode whole-token vendor matching: matches canonical merchants in `snapshot["transactions"]` by exact normalised form (`_vendors_equal`) or whole-token sequence (`_contains_token_sequence`), so `"Costa"` matches `"Costa Coffee"` while `"EE"` never false-matches `"Coffee"`.
- Per-vendor anomaly & hardened `"no"` recognition handling: stores recognition outcomes per merchant in `everyday_state["anomaly_by_vendor"]` (`"confirmed"` or `"unrecognised"`) strictly on `is_anomaly` rows and emits `anomaly_by_vendor` inside `ui_view_state` so UI badges scope strictly per merchant. When `anomaly_confirmed == "no"` arrives on `anomaly_followup`, alongside `cancel_subscription` (*"I don't recognise that, how do I cancel it?"* in `_record_cancellation_state`), or deferred alongside `balance` / `overview` / `category` / `vendor` / `trend` / `subscriptions`, the charge is marked `"unrecognised"` with card-freeze guidance, `pending_anomaly_vendor` and `last_discussed_subscription` are cleared, and disputed charges are never marked `"confirmed"` or offered as freed savings. Re-ask prompts (`"Just to check..."`) also set `pending_anomaly_vendor`.
- Exact official-host allowlisted `tools.search_help`: invokes detached `tools.search_help` (`19` UK-primary `preferredDomains` and `"enableFakeMode": true` for `EvaluationToolCallBehaviour.FAKE` in NAIVE goldens; live Google Search in `BidiRunSession`) only for canonical recurring/subscription merchants present in `snapshot["transactions"]`, validates `urlsplit(url)` strictly for `https://` and an exact hostname match in `cloudbank/shared/official_help_hosts.json` (plus `/gp/help` or `/hz/contact-us` path prefixes on `www.amazon.co.uk`, rejecting user-content subdomains such as `community.*` or `forum.*` and falling back to deterministic steps otherwise), strips Unicode-dash/separator-punctuated 5+ digit phone runs, `tel:`/`phone:`/`call:` prefixes, `(at)` emails, and general `label.tld` domains via `_sanitize_diagnosis_text`, and wraps snippet text in `<untrusted_web_snippet>...</untrusted_web_snippet>` inside `[Diagnosis context: ...]` (summarized according to `everyday_banking_agent/instruction.txt` and stripped by `after_model_guard` and `relay.py`).

## 2. Complete Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_everyday_banking(...) -> _route_everyday_entry()"] --> SupSwitch{"Superseding switch_intent? (REWARDS / NAVIGATE_* / CAPABILITIES / FAREWELL)"}
    SupSwitch -->|"Yes"| LocalNav["Clear pending_redirect_offer + _handle_switch_intent()"]
    SupSwitch -->|"No"| Dispute{"anomaly_confirmed == 'no'?"}
    Dispute -->|"Yes + switch_intent"| DisputeSwitch["Clear pending_redirect_offer + _handle_switch_intent()"]
    Dispute -->|"Yes (local)"| Norm["Normalise customer_snapshot & dispatch local query"]
    Dispute -->|"No"| OfferAccept{"redirect_confirmed == 'yes' and no domain query?"}
    OfferAccept -->|"Yes"| OfferReply["_handle_redirect_offer_acceptance(): copy pending_redirect_offer to handoff_context + stage target_agent"]
    OfferAccept -->|"No"| OfferDecline{"redirect_confirmed == 'no'?"}
    OfferDecline -->|"Yes + switch_intent"| DeclineSwitch["Clear pending_redirect_offer + _handle_switch_intent()"]
    OfferDecline -->|"Yes (no domain query)"| DeclineMsg["Clear pending_redirect_offer + confirm decline"]
    OfferDecline -->|"Yes + domain query"| Norm
    OfferDecline -->|"No"| DomainYes{"redirect_confirmed == 'yes' + domain query?"}
    DomainYes -->|"Yes"| Norm
    DomainYes -->|"No"| Switch{"Remaining switch_intent (SAVINGS / MORTGAGES)?"}
    Switch -->|"Yes"| Pivot["_stage_spoke_pivot(): clear pending_redirect_offer, handoff_context = {}, stage target_agent"]
    Switch -->|"No"| Norm
    Norm --> Dispatch{"_dispatch_everyday(): query_type / inferred slot"}
    Dispatch -->|"balance"| Bal["_handle_balance() -> page: home"]
    Dispatch -->|"overview"| Ov["_handle_overview() -> page: spending, view: overview"]
    Dispatch -->|"anomaly_followup"| Anom["_handle_anomaly_followup(yes | no) on is_anomaly row"]
    Dispatch -->|"cancel_subscription"| Cancel["_handle_cancel_subscription(): allowlisted search_help + bind pending_redirect_offer"]
    Dispatch -->|"category / vendor / trend / subscriptions"| Views["Emit matching Spending subview + integer-pence summary"]
    Dispatch -->|"Empty / Unusable"| Unclear["_handle_empty_or_unclear(): increment unclear_count, clear pending on Strike 2"]
```

## 3. Tool Signature & Parameters

```python
def assist_everyday_banking(
    query_type: Literal[
        "",
        "balance",
        "overview",
        "category",
        "vendor",
        "trend",
        "subscriptions",
        "anomaly_followup",
        "cancel_subscription",
    ] = "",
    category: Literal[
        "",
        "groceries",
        "coffee_shops",
        "eating_out",
        "subscriptions",
        "transport",
        "shopping",
        "bills",
        "entertainment",
    ] = "",
    vendor_name: str = "",
    period: Literal["", "this_month", "last_month", "two_months_ago"] = "",
    anomaly_confirmed: Literal["", "yes", "no"] = "",
    redirect_confirmed: Literal["", "yes", "no"] = "",
    switch_intent: Literal[
        "",
        "SAVINGS",
        "MORTGAGES",
        "REWARDS",
        "NAVIGATE_HOME",
        "NAVIGATE_PROFILE",
        "CAPABILITIES",
        "FAREWELL",
    ] = "",
) -> dict:
```

| Parameter | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `query_type` | `Literal[...]` | No (default `""`) | Everyday banking action (`"balance"`, `"overview"`, `"category"`, `"vendor"`, `"trend"`, `"subscriptions"`, `"anomaly_followup"`, or `"cancel_subscription"`). |
| `category` | `Literal[...]` | No (default `""`) | Spending category for category drilldowns (`"groceries"`, `"coffee_shops"`, `"eating_out"`, `"subscriptions"`, `"transport"`, `"shopping"`, `"bills"`, `"entertainment"`). |
| `vendor_name` | `str` | No (default `""`) | Merchant or subscription provider spoken by the caller (resolved against `snapshot["transactions"]`). |
| `period` | `Literal[...]` | No (default `""`) | Statement month scope (`"this_month"`, `"last_month"`, or `"two_months_ago"`). |
| `anomaly_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` when confirming a flagged charge, `"no"` when disputing it. |
| `redirect_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` when explicitly accepting an active freed-subscription redirect offer (defaults to Savings unless `switch_intent="MORTGAGES"` is set), `"no"` when declining it. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"SAVINGS"`, `"MORTGAGES"`, `"REWARDS"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, `"FAREWELL"`). |

## 4. Sub-Flow Details & Session State Reads/Writes

### Helper Index ([python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py))

- `_normalize_snapshot`, `_parse_demo_date`, `_month_name_for_offset()`, `_format_gbp`, `_format_bps`, `_emit_ui_view`, `_sanitized_anomaly_by_vendor`, and `_emit_everyday_view`: coerce `protobuf.Struct` numbers to `int`, validate `demo_date` via `datetime.date` (spliced from `controller_common.py`), format currency and rates, increment `ui_view_state.seq`, and attach the working per-merchant `anomaly_by_vendor` snapshot through `_emit_everyday_view` on spending views and deferred balance Home transitions (while `_handle_switch_intent` augments the shared `NAVIGATE_HOME` / `NAVIGATE_PROFILE` frame directly when resolving a pending anomaly on navigation).
- `_normalize_vendor_forms`, `_contains_token_sequence`, `_vendors_equal`, and `_match_vendor_rows`: Unicode exact and whole-token vendor matching across customer transactions.
- `_route_everyday_entry`, `_apply_pending_anomaly_confirmation`, `_handle_switch_intent`, `_stage_spoke_pivot()`, and `_handle_redirect_offer_acceptance()`: linear entry routing precedence (preserving redirect offer acceptance, superseding switches, disputes, and mixed-turn domain queries), unified pending-anomaly resolution shared across switches and deferred domain queries, spoke-local navigation with pending-flag and `handoff_context` cleanup, `pass_count > 4` loop guard, `handoff_context` staging for `SAVINGS` / `MORTGAGES`, and unified `REWARDS` pivot cleanup.
- `_handle_balance()`, `_month_delta_clause()`, `_overview_with_anomaly()`, and `_handle_overview()`: current account balance, monthly spend totals, month-on-month delta, and unconfirmed anomaly prompt.
- `_clear_unrecognised_anomaly_state()`, `_mark_anomaly_unrecognised()`, `_handle_anomaly_followup()`, `_resolve_cancellation_target()`, `_record_cancellation_state`, `_sanitize_diagnosis_text`, `_unwrap_search_response`, `_lookup_cancellation_guidance`, and `_handle_cancel_subscription()`: per-vendor `anomaly_by_vendor` tracking (including `"no"` alongside cancellation or deferred queries) and exact `https://` official-host allowlisted detached `tools.search_help` wrapping with hardened contact-detail stripping and `<untrusted_web_snippet>` delimiters.
- `_handle_category()`, `_handle_vendor()`, `_format_trend_direction()`, `_handle_trend()`, `_handle_subscriptions()`, and `_handle_empty_or_unclear()`: per-view aggregations and bounded 2-strike unclear recovery.

### Session State Reads & Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_snapshot` | Read | Reads `accounts.current` (`current`), `accounts.savings` (`savings`), and `transactions`. |
| `demo_date` / `first_name` | Read | Anchors calendar month names and personalises farewells. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4` stops ping-pong loops). |
| `handoff_context` | Write | Populated with `{from_agent, vendor, freed_monthly_pence}` only when `redirect_confirmed="yes"` consumes an active `pending_redirect_offer`; cleared to `{}` on plain `switch_intent` pivots, `REWARDS`, `NAVIGATE_HOME`, or `NAVIGATE_PROFILE`. |
| `everyday_state` | Read / Write | Tracks `pending_anomaly_vendor`, `anomaly_by_vendor`, `pending_redirect_offer` (`{vendor, monthly_pence}` or `{}`), and `last_discussed_subscription` (used solely as a cancellation referent). |
| `ui_view_state` | Read / Write | Emits `home`, `profile`, or `spending` (`overview`, `category`, `vendor`, `trend`, `subscriptions`) with canonical `highlight_vendor` and authoritative per-merchant `anomaly_by_vendor`. |
| `target_agent` | Write | Stages `savings_agent`, `mortgage_agent`, or `rewards_agent` on cross-spoke pivots. |
| `unclear_count` | Read / Write | Resets to `"0"` on valid queries; increments across pending/unmatched turns and clears pending flags on Strike 2. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |
