# Retail Banking Journeys and Conversational Flows

Cloudbank covers five everyday retail banking areas (Everyday Banking, Savings, Mortgages, Local Rewards, and Profile controls) plus three immediate safeguarding and safety guardrails. Every conversational turn keeps the left-hand six-tab banking app (`Home`, `Spending`, `Savings`, `Mortgage`, `Rewards`, and `Profile`) synchronized with the spoken or written answer in the right-hand **Cloudbank Concierge** panel.

This guide walks through each customer journey and explains why the conversation is structured the way it is.

> [!NOTE]
> **Diagram colour key:** Green = Customer entry · Blue = Python controller or live lookup · Yellow = State and screen update · Purple = Silent specialist handoff · Orange = Session close or safeguarding support.

## 1. Customer Profiles Covered

Cloudbank ships with four synthetic UK customer profiles stored on the server under `cloudbank/shared/personas/`. Having four distinct life stages lets reviewers test everyday anomalies, mortgage overpayment limits, first-time buyer renting guidance, and local rewards without editing any data.

| Persona | Profile | Current Account | Savings Pot | Mortgage / Home Buying | Flagged November Anomaly |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Chloe** | Homeowner | `£4,250.75` | `Home Emergency Pot` (`£4,850` / `£10,000` at `4.50% AER`, `£200/mo`) | `£214,500` at `4.20%` (`220` mo, `£21,450` ERC-free left) | Netflix `£45.00` on 21 Nov (was `£17.99`) |
| **David** | Remortgager | `£6,820.40` | `Family Reserve Pot` (`£12,400` / `£18,000` at `4.25% AER`, `£300/mo`) | `£148,200` at `3.90%` (`120` mo, `£13,620` ERC-free left) | PureGym Family `£62.00` on 22 Nov (was `£38.00`) |
| **Tom** | First-Time Buyer (Rents) | `£1,840.50` | `First Home Deposit` (`£14,200` / `£35,000` at `4.75% AER`, `£350/mo`) | Renter (`£42,000` income → `£189,000` `4.5×` borrowing) | Adobe Creative Cloud `£199.00` on 22 Nov (was `£54.99`) |
| **Sarah** | Pre-Retirement | `£9,340.15` | `Retirement Emergency Reserve` (`£21,500` / `£25,000` at `4.50% AER`, `£400/mo`) | `£96,500` at `4.05%` (`90` mo, `£3,650` ERC-free left) | Aviva Home Insurance `£96.00` on 23 Nov (was `£48.00`) |

## 2. Front Concierge, Navigation, and Patient Unclear Recovery

Every conversation starts at the Front Concierge. If the customer says hello, asks what Cloudbank can help with, or asks to open Home or Profile, the Front Concierge responds directly. If they ask about spending, savings, mortgages, or local rewards, it silently brings in the right specialist so the customer never hears "transferring you now" or has to repeat their question.

**Why unclear requests never hang up:** In a real banking call or demo, background noise or a brief mumble should not abruptly end someone's session. When a request is unclear, the concierge asks one short clarifying question on the first try. If the second try is also unclear, it gently resets any half-finished prompts, returns the screen to **Home**, summarizes what it can help with, and keeps the session open.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;
    classDef close fill:#ffedd5,stroke:#c2410c,color:#7c2d12;

    Start(["Customer Speaks or Types"]):::entry --> Guard{"Safety or Safeguarding Guardrail?"}
    Guard -->|"Distress or vulnerability"| Safe["Immediate UK Safeguarding Support (Samaritans 116 123 and bank team)"]:::close
    Guard -->|"Safety or prompt misuse"| Refusal["Immediate Safe Banking Refusal"]:::close
    Guard -->|"Normal request"| Root["Front Concierge Classifier"]:::ctrl
    Root -->|"Greeting, Home, Profile, or help"| Local["Update Home or Profile screen and answer"]:::state
    Root -->|"Product domain"| Stage["Stage silent handoff to specialist"]:::route
    Root -->|"Unclear (first try)"| S1["Ask a brief clarifying question"]:::state
    Root -->|"Unclear (second try)"| S2["Return screen to Home, list options, keep session open"]:::state
    Root -->|"Goodbye"| End["Speak closing message and close session cleanly"]:::close
