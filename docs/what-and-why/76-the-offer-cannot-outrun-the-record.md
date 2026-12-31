# 76 — The offer cannot outrun the record

A boundary that lives only in the place where it was discovered is a boundary that holds until
someone changes departments. PR-65 established, at the interview register, that a person excluded
from the first cohort cannot carry a first call, and that a closed arrangement is a single-party
position rather than clearance. Both statements were true, provable and entirely local: the
register is where the interviewer works, and the offer is written by somebody else, later, from a
template.

That distance is where the two failures happen. A proposal names the prospect because the
interview happened; the prospect is excluded a fortnight later for a reason that arrives with a
document; nobody re-reads the register, because the offer is not *in* the register. Or the
arrangement is described in the offer as though both sides had been reached, because only one
side's paperwork is in the folder — and the offer reads like clearance for an arrangement nobody
has actually cleared.

So the offer is not a new record that happens to reference the register. It is a record that is
**evaluated against the register every time it is read**: `basis_declared` is what the offer
claims, `basis_supported_by_the_record` is what the register currently supports, and the state is
the difference. An exclusion recorded after the offer was written turns it into
`BLOCKED_EXCLUDED_RECORD`; a closed arrangement arriving afterwards turns a two-party offer into
`BLOCKED_SINGLE_PARTY_POSITION`. Nothing is grandfathered, because grandfathering is precisely
the mechanism by which a record stops being true.

**The blocked party stays on the offer.** It would be tidier to delete it, and it would destroy
the evidence of what the offer stood on when it was written — which is the thing an auditor wants
to know. So the row remains, carrying its reason, its meaning and `what_would_change_it`, and the
seller can take it off deliberately (`WITHDRAWAL_NEEDS_A_BASIS`) rather than have the product
quietly tidy up. A record that deletes its own history to look consistent is not a record.

**A single-party offer is legitimate, and must be declared.** The product does not ban offers
built on a closed arrangement; it bans *calling* them clearance. Declaring
`CLOSED_ARRANGEMENT_SINGLE_PARTY` is the act that makes the position honest, and every read then
carries `does_not_support: [{what: "two-party clearance", because: "… has not been reached"}]`.
The asymmetry in amendment follows: an offer may **narrow** to single-party with a reason,
audited with both bases kept, but may never widen back — `BASIS_AMENDMENT_CANNOT_RESTORE_TWO_
PARTY`, *"only the missing party's record can do that"*. Widening is the direction that turns a
gap into a clearance, and no caller should be able to do it by editing a header.

**A buyer needs a motive; an advisor does not.** §03's first-cohort rule survives into the
offer as `OFFER_NEEDS_A_PURCHASE_MOTIVE`: a buyer whose motive was never recorded cannot carry an
offer, and the next action is to record what it costs them. An advisor can support an offer
without a motive, because an advisor opens a door rather than walking through it — and the
report's `buyers` list, with `no_buyer_on_the_offer`, keeps that distinction visible rather than
letting a supporting cast look like a buying committee.

The report ends where every §03 record ends: `decides: false`, `not_a_purchase_recommendation:
true`, `no_one_has_agreed_to_buy: true`. The product can tell you the offer stands on what the
register supports today. Whether to send it is not a question a record can answer, and pretending
otherwise is how a template becomes a commitment.
