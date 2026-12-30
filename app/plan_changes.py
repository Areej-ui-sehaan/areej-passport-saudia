"""PR-57: a change of plan as a first-class business outcome (Delivery Plan §01).

§01 ends with a sentence that is easy to read past:

    Record a refusal or change of plan as a valid business outcome.

The refusal half has been a decision intent since PR-16/17.  The change-of-plan half
never arrived: a deviation exists in this product today as a sentence in
``execution_reports.deviations_text``, as ``batch_revisions.change_reason`` on a
correction, and as a ``DOCUMENTED_CHANGE`` litre bucket in closeout.  Each of those is
something; none of them says **what the plan was, what it became, who decided it, and
whether the case can still be read as evidence for the plan it was sealed under**.

That last clause is the PRD's own warning (§25): *"Do not label a mitigated case as
evidence for the original proposal."*  A product that records a diversion only as
prose cannot honour it, because nothing in the record knows the plan changed.

So this module records one thing well: **a change of plan**, as a citable outcome.

**The plan is cited, not pointed at.**  A case's plan is the packet it was sealed and
sent with.  The change stores a *frozen* copy of that plan — destination, route,
receiving point, quantity, event purpose, evidence count — beside the packet digest it
was read from.  The sealed packet is never edited; a pointer would drift with the next
revision and a citation cannot.

**What the kind requires is what is stored.**  ``DIVERTED`` needs a new destination,
route or receiving point; ``RESCHEDULED`` needs the new date; ``QUANTITY_REVISED``
needs the new volume (a rate is refused: PR-35 says a rate is not a volume);
``ABANDONED`` refuses a new destination, because an event that did not happen has no
new route; ``REVERTED_TO_PLAN`` refuses everything, because its whole content is that
the sealed plan stands again.  A change that changes nothing is refused
(``PLAN_CHANGE_IS_A_NO_CHANGE``) — a record that states no change would manufacture an
outcome.

**A change of plan is a fact, so what it cannot prove is named rather than refused.**
The world moved; refusing to record it would be the worse error.  A diversion to a
destination the project's own authority profiles do not name is filed with
``NEW_DESTINATION_NOT_IN_THE_PROFILES``; a reschedule into a date outside the
authorisation window is filed with ``NEW_DATE_OUTSIDE_AUTHORITY_WINDOW``; a decision
recorded before the change is filed with ``DECISION_PREDATES_THE_CHANGE``.  Each names
the next action and none of them pretends the product has verified anything.

**What was known when is computed, not self-declared.**  ``known_when`` is derived from
the case's own execution reports: a change decided after the earliest reported activity
is ``AFTER_ACTIVITY``, and with no authority named that also raises
``CHANGE_DECIDED_AFTER_ACTIVITY`` — the exception path PRD §20 describes, which this
record points at rather than fabricates.

**It is not a decision, and it changes no status.**  ``changes_status`` is ``false`` in
every answer, no decision/signature/submission row is written, and the case's own
status is still evaluated for the sealed plan — ``status_applies_to`` says so out loud
rather than letting a reader assume the status is about the new plan.

**A change is superseded, never deleted.**  Each new change names the one it replaces
(``supersedes_change_id``) and the predecessor stays ``SUPERSEDED`` in the record; an
abandoned plan takes no further changes (a later event is a new case with a lineage
link, PR-05's material-change rule), and a reversion restores the sealed plan as the
effective one without erasing what happened.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .quantities import litres_to_str, parse_volume
from .util import (canonical_json, iso_z, new_id, now_iso, parse_date,
                   parse_instant, sha256_hex)

#: The boundary, quoted in every answer this module returns.
RULE = ("A change of plan is a recorded outcome, not an error and not a decision: the "
        "sealed plan stays as it was sent, the change says what the plan became and "
        "who decided it, and a case whose plan changed is not evidence for the plan it "
        "changed from.")

KINDS = ("DIVERTED", "RESCHEDULED", "QUANTITY_REVISED", "ABANDONED",
         "REVERTED_TO_PLAN")

#: How the case may be presented afterwards (PRD §25's caution, made explicit).
PRESENTATION = {"AS_SEALED": "SEALED_PLAN", "CHANGED": "REVISED_PLAN",
                "ABANDONED": "NO_DISCHARGE"}

#: Whether the case is still evidence *for the proposal it was sealed as*.
#:
#: A reschedule is the same proposal later in a new window, so the case still speaks to
#: it.  A diversion, a re-quantification or an abandonment changes what was discharged
#: (or whether anything was), so the case no longer evidences the original proposal.
EVIDENCE_FOR_ORIGINAL_PLAN = {
    "DIVERTED": False, "RESCHEDULED": True, "QUANTITY_REVISED": False,
    "ABANDONED": False, "REVERTED_TO_PLAN": True,
}

PLAN_STATUS_AFTER = {
    "DIVERTED": "CHANGED", "RESCHEDULED": "CHANGED",
    "QUANTITY_REVISED": "CHANGED", "ABANDONED": "ABANDONED",
    "REVERTED_TO_PLAN": "AS_SEALED",
}

#: Which fields a kind may carry at all.  Anything else is refused rather than stored
#: as decoration: a record whose fields do not mean anything is worse than a short one.
KIND_FIELDS = {
    "DIVERTED": ("new_destination", "new_route", "new_receiving_point"),
    "RESCHEDULED": ("new_on",),
    "QUANTITY_REVISED": ("new_quantity_raw",),
    "ABANDONED": (),
    "REVERTED_TO_PLAN": (),
}

def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _batch(store: Store, actor: Actor, batch_id) -> dict:
    return cases.require_batch_access(store, actor, _text(batch_id))


def _current_revision(store: Store, batch) -> dict:
    row = store.q1(
        "SELECT * FROM batch_revisions WHERE batch_id=? AND revision_no=?",
        (batch["id"], batch["current_revision_no"] or 0))
    if row is None:
        row = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                       "ORDER BY revision_no DESC LIMIT 1", (batch["id"],))
    return dict(row)


# ------------------------------------------------------------------ the plan --
def sealed_plan(store: Store, batch) -> dict | None:
    """The citation of the plan in force: the current revision's sealed packet."""
    rev = _current_revision(store, batch)
    if rev is None:
        return None
    row = store.q1("SELECT * FROM submissions WHERE revision_id=?", (rev["id"],))
    if row is None:
        return None
    manifest = json.loads(row["manifest_json"] or "{}")
    scope = manifest.get("scope") or {}
    quantity = manifest.get("quantity") or {}
    inventory = manifest.get("evidence_inventory") or []
    return {
        "submission_id": row["id"],
        "manifest_digest": row["manifest_digest"],
        "revision_id": row["revision_id"],
        "revision_no": rev["revision_no"],
        "sealed_at": row["sealed_at"],
        "dispatch_status": row["dispatch_status"],
        "destination": row["destination"] or "",
        "route": scope.get("route") or "",
        "receiving_point": scope.get("receiving_point") or "",
        "facility_id": scope.get("facility_id") or "",
        "event_purpose": manifest.get("event_purpose") or "",
        "quantity": {"raw": quantity.get("requested_raw") or "",
                     "litres": quantity.get("requested_litres"),
                     "unit": quantity.get("unit") or "",
                     "state": quantity.get("state") or ""},
        "evidence_count": len(inventory),
        "evidence_ids": [entry.get("artefact_id") for entry in inventory
                         if entry.get("artefact_id")],
    }


