# Splits, Weekly Buyer & Settlement

One flatmate pays the shop for each order. This document explains how Saarthi decides who pays the shop, what each flatmate owes, and how everyone settles on the weekend.

Flatmates split common items equally. Personal items belong to the named person. The flat settles every Sunday. The cook is never a debtor or a recipient and cannot see the group ledger.

## From checkout to a split

The buyer approves the latest cart on the final call, then reviews and pays in the chosen shop app. A flatmate can tap **Order placed** in the group later. This records a purchase report. The tap alone cannot verify payment or create a second split.

- Use [matched shop details](architecture.md#matching-a-purchase) for final quantities, discounts and fees. Include only items actually purchased. If ownership of an added item is unclear, keep the split pending.
- If the purchase cannot be matched, show an **unverified** estimate and leave it out of Sunday settlement. Keep payment status separate from placement and delivery. Post debts once the final amount, payer and ownership are known.
- Use the purchase date for the expense and keep the acknowledgement timestamp for auditing. Use the flatmates active at purchase time. A late confirmation goes into the next open settlement.
- Historical orders manually loaded for the demo already have settled balances.

---

## 1. Common or Personal?

Every item is one of two types:

- **Common:** for the whole flat. All active flatmates pay an equal share.
- **Personal:** for one flatmate. Only that person pays.

This check is a **fixed step in the code**. An item without an answer cannot be ordered.

```mermaid
flowchart TD
    A["New item"] --> B{"Does the message say who it is for?"}
    B -->|"For me"| C["Personal: the person who asked"]
    B -->|"For Charu"| D["Personal: Charu, who is tagged in the group"]
    B -->|"For the flat"| E["Common"]
    B -->|"It does not say"| F{"Who asked?"}
    F -->|"Cook"| E
    F -->|"Flatmate"| G["Ask with buttons: Common, Mine, or For someone else"]
    G -->|"Answered"| H["Save the answer"]
    G -->|"No answer yet"| I["Leave this item out and continue with the rest"]
```

- If several items are unclear, Saarthi asks about them in **one message**.
- An unanswered item does not block the other items.
- Flatmates can correct an assignment during review. An edit after approval requires fresh approval before handoff.

### Ordering for someone else

Dev writes: *"Add shampoo for Charu."* **Charu owes the money, not Dev**, because the shampoo is for Charu.

Charu is tagged in the cart and can tap **Not mine** during review. The item then goes back to "not decided", and Saarthi asks Dev again.

---

## 2. How an Order Is Split

| Cost | Who pays |
| :--- | :--- |
| Common item | All active flatmates, equally |
| Personal item | Only the person it is for |
| Delivery and handling fees, if the order has **any common item** | All active flatmates, equally |
| Delivery and handling fees, if the order has **only personal items** | Only the owners of those items, equally |
| Coupon or discount | Lowers each item's price in proportion to that price |
| Extra item added to avoid a fee | All active flatmates, equally |

Saarthi adds an extra item to avoid a fee only when the order already has a common item. It never makes the whole flat pay to lower the fee on one person's personal order.

**Active flatmates** means everyone who has joined the flat on Saarthi and has not left when the order is placed.

### Coupon example

An order has ₹400 of common items, a ₹100 personal item and a ₹50 coupon. The common items get ₹40 of the coupon and the personal item gets ₹10. The amounts to split are now ₹360 and ₹90.

### Amounts that do not divide evenly

Money is stored in whole paise. If ₹100 is split between three people, one person pays ₹33.34 and the other two pay ₹33.33. The extra paise always start with the buyer, so the shares add up exactly.

### Refunds and missing items

A refund goes to the people who paid for that item. Saarthi **adds a refund entry** and never changes the old one. If an order is cancelled, its whole split is reversed in the same way.

---

## 3. This Week's Buyer

Each week, one flatmate is the **buyer**. Saarthi uses that person's Zepto and Swiggy accounts, and they pay the shop. The turn then passes to the next flatmate, so the same person does not always pay first.

- Turns follow the order in which flatmates joined.
- A new turn starts on **Monday at 00:00 India time**.
- A cart that is already open stays with its original buyer when the week changes.
- When a turn starts, Saarthi checks the new buyer's shop logins and the flat's delivery address. If something is missing, it tags them in the group.

Each flatmate connects **their own** accounts. Passwords are never shared, and nobody can spend from another person's account.

### If the buyer is busy

Any joined flatmate can change the buyer before checkout handoff. If the buyer misses a call, offer **I'll take this order** and **Change buyer**. The unavailable buyer does not need to respond.

A flatmate taps **Change buyer** and picks themselves or another flatmate with a connected shop account. Saarthi tags the new buyer and shows in the group who made the change.

After a change:

1. Compare both shops again with the new buyer's accounts. Update the same group draft and preserve the one-hour deadline.
2. Discard the previous approval. Call the new buyer for final approval at the deadline, or after repricing if the deadline has passed.
3. The new buyer continues until the week ends, or until someone changes it again.
4. Next week's turn does not change.

After checkout handoff, keep the order with the original buyer so a delayed acknowledgement cannot be attributed to somebody else.

---

## 4. Weekend Settlement

Every **Sunday at 10:00**, Saarthi posts who should pay whom.

1. **Add up** what each flatmate owes and is owed.
2. **Combine the amounts** into a few payments. If Dev owes Bela ₹100 and Bela owes Dev ₹40, Dev simply pays Bela ₹60.
3. **Post the list** in the group.
4. **Pay directly**, for example by UPI. Saarthi never holds or moves the money.
5. The person who paid taps **I paid**. The person who received it taps **Received**. Only then is it settled.

**If something is not finished by next Sunday**

- An unpaid amount is added to the next settlement, and the old payment request is closed. Nobody is asked for the same money twice.
- A payment marked **I paid** but not yet **Received** is left out of the new list. Saarthi reminds the receiver.
- If the receiver taps **Not received**, the amount becomes unpaid again.

Orders placed after the Sunday message go into the next settlement. A flatmate who is leaving must settle first.

---

## 5. Worked Example

Four flatmates share a flat: **Aman, Bela, Charu and Dev**. Aman is this week's buyer.

### Order 1: Aman pays ₹540

Dev asks for common groceries, plus shampoo for Charu.

| Part of the order | Amount | Aman | Bela | Charu | Dev |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Common items | ₹400 | ₹100 | ₹100 | ₹100 | ₹100 |
| Shampoo for Charu | ₹120 | – | – | ₹120 | – |
| Fees | ₹20 | ₹5 | ₹5 | ₹5 | ₹5 |
| **Share** | **₹540** | **₹105** | **₹105** | **₹225** | **₹105** |

Bela owes Aman ₹105, Charu owes Aman ₹225, and Dev owes Aman ₹105. Dev pays nothing for the shampoo.

### Order 2: Bela becomes the buyer and pays ₹200

Aman has not seen the message, so a flatmate changes the buyer to Bela. Everything in this order is common and there are no fees. Each person's share is **₹50**.

### Sunday: settle

| Flatmate | Paid to shops | Total share | Result |
| :--- | ---: | ---: | :--- |
| Aman | ₹540 | ₹155 | Gets ₹385 |
| Bela | ₹200 | ₹155 | Gets ₹45 |
| Charu | ₹0 | ₹275 | Pays ₹275 |
| Dev | ₹0 | ₹155 | Pays ₹155 |

Saarthi turns this into three payments:

- **Charu pays Aman ₹275**
- **Dev pays Aman ₹110**
- **Dev pays Bela ₹45**

Aman receives ₹385 and Bela receives ₹45, so everyone is settled.

---

The database tables behind these rules are in [System Architecture](architecture.md#database-design).
