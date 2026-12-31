"""PR-65 HTTP surface: who gets the first call, and who not yet (§03).

Organisation-scoped, like the rest of the demand work: the interview register exists before a
project does. A register belonging to another organisation is concealed as `404`.

Eleven routes, and one of them refuses on purpose:

* ``GET  /v1/demand/interview-registers`` — the registers.
* ``POST /v1/demand/interview-registers`` — open one, optionally citing the survey claim that
  prompted it.
* ``GET  /v1/demand/interview-registers/{register_id}`` — the people, their positions and any
  closed arrangement.
* ``POST /v1/demand/interview-registers/{register_id}/interviewees`` — one person.
* ``POST …/interviewees/{interviewee_ref}/motive`` — the cost that earns a first call.
* ``POST …/interviewees/{interviewee_ref}/exclude`` — one of §03's four named exclusions.
* ``POST …/interviewees/{interviewee_ref}/withdraw-exclusion`` — what changed.
* ``POST …/interviewees/{interviewee_ref}/closed-arrangement`` — the single-party fallback.
* ``GET  …/interviewees/{interviewee_ref}/closed-arrangement`` — what it does and does not
  support.
* ``POST …/closed-arrangement/attest-two-party`` — **always refuses**: a fallback is not the
  thing it stands in for.
* ``GET  …/first-cohort`` — who gets the first call, who not yet, who is out, and why.
"""
from __future__ import annotations

from . import interviews
from .auth import Actor
from .db import Store


class InterviewHandlers:
    def __init__(self, store: Store):
        self.store = store

    def interview_registers(self, actor: Actor, params, query, body):
        return 200, interviews.list_registers(self.store, actor)

    def open_interview_register(self, actor: Actor, params, query, body):
        return 201, interviews.open_register(
            self.store, actor, label=body.get("label"), purpose=body.get("purpose"),
            as_of=body.get("as_of"), target=body.get("target", 5),
            claim_id=body.get("claim_id") or "")

    def interview_register(self, actor: Actor, params, query, body):
        return 200, interviews.get_register(self.store, actor, params["register_id"])

    def record_interviewee(self, actor: Actor, params, query, body):
        return 201, interviews.record_interviewee(
            self.store, actor, params["register_id"],
            interviewee_ref=body.get("interviewee_ref"),
            display_name=body.get("display_name"),
            organisation_label=body.get("organisation_label") or "",
            role_in_decision=body.get("role_in_decision"),
            source_ref=body.get("source_ref"),
            interview_date=body.get("interview_date") or None,
            interview_method=body.get("interview_method") or "",
            asked=body.get("asked") or "", answer=body.get("answer") or "")

    def record_purchase_motive(self, actor: Actor, params, query, body):
        return 200, interviews.record_motive(
            self.store, actor, params["register_id"], params["interviewee_ref"],
            motive_kind=body.get("motive_kind"), evidence_ref=body.get("evidence_ref"),
            evidence_on=body.get("evidence_on"), note=body.get("note") or "")

    def exclude_interviewee(self, actor: Actor, params, query, body):
        return 200, interviews.exclude(
            self.store, actor, params["register_id"], params["interviewee_ref"],
            reason=body.get("reason"), note=body.get("note") or "",
            basis_ref=body.get("basis_ref"))

    def withdraw_interviewee_exclusion(self, actor: Actor, params, query, body):
        return 200, interviews.withdraw_exclusion(
            self.store, actor, params["register_id"], params["interviewee_ref"],
            basis_ref=body.get("basis_ref"))

    def record_closed_arrangement(self, actor: Actor, params, query, body):
        return 201, interviews.record_closed_arrangement(
            self.store, actor, params["register_id"], params["interviewee_ref"],
            arrangement_ref=body.get("arrangement_ref"),
            known_party=body.get("known_party"),
            unknown_party=body.get("unknown_party"),
            basis_ref=body.get("basis_ref"),
            both_parties_reachable=bool(body.get("both_parties_reachable")))

    def closed_arrangement(self, actor: Actor, params, query, body):
        return 200, interviews.get_closed_arrangement(
            self.store, actor, params["register_id"], params["interviewee_ref"])

    def attest_closed_arrangement(self, actor: Actor, params, query, body):
        # Refuses on every call: the route exists so the boundary is reachable over the wire.
        return 200, interviews.attest_two_party_clearance(
            self.store, actor, params["register_id"], params["interviewee_ref"])

    def first_cohort(self, actor: Actor, params, query, body):
        return 200, interviews.first_cohort(self.store, actor, params["register_id"])
