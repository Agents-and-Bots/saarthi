# Roles, Telegram Experience & Savings

The cook speaks privately with Saarthi. Flatmates share their own Telegram group for shopping, review and settlement. Both routes serve the same household.

## Setting up the flat

1. A flatmate adds Saarthi to the flatmates' group. Flatmates tap **Join**. The first joining Telegram group admin becomes the Saarthi admin.
2. Each person chooses a language and any brand preferences. Collect call details and consent privately. Each flatmate connects their own Zepto and Swiggy Instamart accounts on the providers' sign-in pages and selects the flat's address. Keep passwords and verification codes out of chat.
3. The admin creates a single-use household invitation and shares it privately with the cook. The cook opens the bot, starts a private conversation and confirms their preferred language and call details. The admin confirms the link. The invitation grants no group membership.
4. Review the buyer rotation, shared staples and monthly allowance for early purchases. The [demo purchase history](household-inventory.md#demo-history) is prepared manually before the demo. No historical account import is required.

A flatmate without a connected shop can request groceries and share costs. Skip them in the buyer rotation until they connect an account. If a cook link is revoked, stop routing requests and calls for that household through it.

## Permissions

| Action | Who can do it |
| --- | --- |
| Request kitchen items and correct the list privately | Linked cook |
| Tag the bot, edit a draft or remove an extra staple | Joined flatmates |
| Correct a personal assignment with **Not mine** | The named flatmate |
| Manage cook linking and regular staples | Household admin |
| Change an unavailable buyer before checkout | Any joined flatmate |
| Approve the current version and complete shop checkout | Current buyer only |
| Report **Order placed** after checkout | Any joined flatmate who knows the outcome |
| See group drafts, purchases, savings, shares and settlements | Flatmates only |

Admin and buyer are additional responsibilities of flatmates. The cook has no access to the group, its personal stock, account details or financial records. Validate both the person and the household on each button tap.

## Cook request

The cook sends a private voice note asking for mustard oil, atta and tomatoes. If records show recent oil delivery, Saarthi calls in the cook's language.

> Didi, do litre sarson ka tel teen din pehle aaya tha. Ek baar dekh lengi? Abhi aur chahiye?

If the cook finds the oil, leave it out. If it ran out, keep it. Process new items mentioned on the call. A clear request with no stock conflict goes straight to comparison without a cook call.

## Flatmate request

> **Dev** — @Saarthi add bread, eggs and coffee. Also shampoo for Charu.
>
> **Saarthi** — Dev, who are the bread, eggs and coffee for?
>
> `[Common]` `[Mine]` `[For someone else]`

Tag Charu on her item so she can correct it. Ask one combined question for unclear items. Keep the cook out of the entire flow.

## Group review and checkout

### 6:30 PM · Draft published

> **Kitchen restock · Review until 7:30 PM**
>
> Swiggy Instamart ₹455 · Zepto ₹480 for the same basket
>
> Shared groceries ₹400 · Suggested poha ₹55
>
> Poha usually lasts a week. You last bought it six days ago. Adding it removes ₹35 in fees and costs ₹20 more today.
>
> Buyer @Aman
>
> `[Add items]` `[Remove poha]` `[Change buyer]`

Call Aman once with the summary. If he cannot take the order, let a flatmate volunteer or [select another buyer](splits-and-settlement.md#if-the-buyer-is-busy). Refresh both quotes using the new buyer's accounts.

### 6:45 PM · A flatmate adds milk

> **Updated cart · Review until 7:30 PM**
>
> Added ₹56 shared milk. That clears the delivery threshold, so I removed the suggested poha.
>
> Swiggy Instamart ₹456 · Zepto ₹470

Edit the same card. Skip another summary call. The [worked example](household-inventory.md#worked-example-with-an-edit) explains the numbers.

### 7:30 PM · Final call

Refresh the quote and call the current buyer for final approval even if nobody made an edit. If the buyer misses the call, leave the cart pending and offer handover. On approval, make the shop cart available to that buyer.

> **Cart ready · Swiggy Instamart · ₹456 estimated**
>
> @Aman, review the cart and pay in the shop app. Once ordered, someone in the flat can confirm here.
>
> `[Open shop cart]` `[Order placed]` `[Cancelled]`

**Open shop cart** is buyer-only. Keep **Order placed** available even if someone remembers days later. **Cancelled** reports that checkout was abandoned. It cannot cancel a shop order. Only show a confirmed receipt when the shop details match. Otherwise label the recorded draft unverified.

## Savings and settlement

| What to show | How to calculate it |
| --- | --- |
| Shop price difference | Compare equivalent complete carts after coupons and fees. In the final example the difference is ₹14. |
| Duplicate avoided | Estimate the cost of an item someone confirmed they already had. Keep this separate from realized price differences. |
| Fee removed | Compare actual fees with and without the suggested staple. Exclude discarded suggestions. |
| Spending brought forward | Show the extra amount paid today for a useful staple. Do not add this to savings. |

Never count a coupon twice or total overlapping savings. Use actual purchase amounts for debts. The [weekly settlement example](splits-and-settlement.md#5-worked-example) shows how to divide common and personal purchases.
