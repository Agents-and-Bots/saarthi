# Smart Commute & Transport Management

Daily urban commuting in India is a moving target of surge pricing, traffic bottlenecks, and fragmented transit apps. Saarthi replaces manual fare-checking across multiple apps with a quiet, calendar-aware co-pilot on WhatsApp that optimizes every trip around your personal budget ceiling.

---

## How It Works

### 1. Bootstrapping Your Spend Baseline
Rather than imposing generic budgeting rules, Saarthi bootstraps from a simple WhatsApp conversation:
- *"What are you usually comfortable spending on a one-way office commute?"* (e.g., **₹150–₹200**)
- *"Are you okay taking the Metro + auto if it saves ₹100+ and stays within 10 minutes of a cab?"*
- Home address, office address, and preferred buffer before the first meeting.

Every real-time route decision is then anchored to staying **at or below your target price** without making you late.

---

### 2. Google Calendar-Aware Scheduling
Saarthi reads your **Google Calendar** in the background to understand your day before you even open a ride app:
- **WFH vs. Office Detection:** Skips commute planning automatically on Work-From-Home days, holidays, or out-of-office blocks.
- **Dynamic Departure Windows:** Looks at your first in-person meeting or office start time and checks traffic/fare curves 45–60 minutes ahead.
- **Surge Avoidance:** If leaving 12 minutes earlier avoids a predictable morning surge window and keeps the trip under budget, Saarthi nudges you early on WhatsApp instead of waiting until prices spike.

---

### 3. Real-Time Cost & Time Estimation
When your departure window approaches, Saarthi aggregates live data across:
- **Google Maps Routes & Transit API:** Live travel times for driving, auto-rickshaw routes, Metro schedules, feeder buses, and walking transfers.
- **Ride-Hailing APIs / MCPs:** Live fare estimates from **Uber** and other Indian ride-hailing providers (cabs, autos, bike-taxis where opted in).

All options are normalized into a single **Cost vs. Time Matrix** for your exact origin, destination, and deadline.

---

### 4. Multi-Modal Optimization Engine
Saarthi evaluates every viable option returned by Google Maps and ride providers:

| Mode Category | What Saarthi Evaluates | Typical Win |
| :--- | :--- | :--- |
| **Direct Cab** | Uber Go / Premier / other Indian cab providers | Best when cab fare is already below budget or time is tight. |
| **Direct Auto** | Live auto-rickshaw fare & ETA | Often 30–45% cheaper than cabs in mid-distance traffic. |
| **Hybrid (Metro + Last-Mile)** | Auto/cab to nearest Metro + Metro leg + last-mile auto/walk | Beats peak-hour traffic and cuts surge costs by 50–65%. |
| **Public Transit Only** | Direct Metro / AC bus + short walk | Lowest cost when schedule buffer is comfortable. |

**Decision Rule:** Saarthi filters out any route that misses your calendar deadline, ranks remaining options by net savings against your budget ceiling and total door-to-door time, and selects **one clear primary recommendation** plus one backup — zero clutter.

---

### 5. Human-Like Voice Confirmation (Sarvam Voice Agents)
At confirmation time, Saarthi doesn't bury you in a wall of WhatsApp text. A **Sarvam Voice Agent** calls you directly:
- **Concise & Natural:** Explains the recommended plan in 15–20 seconds using plain, conversational Indian English or Hinglish.
- **Live Negotiation:** Because the voice agent has live tool access mid-call, you can interrupt and ask:
  - *"Wait, what's the auto-only rate right now?"*
  - *"What if I skip the Metro and just take an Uber Go?"*
  - *"Can I leave 15 minutes later instead?"*
- Saarthi checks live rates on the spot, states the exact rupee and minute difference, and waits for your go-ahead.

---

### 6. Execution via Sarvam Cowork
Once you confirm on the call:
- **App-Based Rides:** **Sarvam Cowork** executes the ride booking workflow on the chosen cab or auto provider.
- **Metro Ticketing:** **Sarvam Cowork** handles Metro ticket booking for the transit leg.
- **Post-Booking Summary:** Saarthi drops a single compact confirmation message on WhatsApp with booking details, pickup ETA, and the rupees saved compared to the default surge cab fare.

---

## End-to-End Walkthrough

1. **8:20 AM (Background):** Saarthi checks Google Calendar — sees *"Product Sync at 10:00 AM (Office)"* and a commute budget ceiling of **₹180**.
2. **8:35 AM (Live Check):** Direct Uber Go is surging at **₹315 (48 min)**. Direct Auto is **₹225 (44 min)**. Auto to Metro + Metro + 5-min walk is **₹115 (41 min)**.
3. **8:40 AM (Sarvam Voice Call):**
   > **Saarthi:** *"Morning! You have your 10 AM sync at office. Cabs are surging at ₹315 right now. Metro plus an auto to the station is ₹115 and gets you there by 9:35 — saves ₹200. Should I book it?"*
   >
   > **You:** *"Hmm, what's a direct auto costing right now?"*
   >
   > **Saarthi:** *"Direct auto is ₹225 and takes about 44 minutes — ₹110 more than Metro plus auto. Want the Metro combo or direct auto?"*
   >
   > **You:** *"Let's do Metro plus auto."*
   >
   > **Saarthi:** *"Done, booking your Metro ticket and pickup auto now. Details coming on WhatsApp."*
4. **8:41 AM (WhatsApp):** Single clean confirmation card with auto pickup ETA, Metro QR ticket, and **₹200 saved** added to your monthly ledger.
