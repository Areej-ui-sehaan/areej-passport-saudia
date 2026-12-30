"""PR-52: PRD §31 — who signs off, and what remains open.

The PRD's own closing instruction is the specification for this module:

    Treat this PRD as a proposed baseline. Update the baseline when a role,
    reporting route, policy, retention obligation or external dependency
    changes. Do not mark the pilot approved because this document exists.

    Where participation was unilateral, report only the reconstruction result.
    Do not claim independent adoption.

So this is not a certificate generator.  It is the register the release meeting
fills in, and it is built so that the honest answers are the easy ones.

**Six owners, each with the artefacts they need and the default that holds until
they sign.**  §31's table is data here: for each owner the artefacts required
before use, the default that stays in force while they have not signed, the
requirement rows their decision affects and the capability their default withholds.
The defaults are the PRD's sentences, not ours — for the site's EHS and network
leads, "historical replay only, no current decision display"; for the records
officer and counsel, "no required filing, no secondary use"; and so on.

**Evidence is read from the product, not from the signature.**  Each area's
readiness is computed from the records themselves — the delegation roster, the
discovery record, the contact chain, retention schedules, the exit plan, verified
legal entities, the recovery drill, the supported verifier, the accessibility
audit — so an owner cannot sign an area whose preconditions are absent, and a
reader can see which check failed.  A check that the caller may not read counts as
absent, with the refusal as its detail.

**A decision names its own expiry.**  §31 asks for the accountable owner, the
evidence, the effective date, the affected requirements and *the test that will
change it*.  All six are required: the requirements must exist in the §30 matrix
and the change test must be one of A01–A13 or A14–A21, so the decision points at
something that can actually be re-run.  A decision is never edited — it is
superseded or withdrawn, and a withdrawn decision returns its area to the default.

**A baseline update makes the affected areas sign again.**  Recording a baseline
update names its triggers (role, reporting route, policy, retention obligation,
external dependency), the requirements it touches, the areas that must re-sign and
the acceptance tests that will be re-run.  A decision older than that baseline, in
an affected area, is `RE_SIGNATURE_REQUIRED` and its area is back to the default
until somebody signs again — which is what "update the baseline when ..." means
when it is executed rather than remembered.

**A signature needs the sign-off action, and MFA.**  The four write paths require
`pilot_signoff` — held by the six owner roles, not by every reader — and an
MFA-verified session, because a local decision lifts a default.  The owner named
in the record and the person who minuted it are separate fields: the records
officer may minute the EHS row, and the row still says whose decision it is.

**An approval cannot be manufactured.**  `record_approval` refuses while any
blocking area is unresolved, naming the areas and their defaults, and it records
the participation mode it was given under: a unilateral record is stored with
`independent_adoption` false and a summary that says "reconstruction result only".
The pilot's state is `PROPOSED_BASELINE` until every blocking owner has signed
over present evidence — never because the document exists.
"""
import argparse
import json
import sys

from datetime import datetime, timedelta, timezone

from . import (__version__, accessibility, auth, decision_record,
               discovery, disclosure, exit_delivery, next_project, operations,
               planning_study, projects, recovery, release_acceptance,
               release_rehearsal, retention)
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import iso_z, new_id, now_dt, parse_instant

#: The rule this module exists to keep, quoted where a refusal needs it.
RULE = ("Do not mark the pilot approved because this document exists. An "
        "approval is a recorded decision, taken after every owner has signed "
        "over evidence that is present.")

UNILATERAL_RULE = ("Where participation was unilateral, report only the "
                   "reconstruction result. Do not claim independent adoption.")

#: §31's owner table, in its order.  `artefacts` are the "required before use"
#: column, `default` is the "unresolved default" column verbatim (with its full
#: stop, so it reads as the PRD wrote it), `requirements` the §30 requirement rows
#: a decision in this area affects, `capabilities` what the default withholds,
#: and `blocks_pilot` whether the default blocks *current* use.  The research
#: owner does not block the pilot: their default keeps layers 2 and 3 off, which
#: is the safe state the pilot runs in.
AREAS = (
    {
        "key": "EHS",
        "owner": "Site EHS owner, with the relevant network or receiving leads",
        "artefacts": ("approved forms", "programme scope", "current instruments",
                      "delegation roster", "checklist sources", "exceptions",
                      "contact chain"),
        "default": "Historical replay only. No current decision display.",
        "requirements": ("PR-17", "PR-18", "PR-19", "PR-33", "PR-34"),
        "capabilities": ("current_decision_display",),
        "blocks_pilot": True,
    },
    {
        "key": "RECORDS_COUNSEL",
        "owner": "Records officer and legal counsel",
        "artefacts": ("filing route", "record-copy status",
                      "retention and disclosure policy", "legal holds",
                      "signature wording", "exit terms"),
        "default": ("No required filing through the product, and no secondary "
                    "use."),
        "requirements": ("PR-09", "PR-10", "PR-23", "PR-24", "PR-25", "PR-26",
                         "PR-27", "PR-28"),
        "capabilities": ("filing_through_product", "secondary_use"),
        "blocks_pilot": True,
    },
    {
        "key": "CONTRACTOR_SPONSOR",
        "owner": "Contractor sponsor",
        "artefacts": ("named legal entities", "source-data owners", "assignment "
                      "of field responsibilities", "economic baseline"),
        "default": ("Preparation exercise only. No claim of buyer savings."),
        "requirements": ("PR-01", "PR-02", "PR-03", "PR-05", "PR-06"),
        "capabilities": ("buyer_savings_claim", "live_field_assignment"),
        "blocks_pilot": True,
    },
    {
        "key": "ENGINEERING",
        "owner": "Engineering lead",
        "artefacts": ("data flow", "permission tests", "release manifest",
                      "security findings", "independent verifier",
                      "recovery drill"),
        "default": ("Do not activate unresolved integrity or authorisation "
                    "paths."),
        "requirements": ("PR-29", "PR-30", "PR-31", "PR-32"),
        "capabilities": ("integrity_and_authorisation_paths",),
        "blocks_pilot": True,
    },
    {
        "key": "OPERATIONS",
        "owner": "Operations owner",
        "artefacts": ("staffed windows", "escalation contacts", "accessibility "
                      "acceptance", "failure messages", "stop drill",
                      "incident rollback authority"),
        "default": ("No live dependence. Keep the existing direct procedure."),
        "requirements": ("PR-17", "PR-18", "PR-19", "PR-31", "PR-32"),
        "capabilities": ("live_dependence",),
        "blocks_pilot": True,
    },
    {
        "key": "RESEARCH",
        "owner": "Research owner",
        "artefacts": ("a specific target", "sampling and power", "study "
                      "registration", "protected attributes", "calibration",
                      "reproducibility", "stop criteria"),
        "default": ("Layer 2 and Layer 3 remain disabled independently."),
        "requirements": ("R2-01", "R2-02", "R2-03", "R2-04", "R3-01", "R3-02",
                         "R3-03"),
        "capabilities": ("research_layer_2", "research_layer_3"),
        "blocks_pilot": False,
    },
)

