"""PR-58 HTTP surface: the evidence-level scale (Delivery Plan §01, Gap 4).

Levels are a read model derived from facts the product already holds, so every route
here is a read.  Nothing on this surface can set a level: a caller who wants a higher
rung has to produce the fact that establishes it, through the route that records it
(``POST /v1/evidence-files/{id}/scan-status``, ``…/review-status``, ``…/attestations``,
``POST /v1/signed-artefacts/{id}/verify``).

Routes:

* ``GET /v1/evidence-levels/scale`` — the vocabulary: what each rung asserts and what
  it explicitly does not.
* ``GET /v1/evidence-files/{evidence_id}/level`` — one artefact's rungs, holes,
  currency, open deficiencies and the next action that would establish the next rung.
* ``GET /v1/batches/{batch_id}/evidence-levels`` — the case's ladder for a revision
  (``?revision_id=`` defaults to the current one).
"""
from __future__ import annotations

from . import evidence_levels
from .auth import Actor
from .db import Store


class EvidenceLevelHandlers:
    def __init__(self, store: Store):
        self.store = store

    def evidence_level_scale(self, actor: Actor, params, query, body):
        return 200, evidence_levels.scale()

    def evidence_level(self, actor: Actor, params, query, body):
        return 200, evidence_levels.level_for(self.store, actor,
                                              params["evidence_id"])

    def evidence_ladder(self, actor: Actor, params, query, body):
        return 200, evidence_levels.ladder(self.store, actor, params["batch_id"],
                                           revision_id=query.get("revision_id")
                                           or None)
