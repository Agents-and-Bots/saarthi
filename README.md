# Saarthi

**A Telegram helper for shared flats: order groceries in any language, avoid buying things twice, pay less, and split the cost fairly.**

Your flatmates and Saarthi share one Telegram group. The cook is not in the group: they write to Saarthi in a private chat, and send a text or voice note when something runs out. Saarthi checks whether it was bought recently, compares **Zepto** and **Swiggy Instamart**, and posts the cart in the group. Anyone can add common or personal items. This week's buyer places the order, and Saarthi keeps track of who owes what until you settle on the weekend. Tag Saarthi to ask it a question.

Everything happens in **Telegram chat**. There are no phone calls and no extra app.

**Landing page:** [saarthi-five-beta.vercel.app](https://saarthi-five-beta.vercel.app) (static source in [`web/`](web/index.html)).

> **Status:** Working hackathon build. Includes Telegram group + private cook chat, LangGraph + Sarvam-105B agent, Saaras v4 ASR + Bulbul v4 Flash cook voice notes, common/personal stock & splits, weekly buyer rotation, Sunday settlement, fee-avoidance staples, **Swiggy Instamart MCP** queried alongside **Zepto MCP** with automatic one-line fallback to Zepto, and Zepto MCP payment-link checkout with payment verification. See [Known Limits](#known-limits).

---

## Why Saarthi

- **Things are bought twice.** Nobody remembers who ordered oil or atta three days ago.
- **Prices differ between shops.** Ordering from the first app you open can cost more.
- **Small fees add up.** Delivery, handling and small-cart fees are added to many orders.
- **Languages get in the way.** The cook and flatmates may not share a language, so items are missed.
- **Splitting costs is tiring.** Shared and personal items get mixed, and the same person often pays first.

---

## What It Does

### 1. The cook asks in chat
The admin sends `/cook` in the group and forwards the link to the cook. The cook opens it, chooses a language, and the admin confirms them in the group. The cook then sends text or voice notes in their own language. If an item was bought recently, Saarthi asks the cook to look again before adding it.

### 2. Flatmates order together
The cart is posted in the group so anyone can add something before it is ordered. Flatmates can also start an order themselves.

### 3. Common and personal items stay separate
Common items are split equally. A personal item is paid for by the person it is for, even if someone else ordered it. Requests from the cook count as common unless the cook names someone. If a flatmate's request is unclear, Saarthi asks. After each order, a flatmate checks the split before anyone owes money.

### 4. Two shops are compared
Saarthi queries **Zepto MCP** and **Swiggy Instamart MCP** (`https://mcp.swiggy.com/im`) concurrently when building a cart, comparing the full cost including fees and coupons. If Swiggy fails or times out (including post-auth HTTP 403), Saarthi informs the chat in one concise line (*"Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."*) and completes the cart and checkout cleanly with Zepto MCP. If a useful item that will not spoil can remove a fee, Saarthi suggests it.

### 5. A different buyer each week
Each week, one flatmate's shop accounts are used, so the same person does not always pay first. If the buyer is busy or has not seen the message, any flatmate can change the buyer.

### 6. Weekend settlement
Every Sunday, Saarthi combines all the splits into a few payments and posts who should pay whom.

---

## How an Order Works

```mermaid
flowchart TD
    Cook["Cook writes to Saarthi in private"] --> Recent{"Bought recently?"}
    Mate["Flatmate asks in the group"] --> Recent
    Recent -->|"Yes"| Again["Ask them to check again"]
    Again -->|"Still needed"| Owner{"Common or personal?"}
    Again -->|"Found it"| Skip["Leave it out"]
    Recent -->|"No"| Owner
    Owner -->|"Not clear"| Ask["Ask the flatmate"]
    Ask --> Owner
    Owner -->|"Clear"| Compare["Compare Zepto and Swiggy Instamart"]
    Compare --> Cart["Post the cart in the group"]
    Cart -->|"Someone adds an item"| Recent
    Cart -->|"Buyer is busy"| Change["Any flatmate picks a new buyer"]
    Change --> Compare
    Cart -->|"Buyer says yes"| Order["Place the order and pay the shop"]
    Order --> Split["Post the split in the group"]
    Split -->|"An item is marked wrongly"| Correct["Any flatmate corrects it"]
    Correct --> Split
    Split -->|"Any flatmate approves"| Sunday["Save it, and settle on Sunday"]
```

---

## Built With Sarvam AI

| Product | Role in Saarthi |
| :--- | :--- |
| **Saaras v4** | Turns voice notes into text. Supports 22 Indian languages plus English. |
| **Sarvam-105B** | The brain of the agent. Understands messages and chooses the next step. |
| **Bulbul v4 Flash** | Turns replies to the cook into voice notes. Supports 10 Indian languages plus English. |

Saarthi is an **AI agent** built with LangGraph, which runs its steps in the right order. **Normal code** controls permissions, orders and all money calculations. See [Agent Design](docs/architecture.md#agent-design).

---

## Our Principles

1. **Use your own language.** Type or speak in the way that feels natural.
2. **Check the kitchen before the shop.** The cheapest item is the one you already have.
3. **Ask, don't guess.** Saarthi asks when it is not clear who an item is for.
4. **Pay only for what is yours.** Shared costs are equal, and personal items stay personal.
5. **A person always decides.** Nothing is ordered without the buyer's yes, and nobody owes money before a flatmate approves the split.
6. **Keep messages short.** Show the cart, the savings and the split, not every product.

---

## Documents

| Document | What it explains |
| :--- | :--- |
| [System Architecture](docs/architecture.md) | Parts of the system, order steps, database, design decisions, safety rules and open risks |
| [Splits, Weekly Buyer & Settlement](docs/splits-and-settlement.md) | Common and personal items, fees, the weekly buyer and Sunday settling, with a worked example |
| [Household Inventory & Groceries](docs/household-inventory.md) | Joining, stock, the cook's chat, price comparison, the open cart and full walkthroughs |
| [Roles, Telegram Experience & Savings](docs/roles-and-ux.md) | Who can do what, setup steps, example messages and how savings are counted |
| [Sarvam AI Integration & Voice Notes](docs/sarvam-integration.md) | How Saarthi understands messages and replies by voice note |

---

## Implemented Capabilities

1. **Joining and stock:** group setup, flatmates, private cook chat, and common/personal stock tracking.
2. **Requests in chat:** text and Telegram voice notes (Saaras v4 ASR + Bulbul v4 Flash cook voice notes), the recent-order check, and the common or personal check.
3. **Prices and open cart:** Zepto MCP pricing, fee-avoidance staples, and adding/removing items in the group.
4. **Dual-shop MCP + graceful fallback:** Swiggy Instamart MCP (`https://mcp.swiggy.com/im`) queried concurrently alongside Zepto MCP when `SWIGGY_MCP_ENABLED=true`, with a one-line fallback notice and clean Zepto MCP completion whenever Swiggy fails or times out.
5. **Weekly buyer and orders:** encrypted shop logins, changing the buyer, buyer-only confirmation, and Zepto MCP payment-link checkout with payment verification.
6. **Splits and settlement:** common/personal shares, post-order split approval, refunds, Sunday settlement, and weekly savings summary.

**Before real orders:** confirm with Swiggy and Zepto that this use is allowed. See [Limits and Open Risks](docs/architecture.md#limits-and-open-risks).

---

## Local Development

Saarthi uses Python 3.12 and [`uv`](https://docs.astral.sh/uv/) for dependency management.

```bash
# 1. Install dependencies into .venv
uv sync --python 3.12

# 2. Create your settings file, then add your Telegram bot token and Sarvam API key to it
cp .env.example .env

# 3. Make a key that protects the shop logins, and put it in .env as SHOP_LOGIN_KEY
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# 4. Run the tests and the code style check
uv run pytest
uv run ruff check .

# 5. Start the Telegram group bot
uv run saarthi bot

# Optional: a small web server with only a health check, or both together
uv run saarthi api
uv run saarthi all
```

The tests use a pretend Telegram, a pretend Sarvam, a practice shop and a temporary database. They never contact a real service.

The database is the file `saarthi.db`. There are no database updates yet, so **delete an old `saarthi.db`** after the tables have changed, as they did for the private chat of the cook and for the English item names. Everything saved in it is lost, also what people still owe, so settle first.

### Environment Variables

See `.env.example` for the full template:

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SARVAM_API_KEY` | *(required)* | API key for Sarvam AI (`sarvam-105b`, `saaras:v4`, `bulbul:v4-flash`) |
| `SARVAM_LLM_MODEL` | `sarvam-105b` | Chat / tool-calling model for the LangGraph agent |
| `SARVAM_ASR_MODEL` | `saaras:v4` | Speech-to-text model for Telegram voice notes |
| `SARVAM_TTS_MODEL` | `bulbul:v4-flash` | Text-to-speech model for voice replies to the cook |
| `TELEGRAM_BOT_TOKEN` | *(required)* | Bot token from [@BotFather](https://t.me/BotFather) |
| `SHOP` | `practice` | `"practice"` (sample products/prices) or `"zepto"` (Zepto MCP + Swiggy Instamart MCP) |
| `REAL_ORDERS` | `false` | `true` lets the buyer place **real Zepto orders that cost real money**. With `false`, Saarthi only fills a cart and shows the real total |
| `SHOP_LOGIN_KEY` | *(empty)* | Fernet key encrypting shop logins in SQLite (falls back to macOS Keychain if empty) |
| `ZEPTO_REDIRECT_URI` | `http://localhost:8787/callback` | OAuth callback URL for Zepto `/connect` (automatic locally; copy/paste via DM or `/finishconnect` on a phone) |
| `SWIGGY_MCP_ENABLED` | `true` | Query Swiggy Instamart MCP alongside Zepto when `SHOP=zepto` |
| `SWIGGY_MCP_URL` | `https://mcp.swiggy.com/im` | Swiggy Instamart Streamable HTTP MCP endpoint |
| `SWIGGY_MCP_TOKEN` | *(empty)* | Optional bearer token for Swiggy Instamart MCP (OAuth 2.1 + PKCE is also supported) |
| `SWIGGY_TIMEOUT_SECONDS` | `10.0` | Timeout in seconds before falling back cleanly to Zepto |
| `DATABASE_URL` | `sqlite+aiosqlite:///./saarthi.db` | Async SQLite database URL |
| `API_HOST` / `API_PORT` | `127.0.0.1` / `8000` | Host and port for the optional health-check FastAPI server |

### Choose a Shop

| Setting in `.env` | What it does |
| :--- | :--- |
| `SHOP=practice` (default) | Uses a practice shop with sample products, simple fees and pretend payments. The cart says that the prices are not real. |
| `SHOP=zepto` | Uses real **Zepto MCP** products, prices and payment-link checkout with the buyer's own login, and concurrently queries **Swiggy Instamart MCP** (`https://mcp.swiggy.com/im`) when `SWIGGY_MCP_ENABLED=true`. If Swiggy fails or times out (including post-auth HTTP 403), Saarthi posts one concise line (`Swiggy Instamart didn't respond, so I've prepared the cart with Zepto.`) and completes the cart and checkout cleanly with Zepto MCP. |

With Zepto:

- **Real orders are switched off by default.** With `REAL_ORDERS=false`, the cart has no **Place order** button, and the code refuses to order. Set `REAL_ORDERS=true` only if the buyer really wants to spend money.
- **Only the buyer's tap on Place order creates an order.** Zepto then gives a payment link, but no link to the cart. So Saarthi posts the whole ordered cart in the group, with the payment link last, and the buyer checks it before paying. Saarthi never pays, and never uses cash on delivery, Zepto Cash or a tip.
- To see the fees, Saarthi puts the items in a cart at Zepto, reads the total, and takes them out again. This cart is not the one in the Zepto app.
- If something else is already in that cart, Saarthi changes nothing. It says how many items there are, and the buyer can tap **Empty the Zepto cart**.
- If the price has changed just before the order, nothing is ordered.
- **Watch the first real order closely**, also in the Zepto app. See [Known Limits](#known-limits).

### Connect a Shop Account

Each flatmate sends `/connect`, signs in on the shop's own page, says in the group that this is the right account, and chooses the flat's address. The group only sees the first name of the account's owner. The practice shop needs no sign-in.

- **Phone-Direct Zepto `/connect` (works on any phone or computer):**
  - **On your phone:** open the `/connect` link on your phone, sign in with phone + OTP, copy the final `http://localhost:8787/callback?...` URL from the phone browser address bar (the page will not load on the phone — that is expected), and send it privately to Saarthi in a direct message (or via `/finishconnect <url>`).
  - **On the computer running Saarthi:** still works automatically with 0 clicks as soon as Zepto redirects to `http://localhost:8787/callback`.
  - The link works once, for 3 minutes. Only one person can sign in at a time.
- **A Zepto login from an older version can only search.** Saarthi then asks its owner to tap **Connect** and sign in again, because a login must now also allow carts and orders.
- Logins are encrypted with `SHOP_LOGIN_KEY`. If you lose the key, everyone must connect again.
- On a Mac, the key can be in the Keychain instead. Leave `SHOP_LOGIN_KEY` empty, and paste the key when this command asks for it: `security add-generic-password -a saarthi -s saarthi-database-key -w`
- Without a key, nobody can connect an account.
- While an order may still be paid, its buyer can only sign in to the same account again, because only that account can tell what happened to the order.

### Try It in a Group

1. Create a bot with [@BotFather](https://t.me/BotFather) and put its token in `.env`. Put your Sarvam API key there too.
2. Start the bot, add it to a Telegram group and make it a group admin: open the group's settings, tap **Administrators**, and add Saarthi. Before that, Telegram hides normal messages and tags from it. Saarthi says so after every command, and tells you when it can read the messages.
3. Tap **Join**. The first Telegram group admin who joins becomes the Saarthi admin.
4. Send `/connect` to connect a shop account. This week's buyer needs one, because their account is used for the prices.
5. Send `/cook` and forward the link to the cook. The link works once, for 24 hours. The cook opens it, taps **Start** and chooses a language. Then the admin taps **Yes** in the group.
6. Ask for groceries by text or voice note (up to 30 seconds), in any supported language.

| Write or say | What Saarthi does |
| :--- | :--- |
| *"Add 2 packets coffee, and shampoo for Charu"* | Adds both, tags Charu, and asks if the coffee is common or personal |
| *"Atta aur tamatar khatam ho gaye"* (the cook) | Adds both as common items |
| *"The bread is mine"* (any flatmate) | Changes who an item on the list is for. While Saarthi's question about the item is open, only the person who was asked can do this. |
| *"Remove the milk"* or *"Doodh mat mangwana"* | Takes the milk off the list, and says who removed it. A flatmate can remove any item, the cook only what they asked for. If there is more than one milk, Saarthi asks which one. If only milk chocolate is on the list, it asks if you mean that. |
| *"Make it 2 milk"* or *"one more milk"* | Changes the amount of the milk that you asked for. |
| *"Mil gaya"* or *"Still needed"* | Answers Saarthi's question about a recently bought item |
| *"@your_bot which address is set?"*, or a reply to a message of Saarthi (text or voice note) | Answers in the language of the question |
| *"@your_bot add milk"* | The same as *"add milk"* |
| *"@your_bot add milk, and who is the buyer?"* | Adds the milk, and answers the question |
| *"Make it 2"*, *"yes"* or *"remove it"*, soon after another message | Understands it from the last messages in the same chat |
| Normal chat without a tag, or a forwarded message | Nothing. Saarthi stays silent. |

Saarthi's questions also have buttons, and each personal item has a **Not mine** button. A list closes after 24 hours.

**The cook.** Saarthi knows the cook by their Telegram account, not by a phone number. The cook writes only in the private chat, and does not need to tag Saarthi. Saarthi asks its questions there too, by text and voice note, and then posts in the group what the cook asked for. To change their language, the cook sends `/start` there. The private chat never shows prices, payment links, splits, who owes what, or the address. Saarthi does not work for anybody else in a private chat.

**Changing the cook.** Any flatmate can send `/cook` and forward the new link. When the new person has opened it, **every flatmate must tap Approve**, also the one who suggested them. One **No** stops the change. Until everyone has approved, the old cook stays. Only the first cook is confirmed by the admin alone.

**One language in the database.** Each item is saved with one English name, in small letters and singular: *"doodh"* and *"दूध"* are both `milk`. Sarvam translates, and code checks that the name has only English letters, numbers and simple signs. If the name is still not in English the second time, Saarthi asks for another word. The stock has the number of packs and the size of a pack in `g`, `ml` or `piece`. Messages are not saved in it. Saarthi still answers each person in their own language.

**Follow-ups.** Saarthi remembers up to 12 recent messages of each chat for up to 60 minutes, and sends them to Sarvam again with the next message. They are only kept in memory, never saved or logged, and a restart or `/reset` clears them. The group and the cook's private chat are kept apart, and carts, prices and links are never remembered. Only the newest message can change something.

**Asking Saarthi.** Flatmates can tag Saarthi and ask it anything, and the cook can ask in the private chat. A request is handled as usual. If the message also asks something, or has no request at all, it gets an answer.

- For a question about the flat, Sarvam gets facts that code reads from the database: names, the list, the buyer, the short name of the address, stock, orders, splits and who owes what. If the answer is not in them, Saarthi should say that it does not know. For other questions, such as a recipe, Sarvam uses what it knows.
- While it answers, Saarthi cannot change anything. It only says which button or command to use.
- Code checks every amount in the answer that has a currency, such as *"₹105"*, *"105 rupees"* or *"Rs 105"*. If one is not in the facts or in the question, Saarthi sends the saved amounts instead.
- Saarthi only knows a short name of the address, such as "Home". A name that could be a real address, for example because it has a number in it, is not saved, not shown and not sent to Sarvam.
- People who have not joined are asked to tap **Join**. Their question is not sent to Sarvam.

As soon as an item is ready, Saarthi posts a cart with prices, and it updates the prices after every change. Every item, its number of packs and its price is shown, so a very long cart continues in a second message. If a regular item that keeps for long, such as salt, costs at most twice the fee it saves, Saarthi adds it and explains why. Any flatmate can remove it with its button. If the shop cannot be reached, the list is posted without prices and with a **Try again** button. If Saarthi was stopped in the middle, it asks its open questions and posts the list when it starts again.

**The buyer.** Every Monday at 00:00 in India, the turn passes to the next flatmate with a connected account. Any flatmate can choose someone else with **Change buyer**, until the week ends.

**Ordering.** Only the buyer can tap **Place order** or **Cancel**. Saarthi then checks the prices once more. If anything changed, it posts the new cart and the buyer must say yes again. Otherwise it orders once and posts the ordered cart, with the payment link last. Only the shop's answer makes the order placed.

- If the payment fails, or is not confirmed within 15 minutes, the buyer can choose **Try again** or **Stop**. A payment can still arrive for a day, and Saarthi keeps asking the shop about it. Until then, the list cannot be joined with a newer one, so the buyer must order or cancel the newer list first.
- If a late payment means that something was paid twice, Saarthi warns the buyer. Both orders are split. If a bought item is on the open list again, it asks if the item is still needed.
- If the shop gives no clear answer, Saarthi keeps asking about the order. It never sends it again by itself.
- Items that were not found or still wait for an answer are not ordered. They move to a new list, or to the open list if there is one.
- If someone asks for an item that is being ordered right now, Saarthi asks if it is still needed.
- After the order, the items are in the stock list as "on the way", and later as "in stock".

**Who owes what.** When the shop confirms an order, Saarthi posts what was bought for whom, and everyone's share. Common items and fees are split equally between the flatmates of that moment, and a personal item is only for its owner. Everything is counted in whole paise, so the shares are always exactly the total.

**Approving the split.** Nobody owes anything until a flatmate checks the split and taps **Approve**. Any flatmate can do this, also the buyer. One tap is enough, and then the split is final.

- If an item is marked wrongly, any flatmate taps **Change**, picks the item, and chooses **Common** or a flatmate. Saarthi calculates again, posts the new split, says who changed what, and waits for a new approval. The item also moves in the stock list.
- An approval only counts for the newest split. If someone taps a button under an older one, Saarthi says so and shows the newest one.
- **Until every split is approved, the next order cannot be placed.** Asking for items, removing them and changing the buyer still work. If the buyer taps **Place order**, Saarthi shows the waiting split again.
- If only the buyer has to pay, nobody owes anything. So this split needs no approval. But after a **Change**, the split always waits for an approval, so a wrong change can still be corrected.
- If the shop pays something back before the approval, Saarthi posts the split again with the lower amounts. If the shop cancels the order before that, there is nothing to approve any more.

**Refunds and settling.**

- If the shop pays something back after the approval, it goes to the people who paid for that item. If the shop cancels an order, nobody owes anything for it. Old entries are never changed: Saarthi only adds new ones, and the database refuses anything else.
- Saarthi asks the shop about refunds for two weeks after the delivery.
- Every **Sunday at 10:00**, Saarthi posts a few payments that settle everything. It never moves money. Pay each other directly, for example by UPI. Then the payer taps **I paid**, and the receiver taps **Received**. Only that settles the debt.
- A split that nobody has approved is not in the settlement. Saarthi says so and shows it again. It counts in the next settlement after its approval.
- If the money did not arrive, the receiver taps **Not received**, and the payment is open again. On the next Sunday, open amounts are in the new list, and Saarthi reminds everyone who has not confirmed a payment.
- On Sunday, Saarthi also says what the flat saved: discounts, fees that an extra item removed, and items that were found at home. This is only information.

**Leaving.** A flatmate who sends `/leave` must settle first, and can do that at once with **Settle now**. Everyone who was a flatmate when an order was placed must also wait until its split is approved, because a correction could still give them a share. Someone who leaves the Telegram group has no part in new costs, but their open amounts stay in the settlement. The buttons of a payment always work for its payer and its receiver, also after they left the flat or became the cook.

Once a minute, a small timer checks the orders, closes lists after 24 hours, starts the new week, settles on Sunday, and posts everything that the group has not seen because of an error. If Telegram keeps refusing messages in one group, the timer waits longer each time, up to about 5 minutes. It looks again at once when somebody in the group writes or taps. If Saarthi was off, it catches up when it starts.

If you ask for the same item again with another amount, the new amount counts. If someone else asks for the same item, the larger amount stays on the list.

| Command | What it does | Who can use it |
| :--- | :--- | :--- |
| `/start` | In the group: sets up the flat and shows the **Join** button. In the private chat: the cook can change their language. | Everyone in the group, and the cook |
| `/brands Amul, Tata` | Saves your preferred brands | Flatmates |
| `/connect` | Connects your shop account (automatically on the host computer, or by sending the callback URL privately from your phone), or changes the flat's address | Flatmates |
| `/finishconnect <url>` | Completes a phone-direct Zepto `/connect` sign-in in private chat by pasting the `http://localhost:8787/callback?...` URL | Flatmates (private chat) |
| `/disconnect` | Deletes your login from Saarthi | Flatmates |
| `/buyer` | Shows this week's buyer and the next turns, with a button to change the buyer | Everyone. Only flatmates can change the buyer. |
| `/balance` | Shows who owes what, the open payments and the newest orders, and posts the splits that wait for an approval again | Everyone. Only flatmates can approve or change a split, and only the payer and the receiver can tap the buttons of a payment. |
| `/leave` | Leaves the flat, after everything is approved and settled | Flatmates |
| `/reset` | For testing. In the group: forgets the conversation and closes the open list, and a list that nobody has paid. Orders, stock and money stay. In the private chat: only forgets that chat. | Flatmates, and the cook in their private chat |
| `/cook` | Makes a link for a new cook, or shows the open question about a new cook again | Admin for the first cook, then every flatmate |
| `/stock` | Shows common and personal stock | Everyone |
| `/staples` | Shows the regular items | Everyone |
| `/staples add <name>`, `/staples remove <name>` | Changes the regular items. The name must be in English letters. | Admin |

### Project Layout

```text
src/saarthi/
├── main.py           # Starts the bot, the web server, or both
├── permissions.py    # Who may do what
├── grocery_list.py   # Rules of the open list: who may answer, and what happens next
├── buyers.py         # Rules of the weekly buyer: whose turn it is, and who can replace them
├── orders.py         # The steps from the buyer's yes to an order, so that it is never sent twice
├── splits.py         # The split of an order: corrections, the approval, refunds and cancelled orders
├── settling.py       # Rules of the settlement: who pays whom, and when a debt is settled
├── cooks.py          # Rules of the cook: the link, and who must approve a new cook
├── savings.py        # Counts what the flat saved
├── leaving.py        # What must be settled before someone leaves, and what happens then
├── stock.py          # Puts ordered items into the stock, moves corrected ones, and takes cancelled ones out
├── logins.py         # Encrypts the shop logins
├── money.py          # Writes paise as rupees, and divides amounts exactly
├── clock.py          # The current time, which tests can move
├── languages.py      # Languages a person can choose
├── agent/            # The LangGraph agent
│   ├── graph.py      # Its steps: brain, tools, questions
│   ├── prompt.py     # Everything the model reads
│   ├── tools.py      # What each tool does
│   ├── request_words.py # Reads "more", "only" and questions in the quoted words
│   ├── quotes.py     # Checks the model's words against the real message
│   ├── answering.py  # Answers a question when Saarthi is tagged, and checks the amounts
│   ├── guards.py     # Strips <think>/<thought> tags and blocks leaked reasoning/tool names
│   ├── ownership.py  # Decides who an item is for, unless the quoted words disagree
│   ├── run.py        # Runs the agent for one message and saves the result
│   └── wording.py    # Puts Saarthi's questions into a person's language
├── logging_setup.py  # Logs that never contain the bot token
├── api/              # Web server with a health check
├── bot/              # Telegram messages, commands, buttons and the timer
│   ├── tagging.py    # Finds out if a message tags Saarthi
│   ├── facts.py      # Collects what Saarthi may say about the flat
│   ├── cook.py       # The link, the private chat of the cook, and changing the cook
│   ├── cook_news.py  # Tells the cook and the group what happened
│   ├── reset.py      # Starts the conversation again with /reset
│   └── ...
├── db/               # Tables, database connection, and reading and saving data
├── domain/           # Item names, amounts, the recent-order check, and who pays what
├── shops/            # Practice shop, Zepto MCP (sign in, search, cart, order), and Swiggy Instamart MCP (comparison + fallback)
├── pricing/          # From a list to a priced cart
│   ├── matching.py   # Sarvam marks which search results are the wanted item
│   ├── packs.py      # Reads pack sizes such as "2 x 500 g"
│   ├── choosing.py   # Chooses the product and the number of packs
│   ├── offer.py      # Prices the cart and finds an extra item that avoids a fee
│   └── reprice.py    # Reads the list, asks the shop and saves the prices
└── sarvam/           # Sarvam AI connection: chat model, speech to text, text to speech

web/                  # Static landing page deployed at https://saarthi-five-beta.vercel.app
├── index.html
└── vercel.json
```

### Known Limits

The bot sets up a flat, reads requests by text and Telegram voice note (with Saaras v4 ASR and Bulbul v4 Flash voice replies for the cook), asks its questions, answers when tagged, queries Swiggy Instamart MCP alongside Zepto MCP with automatic one-line fallback to Zepto, posts one open cart with prices, rotates the weekly buyer, orders in the practice shop or via Zepto MCP payment links, splits costs with flatmate approval, and settles on Sunday. Current operational limits and edge cases:

- **No real Zepto payment has been seen yet.** The cart, its total, a new order and a payment that is still pending were seen with the real Zepto. But nobody has seen what Zepto answers after a payment, so that part is a careful guess. If Saarthi does not understand an answer, it says that the order is not clear, asks the buyer to look in the Zepto app, and does not order again. It then writes the names of the fields and a short status word to its log, but no other values.
- An order only counts as paid if Zepto clearly says that the payment was successful, or that the order was delivered, and if Zepto's total is the same as the saved one. If Zepto uses another word for the payment status, Saarthi waits 15 minutes and then says that the order is not clear. Its cart stays closed. The word is in the log, so that it can be added to the code.
- If a Zepto payment fails, the buyer can pay again with the same link, or tap **Try again** and get a new one, but not both. Saarthi still asks about the old payment for 24 hours, and warns the group if something was paid twice.
- Saarthi cannot cancel a Zepto order. The buyer must do that in the Zepto app.
- If Zepto's answer to an order is lost, Saarthi looks at up to 30 of the newest orders in the account for one with the same time, total and items. If two fit, or if one is only almost the same, it does not choose and keeps the cart closed. If there is no such order, **Try again** comes after 15 minutes. Please look in the Zepto app before you tap it.
- Some steps with Zepto can take long. Before an order, Saarthi waits up to 1 minute for the cart and the total, and then up to 30 seconds for the answer. In this time it reads no other message of this flat. Another flat that needs the cart waits too, and may have to tap **Try again**.
- A Zepto refund is only shared if its name and pack size fit exactly one item of the order. Any other refund is only written to the log.
- With Zepto, Saarthi tries only 2 extra items to avoid a fee, because each try fills the buyer's cart at Zepto for a moment.
- If Saarthi stops while its items are in the cart at Zepto, they stay there. The next cart then says that the cart is not empty.
- Zepto only tells the name of an account's owner. So Saarthi cannot tell two Zepto accounts apart if their owners have the same first name.
- The practice shop forgets its orders when Saarthi stops. An order that was not paid yet then ends after 15 minutes, and the buyer can try again.
- If the shop never answers about an order, its cart stays closed and Saarthi keeps asking. New requests go to a new list.
- If Saarthi stops in the second after it sent a message, or if Telegram refuses a part of a longer message, it may send the same text once more. It never orders twice.
- Swiggy Instamart MCP is wired as a read-only comparison shop alongside Zepto (`SWIGGY_MCP_ENABLED=true`). When Swiggy fails or times out (including post-auth HTTP 403), Saarthi posts `Swiggy Instamart didn't respond, so I've prepared the cart with Zepto.` and completes the cart and checkout cleanly via Zepto MCP.
- It understands common pack sizes only. If a size is not clear, the item is shown as not found. If an amount would need more than 20 packs, the cart says that it is too large. An amount in pieces is turned into a weight with rough numbers, such as 100 g for an onion.
- How long a purchase lasts is a rough guess, from the size of the packs and the number of flatmates.
- An item cannot be removed once its order waits for payment. Saarthi then says that it is too late.
- If a name is translated wrongly or in two ways, such as "curd" and "yoghurt", Saarthi takes them for two items. Any flatmate can remove the wrong one.
- If Saarthi cannot send the cook a private message, for example because they blocked it, it says so once in the group. Its questions wait until the cook writes again.
- The short messages that open after a tap on a button are always in English, also for the cook.
- Saarthi does not read a message again after somebody has edited it.
- Saarthi only knows the last 12 messages of a chat, from the last 60 minutes. After a longer break or a restart, a message must say what it is about.
- It does not remember its own answers that had amounts of money, or the texts of its carts. The amounts are in the facts for the next answer.
- Saarthi does not read photos, or the text under a photo, also not with a tag.
- Code only checks the rupee amounts in an answer. It does not notice a number without a currency, a correct amount next to the wrong name, an amount in words, or a wrong name or date. `/balance`, `/buyer` and `/stock` always show what is saved.
- An answer with a price that is not saved, such as *"about ₹300"* for saffron, is not sent either.
- In a large flat, the facts for an answer are shortened. They then say how many lines are missing.
- If Telegram refuses the message *"Dev removed from the list: milk"*, it is not sent again. The new list still shows that the milk is gone.
- If a flatmate's name is part of an item's name, such as *"rose water"* when Rose lives in the flat, Saarthi asks who the item is for, unless somebody wants it for themselves or for another flatmate.
- A word such as "not" near a flatmate's name also counts if it belongs to something else, as in *"no milk, shampoo for Charu"*. Saarthi then asks who the shampoo is for.
- One message cannot remove an item and add the same item again, for example *"remove Charu's milk and add milk for me"*. Saarthi then only removes it. It says that nothing was added only if the message names an owner, or if the removed item belongs to somebody. In the other cases, the new list shows it.
- After Saarthi asks which item to remove, *"the common one"* only works if the agent understands it from the question. *"Remove Charu's milk"* is always clear.
- It cannot match a name written in two scripts, such as "Charu" and "चारू", so it asks who the item is for, or which item to remove.
- It trusts the agent about who an item is for, unless the quoted words name another flatmate or have a word such as "not". So a wrong answer about *"for everyone"* or *"for me"* is not noticed by code. The cart and the split show who each item is for, and any flatmate can correct it.
- It checks that the words that the agent gives for a change are really in the message, but not that they mean this item. So a wrong answer to *"yes"* is not noticed by code.
- It knows words such as "more" and "only" from a short list in each language. With another word for "more", it leaves the amount as it is and asks for the total, or takes the amount as the new total.
- It takes a flatmate's name in a request as the owner, even if the sentence means something else, such as "for Charu's friend". Charu can then tap **Not mine**.
- A name used in passing, such as "Bela said we need shampoo", may also be taken as the owner. Bela can then tap **Not mine**.
- If the sender asks for a guest, such as "for Ravi", the item may be marked as the sender's own.
- A guest with the same first name as a flatmate is taken for the flatmate.
- If two flatmates have the same name, their buttons look the same.
- If a Telegram group changes into a supergroup while people use both, a list started in the newer one can be lost.
- In one flat, it reads one message at a time, so while Sarvam or the shop works on a message, the next one waits. With Zepto this can take up to a minute or two. Other flats do not wait.
- The admin cannot choose who is the next admin. If the admin leaves, the next Telegram group admin who taps **Join** is the new one.
- Someone who left the Telegram group cannot see the payment buttons. To finish an open payment, they must be in the group again. They do not need to tap **Join**.
- If the shop cancels an order after it was delivered, Saarthi does not notice. It only sees refunds for single items then.
- A split has no time limit. If nobody approves it, the flat cannot order. Any single flatmate can approve it.
- In a split, an item can only be given to someone who was a flatmate when the order was placed.
- The stock shows only the newest purchase of an item. If a correction makes two purchases belong together, the older one is hidden.
- In the Sunday savings summary, "Cheaper shop and coupons" currently records the order discount; live cross-shop price differences are shown directly on the cart message whenever Swiggy responds.
