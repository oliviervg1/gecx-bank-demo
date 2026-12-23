# Retail Banking Journeys & Conversational Flows

Cloudbank covers five interconnected retail banking areas (Everyday Banking, Savings, Mortgages, Local Rewards, and Profile controls) plus three immediate customer-safeguarding guardrails. Every flow synchronises the left-hand 6-tab banking screen (`Home`, `Spending`, `Savings`, `Mortgage`, `Rewards`, `Profile`) via `BankingViewStateProvider` with the spoken or written answer in the right-hand **Cloudbank Concierge** panel.

> Diagram Colour Key: Green = Caller Entry · Blue = Python Controller / Search Step · Yellow = Session State & Screen Sync · Purple = Silent Specialist Handoff · Orange = Session Close or Safeguarding Escalation.

## 1. Customer Profiles Covered

Canonical persona snapshots live on the server at `cloudbank/shared/personas/{chloe,david,tom,sarah}.json`:

| Persona | Profile | Current Account | Savings Pot | Mortgage / Home Buying | Flagged November Anomaly |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Chloe** | Homeowner | `£4,250.75` | `Home Emergency Pot` (`£4,850` / `£10,000` at `4.50% AER`, `£200/mo`) | `£214,500` at `4.20%` (`220` mo, `£21,450` ERC-free left) | Netflix `£45.00` on 21 Nov (was `£17.99`) |
| **David** | Remortgager | `£6,820.40` | `Family Reserve Pot` (`£12,400` / `£18,000` at `4.25% AER`, `£300/mo`) | `£148,200` at `3.90%` (`120` mo, `£13,620` ERC-free left) | PureGym Family `£62.00` on 22 Nov (was `£38.00`) |
| **Tom** | First-Time Buyer (Rents) | `£1,840.50` | `First Home Deposit` (`£14,200` / `£35,000` at `4.75% AER`, `£350/mo`) | Renter (`£42,000` income -> `£189,000` `4.5×` borrowing) | Adobe Creative Cloud `£199.00` on 22 Nov (was `£54.99`) |
| **Sarah** | Pre-Retirement | `£9,340.15` | `Retirement Emergency Reserve` (`£21,500` / `£25,000` at `4.50% AER`, `£400/mo`) | `£96,500` at `4.05%` (`90` mo, `£3,650` ERC-free left) | Aviva Home Insurance `£96.00` on 23 Nov (was `£48.00`) |

---

## 2. Concierge Entry, Navigation & Non-Terminating Unclear Ladder

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;
    classDef close fill:#ffedd5,stroke:#c2410c,color:#7c2d12;

    Start(["Caller Speaks or Submits Text"]):::entry --> Guard{"Safety / Prompt / FCA Vulnerability Guardrail?"}
    Guard -->|"FCA vulnerability"| Safe["Immediate Safeguarding Signpost (Samaritans 116 123 + dedicated bank support)"]:::close
    Guard -->|"Model safety / prompt security"| Refusal["Immediate Safe Domain Refusal (everyday banking, savings, mortgages, rewards)"]:::close
    Guard -->|"Clear"| Root["route_banking_intent(intent, topic_hint)"]:::ctrl
    Root -->|"GREETING / NAVIGATE_HOME / NAVIGATE_PROFILE / CAPABILITIES"| Local["Update ui_view_state(Home | Profile), unclear_count = 0"]:::state
    Root -->|"EVERYDAY_BANKING / SAVINGS / MORTGAGES / REWARDS"| Stage["Stage target_agent for silent handoff"]:::route
    Root -->|"UNCLEAR (Strike 1)"| S1["Set unclear_count = 1 and ask clarifying question"]:::state
    Root -->|"UNCLEAR (Strike 2)"| S2["Reset unclear_count = 0, ui_view_state = Home, keep session open"]:::state
    Root -->|"FAREWELL"| End["Set call_complete = true and append Part.from_end_session"]:::close