def _plan_citation(plan: dict) -> dict:
    """The frozen copy stored on the change — everything a reader needs later."""
    return {key: plan[key] for key in
            ("submission_id", "manifest_digest", "revision_id", "revision_no",
             "sealed_at", "destination", "route", "receiving_point", "facility_id",
             "event_purpose", "quantity", "evidence_count", "evidence_ids")}


# ------------------------------------------------------------- what decided --
def _resolve_authority(store: Store, batch_id, reference: str) -> dict:
    """A named authority is resolved where the product can resolve it.

    A decision on this case, or an artefact the product holds, is ``NAMED_AND_FOUND``;
    anything else is ``NAMED_NOT_FOUND`` — stored, because a letter may sit on a
    shelf, and unresolved, because this product has not seen it.
    """
    ref = _text(reference)
    if not ref:
        return {"ref": "", "status": "NONE_NAMED", "decision_id": None,
                "kind": ""}
    decision = store.q1(
        "SELECT id, intent FROM decisions WHERE id=? AND revision_id IN "
        "(SELECT id FROM batch_revisions WHERE batch_id=?)", (ref, batch_id))
    if decision is not None:
        return {"ref": ref, "status": "NAMED_AND_FOUND",
                "decision_id": decision["id"], "kind": "DECISION"}
    artefact = store.q1(
        "SELECT id FROM signed_artefacts WHERE id=? AND batch_revision_id IN "
        "(SELECT id FROM batch_revisions WHERE batch_id=?)", (ref, batch_id))
    if artefact is None:
        artefact = store.q1(
            "SELECT id FROM evidence_files WHERE id=? AND batch_revision_id IN "
            "(SELECT id FROM batch_revisions WHERE batch_id=?)", (ref, batch_id))
    if artefact is not None:
        return {"ref": ref, "status": "NAMED_AND_FOUND", "decision_id": None,
                "kind": "ARTEFACT"}
    return {"ref": ref, "status": "NAMED_NOT_FOUND", "decision_id": None,
            "kind": ""}


# ------------------------------------------------------- what the case shows --
def activity(store: Store, batch_id) -> dict:
    """What the case's own execution reports say happened, and when."""
    rows = [dict(row) for row in store.q(
        "SELECT id, revision_id, route, receiving_point, started_at, ended_at, "
        "reporting_day, deviations_text, quantity_litres FROM execution_reports "
        "WHERE batch_id=? ORDER BY started_at, id", (batch_id,))]
    starts = [row["started_at"] for row in rows if row["started_at"]]
    prose = [{"execution_id": row["id"], "text": row["deviations_text"]}
             for row in rows if _text(row["deviations_text"])]
    return {
        "reports": len(rows),
        "earliest": min(starts) if starts else None,
        "latest": max(starts) if starts else None,
        "routes_seen": sorted({_text(row["route"]) for row in rows
                               if _text(row["route"])}),
        "receiving_points_seen": sorted({
            _text(row["receiving_point"]) for row in rows
            if _text(row["receiving_point"])}),
        "days_seen": sorted({_text(row["reporting_day"]) for row in rows
                             if _text(row["reporting_day"])}),
        "prose_deviations": prose,
    }


