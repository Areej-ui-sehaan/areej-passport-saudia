# 50 — Custody is a place, not an absence

**Decision.** Every litre a batch holds is in exactly one custody state, and the
ledger says which: `at_source`, `in_transit`, `at_destination` (accepted with a
receiver's record), `unproven_acceptance`, `returned`, `rejected_awaiting_disposition`,
`reused_internally`. Material that has left the source gate and is in none of the
resolved states is reported as **unexplained** — a statement of ignorance that is
never absorbed into the site balance. A trip closes only when its litres are
accounted *and* the accepted portion is backed by a receiver-supplied record; a
proposal moves nothing until it is dispatched, and once.

**Context.** PRD §09 gives a table of six events (proposed trip, gate out,
partial acceptance, rejection, return, closure), each with the evidence it
requires and the accounting treatment it earns, and A17 replays one of them: 7 kL
out, 6.8 kL accepted, 0.2 kL returned, 0.7 kL left at a 12 kL site. The earlier
implementation got the arithmetic right — `site_balance = opening − Σ accepted` —
and got five things it could not see:

* a **dispatch** and a **proposal** were the same row, so a planned trip moved
  stock the moment it was typed;
* a **receipt** was a set of three numbers with no receiver, no document
  reference, no observation time and no exceptions, so "destination proof" was
  whatever the last writer called it;
* an **acceptance** closed a trip on its own, which is how a gate pass becomes
  destination evidence;
* a **rejection** silently closed too: the rejected litres were "accounted" and
  nothing recorded where they went;
* **waste documents** were free text, so "is a manifest present?" was not a
  question the system could answer, and nothing said a challan is not a manifest.

## Why the ledger, and not just the balance

The site balance is a number about the batch. Custody is a fact about the
material, and the two are not the same: with a rejection in play the balance says
6 kL and the material is 6 kL at the destination, 5 kL at the source and 1 kL
sitting somewhere nobody has written about. If the ledger only kept the balance,
the 1 kL would be invisible until a closeout disagreed with a tank dip — and then
the disagreement would look like a measurement problem rather than an unwritten
decision.

Naming "unexplained" is the point. It is not a fourth kind of storage; it is the
system declining to guess. It decomposes into the three states that resolve it:
material still in transit (`AWAITING_DESTINATION_RECORD`), material recorded as
accepted without the receiver's record (`DESTINATION_PROOF_MISSING`), and rejected
material with no disposition (`REJECTION_AWAITING_DISPOSITION`). Each has a
distinct cure, which is why each has a distinct code.

## What was chosen

* **`trip_state`: proposed or dispatched.** A proposal reserves stock (bounded by
  what exists: `RESERVATION_EXCEEDS_BALANCE`) and records no movement;
  `dispatch_trip` converts it once (`ALREADY_DISPATCHED` on a second attempt), and
  only a dispatched trip counts as in transit. A dispatch is bounded the same way
  (`OVER_DISPATCH`), so no sequence of rows can move more than the batch holds.
* **The receipt is the receiver's record.** It carries `source` (the receiver's
  document reference), `observed_at` (when the gate saw it), `received_by_org` /
  `received_by_person` and `exceptions_text`. `source` also writes a
  `consignment_proofs` row in the same transaction.
* **Proof is a row, not a flag.** A proof may name a receipt, or cover a whole trip
  up to `proven_litres`. This is how a gate-only trip is closed later:
  `record_destination_proof` after the slip arrives.
* **Rejection keeps its custody.** A rejected volume earns no destination credit,
  is not at the source, and closes nothing until `record_rejection_disposition`
  says it was `returned` (back at source), `disposed_at_destination`, or
  `escalated` (still off-site, still unresolved).
* **Waste documents are typed and never move stock.** `doc_type` must be in the
  catalogue (desk spellings normalise onto it), naming a `regime` requires the
  `determination_ref` that placed the movement there, the requirement set names
  the manifest, and `enters_volume_identity` is always false.
* **Closeout reads the same ledger.** `DESTINATION_PROOF_MISSING`,
  `REJECTION_AWAITING_DISPOSITION`, `WASTE_RECORDS_MISSING` and
  `CHALLAN_IS_NOT_A_MANIFEST` are closure blockers, so reconciliation and closure
  cannot tell different stories about the same material.

## Consequences

* `consignments`, `consignment_receipts` and `waste_documents` gain columns; two
  tables are added. Existing rows read as `trip_state='dispatched'` with no
  source, so a pre-PR-36 receipt now shows as *unproven* rather than closing its
  trip — deliberately: the proof never existed, and inventing one would be worse
  than reporting its absence.
* A receipt recorded without `source` still returns `201` and still moves the
  balance (the material did leave), but the trip reports
  `DESTINATION_PROOF_MISSING` until a proof row arrives.
* Amounts are unchanged: `site_balance = opening − Σ accepted` is still the
  identity A17 asserts, and returns are still excluded from `accepted` because
  they never left permanently.
