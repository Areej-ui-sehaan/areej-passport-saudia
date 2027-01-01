# 81 — A claim is a pointer

PR-69's register could not claim anything, on purpose: a citation establishes a workflow exists, not
that anything is missing. PR-71's replay could find a failure, but a replay is a record of what
happened, not an assertion that a gap exists. §04 leaves exactly one thing between the two:

> Ask the incumbent team to perform the same disputed-case replay **before claiming a capability
> gap.**

So there is a claim, and the design question is how much of a sentence it is allowed to be. The
answer this PR chose: as little as possible. A gap claim names an alternative and a replay, and
everything else it says is read from that replay.

## Why not a text field

The obvious record is `claim: "the incumbent cannot export the operative revision"` with a
`basis_ref`. It is also useless. A free-text claim can say anything; the schema would be storing an
opinion with a foreign key attached, and every field added later — severity, confidence, market
size — would be the same mistake at a larger scale. The register already refuses this for
alternatives (`MARKETING_IS_NOT_EVIDENCE`, `ALTERNATIVE_CANNOT_BE_RANKED`); the claim refuses it for
the finding.

Instead: a claim is a **pointer**. It carries the replay it stands on, the case that replay played,
the day it was asserted and who asserted it. The demonstrations that failed are read from the
replay's task rows on every read. There is no `severity`, no `confidence`, no `estimated_value`, no
`market_size`, and no `description`.

## Why the replay has to have failed first

`REPLAY_DOES_NOT_SUPPORT_A_GAP` is a 422 that carries the disposition it found. It fires for an open
replay (`NOT_RUN`), for one that reproduced everything inside a day
(`CONNECTOR_OR_VERIFIER_FIRST` — the incumbent wins and §04 sends the buyer to a connector), for one
reproduced slowly (`GAP_UNPROVEN`), and for a self-reported failure (`GAP_UNPROVEN` — a statement is
not an observation). A claim can only point at the one disposition that found something.

That ordering is §04's sentence, executable: replay first, claim second. A system that let the claim
be written first would let the replay become supporting material for a conclusion already drawn,
which is the failure mode the section exists to prevent.

## Three of the four items have no way in

§04 leaves four things unresolved, and the claim is the record that has to be honest about them:

| item | how it could ever be claimed | in this PR |
| --- | --- | --- |
| feature absence | a replay with an observed failure | `CLAIMED`, one case |
| category uniqueness | an observed survey of what is actually offered | refused: a market claim |
| exclusive dataset | a record of who holds which data | refused: not observed here |
| willingness to pay | an order at a price | refused: an intention is not a price |

The three refusals are in the **schema**, not only in the service:
`asserts TEXT NOT NULL CHECK (asserts = 'feature_absence')` and
`scope TEXT NOT NULL CHECK (scope = 'ONE_CASE')`. A future endpoint, importer or CLI cannot create a
category claim because there is no value the column can hold. That is a stronger guarantee than a
validation branch, and it is the same trick the replay used by having no disposition column at all.

Is refusing three of four too strict? It is the strict version of what the plan asks. The product
can now say the one thing §04 supports — *on this case, the incumbent did not reproduce these
demonstrations* — and it says it on a record that names what it leaves out. A claim that asserted
category uniqueness would be a market study this product does not hold; a claim that asserted
willingness to pay would be a survey answer dressed as a price.

## The claim has to say what it does not establish

`CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH` requires the claimant to acknowledge all three open
items at the moment of recording, and stores the acknowledgement on the row. PR-69 required the same
sentence of an alternative (`does_not_establish`); the discipline is the same — the limit travels
**with** the assertion rather than being appended by whoever reads it later. The alternative's
sentence is prose because the alternative is somebody else's document. The claim's is three item
names, because there are exactly three things it could be mistaken for.

## Withdrawal, not correction

A claim can be wrong: the incumbent comes back with the export on a second call, as the tests'
fictional vendor does. There is no edit. `withdraw_claim` writes `withdrawn_at`, the person and a
required reason, and the claim immediately reports `gap_established: false` while keeping its
assertion, its demonstrations and its date. The register keeps pointing at it (`READ_THE_GAP_CLAIM`)
because a withdrawal is information: the reader learns that a gap was claimed and then taken back,
which is more useful than the claim silently disappearing.

## What the register does with it

The register row stays `gap_established: false` and gains `gap_established_by`, naming the claim
that supports a gap and the case it is about. The distinction matters at the boundary: the register
never asserts, the claim asserts, and the claim asserts about one case. `feature_absence` on the row
reads `CLAIMED_IN_ONE_CASE` only while a live claim supports it — never `ABSENT`, never `TRUE`.

The summary counts claims and keeps its own `gap_established: 0`, with `gap_claims_by_item`
reporting the three unclaimable items as zero by construction.

## Cost

A claim that can only be written after a failed replay, on one case, about one item, with three
acknowledgements and no free text, is a narrow record. It is also the only one this evidence can
support. The alternative — a claim with a confidence field — would have been easier to sell and
impossible to defend in front of the incumbent's own team, which is exactly the meeting §04 asks the
buyer to hold.
