# Sarvam AI, voice notes and phone calls

Saarthi accepts Telegram voice notes and text in the cook's private chat and the flatmates' group. Outbound calls use the recipient's preferred language. These are planned integrations. The current Telegram handlers cover setup and lists.

## Language and voice components

| Component | Intended role |
| --- | --- |
| Saaras v4 | Transcribe voice notes, including mixed-language speech. Preserve product names, amounts and units. |
| Sarvam-105B | Extract requests, interpret corrections and ask concise questions. |
| Bulbul v4 Flash | Generate spoken Telegram replies when useful and supported. |
| Samvaad | Handle outbound clarification, cart summary and final approval calls. |
| LangGraph and application code | Resume a saved request, validate the speaker's role and cart version, enforce permissions and calculate prices. |

Check the configured language and calling capabilities before the demo. Speech recognition, voice notes and calls may support different languages. If a required call cannot run in the selected language, explain the failure and keep approval pending.

## When to call

| Event | Recipient | Purpose |
| --- | --- | --- |
| Clear cook request, no stock conflict | Nobody at this stage | Proceed to cart preparation. |
| Cook request conflicts with stock or needs clarification | Cook privately | Confirm remaining quantities and collect corrections in one call. |
| Flatmate tags Saarthi | Requesting flatmate in the group | Ask any inventory or ownership questions in Telegram. Never call the cook for this request. |
| First draft published for either flow | Assigned buyer | Call once to summarize requested items, shop comparison, suggested extras, total and review deadline. |
| A flatmate edits the draft | Group in Telegram | Update the card without another call. |
| One hour after publication | Current buyer | Refresh prices and call for explicit approval, including when the cart is unchanged. |
| Buyer unavailable | Flatmates in Telegram | Offer [handover](splits-and-settlement.md#if-the-buyer-is-busy) and reprice for the replacement. |

## What a call can change

**Cook clarification.** Use the cook's own words and language. Ask about uncertain kitchen items only. For example, “Tel mil gaya, par aadha kilo pyaaz bhi chahiye” removes the disputed oil and adds 500 g of onions. Recheck the onions. Do not read out personal purchases, prices, balances or other flatmate information.

**Summary.** Explain the difference between fees removed and extra spend. A buyer who agrees with the summary still gets the full review period. Record edits as requests. An affirmative response on this call cannot release a checkout link.

**Final approval.** State the shop, current items, any optional additions and the exact payable quote. Ask whether to open that cart for the buyer. Accept a clear answer only from the assigned buyer for that version. If the buyer edits the list, refresh the quote and ask again. The buyer completes checkout in the shop app.

## Handling uncertainty

- Keep the original wording and normalized product together. Ask before substituting an uncertain brand or quantity. Never match an empty transcription to a stock item.
- A missed cook call leaves that item unresolved. Ask privately for clarification. Continue with independently confirmed items where possible.
- A dropped call, unclear response or service error is never approval. Tell the relevant participant what remains pending.
- Authenticate call results and bind each to the household, intended recipient, purpose and applicable request or cart version. Ignore duplicate and stale results.
- Keep phone numbers, recordings, credentials and private transcripts out of group messages and logs. Give the voice agent only the details needed for its current task.

See [the order stages](architecture.md#order-stages) for the transition from approval to checkout and acknowledgement.
