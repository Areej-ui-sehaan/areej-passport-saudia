# 67 — A level records a check, not a grade

Any product that handles evidence eventually wants to say how strong a document is. The
honest way is usually assumed to be a score, and the score is usually a lie: "high
confidence", "tier 2", "quality: good" — words that summarise a set of specific checks
into a single ordinal nobody can audit, and that quietly claim more than any of the
checks established. The other failure is silence: recording each check separately and
never saying what the whole adds up to, so a reader must re-derive the answer, and a
status note ends up in prose because there is nothing else to use. Delivery Plan §01
asked for the second thing not to happen — *evidence levels as a machine-readable
scale* — and this ADR records what a level is allowed to mean.

**A level names what has been checked.** `E0_HELD` is not "poor evidence"; it is "the
bytes are held and nothing has been checked". `E1_CLEARED` adds that the import scan
cleared the file. `E2_FIELDS_VERIFIED` adds that a named person accepted the fields
against the original. `E3_ISSUER_SCOPE_VERIFIED` adds that an independent verifier
established a certificate in date covering the reported matrix. `E4_EXTERNALLY_SIGNED`
adds that an independent person verified the identity of an externally issued signature.
Each of these is a fact about a check performed by a specific person at a specific time,
read from the record and the audit journal. None of them is a judgement about the data
inside the report.

**It must never imply accuracy, admissibility or weight.** Those are the three things a
reader most wants from a grade and the three things the record cannot supply. Accuracy
is a claim about the world that the reports only represent; admissibility and weight
belong to the applicable law and the forum (PRD §10). So the boundary is carried on
every answer as its own field: what this level asserts, and what it explicitly does not.
A signature whose identity was verified does not say the document's content was checked;
a certificate in scope does not say the figures are right. A product that says so would
be reporting a decision it did not make, and this product's discipline is to report
rather than pretend to decide.

**Derived, never declared.** There is no table of grades, no self-assessment field, and
no route that sets a level. A rung exists because the fact behind it exists, so a caller
who wants a higher level has to produce the check — through the route that records it.
This is the same rule the product applies to sealed packets, to attestations and to
signatures: the record is written by the act, not by an assertion about the act. It also
means a level is **reproducible**: re-deriving it later, from the same facts and the
immutable journal, gives the same answer, so nothing needs to be frozen into a digest.

**A set, not a score.** The rungs are not monotone in practice: an artefact can be
externally signed while nobody ever verified its fields. Collapsing that into "level 4"
would be false, and collapsing it into "level 3.5" would be worse. So the projection
reports the set, the top rung, and the holes beneath it, and the comparison used by
policy rules is cumulative — "at least `E2_FIELDS_VERIFIED`" requires `E1_CLEARED` and
`E2_FIELDS_VERIFIED` both. A high rung cannot buy past a hole; the only way through is to
perform the check.

**Currency is a different question and stays beside the level.** "How far was this
version checked" and "may this version be used now" are answered by different facts.
Supersession, rejection and an open deficiency change use, not history: the check that
happened still happened, and a superseded report is still evidence of what was submitted
(PRD §05). So `current_use` and `disputed` sit next to the level, each with its reasons,
and the composite `usable_by_rules` exists for callers that need one yes-or-no — with
its limits stated, since it is not a legal conclusion.

**The absences stay distinct.** Never supplied is not on the ladder at all. Supplied but
unreviewed is a rung with a next action. Withdrawn or lapsed is a scope rung that could
not be established. Disputed is a flag, not a demotion. PRD §05 insists that unreported,
non-detect and withdrawn are different things; folding any of them into "low quality"
would destroy the distinction the rest of the product is built on.

**A level is load-bearing.** A vocabulary nothing reads is prose with better spelling. A
PR-11 policy rule can require a minimum rung, and the evidence test then reports the
level it saw, the level it needed and the action that would close the gap — so the
answer is in the check report rather than in a reviewer's sentence. Off-scale values are
refused, not coerced; a number is refused because the scale is named; and the parameter
is refused on any evaluator that does not read evidence levels, because decoration in a
policy is how a policy stops being trustworthy.
