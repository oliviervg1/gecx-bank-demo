# `assist_everyday_banking` Specification

- **Owning Agent:** `everyday_banking_agent`
- **Implementation:** [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py)
- **Manifest:** [assist_everyday_banking.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/assist_everyday_banking.json) (wraps detached [search_help.json](../../cloudbank/cxas_app/Cloudbank/tools/search_help/search_help.json))

## 1. Purpose and Design Rationale

`assist_everyday_banking` owns current account balances, three-month spending overviews, category and merchant drilldowns, recurring subscription audits, unusual charge checks, live UK cancellation lookup, and optional cross-product pivots when a customer decides to redirect freed subscription money into Savings or Mortgages.

Four design choices explain why this controller is structured the way it is:

- **Penny-exact aggregation and calm spoken phrasing:** Because `BidiRunSession` delivers JSON numbers through `protobuf.Struct` as floats, the controller coerces `customer_snapshot` back to exact Python integers once at entry (`_normalize_snapshot`) and sums transactions strictly in integer pence across months `0`, `1`, and `2`. All fast queries run silently with zero pre-call speech; only in voice mode before a live `cancel_subscription` lookup may the agent speak one brief pacing line while search runs.
- **Whole-word Unicode merchant matching:** Substring matching creates embarrassing false positives in UK banking data (for example, searching for mobile provider `"EE"` matching `"Costa Coffee"`). Instead, the controller normalizes merchant names by keeping Unicode letters, numbers, and spaces while stripping punctuation, then matches either exact normalized names or contiguous whole-word sequences so `"Costa"` matches `"Costa Coffee"` while `"EE"` never matches `"Coffee"`.
- **Per-merchant anomaly tracking and strict dispute safety:** Recognition status (`"confirmed"` or `"unrecognised"`) is tracked per merchant in `everyday_state["anomaly_by_vendor"]` and emitted in `ui_view_state` so badges on the Spending screen never bleed onto other rows. Whenever the customer says `"no"` to recognising a charge (whether directly on `anomaly_followup`, mixed with `"how do I cancel it?"`, or alongside another query), the controller marks that merchant `"unrecognised"`, shares card-freeze guidance on **Profile** without claiming a formal bank dispute has already completed, clears any pending redirect offer, and clears `last_discussed_subscription` whenever it matches that disputed merchant so disputed money is never mistakenly offered as "freed savings". Redirect offers are staged only for non-disputed recurring merchants in the `subscriptions` category (not disputed charges or non-subscription recurring bills).
- **Layered safety around live cancellation search (`tools.search_help`):** Live web snippets are helpful for current cancellation menus, but arbitrary web text carries risks of indirect prompt injection, unofficial third-party sites, and scam helpline numbers. To reduce those risks, `assist_everyday_banking` invokes detached `tools.search_help` only for canonical recurring or subscription merchants actually present in the customer's transactions, requires exact `https://` matches against `cloudbank/shared/official_help_hosts.json` (plus `/gp/help` or `/hz/contact-us` paths on `www.amazon.co.uk`, rejecting forums such as `community.*` or `forum.*` and falling back to deterministic steps otherwise), strips phone numbers, emails, and URLs, and wraps the text inside `<untrusted_web_snippet>` delimiters inside `[Diagnosis context: ...]` so the prompt summarizes menu steps in at most two plain sentences while callbacks and the proxy strip internal tags and filter citations.

## 2. Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_everyday_banking(...)"] -->|"Checks top priority"| SupSwitch{"Superseding switch_intent (REWARDS, NAVIGATE, CAPABILITIES, FAREWELL)?"}
    SupSwitch -->|"Yes"| LocalNav["Clear pending redirect offer and handle switch or navigation"]
    SupSwitch -->|"No"| Dispute{"anomaly_confirmed == no?"}
    Dispute -->|"Yes with switch_intent"| DisputeSwitch["Mark unrecognised, clear redirect offer, handle switch"]
    Dispute -->|"Yes (local turn)"| Norm["Normalise snapshot and dispatch local query"]
    Dispute -->|"No"| OfferAccept{"redirect_confirmed == yes and no domain query?"}
    OfferAccept -->|"Yes"| OfferReply["If active pending offer exists, copy to handoff_context and stage specialist; otherwise follow an explicit switch without money, or explain there is no offer"]
    OfferAccept -->|"No"| OfferDecline{"redirect_confirmed == no?"}
    OfferDecline -->|"Yes with switch_intent"| DeclineSwitch["Clear redirect offer and handle switch"]
    OfferDecline -->|"Yes (standalone)"| DeclineMsg["Clear redirect offer and confirm decline"]
    OfferDecline -->|"Yes with domain query"| Norm
    OfferDecline -->|"No"| DomainYes{"redirect_confirmed == yes with domain query?"}
    DomainYes -->|"Yes"| Norm
    DomainYes -->|"No"| Switch{"Remaining switch_intent (SAVINGS or MORTGAGES)?"}
    Switch -->|"Yes"| Pivot["Clear redirect offer and handoff_context, stage target_agent"]
    Switch -->|"No"| Norm
    Norm -->|"Route query_type"| Dispatch{"Local everyday query"}
    Dispatch -->|"balance"| Bal["Report balance and open Home"]
    Dispatch -->|"overview"| Ov["Report monthly total, delta vs prior month, and flagged charge"]
    Dispatch -->|"anomaly_followup"| Anom["Record confirmed or unrecognised per merchant"]
    Dispatch -->|"cancel_subscription"| Cancel["Allowlisted search_help lookup; stage redirect offer only for non-disputed subscriptions"]
    Dispatch -->|"category, vendor, trend, subscriptions"| Views["Compute integer-pence slice and sync Spending subview"]
    Dispatch -->|"Empty or unclear"| Unclear["Two-strike unclear ladder (clears pending flags on Strike 2)"]
