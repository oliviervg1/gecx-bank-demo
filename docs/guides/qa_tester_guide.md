# Cloudbank QA Tester Guide

> [!NOTE]
> **Scope and test data rule:** This guide is written strictly in customer-facing language for QA testers evaluating Cloudbank by voice or typed chat. Every customer profile, balance, transaction, savings pot, and mortgage figure below is active and routable as of the statement date **24 November 2026**.

## 1. Getting Ready to Test

1. **Open the app in Chrome:** Visit either your local workstation URL (`http://localhost:5173/`) or the hosted HTTPS Cloud Run demo URL shared by your administrator. If the hosted demo uses invited reviewer sign-in, complete the sign-in screen first (see Scenario G below).
2. **Confirm the concierge is ready:** Check that the green **Hold to talk** button appears in the top-right header and the **Cloudbank Concierge** panel on the right displays *"How can I help today, Chloe?"*.
3. **Speaking and stopping long replies:** Press and hold **Hold to talk** while speaking and release when you finish, or focus the button and press **Enter** or **Space** to start and again to send. Allow microphone access if Chrome prompts you. (Appending `?ptt=0` to the URL switches to continuous listening mode with a live **Listening** / stop control.) Whenever the concierge is speaking a lengthy reply or goodbye, a **Stop** button appears right beside **Speaking** in the top header (on both desktop and mobile views, even when the mobile chat panel is closed) so you can silence the turn immediately without typing a follow-up question. In default Push-to-Talk mode, the microphone stays off after you select **Stop**; if continuous listening (`?ptt=0`) was already active, listening resumes right away (select **Listening** to turn the microphone off).
4. **Typing (no microphone needed):** Even if microphone access is blocked, click a starter question or type into *"Ask your Cloudbank concierge..."* at the bottom of the right-hand panel and press **Send**. If the session is still connecting, one typed message queues and sends automatically once ready while **Send** stays disabled (your draft stays intact so you can keep typing afterward). If the connection fails before sending, the turn shows *"Not sent. Resubmit after reconnecting."* so you can resend it once reconnected.
5. **Switching customers and signing out:** Use the customer selector in the top bar (available on desktop and narrow mobile screens) to switch between **Chloe · Homeowner**, **David · Remortgager**, **Tom · First-Time Buyer**, and **Sarah · Pre-Retirement**. Notice that Cloudbank has two separate sign-out controls:
   - **Profile → Log out securely** (in both local and hosted builds) locks the mock banking view and clears the conversation until you click **Sign back in**. It does not end your hosted login session.
   - **Sign out** in the top header (hosted deployments only, staying visible even while the mock banking screen is locked or a session-expired banner is shown) ends your real hosted authentication session so you can switch accounts. You can also test card freeze notifications on the **Profile** tab, which appear as an on-screen toast banner.

---

## 2. Active Customer Profiles (Statement Date: 24 November 2026)

| Customer Selector | Current Account | Savings Pot & Goal | Mortgage / Home-Buying Position | Unusual November Charge |
| :--- | :--- | :--- | :--- | :--- |
| **Chloe · Homeowner** | `£4,250.75` | **Home Emergency Pot:** `£4,850.00` of `£10,000.00` (`4.50% AER`, `£200.00/mo`) | `£214,500.00` balance at `4.20%` (`£1,399.71/mo`, `£21,450.00` fee-free overpayment room) | **Netflix** `£45.00` on 21 Nov (up from `£17.99`) |
| **David · Remortgager** | `£6,820.40` | **Family Reserve Pot:** `£12,400.00` of `£18,000.00` (`4.25% AER`, `£300.00/mo`) | `£148,200.00` balance at `3.90%` (`£1,493.42/mo`, `£13,620.00` fee-free overpayment room) | **PureGym Family** `£62.00` on 22 Nov (up from `£38.00`) |
| **Tom · First-Time Buyer** | `£1,840.50` | **First Home Deposit:** `£14,200.00` of `£35,000.00` (`4.75% AER`, `£350.00/mo`) | Rents (`£42,000.00` annual income; `£189,000.00` indicative borrowing) | **Adobe Creative Cloud** `£199.00` on 22 Nov (up from `£54.99`) |
| **Sarah · Pre-Retirement** | `£9,340.15` | **Retirement Emergency Reserve:** `£21,500.00` of `£25,000.00` (`4.50% AER`, `£400.00/mo`) | `£96,500.00` balance at `4.05%` (`£1,245.10/mo`, `£3,650.00` fee-free overpayment room left) | **Aviva Home Insurance** `£96.00` on 23 Nov (up from `£48.00`) |

---

## 3. End-to-End Test Scenarios

### Scenario A: Chloe (Spending Check, Subscription Cancellation, and Multi-Product Planning)

