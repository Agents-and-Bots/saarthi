# Household Inventory & Grocery Savings Engine

Managing groceries for a shared flat in India breaks down in two places: **nobody tracks what was already bought**, and **every quick-commerce order bleeds money** through platform price differences, handling charges, and impulse minimum-cart fillers.

Saarthi solves both by combining a shared **Telegram group bot**, **proactive multilingual phone calls to your cook**, a live **Household Inventory Ledger**, parallel **Zepto + Swiggy Instamart MCP** comparison, and a **non-perishable fee-avoidance cart optimizer**.

---

## 1. Flatmate Onboarding & Shared Inventory Ledger

When Saarthi is added to a flat's **Telegram group chat**:
- All flatmates onboard in a quick interactive flow — establishing the exact **household member count** (for accurate quantity scaling), optional brand/quality preferences (e.g., *Aashirvaad atta*, *Amul milk*), and each person's preferred language.
- Every order completed through Saarthi automatically updates the **Household Inventory Ledger** with:
  - Item name, pack size, and quantity
  - Purchase date and who ordered it
  - Expected depletion window scaled to the number of onboarded flatmates

Because Saarthi knows what is currently stocked in the flat, it prevents accidental double-buying across both cook requests and roommate chat messages.

---

## 2. Cook-Initiated Check-Ins & Live Inventory Cross-Check

There is no fixed calling schedule — whenever supplies run low in the kitchen, your cook either **calls Saarthi** (inbound **Sarvam Voice Agents / Samvaad** call) or **sends a regional voice message in Telegram**:

1. **Natural Regional Conversation:** Saarthi listens and responds in the cook's preferred language (Hindi, Marathi, Tamil, Telugu, Bengali, Kannada, Malayalam, Gujarati, Punjabi, Odia, Assamese, or English).
2. **Real-Time Inventory Check:** As the cook lists items, Saarthi queries the **Household Inventory Ledger** live.
3. **Instant Feedback to the Cook:** If the cook asks for an item the flatmates recently bought, Saarthi tells the cook right away in their regional language (on the call, or as a regional reply in chat):
   > *"Didi, 2 litre sarson ka tel abhi 3 din pehle hi mangwaya tha — ek baar upar wale cabinet mein check kar lijiye. Kya aapko refined oil chahiye tha?"*
4. **Clean Refill List:** Only genuinely needed items move forward — saving money immediately by preventing duplicate purchases and pantry waste.

---

## 3. Direct Flatmate Ordering from Telegram (Any Language)

Flatmates don't have to wait for a cook call to order groceries:
- Any onboarded flatmate can message or send a voice note directly in the **Telegram group chat** in **any language** at any point (*"Bhai coffee aur 2 brown bread add kar do"*, *"Add curd and eggs"*, *"Doodh aur poha mangwana hai"*).
- **Saaras v4** transcribes any voice message, and **Sarvam-105B** checks the **Household Inventory Ledger** first (warning the group if another flatmate just bought the same item yesterday).
- The requested items enter the exact same dual-MCP comparison, fee-avoidance, and confirmation flow.

---

## 4. Dual MCP Comparison (`Zepto MCP` vs. `Swiggy Instamart MCP`)

For every refill list (whether from the cook call, a flatmate's Telegram message, or a combined flat cart), Saarthi queries **Zepto MCP** and **Swiggy Instamart MCP (`mcp.swiggy.com/im`)** in parallel:

- **Household-Size Quantity Scaling:** Converts vague requests (*"atta aur tamatar"*) into right-sized packs based on the number of onboarded flatmates (e.g., 5 kg atta for 2 flatmates vs. 10 kg for 4 flatmates).
- **Per-Unit Price Normalization:** Compares ₹/kg or ₹/L across pack sizes so smaller discounted packs don't hide higher unit costs.
- **Active Deals & Coupons:** Automatically discovers and applies eligible platform coupons and bundle offers.
- **True Checkout Math:** Compares the **real final payable amount** — item prices plus delivery fees, handling charges, small-cart fees, and surge charges — rather than raw catalog prices.

---

## 5. Non-Perishable Fee-Avoidance Cart Filler

Quick-commerce platforms frequently tack on **extra delivery fees, small-cart fees, or handling surcharges** when a cart falls slightly short of a threshold. Most shoppers either swallow the ₹35–₹60 fee or toss in impulse snacks they didn't need.

Saarthi turns that fee structure into genuine savings:
1. After comparing both MCP carts, Saarthi checks whether the winning cart still carries avoidable **delivery, small-cart, or handling charges** (or sits just below a net-positive coupon threshold).
2. If so, Saarthi checks the flat's **Recurring Non-Perishable Pantry List** (staples the flat always uses that won't spoil: salt, dal, detergent, dishwash liquid, tea, poha, spices, tissue rolls) and filters out anything already overstocked in the Inventory Ledger.
3. Saarthi adds the smallest useful **non-perishable staple** that waives the fee or unlocks the coupon — turning deadweight fees into real household value.
4. During confirmation, Saarthi highlights the exact math clearly (*"Adding ₹55 dishwash gel waives the ₹35 delivery/handling fee — net effective cost is ₹20 for something you'll need next week"*), and lets the flatmate keep or remove it.

