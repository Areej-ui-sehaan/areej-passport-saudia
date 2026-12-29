"""PR-45 HTTP surface: the shadow-observation record G4 is signed against.

``POST …/shadow-observation`` observes the running arrangements — the incident
clocks (A20), the offline receipt (A21), the contact drill, the notification
clocks in force, every locale, the tested fallbacks and the unresolved issues
register — and records what it saw, item by item.  ``GET …/shadow-observation``
returns the current record and its history; ``GET …/shadow-observation/g4``
returns the references a signature should cite, or refuses and names the items
that failed and the owners who can close them.
"""
from __future__ import annotations

from . import shadow_observation
from .auth import Actor
from .db import Store


class ShadowObservationHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_shadow_observation(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, shadow_observation.record_shadow_observation(
            self.store, actor, project_id=params["project_id"],
            batch_id=body.get("batch_id") or (query or {}).get("batch_id") or None)

    def shadow_observation_snapshot(self, actor: Actor, params, query, body):
        return 200, shadow_observation.shadow_observation_snapshot(
            self.store, actor, params["project_id"])

    def shadow_observation_g4_evidence(self, actor: Actor, params, query, body):
        return 200, shadow_observation.g4_evidence(
            self.store, actor, params["project_id"])
