# Saarthi

**A Telegram helper for shared flats: order groceries in any language, avoid buying things twice, pay less, and split the cost fairly.**

Your flatmates, your cook and Saarthi share one Telegram group. The cook sends a text or voice note when something runs out. Saarthi checks whether it was bought recently, compares **Zepto** and **Swiggy Instamart**, and posts the cart in the group. Anyone can add common or personal items. This week's buyer places the order, and Saarthi keeps track of who owes what until you settle on the weekend.

Everything happens in **Telegram chat**. There are no phone calls and no extra app.

> **Status:** Early development. These documents describe the planned design. The code covers only the first build phase, joining and stock. See [what it does not do yet](#what-the-current-code-does-not-do-yet).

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

Saarthi is an **AI agent** built with LangGraph, which runs its steps and waits for people when needed. **Normal code** controls permissions, orders and all money calculations. See [Agent Design](docs/architecture.md#agent-design).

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

# 2. Create your settings file, then add your Telegram bot token to it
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

The tests use a pretend Telegram and a temporary database. They never contact a real service.

### Try It in a Group

1. Create a bot with [@BotFather](https://t.me/BotFather) and put its token in `.env`.
2. Start the bot, add it to a Telegram group and make it a group admin.
3. Tap **Join**. The first Telegram group admin who joins becomes the Saarthi admin.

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
├── languages.py      # Languages a person can choose
├── logging_setup.py  # Logs that never contain the bot token
├── api/              # Web server with a health check
├── bot/              # Telegram messages, commands and buttons
├── db/               # Tables, database connection, and reading and saving data
├── domain/           # Recent-order check and price comparison (not used by the bot yet)
├── mcp_clients/      # Zepto and Swiggy Instamart connections (not used by the bot yet)
└── sarvam/           # Sarvam AI connection (not used by the bot yet)
```

### What the Current Code Does Not Do Yet

The bot can set up a flat, add flatmates and the cook, and show the stock and regular items. These parts are still missing:

- It does not read grocery requests or voice notes. The LangGraph agent is not built yet.
- The stock list stays empty, because no orders can be placed yet.
- It has no shop accounts, weekly buyer, cart, orders, cost splits, settlement or savings.
- Shop prices in `mcp_clients/` are sample data. The live Zepto and Swiggy connections do not work yet.
- A flatmate cannot leave the flat, and the admin role cannot be passed on.

**Do not use it for real orders yet.**