AREA_ORDER = tuple(area["key"] for area in AREAS)
AREA_INDEX = {area["key"]: area for area in AREAS}

#: The five changes §31 names as reasons to update the baseline.  A trigger
#: outside this list is refused: the point of naming them is that they are the
#: complete set the meeting agreed to watch.
TRIGGERS = ("ROLE", "REPORTING_ROUTE", "POLICY", "RETENTION_OBLIGATION",
            "EXTERNAL_DEPENDENCY")

#: What a recorded decision can be.  `ACCEPTED` is live, `SUPERSEDED` has been
#: replaced by a later decision in the same area, `WITHDRAWN` was taken back and
#: returns its area to the default.
DECISION_STATES = ("ACCEPTED", "SUPERSEDED", "WITHDRAWN")

#: The computed state of an area.  Only `AUTHORISED` lifts the default.
AREA_STATES = ("AUTHORISED", "RE_SIGNATURE_REQUIRED", "DECISION_LIVE_EVIDENCE_MISSING",
               "EVIDENCE_READY_DECISION_MISSING", "UNRESOLVED_DEFAULT")

#: The overall state of the pilot.  `PROPOSED_BASELINE` is the honest default,
#: and it is where the PRD leaves the programme.
PILOT_STATES = ("PROPOSED_BASELINE", "AUTHORISED_FOR_CURRENT_USE")

#: Capability → the area whose default withholds it.  Read from `AREAS` so the
#: mapping cannot drift from the table above.
CAPABILITY_AREA = {capability: area["key"] for area in AREAS
                   for capability in area["capabilities"]}

#: How far ahead a decision's effective date may sit before it is treated as a
#: scheduling mistake rather than an effective date.
EFFECTIVE_SLACK = timedelta(minutes=1)


# --------------------------------------------------------------------- helpers --
def _text(value) -> str:
    return str(value or "").strip()


def _stamp() -> str:
    """A timestamp with microseconds, for ordering this register's own rows.

    The product reports seconds (`iso_z`), which is right for a receipt and wrong
    for a register that must decide whether a baseline update came after a
    decision: two writes in the same second would compare equal and a sign-off
    would survive a change it should have answered.
    """
    return (now_dt().astimezone(timezone.utc)
            .isoformat(timespec="microseconds").replace("+00:00", "Z"))