def _known_when(decided_at: str, activity_view: dict) -> str:
    earliest = activity_view.get("earliest")
    if not earliest:
        return "NO_ACTIVITY_REPORTED"
    return ("BEFORE_ACTIVITY" if parse_instant(decided_at, "decided_at")
            < parse_instant(earliest, "started_at") else "AFTER_ACTIVITY")


def _destination_matches(store: Store, project_id, *labels) -> list[str]:
    """Which of the project's own authority labels the destination matches.

    The same discipline as PR-55's site labels: a destination is *proved* by a
    receiving point, route or facility the project's profiles already name.  An
    unproved one is recorded and flagged, never silently treated as covered.
    """
    wanted = {_text(label).casefold() for label in labels if _text(label)}
    if not wanted:
        return []
    rows = store.q(
        "SELECT p.facility_id, v.receiving_point, v.route FROM "
        "authority_profile_versions v JOIN authority_profiles p ON "
        "p.id=v.profile_id WHERE p.project_id=?", (project_id,))
    matched: set[str] = set()
    for row in rows:
        for label in (row["facility_id"], row["receiving_point"], row["route"]):
            text = _text(label)
            if text and text.casefold() in wanted:
                matched.add(text)
    return sorted(matched)


def _authorisation_window(store: Store, batch_id) -> dict | None:
    """The authorisation in force for the case, if one is recorded."""
    row = store.q1(
        "SELECT id, intent, effective_from, effective_to FROM decisions "
        "WHERE is_authorisation=1 AND revision_id IN (SELECT id FROM "
        "batch_revisions WHERE batch_id=?) ORDER BY created_at DESC, rowid DESC "
        "LIMIT 1", (batch_id,))
    if row is None or not (row["effective_from"] or row["effective_to"]):
        return None
    return {"decision_id": row["id"], "intent": row["intent"],
            "from": row["effective_from"], "to": row["effective_to"]}


def _predating_decisions(store: Store, batch_id, decided_at, decision_id) -> list[dict]:
    rows = store.q(
        "SELECT id, intent, created_at FROM decisions WHERE revision_id IN "
        "(SELECT id FROM batch_revisions WHERE batch_id=?) ORDER BY created_at, id",
        (batch_id,))
    moment = parse_instant(decided_at, "decided_at")
    out = []
    for row in rows:
        if decision_id and row["id"] == decision_id:
            continue
        if row["created_at"] and parse_instant(
                row["created_at"], "created_at") <= moment:
            out.append({"decision_id": row["id"], "intent": row["intent"],
                        "created_at": row["created_at"]})
    return out


def _flags(*, kind, authority, known_when, matched, new_litres, planned_litres,
           new_route, new_receiving_point, new_destination, window, new_on,
           activity_view, plan_revision_is_current, predating,
           superseded_by) -> list[dict]:
    """What the record can prove, and what it cannot — each with its next action."""
    out: list[dict] = []
    if authority["status"] == "NONE_NAMED":
        out.append({
            "code": "AUTHORITY_NOT_NAMED",
            "message": ("No authorising reference is recorded; the change is a "
                        "statement about what happened, not an authorisation of it."),
            "next_action": "NAME_THE_AUTHORITY"})
    elif authority["status"] == "NAMED_NOT_FOUND":
        out.append({
            "code": "AUTHORITY_REFERENCE_NOT_FOUND",
            "message": ("The named authority does not resolve to a decision or an "
                        "artefact this product holds; it is stored unresolved."),
            "authority_ref": authority["ref"],
            "next_action": "VERIFY_THE_AUTHORITY"})
    if known_when == "AFTER_ACTIVITY" and authority["status"] == "NONE_NAMED":
        out.append({
            "code": "CHANGE_DECIDED_AFTER_ACTIVITY",
            "message": ("Activity was reported before this change was decided and no "
                        "authority is named; the activity stands as a fact and the "
                        "exception is the record that says so."),
            "earliest_activity_at": activity_view.get("earliest"),
            "next_action": "RECORD_THE_EXCEPTION"})
    if kind == "DIVERTED" and not matched:
        out.append({
            "code": "NEW_DESTINATION_NOT_IN_THE_PROFILES",
            "message": ("The new destination matches no receiving point, route or "
                        "facility named by this project's authority profiles; the "
                        "change is recorded and the destination is unproved."),
            "destination": new_destination or new_route,
            "next_action": "PROVE_THE_DESTINATION"})
    if kind == "QUANTITY_REVISED" and new_litres is not None \
            and planned_litres is not None and new_litres > planned_litres:
        out.append({
            "code": "QUANTITY_INCREASE_NEEDS_AUTHORITY",
            "message": ("The revised quantity is larger than the sealed plan's; an "
                        "increase is outside what the plan was authorised for."),
            "planned_litres": litres_to_str(planned_litres),
            "new_litres": litres_to_str(new_litres),
            "next_action": "RECORD_THE_DECISION"})
    if kind == "RESCHEDULED" and new_on and window:
        moved = parse_date(new_on, "new_on")
        start = (parse_instant(window["from"], "effective_from").date()
                 if window["from"] else None)
        end = (parse_instant(window["to"], "effective_to").date()
               if window["to"] else None)
        outside = (start is not None and moved < start) or \
                  (end is not None and moved > end)
        if outside:
            out.append({
                "code": "NEW_DATE_OUTSIDE_AUTHORITY_WINDOW",
                "message": ("The new date falls outside the authorisation window in "
                            "force for this case."),
                "new_on": new_on, "window": {"from": window["from"],
                                             "to": window["to"],
                                             "decision_id": window["decision_id"]},
                "next_action": "OBTAIN_A_NEW_DECISION"})
    if not plan_revision_is_current:
        out.append({
            "code": "PLAN_STATED_ON_AN_EARLIER_REVISION",
            "message": ("The case has a later revision than the plan this change was "
                        "stated against; the change does not carry onto the new plan."),
            "next_action": "RESTATE_THE_CHANGE"})
    if predating:
        out.append({
            "code": "DECISION_PREDATES_THE_CHANGE",
            "message": ("A decision on this case was recorded before the change was "
                        "decided, so it addressed the plan as sealed."),
            "decisions": [row["decision_id"] for row in predating],
            "next_action": "RECORD_A_REVISED_DECISION"})
    if kind in {"DIVERTED", "RESCHEDULED"} and activity_view["reports"]:
        observed = False
        if kind == "DIVERTED":
            seen = {value.casefold() for value in
                    activity_view["routes_seen"] + activity_view["receiving_points_seen"]}
            wanted = {value.casefold() for value in
                      (new_route, new_receiving_point, new_destination)
                      if _text(value)}
            observed = bool(seen & wanted)
        else:
            observed = _text(new_on) in activity_view["days_seen"]
        if not observed:
            out.append({
                "code": "CHANGE_NOT_YET_OBSERVED",
                "message": ("The case has activity reports and none of them shows what "
                            "the change says; the reports and the change disagree "
                            "until one of them is updated."),
                "next_action": "REPORT_THE_ACTIVITY"})
    if superseded_by:
        out.append({
            "code": "CHANGE_SUPERSEDED",
            "message": "A later change replaces this one; this one is history.",
            "superseded_by": superseded_by,
            "next_action": "READ_THE_LATER_CHANGE"})
    return out


