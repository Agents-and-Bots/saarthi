# Household Inventory & Grocery Savings

Saarthi uses the same stock and shopping rules for a [private cook request or a flatmate's group request](roles-and-ux.md). The goal is to buy what the flat needs and bring a purchase forward only when it helps.

## Demo history

**For the hackathon, the team manually loads a few weeks of fixed, fictional orders into the demo database.** Onboarding does not scan anyone's shopping history. Looking up a single recent purchase after checkout is a separate, optional step.

Use dates relative to the demo day so the example remains reproducible. The table shows a sample four-week history for shared stock. Each listed date represents a delivered purchase requested by a person.

| Item | Pack per purchase | Days before demo | What Saarthi should infer |
| --- | --- | --- | --- |
| Poha | 500 g | 27, 20, 13, 6 | Usually lasts a week. A good candidate tomorrow. |
| Mustard oil | 1 L | 26, 12 | Roughly a fortnight between purchases, with little history so far. |
| Detergent | 3 L | 21 | One purchase cannot establish a six-month cycle. Use a household estimate of 180 days and leave it out. |
| Milk | 1 L | 3, 2, 1 | Perishable. Add only on request. |

Record the household, buyer, shop, purchase date, delivery state, product, brand, quantity, unit, amount, ownership and request source. Give sample orders distinct IDs. Keep demo records separate from real accounts and balances. Mark historical demo expenses settled so they do not create fresh Sunday debts.

For the **cook conflict** example, use a separate scenario where the flat received 2 L of oil three days ago. Do not silently mix that purchase into the fortnightly example.

## Learning when to reorder

Track purchases by household, product and owner. Normalize comparable units so a 3 L bottle and a 1 L bottle yield different replenishment estimates. Preserve regional names and the original request. An empty normalized string cannot match any product. For example, दूध means milk and must never match rice.

- Start with the flat's regular items and known pack lifetimes. If evidence is weak, ask or skip the suggestion.
- Estimate consumption from quantities and intervals between **human-requested** refills. Record confidence and revise estimates as further purchases arrive. A reorder date is only an approximation of when stock ran out.
- Include early purchases in remaining supply. Keep them out of the ordinary refill interval calculation so Saarthi cannot teach itself to buy more often.
- Give direct stock corrections priority. If the cook says half the oil remains, update the estimate. An unusual week with guests should not permanently double the forecast.
- Keep common and personal supplies separate. Exclude cancelled orders and avoid treating an unverified draft as confirmed consumption.

## Checking a request

1. Resolve the item, quantity and owner. Cook requests default to common unless someone is named. Ask flatmates about ambiguous ownership using [the split rules](splits-and-settlement.md#1-common-or-personal).
2. Check recent purchases, estimated remaining quantities and incoming orders. Personal milk cannot block a shared milk request. Distinguish an order on the way from an item in the kitchen.
3. If there is a conflict or a detail needs clarification, call the cook privately for a cook request. For a group request, ask the requesting flatmate. Keep an item if they confirm it is needed. Never silently discard a requested item based on age alone.
4. Apply corrections and additions before comparing. If the entire request is resolved without a purchase, stop and tell the requester.

## Comparing the two shops

Use the current buyer's **Zepto and Swiggy Instamart** accounts for the same address. Both integrations belong in the hackathon.

1. Match the requested amount and any required brand. Compare acceptable brands by unit price and the cost of enough whole packs. Disclose substitutions and ask before relaxing a requirement.
2. Quote the full requested basket at each shop. Include delivery, handling, small-cart charges, discounts and applicable coupons. A missing product makes a quote incomplete.
3. For each shop, also evaluate useful non-perishable staples that remove a fee. Requote each candidate with the extra item. Verify the fees actually removed and any coupon change.
4. Compare the resulting alternatives across both shops. Preserve the cheapest complete requested-only basket as the baseline. Show what a recommended early purchase changes relative to that baseline.
5. Identify each shop by name. If only one quote is usable, report the failure and say which shop returned a quote and that no comparison was possible. If neither works, state that the request cannot be processed and stop. See [provider checks](architecture.md#limits-and-open-risks).

## Choosing a useful staple

Only add a shared staple to a cart that already contains a common item. Exclude perishables, personal purchases, items already requested or declined, and supplies already sufficient or on the way. Prioritize items likely to run out soon. A detergent purchase months away is ineligible unless someone explicitly requests it.

Prefer a lower payable total. A useful early purchase may increase today's bill within the flat's **monthly budget for early purchases**. Show both the fee removed and the additional cash required. Count only positive incremental spend against that budget. For example, ₹455 payable instead of ₹435 uses ₹20 of the allowance. Recompute while editing and count the purchase once when recorded. If the allowance is insufficient, leave the item out unless the flatmates explicitly request it.

### Worked example with an edit

These are sample quotes for the demo. The flat needs ₹400 of groceries on Instamart. Delivery costs ₹35 below ₹450. The team has supplied the history above and at least ₹20 of early-purchase budget remains.

| Draft | Instamart items | Fee | Instamart payable | Comparable Zepto total |
| --- | ---: | ---: | ---: | ---: |
| Requested groceries | ₹400 | ₹35 | ₹435 | ₹460 |
| With suggested poha | ₹455 | ₹0 | ₹455 | ₹480 |
| After a flatmate requests ₹56 milk, without poha | ₹456 | ₹0 | ₹456 | ₹470 |

The first draft suggests poha because it is due soon. The flat gets a ₹55 pack for ₹20 more today. Show ₹35 in fees avoided separately from the extra spend.

Milk now clears the threshold. Drop the suggested poha, reprice both shops and update the **same** Telegram draft. The final cart uses ₹0 of the early-purchase allowance. If a flatmate explicitly asks for poha, it becomes a requested item and stays in the cart.

## Review and purchase history

- Give flatmates **one hour** from the first draft. Each edit starts with the current human requests, excluding previous automatic suggestions. Recheck ownership, stock, shop selection and fees. Keep the deadline.
- The buyer gets a summary call and a final approval call, even for an unchanged cart. Checkout takes place in the chosen shop app.
- Keep **Order placed** on the group card. A flatmate may tap hours or days later. Use the purchase timestamp when available and keep acknowledgement time separate.
- [Match the purchase](architecture.md#matching-a-purchase) if possible. Record actual items when a reliable match exists. Otherwise mark the acknowledged draft unverified. A repeated tap must never increase inventory twice.
- Preserve delivery state. A user confirming placement does not prove that groceries have arrived. No mandatory second acknowledgement is needed.