def _load(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _person(store: Store, person_id) -> dict:
    row = store.q1("SELECT id, display_name, status FROM persons WHERE id=?",
                   (_text(person_id),))
    if not row or row["status"] != "active":
        raise validation("The person does not resolve to an active person.",
                         code="PERSON_UNRESOLVED", person_id=person_id)
    return dict(row)


def _memberships(store: Store, person_id) -> list:
    return [dict(row) for row in store.q(
        "SELECT organisation_id, role FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role", (person_id,))]


def _default_project(store: Store) -> str | None:
    row = store.q1("SELECT id FROM projects ORDER BY id LIMIT 1")
    return row["id"] if row else None


def known_requirements() -> dict:
    """Every requirement row a local decision may affect, from §30's matrix.

    The pilot rows and the research rows are both read from
    `release_acceptance`, so a decision cannot name a requirement the release
    does not carry and the research rows stay importable without claiming them.
    """
    known = {}
    for row in release_acceptance.requirement_rows():
        for requirement in row["requirements"]:
            known[requirement] = {"capability": row["capability"],
                                  "signoff": row["signoff"],
                                  "pilot": True,
                                  "tests": list(row["tests"])}
    for row in release_acceptance.research_requirement_rows():
        for requirement in row["requirements"]:
            known[requirement] = {"capability": row["capability"],
                                  "signoff": row["signoff"],
                                  "pilot": False,
                                  "tests": [row["test"]]}
    return known


def known_change_tests() -> dict:
    """The tests a decision may name as the one that will change it.

    A12 and A13 are included: a research decision is changed by its own layer's
    acceptance, which the pilot register does not otherwise run.
    """
    known = {test: "the §29/§30 acceptance register"
             for test in release_acceptance.TESTS}
    known["A12"] = "the Layer 2 acceptance (its own release)"
    known["A13"] = "the Layer 3 acceptance (its own release)"
    known.update({test: "the §32 re-run matrix"
                  for test in decision_record.RERUN_ACCEPTANCES})
    return known


# -------------------------------------------------------------------- evidence --
def _probe(checks: list, key: str, label: str, fn) -> None:
    """Run one evidence check, keeping a refusal as an absent finding.

    Evidence a caller may not read is not evidence: the refusal becomes the
    finding's detail rather than an exception that hides the other checks.
    """
    try:
        present, detail = fn()
    except ApiError as error:
        present, detail = False, f"{error.code}: {error.message}"
    checks.append({"check": key, "label": label, "present": bool(present),
                   "detail": _text(detail)})


def _ehs_checks(store, actor, project_id, checks) -> None:
    def delegation():
        table = projects.readiness(store, project_id)
        if table["ready"]:
            return True, "Every required party role resolves with its delegation."
        roles = ", ".join(blocker["party_role"] for blocker in table["blockers"])
        return False, f"{len(table['blockers'])} delegation blocker(s): {roles}"

    def discovery_record():
        snapshot = discovery.discovery_snapshot(store, actor, project_id)
        if snapshot["complete"]:
            return True, ("The current discovery record carries all six G1 "
                          "facts.")
        missing = ", ".join(snapshot["missing_items"]) or "no record"
        return False, f"The discovery record is incomplete: {missing}"

    def contact_chain():
        roster = operations.roster(store)
        groups = roster["groups"]
        attested = [group for group in groups if group["fortified"]]
        ok = len(attested) == len(groups) and bool(groups)
        return ok, (f"{len(attested)}/{len(groups)} contact groups carry a "
                    f"staffed, attested contact")

    _probe(checks, "delegation_roster", "The delegation roster resolves", delegation)
    _probe(checks, "discovery_record", "The discovery record carries G1",
           discovery_record)
    _probe(checks, "contact_chain", "The contact chain is staffed and attested",
           contact_chain)


def _records_checks(store, actor, project_id, checks) -> None:
    def schedules():
        rows = retention.list_schedules(store, actor, project_id)
        classes = sorted({row["record_class"] for row in rows})
        return bool(rows), (f"{len(rows)} schedule(s) over {len(classes)} record "
                            f"class(es)" if rows else
                            "No retention schedule is defined for this project.")

    def copy_policy():
        rows = disclosure.list_field_classifications(store, actor,
                                                      project_id)
        unclassified = [row for row in rows
                        if not _text(row.get("classification"))]
        return not unclassified and bool(rows), (
            f"{len(rows)} classified fields, {len(unclassified)} unclassified")

    def exit_terms():
        plan = exit_delivery.active_exit_plan(store, project_id)
        if not plan:
            return False, "No exit plan records the terms on which records leave."
        return True, f"Exit plan {plan['id']} is active."

    _probe(checks, "retention_schedules", "Retention schedules are defined",
           schedules)
    _probe(checks, "record_copy_policy", "Field classification bounds copying",
           copy_policy)
    _probe(checks, "exit_terms", "Exit terms are recorded", exit_terms)


def _sponsor_checks(store, actor, project_id, checks) -> None:
    def entities():
        orgs = {row["organisation_id"] for row in projects.party_map(
            store, project_id) if row["organisation_id"]}
        if not orgs:
            return False, "No party names a legal entity on this project."
        rows = {row["id"]: row["status"] for row in store.q(
            "SELECT id, status FROM organisations ORDER BY id")}
        unverified = sorted(org for org in orgs
                            if rows.get(org) != "verified")
        return not unverified, (f"{len(orgs)} named entities, all verified"
                                if not unverified else
                                "unverified: " + ", ".join(unverified))

    def field_responsibilities():
        table = projects.readiness(store, project_id)
        unresolved = [blocker["party_role"] for blocker in table["blockers"]
                      if blocker["code"] == "UNRESOLVED_ROLE"]
        return not unresolved, (f"{len(table['blockers'])} field-responsibility "
                                f"gap(s)" if table["blockers"]
                                else "Every field responsibility is assigned")

    def economics():
        evidence = next_project.g5_evidence(store, actor, project_id)
        item = evidence["items"]["price_realised"]
        if item["resolved"]:
            return True, "The realised-price basis is recorded (G5)."
        return False, (f"No economic baseline: G5 still lacks "
                       f"{', '.join(evidence['missing_items'])}.")

    _probe(checks, "named_entities", "Every party names a verified entity",
           entities)
    _probe(checks, "field_responsibilities", "Field responsibilities are assigned",
           field_responsibilities)
    _probe(checks, "economic_baseline", "An economic baseline exists", economics)


def _engineering_checks(store, actor, project_id, checks) -> None:
    def drill():
        run = recovery.latest_run(store)
        if not run:
            return False, "No recovery drill has run against this store."
        return run["verdict"] == "RECONCILED", (
            f"Latest recovery run {run['id']}: {run['verdict']}")

    def verifier():
        row = store.q1("SELECT COUNT(*) AS n FROM verifier_releases WHERE "
                       "status='supported'")
        return row["n"] > 0, (f"{row['n']} supported verifier release(s)" if
                              row["n"] else
                              "No verifier release is marked supported.")

    def permission_tests():
        row = store.q1("SELECT COUNT(*) AS n FROM acceptance_runs WHERE "
                       "verdict='PASS'")
        return row["n"] > 0, (f"{row['n']} passing acceptance-suite run(s)" if
                             row["n"] else
                             "No acceptance suite has passed on this store.")

    def findings():
        open_rows = operations.list_incidents(store, actor, status="open")
        return not open_rows, (f"{len(open_rows)} open incident(s)" if open_rows
                               else "No open security or operations finding.")

    _probe(checks, "recovery_drill", "A recovery drill has reconciled", drill)
    _probe(checks, "supported_verifier", "A verifier release is supported",
           verifier)
    _probe(checks, "permission_tests", "The acceptance suite has passed",
           permission_tests)
    _probe(checks, "security_findings", "No finding is open", findings)


def _operations_checks(store, actor, project_id, checks) -> None:
    def staffed():
        roster = operations.roster(store)
        uncovered = roster["uncovered"]
        return not uncovered, (
            f"{roster['staffed_now']} staffed contacts over "
            f"{len(roster['groups'])} groups; uncovered: "
            f"{', '.join(uncovered) if uncovered else 'none'}")

    def escalation():
        roster = operations.roster(store)
        unattested = roster["unattested"]
        return not unattested, (
            f"unattested: {', '.join(unattested) if unattested else 'none'}")

    def fallbacks():
        rows = operations.list_fallbacks(store)
        stale = [row["dependency_key"] for row in rows
                 if row["state"] != "CURRENT"]
        return bool(rows) and not stale, (
            f"{len(rows)} fallback(s), stale: {', '.join(stale)}"
            if stale else f"{len(rows)} fallbacks current")

    def access():
        report = accessibility.audit_pages()
        return report["passed"], (
            f"{report['checks_passed']}/{report['checks']} structural checks, "
            f"{len(report['criteria'])} criteria, "
            f"{len(report['failures'])} failure(s)")

    _probe(checks, "staffed_windows", "Staffed windows are covered", staffed)
    _probe(checks, "escalation_contacts", "Escalation contacts are attested",
           escalation)
    _probe(checks, "failure_messages", "Fallbacks are current", fallbacks)
    _probe(checks, "accessibility_acceptance", "Accessibility acceptance passes",
           access)


def _research_checks(store, actor, project_id, checks) -> None:
    def study():
        rows = planning_study.studies(store, actor)
        return bool(rows), (f"{len(rows)} registered study(ies)" if rows else
                            "No study is registered for a research layer.")

    def packet():
        layers = planning_study.layer_state(store)["layers"]
        promoted = [key for key, layer in layers.items() if layer["packet_id"]]
        return bool(promoted), (
            f"promotion packet(s) recorded for {', '.join(sorted(promoted))}"
            if promoted else "Neither layer has a promotion packet.")

    def stop_criteria():
        layers = planning_study.layer_state(store)["layers"]
        disabled = [key for key, layer in layers.items()
                    if layer["state"] == "DISABLED"]
        return len(disabled) == 2, (
            f"layers disabled: {', '.join(sorted(disabled))}" if disabled else
            "A research layer is enabled without this owner's sign-off.")

    _probe(checks, "study_registered", "A study is registered", study)
    _probe(checks, "promotion_packet", "A promotion packet exists", packet)
    _probe(checks, "stop_criteria", "Both layers stay disabled by default",
           stop_criteria)


_EVIDENCE = {"EHS": _ehs_checks, "RECORDS_COUNSEL": _records_checks,
             "CONTRACTOR_SPONSOR": _sponsor_checks,
             "ENGINEERING": _engineering_checks,
             "OPERATIONS": _operations_checks, "RESEARCH": _research_checks}


def evidence(store: Store, actor: Actor, project_id, area: str) -> list:
    """Read one area's evidence checks from the product's own records."""
    area = _area(area)
    checks: list = []
    _EVIDENCE[area](store, actor, project_id, checks)
    return checks


def _area(key) -> str:
    key = _text(key).upper()
    if key not in AREA_INDEX:
        raise validation("The decision owner is not one of §31's six.",
                         code="AREA_UNKNOWN", area=key, allowed=list(AREA_ORDER))
    return key


# ------------------------------------------------------------------- decisions --
def _live_decision(store: Store, area: str) -> dict | None:
    row = store.q1("SELECT * FROM pilot_decisions WHERE area=? AND "
                   "state='ACCEPTED' ORDER BY recorded_at DESC, id DESC LIMIT 1",
                   (area,))
    return dict(row) if row else None


def _decision_view(row) -> dict:
    row = dict(row)
    view = {
        "decision_id": row["id"],
        "area": row["area"],
        "owner": AREA_INDEX[row["area"]]["owner"],
        "decision": row["decision"],
        "state": row["state"],
        "owner_person": row["owner_person"],
        "owner_org": row["owner_org"],
        "owner_role": row["owner_role"],
        "evidence": _load(row["evidence_json"], []),
        "effective_from": row["effective_from"],
        "requirement_ids": _load(row["requirement_ids_json"], []),
        "changes_when": row["changes_when"],
        "note": row["note"] or "",
        "recorded_by": row["recorded_by_person"],
        "recorded_at": row["recorded_at"],
        "superseded_by": row["superseded_by"],
        "withdrawn_reason": row["withdrawn_reason"] or "",
    }
    view["default"] = AREA_INDEX[row["area"]]["default"]
    view["capabilities"] = list(AREA_INDEX[row["area"]]["capabilities"])
    return view


def record_decision(store: Store, actor: Actor, *, area, decision, owner_person,
                    evidence, effective_from, requirement_ids, changes_when,
                    owner_role="", note="") -> dict:
    """Record one local decision, with the six fields §31 requires.

    The owner must be an active person — and hold `owner_role` when one is named —
    and the owner is the signer: a decision minuted for somebody else is refused,
    because §31 makes the accountable owner the person who signs.  The evidence
    must be a non-empty list of references, the effective date must
    not be in the future, every affected requirement must exist in the §30 matrix
    and the change test must be one this repository runs.  A decision supersedes
    the previous live decision in its area rather than editing it.
    """
    auth.check_action(store, actor, "pilot_signoff")
    area = _area(area)
    decision = _text(decision)
    if not decision:
        raise missing_basis("decision")
    evidence_refs = ([evidence] if isinstance(evidence, str) else
                     [_text(item) for item in (evidence or [])])
    evidence_refs = [item for item in evidence_refs if item]
    if not evidence_refs:
        raise missing_basis("evidence", AREA_INDEX[area]["owner"])
    owner = _person(store, owner_person)
    memberships = _memberships(store, owner["id"])
    role = _text(owner_role)
    if role:
        if not any(member["role"] == role for member in memberships):
            raise validation(
                "The named owner does not hold the role the decision cites.",
                code="OWNER_ROLE_NOT_HELD", owner_person=owner["id"],
                owner_role=role,
                roles=[member["role"] for member in memberships])
    else:
        if not memberships:
            raise validation(
                "The named owner holds no active membership, so no organisation "
                "or role can be credited with the decision.",
                code="OWNER_UNATTACHED", owner_person=owner["id"])
        role = memberships[0]["role"]
    if not _text(effective_from):
        raise missing_basis("effective_from")
    if owner["id"] != actor.person_id:
        raise validation(
            "A local decision is signed by its accountable owner; a decision "
            "minuted on somebody else's behalf does not lift a default.",
            code="NOT_THE_OWNER", owner_person=owner["id"],
            actor_person=actor.person_id)
    effective = parse_instant(_text(effective_from), "effective_from")
    if effective > now_dt() + EFFECTIVE_SLACK:
        raise validation(
            "A decision takes effect on or before the day it is recorded; a "
            "later date is a plan, and a plan does not lift a default.",
            code="EFFECTIVE_IN_FUTURE",
            effective_from=effective.isoformat())
    known = known_requirements()
    requirements = sorted({_text(item).upper()
                           for item in (requirement_ids or []) if _text(item)})
    if not requirements:
        raise missing_basis("requirement_ids", AREA_INDEX[area]["owner"])
    unknown = [item for item in requirements if item not in known]
    if unknown:
        raise validation(
            "A local decision affects requirement rows the §30 matrix carries.",
            code="REQUIREMENT_UNKNOWN", unknown=unknown, known=sorted(known))
    changes_when = _text(changes_when).upper()
    if not changes_when:
        raise missing_basis("changes_when", AREA_INDEX[area]["owner"])
    change_tests = known_change_tests()
    if changes_when not in change_tests:
        raise validation(
            "A decision names the acceptance test that will change it.",
            code="CHANGE_TEST_UNKNOWN", changes_when=changes_when,
            known=sorted(change_tests))
    recorded_at = _stamp()
    decision_id = new_id("PDEC")
    with store.tx() as conn:
        previous = conn.execute(
            "SELECT id FROM pilot_decisions WHERE area=? AND state='ACCEPTED'",
            (area,)).fetchall()
        conn.execute(
            "UPDATE pilot_decisions SET state='SUPERSEDED', superseded_by=?, "
            "superseded_at=? WHERE area=? AND state='ACCEPTED'",
            (decision_id, recorded_at, area))
        conn.execute(
            "INSERT INTO pilot_decisions(id, area, decision, state, "
            "owner_person, owner_org, owner_role, evidence_json, effective_from, "
            "requirement_ids_json, changes_when, note, recorded_by_person, "
            "recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (decision_id, area, decision, "ACCEPTED", owner["id"],
             memberships[0]["organisation_id"], role,
             json.dumps(evidence_refs, sort_keys=True), iso_z(effective),
             json.dumps(requirements, sort_keys=True), changes_when, _text(note),
             actor.person_id, recorded_at))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="PILOT_DECISION_RECORDED",
            entity_type="pilot_decision", entity_id=decision_id,
            payload={"area": area, "state": "ACCEPTED", "owner_person":
                     owner["id"], "requirement_ids": requirements,
                     "changes_when": changes_when,
                     "superseded": [row["id"] for row in previous]})
    return _decision_view(store.q1("SELECT * FROM pilot_decisions WHERE id=?",
                                   (decision_id,)))


