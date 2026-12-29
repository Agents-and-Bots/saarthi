# Splits, Weekly Buyer & Settlement

One flatmate pays the shop for each order. This document explains how Saarthi decides who pays the shop, what each flatmate owes, and how everyone settles on the weekend.

**In short:** common items are split equally, a personal item is paid for by the person it is for, a flatmate approves each split, and the flat settles every Sunday.

---

## 1. Common or Personal?

Every item is one of two types:

- **Common:** for the whole flat. All active flatmates pay an equal share.
- **Personal:** for one flatmate. Only that person pays.

This check is a **fixed step in the code**. An item without an answer cannot be ordered.

Saarthi trusts what the agent understood, unless the message disagrees with it. The exact rule is in [Agent Design](architecture.md#agent-design). Mistakes can be corrected in the cart, and again [before the split is saved](#approving-the-split).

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
- Only the flatmate who asked for the item can answer. If the cook asked for it, any flatmate can answer.
- An unanswered item does not block the other items.
- Any flatmate can correct a wrong mark until the buyer places the order, for example by writing *"The bread is mine"*.

### Ordering for someone else

Dev writes: *"Add shampoo for Charu."* **Charu owes the money, not Dev**, because the shampoo is for Charu.

Charu is tagged in the cart and can tap **Not mine** before the order is placed. The item then goes back to "not decided", and Saarthi asks Dev again.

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

### Approving the split

After the shop confirms an order, Saarthi posts the split and asks if it is right. **Nobody owes anything until a flatmate approves it.**

- **Any flatmate** can tap **Approve**, also the buyer. One tap is enough. The cook does not see the split.
- If an item is marked wrongly, any flatmate taps **Change**, picks the item, and chooses **Common** or a flatmate. Saarthi calculates the split again, posts it, and says who changed what. It then waits for a new approval.
- An approval counts only for the split that the message shows. If the split has changed since then, the old button does nothing.
- **Until the split is approved, the next order cannot be placed.** People can still add items to the open cart. If the buyer taps **Place order**, Saarthi shows the waiting split again.
- After the approval, Saarthi says who approved it, and the split is final.
- A split still includes the people who were active when the order was placed, even if someone joins or leaves before the approval.
- If only the buyer has to pay, for example for their own personal order, nobody owes anything. Then no approval is needed. But after a correction, an approval is always needed, so that a wrong tap can still be fixed.

On Sunday, a split that nobody has approved is **left out** of the settlement, and Saarthi reminds the group. It counts in the next settlement after its approval. Nobody who was active when the order was placed can leave the flat before it is approved, because a correction could still give them a share.

### Refunds and missing items

A refund goes to the people who paid for that item. Saarthi **adds a refund entry** and never changes the old one. If an order is cancelled, its whole split is reversed in the same way.

If a refund arrives before the split is approved, Saarthi posts the split again with the lower amounts. If the whole order is cancelled before that, there is nothing left to approve.

---

## 3. This Week's Buyer

Each week, one flatmate is the **buyer**. Saarthi uses that person's connected Zepto MCP account to build the cart and generate the payment link (while querying Swiggy Instamart MCP alongside Zepto for comparison, falling back cleanly to Zepto if Swiggy does not respond), and they pay the shop. The turn then passes to the next flatmate, so the same person does not always pay first.

- Turns follow the order in which flatmates joined.
- A new turn starts on **Monday at 00:00 India time**.
- A cart that is already open stays with its original buyer when the week changes.
- When a turn starts, Saarthi checks the new buyer's shop logins and the flat's delivery address. If something is missing, it tags them in the group.

Each flatmate connects **their own** accounts. Passwords are never shared, and nobody can spend from another person's account.

### If the buyer is busy

**Any flatmate can change the buyer, at any time.** The current buyer does not need to do anything, because they may not have seen the message.

A flatmate taps **Change buyer** and picks themselves or another flatmate with a connected shop account. Saarthi tags the new buyer and shows in the group who made the change.

After a change:

1. Open carts are compared again with the new buyer's accounts, because prices and coupons can differ.
2. The new buyer must give their own final yes. Being picked never spends their money.
3. The new buyer continues until the week ends, or until someone changes it again.
4. Next week's turn does not change.

An order that is already being paid for or has been placed stays with the person who placed it.

---

## 4. Weekend Settlement

Every **Sunday at 10:00**, Saarthi posts who should pay whom.

1. **Add up** what each flatmate owes and is owed, from all approved splits.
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

A flatmate approves both splits.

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
