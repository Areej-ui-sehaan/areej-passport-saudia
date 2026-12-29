# 63 — Information is not an instruction, and a coincidence is not a cause

PRD §28 describes a layer that receives somebody else's work. That is a much easier
thing to build badly than a model, because the temptation is not to over-claim
accuracy — it is to over-claim *relevance*. Four decisions keep this layer from
becoming an opinion with a timestamp.

**A lead time has a sign, and a negative one is the finding.** The whole value of an
early-warning route is "we knew sooner"; the whole failure mode is believing it when we
did not. §28 defines lead time as the *existing* channel's first actionable timestamp
minus the *new* channel's, using the timestamp available to the **recipient**. Two
refusals follow. First, a notice carries `issued_at`, `available_at` and `received_at`
separately, and passing the issued time as the new-channel timestamp is refused
(`LEAD_TIME_FROM_ISSUANCE`), because the gap between observation and publication is the
provider's latency, not ours. Second, when the familiar channel was faster the number
is negative — and negative numbers are counted, listed and printed with
`hidden: false`. A system that clamps lead time to zero has quietly turned a negative
result into a successful pilot.

**Delivery is not an answer.** The route has four timestamps and they are not
interchangeable: dispatch, delivery, acknowledgement, resolution. Acknowledging before
delivery is refused; resolving without an acknowledgement is refused
(`ACKNOWLEDGEMENT_MISSING`). §28 says *"no unattended alert is counted as handled"* —
which, in practice, is the sentence that stops a report from improving because nobody
was at the desk. An unacknowledged alert stays unattended and appears in its own
column, and actionability is computed over **completed reviews only**, with open
reviews printed beside the ratio so the denominator cannot be gamed by leaving reviews
open.

**Temporal overlap is a different word from cause, and this schema has no word for
cause.** The risk in an advisory inbox is the sentence a human writes after seeing a
list of cases: "this project was affected". So the module never writes it. A link
records a reviewer's documented basis plus an optional, separately determined
contractor-sharing reference; a basis made of "same site", "same hour", "probably" or
"temporal overlap" is refused (`BASIS_IS_NOT_EVIDENCE`); `related_cases` returns
`POSSIBLE_TEMPORAL_OVERLAP` entries that are `responsible: false`, and the whole answer
carries `responsibility_assigned: false`. There is no column in `advisory_links` that
could hold a responsible project — which is a stronger guarantee than a check inside a
handler, because removing it would be a schema migration rather than an edit.

**A missing feed says so, and says nothing else.** §28 requires the literal sentence
"Monitoring information unavailable." when the feed is missing or stale, and then adds
the clause that makes it safe: *"The absence of a warning can never satisfy a passport
check or remove a hold."* So `feed_state` is a display, and every path through it
carries `affects_current_status: false`, `satisfies_passport_check: false` and
`can_remove_holds: false`. A test snapshots the holds table before and after every feed
state — including the stale one — and requires the snapshot to be identical. If
somebody later wants the inbox to clear a hold, they cannot do it by passing an
argument; they have to change the schema's answer, and the test will say so.

The same shape governs the advisory itself: a notice records `can_remove_holds`,
`can_satisfy_passport_check` and `affects_current_status` as constants, and A13's
replay asserts *"no false source claim"* against the registered source rather than
against the message's own account of who sent it. A message cannot authenticate its
sender; only the register can.