def withdraw_decision(store: Store, actor: Actor, decision_id, *, reason) -> dict:
    """Take a decision back.  The area returns to its default immediately."""
    auth.check_action(store, actor, "pilot_signoff")
    row = store.q1("SELECT * FROM pilot_decisions WHERE id=?",
                   (_text(decision_id),))
    if not row:
        raise ApiError(404, "PILOT_DECISION_NOT_FOUND",
                       "No such local decision.", next_actions=["CHECK_IDENTIFIER"])
    if row["state"] != "ACCEPTED":
        raise validation("Only a live decision can be withdrawn.",
                         code="DECISION_NOT_LIVE", state=row["state"])
    reason = _text(reason)
    if not reason:
        raise missing_basis("reason")
    withdrawn_at = _stamp()
    with store.tx() as conn:
        conn.execute("UPDATE pilot_decisions SET state='WITHDRAWN', "
                     "withdrawn_reason=?, superseded_at=? WHERE id=?",
                     (reason, withdrawn_at, row["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="PILOT_DECISION_WITHDRAWN",
            entity_type="pilot_decision", entity_id=row["id"],
            payload={"area": row["area"], "reason": reason})
    return _decision_view(store.q1("SELECT * FROM pilot_decisions WHERE id=?",
                                   (row["id"],)))


def decisions(store: Store, *, area=None, state=None, limit=200) -> list:
    sql = "SELECT * FROM pilot_decisions"
    params: list = []
    clauses = []
    if area:
        clauses.append("area=?")
        params.append(_area(area))
    if state:
        state = _text(state).upper()
        if state not in DECISION_STATES:
            raise validation("A decision is accepted, superseded or withdrawn.",
                             code="DECISION_STATE_UNKNOWN", state=state,
                             allowed=list(DECISION_STATES))
        clauses.append("state=?")
        params.append(state)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY recorded_at DESC, id DESC LIMIT ?"
    params.append(int(limit))
    return [_decision_view(row) for row in store.q(sql, tuple(params))]


# ------------------------------------------------------------------- baselines --
def _baseline_view(row) -> dict:
    row = dict(row)
    return {
        "baseline_id": row["id"],
        "version_no": row["version_no"],
        "reason": row["reason"],
        "triggers": _load(row["triggers_json"], []),
        "affected_requirements": _load(row["affected_requirements_json"], []),
        "affected_areas": _load(row["affected_areas_json"], []),
        "tests_to_rerun": _load(row["tests_to_rerun_json"], []),
        "supersedes_id": row["supersedes_id"],
        "recorded_by": row["recorded_by_person"],
        "recorded_at": row["recorded_at"],
        "note": row["note"] or "",
    }


def baseline(store: Store) -> dict:
    """The current baseline.  Version 0 is the PRD as issued.

    It is returned as a version rather than an absent row so a reader can tell
    "no update has been recorded" from "the baseline is empty": §31 treats the
    document as a baseline, and this is what it says until the meeting changes it.
    """
    row = store.q1("SELECT * FROM pilot_baselines ORDER BY version_no DESC, "
                   "id DESC LIMIT 1")
    if row:
        return _baseline_view(row)
    return {
        "baseline_id": None, "version_no": 0,
        "reason": "The PRD as issued (no local baseline recorded).",
        "triggers": [], "affected_requirements": [], "affected_areas": [],
        "tests_to_rerun": [], "supersedes_id": None, "recorded_by": None,
        "recorded_at": None, "note": "",
    }


def baselines(store: Store) -> list:
    return [_baseline_view(row) for row in store.q(
        "SELECT * FROM pilot_baselines ORDER BY version_no DESC, id DESC")]


def _rerun_tests(requirements: list) -> list:
    """The acceptance tests that a baseline change puts back on the run list.

    §32 already names the replays each requirement row carries; §30's matrix names
    the acceptance test beside it.  Both are collected, because a changed role or
    reporting route invalidates the replay *and* the acceptance that read it.
    """
    wanted = set(requirements)
    matrix = known_requirements()
    reruns = []
    for test, detail in sorted(decision_record.RERUN_ACCEPTANCES.items()):
        row = detail["row"]
        if row in wanted:
            reruns.append({"test": test, "row": row, "replay": detail["replay"],
                           "reason": "requirement row changed"})
    for test in release_acceptance.TEST_ORDER:
        capability = release_acceptance.TESTS[test][0]
        affected = [requirement for requirement, detail in matrix.items()
                    if detail["capability"] == capability
                    and requirement in wanted]
        if affected:
            reruns.append({"test": test, "row": affected[0],
                           "replay": f"python3 -m app.release_acceptance "
                                     f"run {test}",
                           "reason": "the capability's requirement changed"})
    seen, out = set(), []
    for entry in reruns:
        if entry["test"] in seen:
            continue
        seen.add(entry["test"])
        out.append(entry)
    return out


def record_baseline_update(store: Store, actor: Actor, *, reason, triggers,
                           affected_requirements, note="") -> dict:
    """Record a baseline update and put the affected areas back to sign-off.

    The five triggers of §31 are the whole permitted set.  At least one affected
    requirement is required, because an update that touches nothing is a note; the
    areas that must re-sign and the tests that will be re-run are computed from
    the requirements rather than supplied, so they cannot be understated.
    """
    auth.check_action(store, actor, "pilot_signoff")
    reason = _text(reason)
    if not reason:
        raise missing_basis("reason")
    wanted_triggers = sorted({_text(item).upper().replace(" ", "_")
                              for item in (triggers or []) if _text(item)})
    if not wanted_triggers:
        raise missing_basis("triggers")
    unknown_triggers = [item for item in wanted_triggers
                        if item not in TRIGGERS]
    if unknown_triggers:
        raise validation(
            "§31 names the changes that update the baseline.", code=
            "TRIGGER_UNKNOWN", unknown=unknown_triggers, allowed=list(TRIGGERS))
    known = known_requirements()
    requirements = sorted({_text(item).upper() for item in
                           (affected_requirements or []) if _text(item)})
    if not requirements:
        raise missing_basis("affected_requirements")
    unknown = [item for item in requirements if item not in known]
    if unknown:
        raise validation(
            "A baseline update affects requirement rows the matrix carries.",
            code="REQUIREMENT_UNKNOWN", unknown=unknown, known=sorted(known))
    affected_areas = [area["key"] for area in AREAS
                      if set(area["requirements"]) & set(requirements)]
    if not affected_areas:
        raise validation(
            "No owner's requirements cover this change, so no area would sign "
            "again; name the requirement the change reaches.",
            code="NO_AFFECTED_AREA", affected_requirements=requirements)
    tests = _rerun_tests(requirements)
    current = store.q1("SELECT * FROM pilot_baselines ORDER BY version_no DESC, "
                       "id DESC LIMIT 1")
    version = (current["version_no"] + 1) if current else 1
    baseline_id = new_id("PBASE")
    recorded_at = _stamp()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO pilot_baselines(id, version_no, reason, triggers_json, "
            "affected_requirements_json, affected_areas_json, "
            "tests_to_rerun_json, supersedes_id, recorded_by_person, recorded_at, "
            "note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (baseline_id, version, reason, json.dumps(wanted_triggers),
             json.dumps(requirements), json.dumps(affected_areas),
             json.dumps(tests), current["id"] if current else None,
             actor.person_id, recorded_at, _text(note)))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="PILOT_BASELINE_UPDATED",
            entity_type="pilot_baseline", entity_id=baseline_id,
            payload={"version_no": version, "triggers": wanted_triggers,
                     "affected_areas": affected_areas,
                     "tests_to_rerun": [entry["test"] for entry in tests]})
    return _baseline_view(store.q1("SELECT * FROM pilot_baselines WHERE id=?",
                                   (baseline_id,)))


