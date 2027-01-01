# 80 — The replay is the proof

PR-69 gave the register a sentence §04 asks for and cannot be shortened: an alternative is a
citation with a demonstration to request, and *nothing* about its capability follows from the
citation. The register is honest and, on its own, inert. Nothing in it can ever support a claim
that a workflow is missing, because nobody has watched the workflow happen.

§04 names the move that changes that:

> Ask the incumbent team to perform the same disputed-case replay before claiming a capability gap.

So this PR builds the replay, and the interesting decisions are all about what it refuses.

## One case, redacted, played by both sides

A replay is opened **against an alternative**, on one case reference, with a stated basis for what
was redacted out of it. No case basis, no replay: a "replay" of a case the customer cannot describe
to the incumbent is not a replay, it is a demonstration of our own workflow. That is the same
failure mode as PR-69's citation-only gap, one layer down.

The tasks are not chosen at the replay. They are copied, empty, from the demonstrations marked
`OFFERED` in the register at the moment it opens, and the set is frozen. A refusal stays a refusal:
a task the incumbent never agreed to would be us grading our own exam. This is why
`REPLAY_NEEDS_A_DEMONSTRATION_ASKED` and `REPLAY_NEEDS_AN_OFFERED_DEMONSTRATION` exist as separate
refusals — *nothing was asked* and *everything was refused* are different findings, and both leave
the gap where it was.

## A statement is not an observation

Each task records one of three results and one of two observers:

```
REPRODUCED | NOT_REPRODUCED | NOT_ATTEMPTED   with a basis_ref
OBSERVED   | SELF_REPORTED
```

Keeping `SELF_REPORTED` matters. The incumbent's own account is part of the record and a buyer will
hear it anyway; discarding it would make our report look more certain than the evidence. But it
cannot settle a gap: a vendor saying "we cannot do that" is a statement, and statements are what
the register already had. Only a result somebody watched supports anything.

`NOT_ATTEMPTED` is not a failure either. A demonstration that was agreed and then skipped, or a
case the incumbent declined to play, leaves the replay partial — `GAP_UNPROVEN` with
`TASKS_NOT_ATTEMPTED` — because "they did not show us" is a fact about the day, not about the
product.

## The disposition is derived, and one branch loses

There is no disposition column. `disposition_of(replay, tasks)` reads the rows on every request,
first match wins:

| the rows say | disposition |
| --- | --- |
| still open | `NOT_RUN` |
| any `NOT_ATTEMPTED` | `GAP_UNPROVEN` |
| any `SELF_REPORTED` | `GAP_UNPROVEN` |
| any observed `NOT_REPRODUCED` | `GAP_SUPPORTS_THE_PLATFORM` |
| all reproduced, setup ≤ 480 min | `CONNECTOR_OR_VERIFIER_FIRST` |
| all reproduced, setup > 480 min | `GAP_UNPROVEN` |

The fifth row is §04's second sentence, and it is the one that costs us the sale:

> If an incumbent can reproduce the core workflow and export with one day of configuration,
> prioritise a connector or an evidence verification service before funding a replacement platform.

`CONNECTOR_OR_VERIFIER_FIRST` reports that the incumbent **wins on this evidence**, with `next_action:
LICENCE_A_CONNECTOR_OR_VERIFICATION_SERVICE`. It is the friendliest thing that can happen to the
incumbent in this system, and it is computed, not chosen: there is nothing in `replays` or
`replay_tasks` to edit into a different answer. Hard-coding that branch was the point — a rule that
only fires when the seller agrees would not be a rule.

A slower incumbent (600 minutes of setup) gets `GAP_UNPROVEN`, not a gap and not a win: *"that is a
slower incumbent, not a gap."*

## What still cannot be established

Every replay payload carries:

```
gap_established:     true only for GAP_SUPPORTS_THE_PLATFORM
workflow_gap:        SUPPORTED_BY_THIS_REPLAY | UNPROVEN
one_day_test:        setup_minutes, 480, within_one_day, §04's sentence
unresolved:          feature_absence, category_uniqueness, exclusive_dataset,
                     willingness_to_pay — all UNRESOLVED
does_not_show:       feature absence beyond these demonstrations; that no other tool or team
                     could do this; category uniqueness; exclusive datasets or a buyer's budget
decides:             false
```

Four items stay unresolved even in the one disposition that supports a gap. A replay is evidence
about a workflow; it is not evidence about a category, and it is not evidence about a price. §04
listed those four as things a workflow replay cannot settle, and none of them became a field a
replay can write.

## The register follows, and still claims nothing

`alternatives._next_action` now reads `READ_THE_REPLAY` once one exists, and
`RECORD_THE_REPLAY_AGAINST_THE_CASE` before. The summary counts replays by disposition
(`replays_recorded`, `replays_by_disposition`) and keeps `gap_established: 0` — the register's own
claim stays at zero; the replay's claim is its own, and only ever `SUPPORTED_BY_THIS_REPLAY`.

Two alternatives can be replayed on the same case, which is the comparison §04's "test the gap
against real alternatives" implies without ever asking for a leaderboard. Nothing ranks them.

## Cost

Ten years of records, a register that refuses to characterise a competitor, and now a replay that
can lose the argument: the system's value is that it can be pointed at the buyer's own case and
return "the incumbent does this in a day" as readily as "they could not export it". A research tool
that could only return the second answer would not be evidence; it would be a sales deck with a
schema.
