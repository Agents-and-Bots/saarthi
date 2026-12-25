# Saarthi

**Your quiet, WhatsApp-native co-pilot for cutting daily urban spend — confirmed over a 20-second phone call like a real person.**

Saarthi runs in the background on WhatsApp to eliminate the silent daily bleed of surge-priced commutes and fragmented quick-commerce grocery bills. Instead of making you juggle six apps, compare ten tabs, or decode kitchen restock messages in the middle of a workday, Saarthi does the legwork automatically, distills everything into pure signal, calls you briefly to confirm cost-vs-convenience trade-offs, and executes the booking or order once you give the nod.

Built end-to-end on the **Sarvam AI** stack: **Saaras v4** (speech-to-text), **Bulbul v4 Flash** (text-to-speech), **Sarvam Voice Agents (Samvaad)**, **Sarvam-105B** (LLM reasoning), and **Indus Cowork** (agentic execution).

---

## Why Saarthi

Urban daily spending rarely leaks from big purchases — it leaks from small, repetitive friction:

- **Commute surge tax:** Leaving 15 minutes too late or defaulting to a direct cab when a Metro + last-mile auto saves ₹180 and arrives around the same time.
- **Quick-commerce price drift:** Ordering the same household staples on whichever app is open first, missing ₹100–₹250 per cart in pack-size pricing, coupons, and handling fee differences between Zepto and Swiggy Instamart.
- **Household coordination friction:** Cooks and domestic helpers speak regional languages, while household admins are in meetings — leading to missed refills, wrong quantities, or impulsive last-minute orders.

Saarthi solves all three without introducing another app to open.

---

## Core Product Pillars

### 1. Smart Commute & Transport Management
A conversational WhatsApp assistant (lightweight and ambient, inspired by Dots and Muse) that plans your daily commute around your real schedule and your real budget:

- **Calendar-Aware Timing:** Connects to **Google Calendar** to read office timings, meetings, and WFH vs. in-office days, deciding when you should leave before surge pricing spikes.
- **Budget-First Bootstrapping:** Learns what you are actually comfortable spending per commute and optimizes every trip in real time to stay beneath that ceiling.
- **Live Multi-Modal Estimation:** Pulls real-time ETAs from **Google Maps** alongside live fares from **Uber** and other Indian ride-hailing providers (via MCP/API) plus public transit options (Metro, bus).
- **Cost vs. Time Optimization:** Evaluates direct cab vs. auto vs. Metro + last-mile cab/auto hybrids, recommending the best trade-off rather than dumping raw fare lists.
- **Voice Confirmation & Live Re-Checks:** Calls you at confirmation time via **Sarvam Voice Agents**, explains the plan in a few crisp sentences, lets you ask live follow-ups (*"check auto-only prices right now"*), and books the confirmed ride or Metro ticket through **Indus Cowork**.

### 2. Multi-Role Household Inventory & Grocery Refilling
A two-role WhatsApp workflow (**Owner / Admin** and **Helper / Cook**) that turns regional kitchen voice notes into optimized, price-compared grocery carts:

- **Regional Voice Memos:** Your cook or helper sends a quick WhatsApp voice note in any Indian language (Hindi, Marathi, Tamil, Telugu, Bengali, Kannada, Hinglish, etc.) whenever essentials run low.
- **Household-Size Scaling:** Transcribes and structures the refill request with **Saaras v4**, then scales item quantities intelligently based on how many people live in the household.
- **Cross-Platform Cart Optimization:** Queries **Zepto MCP** and **Swiggy Instamart MCP** in parallel to compare live SKU prices, pack sizes, active deals, and delivery/handling fees — filtering out clutter to build a high-signal cart.
- **Cost vs. Quality Voice Confirmation:** Calls the Owner/Admin via **Sarvam Voice Agents** to review key trade-offs like a real person (*"Swiggy Instamart is ₹145 cheaper after coupon; want Aashirvaad atta or the store-brand pack to save another ₹40?"*).
- **Seamless Execution:** Places the confirmed order through **Indus Cowork** or sends a clean WhatsApp payment interface so the Owner stays in control of every rupee spent.

---

## System Overview