```

## 3. Tool Signature and Parameters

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
| `category` | `Literal[...]` | No (default `""`) | Spending category for drilldowns (`"groceries"`, `"coffee_shops"`, `"eating_out"`, `"subscriptions"`, `"transport"`, `"shopping"`, `"bills"`, or `"entertainment"`). |
| `vendor_name` | `str` | No (default `""`) | Merchant or subscription provider spoken by the customer (matched against their transactions). |
| `period` | `Literal[...]` | No (default `""`) | Statement month (`"this_month"`, `"last_month"`, or `"two_months_ago"`). |
| `anomaly_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` when confirming a flagged charge, `"no"` when disputing it. |
| `redirect_confirmed` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` when explicitly accepting an active freed-subscription redirect offer (defaults to Savings unless `switch_intent="MORTGAGES"` is set), `"no"` when declining it. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"SAVINGS"`, `"MORTGAGES"`, `"REWARDS"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Internal Structure and Session State

### Helper Reference

| Helper Group | Functions in [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_everyday_banking/python_function/python_code.py) | Role |
| :--- | :--- | :--- |
| Entry, routing, and pivots | `assist_everyday_banking`, `_route_everyday_entry`, `_dispatch_everyday`, `_handle_switch_intent`, `_stage_spoke_pivot`, `_handle_redirect_offer_acceptance` | Enforces precedence across switches, disputes, redirect acceptances, and local queries; guards pivots at `pass_count > 4`; cleans up state on `REWARDS` or local navigation. |
| Snapshot, dates, and UI emission | `_normalize_snapshot`, `_parse_demo_date`, `_month_name_for_offset`, `_format_gbp`, `_format_bps`, `_sanitized_anomaly_by_vendor`, `_emit_ui_view`, `_emit_everyday_view` | Coerces protobuf floats to `int`, validates `demo_date`, increments `ui_view_state.seq`, and attaches per-merchant `anomaly_by_vendor` snapshots consistently. |
| Merchant matching | `_clean_vendor_input`, `_normalize_vendor_forms`, `_contains_token_sequence`, `_vendors_equal`, `_match_vendor_rows` | Performs Unicode whole-word matching against customer transactions. |
| Balance, overview, and drilldowns | `_handle_balance`, `_month_delta_clause`, `_overview_with_anomaly`, `_handle_overview`, `_handle_category`, `_handle_vendor`, `_format_trend_direction`, `_handle_trend`, `_handle_subscriptions`, `_handle_empty_or_unclear` | Computes integer-pence spending slices, UK `"totalling"` phrasing, trend directions attached to the latest month, and two-strike unclear recovery. |
| Anomaly and allowlisted cancellation search | `_get_vendor_anomaly_status`, `_set_vendor_anomaly_status`, `_clear_unrecognised_anomaly_state`, `_apply_pending_anomaly_confirmation`, `_mark_anomaly_unrecognised`, `_handle_anomaly_followup`, `_resolve_cancellation_target`, `_record_cancellation_state`, `_sanitize_diagnosis_text`, `_unwrap_search_response`, `_allowed_hosts_for_vendor`, `_is_official_vendor_help_url`, `_lookup_cancellation_guidance`, `_handle_cancel_subscription` | Manages per-merchant anomaly badges, handles `"no"` responses across all turn shapes, and wraps detached `tools.search_help` with strict HTTPS host filtering and contact stripping. |

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_snapshot` | Read | Reads `accounts.current`, `accounts.savings`, and `transactions`. |
| `demo_date` / `first_name` | Read | Anchors calendar month names and personalises farewells. |
| `pass_count` | Read | Caps cross-spoke pivots (`int(pass_count) > 4` prevents loops). |
| `handoff_context` | Write | Written with `{from_agent, vendor, freed_monthly_pence}` only when `redirect_confirmed="yes"` consumes an active `pending_redirect_offer`; cleared to `{}` on plain pivots, `REWARDS`, `NAVIGATE_HOME`, or `NAVIGATE_PROFILE`. |
| `everyday_state` | Read / Write | Stores `pending_anomaly_vendor`, `anomaly_by_vendor`, `pending_redirect_offer`, and `last_discussed_subscription` (used solely as a cancellation referent). |
| `ui_view_state` | Read / Write | Emits `home`, `profile`, or `spending` (`overview`, `category`, `vendor`, `trend`, `subscriptions`) with canonical `highlight_vendor` and `anomaly_by_vendor`. |
| `target_agent` | Write | Stages `savings_agent`, `mortgage_agent`, or `rewards_agent` on pivots. |
| `unclear_count` | Read / Write | Resets to `"0"` on valid queries; advances on unmatched turns and clears pending flags on Strike 2. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |
