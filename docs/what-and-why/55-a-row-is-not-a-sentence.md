# 55 — A row is not a sentence, and a signature is not a title

**Decision.** PRD §32 asks for a *minimum production decision record*: one row per
required decision, thirteen fields, every row referencing the same current
proposal or an explicitly applicable standing determination, and a single
mandatory row with unknown status preventing a positive external summary. It also
asks for *gate evidence by owner*: five gates, each with the reviewer accountable
for it and the record it requires.

Both could be satisfied by prose. A paragraph can say "site, network and receiver
are in order, reviewed by the EHS lead, evidence attached". This row is
implemented as tables and refusals instead, for four reasons that each cost
something specific.

**1. A sentence has no owner, a row does.** The failure mode the example
describes is not ignorance — the reviewer knows the receiver record is missing.
It is that the *gap has no address*. So `next_reviewer` is a column: a missing
`destination` row returns `owner_role: destination_operator`,
`action: VERIFY_RECEIVER_SCOPE`, and the summary names the role. A reader is never
left with "requirements outstanding" and no name.

**2. Repairs are per obligation, or the loop never ends.** "Supply more evidence"
is answered by re-uploading whatever is nearest to hand, which in this domain is
the site consent. So each obligation carries its own `satisfied_by` **and**
`not_satisfied_by`, and the second list is the important one: for `destination` it
names the site consent, the network agreement, and asking the contractor for the
same documents again. Re-recording the site row leaves the summary exactly as
withheld as it was — and that is a test, not a hope.

**3. "Current" must be one thing.** "Every row references the same current
proposal" collapses if *current* is whichever revision a row was written against.
The current proposal is the case's latest revision; a row must carry it, or carry
a standing determination that actually applies — same obligation, same parcel,
point, phase and stream, same holder, inside its own window. A row that references
an older proposal is not re-used and not deleted: it is returned as
`excluded_rows` with `PROPOSAL_NOT_CURRENT`, because a row written against an old
proposal is a *different claim*, not a stale duplicate of the current one.

**4. A gate's signature is worth the role, or it is worth nothing.** "Evidence by
owner" is only a control if the owner is the one who signs and the record is the
one enumerated. Hence: the accountable role signs or nobody does
(`GATE_REVIEWER_NOT_ACCOUNTABLE` names the roles that could); the record must
cover every required item (`GATE_EVIDENCE_INCOMPLETE` lists the missing ones) and
nothing else (`GATE_EVIDENCE_UNRECOGNISED`); one person cannot be two signatures
(`SAME_PERSON_CANNOT_HOLD_TWO_ROLES`); a role signs once, and a second person in
that role is not a second check (`GATE_ROLE_ALREADY_SIGNED` names the first);
G3's signer cannot be the person who sealed the case (`GATE_SIGNER_IS_RECORDER`).
Re-signing your *own* role replaces it, so extending an item list does not leave
two half-signatures behind.

**Why the gate items are data.** The PRD's "required record" column is a promise
about what a gate covers. Kept as prose it drifts the first time a document is
renamed; kept as `GATES[gate]["items"]` it fails loudly when the evidence offered
does not match, and a test can assert that G4's list still contains
`a20_result`/`a21_result` and G5's still contains the participation counts.

**Why the re-run rule is executable.** "Run A14–A21 with every affected release
and before activating a new state or a materially different receiver" is true only
if something notices the activation. Three triggers — `RELEASE_CHANGE`,
`NEW_STATE`, `MATERIALLY_DIFFERENT_RECEIVER` — make earlier gate evidence stale
and put the release back on `HOLD` with the eight acceptances listed by name and by
the module that replays each one.

**Why permission does not travel with structure.** "A new project may reuse data
structures and fixture logic. It may not inherit a prior site's discharge
permissions." The tempting convenience is to clone a project and disable the
permissions afterwards; the safe shape is that the copy function cannot copy them
at all. `structure_template()` enumerates the reusable parts and
`never_reusable` enumerates instruments, standing determinations, authorisations,
route assessments and decision rows; `create_from_template()` computes
`inherited_counts` after creation and reports zeros, and a new case under the new
project reports all three decisions `UNKNOWN`.

**Consequences.** A case with nothing on file now answers with three rows and no
summary instead of an empty success. A standing basis is a scoped, dated record
rather than a note. A release cannot be declared ready by one enthusiastic
reviewer. And `python3 -m app.decision_record pr41` replays the whole thing,
including the sentence from the PRD's own example, so the claim in this ADR can be
checked in one command.

**Rejected alternatives.** (a) A prose "readiness" field — no owner, no remedy,
no test. (b) Deriving the record from the route assessment alone — PR-34 answers
*whether a dimension is satisfied*; it does not carry the legal entity, the
controlling clause or the receiver evidence mode, and it cannot say who owns a
gap. (c) Treating an uploaded document as satisfying whichever obligation it
mentions — that is exactly the loop the example describes. (d) Copying a project
with its instruments and relying on a flag — a flag is a promise that the next
code path will honour it.
