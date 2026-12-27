# Roles, Telegram UX & Savings Model

Saarthi is built around a simple principle: **saving money in a shared flat should feel effortless for everyone — flatmates and cook alike.** Instead of forcing everyone onto another household app, Saarthi lives inside one **Telegram group chat** for the flatmates and connects to your cook over **natural phone calls**.

---

## Telegram Group-First Philosophy

- **One Shared Source of Truth:** Every onboarded flatmate sees what was ordered, what is currently in stock, which platform won, and how much the flat saved — eliminating *"Wait, didn't you buy milk yesterday?"* moments.
- **Any Language, Any Time:** Flatmates can type or send voice notes in Hindi, English, Hinglish, Marathi, Tamil, Telugu, Bengali, Kannada, or any supported language at any point without toggling settings. The cook speaks in their native language on every call.
- **Signal Over Noise:** Every Telegram card fits cleanly on one phone screen — showing only the winning cart, rupee savings, any duplicate items caught, any non-perishable filler added to dodge handling fees, and a one-tap confirmation or payment action.
- **Voice for Fast Decisions, Chat for Receipts:** Quick cost-vs-quality trade-offs and cook kitchen checks happen over brief, natural Samvaad phone calls; itemized receipts, inventory updates, and payment links live cleanly in the Telegram group.

---

## Role Matrix & Permissions

| Capability | Flatmate | Household Admin | Cook / Helper |
| :--- | :---: | :---: | :---: |
| Onboard into flat's Telegram group | Yes | Yes | No |
| Add items & trigger orders from Telegram (any language) | Yes | Yes | No |
| Call Saarthi or send regional voice notes for refills | Yes (chat) | Yes (chat) | Yes (inbound call or chat) |
| Hear live feedback when an item was recently bought | Yes (in chat) | Yes (in chat) | Yes (on call or chat) |
| Receive Samvaad final confirmation call (in their language) | Yes | Yes | No |
| Approve carts, non-perishable fillers & complete payment | Yes | Yes | No |
| Manage cook contact, MCP links & recurring pantry list | No | Yes | No |
| View shared Household Inventory & Savings Ledger | Yes | Yes | No |

---

## Flat Onboarding Flow (Under 3 Minutes on Telegram)

1. **Add Saarthi to the Flat's Telegram Group:** Create or open your flat's Telegram group and add the Saarthi bot.
2. **Onboard Flatmates:** Each flatmate runs `/join [language] [phone]` (or introduces themselves in any language). Saarthi automatically sets the **household member count**, preferred call language, and any brand/dietary rules.
3. **Register the Cook:** The Household Admin shares the cook's phone number, preferred regional language, and optional Telegram ID so the cook can either call Saarthi or send regional voice notes in chat anytime.
4. **Link Quick-Commerce MCPs & Pantry List:** Connect **Zepto MCP** and **Swiggy Instamart MCP** accounts, and confirm a starter list of **recurring non-perishable staples** (salt, dal, detergent, dishwash liquid, tea, poha, spices) that Saarthi can use to avoid delivery and handling fees.

---

## Message Design: Signal vs. Noise

**What Saarthi avoids:**
> *"Zepto has 14 atta options starting at ₹219... Swiggy Instamart has 11 atta options starting at ₹225... Delivery fee is ₹25, handling fee is ₹10..."*

**What Saarthi posts in the Telegram group:**

1. **Cook Check-In & Duplicate Catch Card:**
   > **Kitchen Check-In Complete (Sunita Didi)**
   > - **Skipped (already in stock):** Mustard Oil 2 L *(delivered 3 days ago — informed Didi on call)*
   > - **Needed:** Whole Wheat Atta (5 kg), Tomatoes (1 kg)
   > - Comparing Zepto vs. Swiggy Instamart now...

2. **Cart Confirmation & Payment Card:**
   > **Swiggy Instamart Cart — ₹435 (Saved ₹395 total)**
   > - 3 items scaled for 4 flatmates: Aashirvaad Atta 5 kg, Tomatoes 1 kg, **+ Vim Dishwash Gel ₹65 *(non-perishable filler — waived ₹35 delivery/handling fee)***
   > - Platform savings: ₹60 cheaper than Zepto · Duplicate avoided: ₹300
   > - `[Confirm & Pay ₹435]`

3. **Weekly Flat Savings Recap:**
   > **Weekly Saarthi Recap — Flat 402**
   > - Duplicate orders prevented (inventory check): **₹480 saved**
   > - Zepto vs. Swiggy Instamart price & coupon wins: **₹390 saved**
   > - Delivery & handling fees avoided via non-perishable fillers: **₹175 saved**
   > - **Total saved this week: ₹1,045**

---

## The Three-Bucket Savings Ledger

Every completed order transparently logs savings across three concrete buckets:

| Savings Bucket | How It Is Calculated |
| :--- | :--- |
| **1. Cross-Platform & Coupon Savings** | `Higher MCP Cart Total (incl. fees) − Confirmed Winning MCP Cart Total (after coupons)` |
| **2. Duplicate-Prevention Savings** | Estimated cost of recently bought items caught during cook calls or flatmate chat checks and removed before ordering |
| **3. Fee-Avoidance Savings** | Delivery, small-cart, and handling fees waived by adding a needed non-perishable staple instead of paying deadweight surcharges |