def _re_signature_required(store: Store, area: str, decision) -> bool:
    """Whether a baseline update landed after this decision, in its area.

    The comparison is by recorded time and by requirement: an update that does not
    touch this owner's rows leaves their sign-off standing.
    """
    latest = baseline(store)
    if not latest["recorded_at"] or not decision:
        return False
    if (parse_instant(latest["recorded_at"], "recorded_at") <=
            parse_instant(decision["recorded_at"], "recorded_at")):
        return False
    return bool(set(AREA_INDEX[area]["requirements"])
                & set(latest["affected_requirements"]))


def decision_log() -> list:
    """§31's initial decision log: ADR-01…ADR-06, each with its reopen trigger.

    The log is the rest of "what remains open": every architectural decision the
    baseline carries is provisional, and the sentence that reopens it is part of
    the record rather than a note in a meeting.
    """
    return [{"adr": row["id"], "title": row["title"],
             "default": row["default"], "reopen_when": row["reopen_when"]}
            for row in release_rehearsal.DECISIONS]


# ----------------------------------------------------------------------- state --
def area_state(store: Store, actor: Actor, project_id, area: str, *,
               at: datetime | None = None) -> dict:
    """One owner's row: the artefacts, the evidence, the decision, the default."""
    area = _area(area)
    definition = AREA_INDEX[area]
    checks = evidence(store, actor, project_id, area)
    present = all(check["present"] for check in checks)
    missing = [check["check"] for check in checks if not check["present"]]
    row = _live_decision(store, area)
    decision = _decision_view(row) if row else None
    at = at or now_dt()
    live = (bool(decision) and parse_instant(decision["effective_from"],
                                                 "effective_from") <= at)
    re_sign = live and _re_signature_required(store, area, decision)
    if live and not re_sign and present:
        state = "AUTHORISED"
    elif live and re_sign:
        state = "RE_SIGNATURE_REQUIRED"
    elif live and not present:
        state = "DECISION_LIVE_EVIDENCE_MISSING"
    elif present:
        state = "EVIDENCE_READY_DECISION_MISSING"
    else:
        state = "UNRESOLVED_DEFAULT"
    default_in_force = state != "AUTHORISED"
    return {
        "area": area,
        "owner": definition["owner"],
        "artefacts_required": list(definition["artefacts"]),
        "default": definition["default"],
        "requirements": list(definition["requirements"]),
        "capabilities": list(definition["capabilities"]),
        "blocks_pilot": definition["blocks_pilot"],
        "state": state,
        "default_in_force": default_in_force,
        "withheld": list(definition["capabilities"]) if default_in_force else [],
        "evidence": checks,
        "evidence_present": present,
        "missing_evidence": missing,
        "decision": decision,
        "decision_live": live,
        "re_signature_required": re_sign,
        "next_action": _next_action(state, definition, decision, missing),
    }


