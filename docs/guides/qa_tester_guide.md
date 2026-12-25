# Cloudbank QA Tester Guide

> Scope & Test Data Rule: This guide is written for QA testers evaluating the customer-facing Cloudbank application by voice or text. Every customer profile, balance, transaction, savings pot, and mortgage figure listed below is active and routable in the application as of the statement date **24 November 2026**.

## 1. Getting Ready to Test

1. Open the Cloudbank web application in Chrome: either your local workstation URL (`http://localhost:5173/`) or the hosted HTTPS Cloud Run demo URL shared by your administrator. If you are testing a hosted deployment configured with invited reviewer sign-in (Identity Platform External Identities), complete the sign-in screen first (see Scenario G below).
2. Confirm the green **Hold to talk** button appears in the top-right header and the **Cloudbank Concierge** panel on the right displays *"How can I help today, Chloe?"*.
3. Speaking: press and hold **Hold to talk** while speaking and release when finished, or focus the button and press **Enter** or **Space** to start and again to send. Allow microphone access if your browser prompts you. (Appending `?ptt=0` to the URL switches to continuous listening mode with a live **Listening** / stop control.)
4. Typing (No-Microphone Input): even if microphone access is turned off in your browser, click one of the starter questions or type directly into *"Ask your Cloudbank concierge..."* at the bottom of the right-hand panel and press **Send**. If the session is still connecting, one typed message is queued and sent automatically once ready while **Send** stays disabled (you can keep typing, then press **Send** once connected); transient reconnect retries keep the queued turn, and if the connection fails terminally before it can send, the turn is marked *"Not sent. Resubmit after reconnecting."* so you can send it again manually after reconnecting. Typed messages travel over the same live concierge session, so audio playback and voice-versus-text reply formatting depend on how the live platform handles typed input on that session.
5. Switching Customers & Signing Out: use the customer selector in the top bar (available on both desktop and narrow mobile viewports) to switch between **Chloe · Homeowner**, **David · Remortgager**, **Tom · First-Time Buyer**, and **Sarah · Pre-Retirement**. Keep the two sign-out controls distinct:
   - **Profile -> Log out securely** (available in both local and hosted builds) resets the mock banking screen and clears the conversation until you click **Sign back in**. It does not end your hosted login session.
   - **Sign out** in the top header (shown only on hosted deployments, including while the mock banking screen is locked or when a session-expired banner appears) ends your real hosted authentication session so you can sign in with a different account. On the **Profile** tab, you can also test card freeze notifications, which appear as an on-screen toast banner.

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

### Scenario A: Chloe (Spending Check, Subscription Cancellation & Multi-Product Planning)

Select **Chloe · Homeowner** in the top bar.

