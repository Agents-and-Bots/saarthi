# Saarthi

**Your multilingual, Telegram-native & voice-powered household inventory and grocery savings co-pilot for shared flats.**

Saarthi lives inside your flat's Telegram group chat and quietly cuts recurring household grocery spend. After onboarding your flatmates, it tracks what is already in the kitchen, proactively calls your cook in their language to check what is running low, catches duplicate requests on the spot if an item was recently bought, compares **Zepto** and **Swiggy Instamart** carts in parallel, dodges extra delivery and handling fees with smart non-perishable staples, confirms over a brief phone call like a real person, and executes the order once you approve.

Built end-to-end on the **Sarvam AI** stack: **Saaras v4** (speech-to-text), **Bulbul v4 Flash** (text-to-speech), **Sarvam Voice Agents (Samvaad)**, **Sarvam-105B** (LLM reasoning), and **Indus Cowork** (agentic execution).

---

## Why Saarthi

Shared flats and busy Indian households leak money on groceries every week through four avoidable traps:

- **Duplicate buying:** Nobody remembers who ordered oil, atta, or spices three days ago, so the same staples get bought twice while perishables spoil.
- **Quick-commerce price drift:** Ordering on whichever app is open first misses ₹100–₹250 per cart in pack-size pricing, coupons, and platform markups between Zepto and Swiggy Instamart.
- **Hidden delivery & handling fees:** Small-cart, delivery, and handling charges quietly add ₹35–₹80 to every order — or push people into buying impulse snacks to hit free-delivery minimums.
- **Language & coordination friction:** Cooks and flatmates often speak different languages, turning a 30-second kitchen restock into missed messages, wrong quantities, and rushed orders.

Saarthi fixes all four inside one shared Telegram group and brief, natural phone calls.

---

## Core Capabilities

### 1. Telegram Group Chat for Flatmates (Any Language, Any Time)
- **Fast Flatmate Onboarding:** Add Saarthi to your flat's Telegram group chat and onboard all flatmates in minutes. Saarthi automatically knows the household size, preferred brands, and each member's language preferences.
- **Direct Chat-to-Order:** Any flatmate can add items directly in the Telegram group via text or voice note — in any Indian language, English, or code-mixed speech (Hinglish, Tanglish, etc.) — and trigger an order. Saarthi runs the exact same inventory check, dual-platform comparison, fee-avoidance logic, and confirmation flow.

### 2. Proactive Multilingual Cook Calls & Live Inventory Check
- **Outbound Voice Calls to the Cook:** Saarthi calls your cook via **Sarvam Voice Agents (Samvaad)** in their native language (Hindi, Marathi, Tamil, Telugu, Bengali, Kannada, etc.) to ask what kitchen essentials are running low.
- **Real-Time Duplicate Prevention:** During the call, Saarthi checks the flat's **Household Inventory Ledger**. If the cook asks for an item that was recently purchased (for example, 2 L of mustard oil delivered three days ago), Saarthi tells the cook right away on the call instead of ordering it again — ensuring only genuinely needed items reach the cart.

### 3. Dual MCP Comparison & Non-Perishable Fee Avoidance
- **Parallel Zepto & Swiggy Instamart Comparison:** Queries **Zepto MCP** and **Swiggy Instamart MCP (`mcp.swiggy.com/im`)** in parallel, scales quantities to the number of onboarded flatmates, normalizes per-unit prices across pack sizes, applies active coupons, and compares true checkout totals (including delivery and handling fees).
- **Smart Non-Perishable Cart Filler:** If the winning cart still incurs extra delivery, small-cart, or handling fees (or sits just below a free-delivery threshold), Saarthi automatically picks a useful **non-perishable staple** from the flat's recurring pantry list (salt, dal, detergent, dishwash liquid, spices, tea, poha, etc.) to waive the fee or improve net savings — and flags it explicitly for approval.

### 4. Human-Like Voice Confirmation & Seamless Payment
- **Concise Flatmate Confirmation Call:** Calls the designated flatmate or admin via **Samvaad** to summarize the needed items, the winning platform and rupee savings, any non-perishable filler added to avoid fees, and key cost-vs-quality trade-offs. Supports live voice edits mid-call.
- **Execution & Shared Ledger Update:** Places the confirmed order through **Indus Cowork** or sends a clean payment link in the Telegram group chat. Once paid, Saarthi updates the flat's shared **Household Inventory Ledger** and **Savings Ledger** automatically.

---

## System Overview

