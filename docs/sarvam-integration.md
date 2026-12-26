# Sarvam AI Stack & Voice UX Specification

Saarthi runs exclusively on the **Sarvam AI** ecosystem. Rather than bolting generic English-first models onto Indian households, every speech, multilingual chat, telephony calling, reasoning, and workflow-execution step is powered natively by Sarvam.

---

## End-to-End Sarvam Stack Mapping

```mermaid
flowchart LR
    subgraph Input["Multilingual Voice & Chat Input"]
        TGVoice["Flatmate Telegram Voice & Text (Any Language)"]
        CookAudio["Live Cook Call Audio (8 kHz Telephony)"]
        AdminAudio["Live Flatmate Confirmation Audio (8 kHz Telephony)"]
    end

    subgraph SarvamStack["Sarvam AI Platform"]
        Saaras["Saaras v4 (ASR)"]
        Reason["Sarvam-105B (LLM)"]
        Samvaad["Sarvam Voice Agents (Samvaad)"]
        Bulbul["Bulbul v4 Flash (TTS)"]
        Cowork["Indus Cowork"]
    end

    subgraph Outputs["Real-World Outcomes"]
        CookCall["Cook Inventory Check & Duplicate Alert"]
        ConfirmCall["Flatmate Cart & Filler Confirmation Call"]
        Order["Zepto / Swiggy Instamart Order Execution"]
    end

    TGVoice --> Saaras
    TGVoice --> Reason
    CookAudio --> Saaras
    AdminAudio --> Saaras
    Saaras --> Reason
    Reason <--> Samvaad
    Samvaad --> Bulbul
    Bulbul --> CookCall
    Bulbul --> ConfirmCall
    Samvaad --> Cowork
    Reason --> Cowork
    Cowork --> Order
```

---

## Component Deep Dive

### 1. Saaras v4 (Speech-to-Text / ASR)
Saaras v4 is Sarvam's speech-recognition model: **22 Indian languages plus English**, automatic language detection, and five output modes (`transcribe`, `translate`, `verbatim`, `translit`, `codemix`). In Saarthi it serves two critical roles:
- **Multilingual Telegram Voice Notes:** Transcribes voice messages sent by any flatmate in the Telegram group across 22 Indian languages plus English — including code-mixed speech (Hinglish, Tanglish, Marathi-Hindi, etc.) — handling colloquial ingredient names (*"dhaniya"*, *"jeera"*, *"chakki atta"*) and spoken quantities accurately. Keyterm prompting (up to 50 names, brands, or terms per request) keeps recognition biased toward the flat's recurring grocery vocabulary.
- **Real-Time Telephony ASR:** Captures live speech from both **cook check-in calls** and **flatmate confirmation calls** over 8 kHz phone lines through Saaras v4's realtime streaming API, with automatic language detection and entity/number normalization so phrases like *"2 kilo aata"* or *"salt hata do, detergent rakh lo"* are parsed reliably.

### 2. Sarvam Voice Agents (Samvaad)
Samvaad is Sarvam's platform for building, testing, and deploying AI calling agents. It speaks **11 Indian languages plus English** (Hindi, Tamil, Telugu, Bengali, Marathi, Gujarati, Kannada, Malayalam, Punjabi, Odia, Assamese), and every model in the loop is self-hosted by Sarvam: **Saaras v4** for speech recognition, **`sarvam-105b-conversations`** for dialogue, and **Bulbul** for speech synthesis. Telephony is generally available. In Saarthi, Samvaad orchestrates two distinct call flows:
- **Proactive Cook Check-In Calls:** Calls the cook in their native language, listens to what is running low, invokes the **Household Inventory Ledger tool live mid-call** to detect recently bought items, and informs the cook right away before finalizing the refill list.
- **Flatmate Confirmation Calls:** Calls the designated flatmate or admin with the finalized comparison, supports **full barge-in** (if the flatmate interrupts mid-sentence, the agent stops immediately and pivots), and runs **live mid-call tool calls** to swap brands, drop items, or adjust the non-perishable fee-avoidance filler on the fly.

