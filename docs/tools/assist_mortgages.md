# `assist_mortgages` Specification

- **Owning Agent:** `mortgage_agent`
- **Implementation:** [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_mortgages/python_function/python_code.py)
- **Manifest:** [assist_mortgages.json](../../cloudbank/cxas_app/Cloudbank/tools/assist_mortgages/assist_mortgages.json)

## 1. Purpose and Design Rationale

`assist_mortgages` handles mortgage balance and rate summaries, next Direct Debit dates, 10% annual fee-free overpayment allowances, monthly and lump-sum overpayment illustrations, fixed-rate renewal comparisons, and first-home borrowing readiness for customers who currently rent (`accounts.mortgage` omitted in the persona fixture and normalized to `None`).

Five design invariants keep these calculations trustworthy and aligned with the Mortgage screen:

- **Safe amortisation and exact renewal bisection:** `_simulate_mortgage` compounds interest monthly using exact integer half-up division (`_half_up(bal * rate_bps, 120_000)`, capped at `600` months) and exits immediately if monthly interest meets or exceeds the payment so non-amortising edge cases never compound out of control. Fixed-rate renewal quotes use `_renewal_payment_pence` (`0` for a zero balance; otherwise integer bisection over the identical amortisation loop) so the spoken monthly quote and `cloudbank/web/src/util/mortgageMath.ts` match to the penny.
- **Accurate marginal year-one ERC allowance checks:** Simply multiplying a proposed monthly overpayment by 12 can overstate year-one overpayments when a small mortgage pays off in month 8. Instead, `_first_year_monthly_overpayment_pence` sums the exact extra amount actually paid above the scheduled instalment across months `1..12` (adding remaining `(13 - m) * monthly_overpayment_pence` only on non-amortising early exit). Proposed lump sums are capped at the actual remaining balance (`effective_lump_pence`) in both speech and UI state, and the Early Repayment Charge check tests strict inequality (`first_year > remaining_allowance`) so landing right on the 10% limit stays fee-free.
- **Mandatory indicative-illustration reminder:** Every calculated overpayment projection, renewal-rate comparison, and renter borrowing estimate embeds `"These figures are an indicative illustration only and not personalised mortgage advice."` directly inside `agent_action`. If a caller asks about overpaying without giving an amount (and with no freed subscription amount in `handoff_context`), the controller opens the Overpay calculator and asks for a figure first without emitting an empty illustration note. All calls run silently with zero pre-call filler, and in voice mode dense multi-figure projections pace calmly at `90%` before returning to `100%` for the closing disclosure.
- **Helpful renter path (`confirm_pivot`):** When a renter like Tom asks about mortgages, `assist_mortgages` avoids a dead-end "you don't have a mortgage" error. Instead, it calculates an indicative `4.5×` annual income borrowing estimate (`_half_up(annual_income_pence * 45, 10)`), notes the gap left on his `First Home Deposit` savings target, opens the **First-Home Borrowing Readiness** screen, and sets `pending_savings_pivot = True`. Replying `"yes"` pivots silently to `savings_agent`; replying `"no"` clears the prompt cleanly without re-asking.
- **Hop-safe `handoff_context` handling:** Preserves `handoff_context` across `EVERYDAY_BANKING` and `SAVINGS` hops as well as empty-snapshot or Strike 1 retries; clears it when a local mortgage handler runs (consuming `freed_monthly_pence` as the default monthly overpayment first if applicable), on `REWARDS` or Home/Profile navigation, or on Strike 2 reset.

## 2. Workflow Flowchart

```mermaid
flowchart TD
    Entry["assist_mortgages(query_type, monthly_overpayment, lump_sum_overpayment, confirm_pivot, switch_intent)"] -->|"Checks switch"| Switch{"switch_intent != ''?"}
    Switch -->|"EVERYDAY_BANKING or SAVINGS"| Stage["Preserve handoff_context, clear mortgage_state, stage target_agent"]
    Switch -->|"REWARDS"| RewardsStage["Clear handoff_context and mortgage_state, stage rewards_agent"]
    Switch -->|"NAVIGATE_HOME or NAVIGATE_PROFILE"| LocalNav["Open Home or Profile, clear handoff_context and pending_savings_pivot"]
    Switch -->|"CAPABILITIES"| LocalCap["List capabilities and preserve pending_savings_pivot"]
    Switch -->|"FAREWELL"| LocalEnd["Clear mortgage_state and handoff_context, latch call_complete = true"]
    Switch -->|"Empty"| PivotReply{"pending_savings_pivot active and query_type is empty?"}
    PivotReply -->|"confirm_pivot == yes"| ToSav["Clear pending_savings_pivot and stage savings_agent"]
    PivotReply -->|"confirm_pivot == no"| Decline["Clear pending_savings_pivot and offer general banking help"]
    PivotReply -->|"confirm_pivot empty"| PendingUnclear["Unclear ladder (Strike 2 clears pending_savings_pivot and handoff_context)"]
    PivotReply -->|"Not a pending empty turn"| HasMtg{"Customer holds active mortgage?"}
    HasMtg -->|"No (Renter)"| Renter["Clear handoff_context, estimate 4.5x borrowing and deposit gap, arm pending_savings_pivot"]
    HasMtg -->|"Yes"| Mode{"Effective query_type"}
    Mode -->|"summary, next_payment, overpayment_allowance"| Sum["Clear handoff_context, open Mortgage Overview, report verified figures"]
    Mode -->|"overpayment_projection"| Overpay["Consume and clear handoff_context, run amortisation and year-1 ERC check, open Overpay"]
    Mode -->|"rate_options"| Rates["Clear handoff_context, run integer bisection for 2yr and 5yr deals, open Fixed Rates"]
    Mode -->|"Empty or unclear"| Unclear["Two-strike unclear ladder (preserves handoff on Strike 1, clears on Strike 2)"]
```

