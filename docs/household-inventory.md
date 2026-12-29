# Household Inventory & Grocery Savings

Buying groceries for a shared flat goes wrong in three ways: **nobody remembers what was already bought**, **money is lost on price differences and extra fees**, and **nobody is sure who owes what**.

Saarthi solves these in Telegram chat. It checks recent orders, compares **Zepto** and **Swiggy Instamart**, avoids unnecessary fees, and records who pays for each item.

---

## 1. Joining and Shared Stock

**Flatmates** join in the Telegram group. Saarthi learns how many people live in the flat, which brands they prefer and which language each person uses. Each flatmate connects their own shop account with `/connect` (0-click automatic callback on the computer running Saarthi, or on a phone by copying the final `http://localhost:8787/callback?...` URL after phone + OTP login and sending it privately to Saarthi or via `/finishconnect <url>`).

**The cook** is not in the group. The cook has a private chat with Saarthi:

1. The admin sends `/cook` in the group. Saarthi posts a one-time link.
2. The admin forwards the link to the cook.
3. The cook opens it, taps **Start** and chooses a language.
4. Saarthi asks in the group: *"Sunita opened the link. Is this your cook?"* The admin taps **Yes**.

**To change the cook**, any flatmate sends `/cook`. The new person opens the link in the same way, and then **every flatmate must approve**. Until then, the old cook stays. The full rules are in [Adding and changing the cook](architecture.md#adding-and-changing-the-cook).

A person is either a flatmate or the cook, never both. The cook needs a Telegram account.

**Shared stock** is updated after every order placed through Saarthi. For each item, it stores:

- the name, pack size and quantity, always in [standard English](architecture.md#one-language-in-the-database);
- when it was bought and who ordered it;
- whether it is on the way or already in the flat;
- how long it should last for this number of flatmates;
- its owner, if it is personal.

Personal items are kept apart from flat stock. Charu's own milk does not stop the flat from ordering common milk.

---

## 2. The Cook Asks in Chat

The cook sends a **text or voice note** in the private chat with Saarthi whenever something is running low. There is no fixed time.

1. **Saarthi understands the message** in the cook's language and makes a list of items.
2. **Saarthi checks recent orders.** If something was bought recently, it asks the cook to look again:
   > *"Didi, 2 litre sarson ka tel 3 din pehle hi aaya tha. Ek baar upar wale shelf mein check kar lijiye. Kya phir bhi chahiye?"*
3. **The cook answers.**
   - If they found it, the item is removed.
   - If it is really finished, the item stays, and the cart shows that the cook checked.
4. **The confirmed list moves on** to the price comparison. Saarthi says in the group what the cook asked for, and posts the cart there. The cook does not see prices.

Saarthi replies with text and a voice note, so the cook can read or listen. Items from the cook are **common**, unless the cook names a flatmate.

---

## 3. A Flatmate Asks in the Group

Any flatmate can write or send a voice note in the group, in any supported language: *"Bhai coffee aur 2 brown bread add kar do"* or *"Add curd and eggs"*.

1. **Recent-order check:** if someone bought the same item recently, Saarthi says so and asks whether it is still needed.
2. **Common or personal check:** if the message says who the item is for, Saarthi uses that. If not, it asks with buttons. An item without an answer is not ordered.

The full rules are in [Common or Personal?](splits-and-settlement.md#1-common-or-personal)

---

## 4. Comparing Zepto and Swiggy Instamart

Saarthi checks both shops at the same time, using **this week's buyer's accounts**.

- **Right product:** the shop's search also returns things nobody asked for, such as chocolate milk for "milk". The agent marks which results really match. Code then chooses from those.
- **Right amount for the flat:** if the request gives an amount, code finds the packs that cover it. If not, "atta" becomes a suitable amount for the number of flatmates, from a small table of common items. A personal item is sized for one person.
- **Fair price:** if an amount is known, code chooses the cheapest way to cover it. Otherwise it skips products that cost more than the middle price of the matching ones, so "shampoo" does not become the most expensive bottle.
- **Preferred brands:** a preferred brand is chosen first, if it is in stock and matches.
- **Not available:** if nothing matches or there is not enough stock, the cart says so and the rest continues.
- **Nothing hidden:** the cart shows every product it charges for, with the number of packs and the price.
- **Fair price comparison:** prices are compared per kg or litre, so a small pack does not look cheaper than it is.
- **Coupons:** available coupons are included.
- **Real total:** Saarthi compares the final amount to pay, including delivery, handling and small-cart fees.

**Swiggy Instamart MCP + graceful Zepto fallback:** When `SHOP=zepto` and `SWIGGY_MCP_ENABLED=true`, Saarthi queries **Swiggy Instamart MCP** (`https://mcp.swiggy.com/im`) concurrently alongside **Zepto MCP**. If Swiggy responds, the cart shows a one-line cross-shop total comparison; if Swiggy fails or times out (including post-auth HTTP 403), Saarthi informs the group in one concise line (*"Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."*) and completes the cart cleanly via Zepto MCP. Real orders need the setting `REAL_ORDERS=true`.

**Later (not built yet):** the shop with more of the requested items is chosen, and then the one with the lower amount to pay. See [Later: Choosing Between the Two Shops](architecture.md#later-choosing-between-the-two-shops).

If the buyer has connected only one shop, Saarthi uses that shop and tells the group that no comparison was possible.

---

## 5. Avoiding Fees With a Useful Item

Shops often add a fee when a cart is just below a limit. Instead of paying it, Saarthi can suggest something the flat will use anyway and that will not spoil, such as salt, dal, detergent, dishwash gel, tea or poha.

1. Saarthi checks whether the cheaper cart has a fee that can be avoided.
2. It looks at the flat's list of regular items and skips anything already in stock.
3. It chooses the cheapest useful item that lowers the fee, but only if the item costs the flat no more than the fee it saves. For example, a ₹65 item that removes a ₹35 fee really costs ₹30, so it is fine.
4. It shows the calculation, and the flatmates can remove the item:
   > *"Adding ₹55 dishwash gel removes the ₹35 fee, so it really costs ₹20."*

The extra item is **common**. Saarthi adds one only when the order already has a common item. If flatmates add more to the cart, Saarthi checks again whether the extra item is still needed.

---

## 6. Open Cart, Final Yes and Payment

1. **The cart is posted in the group**, with the total, the savings, and which items are common or personal. Saarthi asks: *"Does anyone want to add something?"*
2. **Flatmates add or remove items in chat.** New items go through the same checks. *"Remove the milk"* or *"we don't need milk any more"* takes milk off the list, and Saarthi says who removed it. The cart is updated.
   - **A new amount changes the item, it does not add a second one.** After *"milk for everyone"*, *"make it 2 milk"* from the same person changes that milk, and Saarthi does not ask again who it is for. *"One more milk"* is added to the amount on the list. If the units do not fit, such as one packet and 2 kg, the amount stays and Saarthi asks for the total.
   - **Another person's amount:** if two people ask for the same item, the larger amount counts. A flatmate lowers it only with clear words, such as *"only 1 milk for everyone"*.
   - **A shorter name:** *"shampoo"* can mean the Dove shampoo on the list. But *"no milk today"* does not remove milk chocolate: Saarthi asks *"Do you mean milk chocolate?"*
   - **A question changes nothing:** *"do we have milk?"* does not mean that the milk is still needed.
3. **The buyer gives the final yes** by tapping **Place order**. If the buyer is busy or has not seen the message, any flatmate can [change the buyer](splits-and-settlement.md#if-the-buyer-is-busy).
4. **Saarthi checks the price once more.** If it changed, the buyer must confirm again.
5. **The buyer pays the shop.** Saarthi posts the whole ordered cart in the group, and the payment link last, with the buyer tagged. The buyer checks the cart first, and does not pay if something is wrong.
6. **After the shop confirms the order**, Saarthi updates the stock and savings, and posts each person's share in the group.
7. **A flatmate approves the split.** Until then, nobody owes anything and the next order cannot be placed. See [Approving the split](splits-and-settlement.md#approving-the-split).

---

## Walkthroughs

The flat has four flatmates: Aman, Bela, Charu and Dev. Walkthrough A is a separate example. Walkthroughs B and C happen in the same week and match the [worked example](splits-and-settlement.md#5-worked-example).

### Walkthrough A: The cook asks, and a repeat purchase is avoided

1. **5:00 PM, the cook's private chat (Hindi):**
   > **Cook (voice note):** *"Sarson ka tel, atta aur tamatar khatam ho gaye hain."*
   >
   > **Saarthi:** *"Didi, 2 litre sarson ka tel 3 din pehle hi aaya tha. Upar wale shelf mein check kar lijiye. Kya phir bhi chahiye?"*
   >
   > **Cook:** *"Haan mil gaya! Bas atta aur tamatar mangwa dijiye."*
2. **5:02 PM, price comparison:**
   - **Zepto:** ₹465, including ₹35 in fees.
   - **Swiggy Instamart:** ₹405, including ₹35 in fees. Delivery and handling are free from ₹430.
   - **Useful extra item:** dishwash gel for ₹65 brings the items from ₹370 to ₹435. The ₹35 fee is removed, so the total is **₹435**. The flat gets a ₹65 item for ₹30 more.
3. **5:03 PM, flat group:** Saarthi posts the cart and asks if anyone wants to add something. Nobody does.
4. **5:10 PM:** Aman, this week's buyer, taps **Place order** and pays using the link in the group.
5. **5:12 PM, flat group:** the shop confirms the order. Everything is common, so each flatmate's share is **₹108.75**. Bela taps **Approve**. The flat saved **₹395**: ₹300 of oil not bought twice, ₹60 from the cheaper shop and ₹35 in fees.

### Walkthrough B: A flatmate orders common and personal items

1. **Monday, 9:15 PM, flat group:**
   > **Dev:** *"Add bread, eggs and coffee. Also shampoo for Charu."*
2. **Saarthi asks:** *"Are bread, eggs and coffee common or personal?"* Dev taps **Common**. The shampoo is already marked as Charu's, and Charu is tagged.
3. **Price comparison:** Zepto costs ₹540 and Swiggy Instamart costs ₹588. Zepto is ₹48 cheaper. Its ₹20 handling fee cannot be avoided, so no extra item is added.
4. **Aman places the order and pays ₹540:** ₹400 for common items, ₹120 for the shampoo and ₹20 in fees.
5. **Saarthi posts the split:** Aman, Bela and Dev each have a share of ₹105. Charu's share is ₹225. Dev taps **Approve**.

### Walkthrough C: The buyer changes, and the flat settles

1. **Thursday, 7:00 PM:** the cook asks for vegetables and curd. Saarthi posts the cart in the group.
2. **Aman is travelling** and has not seen the message. Dev taps **Change buyer** and picks Bela.
3. **Saarthi compares again** with Bela's accounts and posts the new total of ₹200, with no fees.
4. **Bela places the order and pays.** Each person's share is ₹50, and Charu approves the split.
5. **Sunday, 10:00 AM:** Saarthi posts the settlement. Charu pays Aman ₹275, Dev pays Aman ₹110, and Dev pays Bela ₹45.