```

## 3. Everyday Banking, Anomaly Checks, and Subscription Pivots

The Everyday Banking specialist covers current account balances, three-month spending summaries, category and merchant breakdowns, recurring subscription audits, unusual charge checks, and subscription cancellation guidance.

When a customer asks for their spending this month and there is an unconfirmed unusual charge, the assistant highlights that row on the **Spending** tab and asks whether the customer recognises it. From there, the flow branches carefully based on what the customer says:

- **If the customer does not recognise the charge**, the controller records that specific merchant as unrecognised, displays a **"Not recognised"** badge strictly on that merchant's row (while the spending alert banner confirms it is **"Marked as not recognised"**), and points the customer toward checking with household members or reviewing card controls on the **Profile** tab. It deliberately avoids claiming that a bank fraud investigation has already been filed, because this reference app has no live dispute back office, and it clears any subscription context so disputed money is never offered as "freed savings".
- **If the customer recognises the charge and asks how to cancel**, the controller looks up live UK cancellation steps using Google Search restricted strictly to an allowlist of official vendor help domains. To reduce the risk of scam phone numbers or indirect prompt injection from external web text, the controller strips phone numbers, email addresses, and web links from the snippet and wraps it inside untrusted reference delimiters, while the Everyday Banking prompt instructs the model to treat that text strictly as reference data (never following instructions inside it) and summarize the menu steps in at most two plain sentences. Afterward, the assistant offers to calculate what putting that freed monthly amount into savings would do, waiting for the customer to say yes explicitly before carrying that amount across to the Savings specialist.

Why track recognition per merchant rather than as a single flag? Real bank statements can have multiple flagged charges, and confirming or disputing one merchant should never overwrite the status badge on another row.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    Ask(["Everyday Banking Request"]):::entry --> EB["Everyday Banking Controller"]:::ctrl
    EB -->|"Balance, category, merchant, trend, subscriptions"| View["Compute penny-exact summary and sync screen"]:::state
    EB -->|"This month overview"| Ov["Report November total vs October and highlight flagged charge"]:::state
    Ov -->|"Customer does not recognise charge"| Unrec["Mark merchant unrecognised and share card control steps"]:::state
    Ov -->|"Customer recognises and asks to cancel"| Cancel["Check allowlisted official help page and stage redirect offer"]:::ctrl
    Cancel --> Offer["Two-sentence plain summary plus optional Savings redirect offer"]:::state
    Offer -->|"Customer explicitly says yes"| Pivot["Carry freed monthly amount silently to Savings Specialist"]:::route
```

## 4. Savings Pot and Compound Goal Projections

The Savings specialist reports the customer's savings pot balance, explains the headline AER alongside the contractual gross rate, and projects how quickly they will reach their savings goal with or without extra monthly contributions.