# ------------------------------------------------------------------- filing --
def record_change(store: Store, actor: Actor, *, batch_id, kind, reason,
                  new_destination="", new_route="", new_receiving_point="",
                  new_quantity_raw=None, new_on="", planned_on="",
                  decided_by_org, decided_by_person=None, decided_at=None,
                  authority_ref="", change_ref="", note="") -> dict:
    """Record a change of plan against the case's sealed packet.

    The record cites the plan, states what it became, names who decided it, derives
    what was known when from the case's own reports, and flags what it cannot prove.
    It decides nothing and changes no status.
    """
    batch = _batch(store, actor, batch_id)
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    kind = _text(kind).upper()
    if kind not in KINDS:
        raise validation("The change of plan kind is not recognised.",
                         code="PLAN_CHANGE_KIND_UNKNOWN", allowed=list(KINDS))
    reason = _text(reason)
    if not reason:
        raise missing_basis("reason")
    if batch["status"] == "closed":
        raise ApiError(422, "BATCH_CLOSED",
                       "A closed case takes no further changes of plan.",
                       next_actions=["RAISE_A_NEW_CASE"], batch_id=batch["id"])
    plan = sealed_plan(store, batch)
    if plan is None:
        raise ApiError(
            422, "NO_SEALED_PACKET",
            "This case has no sealed packet on its current revision, so there is no "
            "plan to cite. Seal the revision first, or record the change on the plan "
            "it was sealed under.",
            next_actions=["SEAL_THE_PACKET"], batch_id=batch["id"])

    # The plan's own state comes before the payload: an abandoned plan takes no
    # change of any shape, and a reversion needs something in force to revert.
    effective = _effective_row(store, batch["id"])
    if effective is not None and effective["kind"] == "ABANDONED":
        raise ApiError(
            422, "PLAN_ALREADY_ABANDONED",
            "This plan was abandoned; an abandoned plan takes no further changes. A "
            "later activity is a new case, related to this one.",
            next_actions=["RAISE_A_NEW_CASE"],
            abandoned_change_id=effective["id"])
    if kind == "REVERTED_TO_PLAN" and effective is None:
        raise validation("Nothing is in force to revert; the sealed plan stands.",
                         code="NOTHING_TO_REVERT", batch_id=batch["id"])

    new_destination = _text(new_destination)
    new_route = _text(new_route)
    new_receiving_point = _text(new_receiving_point)
    new_on = _text(new_on)
    planned_on = _text(planned_on)
    new_raw = _text(new_quantity_raw)
    supplied = {"new_destination": new_destination, "new_route": new_route,
                "new_receiving_point": new_receiving_point,
                "new_quantity_raw": new_raw, "new_on": new_on}
    for field, value in supplied.items():
        if value and field not in KIND_FIELDS[kind]:
            raise validation(
                f"{field} does not belong to a {kind} change; the record would state "
                "something the kind does not mean.",
                code="PLAN_CHANGE_HAS_UNEXPECTED_FIELD", kind=kind,
                field=field, allowed=list(KIND_FIELDS[kind]))

    new_litres: Decimal | None = None
    new_unit = ""
    if kind == "DIVERTED" and not (new_destination or new_route
                                   or new_receiving_point):
        raise validation(
            "A diversion needs a new destination, route or receiving point; without "
            "one the record does not say where the plan went.",
            code="PLAN_CHANGE_INCOMPLETE", kind=kind,
            required_fields=list(KIND_FIELDS[kind]))
    if kind == "RESCHEDULED":
        if not new_on:
            raise validation("A reschedule needs the new date.",
                             code="PLAN_CHANGE_INCOMPLETE", kind=kind,
                             required_fields=["new_on"])
        try:
            parse_date(new_on, "new_on")
        except ApiError:
            raise validation("new_on must be the calendar date the plan moves to "
                             "(YYYY-MM-DD).", code="PLAN_CHANGE_DATE_NOT_A_DATE",
                             new_on=new_on)
        if planned_on:
            try:
                parse_date(planned_on, "planned_on")
            except ApiError:
                raise validation("planned_on must be a calendar date (YYYY-MM-DD).",
                                 code="PLAN_CHANGE_DATE_NOT_A_DATE",
                                 planned_on=planned_on)
    if kind == "QUANTITY_REVISED":
        if not new_raw:
            raise validation("A quantity revision needs the new volume.",
                             code="PLAN_CHANGE_INCOMPLETE", kind=kind,
                             required_fields=["new_quantity_raw"])
        volume = parse_volume(new_raw)
        if volume.is_rate:
            raise ApiError(
                422, "PLAN_CHANGE_QUANTITY_IS_A_RATE",
                "A rate is not a volume; a revised plan states the litres it will "
                "discharge, not a daily rate.",
                next_actions=["SUPPLY_A_VOLUME"], raw=new_raw,
                rate_unit=volume.unit)
        new_litres = volume.litres
        new_unit = volume.unit
        if new_litres is None or new_litres <= 0:
            raise ApiError(
                422, "PLAN_CHANGE_QUANTITY_IS_ZERO",
                "A revised quantity must be a positive volume; a plan that discharges "
                "nothing is ABANDONED, not re-quantified.",
                next_actions=["RECORD_AN_ABANDONMENT"], raw=new_raw)

    planned_quantity = plan["quantity"]
    planned_litres = (Decimal(str(planned_quantity["litres"]))
                      if planned_quantity.get("litres") not in (None, "") else None)
    # "No change" is judged on what the caller supplied: an empty field means
    # "unchanged", not "changed to nothing".
    no_change = (
        (kind == "DIVERTED"
         and (not new_destination
              or new_destination.casefold() == plan["destination"].casefold())
         and (not new_route
              or new_route.casefold() == plan["route"].casefold())
         and (not new_receiving_point
              or new_receiving_point.casefold() == plan["receiving_point"].casefold()))
        or (kind == "RESCHEDULED" and planned_on and new_on == planned_on)
        or (kind == "QUANTITY_REVISED" and planned_litres is not None
            and new_litres == planned_litres))
    if no_change:
        raise validation(
            "This change states the plan as it already stands; a record that changes "
            "nothing would manufacture an outcome.",
            code="PLAN_CHANGE_IS_A_NO_CHANGE", kind=kind,
            planned={"destination": plan["destination"], "route": plan["route"],
                     "receiving_point": plan["receiving_point"],
                     "litres": litres_to_str(planned_litres),
                     "planned_on": planned_on})

    decided_by_org = _text(decided_by_org)
    if not decided_by_org:
        raise missing_basis("decided_by_org")
    auth.resolve_party_refs(store, _text(decided_by_person) or None,
                            decided_by_org, person_field="decided_by_person",
                            org_field="decided_by_org")
    decided = _text(decided_at) or now_iso()
    moment = parse_instant(decided, "decided_at")
    if moment > datetime.now(timezone.utc):
        raise ApiError(422, "TIME_INCONSISTENT",
                       "decided_at is in the future and cannot be recorded as fact.",
                       missing_field="decided_at")
    if plan.get("sealed_at") and parse_instant(plan["sealed_at"], "sealed_at") > moment:
        raise validation(
            "The change was decided before the plan it cites was sealed; the packet "
            "did not exist yet.",
            code="DECIDED_BEFORE_THE_PLAN_EXISTED",
            decided_at=iso_z(moment), sealed_at=plan["sealed_at"])
    decided = iso_z(moment)

    activity_view = activity(store, batch["id"])
    known_when = _known_when(decided, activity_view)
    authority = _resolve_authority(store, batch["id"], authority_ref)
    status_after = PLAN_STATUS_AFTER[kind]

    citation = _plan_citation(plan)
    # The digest is the change's identity, so it holds every fact that makes this
    # change *this* change — the plan it answers, what the plan became, who decided it
    # and under what reference — and not the moment the record was typed.  A retry a
    # second later is the same change; two different decisions are two records.
    facts = {
        "kind": kind, "reason": reason,
        "planned": {key: citation[key] for key in
                    ("manifest_digest", "revision_id", "destination", "route",
                     "receiving_point", "quantity")},
        "new": {"destination": new_destination, "route": new_route,
                "receiving_point": new_receiving_point,
                "litres": litres_to_str(new_litres), "raw": new_raw,
                "unit": new_unit, "on": new_on, "planned_on": planned_on},
        "decided_by": {"organisation_id": decided_by_org,
                       "person_id": _text(decided_by_person) or None},
        "authority_ref": authority["ref"],
    }
    digest = sha256_hex(canonical_json(facts))

    existing = store.q1("SELECT * FROM plan_changes WHERE batch_id=? AND "
                        "change_digest=?", (batch["id"], digest))
    if existing is not None:
        return _view(store, dict(existing), duplicate=True)
    change_ref = _text(change_ref)
    if change_ref:
        same_ref = store.q1("SELECT * FROM plan_changes WHERE batch_id=? AND "
                            "change_ref=?", (batch["id"], change_ref))
        if same_ref is not None:
            raise validation(
                "This change reference was already used for a different change.",
                code="PLAN_CHANGE_REF_CONFLICT", change_ref=change_ref,
                existing_change_id=same_ref["id"])

    change_id = new_id("CHG")
    now = now_iso()
    with store.tx() as conn:
        if effective is not None:
            conn.execute("UPDATE plan_changes SET state='SUPERSEDED', "
                         "superseded_by_change_id=? WHERE id=?",
                         (change_id, effective["id"]))
        conn.execute(
            "INSERT INTO plan_changes(id,project_id,batch_id,revision_id,"
            "revision_no,submission_id,manifest_digest,kind,reason,planned_json,"
            "planned_destination,planned_route,planned_receiving_point,"
            "planned_litres,planned_on,planned_on_source,new_destination,new_route,"
            "new_receiving_point,new_litres,new_raw,new_unit,new_on,decided_by_org,"
            "decided_by_person,decided_at,authority_ref,authority_status,"
            "authority_decision_id,authority_kind,known_when,earliest_activity_at,"
            "plan_status,evidence_for_original_plan,change_digest,change_ref,state,"
            "supersedes_change_id,recorded_by_person,recorded_by_org,note,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
            "?,?,?,?,?,?,?,?,?,?)",
            (change_id, batch["project_id"], batch["id"], plan["revision_id"],
             plan["revision_no"], plan["submission_id"], plan["manifest_digest"],
             kind, reason, json.dumps(citation, sort_keys=True),
             plan["destination"], plan["route"], plan["receiving_point"],
             litres_to_str(planned_litres), planned_on,
             "CALLER_STATED" if planned_on else "NOT_IN_PACKET",
             new_destination, new_route, new_receiving_point,
             litres_to_str(new_litres), new_raw, new_unit, new_on,
             decided_by_org, _text(decided_by_person) or None, decided,
             authority["ref"], authority["status"], authority["decision_id"],
             authority["kind"], known_when, activity_view.get("earliest"),
             status_after, 1 if EVIDENCE_FOR_ORIGINAL_PLAN[kind] else 0,
             digest, change_ref, "EFFECTIVE",
             effective["id"] if effective is not None else None,
             actor.person_id, actor.acting_org_id, _text(note), now))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="PLAN_CHANGE_RECORDED", entity_type="plan_change",
            entity_id=change_id,
            payload={"batch_id": batch["id"], "kind": kind,
                     "plan_status": status_after,
                     "manifest_digest": plan["manifest_digest"],
                     "authority_status": authority["status"],
                     "known_when": known_when,
                     "evidence_for_original_plan":
                         EVIDENCE_FOR_ORIGINAL_PLAN[kind],
                     "supersedes_change_id":
                         effective["id"] if effective is not None else None})
    row = store.q1("SELECT * FROM plan_changes WHERE id=?", (change_id,))
    out = _view(store, dict(row))
    out["duplicate"] = False
    return out


