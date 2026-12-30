"""PR-53 HTTP surface: §31's pilot register, reachable from the product.

PR-52 built the register as a library and a command line.  §31 is a *meeting*: the
owners sign, someone minutes the decisions, and both organisations read what remains
open.  That belongs on the documented surface, not in a shell, so this module puts
the six owner rows, their defaults, the decisions, the baseline versions and the
approvals behind the API — with the same refusals the library makes.

Routes, all authenticated:

* ``GET …/projects/{id}/pilot`` — the six rows, the defaults in force, the baseline
  version, the ADR log, and the participation mode the record may claim.
* ``GET …/projects/{id}/pilot/areas/{area}`` — one owner's evidence, decision and
  next action.
* ``GET …/projects/{id}/pilot/capabilities`` and ``…/{capability}`` — what each
  default withholds, and whether it is authorised.
* ``POST …/pilot/decisions``, ``GET …/pilot/decisions`` and
  ``POST …/pilot/decisions/{id}/withdrawal`` — §31's local decisions.
* ``GET …/pilot/baselines`` and ``POST …/pilot/baselines`` — the baseline versions
  and the update that puts the affected areas back to sign-off.
* ``POST/GET …/projects/{id}/pilot/approvals`` — the approval that names only
  capabilities a signed owner has evidenced.
* ``GET …/pilot/decision-log`` — ADR-01…ADR-06 with their reopen triggers.

Who may write is the register's own rule, not this module's: the four write paths go
through `pilot_signoff`, which requires the `pilot_signoff` action — the six owner
roles hold it, a preparer does not — and an MFA-verified session.  Reads of a
project's rows require access to that project, and a project the caller cannot see is
concealed rather than refused with an explanation.  The register's own history
(decisions, baselines, the decision log) is not project-bound, so it asks for the
org-level `search` action instead.
"""
from __future__ import annotations

from . import auth, pilot_signoff
from .auth import Actor
from .db import Store
from .errors import validation


def _limit(query) -> int | None:
    raw = (query or {}).get("limit")
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise validation("The limit is a whole number of rows.",
                         code="LIMIT_NOT_A_NUMBER", limit=raw)


class PilotSignoffHandlers:
    def __init__(self, store: Store):
        self.store = store

    # ----------------------------------------------------------- the state --
    def pilot_state(self, actor: Actor, params, query, body):
        auth.accessible_project_or_404(self.store, actor, params["project_id"])
        return 200, pilot_signoff.pilot_state(self.store, actor,
                                              params["project_id"])

    def pilot_area(self, actor: Actor, params, query, body):
        auth.accessible_project_or_404(self.store, actor, params["project_id"])
        return 200, pilot_signoff.area_state(
            self.store, actor, params["project_id"], params["area"])

    def pilot_capabilities(self, actor: Actor, params, query, body):
        auth.accessible_project_or_404(self.store, actor, params["project_id"])
        return 200, {"project_id": params["project_id"],
                     "capabilities": pilot_signoff.capabilities(
                         self.store, actor, params["project_id"])}

    def pilot_capability(self, actor: Actor, params, query, body):
        auth.accessible_project_or_404(self.store, actor, params["project_id"])
        return 200, pilot_signoff.capability(
            self.store, actor, params["project_id"], params["capability"])

    def pilot_decision_log(self, actor: Actor, params, query, body):
        auth.check_action(self.store, actor, "search")
        return 200, {"decisions": pilot_signoff.decision_log(),
                     "rule": pilot_signoff.RULE}

    # ------------------------------------------------------- the decisions --
    def list_pilot_decisions(self, actor: Actor, params, query, body):
        auth.check_action(self.store, actor, "search")
        limit = _limit(query)
        rows = pilot_signoff.decisions(
            self.store, area=(query or {}).get("area"),
            state=(query or {}).get("state"),
            limit=limit if limit is not None else 200)
        return 200, {"decisions": rows, "count": len(rows),
                     "defaults": {row["key"]: row["default"]
                                  for row in pilot_signoff.AREAS}}

    def record_pilot_decision(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, pilot_signoff.record_decision(
            self.store, actor, area=body.get("area"),
            decision=body.get("decision"),
            owner_person=body.get("owner_person"),
            owner_role=body.get("owner_role") or "",
            evidence=body.get("evidence"),
            effective_from=body.get("effective_from"),
            requirement_ids=body.get("requirement_ids"),
            changes_when=body.get("changes_when"),
            note=body.get("note") or "")

    def withdraw_pilot_decision(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, pilot_signoff.withdraw_decision(
            self.store, actor, params["decision_id"],
            reason=body.get("reason"))

    # ------------------------------------------------------- the baselines --
    def pilot_baselines(self, actor: Actor, params, query, body):
        auth.check_action(self.store, actor, "search")
        return 200, {"current": pilot_signoff.baseline(self.store),
                     "history": pilot_signoff.baselines(self.store),
                     "triggers": list(pilot_signoff.TRIGGERS)}

    def record_pilot_baseline(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, pilot_signoff.record_baseline_update(
            self.store, actor, reason=body.get("reason"),
            triggers=body.get("triggers"),
            affected_requirements=body.get("affected_requirements"),
            note=body.get("note") or "")

    # ------------------------------------------------------- the approvals --
    def list_pilot_approvals(self, actor: Actor, params, query, body):
        auth.accessible_project_or_404(self.store, actor, params["project_id"])
        state = pilot_signoff.pilot_state(self.store, actor,
                                          params["project_id"])
        return 200, {"project_id": params["project_id"],
                     "approvals": pilot_signoff.approvals(self.store),
                     "current": state["approval"],
                     "approved": state["approved"],
                     "state": state["state"],
                     "participation": state["participation"]}

    def record_pilot_approval(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, pilot_signoff.record_approval(
            self.store, actor, params["project_id"],
            release_ref=body.get("release_ref"),
            approvers=body.get("approvers"),
            capabilities=body.get("capabilities"),
            note=body.get("note") or "")
