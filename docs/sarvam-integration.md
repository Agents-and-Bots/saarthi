# Sarvam AI Integration & Voice Notes

Saarthi uses **Sarvam AI** to understand and speak Indian languages. Flatmates and the cook can type or send voice notes in the language they normally use, including mixed speech such as Hinglish.

All voice messages are **Telegram voice notes**. Saarthi does not make or receive phone calls.

---

## Which Product Does What

```mermaid
flowchart LR
    Voice["Voice note from the cook or a flatmate"] --> Saaras["Saaras v4 - speech to text"]
    Text["Text message"] --> LLM["Sarvam-105B - the agent's brain"]
    Saaras --> LLM
    LLM <--> Tools["Agent tools"]
    Tools --> Rules["Saarthi's fixed rules"]
    Rules --> Reply["Text reply"]
    Rules --> Bulbul["Bulbul v4 Flash - text to speech"]
    Bulbul --> Note["Voice note to the cook"]
```

| Product | Env variable | Used for |
| :--- | :--- | :--- |
| **Saaras v4** | `SARVAM_ASR_MODEL=saaras:v4` | Turning Telegram voice notes into text |
| **Sarvam-105B** | `SARVAM_LLM_MODEL=sarvam-105b` | The agent's brain: understanding messages and choosing the next step |
| **Bulbul v4 Flash** | `SARVAM_TTS_MODEL=bulbul:v4-flash` | Turning replies to the cook into Telegram voice notes |

---

## 1. Saaras v4: Speech to Text

Saaras v4 supports **22 Indian languages plus English** and detects the language automatically. It has five output modes: `transcribe`, `translate`, `verbatim`, `translit` and `codemix`.

Saarthi uses it for voice notes from the cook and the flatmates.

- **Kitchen words:** it needs to recognise everyday names such as *"dhaniya"*, *"jeera"* and *"chakki atta"*, and spoken amounts such as *"2 kilo"*.
- **Helpful word list:** Saarthi can send up to 50 names or brands with each request. This helps Saaras recognise the flat's usual items and the flatmates' names.
- **Unclear audio:** if the text does not make sense, Saarthi asks the person to repeat it. It does not guess.

---

## 2. Sarvam-105B: The Agent's Brain

Sarvam-105B is Sarvam's main language model. It is the **brain** of Saarthi's agent: it reads a message, chooses a tool, looks at the result and decides what to do next. This is called **tool calling**. LangGraph runs these steps, and Sarvam's official `langchain-sarvam` package connects the two.

For *"Add 2 bread, and shampoo for Charu"*, the agent makes this tool call:

```text
add_items(items=[
  {name="bread",   request_words="Add 2 bread", quantity=2, unit="pack", amount_words="2", ownership="not_said"},
  {name="shampoo", request_words="shampoo for Charu", ownership="personal", owner="Charu", owner_words="for Charu"}
])
```

The bread is marked `not_said`, so code makes sure Saarthi asks whether it is common or personal. The words "for Charu" are really in the message, so the shampoo is Charu's.

| The agent does | Normal code does |
| :--- | :--- |
| Understands the message and chooses a tool | Checks that the tool may be used now |
| Notes who an item is for, **if the message says so** | Asks when the message does not say so |
| Understands answers such as "found it" or "still needed" | Checks who is allowed to do each action |
| Writes short, polite replies in the person's language | Splits costs and places orders |
| Answers questions when Saarthi is tagged, also next to a request | Gives it the facts, and checks the amounts in the answer |

**The agent never decides who pays, calculates a split or places an order.** It has no tools for these actions. See [Agent Design](architecture.md#agent-design).

- **Follow-ups:** with each message, Sarvam also gets the last few messages of the same chat, so it understands *"make it 2"*. Only the newest message can cause an action. See [How the agent remembers](architecture.md#how-the-agent-remembers).
- **Amounts:** if a message gives no amount, code chooses the pack size for the flat. The agent must not guess.
- **Speed:** Sarvam-105B can "think" before it answers. In our trials, this took up to 18 seconds and sometimes cut off the answer. We turn it off, and an answer now takes about half a second.
- **CoT & prompt-reflection guard:** Even with thinking turned off, Sarvam-105B can occasionally leak `<think>`/`<thought>` tags, internal tool/schema names (`add_items`, `remove_item`, `mark_item`, `answer_recent_check`, `amount_words`, `owner_words`, `do_not_buy`, `not_said`), or meta-reasoning monologue. `saarthi.agent.guards` strips thinking blocks and rejects leaked reasoning across `reply`, `write_answer`, and `put_in_words` so internal thoughts never reach chat.
- **Cut-off answers:** if an answer is incomplete, Saarthi treats it as an error and says so. In normal group chat it says this only once, until it can read a message again. Otherwise an error would follow every message there. The cook, and anyone who tags Saarthi, always hear it.
- **If Sarvam does not answer:** Saarthi says so in the group and asks the person to try again. Nothing is ordered.

---

## 3. Bulbul v4 Flash: Voice Notes to the Cook

Bulbul v4 Flash supports **11 languages**: 10 Indian languages and English. Saarthi uses it to send the cook a voice note along with the text, because some people prefer listening to reading.

- **Pronunciation:** a pronunciation list (`dict_id`) can help with brand and food names.
- **Telegram format:** the audio may need to be converted before Telegram shows it as a voice note.
- **Other languages:** Saaras understands more languages than Bulbul can speak. If the cook's language is not supported by Bulbul, Saarthi replies with text only.

---

## How Saarthi Talks

### With the cook

| Do | Don't |
| :--- | :--- |
| Use the cook's language and polite words, such as *"Didi"* or *"Bhaiya"*, as the cook prefers | Use a formal or robotic tone |
| Ask kindly: *"Oil came 3 days ago. Could you please check the top shelf?"* | Refuse the request or suggest the cook made a mistake |
| Ask one short question at a time | Send a long list of questions |
| Accept the cook's answer after they have checked | Ask about the same item again and again |

### With flatmates

| Do | Don't |
| :--- | :--- |
| Show the total, the savings and what is personal | List every product from both shops |
| Explain an extra item clearly: *"₹65 dishwash gel removes the ₹35 fee"* | Hide a fee or an added item |
| Ask about all unclear items in one message | Send one message per item |
| Tag the buyer once and keep **Change buyer** on the cart | Send repeated reminders, or order without a yes |

---

## Products Not Used

- **Samvaad (voice agents):** made for outbound phone calls, which Saarthi does not use; all voice UX runs via Telegram voice notes (Saaras v4 ASR + Bulbul v4 Flash TTS).
- **Indus Cowork:** Saarthi places orders directly through the shop connections and runs its own weekly timer, so it does not need another service for this.
