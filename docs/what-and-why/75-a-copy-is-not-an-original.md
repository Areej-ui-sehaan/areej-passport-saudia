# 75 — A copy is not an original

A pilot that went well is the easiest thing in the world to describe and the hardest thing to
prove. The deck says the client was happy, the number says the cases were accepted, and the
folder holds whatever the account manager kept. Ask a stranger to check it and the whole
structure turns out to rest on the seller's own recollection — which is why §03 asks for
something narrower and much more awkward:

> Rebuild one phase's trail from the client's redacted copies. Success criteria agreed in
> advance. Four deliverables. An outside reviewer identifies the revision, the receiving party
> and the quantity unaided.

**The copies are the record, and they are copies.** The vendor does not hold the signed
original, the client does. What arrives is a scan, a re-issue, sometimes a page with the
commercial terms blacked out. So the product files copies and refuses to pretend otherwise:
every read carries `is_a_reconstruction: true`, `a_copy_is_not_an_original: true`, and names who
holds the originals. Where a copy and the product's own phase record disagree about a quantity,
**the copy wins** and the difference is reported as a gap with `CORRECT_THE_PHASE_RECORD` — the
one place in this codebase where the client's document is allowed to overrule our row.

**A redaction has to be disclosed, and a needed one is a gap.** `REDACTION_NOT_DISCLOSED` exists
because an undisclosed redaction is indistinguishable from a document that never had the field.
Then the trail distinguishes between redactions that are proper and redactions that break the
proof: `PERSON_NAME` is fine — the party is still identifiable and the individual is protected —
while revision, quantity or receiving party are exactly the three things the reviewer must read,
so hiding them is `REDACTION_HIDES_A_NEEDED_FIELD` and the balance stops being derivable. The
product does not guess at what was blacked out.

**Criteria must precede the work, and the dates prove it.** `CRITERIA_NOT_AGREED_IN_ADVANCE` is
a plain comparison between the criterion's agreement date and the phase's start date, which is
why the start date is a column on the phase rather than a note in the scope. A threshold of
`TBD` or `SATISFACTORY` is refused for the same reason a criterion written afterwards is: both
leave the verdict to be chosen later. And a criterion that was missed is recorded as missed —
the fact is the value, and a product that only stores successes is not a record.

**Four deliverables, because a fifth makes it a different sale.** The four are the ones the
proof needs: the signed offer (which revision), the movement record (how much), the receiving
record (who), and the acceptance record (what was agreed). `UNIQUE(phase_id, kind)` is in the
table as well as in the service, and the fifth attempt is told to scope a separate phase. This
is the same instinct as PR-63's `PACKAGE_IS_NOT_A_UNIT`: the boundary is the product.

**The outside reviewer is the test, and the test can fail.** Three questions, answered in the
reviewer's own words, compared against the copies after normalising case, spacing and digit
grouping. `REVIEW_IS_NOT_INDEPENDENT` refuses a colleague; `REVIEW_WAS_NOT_UNAIDED` refuses a
review of the help rather than of the copies; `TRAIL_HAS_OPEN_CONFLICTS` says plainly that
nobody could read a pile that disagrees with itself; and `INDEX_IS_NOT_INDEPENDENTLY_READABLE`
names which question failed and what the copies say. A refused review is *not stored*: an index
that has been half-tested must not look tested.

**Two copies of one document are one document.** Filing the same movement note twice — a
re-scan, a re-issue — must not double the water, so the trail groups copies by the document
reference and counts each document once from its latest copy. When the copies of one document
disagree, both are kept, the disagreement is a row naming the dimension and both values, and it
is closed only by a **later copy of the same document** — a corrected re-issue. A different
document cannot settle which of two copies is right, and neither copy is ever edited. That is
the smallest honest model of a records dispute: not a winner, a supersession.

The last decision is what the report will not say. It ends at `TRAIL_REBUILT_AND_INDEPENDENTLY_
READ`, and carries `decides: false`, `not_a_purchase_recommendation: true` and
`no_verdict_on_the_client: true`. Whether the smallest sale justifies a second one is a
judgement about cash, risk and appetite; the product's job is to make sure that judgement is
made on copies a stranger could read.
