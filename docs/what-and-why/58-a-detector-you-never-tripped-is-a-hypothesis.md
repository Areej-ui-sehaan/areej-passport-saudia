# 58 — A detector you never tripped is a hypothesis

Every archive verifier passes on good archives. That is the easy half, and it is
the half that gets demonstrated: build a package, verify it, show a green tick. It
proves the software runs. It does not prove the verifier *detects* anything,
because a verifier that returns `VERIFIED` unconditionally produces the same
transcript.

The PRD asks G3 for "a deliberately incomplete evidence package". Read as a
deliverable, that is odd — why would you want a broken archive? Read as an
instruction, it is the only way to know the verifier works: **trip the detector on
purpose, and record that it went off.**

So the signed-history record builds the archive twice. Once as it is, verified to
`VERIFIED_WITHIN_SCOPE`. Then with one file removed — deterministically, the first
in sorted order, so the record is reproducible — verified to `INCOMPLETE`, with
`MISSING_REQUIRED_FILE` among the reasons and the removed path named. The check
that matters is not either outcome; it is that the two differ. Both are stored in
the record's detail, so the reviewer signing G3 signs a demonstration rather than
an assurance.

This generalises to a question worth asking of any control in this system: **what
would make it fail, and has that ever been observed?** If nothing would, the
control is decoration. If something would but nobody has watched it happen, the
control is a hypothesis. PR-43 hit the same wall from the other side: a
reconciliation between a module's buckets and its own total cannot fail, so it
proves nothing (ADR 57). Here the trap is a detector nobody has tripped; there the
trap was an identity that cannot break. Same test, both times: name the failure,
then cause it.

Two smaller decisions in G3 follow the same instinct.

**A withdrawal must be additive.** "Proof history survives withdrawal" is a claim
about a sequence of records, and it is easy to satisfy falsely by deleting the
decision and keeping a status field. So the checks require the decision row to
still exist with `verification_status = verified`, its `reliance_status` to have
become `withdrawn`, the audit trail to hold both events, and an archive built
*afterwards* to still carry the decision in `readable/decisions.md` and the
withdrawal in `readable/chronology.md`. A system that erased the decision would
pass "the status is right" and destroy the history it exists to keep.

**The record examines; it does not act.** It would have been convenient for
`record_signed_history` to withdraw the authorisation itself so its own check
could run. That would make the archivist's examination a mutation of the case, and
it would let a reviewer manufacture the conditions for their own attestation. So
the withdrawal is somebody else's deliberate act: until it has been exercised, the
item is `NOTHING_TO_CHECK` — and, unlike G2, that **blocks** the gate
(`G3_EVIDENCE_NOT_RUN`). Product and engineering can sign "we exercised what the
case gave us"; a records reviewer cannot sign "I examined nothing".

The rule for the two gates remaining: if the evidence is an examination, the
record must show the examination happening — including the part where it says no.
