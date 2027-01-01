# 78 — An alternative is not a competitor

The competitive analysis is the easiest document in a startup to write and the easiest to write
dishonestly. It has a shape the reader already knows — a column of rivals, a column of their
weaknesses, a column headed *gap* — and filling it in feels like work. Every cell is a claim
about a company the author has never run, tested or bought, and the summary at the bottom ("they
lack revision history after a route change") is the sentence that will eventually be repeated to
a buyer by a salesperson who believes it.

§04 refuses the shape. Its tables look like a competitive analysis and are not one: each row is a
**citation** to public materials, a note about what those materials do not establish, and a
**demonstration to request** — the same disputed case, played by the incumbent. The section ends
with the sentence that decides this design: *"Until directly tested, leave feature absence,
category uniqueness, exclusive datasets and willingness to pay unresolved."*

So the register holds alternatives and refuses competitors. The difference is not terminology; it
is what the record can be used for.

**An alternative is a citation.** Publisher, title, item, source, retrieval date, page. Without
those, a row is an anecdote, and the API refuses it. Then the two sentences that carry the value:
what the materials show, and **what they do not** — `does_not_establish` is required, because it
is the part a reader would otherwise supply from imagination.

**An alternative cannot be characterised.** Five refusals guard the boundary, each naming the
field that carried the claim: `PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET` for features, capabilities,
absences and weaknesses; `MARKETING_IS_NOT_EVIDENCE` for claims, benchmarks, awards, case
studies, growth and acquisitions; `FUNDING_ROUND_IS_NOT_A_CAPABILITY` for money raised;
`ALTERNATIVE_CANNOT_BE_RANKED` for scores and comparisons; `NO_FINDING_AGAINST_A_NAMED_PARTY`
for customer and violator findings. Refusing the *field* rather than the *intent* is deliberate:
a sentiment filter can be argued with, a column that does not exist cannot.

**A demonstration is a request, not a result.** §04's nine tasks are codes, not prose, because
the point of the exercise is that two alternatives are asked the *same* question against the
*same* case, and prose cannot be compared. What comes back is `OFFERED` or `REFUSED` with the
reason. There is no `RAN` and no score: a demonstration that has run is a replay, bound to one
redacted case, measured in staff minutes on both sides — its own record, in its own PR. Allowing
a result field here would have collapsed that distinction on day one, and every later report
would have inherited a number nobody measured.

**The state is derived.** `PUBLIC_MATERIAL_ONLY`, then requested, offered, refused or partly
answered — computed from the ask rows on every read, never stored. A stored state would be an
opinion; a derived one is a fact about the register. It also means the register cannot be "marked
as assessed", because there is no such transition to write.

**The four unresolved items are printed.** `feature_absence`, `category_uniqueness`,
`exclusive_dataset` and `willingness_to_pay` appear as `UNRESOLVED` on every payload and in the
summary, next to `gap_established: false` and `capability_inferred: false`. A future PR that
wants to resolve one of them has to change that line in public, which is the point: §04's
discipline should be visible in the output, not buried in a style guide.

**The register starts empty.** Ten rows exist in the plan as discovery hypotheses, including one
about a different state's action plan. Seeding them would make the software assert a market
claim the team has not checked, which is exactly the error this section describes. An empty
register that says all nine tasks were never asked is more useful than a seeded one.

The honest limit: this PR builds the discipline, not the evidence. It makes a capability gap
*unsayable* until somebody replays the case. Whether the gap exists — and whether an incumbent
reproduces the workflow with one day of configuration, in which case the plan says to licence a
connector rather than build a platform — is a question for a replay this repository does not yet
contain, and the register says so on every read.