def _effective_row(store: Store, batch_id) -> dict | None:
    row = store.q1("SELECT * FROM plan_changes WHERE batch_id=? AND "
                   "state='EFFECTIVE' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                   (batch_id,))
    return dict(row) if row is not None else None


# -------------------------------------------------------------------- reads --
def _view(store: Store, row, duplicate: bool | None = None) -> dict:
    planned = json.loads(row["planned_json"] or "{}")
    new_litres = (Decimal(row["new_litres"]) if row["new_litres"] not in
                  (None, "") else None)
    planned_litres = (Decimal(row["planned_litres"]) if row["planned_litres"] not in
                      (None, "") else None)
    batch = store.q1("SELECT current_revision_no FROM batches WHERE id=?",
                     (row["batch_id"],))
    plan_revision_is_current = bool(
        batch is not None and row["revision_no"] == batch["current_revision_no"])
    activity_view = activity(store, row["batch_id"])
    window = _authorisation_window(store, row["batch_id"])
    matched = (_destination_matches(store, row["project_id"], row["new_destination"],
                                    row["new_route"], row["new_receiving_point"])
               if row["kind"] == "DIVERTED" else [])
    authority = {"ref": row["authority_ref"], "status": row["authority_status"],
                 "decision_id": row["authority_decision_id"],
                 "kind": row["authority_kind"]}
    flags = _flags(
        kind=row["kind"], authority=authority, known_when=row["known_when"],
        matched=matched, new_litres=new_litres, planned_litres=planned_litres,
        new_route=row["new_route"],
        new_receiving_point=row["new_receiving_point"],
        new_destination=row["new_destination"],
        window=window, new_on=row["new_on"], activity_view=activity_view,
        plan_revision_is_current=plan_revision_is_current,
        predating=_predating_decisions(store, row["batch_id"], row["decided_at"],
                                       row["authority_decision_id"]),
        superseded_by=row["superseded_by_change_id"])
    delta = None
    if new_litres is not None and planned_litres is not None:
        delta = {"litres": litres_to_str(new_litres - planned_litres),
                 "direction": ("increase" if new_litres > planned_litres
                               else "decrease" if new_litres < planned_litres
                               else "unchanged")}
    plan_status = row["plan_status"]
    out = {
        "change_id": row["id"],
        "project_id": row["project_id"],
        "batch_id": row["batch_id"],
        "revision_id": row["revision_id"],
        "revision_no": row["revision_no"],
        "submission_id": row["submission_id"],
        "manifest_digest": row["manifest_digest"],
        "kind": row["kind"],
        "reason": row["reason"],
        "state": row["state"],
        "planned": {
            "destination": row["planned_destination"],
            "route": row["planned_route"],
            "receiving_point": row["planned_receiving_point"],
            "litres": row["planned_litres"],
            "planned_on": row["planned_on"],
            "planned_on_source": row["planned_on_source"],
            "citation": planned},
        "new": {
            "destination": row["new_destination"],
            "route": row["new_route"],
            "receiving_point": row["new_receiving_point"],
            "quantity": ({"raw": row["new_raw"], "litres": row["new_litres"],
                          "unit": row["new_unit"]} if row["new_raw"] else None),
            "quantity_delta": delta,
            "on": row["new_on"]},
        "decider": {"organisation_id": row["decided_by_org"],
                    "person_id": row["decided_by_person"],
                    "at": row["decided_at"]},
        "authority": authority,
        "known_when": row["known_when"],
        "earliest_activity_at": row["earliest_activity_at"],
        "activity": activity_view,
        "plan_status": plan_status,
        "presentation_basis": PRESENTATION[plan_status],
        "evidence_for_original_plan": bool(row["evidence_for_original_plan"]),
        "plan_revision_is_current": plan_revision_is_current,
        "flags": flags,
        "supersedes_change_id": row["supersedes_change_id"],
        "superseded_by_change_id": row["superseded_by_change_id"],
        "recorded_by_person": row["recorded_by_person"],
        "recorded_by_org": row["recorded_by_org"],
        "change_ref": row["change_ref"],
        "created_at": row["created_at"],
        "note": row["note"],
        "changes_status": False,
        "decides": False,
        "rule": RULE,
    }
    out["duplicate"] = bool(duplicate) if duplicate is not None else False
    return out


def get_change(store: Store, actor: Actor, change_id) -> dict:
    row = store.q1("SELECT * FROM plan_changes WHERE id=?", (_text(change_id),))
    if row is None:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, row["batch_id"])
    return _view(store, dict(row))


