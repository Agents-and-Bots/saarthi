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
        Saaras["Saaras (ASR)"]
        Reason["Sarvam LLM Reasoning"]
        Samvaad["Sarvam Voice Agents (Samvaad)"]
        Bulbul["Bulbul (TTS)"]
        Cowork["Sarvam Cowork"]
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

### 1. Saaras (Speech-to-Text / ASR)
Saaras serves two critical roles in Saarthi:
- **Asynchronous Helper Voice Memos:** Transcribes WhatsApp voice notes across 22 Indian languages and code-switched dialects (Hinglish, Tanglish, Marathi-Hindi, etc.), handling kitchen noise, colloquial ingredient names (*"dhaniya"*, *"jeera"*, *"chakki atta"*), and spoken quantities accurately.
- **Real-Time Telephony ASR:** Captures Owner responses over 8 kHz phone lines with automatic language detection and entity/number normalization so phrases like *"auto kitne ka pad raha hai?"* or *"150 ke neeche rakho"* are parsed reliably.

### 2. Sarvam Voice Agents (Samvaad)
Samvaad orchestrates outbound confirmation calls for both commutes and grocery carts:
- **Low-Latency Cascade Loop:** Voice Activity Detection (VAD) + Saaras ASR + Sarvam conversational reasoning + Bulbul TTS operate in a tight loop so pauses feel natural, not robotic.
- **Full Barge-In Support:** If the Owner interrupts mid-sentence (*"Wait, check Uber auto instead"*), the agent stops speaking immediately and pivots to the user's request.
- **Live Mid-Call Tool Calling:** While on the phone, the agent can invoke live pricing tools — re-querying Uber/auto fares, checking a later Metro window, or swapping a grocery SKU on Swiggy Instamart / Zepto MCP — and speak the updated figure within seconds.

### 3. Bulbul (Text-to-Speech / TTS)
Bulbul delivers telephony-grade audio tuned specifically for Indian speech:
- **Authentic Local Pronunciation:** Pronounces Indian brand names (*Aashirvaad*, *Fortune*, *Amul*), neighborhood and Metro station names, and rupee amounts (*"₹145"*, *"₹1,085"*) cleanly without awkward English-TTS artifacts.
- **Code-Switching Fluency:** Moves seamlessly between English and Hindi/regional phrases within the same sentence, matching how urban Indians actually talk on the phone.

### 4. Sarvam LLM Reasoning
Powers all structured decision-making behind the scenes:
- Parsing unstructured helper voice notes into canonical grocery items with household-size quantity estimates.
- Scoring multi-modal commute routes against Google Calendar deadlines and personal spend ceilings.
- Normalizing unit prices, pack sizes, and coupon rules across Zepto and Swiggy Instamart MCP results.
- Compressing complex comparisons into 2–3 spoken sentences of pure signal.

### 5. Sarvam Cowork
Bridges the last mile between *deciding* and *doing*:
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
