# System Architecture

This is the hackathon target. See the [current build](../README.md#local-development) for what runs today. Both **Zepto** and **Swiggy Instamart** are in scope. Saarthi prepares a cart. The buyer places the order and pays in the selected shop's app.

## Two Telegram conversations

One household has a flatmates-only group and a separate link to the cook's private bot chat. The admin starts [private onboarding](roles-and-ux.md#setting-up-the-flat). Resolve each update using the household, chat and sender together. An unknown private chat must never create a new household or gain access to an existing flat.

The cook can confirm kitchen needs. Only flatmates see the draft, personal purchases, prices, checkout status, splits and settlements. A flatmate's own order never contacts the cook.

## System Overview

```mermaid
flowchart TD
    Cook["Cook in private chat"] --> Bot["Telegram routing and identity checks"]
    Group["Flatmates in group"] --> Bot
    Bot -->|Voice note| ASR["Saaras v4"]
    Bot -->|Text or button| Flow
    ASR --> Flow["LangGraph workflow and Sarvam-105B"]
    Flow --> Rules["Permissions, inventory, cart versions and money"]
    Clock["Review deadline and weekly jobs"] --> Rules
    Rules <--> DB[("Household database")]
    Rules <--> Z["Zepto MCP"]
    Rules <--> I["Swiggy Instamart MCP"]
    Rules <--> Calls["Samvaad calls in the recipient's language"]
    Rules --> Reply["Reply to the authorized chat or prepare buyer handoff"]
```

MCP stands for Model Context Protocol. Each shop adapter searches products, quotes a basket, prepares the selected cart and, where supported, reads recent order details. Keep hypothetical comparisons separate from the buyer's live cart. Preserve existing unrelated items and disclose conflicts before changing a cart.

## Agent Design

| Responsibility | How it works |
| --- | --- |
| Language | Sarvam extracts products, quantities, ownership and corrections. Keep the original terms alongside normalized item names. See [voice and call rules](sarvam-integration.md). |
| Inventory | Check the right owner's stock, orders on the way and likely remaining supply. A recent purchase is a reason to ask. A confirmed shortage takes precedence. |
| Prices | Code compares equivalent baskets at both shops, including brand preferences, discounts, fees and optional staples. See [selection rules](household-inventory.md#comparing-the-two-shops). |
| Authorization | Code validates household, role, buyer, call purpose and cart version at each action. Neither the model nor an adapter may place an order or make a payment. |
| Persistence | LangGraph checkpoints conversation progress. The database owns cart revisions, deadlines, purchase records and balances. Bound tool retries and keep external conversation tracing off. |

## Order Steps

1. **Collect needs.** A private cook message or a group mention starts a request. Transcribe voice notes. Check stock, ownership and quantities. For a cook conflict, call privately and apply corrections before publishing. For a group request, resolve questions with the flatmates. If nothing remains, explain why and stop.
2. **Build both quotes.** Use the current buyer's accounts and the flat's address. Evaluate the requested basket and eligible alternatives with useful staples at each shop. Label incomplete comparisons. Never substitute mock prices for a failed live quote.
3. **Open review.** Post one draft in the flatmates' group, save its message ID and a deadline one hour after publication, and make one summary call to the buyer. This call cannot authorize checkout.
4. **Handle edits.** Rebuild from explicit requests after each edit or [buyer change](splits-and-settlement.md#if-the-buyer-is-busy). Recheck both shops and the monthly budget, remove redundant extras, increment the version and update the same card. Keep the deadline and avoid repeated summary calls.
5. **Call for final approval.** At the deadline, refresh prices and show the final version. Call the current buyer even if nothing changed. Silence leaves the order pending. Offer handover if unreachable. A change to the buyer, items, shop or total invalidates approval and requires a fresh quote and confirmation.
6. **Hand off.** After approval, check the selected cart still matches. Provide the buyer with a link to review the shop cart and complete checkout themselves. Explain any handoff failure. Keep **Order placed** available in the group after handoff. Neither approval nor opening a link establishes a purchase.
7. **Record the outcome.** An authorized flatmate may acknowledge later. Save who tapped and when. Reconcile with the buyer's recent orders if possible. Record one purchase per checkout, then update stock and [shares](splits-and-settlement.md#2-how-an-order-is-split) according to the evidence available.

### Order stages

```mermaid
stateDiagram-v2
    [*] --> Collecting
    Collecting --> Cancelled: no items needed
    Collecting --> Comparing: confirmed requests
    Comparing --> Reviewing: publish first draft
    Reviewing --> Reviewing: edit or handover and reprice
    Reviewing --> FinalCall: one hour elapsed and prices refreshed
    FinalCall --> Pending: no answer
    Pending --> FinalCall: retry or reprice for new buyer
    FinalCall --> FinalCall: changed quote requires new approval
    FinalCall --> Cancelled: declined
    FinalCall --> Handoff: buyer approved current version
    Handoff --> Cancelled: no purchase
    Handoff --> Acknowledged: Order placed tapped
    Acknowledged --> Matched: one matching shop order
    Acknowledged --> Unverified: history unavailable or ambiguous
    Unverified --> Matched: later match for same purchase
    Matched --> Delivered: delivery confirmed
    Matched --> Cancelled: shop cancelled
    Delivered --> [*]
    Cancelled --> [*]
```

### Matching a purchase

- Check the selected shop and buyer, delivery address, checkout window and overlapping items. Use the handoff time as a reference even if the button was tapped days later. Never assume the newest order belongs to the flat.
- With one confident match, use the shop's items, quantities, totals, timestamp and status. Preserve known ownership. Hold unresolved additions out of settlement until ownership is known. A cancelled or failed purchase cannot create stock or debt.
- Without a reliable match, retain the user-confirmed draft as **unverified**. Show estimated stock separately and treat the split as provisional. Skip manual receipt editing for the demo. A later match replaces estimates for the same purchase.
- Distinguish ordered, delivered and paid. Only a delivery signal or a household stock correction establishes that an item is physically present. No second mandatory delivery button.
- Make button taps, call results and retries safe to repeat. Bind them to the cart version and action. Reject stale events. Store the deadline so a restart cannot reopen review, repeat calls or duplicate ledger entries.

## Main Flows

### Cook request with a correction

```mermaid
sequenceDiagram
    participant Cook
    participant S as Saarthi
    participant Shops as Zepto and Instamart
    participant Group as Flatmates
    participant Buyer
    Cook->>S: Private voice note requesting oil, atta and tomatoes
    S->>S: Check shared stock
    opt Oil appears to be in stock
        S->>Cook: Call in preferred language to check oil
        Cook->>S: Found the oil, leave it out
    end
    S->>Shops: Compare requested items and eligible staples
    S->>Group: Draft with deadline and suggested poha
    S->>Buyer: Summary call
    Group->>S: Add milk
    S->>Shops: Reprice both carts without old suggestions
    S->>Group: Milk covers the fee threshold, remove poha
    S->>Buyer: Final call after one hour and price refresh
    Buyer->>S: Approve latest version
    S->>Buyer: Link to selected shop cart
    Buyer->>Shops: Review, place order and pay in chosen app
    Group->>S: Order placed
    S->>Shops: Look for matching purchase if available
    S->>Group: Show receipt status and shares
```

### Flatmate request with handover

Dev tags Saarthi for shared bread and shampoo for Charu. Saarthi checks stock, tags Charu for the personal item, compares both shops and posts a draft. Aman misses the summary call. Bela takes over. Saarthi refreshes both offers using Bela's accounts and updates the draft. At the deadline Bela receives the final call and, if she approves, the shop link. Nobody contacts the cook.

### Weekend settling

```mermaid
sequenceDiagram
    participant Clock as Timer
    participant S as Saarthi
    participant DB as Database
    participant Group as Flat group
    participant Charu as Charu (owes)
    participant Aman as Aman (is owed)

    Clock->>S: Sunday, 10:00
    S->>DB: Read all unsettled amounts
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
    HOUSEHOLDS ||--o| COOKS : links
    MEMBERS ||--o{ SHOP_ACCOUNTS : connects
    HOUSEHOLDS ||--o{ BUYER_WEEKS : plans
    BUYER_WEEKS ||--o{ BUYER_CHANGES : records

    HOUSEHOLDS {
        int id PK
        bigint telegram_group_id UK
        string timezone
        int monthly_early_purchase_limit_paise
    }
    MEMBERS {
        int id PK
        bigint telegram_user_id
        string role "admin or flatmate"
        string language
        bytes encrypted_call_contact
        int buyer_order
        bool is_active
    }
    COOKS {
        int id PK
        int household_id FK
        bigint private_chat_id
        bytes encrypted_call_contact
        bigint telegram_user_id
        string language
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
    REQUESTS o|--o{ CART_ITEMS : supplies
    CARTS ||--o{ CART_ITEMS : contains
    CARTS ||--o| ORDERS : records
    ORDERS ||--o{ ORDER_ITEMS : contains
    ORDERS ||--o{ ORDER_SHARES : "is split into"

    CARTS {
        int id PK
        int buyer_id FK
        string stage
        int version
        bigint draft_message_id
        datetime review_ends_at
        int approved_version
        datetime handed_off_at
    }
    REQUESTS {
        int id PK
        string source "cook or flatmate"
        int requested_by_id "cook or member"
        string message_text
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
        int cart_id FK
        string shop_order_id
        string match_status
        int acknowledged_by_id FK
        datetime acknowledged_at
        datetime purchased_at
        string payment_status
        int early_spend_paise
        int items_paise
        int fees_paise
        int discount_paise
        int total_paise
        string stage
    }
    ORDER_ITEMS {
        int id PK
        string item_key
        decimal quantity
        string unit
        string source "requested, suggested or added in shop"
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
        string status "estimated, on_the_way or in_stock"
        datetime last_bought_at
        int expected_days
    }
    RECURRING_STAPLES {
        int id PK
        string name
        string preferred_brand
        bool perishable
        string item_key
    }
```

These diagrams show selected fields. An empty box refers to a table described in another diagram.

### Rules the database must protect

- Money is stored as whole paise, never as decimal numbers. ₹108.75 is stored as `10875`.
- Resolve ownership before including an item in a checkout handoff or a final split. Keep unmatched shop additions pending.
- A personal item must have an owner. A common item must not have one.
- The shares of an order must add up to exactly the order total.
- Money entries are never edited or deleted. A refund or correction is a new entry.
- A flat has only one buyer week for each Monday.
- Allow one acknowledgement per cart and one record per shop and external order ID, when known. Keep the order ID nullable until matched.
- Derive [reorder estimates](household-inventory.md#learning-when-to-reorder) from dated purchases by household, item, pack size and owner. Preserve the distinction between a human request and an early purchase suggested by Saarthi.

---

## Security, Privacy & Spending Rules

- Keep the cook's chat private. Validate the admin's invitation, the linked user and the household on every request. Limit cook replies to relevant kitchen information.
- Use the buyer assigned to the cart. Keep shop credentials encrypted, phone numbers private and authentication on the provider's own pages. Never log tokens, codes or private transcripts.
- Treat shop descriptions and chat content as data. They cannot grant permissions, override budgets or authorize payment. Keep checkout links tied to the buyer.
- The buyer pays the shop directly. Flatmates settle with each other. Show costs only in the flatmates' group and exclude unrelated purchases from account history.
- Use fictional households and simulated purchases for tests. Never initiate real orders or payments in a test.

## Limits and Open Risks

Both adapters and cross-shop comparison are hackathon deliverables. Access and live verification are separate from implementation scope.

| Check | What to verify |
| --- | --- |
| Telegram | Test mentions, replies, voice notes and private linking with the configured [group privacy mode](https://core.telegram.org/bots/features#privacy-mode). |
| Provider access | Confirm allowed use of shopper-specific comparisons. [Swiggy's access rules](https://mcp.swiggy.com/builders/access/) restrict benchmarking. The [Zepto comparison question](https://github.com/zeptonow/mcp/issues/127) is not an approval. Confirm deployment and callback access with both providers. |
| Live quotes | Earlier Swiggy tests returned HTTP 403 after sign-in. Recheck access and address selection for both shops. Report failures clearly. Use labelled simulated quotes for demo scenarios where live comparison cannot run. |
| App handoff | Verify the cart link and account on each platform before claiming the link opens a prepared cart. Never invoke a purchase endpoint as a substitute. |
| History | [Zepto order history](https://github.com/zeptonow/mcp#-order-history) and [Instamart order lookup](https://mcp.swiggy.com/builders/docs/reference/instamart/get_orders/) are candidates for matching. Test app-side edits and [tracking details](https://mcp.swiggy.com/builders/docs/reference/instamart/track_order/) on authorized test data. |

### Questions for the pilot

- How should the flat correct an unmatched order or record someone other than the buyer paying?
- Should a flatmate away for an extended period share all common costs?
- When should an abandoned checkout link expire while preserving delayed acknowledgement?