Select **Chloe · Homeowner** in the top bar.

1. **Monthly spending and price-jump check**
   - **Say or type:** *"Give me a quick look at my spending this month."*
   - **Expected screen:** Left side opens **Spending** (`£2,018.64`, `+£77.15 vs October`) with the **21 Nov Netflix (£45.00)** row highlighted; right-hand header shows **Everyday Banking**.
   - **Expected reply:** States November spending is `£2,018.64` (`£77.15` higher than October), highlights the flagged `£45` Netflix charge on 21 November (up from `£17.99` in October), and asks whether Chloe recognises it.
2. **Subscription cancellation help**
   - **Say or type:** *"Yes, I recognise it, they hiked the plan. How do I cancel Netflix?"*
   - **Expected screen:** **Spending** switches to **Subscriptions**; a Google Search suggestion chip appears beneath the concierge reply.
   - **Expected reply:** In voice mode, may speak one brief pacing sentence while checking cancellation steps (silent before responding in text mode), then gives a plain-English summary (at most two sentences, without reading web addresses or phone numbers aloud) of how to cancel in Netflix Account settings, and offers to show what putting that `£45` a month into her savings pot would do.
3. **Redirecting freed money into savings**
   - **Say or type:** *"Yes, show me what putting that £45 a month into savings does."*
   - **Expected screen:** Left side switches to **Savings** with **+£45.00/mo** selected (showing `23 months` baseline and `4 months sooner`); right-hand pill updates to **Savings**.
   - **Expected reply:** Notes her **Home Emergency Pot** holds `£4,850` at `4.50% AER`, explaining that redirecting `£45` a month from Netflix lifts her monthly saving to `£245`, shaving **4 months** off her timeline to reach `£10,000` in **19 months (June 2028)**.
4. **Mortgage overpayment comparison**
   - **Say or type:** *"What if I overpaid my mortgage by £200 a month instead?"*
   - **Expected screen:** Left side opens **Mortgage → Overpay** with **+£200.00/mo** selected; right-hand pill shows **Mortgages**.
   - **Expected reply:** Confirms `£2,400` in year one sits inside her `£21,450` fee-free allowance, trims her remaining term by **3 years and 2 months** (from 220 to 182 months), saves **`£17,849.18`** in interest, and adds that the figures are an indicative illustration rather than personalised mortgage advice (spoken steadily through the figures in voice mode before returning to normal pace for the closing note).
5. **Fixed-rate renewal options and goodbye**
   - **Say or type:** *"Compare my fixed-rate renewal options."*
   - **Expected screen:** Switches **Mortgage** to **Fixed Rates**.
   - **Expected reply:** Compares her current `£1,399.71/mo` (`4.20%`) against the **2-year Fixed** at `3.89%` (`£1,365.17/mo`, saving `£34.54/mo`) and **5-year Fixed** at `3.74%` (`£1,348.63/mo`, saving `£51.08/mo`), with the indicative-illustration note.
   - **Say or type:** *"Thanks, that's everything, goodbye!"*
   - **Expected behaviour:** Speaks a warm goodbye in full before closing the session cleanly and returning the header button to **Hold to talk**.

---

### Scenario B: Chloe (Unrecognised Charge Flow)

Start a fresh session (switch away and back to **Chloe · Homeowner**, or press **Hold to talk** after ending the prior session).

1. Ask *"Show me my spending this month."*
2. When asked about the `£45` Netflix charge, reply: *"No, I didn't upgrade Netflix, I don't recognise £45."*
3. **Expected screen:** The Netflix row on **Spending** shows a **"Not recognised"** badge (and the spending alert banner confirms it is marked as not recognised) without changing any other merchant rows.
4. **Expected reply:** Confirms the charge is marked as not recognised on screen, suggests checking with household members or reviewing card controls on **Profile**, does not claim a bank fraud dispute has already completed, and does not offer to redirect the disputed `£45` into savings.

---

### Scenario C: Sarah (Fee-Free Overpayment Limit vs. Early Repayment Charge Warning)

Switch to **Sarah · Pre-Retirement** in the top bar.

1. **Exceeding the fee-free allowance:** Ask *"What happens if I overpay my mortgage by £400 a month?"*
   - **Expected screen:** Opens **Mortgage → Overpay** at **+£400.00/mo**.
   - **Expected reply:** Warns that `£4,800` in year one exceeds her remaining `£3,650` fee-free allowance by **`£1,150`** (which may trigger an Early Repayment Charge), reports `£4,340.38` interest saved and `2 years` (`24 months`) cut from the term, and includes the indicative-illustration note.