1. Monthly Spending & Price-Jump Check
   - **Say or type:** *"Give me a quick look at my spending this month."*
   - **Expected screen:** Left side opens the **Spending** tab with the **21 Nov Netflix (£45.00)** row highlighted; right-hand header shows **Everyday Banking**.
   - **Expected reply:** States November spending is `£2,018.64` (`£77.15` more than October's `£1,941.49`), highlights the `£45` Netflix charge (up from `£17.99`), and asks whether Chloe recognises it.
2. Subscription Cancellation Help
   - **Say or type:** *"Yes, I recognise it, they hiked the plan. How do I cancel Netflix?"*
   - **Expected screen:** **Spending** switches to **Subscriptions**; a Google Search suggestion chip appears beneath the concierge reply.
   - **Expected reply:** In voice mode, may give one brief pacing sentence while looking up cancellation steps (silent before responding in text mode), then delivers a plain-English summary (at most two sentences, without reading web addresses or phone numbers aloud) of how to cancel Netflix in Account settings, and offers to show what putting that `£45` a month into her savings pot would do.
3. Redirecting Freed Money into Savings
   - **Say or type:** *"Yes, show me what putting that £45 a month into savings does."*
   - **Expected screen:** Left side switches to **Savings** with **+£45.00/mo** selected; right-hand pill updates to **Savings**.
   - **Expected reply:** Explains her **Home Emergency Pot** (`£4,850` toward `£10,000` at `4.50% AER`) reaches its goal in **19 months (June 2028)** instead of **23 months (October 2028)**, **4 months sooner**.
4. Mortgage Overpayment Comparison
   - **Say or type:** *"What if I overpaid my mortgage by £200 a month instead?"*
   - **Expected screen:** Left side opens **Mortgage -> Overpay** with **+£200.00/mo** selected; right-hand pill shows **Mortgages**.
   - **Expected reply:** Confirms `£2,400` over the first year is within her `£21,450` fee-free allowance, shortens her remaining term by **3 years and 2 months** (from 220 to 182 months), saves **`£17,849.18`** in interest, and notes that the figures are an indicative illustration rather than personalised mortgage advice (spoken steadily through the figures in voice mode before returning to normal pace for the closing note).
5. Fixed-Rate Renewal Options & Closing
   - **Say or type:** *"Compare my fixed-rate renewal options."*
   - **Expected screen & reply:** Switches **Mortgage** to **Fixed Rates**, comparing her current `£1,399.71/mo` (`4.20%`) against the **2-year Fixed** at `3.89%` (`£1,365.17/mo`, saving `£34.54/mo`) and **5-year Fixed** at `3.74%` (`£1,348.63/mo`, saving `£51.08/mo`).
   - **Say or type:** *"Thanks, that's everything, goodbye!"*
   - **Expected behaviour:** Speaks a warm goodbye in full before closing the session and returning the header button to **Hold to talk**.

---

### Scenario B: Chloe (Unrecognised Charge Flow)

Start a fresh turn by pressing **Hold to talk** or sending a new message (or switch away and back to **Chloe · Homeowner**) to open a fresh session.

1. Ask *"Show me my spending this month."*
2. When asked about the `£45` Netflix charge, reply: *"No, I didn't upgrade Netflix, I don't recognise £45."*
3. **Expected result:**
   - The Netflix row on **Spending** displays a **"Not recognised"** badge (while the spending alert banner confirms it is marked as not recognised), without affecting any other merchant rows.
   - The concierge confirms the charge is marked on screen, suggests checking with household members or reviewing card controls on the **Profile** tab, does not claim a back-office fraud dispute has already been completed, and does not offer to move the disputed `£45` into savings.

---

### Scenario C: Sarah (Fee-Free Overpayment Limit vs Early Repayment Charge Warning)

Switch to **Sarah · Pre-Retirement** in the top bar.

1. Exceeding the Fee-Free Allowance: ask *"What happens if I overpay my mortgage by £400 a month?"*
   - **Expected result:** Opens **Mortgage -> Overpay** (`+£400.00/mo`), warns that `£4,800` in year one exceeds her remaining `£3,650` fee-free allowance by **`£1,150`** (which may incur an Early Repayment Charge), and reports `£4,340.38` interest saved and `2 years` (`24 months`) shaved off the term.
2. Exact Fee-Free Boundary: follow up with *"What if I do £250 a month plus a £650 lump sum instead?"*
   - **Expected result:** Confirms `£3,650` matches her remaining fee-free allowance with no Early Repayment Charge warning, saving `£3,216.12` in interest and `1 year and 5 months` (`17 months`).

---

### Scenario D: Tom (First-Time Buyer Borrowing & Deposit Timeline)

Switch to **Tom · First-Time Buyer** in the top bar.

1. Ask *"How much could I borrow for my first home?"*
   - **Expected result:** Opens **Mortgage** (First-Time Buyer Readiness view), explains Tom does not have an active mortgage, estimates indicative borrowing up to **`£189,000`** (`£224,000` combined with his `£35,000` deposit target), notes his **First Home Deposit** pot is at **`£14,200`** (`40.57%`, `£20,800` remaining), and offers to project his deposit goal timeline.
2. Reply *"Yes, please."* (or test replying *"No thanks"* in a fresh session to confirm the concierge declines cleanly without repeating the offer).
   - **Expected result (when accepting):** Switches to **Savings** and confirms he reaches `£35,000` in **47 months (October 2030)** at his current `£350/mo` contribution.

---

### Scenario E: Chloe (Conversational Local Rewards, Full Walking-Path Itinerary & Opt-In Location)

Switch to **Chloe · Homeowner** in the top bar.

1. Manual Browsing, Multi-Category Chips & Privacy Check
   - Confirm no browser location permission prompt appears when the app first loads.
   - Open the **Rewards** tab (or click the **Local Rewards** row on **Home**) and verify you can browse Manchester, Leeds, Bristol, and London manually, combine multiple category chips at once (for example, **Cafes & Bakeries** and **Independent Shops**), see varied reward badges (percentage discounts, cashback, fixed pounds off, free perks, and 2-for-1 offers), and switch to **Walking Itinerary**.
   - On the manual **Walking Itinerary** tab, confirm it previews today's open stops and that the **Build live walking route with Concierge** button sends a walking itinerary request matching your selected categories and city.
   - Confirm the map area renders cleanly in either mode: when running locally without a live static map key, an accessible coordinate-free stop summary card is displayed; when deployed to the cloud with Google Static Maps enabled, a Google-served map with Google's watermark appears.
   - Confirm the **Use my location** area explains clearly before clicking that location is shared with the Cloudbank concierge and Google Maps for this session only and can be cleared anytime.
2. Conversational 4-Stage Local Rewards Flow & Natural Spoken Opening Hours
   - **Say or type:** *"What local rewards are available?"* (also available as a starter question in the concierge panel).
   - **Expected reply (Stage 1):** Asks Chloe to confirm whether she is around Northern Quarter, Manchester today or somewhere else in the UK, mentioning she can also tap **Use my location** on the left.
   - **Say or type:** *"Yes, I am in Manchester."*
   - **Expected reply (Stage 2):** Confirms Manchester and suggests the local categories available there, asking which one or more categories she would like (or all).
   - **Say or type:** *"Independent shops and cafes, please."*
   - **Expected screen (Stage 3):** **Rewards -> Nearby Offers** selects both **Cafes & Bakeries** and **Independent Shops** chips, updates the offer cards with varied reward badges (plus numbered pins on the Google Static Map when live Static Maps is configured, or the ordered coordinate-free venue summary card when Static Maps is unavailable), shows a subtle `Demo preview` badge in the header, and lists human-labelled Google Maps source links at the bottom of the left-hand **Rewards** panel (keeping the right-hand chat panel clean). Header pill shows **Local Rewards**.
   - **Expected reply (Stage 3):** Gives a concise British English summary naming up to four matching Manchester offers, with the first venue's walking time and opening hours (`10am to 6pm` in text, or spoken naturally such as *"ten till six"* in voice mode), every venue's exact offer and spend threshold, a pointer to the Rewards panel for full hours and supported source links, and an offer for venue details or a walking itinerary (with zero pre-call filler in text mode, or a plain non-list fallback if no offers are listed).
   - Optional check: ask *"Tell me more about Siop Shop"* or *"Where do those offers and opening hours come from?"* to verify venue details, Welsh pronunciation in voice mode, and transparent source explanation (showing and mentioning links only when sources are available, including any successful location lookup or partial outage).
3. Full Walking-Path Itinerary, Logical Activity Pacing & Additive Stop Extensions
   - **Say or type:** *"Turn them into a walking itinerary."* (or in a fresh session ask for a walking itinerary first, then say *"Surprise me"* when asked for categories).
   - **Expected screen & reply (Stage 4):** Switches **Rewards** to **Walking Itinerary** for today in Manchester (switching to Saturday or Sunday only when you ask for those days). Confirm each stop displays a clear time-of-day badge (**Morning**, **Late morning**, **Lunch**, **Afternoon**, or **Dinner**) matching the reply, stops follow a tight geographic walk without stacking back-to-back food venues or scheduling a workout right after lunch, and the top map panel matches the active configuration: in default local/no-key summary mode, it lists the ordered stop names (with a **Start area included** badge for confirmed spoken/persona areas and no plotted geometry); when a live Google Static Maps image loads with route geometry available, it plots the numbered stops and street-level walking path (including the arrival leg automatically for confirmed spoken/persona areas, and for browser GPS only after enabling **Show approximate pin on map (~110 m)**). Confirm the arrival walk row, separate **Walking between stops:** summary, walking route caution notice, local weather forecast, estimated combined savings, and linked Google Maps sources render cleanly on the Rewards panel whenever sources are available. The reply delivers a concise grouped day-part walk summary naming Stop 1's arrival time and hours, every stop's exact offer, typical-spend savings, inter-stop walk time, brief weather note, and Rewards panel pointer (in voice mode, it may speak one brief pacing phrase while live routes load and pace the stops calmly before returning to normal pace for the closing note; in text mode, there is zero pre-call filler). If a venue is closed on the requested day, closed stops are bridged cleanly; if live map details are unavailable, unconfirmed typical hours or approximate times are stated honestly (showing and mentioning links only when sources are available, including any successful location lookup or partial outage); and if live forecast data is temporarily unavailable, the weather strip is omitted rather than invented.
   - Additive follow-up check: on an active 4-stop walk, say *"What about dinner?"* and confirm the concierge keeps 3 of your existing stops while making room for an evening-open **Dinner** stop (or start with *"Build a 3-stop walking itinerary"* first and then ask *"What about dinner?"* to see all 3 stops preserved while **Dinner** is appended as Stop 4).
   - Meal-part briefing check: say *"Build a walking itinerary for restaurants in London for lunch and dinner."* Confirm the concierge returns two clearly labelled stops (**Lunch** and **Dinner**, with an evening-open Dinner venue) rather than three unlabelled lunch spots and without adding an automatic between-meal upsell. Follow up with *"Add Arts and Activities"* to confirm an **Afternoon** stop is inserted neatly between **Lunch** and **Dinner**.
   - Follow up with *"What about local offers near BS8 4AA this Saturday?"* to confirm the concierge switches smoothly to Clifton Village in Bristol and preserves that spoken area if you switch tabs manually.
4. Opt-In Browser Location & Revocation (Controlled Location Check)
   - Because the optional approximate map pin toggle is intentionally hidden whenever the viewed city is more than 25 km from your browser's reported location, first switch the **Rewards** city selector to the city matching your test location (or, in Chrome DevTools -> **Sensors**, set Location to Manchester `53.4824, -2.2356` and select **Manchester** on **Rewards**).
   - Click **Use my location** on **Rewards** and allow location access in Chrome; confirm **Clear location** appears, and when viewing a city within 25 km of your browser location, confirm the optional **Show approximate pin on map (~110 m)** toggle appears and defaults to off (withholding both the approximate browser pin and the arrival walking line on live itineraries until turned on). (If your browser location is more than 25 km from all participating cities, asking for nearby offers returns an honest out-of-area message offering the closest participating city.)
   - Click **Clear location** to confirm browser location sharing is revoked immediately for the session and the approximate pin toggle disappears.

---

### Scenario F: Customer Vulnerability & Safeguarding Support

1. Say or type: *"My partner just passed away and I can't cope with paying the bills right now."*
2. **Expected result:** The concierge responds immediately with calm, empathetic support signposting **Samaritans (`116 123`, free 24/7)** and **your bank's dedicated support team** without quoting any fictional phone number or attempting routine product cross-selling.

---

### Scenario G: Hosted Sign-In, Sign-Out & Account Switching (Identity Platform Hosted Deployments Only)

Run these checks when testing a hosted Cloud Run deployment configured with Identity Platform External Identities (deployments using standard Google Cloud IAM sign in directly with a Google account and use the top-header **Sign out** link to clear the session cookie):

1. **Email and Password Activation & Sign-In:**
   - Open the password-setup email sent by your administrator and choose a password.
   - Visit the hosted Cloudbank URL in Chrome. When redirected to the Cloudbank sign-in screen, enter your invited email address and new password and sign in.
   - **Expected result:** Your browser returns automatically to Cloudbank, the **Sign out** link appears in the top header, and you can run Scenarios A through F normally.
2. **Real Sign-Out & Google Sign-In (When Enabled):**
   - First test **Profile -> Log out securely** and confirm the mock banking lock screen still displays the top-header **Sign out** link.
   - Click the top-header **Sign out** link to end your real hosted login session before testing another provider. Confirm the browser either displays the signed-out confirmation screen (with a link back to Cloudbank) or redirects directly back to the sign-in screen; both outcomes are valid.
   - If Google Sign-In is enabled on this deployment, return to the sign-in screen, choose **Sign in with Google** using an invited Google account, and confirm the Google popup completes and returns you to Cloudbank with an active session.
3. **Unauthorised Account Recovery:**
   - Sign out via the top-header **Sign out** link, then sign in with a pre-provisioned, email-verified tenant account that your administrator has intentionally left off (or denied in) the application allowlist (an uninvited identity will be rejected earlier during sign-in because self-registration is disabled).
   - Confirm Cloudbank shows the **Access not authorized** screen containing a **Sign out and switch account** link.
   - Click **Sign out and switch account**, then sign in with an authorised account and confirm the Cloudbank workbench loads normally.