---

## 6. Final Confirmation Call (In the Roommate's Language) & Payment

Saarthi handles all intermediate steps first (talking to the cook about recently ordered items, comparing both MCP carts, and adding a non-perishable filler if handling/delivery fees apply). Only when **final confirmation** is ready:
1. **Brief Roommate Voice Call (Samvaad):** Saarthi calls the roommate in **that roommate's preferred language** to confirm:
   - What was requested (and what was skipped because it's already in inventory).
   - Which platform won (**Zepto** vs. **Swiggy Instamart**) and exact rupee savings.
   - Any **non-perishable filler item** added to eliminate delivery/handling fees, plus optional cost-vs-quality brand swaps.
   - Live mid-call edits are supported (*"Keep Aashirvaad atta, drop the tomatoes, keep the dishwash gel filler"*).
2. **Checkout & Payment:** Once confirmed on the call, Saarthi places the order through **Indus Cowork** or sends a clean one-tap payment/checkout link in the **Telegram group chat**.
3. **Automatic Ledger Sync:** Once payment completes, Saarthi posts a compact summary in the Telegram group and updates both the **Household Inventory Ledger** and the **Savings Ledger**.

---

## End-to-End Walkthroughs

### Walkthrough A: Cook-Initiated Call with Duplicate Catch & Fee-Avoidance Filler

1. **5:00 PM (Cook Calls Saarthi via Samvaad — Hindi):**
   > **Cook:** *"Namaste, sarson ka tel, atta aur tamatar khatam ho gaye hain."*
   > **Saarthi (live inventory check):** *"Didi, 2 litre sarson ka tel abhi 3 din pehle hi aaya tha — upar wale shelf mein check kar lijiye! Atta aur tamatar main note kar leti hoon."*
   > **Cook:** *"Haan mil gaya! Bas atta aur tamatar mangwa dijiye."*
2. **5:02 PM (Dual MCP Comparison — 4 Flatmates):**
   - **Zepto Cart:** ₹465 (incl. ₹35 delivery/handling)
   - **Swiggy Instamart Cart:** ₹405 (incl. ₹35 handling/delivery; free delivery starts at ₹450)
   - **Fee-Avoidance Filler:** Adds **1 pack Vim Dishwash Gel (₹65)** from the flat's recurring non-perishable list -> waives ₹35 fee; total becomes **₹435** (getting ₹65 of needed household supply for ₹30 net).
3. **5:03 PM (Samvaad Confirmation Call to Flatmate — Hinglish):**
   > **Saarthi:** *"Hey! Talked to Sunita — stopped a duplicate mustard oil order since we bought 2 L three days ago. For atta and tomatoes, Swiggy Instamart is ₹60 cheaper than Zepto. I also added ₹65 dishwash gel to waive the ₹35 handling fee, bringing the total to ₹435. Should I send the Telegram pay link?"*
   > **Flatmate:** *"Perfect, send it."*
4. **5:04 PM (Telegram Group):** One-tap payment link posted; after payment, atta, tomatoes, and dishwash gel are logged to the **Household Inventory Ledger** with **₹395 saved** (₹300 duplicate oil prevented + ₹60 platform savings + ₹35 fee avoided).

### Walkthrough B: Flatmate Multilingual Group Chat Order

1. **9:15 PM (Flatmate sends a Tamil / Hinglish voice note in Telegram):** *"Add 2 packs of brown bread, eggs, and coffee."*
2. **9:16 PM (Saarthi in Telegram):** Confirms none of those are in recent inventory, compares **Zepto MCP** vs. **Swiggy Instamart MCP**, finds Zepto ₹48 cheaper with no extra handling fee, and asks to confirm in the flatmate's language.
3. **9:17 PM (Flatmate confirms & pays):** Order placed via **Indus Cowork** / Telegram payment link, and all 3 items are automatically logged to the shared flat inventory.