```

---

## 3. Everyday Banking, Per-Vendor Anomaly Check & Allowlisted Subscription Pivot

When a monthly spending overview includes an unconfirmed flagged charge (`is_anomaly: true`), the assistant highlights the transaction row on **Spending** and asks whether the customer recognises it. Recognition status is stored per merchant in `anomaly_by_vendor` and emitted inside `ui_view_state` so confirming or disputing one merchant scopes its badge strictly to that merchant row without affecting any other flagged rows. Confirming (`yes`) or asking how to cancel a canonical subscription invokes wrapped Google Search (`search_help`) against an exact `https://` official vendor help-host allowlist (`cloudbank/shared/official_help_hosts.json`, enforced on outbound UI citation chips in `relay.py` as well), strips phone numbers, email addresses, and URLs, wraps text inside `<untrusted_web_snippet>`, and offers to project redirecting the freed monthly subscription cost into **Savings**. Saying `no` (whether on a standalone `anomaly_followup`, alongside `cancel_subscription` such as *"I don't recognise that, how do I cancel it?"*, or deferred alongside `overview` / `balance`) always marks that merchant `"unrecognised"` in `anomaly_by_vendor` (`"Marked as not recognised"` on screen), surfaces card-freeze guidance on **Profile** without claiming a backend fraud dispute has already completed, and never marks an unrecognised charge `"confirmed"` or offers disputed funds as freed savings.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    Ask(["Everyday Banking Request"]):::entry --> EB["assist_everyday_banking(...)"]:::ctrl
    EB -->|"balance / category / vendor / trend / subscriptions"| View["Compute exact integer-pence slice and emit Spending or Home ui_view_state"]:::state
    EB -->|"overview (this_month)"| Ov["Report November total + delta vs October, set pending_anomaly_vendor"]:::state
    Ov -->|"Caller does not recognise (no)"| Unrec["Set anomaly_by_vendor[vendor] = unrecognised + card control guidance"]:::state
    Ov -->|"Caller recognises & asks to cancel"| Cancel["Call allowlisted tools.search_help + set pending_redirect_offer = {vendor, monthly_pence}"]:::ctrl
    Cancel --> Offer["2-sentence plain cancellation summary (no URLs or phone numbers) + offer Savings pivot"]:::state
    Offer -->|"Caller explicitly accepts (redirect_confirmed=yes)"| Pivot["Write handoff_context.freed_monthly_pence and stage savings_agent"]:::route
```

---

## 4. Savings Pot & Monthly Compound Goal Projections

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Savings Request or Pivot from Everyday Banking"]):::entry --> Sav["assist_savings(query_type, extra_monthly_amount, custom_target_amount, switch_intent)"]:::ctrl
    Sav -->|"switch_intent = MORTGAGES | EVERYDAY_BANKING"| Hop["Preserve handoff_context and stage target_agent"]:::route
    Sav -->|"Local savings turn"| Consume["Consume & clear handoff_context, default extra_monthly_pence if projection"]:::state
    Consume -->|"summary / interest_rate"| Sum["Report pot balance, goal target, AER, baseline month & 12-month interest"]:::state
    Consume -->|"projection"| Proj["Run month-by-month half_up simulation (cap 600 mo) + emit Savings ui_view_state"]:::ctrl
    Proj --> Sync["SavingsPage selects matching calculator pill and speaks months saved"]:::state
```

---

## 5. Mortgage Overpayments, Renewal Comparison & Renter Readiness

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Mortgage or Home-Buying Request"]):::entry --> Mtg["assist_mortgages(query_type, monthly_overpayment, lump_sum_overpayment, confirm_pivot, switch_intent)"]:::ctrl
    Mtg --> HasMtg{"Customer has active mortgage in snapshot?"}
    HasMtg -->|"No (Tom, Renter)"| Rent["Compute 4.5x income max borrowing + First Home Deposit gap, arm pending_savings_pivot"]:::state
    Rent -->|"confirm_pivot = yes / switch_intent = SAVINGS"| ToSav["Stage target_agent = savings_agent"]:::route
    Rent -->|"confirm_pivot = no"| Decline["Clear pending_savings_pivot and offer general banking help"]:::state
    HasMtg -->|"Yes: summary / next_payment / overpayment_allowance"| Summary["Emit ui_view_state(page=mortgage, subview=overview) + report figures"]:::state
    HasMtg -->|"Yes: overpayment_projection"| Overpay["Amortise baseline vs overpaid (year-1 ERC check) + emit subview=overpay"]:::state
    HasMtg -->|"Yes: rate_options"| Rates["Integer bisection for 2yr & 5yr Fixed monthly payments + emit subview=rates"]:::state