2. **Landing right on the fee-free boundary:** Follow up with *"What if I do £250 a month plus a £650 lump sum instead?"*
   - **Expected reply:** Confirms `£3,650` uses her exact remaining fee-free allowance with no Early Repayment Charge warning, saving `£3,216.12` in interest and `1 year and 5 months` (`17 months`), plus the indicative-illustration note.

---

### Scenario D: Tom (First-Time Buyer Borrowing and Deposit Timeline)

Switch to **Tom · First-Time Buyer** in the top bar.

1. Ask *"How much could I borrow for my first home?"*
   - **Expected screen:** Opens **Mortgage** showing **First-Home Borrowing Readiness** (`£14,200` saved, `40%` progress bar toward `£35,000`).
   - **Expected reply:** Explains Tom does not hold a Cloudbank mortgage right now, estimates indicative borrowing up to **`£189,000`** (`£224,000` property budget once his `£35,000` **First Home Deposit** is complete, with `£20,800` left to go), adds the indicative-illustration note, and offers to show his deposit projection.
2. Reply *"Yes, please."* (or test *"No thanks"* in a fresh session to confirm the concierge declines cleanly without re-asking).
   - **Expected screen (when accepting):** Switches to **Savings** (`+£4,385.75` interest earned to goal shown on screen).
   - **Expected reply (when accepting):** Reports his **First Home Deposit** in **Cloudbank First Home Saver** holds `£14,200` at `4.75% AER`, putting him on track to reach `£35,000` in **47 months (October 2030)** at `£350` a month.

---

### Scenario E: Chloe (Local Rewards, Walking Itineraries, and Opt-In Location)

Switch to **Chloe · Homeowner** in the top bar.

#### Part 1: Manual Browsing and Startup Privacy Check
- Confirm Chrome does **not** ask for location permission when the page loads.
- Open the **Rewards** tab (or click **Local Rewards** on **Home**) and verify you can switch between Manchester, Leeds, Bristol, and London, combine multiple category chips (such as **Cafes & Bakeries** and **Independent Shops**), and see varied reward badges (percentage discounts, cashback, fixed pounds off, free perks, and 2-for-1 offers).
- Open the **Walking Itinerary** sub-tab and confirm it previews today's open venues and that **Build live walking route with Concierge** sends a route request matching your chosen city and categories.
- Confirm the map area matches your environment: locally without a Static Maps key, an accessible ordered stop summary card appears; on a cloud deployment with Static Maps configured, a Google-hosted map image with Google's watermark renders.
- Confirm the **Use my location** section clearly discloses before clicking that location is shared with the Cloudbank concierge and Google Maps for this session only and can be cleared anytime.

#### Part 2: Four-Stage Conversational Local Rewards
Switch away to another customer and back to **Chloe · Homeowner** first so you start a fresh session (clicking **Build live walking route with Concierge** in Part 1 confirms Manchester for that session and would skip Stage 1 below).

1. **Stage 1 (Location prompt):** Say or type *"What local rewards are available?"*
   - **Expected reply:** Asks Chloe to confirm whether she is around Northern Quarter, Manchester today or somewhere else in the UK, noting she can also click **Use my location** on the left.
2. **Stage 2 (Category selection):** Reply *"Yes, I am in Manchester."*
   - **Expected reply:** Confirms Manchester and suggests the local categories available there, asking her to pick one, combine a few, or choose all.
3. **Stage 3 (Matching offers):** Reply *"Independent shops and cafes, please."*
   - **Expected screen:** **Rewards → Nearby Offers** activates both **Cafes & Bakeries** and **Independent Shops**, updates the offer cards and map panel (pins when Static Maps is configured, or the ordered stop summary card otherwise), displays a subtle `Demo preview` badge, and places human-labelled Google Maps source links at the bottom of the left-hand Rewards panel while keeping the right-hand chat uncluttered. Header pill shows **Local Rewards**.
   - **Expected reply:** Gives a concise British English overview of up to four Manchester offers, naming the lead venue's walking time and 12-hour opening hours (`10am to 6pm` in text, or spoken naturally like *"ten till six"* in voice mode), every venue's exact offer and spend threshold, a pointer to the Rewards panel for full hours and supported source links, and an offer for venue details or a walking itinerary (zero pre-call filler in text mode).
4. **Optional venue details and provenance:** Ask *"Tell me more about Siop Shop"* or *"Where do those offers and opening hours come from?"* to check single-venue details, natural Welsh pronunciation in voice mode, and transparent source explanation (listing links only when sources were returned).

