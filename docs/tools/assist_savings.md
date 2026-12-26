# `assist_savings` Specification

- **Owning Agent:** `savings_agent`
- **Implementation:** [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_savings/python_function/python_code.py)
- **Manifest:** [assist_savings.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_savings/assist_savings.json)

## 1. Purpose and Design Rationale

`assist_savings` owns savings pot summaries, explanations of headline AER versus contractual gross interest rates, and month-by-month compound goal projections.

Three design principles govern how this controller behaves:

- **Careful `handoff_context` lifecycle:**
  - *Applying a freed-subscription amount:* When a customer arrives from Everyday Banking after accepting a redirect offer (such as Chloe's `£45` Netflix saving), `assist_savings` uses `freed_monthly_pence` automatically if `extra_monthly_amount` was not spoken, phrasing the projection conditionally (*"Redirecting £45 a month from Netflix would lift..."*) without pretending the subscription has already been cancelled.
  - *When the amount is preserved:* If the customer immediately makes a corrective hop to Everyday Banking or Mortgages, or hits a missing-snapshot or Strike 1 unclear retry, `handoff_context` stays intact so context is not accidentally lost.
  - *When the amount is cleared:* As soon as a valid local savings handler runs, or when the customer pivots to Local Rewards (`REWARDS`), navigates to Home or Profile, says goodbye, or reaches Strike 2, `handoff_context` is cleared to `{}` so stale figures never bleed into later turns.
- **Gross rate for monthly compounding, AER for customer quotes:** UK savings accounts advertise an Annual Equivalent Rate (AER) to illustrate compounded annual returns, while monthly interest accrues using the contractual gross rate divided by 12. `assist_savings` compounds month by month up to `600` months using `_half_up(pot * gross_rate_bps, 120_000)` while quoting `aer_bps` in speech and headers, matching `cloudbank/web/src/util/savingsMath.ts` (`BigInt` `halfUp`) and `cloudbank/shared/parity_vectors.json` to the exact penny.
- **Concise British English delivery and zero filler:** `demo_date` is validated strictly as a real calendar date (`2000`–`2100`, defaulting to `2026-11-24`). Standard goal projections return two clear sentences without awkward parentheticals (with concise single-sentence replies when a goal is already reached or unreachable within 50 years), and `savings_agent` invokes `assist_savings` silently without pre-call pacing filler in both voice and text modes.

## 2. Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_savings(query_type, extra_monthly_amount, custom_target_amount, switch_intent)"] -->|"Checks switch"| Switch{"switch_intent != ''?"}
    Switch -->|"EVERYDAY_BANKING or MORTGAGES"| Stage["Preserve handoff_context and stage target_agent (pass_count guarded)"]
    Switch -->|"REWARDS"| RewardsStage["Clear handoff_context and stage rewards_agent"]
    Switch -->|"NAVIGATE_HOME, NAVIGATE_PROFILE, CAPABILITIES, FAREWELL"| LocalNav["Handle locally via shared navigation or farewell helper"]
    Switch -->|"Empty"| Norm["Normalise snapshot and validate demo_date (preserve handoff on retry)"]
    Norm -->|"Select handler"| Mode{"Effective query_type"}
    Mode -->|"summary"| Sum["Clear handoff_context, report pot balance and AER, sync Savings UI"]
    Mode -->|"interest_rate"| Rate["Clear handoff_context, explain AER vs gross and 12-month interest"]
    Mode -->|"projection (or defaulted from handoff / amount > 0)"| Proj["Consume and clear handoff_context, simulate compounding, sync Savings UI"]
    Mode -->|"Empty or unclear"| Unclear["Two-strike unclear ladder (preserves handoff on Strike 1, clears on Strike 2)"]
```

## 3. Tool Signature and Parameters

```python
def assist_savings(
    query_type: Literal["", "summary", "projection", "interest_rate"] = "",
    extra_monthly_amount: float = 0.0,
    custom_target_amount: float = 0.0,
    switch_intent: Literal[
        "",
        "EVERYDAY_BANKING",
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
| `query_type` | `Literal["", "summary", "projection", "interest_rate"]` | No (default `""`) | Savings question type (`"summary"`, `"projection"`, or `"interest_rate"`). |
| `extra_monthly_amount` | `float` | No (default `0.0`) | Additional monthly savings contribution in pounds spoken by the customer, or `0.0` when omitted. |
| `custom_target_amount` | `float` | No (default `0.0`) | Custom savings goal target in pounds spoken by the customer, or `0.0` to use their existing goal target. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"EVERYDAY_BANKING"`, `"MORTGAGES"`, `"REWARDS"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Internal Structure and Session State

### Helper Reference

| Helper Group | Functions in [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_savings/python_function/python_code.py) | Role |
| :--- | :--- | :--- |
| Entry and dispatch | `assist_savings`, `_dispatch_savings`, `_normalize_snapshot` | Public entrypoint, snapshot integer coercion, and handler routing. |
| Integer compounding maths | `_half_up`, `_to_pence`, `_project_savings_goal`, `_annual_interest_on_balance`, `_target_month_label` | Exact half-up division, clamped `Decimal` pound-to-pence conversion (`[0, £10,000,000]`), 600-month compound goal loop, 12-month interest calculation, and completion month formatting. |
| Savings handlers | `_handle_summary`, `_handle_interest_rate`, `_format_projection_reply`, `_handle_projection`, `_emit_ui_view` | Produces customer-ready replies (including current pot balance on standard projections, or 50-year projected balance when a target is unreachable) and updates `ui_view_state`. |
| Navigation, pivots, and unclear | `_handle_switch_intent`, `_dispatch_spoke_switch`, `_stage_spoke_transfer`, `_handle_unclear` | Shared Home/Profile/farewell handling, loop-guarded cross-spoke pivots, and two-strike unclear recovery. |

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_snapshot` | Read | Reads `accounts.savings` (`name`, `goal_name`, `balance_pence`, `gross_rate_bps`, `aer_bps`, `monthly_contribution_pence`, `goal_target_pence`). |
| `handoff_context` | Read / Write | Preserved on `EVERYDAY_BANKING` / `MORTGAGES` hops and Strike 1 retries; cleared to `{}` on `REWARDS`, Home/Profile navigation, Strike 2, and after local savings turns. |
| `demo_date` / `first_name` | Read | Anchors target completion month/year and personalises farewells. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4`). |
| `ui_view_state` | Read / Write | Emits `{page: "savings", extra_monthly_pence, custom_target_pence?}` (or `home`/`profile`). |
| `target_agent` | Write | Stages `everyday_banking_agent`, `mortgage_agent`, or `rewards_agent` on pivots. |
| `unclear_count` | Read / Write | Shared two-strike non-terminating unclear counter. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |
