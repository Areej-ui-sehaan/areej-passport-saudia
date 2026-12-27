"""PR-33 schema: the instrument that carries the authority, scoped.

PRD §06/§32 (row PR-33, acceptance A14): *scope the instrument to jurisdiction,
holder, parcel, phase, point and stream; distinguish fixed and continuing
validity, supersession, cancellation, exemptions and unresolved transition; a
blank expiry never passes.*

The instruments table already carried phase, point, stream and printed dates.
This module adds the rest — the jurisdiction the instrument speaks for, the
holder it belongs to, the parcel it covers, the transition state that keeps an
expired order from silently passing, and the record of what replaced or
cancelled it.  Everything is additive (ADR 11), so existing databases migrate.

Nothing here is a fact about the world: an instrument is a *record* of what the
issuing authority wrote, kept by a recorder who is never its issuer.
"""
from __future__ import annotations

PR33_COLUMNS = {
    "instruments": {
        # Where the instrument speaks.  Blank never passes.
        "jurisdiction": "TEXT NOT NULL DEFAULT ''",
        # The profile version whose assessment relied on it (blank for rows
        # recorded before this column existed).  Listing is by this link.
        "profile_version_id": "TEXT",
        # Supersession is a two-way fact: the successor names the predecessor
        # (supersedes_id) and the predecessor records who replaced it.
        "superseded_at": "TEXT",
        "superseded_by_instrument_id": "TEXT",
        # Cancellation is an act with a basis, not a status someone sets.
        "cancelled_at": "TEXT",
        "cancelled_by": "TEXT",
        "cancelled_basis_ref": "TEXT NOT NULL DEFAULT ''",
        "cancellation_reason": "TEXT NOT NULL DEFAULT ''",
        # An expired instrument under appeal or renewal is an *unresolved
        # transition*, which is not the same thing as an expiry the reviewer
        # has determined to continue.
        "transition_state": "TEXT NOT NULL DEFAULT 'none'",
        "transition_ref": "TEXT NOT NULL DEFAULT ''",
    },
    "authority_profile_versions": {
        # The jurisdiction the proposal sits in; an instrument speaking for a
        # different one cannot satisfy it.
        "jurisdiction": "TEXT NOT NULL DEFAULT ''",
    },
    "scope_findings": {
        # A documented determination names the scope it resolves, so a
        # determination for one parcel can never shore up another.
        "jurisdiction": "TEXT NOT NULL DEFAULT ''",
        "holder_org_id": "TEXT",
        "parcel_ref": "TEXT NOT NULL DEFAULT ''",
        "transition_ref": "TEXT NOT NULL DEFAULT ''",
    },
}

PR33_SCHEMA = ""