def _next_action(state: str, definition: dict, decision, missing: list) -> dict:
    owner = definition["owner"]
    if state == "AUTHORISED":
        return {"action": "NONE", "owner": owner,
                "detail": "The decision is live over present evidence."}
    if state == "RE_SIGNATURE_REQUIRED":
        return {"action": "SIGN_AGAIN", "owner": owner,
                "detail": "A baseline update touched this owner's requirements "
                          "after the decision was recorded."}
    if state == "DECISION_LIVE_EVIDENCE_MISSING":
        return {"action": "SUPPLY_EVIDENCE", "owner": owner,
                "missing": missing,
                "detail": "The decision stands on evidence that is not present."}
    if state == "EVIDENCE_READY_DECISION_MISSING":
        return {"action": "RECORD_DECISION", "owner": owner,
                "detail": "The evidence is present; the owner has not signed."}
    return {"action": "SUPPLY_EVIDENCE_AND_DECISION", "owner": owner,
            "missing": missing,
            "detail": "The default of §31 stays in force until both exist."}


def _participation(store: Store, project_id) -> dict:
    """Whether both sides of the pilot actually took part.

    Read from the project's parties and the organisations they name: a project
    with a contractor side and a utility side is two-party, anything else is a
    unilateral record and may report only its reconstruction result.
    """
    parties = projects.party_map(store, project_id)
    org_ids = sorted({row["organisation_id"] for row in parties
                      if row["organisation_id"]})
    types = {row["id"]: row["org_type"] for row in store.q(
        "SELECT id, org_type FROM organisations ORDER BY id")}
    present_types = sorted({types[org] for org in org_ids if org in types})
    sides = {"contractor"} & set(present_types)
    other = set(present_types) & {"utility", "developer", "statutory_issuer"}
    both = bool(sides) and bool(other)
    return {
        "organisations": org_ids,
        "organisation_types": present_types,
        "mode": "TWO_PARTY" if both else "UNILATERAL",
        "both_parties_participated": both,
        "independent_adoption": both,
        "claim": ("Both organisations took part; the summary may be reported as "
                  "the pilot's result." if both else UNILATERAL_RULE),
    }


def pilot_state(store: Store, actor: Actor, project_id=None, *,
                at: datetime | None = None) -> dict:
    """The meeting's answer: six owners, six defaults, and what is still open."""
    project_id = project_id or _default_project(store)
    if not project_id:
        raise validation("There is no project to report a pilot baseline for.",
                         code="NO_PROJECT")
    at = at or now_dt()
    areas = [area_state(store, actor, project_id, key, at=at)
             for key in AREA_ORDER]
    blocking = [row for row in areas if row["blocks_pilot"]]
    open_areas = [row["area"] for row in blocking
                  if row["state"] != "AUTHORISED"]
    defaults = [{"area": row["area"], "default": row["default"],
                 "withheld": row["withheld"], "state": row["state"]}
                for row in areas if row["default_in_force"]]
    latest = baseline(store)
    recorded = _latest_approval(store, latest["baseline_id"])
    blocking_capabilities = {capability for row in blocking
                             for capability in row["capabilities"]}
    approved = bool(recorded) and not open_areas and blocking_capabilities <= set(
        recorded["capabilities"])
    state = "PROPOSED_BASELINE" if open_areas else "AUTHORISED_FOR_CURRENT_USE"
    return {
        "project_id": project_id,
        "computed_at": iso_z(at),
        "state": state,
        "approved": approved,
        "approved_means": ("a recorded approval covering every blocking "
                           "capability against this baseline; the state alone "
                           "is not an approval"),
        "rule": RULE,
        "areas": areas,
        "open_areas": open_areas,
        "defaults_in_force": defaults,
        "baseline": latest,
        "current_decision_display": _gate_of(
            {row["area"]: row for row in areas}["EHS"]),
        "adr_log": decision_log(),
        "participation": _participation(store, project_id),
        "approval": {
            "possible": not open_areas,
            "recorded": recorded,
            "approvable_now": [capability for row in areas
                               if row["state"] == "AUTHORISED"
                               for capability in row["capabilities"]],
            "requires": ("a live decision over present evidence for every area "
                         "the named capabilities depend on, and a named "
                         "approver from each participating organisation"),
        },
        "next_actions": [row["next_action"] for row in areas
                         if row["next_action"]["action"] != "NONE"],
    }


