# 66 — A changed plan is still a plan

§01 asks for a change of plan to be recorded "as a valid business outcome". The
temptation is to treat it as an error path — something went wrong, freeze the case,
raise an exception — or, in the other direction, to treat it as prose: a sentence in an
execution report and a litre bucket in closeout. Both are wrong for the same reason. A
change of plan is the *plan being different from the one that was authorised*, and that
is a fact about the case that a reader must be able to see, cite and reason about.

Five decisions keep the record honest.

**The plan is cited, not pointed at.** The change stores a frozen copy of the sealed
plan it answers — destination, route, receiving point, quantity, evidence ids — beside
the packet digest it was read from, and it never edits that packet. A pointer would
follow the next revision and the record would quietly become a statement about a plan
nobody authorised; a citation cannot drift. When the case does gain a later revision,
the change stays where it was stated and says `PLAN_STATED_ON_AN_EARLIER_REVISION` —
the record does not get to inherit authority from a plan it never answered.

**The kind decides the fields, and nothing else is stored.** `DIVERTED` needs somewhere
the plan went; `RESCHEDULED` needs a calendar date; `QUANTITY_REVISED` needs a volume (a
rate is not one — PR-35 — and zero is an abandonment, not a revision); `ABANDONED`
refuses a new destination, because an event that did not happen has no new route; and
`REVERTED_TO_PLAN` refuses everything, because its whole content is that the sealed plan
stands again. A field that the kind does not mean is refused rather than stored as
decoration, and a change that changes nothing is refused outright: an outcome that
states no change would manufacture one.

**A fact is recorded; what it cannot prove is named.** The world moved. Refusing to
write that down is the worse error, so the record is written and the flags carry the
rest: the new destination is unproved by the project's own authority profiles, the
authority reference resolves to nothing this product holds, the new date falls outside
the authorisation window, a decision on the case predates the change, the reports on the
case do not yet show what the change says. Each names its next action, and none of them
pretends the product has verified anything.

**What was known when is computed, never self-declared.** `known_when` is derived from
the case's own execution reports: a change decided after the earliest reported activity
is `AFTER_ACTIVITY`, and with no authority named that raises
`CHANGE_DECIDED_AFTER_ACTIVITY` — the exception path PRD §20 describes, pointed at
rather than fabricated. A caller cannot declare a late change to be pre-authorised;
the reports decide.

**The change is not a decision, and the case stops being evidence for the plan it left.**
`changes_status` and `decides` are `false`, no decision, signature, hold or submission
row is written, and the core status is untouched — a change of plan is not an
authority. What does move is presentation, which is the whole point of PRD §25's "do not
label a mitigated case as evidence for the original proposal": the plan endpoint and
§01's register listing carry `status_applies_to` and `evidence_for_original_plan`, so a
case whose plan was diverted, re-quantified or abandoned is no longer counted as
evidence for the plan it was sealed under, and the register shows the plan actually in
force rather than the one that was superseded.

Two consequences worth stating. A reschedule is *not* a mitigation: the same plan in a
later window is still evidence for the sealed plan, and only the diversion,
re-quantification and abandonment change that answer. And a change is superseded, never
deleted: each one names the one it replaces, the predecessor stays readable as
`SUPERSEDED`, and an abandoned plan takes no further changes at all — a later activity
is a new case, related to the first through the lineage rule PR-05 already has.