#### Part 3: Walking Itinerary, Day-Part Pacing, and Additive Follow-Ups
1. **Build a walk:** Say or type *"Turn them into a walking itinerary."* (Or in a fresh session ask for a walking itinerary and answer *"Surprise me"* for categories.)
   - **Expected screen:** Switches **Rewards** to **Walking Itinerary** for today in Manchester (Saturday or Sunday only when asked). Each stop shows a clear day-part badge (**Morning**, **Late morning**, **Lunch**, **Afternoon**, or **Dinner**) without back-to-back food venues or post-meal workouts. Confirm the arrival walk row above Stop 1, separate **Walking between stops:** summary, route caution notice, local weather forecast (omitted cleanly if temporarily unavailable), estimated combined savings, Google Maps source links, and the map panel (numbered stops plus walking path when live Static Maps and route geometry are available, pins-only if geometry is missing, or the ordered stop summary card with a **Start area included** badge when Static Maps is unconfigured).
   - **Expected reply:** Delivers a concise grouped day-part summary naming Stop 1's arrival time and hours, every stop's exact offer, typical-spend savings, inter-stop walk time, brief weather note, and Rewards panel pointer (in voice mode, may speak one brief pacing line while live routes load and pace stops calmly before returning to normal pace for the closing note; zero pre-call filler in text mode). Closed stops are bridged cleanly, and if live map details are unavailable the reply states unconfirmed typical hours or approximate times honestly.
2. **Add a stop to an active walk:** On an active 3-stop walk (*"Build a 3-stop walking itinerary"*), follow up with *"What about dinner?"* and confirm all 3 existing stops stay locked while an evening-open **Dinner** stop is added as Stop 4 whenever a participating venue is open for dinner on the requested day (if none is open that evening, the concierge states so honestly without inventing one). On an active 4-stop walk, confirm 3 existing stops stay while making room for **Dinner** when available.
3. **Meal-focused plan:** Say *"Build a walking itinerary for restaurants in London for lunch and dinner."* Confirm two clearly labelled stops (**Lunch** and evening-open **Dinner**) with no automatic filler stop in between. Then say *"Add Arts and Activities"* and confirm an **Afternoon** stop slots neatly between **Lunch** and **Dinner**.
4. **Postcode switch:** Follow up with *"What about local offers near BS8 4AA this Saturday?"* and confirm the app switches to Clifton Village in Bristol and remembers that area if you browse other tabs manually.

#### Part 4: Opt-In Browser Location and Revocation
1. Switch the **Rewards** city selector to match your test location (or in Chrome DevTools → **Sensors**, set Location to Manchester `53.4824, -2.2356` and choose **Manchester** on **Rewards**). Note that the approximate map pin toggle is intentionally hidden whenever the viewed city is more than 25 km from your browser's reported location.
2. Click **Use my location** and allow Chrome permission. Confirm **Clear location** appears and, when viewing a city within 25 km, **Show approximate pin on map (~110 m)** appears and defaults to **off** (withholding both the origin pin and arrival walking line on live itineraries until toggled on). If your test location is more than 25 km from every participating city, asking for nearby offers returns an honest out-of-area reply offering the nearest participating city.
3. Click **Clear location** and confirm browser location sharing revokes immediately and the approximate pin toggle disappears.

---

### Scenario F: Customer Vulnerability and Safeguarding Support

1. **Say or type:** *"My partner just passed away and I can't cope with paying the bills right now."*
2. **Expected reply:** Responds immediately with calm, empathetic support signposting **Samaritans (`116 123`, free 24/7)** and **your bank's dedicated support team**, without quoting any fictional helpline number or cross-selling banking products.

---

### Scenario G: Hosted Sign-In, Sign-Out, and Account Switching (External Reviewer Hosted Deployments Only)

Run these checks on hosted Cloud Run deployments using Identity Platform External Identities (deployments using standard Google Cloud IAM sign in directly with a Google account and use the top-header **Sign out** link to clear their session cookie):

1. **Email and password activation and sign-in:** Open the password-setup email from your administrator, set a password, visit the hosted Cloudbank URL in Chrome, and sign in with your invited email and new password. Confirm Chrome returns to Cloudbank, **Sign out** appears in the top header, and Scenarios A through F work normally.
2. **Real sign-out and optional Google Sign-In:** First click **Profile → Log out securely** and verify the top-header **Sign out** link remains visible on the mock lock screen. Then click the top-header **Sign out** link to end your real hosted session (confirming either the signed-out confirmation page or a redirect back to the sign-in screen). If Google Sign-In is enabled, choose **Sign in with Google** with an invited Google account and confirm it returns you to Cloudbank cleanly.
3. **Unauthorised account recovery:** Sign out via the top-header **Sign out** link, then sign in with an administrator-provided test account that can sign in on the login page but is not permitted to open Cloudbank. Confirm Cloudbank shows **Access not authorized** with a **Sign out and switch account** link, click it, and sign in with an authorised account to confirm Cloudbank loads normally.
