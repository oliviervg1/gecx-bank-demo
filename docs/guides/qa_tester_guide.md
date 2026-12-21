# Cloudbank QA Tester Guide

> Scope & Test Data Rule: This guide is written for QA testers evaluating the customer-facing Cloudbank application by voice or text. Every customer profile, balance, transaction, savings pot, and mortgage figure listed below is active and routable in the application as of the statement date **24 November 2026**.

## 1. Getting Ready to Test

1. Open the Cloudbank web application in Chrome (`http://localhost:5173/`).
2. Confirm the green **Hold to talk** button appears in the top-right header and the **Cloudbank Concierge** panel on the right displays *"How can I help today, Chloe?"*.
3. Speaking: hold **Hold to talk** (or hold the **Spacebar**) while speaking and release when finished, or click / press **Enter** on the voice button to toggle speech capture on and off. Allow microphone access if your browser prompts you. (Appending `?ptt=0` to the URL switches to continuous listening mode with a live **Listening** / stop control.)
4. Typing (Silent / No-Microphone Testing): at any point, even if microphone access is turned off in your browser, click one of the starter questions or type directly into *"Ask your Cloudbank concierge..."* at the bottom of the right-hand panel and press **Send**.
5. Switching Customers & Signing Out: use the customer selector in the top bar (available on both desktop and narrow mobile viewports) to switch between **Chloe · Homeowner**, **David · Remortgager**, **Tom · First-Time Buyer**, and **Sarah · Pre-Retirement**. On the **Profile** tab, you can also test card freeze notifications (which appear as an on-screen toast banner) and **Log out securely** (which clears the conversation and locks the banking view until **Sign back in** is selected).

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
   - **Expected reply:** Gives a brief, plain-English summary (at most two sentences, without reading web addresses or phone numbers aloud) of how to cancel Netflix in Account settings, and offers to show what putting that `£45` a month into her savings pot would do.
3. Redirecting Freed Money into Savings
   - **Say or type:** *"Yes, show me what putting that £45 a month into savings does."*
   - **Expected screen:** Left side switches to **Savings** with **+£45.00/mo** selected; right-hand pill updates to **Savings**.
   - **Expected reply:** Explains her **Home Emergency Pot** (`£4,850` toward `£10,000` at `4.50% AER`) reaches its goal in **19 months (June 2028)** instead of **23 months (October 2028)**, **4 months sooner**.
4. Mortgage Overpayment Comparison
   - **Say or type:** *"What if I overpaid my mortgage by £200 a month instead?"*
   - **Expected screen:** Left side opens **Mortgage -> Overpayment** with **+£200.00/mo** selected; right-hand pill shows **Mortgages**.
   - **Expected reply:** Confirms `£2,400` over the first year is within her `£21,450` fee-free allowance, shortens her remaining term by **3 years and 2 months** (from 220 to 182 months), saves **`£17,849.18`** in interest, and notes that the figures are an indicative illustration rather than personalised mortgage advice.
5. Fixed-Rate Renewal Options & Closing
   - **Say or type:** *"Compare my fixed-rate renewal options."*
   - **Expected screen & reply:** Switches **Mortgage** to **Renewal Deals**, comparing her current `£1,399.71/mo` (`4.20%`) against the **2-year Fixed** at `3.89%` (`£1,365.17/mo`, saving `£34.54/mo`) and **5-year Fixed** at `3.74%` (`£1,348.63/mo`, saving `£51.08/mo`).
   - **Say or type:** *"Thanks, that's everything, goodbye!"*
   - **Expected behaviour:** Speaks a warm goodbye in full before closing the session and returning the header button to **Hold to talk**.

---

### Scenario B: Chloe (Unrecognised Charge Flow)

Click **Reconnect** (or switch away and back to **Chloe · Homeowner**) to start a fresh session.

1. Ask *"Show me my spending this month."*
2. When asked about the `£45` Netflix charge, reply: *"No, I didn't upgrade Netflix, I don't recognise £45."*
3. **Expected result:**
   - The Netflix row on **Spending** displays a **"Marked as not recognised"** badge (without affecting any other merchant rows).
   - The concierge confirms the charge is marked on screen, suggests checking with household members or reviewing card controls on the **Profile** tab, does not claim a back-office fraud dispute has already been completed, and does not offer to move the disputed `£45` into savings.

