# Sarvam AI Stack & Voice UX Specification

Saarthi runs exclusively on the **Sarvam AI** ecosystem. Rather than bolting generic English-first models onto Indian daily life, every speech, reasoning, voice-calling, and workflow-execution step is powered natively by Sarvam.

---

## End-to-End Sarvam Stack Mapping

```mermaid
flowchart LR
    subgraph Input["Multilingual Audio & Text Input"]
        VN["Helper WhatsApp Voice Notes"]
        CallIn["Live Owner Call Audio (8 kHz)"]
        Chat["WhatsApp Messages"]
    end

    subgraph SarvamStack["Sarvam AI Platform"]
        Saaras["Saaras v4 (ASR)"]
        Reason["Sarvam-105B (LLM)"]
        Samvaad["Sarvam Voice Agents (Samvaad)"]
        Bulbul["Bulbul v4 Flash (TTS)"]
        Cowork["Indus Cowork"]
    end

    subgraph Outputs["Real-World Outcomes"]
        CallOut["Natural Confirmation Call"]
        Booking["Cab / Auto / Metro Booking"]
        Order["Zepto / Swiggy Instamart Order"]
    end

    VN --> Saaras
    CallIn --> Saaras
    Chat --> Reason
    Saaras --> Reason
    Reason <--> Samvaad
    Samvaad --> Bulbul
    Bulbul --> CallOut
    Samvaad --> Cowork
    Reason --> Cowork
    Cowork --> Booking
    Cowork --> Order
```

---

## Component Deep Dive

### 1. Saaras v4 (Speech-to-Text / ASR)
Saaras v4 is Sarvam's speech-recognition model: 22 Indian languages plus English, automatic language detection, and five output modes (`transcribe`, `translate`, `verbatim`, `translit`, `codemix`). In Saarthi it serves two critical roles:
- **Asynchronous Helper Voice Memos:** Transcribes WhatsApp voice notes across 22 Indian languages plus English, including code-mixed speech (Hinglish, Tanglish, Marathi-Hindi, etc.), handling kitchen noise, colloquial ingredient names (*"dhaniya"*, *"jeera"*, *"chakki atta"*), and spoken quantities accurately. Keyterm prompting (up to 50 names, brands or terms per request) keeps recognition biased toward the household's recurring grocery vocabulary.
- **Real-Time Telephony ASR:** Captures Owner responses over 8 kHz phone lines through Saaras v4's realtime streaming API, with automatic language detection and entity/number normalization so phrases like *"auto kitne ka pad raha hai?"* or *"150 ke neeche rakho"* are parsed reliably.

### 2. Sarvam Voice Agents (Samvaad)
Samvaad is Sarvam's platform for building, testing and deploying AI calling agents. It speaks 11 Indian languages plus English (Hindi, Tamil, Telugu, Bengali, Marathi, Gujarati, Kannada, Malayalam, Punjabi, Odia, Assamese), and every model in the loop is self-hosted by Sarvam: Saaras v4 for speech recognition, `sarvam-105b-conversations` for dialogue, and Bulbul for speech synthesis. Telephony is generally available; voice agents on WhatsApp are offered to enterprise customers on request. In Saarthi, Samvaad orchestrates outbound confirmation calls for both commutes and grocery carts:
- **Low-Latency Cascade Loop:** Voice Activity Detection (VAD) + Saaras v4 ASR + `sarvam-105b-conversations` + Bulbul TTS operate in a tight loop so pauses feel natural, not robotic.
- **Full Barge-In Support:** If the Owner interrupts mid-sentence (*"Wait, check Uber auto instead"*), the agent stops speaking immediately and pivots to the user's request.
- **Live Mid-Call Tool Calling:** While on the phone, the agent can invoke live pricing tools — re-querying Uber/auto fares, checking a later Metro window, or swapping a grocery SKU on Swiggy Instamart / Zepto MCP — and speak the updated figure within seconds.

### 3. Bulbul v4 Flash (Text-to-Speech / TTS)
Bulbul v4 Flash is Sarvam's latest text-to-speech model: 11 languages (10 Indian languages + English), 200+ persona voices, first audio in under 250 ms, pace/pitch/loudness controls, and 8 kHz telephony output. It delivers telephony-grade audio tuned specifically for Indian speech:
- **Authentic Local Pronunciation:** Pronounces Indian brand names (*Aashirvaad*, *Fortune*, *Amul*), neighborhood and Metro station names, and rupee amounts (*"₹145"*, *"₹1,085"*) cleanly without awkward English-TTS artifacts, with pronunciation dictionaries (`dict_id`) available for brand and domain terms.
- **Code-Switching Fluency:** Moves seamlessly between English and Hindi/regional phrases within the same sentence, matching how urban Indians actually talk on the phone.

### 4. Sarvam-105B (LLM Reasoning)
Sarvam-105B is Sarvam's flagship mixture-of-experts chat model (105B+ parameters, 128K-token context), served over an OpenAI-compatible chat-completions API. The `sarvam-105b-conversations` variant (32K-token context) is post-trained for real-time dialogue and voice agents. (Sarvam-M, the earlier 24B model, has been deprecated.) It powers all structured decision-making behind the scenes:
- Parsing unstructured helper voice notes into canonical grocery items with household-size quantity estimates.
- Scoring multi-modal commute routes against Google Calendar deadlines and personal spend ceilings.
- Normalizing unit prices, pack sizes, and coupon rules across Zepto and Swiggy Instamart MCP results.
- Compressing complex comparisons into 2–3 spoken sentences of pure signal.

### 5. Indus Cowork
Indus Cowork is Sarvam's agentic workspace: agents that plan a task, work through it with connected apps, skills, knowledge bases and scheduled runs, and return the result for approval. In Saarthi it bridges the last mile between *deciding* and *doing*:
- Executes confirmed app-based ride bookings (cab/auto) and Metro ticket purchases after a commute call.
- Executes confirmed grocery cart placements after an inventory confirmation call.
- Maintains a structured audit trail of every action executed on the user's behalf.

---

## Voice UX & Conversational Design Principles

Saarthi's voice agent is deliberately engineered **not** to sound like an IVR or a customer-support bot.

| Principle | What Saarthi Does | What Saarthi Never Does |
| :--- | :--- | :--- |
| **Limited Words** | Opens with the recommendation, cost, and savings in under 25 words. | Never reads out a 10-item grocery list or 5 transport routes unprompted. |
| **Talk Like a Person** | Warm, crisp, conversational Indian English / Hinglish cadence. | Never uses robotic scripts (*"Press 1 to confirm, press 2 to cancel"*). |
| **Lead With the Delta** | *"Metro + auto saves ₹180 and gets you in early"* or *"Instamart is ₹145 cheaper"*. | Never buries the savings behind verbose disclaimers. |
| **Respect Interruptions** | Stops immediately on barge-in and answers the exact follow-up. | Never forces the user to wait until a monologue finishes. |
| **Graceful Fallback** | If the call goes unanswered after 4 rings, sends a 3-line WhatsApp summary with quick-reply confirmation. | Never spam-calls repeatedly or books without explicit approval. |