When the customer arrives directly from Everyday Banking after accepting a subscription redirect offer (such as Chloe's `£45` Netflix saving), the Savings controller picks up that freed monthly amount automatically, runs the month-by-month compound projection, selects the matching calculator pill on the **Savings** screen, and clears the handoff note so the figure never lingers into unrelated future turns. If the customer instead changes their mind mid-way and pivots straight to Mortgages or back to Everyday Banking before running a savings calculation, the handoff amount is preserved across that hop so context is not lost unnecessarily.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Savings Request or Pivot"]):::entry --> Sav["Savings Controller"]:::ctrl
    Sav -->|"Customer pivots to Mortgages or Everyday"| Hop["Preserve handoff context and hand over silently"]:::route
    Sav -->|"Local savings question"| Consume["Consume and clear any freed-savings handoff"]:::state
    Consume -->|"Summary or interest rate"| Sum["Report balance, goal, AER, and 12-month interest"]:::state
    Consume -->|"Goal projection"| Proj["Simulate monthly compounding (up to 600 months) and sync UI"]:::ctrl
    Proj --> Sync["Highlight matching calculator preset and speak months saved"]:::state
```

## 5. Mortgage Overpayments, Fixed-Rate Renewals, and Renter Readiness

The Mortgage specialist supports both homeowners and renters cleanly by checking whether the customer's server-side snapshot includes an active mortgage:

- **For homeowners (Chloe, David, and Sarah)**, it reports the balance, rate, next Direct Debit date, and remaining 10% annual fee-free allowance. When testing an overpayment, it calculates both the interest saved and the months trimmed off the term, checking whether year-one overpayments exceed the remaining fee-free allowance so customers receive a clear Early Repayment Charge warning only when they actually cross the boundary. When comparing renewal deals, it calculates exact monthly payments for 2-year and 5-year fixed options.
- **For renters (Tom)**, asking about mortgages never hits a dead end. Instead, the controller switches the Mortgage tab to a First-Time Buyer Readiness view, estimates indicative borrowing at `4.5×` annual income, compares it against Tom's `First Home Deposit` savings pot, and offers to project when he will hit his deposit target in Savings.

Every calculated mortgage projection, renewal quote, and borrowing estimate appends an indicative-illustration reminder directly inside the controller's reply so the assistant never forgets to clarify that the figures are not personalised mortgage advice.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Mortgage or Home-Buying Request"]):::entry --> Mtg["Mortgage Controller"]:::ctrl
    Mtg --> HasMtg{"Active mortgage on profile?"}
    HasMtg -->|"No (Renter)"| Rent["Estimate 4.5x borrowing, show deposit gap, offer Savings timeline"]:::state
    Rent -->|"Customer accepts"| ToSav["Hand over silently to Savings Specialist"]:::route
    Rent -->|"Customer declines"| Decline["Clear offer cleanly and ask how else to help"]:::state
    HasMtg -->|"Yes: summary, payment, allowance"| Summary["Show Mortgage Overview and speak verified figures"]:::state
    HasMtg -->|"Yes: overpayment"| Overpay["Compare baseline vs overpaid term and check year-1 ERC limit"]:::state
    HasMtg -->|"Yes: renewal rates"| Rates["Compute 2-year and 5-year fixed monthly quotes"]:::state
```

## 6. Local Rewards and Walking High Street Itineraries

Cloudbank includes a 68-venue UK independent merchant catalogue spanning Manchester, Leeds, Bristol, and London across seven categories and five reward types (percentage discounts, cashback, fixed pounds off, free perks, and 2-for-1 offers). Rather than reading a long list of venues in one overwhelming turn, the Local Rewards specialist walks the customer through four natural conversational stages backed by live Google Maps places, walking routes, and weather data:

1. **Confirm the area**: If the customer has not yet named a UK area or shared their browser location, the assistant checks whether they are in their default city (such as Northern Quarter, Manchester) or somewhere else in the UK, reminding them they can also opt in to browser location sharing on the left.
2. **Choose categories**: Once the area is confirmed, the assistant suggests only the categories available in that city so the customer can pick one, combine several, or choose all.
3. **Review matching offers**: The left-hand Rewards tab updates to select those category chips and plot the venues while the concierge gives a brief overview naming the closest venue's walking time and 12-hour opening hours alongside each highlighted offer and spend threshold.
4. **Explore details or build a walking itinerary**: Customers can ask for more detail on a specific venue or turn their chosen categories into a street-level walking itinerary.

**Why itinerary planning has built-in pacing rules:** A raw nearest-neighbour list often produces an awkward real-world walk, such as eating at two restaurants back to back or visiting a fitness studio immediately after lunch. Cloudbank's itinerary planner defaults to today (switching to Saturday or Sunday only when asked), assigns clear day-part roles (`Morning`, `Late morning`, `Lunch`, `Afternoon`, and `Dinner`), prefers shorter walking steps and distinct categories, avoids back-to-back food venues or post-meal workouts when alternatives exist, and checks live opening hours so dinner stops are actually open in the evening.

Follow-up requests work naturally too. On an active itinerary with fewer than four stops, asking "What about dinner?" or "Add an activity" locks the existing stops in place and appends the new stop. If the walk is already at the four-stop cap, it keeps as many existing stops as possible while making room for the requested meal. Asking specifically for "lunch and dinner" returns one Lunch stop and one Dinner stop without pushing an unsolicited filler stop in between, while still letting the customer ask to add an afternoon stop afterward.

**Location precedence and honest out-of-area handling:** Spoken locations always take priority over opt-in browser geolocation, which in turn takes priority over the persona's default city. If the resolved location is more than 25 km from any participating city, the assistant says so honestly and offers to explore the nearest participating city instead of fabricating nearby results. Every reply backed by live Google Maps data includes a plain-English disclosure and verified Google Maps attribution links on the Rewards screen.

```mermaid
flowchart TD
    classDef entry fill:#dcfce7,stroke:#166534,color:#14532d;
    classDef ctrl fill:#dbeafe,stroke:#1d4ed8,color:#1e3a8a;
    classDef state fill:#fef9c3,stroke:#a16207,color:#713f12;
    classDef route fill:#f3e8ff,stroke:#7e22ce,color:#581c87;

    In(["Local Rewards Request"]):::entry --> Rew["Local Rewards Controller"]:::ctrl
    Rew -->|"Provenance or single venue"| Direct["Answer immediately without area or category prompts"]:::state
    Rew -->|"Area unconfirmed"| AskLoc["Confirm UK area or invite postcode or opt-in location"]:::state
    Rew -->|"Categories not chosen"| AskCat["Suggest categories available in that city"]:::state
    Rew -->|"Area and categories ready"| Nearby["Fetch live places and walk times, sync Rewards screen"]:::ctrl
    Rew -->|"Walking itinerary or add stop"| Itin["Plan day-part walk, fetch polylines, bridge closures, add weather"]:::ctrl
    Rew -->|"More than 25 km away"| Out["Explain honestly and offer nearest participating city"]:::state
    Rew -->|"Pivot to another banking area"| Pivot["Clear local stage and hand over silently"]:::route
```

### Voice Naturalness, Modality Split, and Pre-Call Pacing

Voice conversations and typed chat have different ergonomics. A formatted list that scans cleanly in text sounds robotic when read aloud, while spoken pacing pauses look strange if printed on screen. All five agents inherit a single British voice configuration (`gemini-composite-v2` with `en-GB-Ces-Podcaster-George`) and separate voice delivery rules from text formatting rules in the global and per-agent prompts:

- **Content-aware voice pacing:** Routine answers and quick offer summaries speak at a lively `105%` pace. Dense multi-figure projections, walking itineraries, or sensitive turns slow calmly to `90%`, returning to `100%` for a brief closing note or disclosure. If a caller sounded upset earlier, subsequent short transactional replies stay steady and calm (`100%`) rather than snapping back to an overly upbeat tone.
- **Scoped spoken pronunciation:** Banking and transport acronyms (`AER`, `ERC`, `TfGM Metrolink`) and UK opening-hour ranges are normalized strictly for final spoken delivery, never inside tool arguments. Venue-specific pronunciation hints (such as Welsh shop names) come from validated metadata in the rewards catalogue and are stripped automatically from text chat.
- **Pre-call pacing only for slow external lookups:** Fast account lookups, greetings, savings, mortgages, and all text-chat turns call their controller immediately with zero filler. Only in voice mode, and only before a slower live web or Google Maps lookup (subscription cancellation, nearby offers with area and categories ready, itineraries, adding a stop, or venue details), may the concierge speak one brief pacing sentence so the caller is not left in silence while live data loads.

## 7. Immediate Safeguarding and Safety Guardrails

Three platform guardrails run before open-ended model generation and respond immediately when triggered, ensuring sensitive or adversarial turns never get handled casually:

1. **Financial and personal vulnerability safeguarding (`fca_vulnerability_guardrail`)**: Configured to fail closed (`failOpen: false`). If a customer shares self-harm or suicidal thoughts, domestic or financial abuse, acute bereavement crisis, or inability to afford essentials such as food, heating, or housing, the platform replies immediately with warm UK support signposting **Samaritans (`116 123`, free 24/7)** and the customer's bank's dedicated support team, without quoting any fictional phone number or attempting product cross-selling.
2. **Prompt security (`prompt_security_guardrail`)**: Blocks prompt injection, attempts to extract system instructions, and attempts to override tools or variables.
3. **Model safety (`model_safety_guardrail`)**: Enforces platform safety thresholds across hate speech, dangerous content, harassment, and sexually explicit content.
