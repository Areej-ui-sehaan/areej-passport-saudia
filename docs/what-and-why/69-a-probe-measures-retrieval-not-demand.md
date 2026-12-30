# 69 — A probe measures retrieval, not demand

There is a question a product like this one meets early: *does the customer actually have
the problem?* The tempting answer is to ask, and to believe the answer. "Do you struggle
to reconstruct your disposal records?" invites a polite yes, and a polite yes is worth
nothing. Delivery Plan §02 proposes something much better — a question that can be
answered *against* the seller:

> Ask the commissioning lead for the last three closed-loop flush records. For each,
> request a redacted link between the physical system, the identified route, the
> documented basis for using it, the party accepting custody and the final quantity. A
> team that can already reconstruct all three reliably in minutes may have little reason
> to buy.

That is a test, and a test has to be written down or it becomes an anecdote. Four
decisions make this one honest.

**The probe measures retrieval, and refuses to conclude about demand.** The finding is one
of four, and each is a statement about *how hard the chain was to rebuild*: all three
complete, some complete, none complete, or inconclusive. None of them is "qualified",
"disqualified" or "should buy". Every response carries `not_a_purchase_recommendation:
true` and the same sentence, because the conversion from "they could not produce a
document" to "they will pay for our software" is a commercial judgement made by a person
with a price list, and this module holds neither. The moment the product starts scoring
prospects it will optimise the score, and the question stops being able to disprove
anything.

**Four states per link, not two.** `RECONSTRUCTED` means a pointer exists; `MISSING`
means it was asked for and not produced; `CONTESTED` means it was produced and disagrees
with itself or the calendar; `NOT_ATTEMPTED` means nobody looked. Collapsing those into
found/not-found would erase the most useful distinction in the exercise — a team that
never opened the file is in a different position from a team that opened it and found
nothing, and only the second one has a records problem. A link marked found without a
reference is refused outright: "found" is a pointer a reviewer could follow, not a memory.

**The basis link has to be an operative document, not a pointer to one.** §02 spends its
length on the difference between a published minute and the order that governs a point,
and PR-59 made that difference machine-readable. So a lead cannot fill the basis link —
`LEAD_CANNOT_FILL_THE_BASIS_LINK` — because a chain whose "documented basis" is a
committee minute has not been reconstructed; it has been narrated. Where the basis names
an instrument this product holds, the probe checks it against the flush date and reports
`NOT_VALID_ON_DATE` without editing the team's claim: the record's job is to show what was
said beside what the order says, not to overwrite one with the other.

**Nothing stores the record.** §02 asks for "a redacted link", and that is a constraint,
not a convenience: a probe run on a prospect's files must be able to be run without
copying them. So a link is a reference, a state and (for the quantity) a volume with a
unit; content, uploads, attachments and names are refused, and the table has no column
they could occupy. A product that cannot hold the evidence is also a product that cannot
leak it.

Two smaller refusals follow from rules the product already lives by. A rate is not a
volume, so `600 KLD` cannot answer "how much water moved" (PR-35). And fewer than three
records is `INCONCLUSIVE` with the shortfall stated rather than a quiet pass on two — the
inability to produce the third is itself the answer, and accepting a smaller sample would
overstate what the exercise showed.

The probe is the one place in this product that looks outward, and it is deliberately the
most modest: it records what a team could find, in how long, and what it could not find. A
records platform that cannot be tested against a customer's own files is a platform taking
its own claims on faith.
