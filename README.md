# Saarthi

**A grocery assistant for shared flats.** The cook sends a private Telegram voice note. Flatmates review one cart in their own group. Saarthi checks the kitchen inventory, compares **Zepto and Swiggy Instamart**, and calls the buyer in their preferred language. The buyer checks out in the shop app.

> **Development status** — This is the hackathon design. The [current bot](#local-development) handles group setup, roles, stock display and regular items. It still expects the cook in the group. Private linking, ordering and calls are planned.

## One household, two ways to start

- **Cook request.** The admin links the cook's private bot chat during onboarding. If a request conflicts with stock, Saarthi calls the cook to check. The cook can correct the list without seeing the flatmates' group or finances.
- **Flatmate request.** A flatmate tags Saarthi in the group. Saarthi checks stock and asks who each item is for. The cook stays out of this flow.

```mermaid
flowchart TD
    Cook["Private cook request"] --> Check{"Stock conflict or unclear request?"}
    Check -->|Yes| Call["Call cook and resolve the list"]
    Check -->|No| Compare
    Call --> Compare
    Mate["Flatmate tags Saarthi"] --> Stock["Check stock and ownership with flatmates"]
    Stock --> Compare["Compare brands and full carts at both shops"]
    Compare --> Draft["Post draft and call buyer once"]
    Draft --> Review["Flatmates review for one hour"]
    Review -->|Edit or handover| Reprice["Rebuild both quotes and update the same draft"]
    Reprice --> Review
    Review -->|Deadline| Final["Refresh prices and call buyer for final approval"]
    Final -->|Approved| Link["Buyer opens shop cart and completes checkout"]
    Link --> Ack["Flatmate taps Order placed"]
    Ack --> Record["Check recent order if available and record stock"]
```

## Hackathon scope

1. **Shop comparison.** Integrate both Zepto and Swiggy Instamart through MCP. Compare suitable brands, pack sizes, coupons and payable totals. Show any shop failure. See [access and testing limits](docs/architecture.md#limits-and-open-risks).
2. **Household history.** Manually seed a few weeks of fictional purchases in the demo database. Use reorder patterns to suggest staples the household will need soon, within its monthly budget for early purchases. Skip account-history imports during onboarding.
3. **Shared review.** Allow additions, removals and buyer handover. Reconsider every suggested staple after each edit. Keep the original deadline. Call the buyer at the end even if the draft is unchanged.
4. **Checkout and inventory.** Hand the approved cart to the buyer in the shop app. Keep **Order placed** in Telegram for delayed acknowledgement. Check recent orders when possible. Saarthi never takes payment.
5. **Shared expenses.** Rotate the buyer weekly, track common and personal items separately and settle outstanding balances on Sunday.

## Design guides

| Guide | What to look for |
| --- | --- |
| [System architecture](docs/architecture.md) | Order states, database, permissions, failure handling and provider constraints |
| [Household inventory and demo](docs/household-inventory.md) | Example history, stock checks, brand comparison and cart arithmetic |
| [Roles and Telegram experience](docs/roles-and-ux.md) | Private onboarding, group controls and example messages |
| [Sarvam voice flows](docs/sarvam-integration.md) | Voice notes, regional calls and when to stay silent |
| [Splits and settlement](docs/splits-and-settlement.md) | Weekly buyer, handover, shares and refunds |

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

### Try the current build in a test group

Use fictional participants. The legacy group-based `/cook` command below is for testing the current build. The hackathon design keeps the cook outside the flatmates’ group.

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
- The bot does not populate stock from purchases. Demo history needs to be supplied separately.
- It has no shop accounts, weekly buyer, cart, orders, cost splits, settlement or savings.
- Shop prices in `mcp_clients/` are sample data. The live Zepto and Swiggy connections do not work yet.
- A flatmate cannot leave the flat, and the admin role cannot be passed on.

**Do not use it for real orders yet.**