def list_changes(store: Store, actor: Actor, batch_id) -> dict:
    batch = _batch(store, actor, batch_id)
    rows = store.q("SELECT * FROM plan_changes WHERE batch_id=? ORDER BY "
                   "created_at, rowid", (batch["id"],))
    items = [_view(store, dict(row)) for row in rows]
    return {"batch_id": batch["id"], "changes": items, "count": len(items),
            "effective": next((item for item in reversed(items)
                               if item["state"] == "EFFECTIVE"), None),
            "rule": RULE, "changes_status": False}


def project_changes(store: Store, actor: Actor, project_id) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT * FROM plan_changes WHERE project_id=? ORDER BY "
                   "created_at, rowid", (project_id,))
    items = [_view(store, dict(row)) for row in rows]
    by_kind: dict[str, int] = {}
    by_plan_status: dict[str, int] = {}
    effective = [item for item in items if item["state"] == "EFFECTIVE"]
    for item in items:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    changed = abandoned = excluded = 0
    for item in effective:
        by_plan_status[item["plan_status"]] = (
            by_plan_status.get(item["plan_status"], 0) + 1)
        if item["plan_status"] == "CHANGED":
            changed += 1
        elif item["plan_status"] == "ABANDONED":
            abandoned += 1
        if not item["evidence_for_original_plan"]:
            excluded += 1
    return {
        "project_id": project_id, "changes": items, "count": len(items),
        "by_kind": by_kind, "effective_by_plan_status": by_plan_status,
        "changed_cases": changed, "abandoned_cases": abandoned,
        "not_evidence_for_the_original_plan": excluded,
        "rule": RULE, "changes_status": False}