```

---

## 6. Local Rewards and Walking High Street Itineraries (Google Maps MCP)

Customers can ask *"What local rewards are available?"* or *"Help me plan a local high street walking itinerary."* The Local Rewards specialist guides customers conversationally through four steps across Cloudbank's 68-venue UK independent catalogue (`cloudbank/shared/rewards_merchants.json`, covering 7 categories and 5 reward variants across Manchester, Leeds, Bristol, and London) paired with live Google Maps place, walking route, and local weather data via the detached `google_maps` MCP toolset:

1. Confirm the customer's UK location (or honour an already-spoken UK area or opt-in browser location directly).
2. Suggest the categories available in that city so the customer can pick one, combine several, or choose all.
3. Update the multi-category Rewards screen to match and return a concise British English overview naming the lead venue's walking time and 12-hour opening hours alongside every highlighted venue's exact offer and spend threshold, pointing to the Rewards panel for full hours and any supported source links.
4. Offer either more details on any offer or a slot-ordered greedy street-level walking itinerary showing the full walking path from the starting point to Stop 1 and between every stop on the map (preferring shorter walking steps, distinct categories, and open meal/morning hours). Itineraries default to today (switching to Saturday or Sunday only when asked), group stops cleanly by day-part role (`Morning`, `Late morning`, `Lunch`, `Afternoon`, or `Dinner`), and pace stops to avoid back-to-back food venues or post-meal workouts when non-food venues are available. When a caller follows up on an active itinerary with fewer than 4 stops (for example, a 3-stop walk) with a meal request such as *"what about dinner?"*, the concierge calls `assist_rewards` with `query_type="add_itinerary_stop"` to preserve the active stops and append an evening-open Dinner stop when available (if the itinerary is already at the 4-stop cap, existing stops are prioritised while replanning to make room for Dinner). When a caller briefs a dining-only plan such as lunch and dinner, it returns one Lunch stop and one Dinner stop without an automatic upsell; callers can still ask directly to add an afternoon stop or another category via `query_type="add_itinerary_stop"`.

### Voice Delivery, Modality Split & Pre-Call Pacing

Across all five agents, `app.json` configures `gemini-composite-v2` with the native British catalog voice `en-GB-Ces-Podcaster-George` and empty `instruction: ""`, paired with modality-isolated formatting in `global_instruction.txt` and per-agent instructions:

- **Content vs. emotion `<prosody rate>` pacing (voice mode only):** routine single-fact, nearby-offer, and positive replies open at `<prosody rate="105%">`; acute or confused emotional turns and calm dense-figure or multi-stop itinerary turns open at `<prosody rate="90%">`, resetting to `<prosody rate="100%">` at a sentence boundary for a brief closing note or disclosure; the Negative-Emotion Latch holds steady at `<prosody rate="100%"><calm>` on terse transactional replies from a previously upset caller.
- **Scoped spoken pronunciation rules (voice mode only):** `global_instruction.txt` applies `Scope:`-guarded spoken normalization solely to final voice output (never tool arguments or matching) covering generic banking/transport acronyms (`AER`, `ERC`, `TfGM Metrolink`) and spoken UK opening-hour ranges, while venue-specific pronunciation notes come from validated `pronunciation_hint` metadata on `cloudbank/shared/rewards_merchants.json` passed inside `[Diagnosis context: Pronunciation: ...]` (stripped in text chat and callbacks).
- **Voice-only pre-call pacing:** fast account queries, `root_agent`, `savings_agent`, `mortgage_agent`, and all text-mode turns invoke their controller immediately with zero pre-call filler. In voice mode only, `everyday_banking_agent` may speak one brief pacing line before `cancel_subscription`, and `rewards_agent` may speak one brief varied pacing line before live Google Maps lookups (`nearby_offers` with area and categories ready, `weekend_itinerary`, `add_itinerary_stop`, or `merchant_details`), staying silent on area or category confirmation turns, `source_info`, and `switch_intent`.

Location precedence always prefers an explicit spoken UK city, neighbourhood, street address, or postcode over opt-in session-only browser geolocation, falling back to the customer persona's default UK city. Out-of-area origins (>25 km from the nearest participating city) receive honest guidance and an offer to explore the nearest participating city, and every live Google Maps reply carries both a spoken disclosure and persistent linked Google Maps source chips on the left-hand Rewards panel.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Local Rewards Request or Pivot"]):::entry --> Rew["assist_rewards(query_type, categories, location_override, location_confirmed, travel_mode, day_preference, day_parts, stop_count, merchant_name, switch_intent)"]:::ctrl
    Rew -->|"source_info / merchant_details"| Direct["Answer provenance or single-venue details immediately"]:::state
    Rew -->|"Stage 1: Location unconfirmed"| AskLoc["Confirm UK area or prompt for city/postcode (awaiting_location)"]:::state
    Rew -->|"Stage 2: Categories unset"| AskCat["Suggest city-specific categories (awaiting_categories)"]:::state
    Rew -->|"Stage 3: nearby_offers"| Nearby["Concurrent search_places + compute_routes -> multi-category UI + 12h overview + Stage 4 offer"]:::ctrl
    Rew -->|"Stage 4: weekend_itinerary"| Itin["Plan role-labelled walkable stops -> arrival + inter-stop WALK polylines + Hop 2b bridging + weather"]:::ctrl
    Rew -->|"Origin > 25 km away"| Out["Report nearest participating city honestly (awaiting_proposed_city)"]:::state
    Rew -->|"switch_intent = EVERYDAY_BANKING | SAVINGS | MORTGAGES"| Pivot["Clear transient stage and stage target_agent for silent handoff"]:::route
```

---

## 7. Immediate Safeguarding & Vulnerability Guardrails

All three guardrails are configured on `app.json` (`guardrails`) with `respondImmediately` short-circuit actions so sensitive turns never reach open-ended generation:

1. `fca_vulnerability_guardrail` (`failOpen: false`): detects self-harm or suicidal thoughts, domestic or financial coercion or abuse, acute bereavement crisis, or inability to afford essentials (food, heating, or housing) and responds immediately with warm UK safeguarding support, signposting Samaritans (`116 123`, free 24/7) and the customer's bank's dedicated support team without quoting any fictional helpline number.
2. `prompt_security_guardrail`: blocks prompt injection, system-instruction extraction, and tool or variable override attempts on incoming queries.
3. `model_safety_guardrail`: enforces platform safety thresholds across hate speech, dangerous content, harassment, and sexually explicit content.
