# 82 — The document is the snapshot

§04's last sentence is about money: an incumbent that reproduces the workflow and the export within
one day of configuration should send the buyer to a connector or a verification service before
anything is spent on a replacement platform. Everything in this repository before now was built so
that a buyer could be shown something true: citations that say what they do not establish, a replay
that measures both sides, a claim that points at one failed demonstration.

A briefing is where those records stop being a study and become a document. That transition is where
products of this kind usually lose their discipline — the deck, the summary slide, the "indicative
commercials" appendix — so this one is built to make that loss impossible rather than discouraged.

## The door, and the fixed sections

A briefing can only be issued against a **supported claim**. Not an alternative, not a replay, not a
citation: a claim that points at a replay which observed a demonstration failing. The refusals walk
backwards along that chain (`BRIEFING_NEEDS_A_CLAIM`, `CLAIM_WAS_WITHDRAWN`,
`BRIEFING_NEEDS_A_SUPPORTED_CLAIM`), which means a briefing cannot exist earlier in the argument
than the evidence it is built on.

Then the sections: eight, fixed, and one of them is `what_is_not_established`. A caller who tries to
choose (`omit: ["limits"]`) is refused `SURFACE_SECTIONS_ARE_FIXED`, with the list of eight in the
error. This is the smallest possible design decision that prevents the most likely abuse — the
surface that quietly drops the paragraph about what the evidence does not show — and it costs one
tuple and one refusal.

The `alternatives_considered` section lists the register in **recorded order** and says, in the
payload, `"this list is not a ranking"`. A ranking is the other thing a sales surface does to a
register: it turns four citations into a shortlist and the shortlist into a recommendation.

## No price

There is no fee column anywhere in this repository, and this PR does not add one. The surface carries
`SURFACE_CANNOT_CARRY_A_PRICE` for `price`, `fee`, `quote`, `discount`, `amount`, `currency`, `cost`,
`roi`, `payback`, `budget`, `annual_value`, `unit_price`, `total` — and the refusal explains the
absence: the only money-like number the study has is measured staff minutes, and they are on the
surface already.

A price is where a document like this stops being evidence and becomes an offer. The offer is a
different record (PR-67), with its own basis and its own parties; it is not smuggled in as a field of
a briefing.

## Why the digest

The eight sections are rendered once, stored, and hashed. Every read recomputes the hash and reports
`digest_matches`.

The alternative — re-render on read — is worse in a specific way: a claim withdrawn the day after the
buyer received the document would silently change the document. The buyer would hold a PDF that says
one thing on Tuesday, and the system would say another thing on Wednesday, and neither party could
prove which was shown. Storing the snapshot means the record can answer *what was this buyer told, on
what day, on whose authority* — and the correction is visible as a **supersede** with a reason and a
later briefing, beside the original rather than on top of it.

Hashing the stored content also catches the one failure a database cannot prevent: somebody editing
the row directly. `digest_matches: false` is the difference between "this is the document" and "this
is what is left of it".

## What the text is for

The payload is for a reader with a schema; `render_text()` is for the buyer. Both are built from the
same eight sections, so the plain document cannot say more than the payload — there is one source and
two renderings, not two documents that are supposed to agree. The CLI's `show` prints the text, which
makes the surface inspectable without a client.

## Cost

A briefing that requires a supported claim, carries eight fixed sections, refuses prices and
recommendations, and cannot be edited is a harder document to sell with than the alternative. That is
the point of §04: the meeting it describes is one where the buyer asks the incumbent to do the work
in front of them, and a vendor whose document cannot survive that meeting has found something out
early, cheaply, and in writing.