def effective_plan(store: Store, actor: Actor, batch_id) -> dict:
    """The plan in force, and how the case may be presented because of it."""
    batch = _batch(store, actor, batch_id)
    plan = sealed_plan(store, batch)
    rows = store.q("SELECT * FROM plan_changes WHERE batch_id=? ORDER BY "
                   "created_at, rowid", (batch["id"],))
    items = [_view(store, dict(row)) for row in rows]
    effective = next((item for item in reversed(items)
                      if item["state"] == "EFFECTIVE"), None)
    plan_status = effective["plan_status"] if effective else "AS_SEALED"
    basis = PRESENTATION[plan_status]
    sealed_side = {
        "destination": plan["destination"] if plan else "",
        "route": plan["route"] if plan else "",
        "receiving_point": plan["receiving_point"] if plan else "",
        "quantity": plan["quantity"] if plan else None,
    }
    in_force = dict(sealed_side)
    if effective is not None:
        change = effective["new"]
        in_force = {
            "destination": change["destination"] or sealed_side["destination"],
            "route": change["route"] or sealed_side["route"],
            "receiving_point": (change["receiving_point"]
                               or sealed_side["receiving_point"]),
            "quantity": (None if plan_status == "ABANDONED"
                         else change["quantity"] or sealed_side["quantity"]),
        }
    if effective is None:
        sentence = ("The plan in force is the sealed packet; the case may be read as "
                    "evidence for it.")
    elif plan_status == "ABANDONED":
        sentence = ("The plan was abandoned and nothing was discharged under it; the "
                    "case records that outcome, not a discharge.")
    elif not effective["evidence_for_original_plan"]:
        sentence = ("The plan changed after sealing; the case is not evidence for the "
                    "plan it changed from.")
    elif effective["kind"] == "REVERTED_TO_PLAN":
        sentence = ("The change reverted the case to the sealed plan; the sealed plan "
                    "is in force again.")
    else:
        sentence = ("The case was rescheduled; it is the same plan in a later window "
                    "and still evidence for the sealed plan.")
    return {
        "batch_id": batch["id"], "project_id": batch["project_id"],
        "sealed_plan": plan, "effective_plan": in_force,
        "plan_status": plan_status, "presentation_basis": basis,
        "sentence": sentence,
        "evidence_for_original_plan": (effective["evidence_for_original_plan"]
                                       if effective else True),
        "status_applies_to": ("SEALED_PLAN" if plan_status != "AS_SEALED"
                              else "CURRENT_PLAN"),
        "effective_change": effective,
        "changes": items, "change_count": len(items),
        "activity": activity(store, batch["id"]),
        "changes_status": False, "decides": False, "rule": RULE,
    }