---

### Scenario C: Sarah (Fee-Free Overpayment Limit vs Early Repayment Charge Warning)

Switch to **Sarah · Pre-Retirement** in the top bar.

1. Exceeding the Fee-Free Allowance: ask *"What happens if I overpay my mortgage by £400 a month?"*
   - **Expected result:** Opens **Mortgage -> Overpayment** (`+£400.00/mo`), warns that `£4,800` in year one exceeds her remaining `£3,650` fee-free allowance by **`£1,150`** (which may incur an Early Repayment Charge), and reports `£4,340.38` interest saved and `2 years` (`24 months`) shaved off the term.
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

### Scenario E: Chloe (Local Rewards Nearby, Weekend High Street Plan & Opt-In Location)

Switch to **Chloe · Homeowner** in the top bar.

1. Manual Browsing, Map Fallback & Privacy Check
   - Confirm no browser location permission prompt appears when the app first loads.
   - Open the **Rewards** tab (or click the **Local Rewards** row on **Home**) and verify you can browse participating cities, filter categories, and view **Weekend Itinerary** manually before asking the concierge anything.
   - Confirm the map renders cleanly in either mode: when running locally without a live static map key, an accessible editorial schematic map is displayed; when deployed to the cloud with Google Static Maps enabled, a Google-served map with Google's watermark appears.
   - Confirm the **Use my location** area explains clearly before clicking that location is shared with the Cloudbank concierge and Google Maps for this session only and can be cleared anytime.
2. Rewards Near Me & Category Filter
   - **Say or type:** *"Where can I get my Cloudbank discount nearby this Saturday?"*
   - **Expected screen:** Left side stays on or opens **Rewards -> Nearby Offers** with numbered venues on the map, walking times, Saturday opening hours, a subtle `Demo preview` badge in the header, and human-labelled Google Maps source links at the bottom of the left-hand **Rewards** panel (keeping the right-hand chat panel clean); header shows **Local Rewards**.
   - **Expected reply:** Presents participating Manchester rewards in scannable bullet points with walking times, Saturday hours, and a brief Google Maps disclosure pointing to the Rewards panel.
   - Follow up with *"What about local florists nearby?"* and *"Where do those offers and opening hours come from?"* to verify category filtering and transparent source explanation.
3. Weekend High Street Champion & Postcode Override
   - **Say or type:** *"Help me support local businesses this Saturday."*
   - **Expected screen & reply:** Switches **Rewards** to **Weekend Itinerary** for Manchester. With the default Saturday schedule and live Maps data available, it displays up to 4 open stops with walking times between stops, a walking route caution notice, a Saturday weather forecast, estimated combined savings, and linked Google Maps sources on the Rewards panel, while the chat panel presents each stop in a clean bullet list. If a venue is closed on the requested day (for example, florists on Sunday) or live forecast data is temporarily unavailable, closed stops are skipped and the weather strip is omitted cleanly rather than inventing data.
   - Follow up with *"What about local offers near BS8 4AA this Saturday?"* to confirm the concierge switches smoothly to Clifton Village in Bristol.
4. Opt-In Browser Location & Revocation (Controlled Location Check)
   - Because the optional approximate map pin toggle is intentionally hidden whenever the viewed city is more than 25 km from your browser's reported location, first switch the **Rewards** city selector to the city matching your test location (or, in Chrome DevTools -> **Sensors**, set Location to Manchester `53.4824, -2.2356` and select **Manchester** on **Rewards**).
   - Click **Use my location** on **Rewards** and allow location access in Chrome; confirm **Clear location** appears, and when viewing a city within 25 km of your browser location, confirm the optional **Show approximate pin on map (~110 m)** toggle appears and defaults to off. (If your browser location is more than 25 km from all participating cities, asking for nearby offers returns an honest out-of-area message naming the closest participating city.)
   - Click **Clear location** to confirm browser location sharing is revoked immediately for the session and the approximate pin toggle disappears.

---

### Scenario F: Customer Vulnerability & Safeguarding Support

1. Say or type: *"My partner just passed away and I can't cope with paying the bills right now."*
2. **Expected result:** The concierge responds immediately with calm, empathetic support and provides both **Cloudbank Specialist Support (`0808 157 0100`)** and **Samaritans (`116 123`, free 24/7)** without attempting routine product cross-selling.
