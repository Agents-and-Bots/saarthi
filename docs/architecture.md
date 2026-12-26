# System Architecture

Saarthi is an event-driven, Sarvam-native household inventory and grocery savings assistant that connects a flat's shared **Telegram group chat** and **telephony voice calls** with live Indian quick-commerce MCP servers.

---

## High-Level Architecture

```mermaid
flowchart TD
    subgraph Users["Household Users"]
        Flatmates["Flatmates & Admin (Any Language)"]
        Cook["Cook / Helper (Any Language)"]
    end

    subgraph Interface["Interface Layer"]
        TGBot["Telegram Group Bot (Multilingual Text & Voice Router)"]
        VoiceAgent["Sarvam Voice Agents (Samvaad Telephony)"]
    end

    subgraph Core["Sarvam AI Intelligence Layer"]
        Saaras["Saaras v4 ASR (22 Indic Languages + English)"]
        Orchestrator["Sarvam-105B Reasoning & Decision Engine"]
        Bulbul["Bulbul v4 Flash TTS (11 Languages, 8 kHz Telephony)"]
    end

    subgraph Memory["State & Inventory Store"]
        Inventory["Household Inventory Ledger (Stock, Dates & Burn Rate)"]
        Directory["Flatmate Directory & Language Preferences"]
        Pantry["Recurring Non-Perishable Staples & Brand Rules"]
        Ledger["Savings Ledger & Audit Log"]
    end

    subgraph Integrations["Quick-Commerce MCPs"]
        SwiggyMCP["Swiggy Instamart MCP (mcp.swiggy.com/im)"]
        ZeptoMCP["Zepto MCP"]
    end

    subgraph Execution["Action & Checkout Layer"]
        Cowork["Indus Cowork (Scheduled Runs & Order Execution)"]
        TGPay["Telegram Payment Checkout"]
    end

    Flatmates <--> TGBot
    Flatmates <--> VoiceAgent
    Cook <--> VoiceAgent

    TGBot --> Saaras
    TGBot --> Orchestrator
    Saaras --> Orchestrator
    Orchestrator <--> Memory
    Orchestrator <--> SwiggyMCP
    Orchestrator <--> ZeptoMCP

    Orchestrator <--> VoiceAgent
    VoiceAgent <--> Saaras
    VoiceAgent <--> Bulbul

    Orchestrator --> Cowork
    VoiceAgent --> Cowork
    Orchestrator --> TGPay
    Cowork --> Inventory
    Cowork --> Ledger
    TGPay --> Inventory
    TGPay --> Ledger
```

---

## Architectural Layers

### 1. Interface Layer
- **Telegram Group Bot (Multilingual Text & Voice Router):** Lives inside the flat's shared Telegram group. Identifies each onboarded flatmate, accepts text or voice notes in any Indian language or English, surfaces compact comparison and inventory cards, and delivers one-tap payment checkout links.
- **Sarvam Voice Agents (Samvaad):** Handles outbound and interactive telephony calls in 11 Indian languages plus English — both for **proactive kitchen check-in calls with the cook** (with live inventory lookups) and **concise confirmation calls with flatmates** (with full barge-in and live mid-call cart edits).

### 2. Sarvam AI Intelligence Layer
- **Saaras v4 (ASR):** Transcribes multilingual Telegram voice notes from flatmates and live 8 kHz telephony audio from cook and flatmate calls across 22 Indian languages plus English, with automatic language detection and keyterm prompting for household brands and regional ingredient names.
- **Sarvam-105B Reasoning & Decision Engine:** Orchestrates multilingual intent extraction, live inventory duplicate detection, household-size quantity scaling, parallel MCP SKU and coupon comparison, non-perishable fee-avoidance selection, and concise spoken script generation. Uses `sarvam-105b-conversations` inside live voice calls.
- **Bulbul v4 Flash (TTS):** Synthesizes low-latency (<250 ms first audio), natural Indian-accented 8 kHz telephony speech in 11 languages, pronouncing rupee values, local ingredient terms, and Indian retail brands accurately.

### 3. State & Inventory Store
- **Household Inventory Ledger:** Records every delivered item, quantity, purchase timestamp, and estimated depletion curve scaled to the number of onboarded flatmates — enabling instant detection of recently bought items.
- **Flatmate Directory & Language Preferences:** Tracks onboarded flatmates, household admin(s), the cook's phone number, and preferred languages (while still allowing anyone to switch languages dynamically at any point).
- **Recurring Non-Perishable Staples & Brand Rules:** Stores the flat's trusted non-perishable items (salt, dal, detergent, dishwash liquid, tea, poha, spices) used by the fee-avoidance filler, alongside brand/quality preferences.
- **Savings Ledger:** Logs cross-platform price/coupon savings, duplicate purchases prevented by inventory tracking, and delivery/handling fees avoided.

### 4. Quick-Commerce MCP Integrations
- **Swiggy Instamart MCP (`mcp.swiggy.com/im`):** Live SKU search, pack-size pricing, active coupon discovery, fee calculation, and cart building.
- **Zepto MCP:** Live inventory lookup, pricing, active deals, fee calculation, and cart composition.

