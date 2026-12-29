# Roles, Telegram Experience & Savings

Saarthi should make shared groceries easy for everyone. The flatmates and Saarthi share one **Telegram group**. The cook has a **private chat** with Saarthi and is not in the group. Nobody needs another app, and there are no phone calls. (A short overview page is live at [saarthi-five-beta.vercel.app](https://saarthi-five-beta.vercel.app), built from [`web/`](../web/index.html).)

---

## How Saarthi Behaves in Chat

- **One shared place for flatmates:** all flatmates can see what was ordered, who it was for, how much was saved and who owes what.
- **Any supported language:** everyone can type or send voice notes in the language they prefer.
- **Short messages:** each cart or summary should fit on one phone screen.
- **Buttons for simple answers:** common or personal, place order, change buyer, approve a split, I paid, received.
- **One question for several items:** Saarthi does not send a separate message for each unclear item. If a flatmate has not answered "common or personal?" yet and asks for something else that is unclear, the new question names all their unclear items, and the buttons of the older one stop working. Items from the cook keep one question for each message, because any flatmate can answer it.
- **One cart for quick messages:** if several messages come right after each other in the group, Saarthi reads them one by one, asks its questions, and posts one cart after the last one. In a busy group it posts a cart after about 30 seconds anyway.
- **Tag the right person:** when Saarthi needs an answer from one person, it tags them. Only that person's tap counts.
- **Silent, unless it is needed:** Saarthi does not answer normal chat in the group. If someone tags it or replies to its message, it always answers. In the cook's private chat, it answers every message.
- **Follow-ups are understood:** Saarthi remembers the last few messages of a chat for up to an hour, so *"make it 2"* or *"yes"* is enough. It never does an earlier request again.
- **Show that it is working:** Telegram shows "typing…" for as long as Saarthi works on a message, a slow button or a slow command, also between two messages. In normal group chat it only starts when Saarthi has found a request.
- **No secrets in chat:** passwords and one-time codes are typed only on the shop's own page.

---

## Roles

| Role | Who it is |
| :--- | :--- |
| **Flatmate** | Anyone who has joined the flat on Saarthi. |
| **Admin** | A flatmate who also manages the setup. This is the first person to join who is also an admin of the Telegram group. |
| **This week's buyer** | The flatmate whose shop accounts are used and who pays the shop. This role changes every week. |
| **Cook** | Requests groceries in a private chat with Saarthi. Is not in the group, does not see the costs, and cannot place orders or change the buyer. |

The admin and the buyer are also flatmates, so they can do everything a flatmate can.

### Who can do what

| Action | Flatmate | Admin | This week's buyer | Cook |
| :--- | :---: | :---: | :---: | :---: |
| Ask for groceries by text or voice note | Yes | Yes | Yes | Yes |
| Answer a recent-order question about their request | Yes | Yes | Yes | Yes |
| Add items to an open cart | Yes | Yes | Yes | Yes |
| Mark items as common or personal | Yes | Yes | Yes | No* |
| Remove an item from the open cart | Yes | Yes | Yes | Only their own request |
| Remove the extra item added to avoid a fee | Yes | Yes | Yes | No |
| Give the final yes and pay the shop | No | No | **Yes** | No |
| Change the buyer | Yes | Yes | Yes | No |
| Approve or correct a split | Yes | Yes | Yes | No |
| Connect their own Zepto and Swiggy accounts | Yes | Yes | Yes | No |
| See the stock | Yes | Yes | Yes | Yes |
| See savings, splits and settlements | Yes | Yes | Yes | No |
| Ask Saarthi something | Yes | Yes | Yes | Yes, but not about money |
| Add the first cook and manage the regular items list | No | Yes | No | No |
| Suggest a new cook, and approve or refuse one | Yes | Yes | Yes | No |
| Start again with `/reset` | Yes | Yes | Yes | Only their private chat |

*\*The cook can say that an item is for a certain flatmate. That person is tagged in the group and can correct it.*

If the admin is also this week's buyer, they have both sets of permissions.

---

## Setting Up the Flat

1. **Add Saarthi to the group.** A flatmate adds the bot and makes it a group admin, so it can read requests. This also lets Saarthi post in the group. Until it is an admin, Telegram hides normal messages and tags from it. Saarthi then says so in a separate message, repeats it after every command, and confirms when it has become an admin.
2. **Flatmates join.** Each person taps **Join** in the group. They choose a language and any preferred brands.
3. **Connect shop accounts.** Each flatmate sends `/connect` (or taps **Connect**) in the group, signs in on the shop's own page and confirms the connected account. On the computer running Saarthi, Zepto finishes automatically with 0 clicks. On a phone, open the `/connect` link, sign in with phone + OTP, copy the final `http://localhost:8787/callback?...` URL from the browser address bar, and send it privately to Saarthi (or via `/finishconnect <url>`). Then choose the flat's delivery address.
4. **Add the cook.** The admin sends `/cook` and forwards the one-time link to the cook. The cook taps **Start** and chooses a language. Saarthi asks *"Is this your cook?"* in the group, and the admin confirms.
5. **Check the buyer order and regular items.** Saarthi shows who buys in which week, and a starter list of regular items that will not spoil.

A flatmate without a connected shop account can still order and share costs, but cannot be the buyer. Saarthi skips their turn and tells the group.

---

## Starting Again With `/reset`

This command is for testing. If a conversation went wrong, any flatmate sends `/reset` in the group. There is no confirmation button.

| | What happens |
| :--- | :--- |
| **Cleared** | The recent conversation of the group and of the cook's private chat, the open list with its items and questions, a list whose order nobody has paid, and news that Telegram still refuses |
| **Kept** | Flatmates, the cook, the buyer, shop accounts, stock, regular items, every order, splits, savings and debts |

> Reset done. I have forgotten our conversation and closed the open list. Flatmates, stock, past orders and money records are unchanged. What do you need?

- If an order is not paid yet, its list is closed too, and its items can be asked for again without a question. Saarthi names the order in the answer:

  > The order of Aman for ₹284 is not paid. Please do not pay its old link. If somebody pays it anyway, I will say it here.

- After that, the group hears nothing more about the payment link, or that nobody has paid. It still hears if the order was paid after all, was paid with another total, or is not clear. If it was not clear, the group also hears how it ended.
- If it is not clear whether an order exists, `/reset` does not touch it. Saarthi names it in the answer, still follows it, and still asks before the same items are bought again.
- A split that waits for an approval still stops the next order. Saarthi says so in the answer.
- Stock is kept, so Saarthi still asks about items that were bought recently.
- If the cook had asked for something on the closed list, Saarthi asks them in the private chat to say again what is needed.
- Buttons under older messages about the closed list do nothing any more.
- If the cook sends `/reset` in the private chat, Saarthi only forgets that conversation. The list does not change.

---

## Example Messages

**What Saarthi avoids:**
> *"Zepto has 14 atta options starting at ₹219... Swiggy Instamart has 11 atta options starting at ₹225... Delivery fee is ₹25, handling fee is ₹10..."*

**What Saarthi sends:**

1. **Question to the cook (private chat, text and voice note):**
   > Didi, 2 litre sarson ka tel 3 din pehle hi aaya tha. Ek baar check kar lijiye. Kya phir bhi chahiye?
   >
   > `[Mil gaya]` `[Haan, chahiye]`

2. **Common or personal question (group):**
   > Dev, are these common or personal?
   > **Bread, eggs, coffee**
   >
   > `[Common]` `[Mine]` `[For someone else]`

3. **Open cart (group):**
   > **Zepto cart: ₹540**
   > Compared with Swiggy Instamart: ₹588 (Zepto saves ₹48).
   > - **Common:** bread, eggs, coffee – ₹400
   > - **Personal, @Charu:** shampoo – ₹120
   > - **Fees:** ₹20
   >
   > Does anyone want to add something? If not, the buyer can tap Place order now. This week's buyer: **Aman**
   >
   > `[Place order]` `[Change buyer]` `[Not mine]`

   If Swiggy Instamart fails or times out (including post-auth HTTP 403), the comparison line is replaced by one concise fallback notice — *"Swiggy Instamart didn't respond, so I've prepared the cart with Zepto."* — and checkout completes cleanly via Zepto MCP.

   Saarthi accepts **Place order** only from the buyer and **Not mine** only from the person tagged. Any flatmate can tap **Change buyer** at any time. Nobody has to wait for a certain time before the buyer taps.

   If some items still wait for an answer or were not found, the cart says that they are not part of this order. If nothing can be ordered yet, there is no **Place order** button, and the cart says what helps:
   > Nothing on this list can be ordered yet.
   > Please say if milk is common or personal.
   > I could not find amul gold, please ask for it with another name. This week's buyer: **Aman**

   While ordering is switched off, the button is **Confirm order** instead of **Place order**. Only the buyer can tap it. It closes the list, and nothing is ordered or paid:
   > Aman confirmed this list: bread, eggs, ₹150. Ordering is switched off, so nothing was ordered or paid.

4. **Order placed (group):**
   > **Order placed. Aman paid ₹540.**
   > - **Common:** bread, eggs, coffee
   > - **Personal, Charu:** shampoo
   >
   > Aman ₹105 · Bela ₹105 · Charu ₹225 · Dev ₹105
   >
   > Is this split right? Nobody owes anything until a flatmate approves it.
   >
   > `[Approve]` `[Change]`

   After a tap: **Dev approved the split.**

5. **New buyer (group, Monday):**
   > **This week's buyer is Bela.** Orders will use Bela's Zepto and Swiggy accounts.

6. **Weekend settlement (group, Sunday):**
   > **Time to settle**
   > - Charu pays Aman **₹275**
   > - Dev pays Aman **₹110**
   > - Dev pays Bela **₹45**
   >
   > `[I paid]`

7. **Weekly savings (group, Sunday):**
   > **Saved this week: ₹1,045**
   > - Repeat purchases avoided: ₹480
   > - Cheaper shop and coupons: ₹390
   > - Fees avoided: ₹175

8. **Answer to a question (group, when tagged):**
   > **Dev:** *@Saarthi which address is set?*
   >
   > Orders go to **Home**, from Aman's account. To change it, Aman can send `/connect`.

9. **A new cook (group):**
   > Bela suggested a new cook: **Sunita**, instead of **Didi**. Every flatmate must approve.
   >
   > Approved: Bela, Dev. Waiting for: Aman, Charu.
   >
   > `[Approve]` `[No]`

---

## How Savings Are Counted

| Type of saving | How it is calculated |
| :--- | :--- |
| **Cheaper shop and coupons** | The more expensive shop's total minus the chosen shop's total, for the same items and amounts, and including fees |
| **Repeat purchases avoided** | The estimated price of recently bought items that were removed after the check |
| **Fees avoided** | The fees removed by adding a useful item. The price of that item is shown separately. |

Savings are for information only. They do not change what anyone owes. Live cross-shop totals are shown on the cart whenever Swiggy responds; the Sunday summary currently records order discounts, avoided repeat purchases, and avoided fees. The rules for costs are in [Splits, Weekly Buyer & Settlement](splits-and-settlement.md).
