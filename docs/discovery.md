# Dellivery NDR rescue pilot

**Decision for week four** — Should Dellivery expand chat recovery to more brands? The pilot must reduce returns while protecting customers from unwanted messages and couriers from duplicate bookings.

## Who needs what today

About 18% of cash-on-delivery (COD) shipments fail on the first attempt. A failed attempt creates a non-delivery report (NDR). The 40-person Gurugram desk calls customers from a spreadsheet and reaches about 35%, often after the courier has initiated return to origin (RTO). Each return costs the brand ₹150–200 in freight.

Customers need a quick way to fix delivery in their language or decline it. Couriers need one confirmed instruction in the transport management system (TMS) before their next run. Desk agents need the conversation and shipment history when taking over. Ops and brands need to know whether more shipments arrive and what each recovery costs.

## What the pilot data tells us

The seed file covers 2,000 distinct COD shipments across 10 brands. It contains 985 first attempts and 1,015 second attempts. It has no final delivery outcomes. The rates above come from the client brief.

| Failure reason | NDRs | First question or action |
| --- | ---: | --- |
| Unreachable | 757 | Ask when the customer can receive the order. |
| Address issue | 462 | Collect the house number, address, landmark and pincode. Check serviceability before saving. |
| Future delivery requested | 270 | Confirm the date and slot. |
| Customer refused | 266 | Clarify an uncertain order once. Respect a firm refusal and record RTO. |
| COD not ready | 245 | Offer prepaid. The TMS sends the payment link. |

Unreachable customers and address issues account for **60.95%** of events. Prioritize these flows in testing. Preferred language is Hindi for 675 shipments, English for 452 and Tamil for 260. The other **613** lack a preference. Offer a language choice when unknown and follow the customer's replies, including Roman-script Hinglish.

## Five-day scope

Poll the paginated NDR feed to catch missed events. Open a WhatsApp-style web chat within 30 minutes of the failed attempt. Confirm changes with the customer. Allow morning, afternoon or evening from today through three days ahead in IST, excluding Sundays. Send one reminder after silence, then hand off to the desk. End abuse politely without changing the shipment.

Give agents a live filtered queue, shipment timeline, chat takeover that pauses automation, and metrics. Leave production messaging, voice calls, payment collection and courier app changes outside this pilot.

## Four-week scorecard

| Measure | Proposed calculation | Client goal |
| --- | --- | --- |
| RTO rate | Returned shipments ÷ pilot shipments, using the same cohort and follow-up window as the baseline | 31% to below 24% |
| Re-attempt success | Successful next attempts ÷ completed next attempts | Above 70% |
| Median resolution time | Failed attempt to confirmed outcome, with unresolved cases reported separately | Under 2 hours |
| Timely outreach | Eligible NDRs with first chat sent within 30 minutes ÷ eligible NDRs | 100% |

Report customer replies separately from messages sent. Count a rescue only after confirmed delivery following an intervention. Show pending recoveries separately. Divide pilot operating spend by confirmed rescues and explain costs above ₹10 each. Compare against a similar group using the current desk process to estimate incremental deliveries and freight savings.

## Risks and decisions before launch

- **Wrong or duplicate bookings.** Code validates each change. Persist the intent and idempotency key before sending. Reuse the key on retries, respect the 30 requests/minute per key limit and withhold success messages until the TMS confirms.
- **Privacy and consent.** Mask personal data in AI prompts and logs. Handle STOP in code, suppress further outreach immediately and register opt-out with the TMS. Never promise refunds, discounts or free delivery.
- **Measurement gaps.** Confirm the 31% denominator with Ops, agree on reminder timing and verify how final delivery appears in the TMS. The 300 labelled chats test expected behavior. They cannot establish actual rescues or savings.

*Sources — Dellivery pilot pack v1.1, client brief, kickoff transcript, NDR events and sample conversations.*