### 5. Action & Execution Layer
- **Indus Cowork:** Sarvam's agentic workspace. Drives scheduled cook check-in runs and executes confirmed multi-step grocery order placements under human approval.
- **Telegram Payment Checkout:** Delivers a verified payment/checkout link directly inside the flat's Telegram group so the confirming flatmate authorizes payment cleanly.

---

## Core Sequence Flows

### Flow 1: Proactive Cook Call, Live Inventory Check, Fee-Avoidance & Confirmation

```mermaid
sequenceDiagram
    participant Cowork as "Indus Cowork (Scheduler)"
    participant Voice as "Sarvam Voice Agent (Samvaad)"
    participant Cook as "Cook / Helper"
    participant Inv as "Household Inventory Ledger"
    participant Core as "Sarvam-105B Engine"
    participant MCP as "Zepto & Swiggy Instamart MCPs"
    participant Admin as "Flatmate / Admin"
    participant TG as "Telegram Group & Payment"

    Cowork->>Voice: "Start scheduled kitchen check-in call"
    Voice->>Cook: "Namaste Didi, kitchen mein kya khatam ho raha hai?"
    Cook->>Voice: "Sarson ka tel, atta aur tamatar khatam hai."
    Voice->>Inv: "Live check: mustard oil, atta, tomatoes"
    Inv-->>Voice: "Mustard oil (2 L) delivered 3 days ago; atta & tomatoes needed"
    Voice->>Cook: "Didi, 2 L sarson ka tel 3 din pehle aaya tha — check kijiye! Atta aur tamatar note kar liya."
    Cook->>Voice: "Achha theek hai, bas atta aur tamatar mangwa dijiye."
    Voice->>Core: "Confirmed needed items: atta, tomatoes"
    Core->>MCP: "Parallel search, unit pricing, coupons & fees (scaled for 4 flatmates)"
    MCP-->>Core: "Swiggy Instamart cheaper by ₹95, but ₹35 handling/delivery fee applies"
    Core->>Core: "Add recurring non-perishable (1 kg salt / dishwash gel) to waive fee"
    Core->>Voice: "Call flatmate to confirm cart & non-perishable filler"
    Voice->>Admin: "Cook needs atta & tomatoes. Instamart saves ₹95; added ₹65 dishwash gel to waive ₹35 fee. Confirm?"
    Admin->>Voice: "Confirmed, send the payment link."
    Voice->>TG: "Send checkout card + payment link to Telegram group"
    Admin->>TG: "Completes payment"
    TG->>Inv: "Log delivered items & update Savings Ledger"
```

### Flow 2: Flatmate Multilingual Chat Order in Telegram Group

```mermaid
sequenceDiagram
    participant Mate as "Any Flatmate (Any Language)"
    participant TG as "Telegram Group Bot"
    participant Saaras as "Saaras v4 (ASR)"
    participant Inv as "Household Inventory Ledger"
    participant Core as "Sarvam-105B Engine"
    participant MCP as "Zepto & Swiggy Instamart MCPs"
    participant Exec as "Indus Cowork / TG Pay"

    Mate->>TG: "Voice/text in any language: Add coffee, oats, and 2 packs of bread"
    TG->>Saaras: "Transcribe if voice message"
    Saaras-->>Core: "Structured request: coffee, oats, bread (x2)"
    Core->>Inv: "Check recent orders for duplicates"
    Inv-->>Core: "Oats (1 kg) bought 2 days ago; coffee & bread needed"
    Core->>TG: "Heads up: 1 kg oats was ordered 2 days ago — keeping coffee & bread. Comparing Zepto vs Instamart..."
    Core->>MCP: "Parallel comparison (prices, coupons, handling & delivery fees)"
    MCP-->>Core: "Zepto cheaper; adding ₹49 Tata Salt waives ₹30 small-cart fee"
    Core->>TG: "Confirm cart (Zepto ₹412, saved ₹88 + avoided ₹30 fee with salt)?"
    Mate->>TG: "Confirms (via chat or quick Samvaad call)"
    Core->>Exec: "Place order via Indus Cowork or Telegram payment link"
    Exec-->>Inv: "Update shared Inventory & Savings Ledger"
```

---

## Security, Privacy & Spend Guardrails

1. **Strict Role Isolation:** The cook can report low stock and receive inventory feedback on calls, but can never view flat finances, authorize payments, or place orders.
2. **Explicit Confirmation Before Spend:** No grocery order is placed or charged until a flatmate explicitly confirms the final cart — including any non-perishable filler added to avoid fees.
3. **Scoped OAuth & MCP Tokens:** Zepto MCP and Swiggy Instamart MCP connections use least-privilege, user-authorized sessions (such as OAuth 2.1 with PKCE).
4. **Full Group Transparency:** Every completed order posts a compact receipt, updated inventory items, and rupee savings back to the Telegram group so every flatmate stays aligned.
