# 59 — An arrangement is not an exercise

G4 asks Security, privacy and duty owners to attest a shadow observation: A20–A21,
a contact drill, the notification clocks, language comprehension, availability
fallback and the register of unresolved issues. Six of those seven are not facts
about a case. They are properties of the *running system* — the clock that starts
when an incident is noticed, the receipt that works when the network does not, the
number that answers at 02:00.

That makes G4 the gate where the honest answer is sometimes "nothing was
observed", and the design question is what to do with it.

G3 answered a nearby question strictly: if a records reviewer examined nothing,
the gate refuses, because the reviewer has attested nothing at all. Carrying that
rule into G4 would have produced a gate that cannot be signed in a system that has
been lucky. An incident clock cannot be watched running in a month with no
incident. A register with nothing open has nothing to review. Requiring some
incident to have happened before a release can be signed would make the release
process a reason to raise incidents, which is precisely the incentive a duty
register exists to prevent.

So G4 follows **G2's** rule instead: an item with nothing to examine is
`NOTHING_TO_CHECK`, named in `nothing_checked`, and it does not block the
signature. The reasons the difference is defensible:

* **The subject differs.** G2's items are techniques exercised against a case; G3's
  are examinations of one archive; G4's are *arrangements*, and some arrangements
  can only be observed once something has happened. An arrangement with no
  occasion to prove itself is still an arrangement, and its shape — separate
  clocks, an offline receipt, declared fallbacks — can be checked.
* **The record still says so.** `NOTHING_TO_CHECK` is never counted as a pass. It
  is a separate list, and inside the item the individual checks that had nothing to
  examine are marked `skipped`, so a reader can tell "watched and fine" from "not
  watched".
* **The alternative is worse.** A gate that cannot be signed without an incident
  teaches the organisation to manufacture one, and the register that follows would
  record manufactured incidents. A gate that reports what it did not observe
  teaches it to say so.

The rule that *does* block is the one that matters: an arrangement the observation
**watched fail** — an attestation out of date, a lapsed fallback, a locale falling
back to English, an undetermined incident read as "no duty" — refuses the
signature with `G4_EVIDENCE_INCOMPLETE`, names the items, and hands them to the
owners who can close them.

Two smaller decisions follow the same instinct as ADRs 57 and 58.

**An empty register is reported, not passed.** The register item originally
contained a check that was always true — "an issue is open or the register is
empty". That is the identity that cannot fail (ADR 57) wearing a different coat:
it would have reported a pass for a system whose register deliberately held
nothing. It is now a skipped check, so an empty register reads as
`NOTHING_TO_CHECK` and lands in `nothing_checked`, where a reader will notice it.

**An observation cannot be taken during an outage.** Recording needs a grant, and
every grant consults `operations.reliance_block`. So while a blocking dependency
is unavailable, the observation is refused with `503 DEPENDENCY_UNAVAILABLE`
rather than written as though the system were healthy. A summary of the
arrangements produced while the database is down is exactly the document that
should not exist — and the item that would have caught it (the fallback drill
being stale) is the one the outage would have hidden. The reliance state at the
moment of observation is still stored alongside the item, because *when* an
observation was taken is part of what it says.

The remaining gate, G5, is about a project that has ended: counts, measured
burden, price realised, and the policy for the next one. Its numbers will be
computed from cases that exist, so its version of this question will be about
whether a count of zero is an answer or an absence.
