"""PR-36 schema: custody of the material, proof of its arrival, waste records.

PRD §09 (off-site transport and receipt reconciliation) gives a table of six
events — proposed trip, gate out, partial acceptance, rejection, return, closure
— each with the evidence it requires and the accounting treatment it earns.  The
columns and tables here supply the facts that table names and the existing model
did not carry:

* a **proposed trip** is a reservation, not a movement (``trip_state``);
* a **gate-out** names its challan, custodian and destination
  (``challan_ref``, ``custodian_person_id``/``custodian_org_id``,
  ``destination_ref``);
* a **receipt** is a receiver-supplied record, so it carries the receiver's own
  document reference, who received it, when it was observed at the gate and what
  exceptions were written on it;
* a **destination proof** is its own row, because the slip can arrive after the
  gate record and must be able to close a trip later
  (``consignment_proofs``);
* a **waste document** is separately applicable: it names its regime and the
  determination that placed the movement in that regime, and it is never part of
  the volume identity (``enters_volume_identity``).
"""
from __future__ import annotations

PR36_COLUMNS = {
    "consignments": {
        # 'proposed' reserves stock; only 'dispatched' moves it (PRD §09).
        "trip_state": "TEXT NOT NULL DEFAULT 'dispatched'",
        "destination_ref": "TEXT NOT NULL DEFAULT ''",
        "challan_ref": "TEXT NOT NULL DEFAULT ''",
        "custodian_person_id": "TEXT",
        "custodian_org_id": "TEXT",
        "dispatched_by_person": "TEXT",
    },
    "consignment_receipts": {
        "source": "TEXT NOT NULL DEFAULT ''",
        "observed_at": "TEXT",
        "exceptions_text": "TEXT NOT NULL DEFAULT ''",
        "received_by_org": "TEXT",
        "received_by_person": "TEXT",
        "rejected_disposition_ref": "TEXT NOT NULL DEFAULT ''",
        "rejected_custody": "TEXT NOT NULL DEFAULT ''",
    },
    "waste_documents": {
        "regime": "TEXT NOT NULL DEFAULT ''",
        "determination_ref": "TEXT NOT NULL DEFAULT ''",
        "issued_by": "TEXT NOT NULL DEFAULT ''",
        # A waste document is evidence about a regime, never a volume movement.
        "enters_volume_identity": "INTEGER NOT NULL DEFAULT 0",
        "counted_litres": "TEXT",
    },
}

PR36_SCHEMA = """
-- Destination proof: the receiver's own record that the material arrived.  A
-- proof row may be written with the receipt (the receiver's slip was in hand) or
-- later, which is how a gate record that travelled alone becomes closed.
CREATE TABLE IF NOT EXISTS consignment_proofs (
    id TEXT PRIMARY KEY,
    consignment_id TEXT NOT NULL REFERENCES consignments(id),
    receipt_ref TEXT NOT NULL DEFAULT '',
    proof_type TEXT NOT NULL,
    reference TEXT NOT NULL,
    issuer_ref TEXT NOT NULL DEFAULT '',
    proven_litres TEXT,
    observed_at TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(consignment_id, receipt_ref, proof_type, reference)
);

-- Rejection disposition: rejected material is still somewhere.  It leaves
-- custody only when a disposition names where it went (returned, disposed at the
-- destination, or escalated), so a rejection cannot close a trip by itself.
CREATE TABLE IF NOT EXISTS rejection_dispositions (
    id TEXT PRIMARY KEY,
    consignment_id TEXT NOT NULL REFERENCES consignments(id),
    receipt_ref TEXT NOT NULL,
    disposition TEXT NOT NULL
        CHECK (disposition IN ('returned','disposed_at_destination','escalated')),
    reference TEXT NOT NULL,
    custody_holder_ref TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(consignment_id, receipt_ref)
);
"""