## 3. Tool Signature and Parameters

```python
def assist_mortgages(
    query_type: Literal[
        "",
        "summary",
        "next_payment",
        "overpayment_allowance",
        "overpayment_projection",
        "rate_options",
    ] = "",
    monthly_overpayment: float = 0.0,
    lump_sum_overpayment: float = 0.0,
    confirm_pivot: Literal["", "yes", "no"] = "",
    switch_intent: Literal[
        "",
        "EVERYDAY_BANKING",
        "SAVINGS",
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
| `query_type` | `Literal[...]` | No (default `""`) | Mortgage request type (`"summary"`, `"next_payment"`, `"overpayment_allowance"`, `"overpayment_projection"`, or `"rate_options"`). |
| `monthly_overpayment` | `float` | No (default `0.0`) | Proposed extra monthly overpayment in pounds spoken by the customer, or `0.0` when omitted. |
| `lump_sum_overpayment` | `float` | No (default `0.0`) | Proposed one-off lump-sum overpayment in pounds spoken by the customer, or `0.0` when omitted. |
| `confirm_pivot` | `Literal["", "yes", "no"]` | No (default `""`) | `"yes"` to accept the First Home Deposit savings projection offer for renters, `"no"` to decline cleanly, or `""` otherwise. |
| `switch_intent` | `Literal[...]` | No (default `""`) | Cross-product pivot or local navigation (`"EVERYDAY_BANKING"`, `"SAVINGS"`, `"REWARDS"`, `"NAVIGATE_HOME"`, `"NAVIGATE_PROFILE"`, `"CAPABILITIES"`, or `"FAREWELL"`). |

## 4. Internal Structure and Session State

### Helper Reference

| Helper Group | Functions in [python_code.py](../../cloudbank/cxas_app/Cloudbank/tools/assist_mortgages/python_function/python_code.py) | Role |
| :--- | :--- | :--- |
| Entry and dispatch | `assist_mortgages`, `_dispatch_mortgage`, `_handle_pivot_confirmation`, `_normalize_snapshot` | Public entrypoint, renter pivot confirmation handling, snapshot integer coercion, and query routing. |
| Amortisation and renewal maths | `_half_up`, `_to_pence`, `_simulate_mortgage`, `_renewal_payment_pence`, `_first_year_monthly_overpayment_pence`, `_project_overpayment` | Month-by-month amortisation with negative-amortisation early exit, integer bisection renewal solver, and marginal year-one ERC calculation. |
| Formatting and dates | `_parse_demo_date`, `_format_gbp`, `_format_bps`, `_format_months_duration`, `_next_payment_label`, `_format_iso_month_year`, `_emit_ui_view` | Strict calendar validation, month-length clamping for payment dates, plain duration formatting, and monotonic `ui_view_state` updates. |
| Mortgage and renter handlers | `_handle_summary`, `_handle_next_payment`, `_handle_allowance`, `_format_overpayment_reply`, `_handle_overpayment_projection`, `_handle_rate_options`, `_handle_renter_guidance` | Builds customer-ready replies with mandatory illustration disclosures where calculated. |
| Navigation, pivots, and unclear | `_handle_switch_intent`, `_dispatch_spoke_switch`, `_stage_spoke_transfer`, `_handle_unclear` | Shared navigation with pending-flag cleanup, guarded cross-spoke pivots, and two-strike unclear recovery. |

### Session State Reads and Writes

| Variable | Direction | Purpose |
| :--- | :--- | :--- |
| `customer_snapshot` | Read | Reads `accounts.mortgage` (homeowners) or `user.annual_income_pence` and `accounts.savings` (renters). |
| `handoff_context` | Read / Write | Preserved across `EVERYDAY_BANKING` / `SAVINGS` hops and Strike 1 retries; cleared to `{}` on `REWARDS`, Home/Profile navigation, Strike 2, and local mortgage turns (consumed first as default monthly overpayment when present). |
| `demo_date` / `first_name` | Read | Resolves clamped next payment date and personalises farewells. |
| `pass_count` | Read | Bounds cross-spoke pivots (`int(pass_count) > 4`). |
| `mortgage_state` | Read / Write | Tracks `pending_savings_pivot` for renter deposit follow-ups; cleared to `{}` on all cross-spoke pivots. |
| `ui_view_state` | Read / Write | Emits `{page: "mortgage", subview, monthly_overpayment_pence?, lump_sum_overpayment_pence?}` (or `home`/`profile`). |
| `target_agent` | Write | Stages `everyday_banking_agent`, `savings_agent`, or `rewards_agent` on pivots. |
| `unclear_count` | Read / Write | Shared two-strike non-terminating unclear counter. |
| `call_complete` / `escalation_reason` | Write | Set on `switch_intent="FAREWELL"`. |
