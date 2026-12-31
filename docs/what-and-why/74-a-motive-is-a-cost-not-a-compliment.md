# 74 — A motive is a cost, not a compliment

Every sales team keeps a list, and most lists rot in the same two places. The first is at the
top: someone said the conversation was positive, so they are "warm", and warming a list is a
way of never deciding anything. The second is at the bottom: a prospect is left in because
removing them feels like losing something, so a site that discharges directly, or tanks its
water away, or cannot produce a log, stays in the count and quietly makes every number from
that list too high.

Delivery Plan §03 closes both holes by describing the list in terms of work rather than
temperature:

> Five interviews, each with evidence that the person has a real purchase motive — a cost they
> already pay, a budget line they control, a proposal they have asked for, or an obligation
> that forces the issue. Leave out of the first cohort: direct dischargers, unknown or
> forbidden connections, workarounds that remove the discharge, and prospects who cannot
> produce auditable records.

**A motive is something that already costs the person something.** That is the whole test, and
it is what makes the four motives a closed list rather than a taxonomy: an existing spend, a
budget line, a request for a proposal and a named obligation are all costs — money leaving, or
a commitment already made, or a deadline already binding. Interest is none of those, which is
why `INTEREST_IS_NOT_A_MOTIVE` is a refusal rather than a low score. A refusal can be argued
with — *what does it cost them?* — and the answer is usually the interview you should have had
first.

**The motive arrives with its artefact.** `MOTIVE_NEEDS_EVIDENCE` means the register will not
store a motive without the thing that shows it, and each motive names its own artefact: the
invoice, the budget line, the request, the order. This is the difference between a register and
a memory. It also makes a motive falsifiable in the only way that matters commercially: a week
later, someone can go and look at the invoice.

**Being out of the cohort is a fact about a record, not a judgement about a site.** §03's four
exclusions read as rejections; they are not. A direct discharger has no connection case *yet*;
an unknown or forbidden connection means nothing can be assumed about where the water goes; a
workaround removes the discharge; no auditable records means a sale could not be evidenced
afterwards. Each carries a `what_would_change_it`, and the record says so in its own field
(`understood_as: "a statement about this record, not about the prospect"`). The product's
standing rule — report what the record shows, never tell the buyer what they need — applies
hardest exactly where a list has to say no.

**And the fallback keeps its own shape.** When an arrangement is closed and only one side can
be reached, the temptation is to write the whole arrangement down from the side you have, in
the voice of both. So the fallback records `known_party` and `unknown_party` explicitly,
returns `supports: ["a single-party position"]`, and refuses attestation with
`CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE`. The constraint is in the schema, not only in
the service: `is_two_party_clearance` is a column whose `CHECK` admits only `0`. A future
caller cannot widen it without a migration and an argument, which is the correct amount of
friction for a field that could otherwise turn a gap into a clearance.

Two smaller decisions follow from the same instinct. **The order is by interview date, then
reference** — never by promise — and the report says `is_a_ranking: false`, because a ranking
invites optimisation and the thing being optimised would be a guess. And **five is a plan,
not a quota**: the register reports a `shortfall` and refuses to call the target a quota, so
the fifth seat cannot be filled with whoever answers the phone. A shortfall is information; a
filled quota is usually a fiction.
