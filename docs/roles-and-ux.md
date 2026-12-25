# Roles, WhatsApp UX & Savings Model

Saarthi is built around one core UX belief: **a money-saving assistant should never feel like extra work.** Inspired by minimalist, chat-native assistants like Dots and Muse, Saarthi lives inside WhatsApp, stays quiet until something actionable happens, and escalates to a brief voice call only when a real spend decision needs your input.

---

## WhatsApp-First Conversational Philosophy

- **Ambient, Not Chatty:** Saarthi does not send daily motivational tips, promotional spam, or raw price dumps. You hear from it only when a commute window opens, a helper submits a refill request, or a weekly savings recap is ready.
- **Signal Over Noise:** Every WhatsApp message fits on a single mobile screen without scrolling — showing the recommended choice, exact rupee cost, rupee savings, and a clear action.
- **Voice for Decisions, Chat for Receipts:** Exploring trade-offs (*"auto vs. Metro?"*, *"Aashirvaad vs. store brand?"*) is 5x faster in a 20-second phone call than typing back and forth; receipts, QR tickets, and payment links live neatly in WhatsApp for easy reference.

---

## Role Matrix & Permissions

| Capability | Owner / Admin | Helper / Cook |
| :--- | :---: | :---: |
| Link Google Calendar & set commute budget | Yes | No |
| Set household member count & quality rules | Yes | No |
| Send regional voice memos for grocery refills | Yes | Yes |
| Receive language-matched refill acknowledgments | Yes | Yes |
| View cross-platform cart comparisons & deals | Yes | No |
| Receive Sarvam Voice confirmation calls | Yes | No |
| Authorize ride/Metro bookings & grocery payments | Yes | No |
| View personal Savings Ledger | Yes | No |

---

## Onboarding Flow (Under 3 Minutes on WhatsApp)

1. **Welcome & Commute Baseline:** Owner messages Saarthi on WhatsApp, links **Google Calendar**, confirms home/office locations, and shares their comfortable daily commute spend ceiling.
2. **Household Setup:** Owner enters the number of household members, links **Zepto** and **Swiggy Instamart** accounts (via MCP OAuth), and shares any non-negotiable brand/quality preferences (e.g., *"always keep Aashirvaad atta and Amul milk"*).
3. **Add Helper Role:** Owner shares the Helper/Cook's phone number and preferred language. Saarthi sends the Helper a friendly voice + text welcome in their language explaining: *"Whenever anything finishes in the kitchen, just send me a voice note here."*

---

## Message Design: Signal vs. Noise

**What Saarthi avoids:**
> *"Here are 6 routes to your office: Uber Go ₹315, Uber Premier ₹420, Ola Mini ₹305, Rapido Auto ₹225, Metro Blue Line + Auto ₹115, Bus 412 ₹45. Reply 1–6 to pick..."*

**What Saarthi sends (post-call confirmation card):**
> **Commute Locked — ₹115 (Saved ₹200)**
> - Auto to Metro: Arriving in 4 min (KA-01-XX-1234)
> - Metro QR Ticket: Attached below
> - Est. Arrival: 9:35 AM (25 min before your 10:00 AM sync)

**And for groceries:**
> **Swiggy Instamart Cart — ₹948 (Saved ₹145 vs. Zepto)**
> - 5 items scaled for 3 members (Aashirvaad Atta 5 kg, Mustard Oil 1 L, Tomatoes 500 g, Milk 1 L, Whole Wheat Bread)
> - Coupon `SAVE100` applied
> - [Tap to Pay ₹948 on WhatsApp]

---

## The Savings Ledger

Every confirmed commute and grocery order logs a simple, transparent baseline comparison:

- **Commute Savings:** `Default Peak Cab Fare − Confirmed Multi-Modal / Optimized Fare`
- **Grocery Savings:** `Higher Platform Cart Total (incl. fees) − Confirmed Optimized Cart Total (after coupons & fees)`

Once a week, Saarthi sends a single 4-line summary on WhatsApp:
> **Weekly Saarthi Recap**
> - Commutes optimized: 6 trips · **₹940 saved**
> - Grocery refills optimized: 2 orders · **₹310 saved**
> - **Total saved this week: ₹1,250**
