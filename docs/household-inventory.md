# Multi-Role Household Inventory & Grocery Refilling

Running an Indian household often involves a daily game of telephone: your cook or domestic helper notices that oil, atta, or vegetables are running low, sends a voice note in a regional language, and you end up overpaying on whichever quick-commerce app you tap during a busy afternoon.

Saarthi turns this into a structured, two-role workflow that speaks your helper's language, scales quantities to your household size, compares **Zepto** and **Swiggy Instamart** automatically, and confirms cost-vs-quality trade-offs with you in under 30 seconds.

---

## Two-Role Household Model

Saarthi separates household communication into two distinct WhatsApp roles:

| Role | Primary Interaction | Permissions |
| :--- | :--- | :--- |
| **Owner / Admin** | WhatsApp + Sarvam Voice confirmation calls | Sets household member count, budget & quality rules, reviews carts, approves orders, completes payment. |
| **Helper / Cook** | WhatsApp regional voice memos (or short texts) | Reports low-stock items and kitchen needs in any Indian language. Cannot view finances or place orders. |

---

## Step-by-Step Refill Pipeline

### 1. Regional Voice Memo Ingestion (Saaras v4)
Your cook or helper simply opens WhatsApp and sends a voice note in their natural language — Hindi, Marathi, Tamil, Telugu, Bengali, Kannada, Gujarati, or code-mixed Hinglish:

> *"Didi, aata khatam ho gaya hai, sarson ka tel aur tamatar bhi mangwana hai. Kal subah ke liye doodh aur bread bhi nahi hai."*

**Saaras v4** transcribes the audio accurately (even with kitchen background noise and regional dialects), and Saarthi extracts structured refill intents:
- Staple items (`whole wheat atta`, `mustard oil`)
- Fresh produce (`tomatoes`)
- Urgent next-morning items (`milk`, `bread`)

Saarthi immediately replies to the Helper in their own language with a warm, simple acknowledgment (*"Theek hai, list note kar li hai — admin ko confirm karne bhej diya hai"*).

---

### 2. Household-Size Quantity Scaling
Helpers rarely specify exact gram weights or pack counts. Saarthi checks the household's configured member count (or asks the Owner quickly on WhatsApp if guests are over or the count isn't set yet):
- **2-member household:** 5 kg atta, 1 L mustard oil, 500 g tomatoes, 500 ml milk, 1 loaf bread.
- **5-member household:** 10 kg atta, 2 L mustard oil, 1 kg tomatoes, 2 L milk, 2 loaves bread.

This prevents both wasteful over-ordering of perishables and paying repeat delivery fees for undersized packs.

---

### 3. Cross-Platform Comparison (Zepto MCP + Swiggy Instamart MCP)
Saarthi queries **Zepto MCP** and **Swiggy Instamart MCP (`mcp.swiggy.com/im`)** in parallel to build an apples-to-apples comparison:

- **Per-Unit Price Normalization:** Compares ₹/kg or ₹/L across pack sizes so a misleading discount on a smaller pack never fools the cart.
- **Deals & Coupons:** Discovers active platform coupons, bank/wallet offers, and bundle deals automatically.
- **True Checkout Total:** Includes delivery fees, small-cart fees, handling charges, and surge fees — not just raw item MRP.
- **Single-Cart vs. Split-Cart Math:** Defaults to the cheapest single platform; only suggests splitting a cart across Zepto and Swiggy Instamart if the net savings *after* paying two sets of delivery/handling fees still beat a single-cart checkout.
- **Signal, Not Noise:** Strips away sponsored listings and irrelevant variants, surfacing only the optimal cart and 1–2 meaningful brand/quality swaps.

---

### 4. Cost vs. Quality Voice Confirmation (Sarvam Voice Agents)
Once the cart is ready, a **Sarvam Voice Agent** calls the Owner/Admin to confirm like a real person:
- States the total item count, winning platform, final checkout price, and total savings.
- Highlights only the **meaningful cost-vs-quality trade-offs** (e.g., branded vs. store-brand staples, organic vs. regular produce, or switching pack size to unlock a ₹100 coupon).
- Lets the Owner tweak the cart naturally by voice (*"Keep Aashirvaad for atta, swap bread to brown bread, and drop the tomatoes — I'll pick them up fresh"*).

---

### 5. Order Execution & Payment
Once confirmed on the call, Saarthi completes the order through your preferred path:
- **Indus Cowork Execution:** Places the finalized cart directly on the selected platform via Indus Cowork workflow execution.
- **WhatsApp Payment Interface:** Sends a single, verified payment/checkout link right inside your WhatsApp chat so you authorize the final payment in one tap.

---

## Example Walkthrough

1. **5:10 PM (Helper Voice Note — Hindi):** *"Atta, mustard oil, tomatoes, milk, and bread are finished."*
2. **5:11 PM (Saarthi Background Comparison — 3 Household Members):**
   - **Zepto Cart Total:** ₹1,085 (incl. ₹29 handling/delivery)
   - **Swiggy Instamart Cart Total:** ₹940 (after ₹100 coupon + ₹19 handling)
   - **Optional Swap Identified:** Switching to a 5 kg store-brand chakki atta saves an extra ₹45.
3. **5:12 PM (Sarvam Voice Call to Owner):**
   > **Saarthi:** *"Hey! Sunita sent a refill note for atta, mustard oil, tomatoes, milk, and bread — scaled for 3 people. Swiggy Instamart comes out ₹145 cheaper than Zepto at ₹940 after coupon. One option: switching from Aashirvaad to store-brand atta saves another ₹45, or should we stick with Aashirvaad?"*
   >
   > **Owner:** *"Stick with Aashirvaad, and make the bread whole wheat."*
   >
   > **Saarthi:** *"Got it — Aashirvaad atta and whole wheat bread. Final total is ₹948 on Swiggy Instamart. Placing via Indus Cowork or should I send the WhatsApp payment link?"*
   >
   > **Owner:** *"Send the WhatsApp pay link."*
4. **5:13 PM (WhatsApp):** Compact 5-line cart summary + one-tap payment button + **₹145 saved** logged to the Savings Ledger.