```mermaid
flowchart LR
    Owner["Owner / Admin (WhatsApp + Phone)"]
    Helper["Helper / Cook (Regional Voice Notes)"]

    subgraph Channels["Interface Layer"]
        WA["WhatsApp Bot"]
        Voice["Sarvam Voice Agents (Samvaad)"]
    end

    subgraph Sarvam["Sarvam AI Core"]
        Saaras["Saaras v4 (Indic & Hinglish ASR)"]
        LLM["Sarvam-105B Reasoning Engine"]
        Bulbul["Bulbul v4 Flash (Low-Latency Indic TTS)"]
    end

    subgraph Context["Live Context & Pricing"]
        GCal["Google Calendar"]
        GMaps["Google Maps Routes & Transit"]
        Cabs["Uber & Indian Ride APIs / MCPs"]
        QComm["Zepto MCP & Swiggy Instamart MCP"]
    end

    subgraph Action["Execution Layer"]
        Cowork["Indus Cowork (Bookings & Orders)"]
        WAPay["WhatsApp Payment Checkout"]
    end

    Owner <--> WA
    Helper --> WA
    Owner <--> Voice

    WA --> Saaras
    Saaras --> LLM
    LLM <--> Context
    LLM --> Voice
    Voice <--> Bulbul
    Voice <--> Saaras

    Voice --> Cowork
    WA --> WAPay
    LLM --> Cowork
```

---

## Why Sarvam-Native

Saarthi is built exclusively on Sarvam AI because daily Indian life is multilingual, code-switched, and voice-first:

| Sarvam Component | Role in Saarthi |
| :--- | :--- |
| **Saaras v4 (ASR)** | Understands regional and code-mixed helper voice memos on WhatsApp as well as live Owner speech over 8 kHz phone calls. Covers 22 Indian languages plus English, with transcribe, translate, verbatim, translit and codemix output modes. |
| **Sarvam-105B (LLM)** | Runs budget-aware multi-modal commute ranking, household quantity scaling, cross-platform cart optimization, and concise dialogue planning. The `sarvam-105b-conversations` variant is tuned for real-time voice dialogue. |
| **Bulbul v4 Flash (TTS)** | Speaks over telephony with natural Indian cadence in 11 languages, accurately pronouncing rupee amounts, Indian grocery brands, localities, and Metro stations. |
| **Sarvam Voice Agents (Samvaad)** | Powers short, interruptible outbound confirmation calls with live mid-call tool calling (re-checking auto fares or swapping brands on the fly). Speaks 11 Indian languages plus English on telephony. |
| **Indus Cowork** | Sarvam's agentic workspace. Executes confirmed real-world actions — booking app-based rides, issuing Metro tickets, and placing quick-commerce orders. |

---

## Product Principles

1. **Zero App Fatigue:** Everything happens inside WhatsApp and brief phone calls. No dashboards to babysit.
2. **Signal Over Noise:** Saarthi never dumps 15 routes or 40 SKUs. It recommends the smartest option, states the savings, and lets you adjust.
3. **Human-in-the-Loop Spend Control:** Helpers can request refills, and Saarthi can prepare plans — but money only moves after the Owner confirms.
4. **Budget-First Bootstrapping:** Optimization starts from what *you* are comfortable spending, not platform defaults.

---

## Documentation

| Document | Description |
| :--- | :--- |
| [System Architecture](docs/architecture.md) | End-to-end component architecture, data flows, sequence diagrams, and spend safety guardrails. |
| [Smart Commute & Transport](docs/commute-management.md) | Calendar-aware departure timing, budget bootstrapping, multi-modal cost/time optimization, voice confirmation, and Indus Cowork booking. |
| [Household Inventory & Groceries](docs/household-inventory.md) | Two-role WhatsApp flow, regional voice-note parsing, household-size scaling, Zepto & Swiggy Instamart MCP comparison, and checkout. |
| [Sarvam AI Integration & Voice UX](docs/sarvam-integration.md) | Deep dive into Saaras v4, Bulbul v4 Flash, Samvaad Voice Agents, Sarvam-105B reasoning, Indus Cowork execution, and conversational voice design. |
| [Roles, WhatsApp UX & Savings Model](docs/roles-and-ux.md) | Conversational WhatsApp design, Owner vs. Helper permissions, onboarding, and the personal savings ledger. |

---

## Product Roadmap

- **Phase 1 — Foundation & Conversational Core:** WhatsApp role-based onboarding (Owner & Helper), Google Calendar sync, commute budget baseline, and household member profile.
- **Phase 2 — Live Pricing & Multi-Modal Intelligence:** Google Maps + ride-hailing fare aggregation (cab, auto, Metro hybrids) and parallel Zepto MCP + Swiggy Instamart MCP cart comparison.
- **Phase 3 — Interactive Voice Confirmation:** Sarvam Voice Agents (Samvaad) outbound calls with live barge-in, mid-call fare re-checks, and cost-vs-quality cart negotiation.
- **Phase 4 — Autonomous Execution & Savings Ledger:** End-to-end booking and ordering via Indus Cowork, WhatsApp payment handoff, and weekly high-signal savings summaries.
