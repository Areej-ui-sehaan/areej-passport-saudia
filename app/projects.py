"""PR-03 Project parties (PRD 03).

Owner, account holder, EPC/MEP contractor, preparer, occupier, consent
holder, EHS lead, network controller, destination operator and statutory
issuer are stored independently: three different legal entities may hold
three roles on one project, and a billing contact can never stand in for
the consent holder.  Unresolved roles are allowed in draft; a readiness
check surfaces every missing required delegation before submission.
"""
from __future__ import annotations

from .auth import Actor, accessible_project_or_404, check_action
from .db import Store
from .errors import validation
from .util import new_id, now_iso

PARTY_ROLES = [
    "owner", "account_holder", "epc_contractor", "mep_contractor", "preparer",
    "occupier", "consent_holder", "ehs_lead", "network_controller",
    "destination_operator", "statutory_issuer",
    # PR-27/PR-28: a named disclosure reviewer and an exit custodian are
    # parties in their own right, never implied by a billing contact.
    "designated_reviewer", "records_custodian",
    # PR-61 (Delivery Plan §02, Cheyenne): the party notices are served on is a standing
    # party of its own, never inferred from the account holder or the contractor.
    "notice_recipient",
]
# Roles whose absence/delegation gap blocks a positive readiness result.
REQUIRED_PARTY_ROLES = ["owner", "consent_holder", "ehs_lead",
                        "network_controller", "destination_operator",
                        "statutory_issuer"]
# Roles that must carry delegation evidence, not merely a name.
DELEGATION_ROLES = {"consent_holder", "ehs_lead", "network_controller",
                    "destination_operator", "statutory_issuer", "preparer"}


def create_project(store: Store, actor: Actor, *, name, programme="",
                   parties=None) -> dict:
    if not name or not str(name).strip():
        raise validation("Project name is required.", missing_field="name")
    check_action(store, actor, "project_create", organisation_id=actor.acting_org_id)
    project_id = new_id("PRJ")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO projects(id,name,programme,created_by_org,created_by_person,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (project_id, str(name).strip(), programme or "", actor.acting_org_id,
             actor.person_id, now_iso()))
        for role in PARTY_ROLES:
            spec = (parties or {}).get(role) or {}
            conn.execute(
                "INSERT INTO project_parties(project_id,party_role,organisation_id,"
                "person_id,legal_name_snapshot,delegation_ref,source_ref,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (project_id, role, spec.get("organisation_id") or None,
                 spec.get("person_id") or None,
                 spec.get("legal_name_snapshot") or "", spec.get("delegation_ref") or "",
                 spec.get("source_ref") or "", now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="PROJECT_CREATED",
                           entity_type="project", entity_id=project_id,
                           payload={"name": str(name).strip()})
    return get_project(store, actor, project_id)


def get_project(store: Store, actor: Actor, project_id) -> dict:
    project = accessible_project_or_404(store, actor, project_id)
    project["parties"] = party_map(store, project_id)
    project["readiness"] = readiness(store, project_id)
    return project


def party_map(store: Store, project_id) -> list:
    rows = store.q("SELECT * FROM project_parties WHERE project_id=? ORDER BY party_role",
                   (project_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["resolved"] = bool(d["organisation_id"] or d["person_id"] or d["legal_name_snapshot"])
        d["delegation_recorded"] = bool(d["delegation_ref"])
        out.append(d)
    return out


def create_party_row(store: Store, project_id, party_role) -> None:
    """Create an empty party row for a role (PR-61: a role added after the project)."""
    if party_role not in PARTY_ROLES:
        raise validation("party_role is not recognised.", allowed=PARTY_ROLES)
    with store.tx() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO project_parties(project_id,party_role,organisation_id,"
            "person_id,legal_name_snapshot,delegation_ref,source_ref,updated_at) "
            "VALUES(?,?,NULL,NULL,'','','',?)", (project_id, party_role, now_iso()))


def set_party(store: Store, actor: Actor, project_id, party_role, spec) -> dict:
    """Commit point: grants are re-read here (PR-02).  Suspending a delegate
    after a preview therefore fails this write with no decision event."""
    project = accessible_project_or_404(store, actor, project_id)
    if party_role not in PARTY_ROLES:
        raise validation("party_role is not recognised.", allowed=PARTY_ROLES)
    if party_role == "notice_recipient":
        # PR-61: the addressee carries the basis on which notices may be served on them,
        # and is never copied from another role — enforced here so the generic write path
        # cannot be used to bypass the designation path.
        from . import parties as _parties
        _parties.validate_designation(spec)
    check_action(store, actor, "party_update", project_id=project_id)
    with store.tx() as conn:
        conn.execute(
            "UPDATE project_parties SET organisation_id=?, person_id=?,"
            " legal_name_snapshot=?, delegation_ref=?, source_ref=?, updated_at=?"
            " WHERE project_id=? AND party_role=?",
            (spec.get("organisation_id") or None, spec.get("person_id") or None,
             spec.get("legal_name_snapshot") or "", spec.get("delegation_ref") or "",
             spec.get("source_ref") or "", now_iso(), project_id, party_role))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="PARTY_UPDATED",
                           entity_type="project", entity_id=project_id,
                           payload={"party_role": party_role,
                                    "organisation_id": spec.get("organisation_id")})
    return get_project(store, actor, project_id)


def readiness(store: Store, project_id) -> dict:
    """PR-03 acceptance: surface any missing required delegation."""
    blockers = []
    for party in party_map(store, project_id):
        role = party["party_role"]
        if role in REQUIRED_PARTY_ROLES and not party["resolved"]:
            blockers.append({"code": "UNRESOLVED_ROLE", "party_role": role,
                             "message": f"Required party role '{role}' is unresolved.",
                             "responsible_owner": "Project administrator"})
        elif role in DELEGATION_ROLES and party["resolved"] and not party["delegation_recorded"]:
            blockers.append({"code": "MISSING_REQUIRED_DELEGATION", "party_role": role,
                             "message": f"Party role '{role}' has no delegation evidence on record.",
                             "responsible_owner": "Project administrator"})
    return {"ready": not blockers, "blockers": blockers}
