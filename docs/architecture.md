# System Architecture

Saarthi is designed as an event-driven, Sarvam-native personal assistant that bridges two familiar Indian consumer channels — **WhatsApp** and **telephony voice calls** — with live urban mobility and quick-commerce ecosystems.

---

## High-Level Architecture

```mermaid
flowchart TD
    subgraph Users["Household Users"]
        Owner["Owner / Admin"]
        Helper["Helper / Cook"]
    end

    subgraph Interface["Interface Layer"]
        WAGW["WhatsApp Gateway (Role Router)"]
        VoiceAgent["Sarvam Voice Agents (Samvaad)"]
    end

    subgraph Core["Sarvam AI Intelligence Layer"]
        Saaras["Saaras v4 ASR (22 Indic Languages + English)"]
        Orchestrator["Sarvam-105B Reasoning & Decision Engine"]
        Bulbul["Bulbul v4 Flash TTS (Telephony Audio)"]
    end

    subgraph Memory["State & Preferences Store"]
        Profile["Commute Budget & Office/WFH Cache"]
        Household["Household Size & Brand Preferences"]
        Ledger["Savings Ledger & Audit Log"]
    end

    subgraph Integrations["External Context & Pricing"]
        GCal["Google Calendar API"]
        GMaps["Google Maps Routes & Transit API"]
        RideAPIs["Uber & Indian Cab / Auto APIs & MCPs"]
        SwiggyMCP["Swiggy Instamart MCP (mcp.swiggy.com/im)"]
        ZeptoMCP["Zepto MCP"]
    end

    subgraph Execution["Action & Checkout Layer"]
        Cowork["Indus Cowork (App Booking, Metro & Orders)"]
        WAPay["WhatsApp Payment Interface"]
    end

    Owner <--> WAGW
    Helper --> WAGW
    Owner <--> VoiceAgent

    WAGW --> Saaras
    Saaras --> Orchestrator
    Orchestrator <--> Memory
    Orchestrator <--> GCal
    Orchestrator <--> GMaps
    Orchestrator <--> RideAPIs
    Orchestrator <--> SwiggyMCP
    Orchestrator <--> ZeptoMCP

    Orchestrator <--> VoiceAgent
    VoiceAgent <--> Saaras
    VoiceAgent <--> Bulbul

    Orchestrator --> Cowork
    VoiceAgent --> Cowork
    Orchestrator --> WAPay
    Cowork --> Ledger
    WAPay --> Ledger
```

---

## Architectural Layers

### 1. Interface Layer
- **WhatsApp Gateway (Role Router):** Identifies the sender's phone number against the household directory and routes messages into either the **Owner / Admin** context or the **Helper / Cook** context. Supports text, regional voice notes, concise recommendation cards, and payment links.
- **Sarvam Voice Agents (Samvaad):** Handles outbound confirmation calls when a commute booking or grocery cart is ready for approval. Speaks 11 Indian languages plus English and supports natural barge-in (interruptions) and mid-call tool invocation so the Owner can adjust options live.

### 2. Sarvam AI Intelligence Layer
- **Saaras v4 (ASR):** Converts regional-language and code-mixed WhatsApp voice notes from Helpers — as well as real-time 8 kHz telephony audio during Owner calls — into clean, entity-normalized text. Covers 22 Indian languages plus English.
- **Sarvam-105B Reasoning & Decision Engine:** Orchestrates intent parsing, departure-time planning, multi-modal cost-vs-time ranking, household-size quantity scaling, cross-platform SKU normalization, and concise spoken script generation.
- **Bulbul v4 Flash (TTS):** Synthesizes low-latency, natural Indian-accented speech for confirmation calls in 11 languages, pronouncing rupee values, local street/station names, and Indian retail brands accurately.

### 3. External Context & Pricing Integrations
- **Google Calendar API:** Provides daily schedule context (in-office vs. WFH days, first meeting, evening end time) to trigger proactive commute planning.
- **Google Maps Routes & Transit API:** Supplies real-time travel durations across driving, two-wheeler/auto, Metro, bus, and multi-modal walking + transit legs.
- **Ride-Hailing APIs / MCPs:** Fetches live fare estimates across Uber and other Indian cab/auto providers to evaluate cab-only, auto-only, and hybrid transit combinations.
- **Quick-Commerce MCPs:**
  - **Swiggy Instamart MCP (`mcp.swiggy.com/im`):** Live SKU search, pack pricing, coupon discovery, and cart simulation.
  - **Zepto MCP:** Live inventory lookup, pricing, active deals, and cart composition.

