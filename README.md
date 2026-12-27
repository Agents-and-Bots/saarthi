# Saarthi

**A Telegram helper for shared flats: order groceries in any language, avoid buying things twice, pay less, and split the cost fairly.**

Your flatmates, your cook and Saarthi share one Telegram group. The cook sends a text or voice note when something runs out. Saarthi checks whether it was bought recently, compares **Zepto** and **Swiggy Instamart**, and posts the cart in the group. Anyone can add common or personal items. This week's buyer places the order, and Saarthi keeps track of who owes what until you settle on the weekend.

Everything happens in **Telegram chat**. There are no phone calls and no extra app.

> **Status:** Early development. These documents describe the planned design. The code covers the first three build phases: joining and stock, requests in chat, and prices with an open cart. See [what it does not do yet](#what-the-current-code-does-not-do-yet).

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
The admin adds the cook to the group using their phone number or Telegram account. The cook then sends text or voice notes in their own language. If an item was bought recently, Saarthi asks the cook to look again before adding it.

### 2. Flatmates order together
The cart is posted in the group so anyone can add something before it is ordered. Flatmates can also start an order themselves.

### 3. Common and personal items stay separate
Common items are split equally. A personal item is paid for by the person it is for, even if someone else ordered it. Requests from the cook count as common unless the cook names someone. If a flatmate's request is unclear, Saarthi asks.

### 4. Two shops are compared
Saarthi compares the full cost at Zepto and Swiggy Instamart, including fees and coupons. If a useful item that will not spoil can remove a fee, Saarthi suggests it.

### 5. A different buyer each week
Each week, one flatmate's shop accounts are used, so the same person does not always pay first. If the buyer is busy or has not seen the message, any flatmate can change the buyer.

### 6. Weekend settlement
Every Sunday, Saarthi combines all the splits into a few payments and posts who should pay whom.

---

## How an Order Works

```mermaid
flowchart TD
    Cook["Cook sends a text or voice note"] --> Recent{"Bought recently?"}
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
    Order --> Split["Save and post the split"]
    Split --> Sunday["Settle on Sunday"]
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
5. **A person always decides.** Nothing is ordered without the buyer's yes.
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

## Build Phases

1. **Joining and stock:** group setup, flatmates, the cook and the stock list.
2. **Requests in chat:** text and voice notes, the recent-order check, and the common or personal check.
3. **Prices and open cart:** Zepto prices, avoiding fees and adding items in the group.
4. **Weekly buyer and orders:** shop accounts, changing the buyer, the final yes and payment.
5. **Splits and settlement:** shares, refunds, Sunday settling and savings.
6. **Second shop (later):** Swiggy Instamart and the price comparison.

Phases 1 to 5 use **only Zepto**.

**Before real orders:** confirm with Swiggy and Zepto that this use is allowed. See [Limits and Open Risks](docs/architecture.md#limits-and-open-risks).

---

## Local Development

Saarthi uses Python 3.12 and [`uv`](https://docs.astral.sh/uv/) for dependency management.

```bash
# 1. Install dependencies into .venv
uv sync --python 3.12

# 2. Create your settings file, then add your Telegram bot token and Sarvam API key to it
cp .env.example .env

# 3. Run the tests and the code style check
uv run pytest
uv run ruff check .

# 4. Start the Telegram group bot
uv run saarthi bot

# Optional: a small web server with only a health check, or both together
uv run saarthi api
uv run saarthi all
```

The tests use a pretend Telegram, a pretend Sarvam, a practice shop and a temporary database. They never contact a real service.

The database is the file `saarthi.db`. There are no database updates yet, so **delete an old `saarthi.db`** after the tables have changed, as they did for the cart prices. Everything saved in it is lost.

### Choose a Shop

| Setting in `.env` | What it does |
| :--- | :--- |
| `SHOP=practice` (default) | Uses a practice shop with sample products and simple fees. The cart says that the prices are not real. |
| `SHOP=zepto` | Searches real Zepto products. It also needs `FLAT_LATITUDE` and `FLAT_LONGITUDE`, because Zepto's prices depend on the place. |

Zepto is **read-only**: Saarthi searches products, and has no code to change a Zepto cart or to order. It uses a Zepto login that is already saved on this Mac, and never opens a sign-in page. There is no command to create this login yet. Without it, Saarthi keeps the list and says that it cannot reach the shop.

### Try It in a Group

1. Create a bot with [@BotFather](https://t.me/BotFather) and put its token in `.env`. Put your Sarvam API key there too.
2. Start the bot, add it to a Telegram group and make it a group admin.
3. Tap **Join**. The first Telegram group admin who joins becomes the Saarthi admin.
4. Ask for groceries by text or voice note (up to 30 seconds), in any supported language.

| Write or say | What Saarthi does |
| :--- | :--- |
| *"Add 2 packets coffee, and shampoo for Charu"* | Adds both, tags Charu, and asks if the coffee is common or personal |
| *"Atta aur tamatar khatam ho gaye"* (the cook) | Adds both as common items |
| *"The bread is mine"* (any flatmate) | Changes who an item on the list is for. While Saarthi's question about the item is open, only the person who was asked can do this. |
| *"Mil gaya"* or *"Still needed"* | Answers Saarthi's question about a recently bought item |
| Normal chat or a forwarded message | Nothing. Saarthi stays silent. |

Saarthi's questions also have buttons, and each personal item has a **Not mine** button. A list closes after 24 hours.

As soon as an item is ready, Saarthi posts a cart with prices, and it updates the prices after every change. Every item, its number of packs and its price is shown, so a very long cart continues in a second message. If a regular item that keeps for long, such as salt, costs at most twice the fee it saves, Saarthi adds it and explains why. Any flatmate can remove it with its button. If the shop cannot be reached, the list is posted without prices and with a **Try again** button. If Saarthi was stopped in the middle, it asks its open questions and posts the list when it starts again.

If you ask for the same item again with another amount, the new amount counts. If someone else asks for the same item, the larger amount stays on the list.

| Command | What it does | Who can use it |
| :--- | :--- | :--- |
| `/start` | Sets up the flat and shows the **Join** button | Everyone |
| `/brands Amul, Tata` | Saves your preferred brands | Flatmates |
| `/cook` (as a reply to the cook's message) | Adds the cook | Admin |
| `/stock` | Shows common and personal stock | Everyone |
| `/staples` | Shows the regular items | Everyone |
| `/staples add <name>`, `/staples remove <name>` | Changes the regular items | Admin |

### Project Layout

```text
src/saarthi/
├── main.py           # Starts the bot, the web server, or both
├── permissions.py    # Who may do what
├── grocery_list.py   # Rules of the open list: who may answer, and what happens next
├── money.py          # Writes paise as rupees
├── languages.py      # Languages a person can choose
├── agent/            # The LangGraph agent
│   ├── graph.py      # Its steps: brain, tools, questions
│   ├── prompt.py     # Everything the model reads
│   ├── tools.py      # What each tool does
│   ├── quotes.py     # Checks the model's words against the real message
│   ├── ownership.py  # Decides who an item is for, from the quoted words
│   ├── run.py        # Runs the agent for one message and saves the result
│   └── wording.py    # Puts Saarthi's questions into a person's language
├── logging_setup.py  # Logs that never contain the bot token
├── api/              # Web server with a health check
├── bot/              # Telegram messages, commands and buttons
├── db/               # Tables, database connection, and reading and saving data
├── domain/           # Item names, amounts and the recent-order check
├── shops/            # The practice shop and Zepto: search products and price a cart
├── pricing/          # From a list to a priced cart
│   ├── matching.py   # Sarvam marks which search results are the wanted item
│   ├── packs.py      # Reads pack sizes such as "2 x 500 g"
│   ├── choosing.py   # Chooses the product and the number of packs
│   ├── offer.py      # Prices the cart and finds an extra item that avoids a fee
│   └── reprice.py    # Reads the list, asks the shop and saves the prices
└── sarvam/           # Sarvam AI connection: chat model, speech to text, text to speech
```

### What the Current Code Does Not Do Yet

The bot can set up a flat, read requests by text and voice note, ask its questions, and post one open cart with prices. These parts are still missing:

- Nothing can be ordered from the cart.
- With Zepto, the fees are not known, because Zepto only shows them in a real cart. So there is no extra item to avoid a fee either.
- It uses one shop and does not compare prices.
- It understands common pack sizes only. If a size is not clear, the item is shown as not found. If an amount would need more than 20 packs, the cart says that it is too large. An amount in pieces is turned into a weight with rough numbers, such as 100 g for an onion.
- The stock list stays empty, because no orders can be placed yet. So the recent-order check finds nothing in real use.
- Items cannot be removed by chat. Their amount only changes if someone asks for the same item again.
- It has no shop accounts, weekly buyer, orders, cost splits, settlement or savings.
- It cannot match a name written in two scripts, such as "Charu" and "चारू", so it asks who the item is for.
- It takes a flatmate's name in a request as the owner, even if the sentence means something else, such as "for Charu's friend". Charu can then tap **Not mine**.
- A name used in passing, such as "Bela said we need shampoo", may also be taken as the owner. Bela can then tap **Not mine**.
- A guest with the same first name as a flatmate is taken for the flatmate.
- If two flatmates have the same name, their buttons look the same.
- If a Telegram group changes into a supergroup while people use both, a list started in the newer one can be lost.
- In one flat, it reads one message at a time, so while Sarvam or the shop works on a message, the next one waits. With Zepto this can take up to a minute or two. Other flats do not wait.
- A flatmate cannot leave the flat, and the admin role cannot be passed on.

**Do not use it for real orders yet.**