```mermaid
flowchart LR
    Flatmates["Flatmates & Admin (Telegram Group - Any Language)"]
    Cook["Cook / Helper (Phone Call - Any Language)"]

    subgraph Channels["Interface Layer"]
        TG["Telegram Group Bot"]
        Voice["Sarvam Voice Agents (Samvaad)"]
    end

    subgraph Sarvam["Sarvam AI Core"]
        Saaras["Saaras v4 (Indic & English ASR)"]
        LLM["Sarvam-105B Reasoning Engine"]
        Bulbul["Bulbul v4 Flash (Low-Latency Indic TTS)"]
    end

    subgraph State["Household State"]
        Inv["Household Inventory & Pantry Ledger"]
    end

    subgraph Pricing["Quick-Commerce MCPs"]
        Zepto["Zepto MCP"]
        Swiggy["Swiggy Instamart MCP"]
    end

    subgraph Action["Execution Layer"]
        Cowork["Indus Cowork (Scheduled Runs & Orders)"]
        TGPay["Telegram Payment Checkout"]
    end

    Flatmates <--> TG
    Flatmates <--> Voice
    Cook <--> Voice

    TG --> Saaras
    Saaras --> LLM
    LLM <--> Inv
    LLM <--> Pricing
    LLM <--> Voice
    Voice <--> Bulbul
    Voice <--> Saaras

    Voice --> Cowork
    LLM --> Cowork
    TG <--> TGPay
    Cowork --> Inv
    TGPay --> Inv
```

---

## Why Sarvam-Native

Saarthi is built exclusively on Sarvam AI because Indian households are naturally multilingual, code-switched, and voice-first:

| Sarvam Component | Role in Saarthi |
| :--- | :--- |
| **Saaras v4 (ASR)** | Understands multilingual Telegram voice notes from flatmates as well as live Cook and Flatmate speech over 8 kHz phone calls. Covers 22 Indian languages plus English, with `transcribe`, `translate`, `verbatim`, `translit`, and `codemix` output modes and keyterm prompting for household grocery brands. |
| **Sarvam-105B (LLM)** | Powers multilingual chat understanding, live inventory duplicate detection, household-size quantity scaling, cross-platform MCP cart optimization, non-perishable fee-avoidance selection, and concise call scripts. The `sarvam-105b-conversations` variant is tuned for real-time voice dialogue. |
| **Bulbul v4 Flash (TTS)** | Speaks over telephony with natural Indian cadence in 11 languages, accurately pronouncing rupee amounts, Indian grocery brands, and local ingredient names with under 250 ms time-to-first-audio. |
| **Sarvam Voice Agents (Samvaad)** | Powers both proactive outbound calls to the cook (with live mid-call inventory lookups) and brief, interruptible confirmation calls to flatmates (with live mid-call SKU and filler adjustments). Speaks 11 Indian languages plus English on telephony. |
| **Indus Cowork** | Sarvam's agentic workspace. Drives scheduled cook check-in workflows, executes confirmed quick-commerce cart placements, and maintains an approval-gated audit trail. |

---

## Product Principles

1. **Any Language, Any Time:** Every flatmate and the cook can speak or type in whichever language feels natural — no language locks or rigid menus.
2. **Prevent Waste Before Comparing Prices:** The cheapest item is the one you already have in the kitchen. Live inventory checks stop duplicate orders before a cart is even built.
3. **Beat Hidden Fees Without Impulse Buying:** Replace deadweight delivery and handling charges with non-perishable staples your flat will genuinely use.
4. **Signal Over Noise:** Never dump 40 SKUs into a busy group chat. Surface the winning cart, exact savings, and any fee-avoiding filler cleanly.
5. **Human-in-the-Loop Spend Control:** Cooks can report shortages and Saarthi can optimize carts, but payment only happens after a flatmate confirms.

---

## Documentation

| Document | Description |
| :--- | :--- |
| [System Architecture](docs/architecture.md) | End-to-end component architecture, data flows, sequence diagrams for cook calls and flatmate chat orders, and spend safety guardrails. |
| [Household Inventory & Groceries](docs/household-inventory.md) | Flatmate Telegram onboarding, live inventory tracking, proactive cook calling with duplicate prevention, Zepto & Swiggy Instamart MCP comparison, non-perishable fee avoidance, and checkout. |
| [Sarvam AI Integration & Voice UX](docs/sarvam-integration.md) | Deep dive into Saaras v4, Bulbul v4 Flash, Samvaad Voice Agents, Sarvam-105B reasoning, Indus Cowork execution, and conversational voice design for cook and flatmate calls. |
| [Roles, Telegram UX & Savings Model](docs/roles-and-ux.md) | Shared Telegram group UX, Flatmate vs. Admin vs. Cook permissions, anytime-multilingual interaction, onboarding flow, and the Savings Ledger. |

---

## Product Roadmap

- **Phase 1 — Telegram Flatmate Onboarding & Shared Inventory:** Group-chat bot setup, multilingual flatmate onboarding, household-size configuration, and live Household Inventory Ledger.
- **Phase 2 — Proactive Cook Calling & Duplicate Prevention:** Outbound Sarvam Voice Agent (Samvaad) calls to the cook in regional languages with real-time inventory cross-checks during the call.
- **Phase 3 — Dual MCP Comparison & Fee-Avoidance Engine:** Parallel Zepto MCP and Swiggy Instamart MCP cart optimization, unit-price normalization, coupon discovery, and smart non-perishable cart filling to eliminate delivery and handling fees.
- **Phase 4 — Voice Confirmation, Execution & Savings Ledger:** Interruptible flatmate confirmation calls, Indus Cowork order execution, Telegram payment handoff, and weekly flat savings summaries.
