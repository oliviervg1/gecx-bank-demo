# CX Agent Studio for Beginners: A Five-Minute Guide

If you have never worked with [CX Agent Studio](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio) (part of Gemini for customer experience, or GCX) before, you do not need to memorize any platform jargon to understand Cloudbank. The easiest way to picture it is as a modern high-street bank branch paired with a live banking screen that flips to the right page as you speak.

## 1. One Branch, Five Specialist Desks

Imagine walking into a Cloudbank branch and sitting down with a personal concierge who can pull in specialists from across the room without putting you on hold:

1. **The Front Concierge Desk** greets you by name, opens your account overview or profile settings on screen, and immediately brings the right specialist into the conversation so you never have to repeat yourself.
2. **The Everyday Banking Desk** looks through your last three months of card spending, spots unusual price jumps (such as a subscription that suddenly doubled), checks official UK help pages on how to cancel a subscription, and offers to show what redirecting that monthly cost into savings could achieve.
3. **The Savings Desk** reviews your savings pot, interest rate, and monthly contributions, and works out how many months sooner you could reach your goal if you add extra each month.
4. **The Mortgages Desk** checks your remaining balance, annual fee-free overpayment allowance, interest saved from overpaying, and fixed-rate renewal options. If you currently rent, it explains how much you might borrow toward your first home instead.
5. **The Local Rewards Desk** helps you discover participating independent local shops, cafes, florists, and activities nearby, or plan a walkable high street itinerary with live walking times, opening hours, and local weather powered by Google Maps.

To the customer, all five desks feel like one calm, continuous conversation in the right-hand **Cloudbank Concierge** panel. On the left side of the screen, the banking app flips automatically to the matching tab and highlights the exact figures, transactions, or local venues being discussed.

```mermaid
flowchart TD
    Customer(["Customer Speaks or Types"]) -->|"Starts turn"| Concierge["Front Concierge"]
    Concierge -->|"Spending and accounts"| Everyday["Everyday Banking"]
    Concierge -->|"Savings pots"| Savings["Savings Goals"]
    Concierge -->|"Home loans and buying"| Mortgages["Mortgages and Home Buying"]
    Concierge -->|"Nearby offers and walks"| Rewards["Local Rewards (Google Maps)"]
    Everyday -->|"Updates Spending or Home"| Screen["Banking Screen Updates Live"]
    Savings -->|"Updates Savings"| Screen
    Mortgages -->|"Updates Mortgage"| Screen
    Rewards -->|"Updates Rewards and Map"| Screen
```

## 2. How the Moving Parts Behind the Screen Fit Together

Under the hood, three pieces work together to deliver that split-screen experience:

- **The Banking Web App** runs in your browser. It shows your six banking tabs on the left, captures your voice or typed questions on the right, and plays the concierge's spoken replies.
- **The Bridge Server (Proxy)** sits safely between your browser and Google Cloud. It exists for two important reasons: browsers should never hold Google Cloud access credentials, and customer balances should live on the server rather than being supplied by the browser. The bridge server loads the active demo customer's account data, opens the live audio-and-text stream to CX Agent Studio, and forwards live screen updates straight back to the browser.
- **CX Agent Studio** hosts the five conversational desks, their safety guardrails, and the Python calculators that power every answer.

## 3. Why the AI Never Guesses Maths

Large language models are great at understanding natural speech ("What if I put an extra forty-five pounds a month into my pot?") and replying warmly. They are not built to do reliable compound-interest or mortgage amortisation arithmetic in their head.

Cloudbank solves this by splitting the work cleanly between the AI model and deterministic Python code:

| Job | Who Owns It | Everyday Analogy |
| :--- | :--- | :--- |
| Listening and speaking naturally | The AI voice model | A friendly, articulate banker who understands your question and reads the verified answer aloud clearly. |
| Calculating numbers and updating the screen | Deterministic Python controllers | A certified ledger calculator that works in exact pennies, checks fee-free limits, and flips the screen to the right tab. |
| Stepping in during distress or misuse | Built-in safety guardrails | A branch manager who steps in immediately with dedicated UK safeguarding support if a customer shares distress or vulnerability. |

Because the Python controllers and browser calculators share the exact same integer-penny maths and the AI model is instructed to speak only the verified figures returned by the controller (without inventing numbers of its own), the amounts you hear and the amounts shown on the Savings or Mortgage screen stay aligned to the penny.

Why split the assistant into five specialist desks instead of putting everything into one giant prompt? Keeping each specialist focused on one product area keeps its instructions short and accurate, makes it easy for separate product teams to evolve each journey independently, and shows how CX Agent Studio handles silent specialist handoffs without awkward "transferring you now" filler.

## 4. Four Ready-Made Customer Stories to Try

You can switch between four fictional UK customers at any time using the selector at the top of the screen. Each profile is designed to highlight a different real-world banking scenario:

- **Chloe (Homeowner):** Spots a `£45.00` Netflix price jump in November, checks how to cancel it, sees that redirecting `£45/mo` reaches her `£10,000` Home Emergency Pot `4 months` sooner (`June 2028`), compares overpaying her mortgage by `£200/mo` (`£17,849.18` interest saved), and explores independent local offers in Manchester.
- **David (Remortgager):** Reviews family spending, checks an unusual `£62.00` gym charge, and compares `2-year` (`4.15%`) and `5-year` (`3.75%`) fixed mortgage renewal options on his `£148,200` mortgage.
- **Tom (First-Time Buyer, Rents):** Does not have a mortgage yet, so asking about mortgages shows his indicative `£189,000` borrowing power alongside his `First Home Deposit` pot (`£14,200` of `£35,000` at `4.75% AER`) and lets him explore what redirecting a `£199/mo` software subscription could save.
- **Sarah (Pre-Retirement):** Tests the `10%` annual fee-free mortgage overpayment boundary (`£3,650` remaining this year on her `£96,500` mortgage at `4.05%`), showing both an overpayment that triggers an Early Repayment Charge warning (`£400/mo`) and a combination that lands right on the fee-free limit (`£250/mo` plus a `£650` lump sum).

## 5. Where to Go Next

- Trace Chloe, Sarah, and Tom turn by turn in the [End-to-End Walkthroughs](../architecture/end_to_end_walkthrough.md).
- Try the hands-on customer scenarios in the [QA Tester Guide](qa_tester_guide.md).
- Read why the engineering architecture is built this way in the [Tool-First Architecture Guide](../architecture/tool_first_architecture_guide.md).
- Explore official platform concepts in the [CX Agent Studio Documentation](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio), [Instructions Guide](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/instruction), and [Callbacks Guide](https://docs.cloud.google.com/gemini-enterprise-cx/cx-agent-studio/callback).
