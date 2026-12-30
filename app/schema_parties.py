"""PR-61 schema: the notice recipient as a standing party (Delivery Plan §02).

No new table: the four parties already live in ``project_parties``, one row per role, and
``notice_recipient`` is a role like the others.  The one addition is on the notice itself —
the basis on which a party other than the designated recipient was served, kept beside the
notice so a reader can see what was relied on rather than having to reconstruct it from an
audit payload.
"""
from __future__ import annotations

PARTIES_COLUMNS = {
    "escalation_notices": {
        # Empty means "the designated recipient, no special basis"; anything else is the
        # basis supplied when a formal notice went to a different party.
        "service_basis_ref": "TEXT NOT NULL DEFAULT ''",
    },
}
