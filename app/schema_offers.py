"""PR-67 schema: the offer cannot outrun the record it stands on (§03).

PR-65 wrote two boundaries into the interview register: four named reasons a person is out of the
first cohort, and a closed-arrangement fallback that records a **single-party position** and
refuses to be called two-party clearance. PR-66 proved a delivered sale from the client's copies.
Between them sits the thing a sales team actually produces — the offer — and that is where both
boundaries normally evaporate: somebody writes a proposal naming the prospect, the prospect is
later excluded, the arrangement turns out to be closed on one side, and the offer goes out
anyway because "we had already done the work".

So an offer names the register it is built from, declares the basis it stands on, and lists the
people it is built on. Nothing about that is decorative:

* ``sale_offers`` — the register, the offer reference, the scope, the **declared basis** (two
  party records, or a single-party position) and its status. A withdrawn offer keeps its row.
* ``offer_parties`` — one per person the offer is built on, with their role *in the offer* and
  the record that put them there. The gate is evaluated on write **and re-evaluated on every
  read**, because an exclusion or a closed arrangement can arrive after the offer was written —
  and when it does, the offer is blocked rather than quietly grandfathered.
"""
from __future__ import annotations

OFFERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sale_offers (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    register_id TEXT NOT NULL REFERENCES interview_registers(id),
    offer_ref TEXT NOT NULL,
    label TEXT NOT NULL,
    scope TEXT NOT NULL,
    basis TEXT NOT NULL
        CHECK (basis IN ('TWO_PARTY_RECORD','CLOSED_ARRANGEMENT_SINGLE_PARTY')),
    basis_ref TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','WITHDRAWN')),
    withdrawal_basis_ref TEXT NOT NULL DEFAULT '',
    withdrawn_at TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(organisation_id, offer_ref)
);

CREATE TABLE IF NOT EXISTS offer_parties (
    id TEXT PRIMARY KEY,
    offer_id TEXT NOT NULL REFERENCES sale_offers(id),
    interviewee_ref TEXT NOT NULL,
    role_in_offer TEXT NOT NULL
        CHECK (role_in_offer IN ('BUYER','RECEIVER','ADVISOR')),
    evidence_ref TEXT NOT NULL,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(offer_id, interviewee_ref)
);

CREATE TABLE IF NOT EXISTS offer_basis_changes (
    id TEXT PRIMARY KEY,
    offer_id TEXT NOT NULL REFERENCES sale_offers(id),
    from_basis TEXT NOT NULL,
    to_basis TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    changed_at TEXT NOT NULL
);
"""