def capability(store: Store, actor: Actor, project_id, key) -> dict:
    """Whether one withheld capability is authorised, and by whose default."""
    key = _text(key)
    if key not in CAPABILITY_AREA:
        raise validation("The capability is not one §31's owners withhold.",
                         code="CAPABILITY_UNKNOWN", capability=key,
                         allowed=sorted(CAPABILITY_AREA))
    area = CAPABILITY_AREA[key]
    state = area_state(store, actor, project_id, area)
    authorised = state["state"] == "AUTHORISED"
    return {"capability": key, "area": area, "authorised": authorised,
            "state": state["state"],
            "holder": None if authorised else state["owner"],
            "default": None if authorised else state["default"],
            "report_as": ("CURRENT_USE" if authorised else
                          "HISTORICAL_REPLAY_ONLY"
                          if area == "EHS" else "WITHHELD")}


def capabilities(store: Store, actor: Actor, project_id) -> list:
    return [capability(store, actor, project_id, key)
            for key in sorted(CAPABILITY_AREA)]


# -------------------------------------------------------------- display gate --
def _gate_of(row: dict) -> dict:
    """The display gate for one area row, without reading the evidence again."""
    authorised = row["state"] == "AUTHORISED"
    return {
        "capability": "current_decision_display",
        "area": row["area"],
        "owner": row["owner"],
        "authorised": authorised,
        "mode": "CURRENT_DECISION" if authorised else "HISTORICAL_REPLAY_ONLY",
        "present_as": "CURRENT" if authorised else "HISTORICAL_REPLAY",
        "default": None if authorised else row["default"],
        "area_state": row["state"],
        "missing_evidence": [] if authorised else row["missing_evidence"],
        "decision_id": (row["decision"] or {}).get("decision_id"),
    }


def display_gate(store: Store, actor: Actor, project_id) -> dict:
    """Whether a *current* decision may be displayed, or only a historical replay.

    §31 gives the site EHS owner one capability of their own: until they sign over
    present evidence, "historical replay only, no current decision display" is the
    default.  This is the function the status surface reads, so the default is one
    lookup rather than a paragraph in a policy: it returns the area's state, the
    sentence that holds, and which of the two presentations is allowed.
    """
    return _gate_of(area_state(store, actor, project_id, "EHS"))


# -------------------------------------------------------------------- approval --
def _latest_approval(store: Store, baseline_id) -> dict | None:
    """The latest approval recorded against this baseline, if any."""
    row = store.q1("SELECT * FROM pilot_approvals ORDER BY recorded_at DESC, "
                   "id DESC LIMIT 1")
    if not row:
        return None
    view = _approval_view(row)
    if view["baseline_id"] != baseline_id:
        return None
    return {"approval_id": view["approval_id"],
            "capabilities": view["capabilities"],
            "participation_mode": view["participation_mode"],
            "independent_adoption": view["independent_adoption"],
            "recorded_at": view["recorded_at"]}


def _approval_view(row) -> dict:
    row = dict(row)
    summary = _load(row["summary"], {})
    return {
        "approval_id": row["id"],
        "release_ref": row["release_ref"],
        "approvers": _load(row["approvers_json"], []),
        "areas": _load(row["areas_json"], []),
        "capabilities": summary.get("capabilities", []),
        "withheld": summary.get("withheld", []),
        "participation_mode": row["participation_mode"],
        "independent_adoption": bool(row["independent_adoption"]),
        "summary": summary,
        "baseline_id": summary.get("baseline_id"),
        "baseline_version": summary.get("baseline_version"),
        "recorded_by": row["recorded_by_person"],
        "recorded_at": row["recorded_at"],
        "note": row["note"] or "",
    }


def record_approval(store: Store, actor: Actor, project_id, *, release_ref,
                    approvers, capabilities=None, note="") -> dict:
    """Record an approval for the capabilities that are authorised — and only those.

    With no capabilities named, the approval covers the whole pilot and every
    blocking owner must have signed over present evidence; a single unresolved
    area refuses it with that owner's default.  Naming capabilities approves just
    those: the operations owner may authorise live dependence while the EHS
    default still keeps current decision display off.  The record states which
    capabilities it approves, which stay withheld, and the participation mode it
    was given under — a unilateral project is stored with `independent_adoption`
    false and a summary that may report only the reconstruction result.
    """
    auth.check_action(store, actor, "pilot_signoff")
    release_ref = _text(release_ref)
    if not release_ref:
        raise missing_basis("release_ref")
    people = []
    for person_id in (approvers or []):
        person = _person(store, person_id)
        if person["id"] not in [row["id"] for row in people]:
            people.append(person)
    if not people:
        raise missing_basis("approvers")
    if capabilities:
        wanted = sorted({_text(item) for item in capabilities if _text(item)})
        unknown = [item for item in wanted if item not in CAPABILITY_AREA]
        if unknown:
            raise validation("The capability is not one §31's owners withhold.",
                             code="CAPABILITY_UNKNOWN", unknown=unknown,
                             allowed=sorted(CAPABILITY_AREA))
    else:
        wanted = sorted(capability for area in AREAS if area["blocks_pilot"]
                        for capability in area["capabilities"])
    state = pilot_state(store, actor, project_id)
    areas = sorted({CAPABILITY_AREA[item] for item in wanted})
    rows = {row["area"]: row for row in state["areas"]}
    blocked = [area for area in areas if rows[area]["state"] != "AUTHORISED"]
    if blocked:
        raise ApiError(
            409, "PILOT_NOT_APPROVED",
            "An approval names only capabilities whose owner has signed over "
            "present evidence; these are still under the §31 default.",
            next_actions=["RECORD_THE_MISSING_DECISIONS"],
            blocked_areas=blocked,
            defaults={area: rows[area]["default"] for area in blocked},
            missing_evidence={area: rows[area]["missing_evidence"]
                              for area in blocked},
            rule=RULE)
    participation = state["participation"]
    approver_orgs = {}
    for person in people:
        member = _memberships(store, person["id"])
        approver_orgs[person["id"]] = ([row["organisation_id"] for row in member]
                                       or [None])
    if participation["both_parties_participated"]:
        named = {org for orgs in approver_orgs.values() for org in orgs if org}
        partner = set(participation["organisations"]) - _contractor_orgs(
            store, participation["organisations"])
        if not named & partner:
            raise validation(
                "A two-party approval names an approver from the utility or "
                "receiving organisation, not only from the contractor.",
                code="APPROVAL_ONE_SIDED", named=sorted(named),
                required=sorted(partner))
    latest = state["baseline"]
    withheld = sorted(set(CAPABILITY_AREA) - set(wanted))
    summary = {
        "build_identifier": _build_identifier(store, release_ref),
        "baseline_id": latest["baseline_id"],
        "baseline_version": latest["version_no"],
        "release_ref": release_ref,
        "capabilities": wanted,
        "withheld": withheld,
        "participation_mode": participation["mode"],
        "independent_adoption": participation["independent_adoption"],
        "claim": participation["claim"],
        "areas": [{"area": area,
                   "decision_id": (rows[area]["decision"] or {}).get(
                       "decision_id"),
                   "evidence_present": rows[area]["evidence_present"]}
                  for area in areas],
        "known_limitations": [rows[area]["default"] for area in withheld_areas(
            rows, withheld)],
    }
    approval_id = new_id("PAPP")
    recorded_at = _stamp()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO pilot_approvals(id, release_ref, approvers_json, "
            "areas_json, participation_mode, independent_adoption, summary, "
            "recorded_by_person, recorded_at, note) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (approval_id, release_ref, json.dumps([p["id"] for p in people]),
             json.dumps(areas), participation["mode"],
             1 if participation["independent_adoption"] else 0,
             json.dumps(summary, sort_keys=True), actor.person_id, recorded_at,
             _text(note)))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="PILOT_APPROVAL_RECORDED",
            entity_type="pilot_approval", entity_id=approval_id,
            payload={"release_ref": release_ref, "capabilities": wanted,
                     "participation_mode": participation["mode"],
                     "independent_adoption": participation["independent_adoption"],
                     "baseline_version": latest["version_no"]})
    return _approval_view(store.q1("SELECT * FROM pilot_approvals WHERE id=?",
                                   (approval_id,)))


