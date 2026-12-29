# System Architecture

Saarthi is a Telegram bot for shared flats. The cook and the flatmates ask for groceries by text or voice note. Saarthi checks what was bought recently, compares **Zepto** and **Swiggy Instamart**, gets approval in the flat group, places the order from one flatmate's account, and records who owes what.

**Everything happens in Telegram chat. There are no phone calls.**

This document describes the implemented architecture. The money rules are explained with examples in [Splits, Weekly Buyer & Settlement](splits-and-settlement.md).

> **Practice shop:** for development and tests, Saarthi has a practice shop with sample products, fees and payments. It never contacts a real shop. The cart always says when the practice shop is used.
>
> **Landing page:** the static landing page lives in [`web/`](../web/index.html) and is deployed at [saarthi-five-beta.vercel.app](https://saarthi-five-beta.vercel.app).

> **Dual-shop MCP with graceful fallback:** When `SHOP=zepto` and `SWIGGY_MCP_ENABLED=true`, Saarthi queries **Swiggy Instamart MCP** (`https://mcp.swiggy.com/im`) concurrently alongside **Zepto MCP**. If Swiggy fails or times out (including post-auth HTTP 403), Saarthi informs the group in one concise line (*"Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."*) and completes the cart cleanly via Zepto MCP. Real orders at Zepto are [switched off by default](#ordering-from-zepto).

---

## Two Places to Chat

| Place | Who is there | What happens there |
| :--- | :--- | :--- |
| **The flat's group** | All flatmates and Saarthi | Requests from flatmates, carts, payment links, splits and settlements |
| **The cook's private chat** | Only the cook and Saarthi | The cook's requests, and Saarthi's questions to the cook |

**The cook is never part of the group.** Flatmates do not need a private chat.

- Saarthi saves the group's Telegram ID with the flat. Every message from that group belongs to that flat.
- Saarthi saves the cook's Telegram ID with the flat. Every private message from the cook belongs to that flat.
- Telegram tells Saarthi who sent each message and who tapped each button. This is how Saarthi knows the cook, each flatmate and this week's buyer.
- **The cook does not see money or the address:** no prices, payment links, splits, balances or savings.
- When the cook asks for something, Saarthi says in the group what the cook asked for, and posts the cart there.
- A private message from anyone who is not a cook gets a fixed text. It is not sent to Sarvam.

### How Saarthi knows the cook

Saarthi recognises the cook by their **Telegram user ID**. This is a number that Telegram gives to every account.

| Possible identity | Why it is, or is not, used |
| :--- | :--- |
| **Telegram user ID** | **Used.** It never changes, nobody can choose or copy it, and Telegram sends it with every message. |
| Username (`@name`) | Not used. Many people have none, and it can be changed or taken over by someone else. |
| Phone number | Not used. Telegram does not show it to a bot, and a bot cannot find a person by phone number. |

Nobody has to find or type this number. **A one-time invite link** brings it to Saarthi:

1. A flatmate sends `/cook` in the group. Saarthi posts a link that opens its private chat.
2. The flatmate forwards the link to the cook.
3. The cook opens it and taps **Start**. Telegram now tells Saarthi the cook's user ID. This tap is also needed because a bot can never write to a person first.
4. Saarthi says in the group who opened the link, and the flatmates confirm. Only then is this person the cook.

The link works once and for 24 hours. A new link replaces an unused one. A flatmate of this flat cannot be its cook.

### Adding and changing the cook

| Situation | Who can send `/cook` | Who must confirm the person |
| :--- | :--- | :--- |
| The flat has no cook yet | Admin | Admin |
| **The flat already has a cook** | Any flatmate | **Every flatmate** |

- The question in the group names the old and the new cook and shows who has not answered yet. It has the buttons `[Approve]` and `[No]`.
- One **No** stops the change. The old cook stays.
- **The old cook keeps working until the last flatmate has approved.** There is no time limit.
- Only people who are active flatmates at that moment count. If someone joins, their approval is needed too. If someone leaves, it is not needed any more.
- After the change, Saarthi tells the group and both cooks. The old cook's messages are not read any more. Items they already asked for stay on the list. An item with an open question to the old cook is left out, and the group is told.
- A flat has one cook at a time, and a person can be the cook of only one flat.

---

## System Overview

```mermaid
flowchart TD
    People["Flatmates and this week's buyer"] <--> Telegram["Telegram group of the flat"]
    Cook["Cook"] <--> Private["Private Telegram chat with Saarthi"]
    Private -->|"voice notes"| Saaras
    Private -->|"text"| Agent
    Telegram -->|"voice notes"| Saaras["Saaras v4 - speech to text"]
    Telegram -->|"text"| Agent
    Saaras --> Agent

    subgraph Graph["Saarthi (LangGraph)"]
        Agent["Agent - Sarvam-105B is the brain"] --> Tools["Agent tools - check, search, add, ask, reply"]
        Tools --> Rules["Fixed rules in code - permissions, cart, order, split"]
        Clock["Timer - weekly buyer and Sunday settling"] --> Rules
    end

    Rules -->|"replies"| Telegram
    Rules -->|"replies to the cook"| Bulbul["Bulbul v4 Flash - voice note"]
    Bulbul --> Private
    Rules <--> DB[("Database")]
    Rules <-->|"current buyer's account"| Shops["Zepto MCP + Swiggy Instamart MCP (graceful fallback)"]
```

*MCP (Model Context Protocol) is a standard way for a program to use another service's tools, such as "search products" or "place order".*

### What each part does

| Part | Job |
| :--- | :--- |
| **Telegram bot** | Receives text, voice notes and button taps. Knows which flat and which person each message belongs to. |
| **Saaras v4** | Turns voice notes into text. |
| **Agent (Sarvam-105B)** | Understands each message and chooses the next tool. |
| **LangGraph** | Runs the agent's steps in the right order for each message. |
| **Fixed rules** | Decide what happens next, who is allowed to do it, and how money is divided. |
| **Bulbul v4 Flash** | Turns Saarthi's replies to the cook into voice notes. |
| **Shop connections** | Search products, read prices and fees, build the cart, place the order and check its payment. |
| **Timer** | Changes the buyer each week, sends reminders and starts the Sunday settlement. |
| **Database** | Stores members, stock, carts, orders, splits and settlements. |

---

## Agent Design

Saarthi is an **AI agent**: Sarvam-105B is its brain, and [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) runs its steps. LangGraph is a Python library that describes an agent as a set of steps and the rules for moving between them.

```mermaid
flowchart TD
    Msg["Message or voice note"] --> Brain["Brain - Sarvam-105B chooses the next tool"]
    Brain -->|"uses a tool"| Tools["Agent tools"]
    Tools -->|"result"| Brain
    Brain -->|"not about groceries"| Tagged{"Was Saarthi tagged?"}
    Tagged -->|"No"| Stop["Stay silent"]
    Tagged -->|"Yes"| Answer["Answer the question"]
    Brain -->|"request is complete"| Check{"Code check - is every item checked and marked?"}
    Check -->|"No"| Ask["Ask in the group and wait"]
    Ask --> Brain
    Check -->|"Yes"| Cart["Code builds and posts the cart"]
    Cart --> Wait["Wait for the group"]
    Wait -->|"new item"| Brain
    Wait -->|"buyer changed"| Cart
    Wait -->|"current buyer taps Place order"| Order["Code places the order"]
    Order --> Split["Code saves the split"]
```

### What the agent can and cannot do

| The agent decides | Only code can do |
| :--- | :--- |
| Whether a message is about groceries | Place an order or start a payment |
| Which items and amounts were requested | Check who tapped a button and what they may do |
| Which tool to use next | Mark an order as paid, and choose how it is paid (never cash on delivery) |
| How to ask a question or reply politely | Calculate fees, splits and settlements |

| Agent tool | What it does | Check made by code |
| :--- | :--- | :--- |
| `add_items` | Adds all items from the message, with amounts and who they are for | Compares every item with recent orders |
| `answer_recent_check` | Saves "found it" or "still needed" | Only the person who was asked can answer |
| `mark_item` | Changes who an item is for | Only flatmates can do this, not the cook |
| `remove_item` | Takes an item off the open list | A flatmate can remove any item. The cook can remove only what they asked for. |
| `reply` | Asks a short question when it is unclear which item is meant | Sends only to the chat where the request was written, and never an amount of money that the sender did not say |
| `answer_question` | Asks for an answer to a question, which is [written afterwards from facts](#answering-when-tagged) | Only offered when someone tags Saarthi, replies to it, or writes in the cook's private chat |
| `ignore` | Does nothing, because the message is normal chat | – |

**The agent only gets the tools that make sense now.** For example, if no question about a recent order is open, it does not get `answer_recent_check`. For every message it must choose a tool, so a request cannot be lost silently.

**Nothing changes unless the newest message asks for it.** For every item that the agent adds, removes, marks or answers for, it must copy the exact words of the newest message that ask for it. A short answer such as "yes" or "the common one" is enough. If the words are missing or not in the message, code sends the call back once. After that nothing is changed for the item, and Saarthi asks the sender to write it again. Item names are often translated ("doodh" becomes milk), so code checks the words and not the name.

If the agent takes a call back after a correction, nothing from that call counts. If it only forgets some items, Saarthi says that something may be missing.

**The agent must also quote amounts and owners.** When it gives an amount or says who an item is for, it must copy the exact words that say so. Code checks two things:

1. The words are really in the message.
2. Nothing in the quoted words disagrees with the agent.

| The agent says the item is for | Code accepts it, unless |
| :--- | :--- |
| The person who wrote the message | the quoted words name another flatmate |
| Everyone | the quoted words name a flatmate |
| Another flatmate | that flatmate's name is **not** in the quoted words, or a second flatmate is named too |

A word such as "not" next to the quoted words also stops the answer. If another flatmate would pay, code looks for it up to three words before and after the quote, so "not for Charu" never becomes Charu's item.

The agent must name the owner itself. Code never finds one on its own, and a name inside the item's own name does not count: "rose water for me" is never for a flatmate called Rose.

If a check fails, the amount stays empty, or Saarthi asks who the item is for. Code cannot compare a name written in two different scripts, such as "Charu" and "चारू", so Saarthi asks in that case too.

**There is no list of allowed phrases.** People can say "for everyone" in endless ways, and a list would reject many correct answers. The agent can still be wrong, so people check it twice: the cart shows who each item is for, and a flatmate approves the split.

**Removing is not adding.** "Remove the milk" and "we don't need milk any more" take milk off the list. The agent must never add an item that the person does not want. If the item is not on the list, Saarthi only says so.

**Code searches the shop, not the agent.** When the list is ready, code searches for every item. Sarvam only marks which results really match, and code then chooses the product, the number of packs and the price.

**Code decides when to ask a question**, so the agent cannot forget one. Sarvam only writes the words of the question, in the person's language.

**The agent has no tool for placing orders, paying, changing splits or changing the buyer.** Even if a message tricks the agent, it cannot spend money.

**Chain-of-thought and prompt-reflection guard.** Every user-facing text returned by Sarvam-105B (`reply`, `write_answer` and `put_in_words`) passes through `saarthi.agent.guards`: `<think>`/`<thought>` blocks are stripped, and any text containing internal tool/schema names (`add_items`, `remove_item`, `mark_item`, `answer_recent_check`, `amount_words`, `owner_words`, `do_not_buy`, `not_said`) or meta-reasoning monologue is rejected instead of sent to the chat.

### Answering when tagged

Normal chat in the group gets no answer. But when someone **tags Saarthi** (`@` and the bot's name) or **replies to one of its messages**, Saarthi always answers.

1. The message goes through the normal steps first. *"@Saarthi add milk"* is a normal request.
2. If the message also asks something, or contains no request and no answer to an open question, Sarvam gets it again, this time with **facts about the flat**, and writes one short answer in the language of the question. So *"add milk, and who is the buyer?"* does both.

| Question about | Where the answer comes from |
| :--- | :--- |
| The flat: the buyer, the next turns, the chosen address, the list, stock, orders, waiting splits, who owes what, commands | Only from the facts that code reads from the database |
| Anything else, such as a recipe | What Sarvam knows |

- **In the cook's private chat, no tag is needed.** Every message there is meant for Saarthi, so it always answers. The facts for the cook contain no money and no address.
- **It can only answer.** In this step the agent has no tools, so it cannot order, pay, approve, or change anything. If someone asks for that, it says which button or command to use. Code tells it what was just done for this message, and it never says that anything else was done.
- **Money comes from code.** Every amount written with ₹ or a word for rupees must be in the facts or in the question. Otherwise Saarthi sends the facts themselves, as plain text. Code cannot check a number without a currency, or a right amount next to the wrong name.
- **No guessing about the flat.** If the facts do not contain the answer, Saarthi says that it does not know.
- **The address** is only the short name that was chosen, such as "Home". The full address is never shown in the group or sent to Sarvam.
- People who have not joined get a fixed text that asks them to tap **Join**. Their question is not sent to Sarvam. Someone who writes as an anonymous group admin gets a fixed text too, because Telegram hides who they are.
- A tag in the text under a voice note counts as well.

### How the agent remembers

- After every message, the items, the open questions and the answers are saved in Saarthi's own database. This is the only lasting record.
- For each new message, the agent gets a fresh summary from the database: who lives in the flat, what is on the list, how much, who asked for it, and which questions are open.
- **Recent messages:** the agent also gets the last messages of the same chat, so it understands *"make it 2"*, *"yes"* or *"remove it"*. These are what flatmates or the cook wrote or said, Saarthi's questions and answers, and one short line about each change. Saarthi keeps **up to 12 per chat, for up to 60 minutes, and only in memory**. They are never saved or logged. A restart or `/reset` clears them.
- **Only the newest message can cause an action.** Earlier messages only explain it. If they disagree with the summary from the database, the summary is right. A message that could not be read is not kept, so it never looks as if it was handled.
- **The group and the cook's private chat are kept apart.** Neither sees the messages of the other.
- Saarthi's carts and prices, and all links, are never kept in this memory. Of the address, it only ever knows the short name, such as "Home".
- If someone replies to a message, the agent also gets the text of that message, but only if Saarthi, a flatmate or the cook wrote it. Links in it are hidden.
- Waiting is safe. While Saarthi waits for an answer, nothing is running. If Saarthi restarts, it continues from what is saved.
- If Telegram refuses a message, Saarthi sends it again later. Only the refused question is repeated, not the ones that arrived.
- If Telegram takes a message but answers too late, Saarthi does not send it again, because the group would see it twice. Payment links, sign-in links, news about an order that needs action, and the split are the exceptions: for them, twice is better than never.
- A message is saved completely or not at all. If something fails halfway, nothing changes.
- Each request has a limit on how many tools it can use, so the agent cannot run forever.
- **`/reset` starts again, for testing.** Any flatmate can send it in the group. Saarthi forgets the recent conversation of the group and of the cook's private chat, closes the open list in any stage and a list whose order nobody has paid, and deletes news that Telegram still refuses. Household data, stock, orders and money do not change. A cart whose order is not clear is not touched, because the shop may have it. The closed list stays in the database as cancelled, so its old buttons can never change a new item. In the cook's private chat, `/reset` only forgets that conversation.
- LangSmith, an online service that can record an agent's messages, stays switched off to protect the flat's privacy.

---

## Order Steps

Every order passes the same checks, whether the cook or a flatmate started it. The agent chooses how to handle a message, but code checks each step, so the agent cannot skip one.

1. **Read the request.** Turn text or a voice note into a list of items.
2. **Recent-order check.** If an item was bought recently, ask the person to look again. Keep it only if they confirm it is needed.
3. **Common or personal check.** Every item must be marked common or personal. If this is unclear, Saarthi asks.
4. **Compare prices.** Get real totals from both shops, using the current buyer's accounts.
5. **Open the cart in the group.** Ask whether anyone wants to add something, and say what the buyer can tap. Added items go through steps 2 to 4. If nothing can be ordered yet, the cart says why and what helps.
6. **Final yes.** Only the current buyer can place the order.
7. **Check the price again.** If the total or an item changed, show the new cart and ask again.
8. **Place the order and pay.** This happens in the buyer's shop account.
9. **Show the split.** After the shop confirms the order, code calculates the split and posts it in the group.
10. **Approve the split.** Any flatmate checks it and taps **Approve**. Only then is it saved, and only then does anyone owe money.

While a split waits for approval, the next order cannot be placed. The group can still add items to the open cart.

### Order stages

```mermaid
stateDiagram-v2
    [*] --> Collecting
    Collecting --> Comparing: every item is checked and marked
    Collecting --> Cancelled: nothing is needed
    Comparing --> Open: cart posted in the group
    Open --> Collecting: someone adds an item
    Open --> Comparing: the buyer changes
    Open --> Rechecking: the buyer says yes
    Open --> Cancelled: the buyer cancels, or confirms while ordering is switched off
    Rechecking --> Open: price or stock changed
    Rechecking --> PaymentPending: price is the same
    PaymentPending --> Placed: the shop confirms the order
    PaymentPending --> PaymentFailed: payment failed or timed out
    PaymentPending --> Cancelled: /reset, while nobody has paid
    PaymentPending --> NeedsChecking: no clear answer from the shop
    NeedsChecking --> Placed: order found at the shop
    NeedsChecking --> PaymentFailed: no order found
    PaymentFailed --> Open: try again
    PaymentFailed --> Cancelled: stop
    Placed --> Delivered
    Placed --> Cancelled: cancelled by the shop
    Delivered --> [*]
    Cancelled --> [*]
```

- A cart closes 24 hours after it was opened if nobody places the order.
- `/reset` closes the open list in every stage before the order: Collecting, Comparing, Open or Rechecking. After a failed payment, it closes the list like **Stop**. It does not contact the shop.
- `/reset` also closes a list whose order waits for the payment, if the shop has confirmed that it created the order. Only the list is cancelled: the order does not change, and Saarthi still watches it. Its items no longer count as being ordered. If somebody pays the old link anyway, the order becomes Placed, with its split and stock. An order that is not clear is not touched.
- A button tap in Telegram never marks an order as paid. Only the shop's own answer does.
- If the shop's answer is unclear, Saarthi looks for the order at the shop before doing anything else. It never repeats an order automatically.
- Tapping **Place order** twice still creates only one order.
- A payment has 15 minutes. If it arrives later, Saarthi still notices it and warns the group if something was paid twice.
- Items that were not ordered move to a new list, and the group is told. Nothing disappears silently.
- If the shop cancels a placed order, the split is reversed with new entries. A split that was not approved yet is dropped.

### Ordering from Zepto

- **Only for the buyer's own tap.** Code creates an order in one place, after the buyer has tapped **Place order**. The AI cannot start it.
- **Switched off by default.** Real orders need the setting `REAL_ORDERS=true`. Without it, Saarthi fills a real cart and shows the real total, but has no **Place order** button. The code that talks to the shop also refuses to order.
- **Confirm order while ordering is switched off.** If the cart has a total, the buyer can tap **Confirm order** instead. This only closes the list: Saarthi tells the group what was confirmed, and that nothing was ordered or paid. It saves no order, stock, split or savings. Items that wait for an answer or were not found move to a new list. This button never orders, also not if ordering is switched on later.
- **Never cash on delivery, at any shop.** The agent's instructions forbid it, and the model has no payment tool. Code only allows the shop tools on a short list, and the one for cash orders is not on it.
- **Only with the online payment link.** Saarthi also never uses Zepto Cash, UPI Reserve Pay or a tip.
- **The real total.** Saarthi puts the items in the cart that Zepto keeps for connected programs, asks for the preview, and empties the cart again. If Zepto gives no clear total or cannot deliver the items together, the cart says so and cannot be ordered.
- **Other items are safe.** If that cart already contains something, Saarthi changes nothing and tells the buyer. Only the buyer can tap **Empty the Zepto cart**.
- **Checked just before the order.** The items, the number of packs, the address and the total in the last preview must be the same as in the group's cart. If not, nothing is ordered.
- **Asked once.** Zepto accepts no reference number from us. If its answer is lost, Saarthi looks in the order history for exactly one order with the same time, total and items. If it is not sure, it asks the buyer to check the Zepto app, and never orders again by itself.
- **The buyer checks the cart before paying.** Zepto gives no link to a filled cart. So the payment message shows everything that was ordered: common, personal and extra items, fees, discount and total. Each product name opens its page at Zepto. The payment link comes last, with the buyer tagged. Nothing is bought until somebody pays.
- **Placed only when paid.** Zepto must say that the payment was successful. A status that Saarthi does not know never counts as paid.

### Swiggy Instamart MCP and Graceful Fallback

- **Concurrent comparison:** When `SHOP=zepto` and `SWIGGY_MCP_ENABLED=true`, `reprice()` queries Swiggy Instamart MCP (`https://mcp.swiggy.com/im`, Streamable HTTP with OAuth 2.1 + PKCE or optional `SWIGGY_MCP_TOKEN`) concurrently alongside Zepto MCP via `asyncio.gather`, bounded by `SWIGGY_TIMEOUT_SECONDS` (default `10.0` seconds).
- **Read-only comparison, Zepto checkout:** Swiggy Instamart MCP is wired for read-only cart comparison (`can_order = False`); only Zepto MCP can order, and only with `REAL_ORDERS=true`.
- **Isolated failure and one-line notice:** Any Swiggy timeout, network error, tool error, or post-auth HTTP 403 is isolated so it never blocks or stalls Zepto. Saarthi emits one concise line under the cart title — `Swiggy Instamart didn't respond, so I've prepared the cart with Zepto.` — and continues with the Zepto cart and checkout.
- **Side-by-side summary when available:** When Swiggy responds with matching products, Saarthi adds a one-line comparison under the cart title showing Swiggy's total and the price difference (or item coverage if partial).

### Later: Ordering from Swiggy Instamart

**Not built yet.** Today Saarthi only compares prices with Swiggy, and no setting lets it order there.

The rules for Zepto above will also be true here: only the buyer's own tap, the real total, other items stay safe, a check just before the order, asked once, and placed only when paid. These points are different:

- **Only UPI, and always named.** If a program names no payment method, Swiggy chooses one itself, which can be cash. So Saarthi always asks for UPI. If UPI is not offered, nothing is ordered.
- **Swiggy's own payment page.** The buyer opens the link from Swiggy, and scans a code or opens a UPI app there.
- **No second try after a warning.** If Swiggy says that an order looks like a copy of an earlier one, Saarthi stops and tells the buyer.
- **One store for each order.** If Swiggy would split the cart between several stores, Saarthi does not order it.
- **Named as Swiggy asks.** Messages with Swiggy's prices or orders say "Powered by Instamart".

### Later: Choosing Between the Two Shops

**Not built yet.** Today the cart always comes from Zepto, and shows one line about Swiggy.

1. Saarthi asks both shops at the same time, with the current buyer's accounts. Each shop gets its own matching products and its own extra item to avoid a fee.
2. The shop that has more of the requested items is chosen. The cart says what the other one does not have.
3. If both have the same items, the lower **amount to pay** is chosen, with all fees and discounts. If it is the same, Zepto is chosen.
4. If the packs are not the same size, the cart says so next to the difference.
5. If a shop does not answer, tells no total or is not connected, Saarthi uses the other one and says that it could not compare.
6. The cart shows the products of the chosen shop, and one line with the total and fees of each shop.
7. **Place order** uses the shop and the total in that message. If the total has changed, or the other shop is now better, the group sees the new cart first and the buyer taps again.

---

## Main Flows

### Flow 1: The cook asks for groceries

```mermaid
sequenceDiagram
    participant Cook as Cook
    participant S as Saarthi
    participant DB as Database
    participant Shops as Zepto and Swiggy
    participant Group as Flat group
    participant Buyer as This week's buyer

    Cook->>S: Voice note - mustard oil, atta and tomatoes are finished
    S->>DB: Were any of these bought recently?
    DB-->>S: Mustard oil, 2 L, 3 days ago
    S->>Cook: Text and voice note in the private chat - oil came 3 days ago, please check again
    Cook->>S: Found it. Only atta and tomatoes
    Note over S: Cook requests are common unless the cook names someone
    S->>Shops: Compare both items using the buyer's accounts
    Shops-->>S: Instamart 405, Zepto 465, including fees
    Note over S: Dishwash gel at 65 removes the 35 fee. New total 435
    S->>Group: Cart 435. Does anyone want to add something?
    Group-->>S: No additions
    Buyer->>S: Taps Place order
    S->>Shops: Check price again, then place the order
    Shops-->>S: Payment link
    S->>Group: The ordered cart, then the payment link with the buyer tagged
    Buyer->>Shops: Checks the cart and pays
    Shops-->>S: Order confirmed
    S->>DB: Save order, stock and savings
    S->>Group: Order placed. Is this split right?
    Group->>S: A flatmate taps Approve
    S->>DB: Save each person's share
```

If the cook looks and still needs the item, it stays in the list. The cart then shows: *"Bought 3 days ago, but the cook checked and it is needed."*

### Flow 2: A flatmate orders, and the buyer changes

```mermaid
sequenceDiagram
    participant Dev as Dev (flatmate)
    participant Group as Flat group
    participant S as Saarthi
    participant Aman as Aman (buyer)
    participant Bela as Bela (flatmate)
    participant Shops as Zepto and Swiggy

    Dev->>Group: Add bread, coffee, and shampoo for Charu
    Group->>S: Message
    Note over S: Shampoo is personal for Charu. Bread and coffee are unclear
    S->>Group: Are bread and coffee common or personal?
    Dev->>S: Taps Common
    S->>Shops: Compare using Aman's accounts
    S->>Group: Cart posted. Charu is tagged for the shampoo
    Note over Aman,S: Aman has not seen the message
    Dev->>S: Taps Change buyer and picks Bela
    S->>Shops: Compare again using Bela's accounts
    S->>Group: Updated cart. Bela is now the buyer
    Bela->>S: Taps Place order
    S->>Shops: Place the order in Bela's account
    Shops-->>S: Order confirmed after Bela pays
    S->>Group: Order placed. Is this split right?
    Dev->>S: Taps Approve
```

### Flow 3: Weekend settling

```mermaid
sequenceDiagram
    participant Clock as Timer
    participant S as Saarthi
    participant DB as Database
    participant Group as Flat group
    participant Charu as Charu (owes)
    participant Aman as Aman (is owed)

    Clock->>S: Sunday, 10:00
    S->>DB: Read all unsettled amounts from approved splits
    S->>S: Combine them into a few payments
    S->>Group: Charu pays Aman 275, Dev pays Aman 110, Dev pays Bela 45
    Charu->>Aman: Pays 275 outside Saarthi, for example by UPI
    Charu->>S: Taps I paid
    S->>Aman: Did you receive 275 from Charu?
    Aman->>S: Taps Received
    S->>DB: Add a payment entry
    S->>Group: Charu to Aman - settled
```

---

## Database Design

### People, accounts and the weekly buyer

```mermaid
erDiagram
    HOUSEHOLDS ||--o{ MEMBERS : has
    HOUSEHOLDS ||--o{ COOKS : has
    HOUSEHOLDS ||--o{ COOK_CHANGES : asks
    COOK_CHANGES ||--o{ COOK_APPROVALS : needs
    MEMBERS ||--o{ SHOP_ACCOUNTS : connects
    HOUSEHOLDS ||--o{ BUYER_WEEKS : plans
    BUYER_WEEKS ||--o{ BUYER_CHANGES : records

    HOUSEHOLDS {
        int id PK
        bigint telegram_group_id UK
        string timezone
    }
    MEMBERS {
        int id PK
        bigint telegram_user_id
        string role "admin or flatmate"
        string language
        int buyer_order
        bool is_active
    }
    COOKS {
        int id PK
        bigint telegram_user_id
        string language
        bool is_active "one for each flat"
    }
    COOK_CHANGES {
        int id PK
        string link_hash "the link itself is not saved"
        datetime link_expires_at
        bigint telegram_user_id "empty until the link is opened"
        string status "open, done or stopped"
    }
    COOK_APPROVALS {
        int id PK
        int member_id FK
    }
    SHOP_ACCOUNTS {
        int id PK
        int member_id FK
        string shop "zepto or swiggy_instamart"
        bytes encrypted_login
        datetime login_expires_at
        string flat_address_id
    }
    BUYER_WEEKS {
        int id PK
        date week_start
        int planned_buyer_id FK
        int current_buyer_id FK
    }
    BUYER_CHANGES {
        int id PK
        int from_member_id FK
        int to_member_id FK
        int changed_by_member_id FK
        datetime changed_at
    }
```

### From a request to an order

```mermaid
erDiagram
    HOUSEHOLDS ||--o{ CARTS : opens
    CARTS ||--o{ REQUESTS : collects
    REQUESTS ||--o{ CART_ITEMS : contains
    CARTS ||--o{ ORDERS : "is placed as"
    ORDERS ||--o{ ORDER_ITEMS : contains
    ORDERS ||--o{ ORDER_SHARES : "is split into"

    CARTS {
        int id PK
        int buyer_id FK
        string stage
        int version
    }
    REQUESTS {
        int id PK
        string source "cook or flatmate"
        int requested_by_id "cook or member"
    }
    CART_ITEMS {
        int id PK
        string name
        decimal quantity
        string recent_check "clear, asked, needed or skipped"
        string ownership "unknown, common or personal"
        int owner_member_id FK "only for personal"
        bool is_fee_filler
    }
    ORDERS {
        int id PK
        int buyer_id FK
        string shop
        string shop_order_id UK
        int items_paise
        int fees_paise
        int discount_paise
        int total_paise
        string stage
        int split_version "goes up with every correction"
        int split_approved_by_id FK "empty until approved"
        datetime split_approved_at
    }
    ORDER_ITEMS {
        int id PK
        string name
        string ownership "common or personal"
        int owner_member_id FK "only for personal"
        int price_paise
        int discount_paise
    }
    ORDER_SHARES {
        int id PK
        int member_id FK
        int common_paise
        int personal_paise
        int fees_paise
    }
```

### Money, settlement and stock

```mermaid
erDiagram
    ORDERS ||--o{ LEDGER_ENTRIES : creates
    HOUSEHOLDS ||--o{ SETTLEMENTS : runs
    SETTLEMENTS ||--o{ SETTLEMENT_PAYMENTS : suggests
    SETTLEMENT_PAYMENTS ||--o| LEDGER_ENTRIES : "adds when received"
    HOUSEHOLDS ||--o{ INVENTORY_ITEMS : stores
    HOUSEHOLDS ||--o{ RECURRING_STAPLES : uses
    ORDERS ||--o{ SAVINGS_ENTRIES : creates

    LEDGER_ENTRIES {
        int id PK
        int from_member_id FK "owes"
        int to_member_id FK "is owed"
        int amount_paise
        string kind "order, refund, correction or payment"
        datetime created_at
    }
    SETTLEMENTS {
        int id PK
        date settlement_date
        string status
    }
    SETTLEMENT_PAYMENTS {
        int id PK
        int from_member_id FK
        int to_member_id FK
        int amount_paise
        string status "open, marked_paid, received or replaced"
    }
    SAVINGS_ENTRIES {
        int id PK
        string bucket
        int amount_paise
    }
    INVENTORY_ITEMS {
        int id PK
        string name
        decimal quantity
        int owner_member_id FK "empty for flat stock"
        string status "on_the_way or in_stock"
        datetime last_bought_at
        int expected_days
    }
    RECURRING_STAPLES {
        int id PK
        string name
        string preferred_brand
    }
```

The diagrams show the most important fields, not every field. An empty box means the table is described in another diagram.

### Rules the database must protect

- Money is stored as whole paise, never as decimal numbers. ₹108.75 is stored as `10875`.
- An item with `ownership = unknown` cannot be part of an order.
- A personal item must have an owner. A common item must not have one.
- The shares of an order must add up to exactly the order total.
- An order has shares and money entries only after its split is approved, and only once.
- Money entries are never edited or deleted. A refund or correction is a new entry.
- A flat has only one buyer week for each Monday.
- An order from a shop can be saved only once.

### One language in the database

People write in any language, but **the database stores groceries only in English**. The stock, the lists, the orders and the regular items all follow the same rules:

- **One standard name for each item**, in small English letters and singular: *"doodh"*, *"दूध"* and *"Milk"* are all stored as `milk`. Indian names that shops also use in English stay, such as `atta`, `dal`, `paneer` and `ghee`.
- Sarvam translates the name. **Code checks it** before saving: only English letters, numbers and simple signs are allowed. If the name is not usable, Sarvam is asked once more. After that, Saarthi asks the person to use another word. It never saves the name in another script.
- **One name field.** The database does not keep a second name or a translation.
- **Standard pack sizes in the stock:** a number of packs, and the size of one pack in `g`, `ml` or `piece`. *"1 kg"* and *"1000 gm"* are both `1000 g`. If the shop's text is not clear, the size is one `pack`.
- **Messages are not saved**, only the items from them.
- Fixed values, such as `in_stock`, are always the same English words.

Saarthi still answers each person in their own language. The words are translated when it writes the message. Names of people stay as they are written in Telegram, and product names stay as the shop writes them.

---

## Design Decisions

| Decision | Reason |
| :--- | :--- |
| **Chat only, no phone calls** | It is simpler to build, and every request has a written record. |
| **The cook has a private chat** | The cook does not need the flat's group chat, and the flat's costs stay between the flatmates. |
| **The cook is known by the Telegram user ID** | It never changes and cannot be copied. The invite link brings it, so nobody has to type it. |
| **Every flatmate approves a new cook** | The cook works in everyone's home and can add items that everyone pays for. |
| **The database is only in English** | One name for each item makes it easy to find what was already bought. |
| **An agent with Sarvam as its brain** | People write in many ways and languages. An agent can handle this better than fixed commands. |
| **LangGraph runs the agent** | The steps are written down clearly, and the fixed checks cannot be skipped. |
| **Progress is saved only in our database** | An order may wait hours for a person. One record is simpler and safer than two that could disagree. |
| **Code controls permissions and money** | An AI can misread or invent things. Permissions and money must give the same correct result every time. |
| **The common or personal check is a fixed step** | A wrong guess would make someone pay for another person's item. |
| **Only the current buyer can place the order** | Their account and money are used. |
| **Any flatmate can change the buyer** | A buyer who has not seen the message cannot hand over. Waiting for them would block the order. |
| **A new buyer means a new comparison** | Prices, coupons and memberships can differ between accounts. |
| **Each flatmate connects their own accounts** | Nobody shares a password, and nobody can spend from another person's account. |
| **The split is saved after the shop confirms and a flatmate approves** | Nobody should owe money for an order that failed, or because the agent misunderstood who an item is for. |
| **The next order waits for the last approval** | Otherwise nobody would check, and mistakes would collect until Sunday. |
| **Code looks for contradictions, not for allowed phrases** | A list of phrases can never be complete, and it rejected many correct answers. |
| **Money entries are only added, never changed** | Flatmates can always see how a balance was reached. |
| **Personal items are kept apart from flat stock** | Charu's own milk should not stop the flat from ordering common milk. |
| **Orders go directly through the shop connections** | One less service between the final yes and the order. A simple timer inside Saarthi handles the weekly jobs. |

---

## Security, Privacy & Spending Rules

1. **The cook cannot spend money.** The cook cannot place orders, change the buyer or connect a shop, and does not see prices, splits or the address.
2. **No order without the buyer's yes.** Saarthi checks the Telegram ID of the person who tapped the button, not just the button itself.
3. **Shop logins are protected.** They are encrypted, never written to logs, and used only while their owner is the buyer.
4. **No secrets in the group.** Passwords and one-time codes are typed only on the shop's own page, never in chat.
5. **A login link belongs to one person.** Everyone in the group can see the link, so it expires quickly and works once. The flatmate it was made for must confirm the connected account before Saarthi uses it. For **Phone-Direct Zepto `/connect`**, a flatmate can open the sign-in link on their phone, complete phone + OTP login, copy the final `http://localhost:8787/callback?...` URL from the phone browser address bar, and send it privately to Saarthi (or via `/finishconnect <url>`). On the computer running Saarthi, the callback still completes automatically with 0 clicks.
6. **Saarthi never holds money.** The buyer pays the shop, and flatmates pay each other directly.
7. **Everything about shared money is visible.** Each order's split and each settlement is posted in the group, with the name of the flatmate who approved or corrected a split.
8. **Messages go to Sarvam AI.** Saarthi sends text and voice notes from flatmates and the cook to Sarvam to find grocery requests. When somebody tags Saarthi, it also sends the facts about the flat that are needed for the answer, such as names, the list and who owes what. It says so when it joins the group and when a cook opens the private chat. Forwarded messages and messages from people who have not joined are not sent. Messages are not saved, only the grocery items from them. Up to 12 recent messages of each chat stay in memory for up to 60 minutes and are sent to Sarvam again with the next message, so that it understands short answers. See [How the agent remembers](#how-the-agent-remembers).
9. **Outside text is not trusted.** Product names, shop replies and chat messages can never change permissions or rules.

---

## Limits and Open Risks

Checked on 28 December 2026.

| Topic | What we know | What it means for us |
| :--- | :--- | :--- |
| **Telegram private chats** | [A bot cannot write to a person first](https://core.telegram.org/bots). [A link can carry a code](https://core.telegram.org/bots/features#deep-linking) of up to 64 characters. | The cook must open the invite link and tap **Start** once. If the cook blocks Saarthi later, the group is told. |
| **Telegram groups** | By default, [a bot in a group does not see normal messages](https://core.telegram.org/bots/features#privacy-mode). | Make Saarthi a group admin, or turn off privacy mode. |
| **Swiggy login** | [Access lasts 5 days](https://mcp.swiggy.com/builders/docs/start/authenticate.md). The page is unclear about renewing it. | Check the login when a buyer's turn starts, and again before comparing prices. |
| **Swiggy permission** | [One page](https://github.com/Swiggy/swiggy-mcp-server-manifest) says outside apps are not allowed. [Another](https://mcp.swiggy.com/builders/) allows testing on your own computer, with approval needed for real use. | **Ask Swiggy before real use.** |
| **Comparing prices** | Swiggy's [access rules](https://mcp.swiggy.com/builders/access/) do not allow "competitive intelligence or benchmarking". It is not clear whether this includes a user comparing their own cart. | **Ask Swiggy about this directly.** The main savings feature depends on the answer. |
| **Swiggy payment** | The [order page](https://mcp.swiggy.com/builders/docs/reference/instamart/checkout.md) lists UPI, cash and Swiggy Money. The older page above says cash only. | Saarthi does not order from Swiggy. If this is built later, it will only use UPI, never cash. |
| **Swiggy cancellation** | The order page sends users to customer care by phone. | Saarthi cannot cancel a placed order. It shows the buyer what to do. |
| **Zepto login** | Sign-in and product search work from our own computer. [Zepto's page](https://github.com/zeptonow/mcp) allows `localhost`, but other web addresses need its approval. | Fine for development. **Ask Zepto for approval before real use.** |
| **Zepto search** | It needs a delivery location before it can search. One request answers at most 5 searches and drops the rest without an error. | Set the flat's address first, and search in groups of 5. |
| **Zepto cart** | Zepto shows its fees only in the preview of a cart. [Zepto says](https://github.com/zeptonow/mcp) this cart is the same as in its app, but [developers report](https://github.com/zeptonow/mcp/issues/147) two separate carts. None of its tools returns a link to a cart. | The buyer sees the cart in Telegram, not in the Zepto app. The payment message shows the whole cart again, before the payment link. See [Ordering from Zepto](#ordering-from-zepto). |
| **Zepto accounts** | Zepto tells us the account's name, but not its phone number. | Saarthi shows the first name, so the flatmate can check that the right account is connected. |
| **Zepto preview** | Tested on 28 December 2026 without an order: the total is the item prices plus the fees and taxes in the preview. | Saarthi checks this sum and shows no total if it does not add up. |
| **Zepto payment** | Its tools offer cash, an online payment link, Zepto Cash and UPI Reserve Pay. We have seen its answers to a new order and to a payment that is still pending (28-29 December 2026). The payment status came only as text, in a line such as "Current Status: PENDING". An order that nobody paid was cancelled by Zepto after about 12 minutes. The payment tool then answered with an error, so Saarthi looks at the order itself. We have not seen its answer after a payment. "SUCCESS", "FAILED" and "CANCELLED" are only known from the tool's description. | Only the payment link is used, because nothing is bought until somebody pays. A status that Saarthi does not know never counts as paid. The buyer watches the first real order closely. |
| **Zepto cancellation** | We found no tool to cancel an order. | Saarthi cannot cancel a placed order. |
| **Zepto and price comparison** | Another developer [asked whether this is allowed](https://github.com/zeptonow/mcp/issues/127). There is no answer yet. | Confirm policy before broad production use. |
| **Swiggy connection** | Sign-in works, but post-auth requests can be refused with HTTP 403 even with all three rights that Swiggy offers (tested on 28 December 2026; [others report the same](https://github.com/Swiggy/swiggy-mcp-server-manifest/issues/172) since 24 December 2026). | Swiggy MCP is wired alongside Zepto with bounded timeouts and automatic fallback: on HTTP 403 or timeout, Saarthi posts one concise line and completes the cart and checkout cleanly via Zepto MCP. |

### Questions still to decide

- **Flatmates who are away:** common items are currently split between all active flatmates. Should someone on a long trip be left out?
- **Someone else pays:** everyone can see the payment link, and any flatmate can pay cash at the door. How should Saarthi record that someone other than the buyer paid?
