# 56 — A name is not a record

PR-41 got the gates right in shape and wrong in substance for one row. The PRD
says G1 requires "current holding entity, phase, operative instruments **or**
exemption basis, receiver mode and accepted reporting route", so the gate
required those five phrases as items, and a signature that carried them passed.

Read the resulting record a year later. It says:

> G1 signed by the site EHS lead and the authorised legal reviewer. Evidence:
> current holding entity, phase, operative instruments, exemption basis, receiver
> mode, accepted reporting route. Ref: "G1 evidence".

It does not say *which* entity, *which* phase, *which* instrument, *which* route,
or when any of it stopped being true. The signature is complete and the record is
empty — and worse, it is empty in a shape that looks like a checklist someone
completed.

This is the difference between a **name** and a **record**. A name is a topic.
A record is an assertion with a referent: this entity, this phase, these
instruments, recorded by this person, in force from this date. A gate that
accepts names is a gate that accepts the *appearance* of evidence, and the
appearance is exactly what an audit finds first, because the names are always
there.

So G1's six facts now live in `discovery_records`, and the signature carries six
references to one row. Three consequences follow, and each was a decision.

**Records are superseded, never edited.** If the phase changes, a new record is
written and the old one points at it. The March signature stays attached to the
March record; when the release asks whether that signature still speaks for the
site, the answer is in the chain, not in a mutable column. Editing in place would
have made every past signature retroactively about the present — which is a way
of being always right and never auditable.

**The "or" is exclusive, and the excluded branch is not a gap.** "Instruments or
exemption basis" has three readings: instruments, exemption, or both. The PRD
means the first two. A record that offers both cannot be checked against either
(`BASIS_AMBIGUOUS`); a record that offers neither has a basis of nothing
(`BASIS_MISSING`). But the *other* branch of a valid record is not missing
evidence — an instruments record is not incomplete because it has no exemption.
Counting it would have made every correct record display one open item, and a
system that shows a permanent false gap teaches its reviewers to skip the list
where the real gap will one day appear.

**A citation can be true or stale, and the gate must say which.** Citing nothing
is `GATE_EVIDENCE_UNRESOLVED`; citing a record that has been superseded is
`GATE_EVIDENCE_STALE`, and the refusal names the record that replaced it. The
signer is then told what to do — sign again against the current record — rather
than being handed a generic "invalid". Unresolved and stale are different
failures: one means the evidence was never supplied, the other means it was
supplied and has since stopped being true. Collapsing them would lose the only
fact that matters when reconstructing what somebody knew.

One more, smaller: the accepted reporting route must run through a channel that
is allowed to carry it and was checked recently. A grievance mailbox is where a
complaint is heard, not where a discharge report is filed; a reference nobody has
verified in a year is a stale address. Both refusals name the purpose or the age,
so the fix is obvious: use the records channel, or check the reference.

The general rule, which the other gates will meet one at a time: **a gate may
require a record, but it may not require a list of words about a record.** When
`requires_refs` is set on a gate definition, an item name without a reference is
refused. G2–G5 still accept item lists because their records — field mappings,
A14–A18 results, proof history, the contact drill — are not yet artefacts this
system can resolve, and pretending otherwise would produce the same empty
checklist with a longer vocabulary. Each will set the flag when its row is built.