def withheld_areas(rows: dict, withheld: list) -> list:
    """The areas whose capabilities a narrow approval leaves under the default."""
    areas = sorted({CAPABILITY_AREA[item] for item in withheld})
    return [area for area in areas if rows[area]["default_in_force"]]


def _contractor_orgs(store: Store, org_ids) -> set:
    rows = {row["id"]: row["org_type"] for row in store.q(
        "SELECT id, org_type FROM organisations ORDER BY id")}
    return {org for org in org_ids if rows.get(org) == "contractor"}


def _build_identifier(store: Store, release_ref: str) -> str:
    """The build the approval names: the release's own record, or this build.

    §31 wants the build identifier in the summary.  When the release has an
    acceptance record, its build identifier is the one that was tested; otherwise
    the register names the build it is running in and says so.
    """
    row = store.q1("SELECT build_identifier FROM acceptance_records WHERE "
                   "release_ref=? ORDER BY version DESC, created_at DESC "
                   "LIMIT 1",
                   (release_ref,))
    return row["build_identifier"] if row else f"{__version__} (untested build)"


def approvals(store: Store) -> list:
    return [_approval_view(row) for row in store.q(
        "SELECT * FROM pilot_approvals ORDER BY recorded_at DESC, id DESC")]


# ------------------------------------------------------------------------- CLI --
def _summary_lines(state: dict) -> list:
    lines = [f"Pilot baseline v{state['baseline']['version_no']}: "
             f"{state['baseline']['reason']}",
             f"State: {state['state']} — approved: {state['approved']}",
             f"Participation: {state['participation']['mode']} "
             f"(independent adoption: "
             f"{state['participation']['independent_adoption']})"]
    if state["participation"]["mode"] != "TWO_PARTY":
        lines.append(f"  {UNILATERAL_RULE}")
    for row in state["areas"]:
        lines.append(f"  [{row['state']}] {row['area']} — {row['owner']}")
        if row["default_in_force"]:
            lines.append(f"      default in force: {row['default']}")
            lines.append(f"      withheld: {', '.join(row['withheld'])}")
        if row["missing_evidence"]:
            lines.append(f"      missing evidence: "
                         f"{', '.join(row['missing_evidence'])}")
        if row["decision"]:
            lines.append(f"      decision {row['decision']['decision_id']} by "
                         f"{row['decision']['owner_person']} effective "
                         f"{row['decision']['effective_from']}")
    lines.append("Provisional decisions: "
                 + ", ".join(row["adr"] for row in state["adr_log"])
                 + " — each reopens on its own trigger.")
    if state["baseline"]["tests_to_rerun"]:
        tests = ", ".join(entry["test"] for entry
                          in state["baseline"]["tests_to_rerun"])
        lines.append(f"Baseline update puts back: {tests}")
    lines.append(RULE)
    return lines


def _cli(argv=None) -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(
        prog="python3 -m app.pilot_signoff",
        description="PR-52: PRD §31 — who signs off, and what remains open.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--project", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO",
                        help="whose session records the row; a decision must be "
                             "signed by its accountable owner")
    sub = parser.add_subparsers(dest="command")
    report = sub.add_parser("report", parents=[common])
    report.add_argument("--release", default="REL-PR52-REPORT")
    record = sub.add_parser("decision", parents=[common])
    record.add_argument("--area", required=True)
    record.add_argument("--decision", required=True)
    record.add_argument("--owner", required=True)
    record.add_argument("--owner-role", default="")
    record.add_argument("--evidence", action="append", required=True)
    record.add_argument("--effective-from", required=True)
    record.add_argument("--requirement", action="append", required=True)
    record.add_argument("--changes-when", required=True)
    record.add_argument("--note", default="")
    withdraw = sub.add_parser("withdraw", parents=[common])
    withdraw.add_argument("--decision-id", required=True)
    withdraw.add_argument("--reason", required=True)
    update = sub.add_parser("baseline", parents=[common])
    update.add_argument("--reason", required=True)
    update.add_argument("--trigger", action="append", required=True)
    update.add_argument("--requirement", action="append", required=True)
    update.add_argument("--note", default="")
    approve = sub.add_parser("approve", parents=[common])
    approve.add_argument("--release", required=True)
    approve.add_argument("--approver", action="append", required=True)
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
    project_id = args.project or _default_project(store)
    try:
        if args.command == "decision":
            out = record_decision(
                store, actor, area=args.area, decision=args.decision,
                owner_person=args.owner, owner_role=args.owner_role,
                evidence=args.evidence, effective_from=args.effective_from,
                requirement_ids=args.requirement,
                changes_when=args.changes_when, note=args.note)
        elif args.command == "withdraw":
            out = withdraw_decision(store, actor, args.decision_id,
                                    reason=args.reason)
        elif args.command == "baseline":
            out = record_baseline_update(
                store, actor, reason=args.reason, triggers=args.trigger,
                affected_requirements=args.requirement, note=args.note)
        elif args.command == "approve":
            out = record_approval(store, actor, project_id,
                                  release_ref=args.release,
                                  approvers=args.approver)
        else:
            out = pilot_state(store, actor, project_id)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
    elif args.command in (None, "report"):
        print("\n".join(_summary_lines(out)))
    else:
        print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