### 4. Action & Execution Layer
- **Indus Cowork:** Sarvam's agentic workspace. Executes confirmed, multi-step real-world workflows — booking app-based rides (cab/auto), booking Metro tickets, or completing grocery orders.
- **WhatsApp Payment Interface:** Provides an alternative, zero-friction checkout link directly inside the Owner's WhatsApp thread when the Owner prefers manual payment approval.

### 5. State & Preferences Store
- **Commute Profile:** User's comfortable per-trip spend ceiling, home/office coordinates, preferred transit tolerance, and cached calendar patterns.
- **Household Profile:** Number of household members, recurring staple brands, quality vs. budget preferences, and registered Helper phone numbers.
- **Savings Ledger:** Records baseline estimated cost vs. confirmed spend for every commute and grocery order to surface transparent monthly savings.

---

## Core Sequence Flows

### Commute Planning, Voice Confirmation & Booking

```mermaid
sequenceDiagram
    participant Cal as "Google Calendar"
    participant Core as "Sarvam-105B Reasoning Engine"
    participant Maps as "Google Maps & Ride APIs"
    participant Voice as "Sarvam Voice Agent"
    participant Owner as "Owner / Admin"
    participant Cowork as "Indus Cowork"

    Cal->>Core: "Office day detected (First meeting 10:00 AM)"
    Core->>Maps: "Fetch live ETAs & fares (Cab, Auto, Metro + Last Mile)"
    Maps-->>Core: "Route & fare matrix"
    Core->>Core: "Rank options below user budget ceiling"
    Core->>Voice: "Trigger brief confirmation call with top plan"
    Voice->>Owner: "Metro + auto saves ₹180 and gets you in by 9:45 AM. Lock it in?"
    Owner->>Voice: "Check auto-only price right now."
    Voice->>Maps: "Live tool call: fetch current auto fare"
    Maps-->>Voice: "Auto-only is ₹210 (42 min)"
    Voice->>Owner: "Auto-only is ₹210 vs ₹115 for Metro + auto. Which one?"
    Owner->>Voice: "Go with Metro + auto."
    Voice->>Cowork: "Book Metro ticket + schedule pickup auto"
    Cowork-->>Owner: "WhatsApp confirmation + ₹180 logged to Savings Ledger"
```

### Helper Voice Memo, Cart Comparison & Order Execution

```mermaid
sequenceDiagram
    participant Helper as "Helper / Cook"
    participant WA as "WhatsApp Gateway"
    participant Saaras as "Saaras v4 (ASR)"
    participant Core as "Sarvam-105B Reasoning Engine"
    participant MCP as "Zepto & Swiggy Instamart MCPs"
    participant Voice as "Sarvam Voice Agent"
    participant Owner as "Owner / Admin"
    participant Exec as "Indus Cowork / WA Pay"

    Helper->>WA: "Regional voice note (Atta, oil, tomatoes out of stock)"
    WA->>Saaras: "Transcribe regional / code-mixed audio"
    Saaras-->>Core: "Structured item list"
    Core->>Core: "Scale quantities for household member count"
    Core->>MCP: "Parallel SKU search, pack pricing & coupon check"
    MCP-->>Core: "Normalized cart totals (incl. delivery & handling)"
    Core->>Voice: "Initiate Owner confirmation call"
    Voice->>Owner: "Swiggy Instamart saves ₹145 after coupon. Keep Aashirvaad atta?"
    Owner->>Voice: "Yes, place it."
    Voice->>Exec: "Place order via Cowork or send WhatsApp payment link"
    Exec-->>Owner: "Order confirmed + ₹145 logged to Savings Ledger"
```

---

## Security, Privacy & Spend Guardrails

1. **Strict Role Isolation:** Helper/Cook accounts can only submit refill requests and receive non-financial acknowledgments (*"Got it, sent to the household admin"*). They can never view budgets, authorize payments, or trigger bookings.
2. **Explicit Confirmation Before Spend:** No ride booking, Metro ticket purchase, or grocery checkout is executed without explicit Owner confirmation over voice or WhatsApp.
3. **Scoped OAuth & MCP Tokens:** Calendar, Maps, and Quick-Commerce MCP connections use least-privilege, user-authorized sessions (e.g., OAuth 2.1 with PKCE for MCP servers).
4. **No Silent Overspend:** If live surge pricing pushes every viable option above the Owner's configured ceiling, Saarthi flags the overrun explicitly on the call instead of booking automatically.