def plan_summaries(store: Store, project_id) -> dict:
    """Per-case plan summary for §01's register listing (PR-55's ``list_cases``)."""
    rows = store.q("SELECT * FROM plan_changes WHERE project_id=? ORDER BY "
                   "created_at, rowid", (project_id,))
    out: dict[str, dict] = {}
    for row in rows:
        entry = out.setdefault(row["batch_id"], {
            "count": 0, "kinds": [], "plan_status": "AS_SEALED",
            "presentation_basis": PRESENTATION["AS_SEALED"],
            "evidence_for_original_plan": True, "effective_destination": None,
            "effective_litres": None, "effective_change_id": None})
        entry["count"] += 1
        if row["kind"] not in entry["kinds"]:
            entry["kinds"].append(row["kind"])
        if row["state"] != "EFFECTIVE":
            continue
        entry["plan_status"] = row["plan_status"]
        entry["presentation_basis"] = PRESENTATION[row["plan_status"]]
        entry["evidence_for_original_plan"] = bool(
            row["evidence_for_original_plan"])
        entry["effective_destination"] = (row["new_destination"]
                                          or row["new_route"] or None)
        entry["effective_litres"] = row["new_litres"]
        entry["effective_change_id"] = row["id"]
    return out


# --------------------------------------------------------------------- CLI --
def _default_batch(store: Store) -> str:
    row = store.q1("SELECT id FROM batches ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No case exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.plan_changes",
        description="PR-57: record a change of plan against a sealed case (§01).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-ASHA-DEMO",
                        help="whose session records or reads")
    sub = parser.add_subparsers(dest="command")
    filing = sub.add_parser("record", parents=[common])
    filing.add_argument("--batch", default=None)
    filing.add_argument("--kind", required=True, choices=list(KINDS))
    filing.add_argument("--reason", required=True)
    filing.add_argument("--destination", default="")
    filing.add_argument("--route", default="")
    filing.add_argument("--receiving-point", default="")
    filing.add_argument("--quantity", default="")
    filing.add_argument("--on", default="", help="the new date (RESCHEDULED)")
    filing.add_argument("--planned-on", default="")
    filing.add_argument("--decided-by-org", required=True)
    filing.add_argument("--decided-by-person", default="")
    filing.add_argument("--decided-at", default="")
    filing.add_argument("--authority-ref", default="")
    filing.add_argument("--change-ref", default="")
    filing.add_argument("--note", default="")
    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--batch", default=None)
    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--change", required=True)
    plan = sub.add_parser("plan", parents=[common])
    plan.add_argument("--batch", default=None)
    args = parser.parse_args(argv)

    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active "
              f"membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "record":
            out = record_change(
                store, actor, batch_id=args.batch or _default_batch(store),
                kind=args.kind, reason=args.reason,
                new_destination=args.destination, new_route=args.route,
                new_receiving_point=args.receiving_point,
                new_quantity_raw=args.quantity or None, new_on=args.on,
                planned_on=args.planned_on,
                decided_by_org=args.decided_by_org,
                decided_by_person=args.decided_by_person or None,
                decided_at=args.decided_at or None,
                authority_ref=args.authority_ref, change_ref=args.change_ref,
                note=args.note)
        elif args.command == "show":
            out = get_change(store, actor, args.change)
        elif args.command == "plan":
            out = effective_plan(store, actor,
                                 args.batch or _default_batch(store))
        else:
            out = list_changes(store, actor, args.batch or _default_batch(store))
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command in {"record", "show"}:
        print(f"{out['change_id']}  {out['kind']}  plan={out['plan_status']}  "
              f"basis={out['presentation_basis']}  "
              f"evidence_for_original_plan={out['evidence_for_original_plan']}")
        for flag in out["flags"]:
            print(f"  {flag['code']} — {flag['message']} "
                  f"({flag['next_action']})")
    elif args.command == "plan":
        print(f"{out['batch_id']}  plan={out['plan_status']}  "
              f"basis={out['presentation_basis']}  "
              f"status_applies_to={out['status_applies_to']}")
        print(f"  {out['sentence']}")
    else:
        for item in out["changes"]:
            print(f"{item['change_id']}  {item['kind']}  {item['state']}  "
                  f"plan={item['plan_status']}  decided={item['decider']['at']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