### 3. Bulbul v4 Flash (Text-to-Speech / TTS)
Bulbul v4 Flash is Sarvam's latest text-to-speech model: **11 languages** (10 Indian languages + English), **200+ persona voices**, **first audio in under 250 ms**, pace/pitch/loudness controls, and **8 kHz telephony output**. It delivers telephony-grade audio tuned specifically for Indian households:
- **Authentic Local Pronunciation:** Pronounces Indian grocery brands (*Aashirvaad*, *Fortune*, *Amul*, *Tata Sampann*, *Vim*), regional kitchen ingredients, and rupee amounts (*"₹145"*, *"₹435"*) cleanly without awkward English-TTS artifacts, with pronunciation dictionaries (`dict_id`) available for brand and domain terms.
- **Code-Switching Fluency:** Moves seamlessly between English and Hindi/regional phrases within the same sentence, matching how Indian flatmates and cooks actually speak on the phone.

### 4. Sarvam-105B (LLM Reasoning)
Sarvam-105B is Sarvam's flagship mixture-of-experts chat model (**105B+ parameters**, **128K-token context**), served over an OpenAI-compatible chat-completions API. The **`sarvam-105b-conversations`** variant (**32K-token context**) is post-trained for real-time dialogue and voice agents. (Sarvam-M, the earlier 24B model, has been deprecated.) It powers all structured reasoning behind the scenes:
- Understanding multilingual Telegram group messages and voice transcripts from any flatmate at any point.
- Checking requested items against the **Household Inventory Ledger** to catch recently bought stock and prevent duplicates.
- Scaling pack quantities to the number of onboarded flatmates.
- Normalizing per-unit prices, coupons, and handling/delivery fees across **Zepto MCP** and **Swiggy Instamart MCP** results.
- Selecting the optimal **non-perishable staple filler** when extra delivery or handling fees apply.
- Compressing complex cart comparisons into 2–3 crisp spoken sentences of pure signal.

### 5. Indus Cowork
Indus Cowork is Sarvam's agentic workspace: agents that plan a task, work through it with connected apps, skills, knowledge bases, and scheduled runs, and return the result for approval. In Saarthi it bridges the last mile between *deciding* and *doing*:
- Runs **scheduled cook check-in workflows** (triggering outbound Samvaad calls at the flat's preferred kitchen check-in time).
- Executes confirmed quick-commerce cart placements after flatmate approval.
- Maintains a structured audit trail of every inventory check and order placed on the flat's behalf.

---

## Voice UX & Conversational Design Principles

Saarthi uses two tailored conversational styles — both designed **never** to sound like a robotic IVR menu.

### On Cook Calls (Warm, Native & Helpful)
- **Native Language First:** Greets and speaks naturally in the cook's regional language with polite, respectful phrasing (*"Namaste Didi / Bhaiya"*).
- **Helpful Duplicate Reminders:** When an item was recently purchased, frames it helpfully (*"2 L mustard oil arrived 3 days ago — could it be in the top shelf, or do you need refined oil instead?"*) rather than rejecting the request curtly.
- **Quick Clarification:** Confirms ambiguous items (*"red or yellow dal?"*) on the spot so flatmates never get interrupted with unclear requests.

### On Flatmate Confirmation Calls (Crisp, Interruptible & Signal-First)

| Principle | What Saarthi Does | What Saarthi Never Does |
| :--- | :--- | :--- |
| **Limited Words** | Opens with what's needed, the winning platform, rupee savings, and any fee-avoiding filler in under 25 words. | Never reads out a 10-item grocery list or raw SKU catalogs unprompted. |
| **Talk Like a Person** | Warm, crisp, conversational English or Hinglish matching the flatmate's language. | Never uses robotic menus (*"Press 1 to confirm, press 2 to cancel"*). |
| **Lead With the Savings** | *"Caught duplicate oil, Instamart is ₹60 cheaper, and adding ₹65 dishwash gel waives the ₹35 fee."* | Never hides handling fees or buries the filler item in fine print. |
| **Respect Interruptions** | Stops immediately on barge-in and updates the cart live mid-call. | Never forces the user to wait for a monologue to finish. |
| **Graceful Fallback** | If a call goes unanswered after 4 rings, posts a 3-line Telegram card with quick-reply confirmation. | Never spam-calls repeatedly or places orders without explicit approval. |
