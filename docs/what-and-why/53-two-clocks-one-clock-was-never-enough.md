# 53 — Two clocks, and the four things a clock alone does not give you

**Decision.** PR-39/A20 is written as a single sentence about time — a cyber
incident noticed at 14:00 IST is due at 20:00 IST, an environmental notice is due
at once — and it is tempting to implement exactly that: a due-time column, an
arithmetic helper, a countdown. The row asks for six things, and five of them are
about what surrounds the timer:

1. the incident is **qualifying**, which is a decision somebody takes;
2. the retention that applies is the retention that **applied**, not today's note;
3. **preservation** stops a disposal rather than describing one;
4. a reader sees the incident **their role allows**, and is told what was withheld;
5. **minimisation** happens when the data is collected, not only when it is
   audited;
6. DPDP obligations follow the **version commenced**, not the newest row.

**Why each of those was a real gap rather than a nicety.**

*Without a qualification*, "not a qualifying incident" is the easiest sentence in
the system to say and the hardest to be held to. It also collides with the closure
rule: an incident could not be closed without a notification, so the only way to
close a false alarm was to file a notification that never happened — or to leave
the incident open forever. With a recorded `NOT_QUALIFYING` assessment and a
mandatory basis, the false alarm closes as `NO_DUTY`, and the refusal teaches the
next person the route (`RECORD_A_NOT_QUALIFYING_ASSESSMENT`).

*Without versioned retention*, a re-declared period silently rewrote history: an
incident that began under a 180-day note would report 30 days after somebody
shortened it, which is exactly the change a disposal argument would want. A
declaration is now a dated version, and the incident records the version it
relied on. The one fallback — an instant that predates every declaration — is
named `EARLIEST_VERSION` and reported, because an invented applicability date is
worse than an honest approximation.

*Preservation that is only a report* is a suggestion. `preservation()` describes
windows; `request_log_disposal` refuses while one is open, names the incidents
holding the class, records the attempt either way, and lets the disposal through
once the last window closes. Closing an incident ends the response, not the
retention.

*Disclosure* was the sharpest defect: `incident_clocks` had no owner, so any
reader with `search` saw every organisation's incidents — a cross-party leak in a
multi-organisation case. Ownership plus field classes fix it, and the interesting
part is what the narrowed reader gets: not a shorter record, but the record *and*
a `redactions` list saying which classes were withheld, why, and who would see
them. A view that hides its own shape is worse than one that admits it.

*Minimisation at collection*: the audit scan proves what the platform did not log.
It cannot stop a note that says "call the reporter on 9876543210". The write path
now refuses it, naming the matched class and never the value, because a refusal
that repeats the number has moved the personal data into a second place.

*DPDP versions*: `ORDER BY version DESC` answered "what is the newest row", not
"what was in force". An amendment commencing in 2027 made a 2026 incident record
`COMMENCES_LATER`, i.e. the platform told the reader no obligation existed at the
moment one did. Resolution is now by commenced version at the relevant instant,
ordered numerically.

**Alternatives considered.**

1. *A single incident row with two due columns.* Rejected (ADR 43): one row to
   close means one closure closes both obligations, which A20 forbids.
2. *Treat an environmental notice as a cyber incident with 0 hours.* Rejected:
   `None` (immediate) and `0` (a window that has already expired) are different
   claims, and the second reads as a breach. `remaining_seconds == 0` with state
   `DUE_NOW` is the honest rendering of "at once".
3. *Hide restricted fields silently.* Rejected: a reviewer cannot tell a short
   incident from a redacted one, and would assume the first.
4. *Require qualification before any closure.* Tempting, but it would have made a
   notified incident unclosable until somebody re-opened the assessment, and it
   changes the existing contract for no gain. The rule is aimed where it matters:
   replacing a **notification**.
5. *Recompute preservation from current declarations at read time.* Rejected: that
   is precisely the silent rewrite the versioning exists to prevent.

**Consequences.** An incident is now a small dossier — its clock, its assessment,
the retention versions it relied on, its preservation windows and its disposal
history — and each reader sees the part of it their role justifies. The costs are
honest ones: a false alarm takes a sentence and a signature to close; shortening a
retention period no longer shortens the windows already running; and a disposal
attempt while an incident is live is refused with the ids it is waiting for.
