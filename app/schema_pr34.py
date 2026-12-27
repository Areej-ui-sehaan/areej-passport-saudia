"""PR-34 schema: three kinds of support, kept apart (PRD §06/§32, A15).

The row asks that site, network and destination obligations be evaluated
independently and that *a standing basis, an event-specific decision and a
verified inapplicability* be supported **separately**.  Separately means three
columns of fact, not one boolean:

* a standing basis covers a class of events and has its own validity window;
* an event-specific decision covers exactly one event (`event_ref`) and can
  accept or refuse it;
* a verified inapplicability is a reviewer's finding that the obligation does
  not arise — and it is only "verified" once a second officer confirms it.

Additive columns only (ADR 11).
"""
from __future__ import annotations

PR34_COLUMNS = {
    "evidence_docs": {
        # Which obligation the document speaks to (site/network/destination).
        # Blank keeps the historical destination behaviour.
        "obligation": "TEXT NOT NULL DEFAULT ''",
        # Event-specific decisions: the event they decide, the class of events
        # they cover, and the decision itself (accepted/refused).
        "event_ref": "TEXT NOT NULL DEFAULT ''",
        "event_class": "TEXT NOT NULL DEFAULT ''",
        "event_outcome": "TEXT NOT NULL DEFAULT ''",
        # A standing basis has a validity window of its own.
        "valid_from": "TEXT",
        "valid_to": "TEXT",
        "verified_at": "TEXT",
    },
    "scope_findings": {
        # Verified inapplicability is a two-officer fact.
        "verification_status": "TEXT NOT NULL DEFAULT 'recorded'",
        "verified_by": "TEXT",
        "verified_at": "TEXT",
        "verification_note": "TEXT NOT NULL DEFAULT ''",
    },
}

PR34_SCHEMA = ""
