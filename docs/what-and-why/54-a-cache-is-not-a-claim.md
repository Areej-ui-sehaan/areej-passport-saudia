# 54 — A cache is not a claim

**Decision.** A21 is written as a sentence about a *screen*: after a
disconnection, nothing on it may still suggest current permission. The tempting
implementation is a rule in the renderer — `if not online: hide the badge` — and
it is wrong for a reason worth naming, because the same mistake recurs:

> A rule about what a screen may show is not the same thing as a record of what
> the screen was given.

A renderer knows it is offline only if it is asked. A cached JSON body, a
service-worker copy, a printed screenshot, a second client built next quarter —
each of those reads the same fields and applies its own rule. If the field is
present and only *interpreted* as stale, then every reader has to remember the
interpretation, and one of them will not.

So PR-40/A21 is implemented as **shape, not policy**:

1. a **bundle** is issued and stored (`field_offline_bundles`): batches,
   locales, issuer, `as_of`, `expires_at`, a `sha256:` digest and the payload;
2. the payload has **no** `permission_indicators`, **no** `permission_withheld`
   and **no** `status` key at all — it carries `recorded_status` and
   `status_as_recorded_at`, which are different names for a different claim;
3. the live receipt, offline, keeps the status value but adds
   `status_state: "RECORDED_ONLY"`, `status_is_current: false` and
   `withdrawn_offline: ["permission_indicators", "status"]`, so the screen can
   say *what it lost* rather than merely not showing it;
4. `CACHE_CONTRACT` publishes both halves — `cacheable`, `never_cached` — so
   the thing a client is allowed to keep is data with a name, and
   `expires_after_minutes` gives it a life;
5. `verify_offline_bundle` **refuses** an expired or altered bundle instead of
   downgrading it. A downgrade is a claim that something is still usable; a
   refusal is a fact.

**Why "recorded only" and not simply "hidden".** The person at the gate does not
only need to know that permission is unknown; they need to know what was on
record when the device last spoke to the server, or they cannot describe their
situation to anybody. Deleting the value to satisfy the rule would make the
screen less true, not more. The rule is therefore about *marks of currency*, not
about the value: the status stays, every word and flag that made it current
goes.

**The same shape argument decides the count.** "An uploaded receiver letter does
not increase the jointly signed count" can be implemented as a subtraction —
count everything, then subtract uploads — and that is how a count drifts: the
subtraction has to know every artefact kind that might be uploaded, and the next
kind added to the system silently starts counting. So participation is computed
from **acts**: a sealed revision, and a verified decision with
`is_authorisation = 1` whose `revision_id` is exactly that revision. Anything
else cannot enter the mode by construction. An upload is then not "not counted"
(an absence) but *named as excluded* (`excluded_artefacts`: id, kind, batch,
`counted: false`, reason), because an operator asked "why is this case not joint
when the letter is on file?" needs an answer in the response, not in a
specification.

**And performance is reported by mode because a count is not a rate.** Two modes
sit at the same number for opposite reasons: `attested_only` is often fast
because one party acted alone, `jointly_signed` is slower because a second party
had to act. Reporting only the count makes the difference invisible and invites
the reader to treat it as a failure of the field. So the report carries
`median_hours_seal_to_decision` and `measured_cases` per mode, with `null` — never
`0` — when a mode has nothing measured, and `needs_external_action` to say which
of the differences is structural. A median of zero hours would be a claim that
the work was instant; a null is a statement that no case measured it.

**Consequences.** The duty contact had to stop meaning "now": a lookup that
silently resolves to the current instant produces a screen (and a test) whose
answer depends on the hour it is read, so `find_contact(store, at=…)` threads
the instant through to the roster, and the receipt accepts `?at=`. "Nobody is
staffed" is answered with the next window that opens, in that contact's own
zone, then the uncovered duty groups, then the official channel — four steps, the
last of which does not depend on this platform at all. A receipt can now report
`available: false` and still hand the user somebody to call, which is what
"the user locates the duty contact" has to mean outside office hours.

**Rejected alternatives.** (a) Hiding the status offline — makes the screen less
true and hides the record the user needs. (b) Serving the ordinary receipt with
an `offline` flag and trusting clients — the flag is the rule again, in the
client. (c) Counting participation from `signed_artefacts` rows — an upload is an
artefact, and the row cannot distinguish an act from a copy of one. (d) Treating
an expired bundle as usable-with-a-warning — a device that has been offline for a
week has a week-old duty contact, and the warning is not what the person reads.
