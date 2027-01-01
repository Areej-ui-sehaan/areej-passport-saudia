"""PR-01 Identity and PR-02 Access (PRD 02/03).

Invariants implemented here:
* a unique person ID; one person may hold memberships in several
  organisations, but every session names ONE explicit acting organisation;
* invitations are single-use, expiring and bound to the invited email -
  a forwarded link gives an unverified recipient no case data and cannot
  activate an account for someone else;
* sensitive roles require MFA-verified sessions;
* every grant is scoped to organisation / project / role / actions /
  validity window / issuer / delegation evidence, and is re-checked on
  every sensitive commit (so revoking a delegate after a preview makes
  the commit fail, without creating a decision event);
* revocation ends future actions and invalidates pending ceremonies but
  preserves historical authority evidence (audit rows are never deleted).
"""
from __future__ import annotations

import json
from datetime import timedelta

from .db import Store
from .errors import ApiError, concealed_not_found, validation, missing_basis
from .util import new_id, new_token, now_dt, now_iso, parse_instant, token_hash

# Roles from PRD 02 actor table plus administrators.
MEMBERSHIP_ROLES = {
    "org_admin", "project_admin", "contractor_preparer", "contractor_signatory",
    "utility_reviewer", "utility_decision_officer", "records_officer",
    "field_reporter", "laboratory_contributor", "ehs_lead", "auditor", "support",
}
# Strong MFA is required before these roles may act sensitively (PR-01).
SENSITIVE_ROLES = {
    "org_admin", "project_admin", "contractor_signatory",
    "utility_decision_officer", "records_officer",
}
# Base actions each membership role may perform inside its own organisation.
ROLE_ACTIONS = {
    "org_admin": {"invite", "grant_issue", "grant_revoke", "project_create",
                  "party_update", "profile_create", "profile_supersede",
                  "instrument_record", "finding_record", "assessment_run",
                  # PR-53 (§31): the register's signatures are the owners' own
                  # acts, so the pilot's sign-off action is a membership action.
                  "pilot_signoff",
                  # PR-63 (§03): counting a case as the agreed unit is a
                  # commercial act of the owning organisation, not a preparation.
                  "case_count", "search", "export_metadata",
                  # PR-64 (§03): sizing demand from a survey and a prospect list is
                  # the owning organisation's own commercial study.
                  "demand_study",
                  # PR-65 (§03): who gets the first call is the same commercial study.
                  "interview_record",
                  # PR-66 (§03): rebuilding the smallest sale's trail is the same study.
                  "smallest_sale",
                  # PR-67 (§03): writing an offer is the same commercial study.
                  "offer_record",
                  # PR-69 (§04): testing the gap against the tools a buyer already uses is
                  # the same study, aimed outward at the alternatives rather than the buyer.
                  "alternative_register",
                  # PR-71 (§04): the replay against the incumbent is the same study, run
                  # against one redacted case with the effort measured on both sides.
                  "gap_replay",
                  # PR-72 (§04): the claim itself, which points at that replay rather than
                  # restating the finding.
                  "gap_claim",
                  # PR-73 (§04): the briefing is the same study, put in front of a buyer.
                  "sales_surface",
                  # PR-2 (Iteration 4) case/evidence/transport actions.
                  "batch_create", "batch_save", "revision_seal",
                  "declaration_record", "lineage_split", "lineage_merge",
                  "custody_record", "custody_handoff", "custody_accept",
                  "evidence_record", "evidence_verify",
                  "transport_dispatch", "transport_receipt", "waste_record",
                  # PR-3 (Iteration 5) immutable-input actions.
                  "policy_administer", "policy_approve", "checks_run",
                  "exception_record", "submission_seal", "submission_dispatch",
                  "receipt_record", "review_assign", "review_question",
                  "review_resolve", "signing_challenge", "signing_complete",
                  "signing_refuse", "decision_record", "decision_verify",
                  "native_evidence_record", "native_evidence_verify",
                  # PR-4 (Iteration 6) holds/status/actuals/challenge actions.
                  "hold_report", "hold_programme", "hold_confirm", "hold_broaden",
                  "hold_release", "escalation_record", "execution_report",
                  "closeout_run", "closeout_exception", "followup_admin",
                  "followup_assign", "followup_report", "dispute_open",
                  "dispute_review",
                  # PR-24..PR-28 evidence access and disclosure.
                  "export_build", "export_verify", "retention_admin",
                  "disclosure_review", "exit_deliver", "verifier_admin",
                  # PR-38: signing keys rotate explicitly, never by re-issue.
                  "key_rotate",
                  # PR-29 availability measurement (PRD 11).
                  "availability_admin",
                  # PR-30 recovery: receipts, reconciliation and reopening.
                  "recovery_admin",
                  # PR-32 operations: dependency interruption, the roster and
                  # the tested fallback instructions.
                  "operations_admin",
                  # PR-39 incident clocks, log retention and DPDP state;
                  # PR-40 field comprehension and participation reporting.
                  "incident_manage", "data_protection_admin", "field_admin"},
    "project_admin": {"incident_manage", "field_admin",
                      "project_create", "party_update", "profile_create",
                      "case_count", "demand_study", "interview_record", "smallest_sale",
                      "offer_record",
                      "profile_supersede", "instrument_record", "search",
                      "export_metadata", "batch_create", "batch_save",
                      "revision_seal", "declaration_record", "lineage_split",
                      "custody_record", "evidence_record", "transport_dispatch",
                      "checks_run", "submission_seal", "review_question",
                      "hold_report", "hold_programme", "hold_confirm", "hold_broaden",
                      "escalation_record", "execution_report", "closeout_run",
                      "followup_assign", "followup_report", "dispute_open",
                      "export_build", "export_verify"},
    "contractor_preparer": {"project_create", "party_update", "search",
                            "batch_create", "batch_save", "declaration_record",
                            "lineage_split", "lineage_merge", "custody_record",
                            "custody_handoff", "evidence_record",
                            "transport_dispatch", "waste_record",
                            "checks_run", "submission_seal", "submission_dispatch", "review_resolve",
                            "native_evidence_record", "decision_record",
                            "hold_report", "escalation_record", "execution_report",
                            "followup_report", "dispute_open"},
    "contractor_signatory": {"search", "batch_save", "signing_challenge",
                             "signing_complete", "signing_refuse",
                             "pilot_signoff", "submission_seal", "decision_record",
                             "hold_report", "execution_report", "dispute_open",
                             "export_build", "export_verify"},
    "utility_reviewer": {"search", "assessment_run", "custody_accept",
                         "evidence_verify", "transport_receipt",
                         "checks_run", "review_assign", "review_question",
                         "decision_record", "signing_challenge",
                         "signing_complete", "signing_refuse",
                         "receipt_record", "policy_approve",
                         "restricted_disclosure_access",
                         "hold_report", "hold_confirm", "escalation_record",
                         "execution_report", "closeout_run", "followup_admin",
                         "followup_assign", "followup_report", "dispute_open",
                         "dispute_review"},
    "utility_decision_officer": {"finding_record", "finding_verify",
                                 "assessment_run", "pilot_signoff", "case_count",
                                 "search",
                                 "custody_accept", "evidence_verify",
                                 "transport_receipt",
                                 "checks_run", "exception_record",
                                 "review_assign", "review_question",
                                 "decision_record", "decision_verify",
                                 "signing_challenge", "signing_complete",
                                 "signing_refuse", "receipt_record",
                                 "policy_approve",
                                 "native_evidence_record",
                                 "native_evidence_verify",
                                 "restricted_disclosure_access",
                                 "hold_report", "hold_programme", "hold_confirm",
                                 "hold_broaden", "hold_release",
                                 "escalation_record", "execution_report",
                                 "closeout_run", "closeout_exception",
                                 "followup_admin", "followup_assign",
                                 "followup_report", "dispute_open", "dispute_review",
                                 "export_build", "export_verify",
                                 "retention_admin", "disclosure_review",
                                 "exit_deliver", "verifier_admin",
                                 "availability_admin", "recovery_admin",
                                 "operations_admin", "key_rotate"},
    "records_officer": {"incident_manage", "data_protection_admin",
                        "finding_verify", "pilot_signoff",
                        "field_admin",
                        "export_metadata", "search", "evidence_record",
                        "evidence_verify", "checks_run", "decision_verify", "policy_approve",
                        "restricted_disclosure_access",
                        "native_evidence_record", "native_evidence_verify",
                        "hold_report", "hold_confirm", "hold_release",
                        "escalation_record", "execution_report", "closeout_run",
                        "followup_admin", "followup_assign", "followup_report",
                        "dispute_open", "dispute_review",
                        "export_build", "export_verify", "retention_admin",
                        "disclosure_review", "exit_deliver", "verifier_admin",
                        "availability_admin", "recovery_admin",
                        "operations_admin", "key_rotate"},
    "ehs_lead": {"incident_manage",
                 "party_update", "search", "batch_save", "custody_record",
                 "checks_run", "review_question", "review_resolve",
                 "hold_report", "hold_programme", "escalation_record",
                 "execution_report", "followup_report", "dispute_open"},
    "field_reporter": {"search", "custody_record", "custody_handoff",
                       "transport_dispatch", "hold_report", "escalation_record",
                       "execution_report"},
    "laboratory_contributor": {"evidence_record", "custody_handoff",
                               "custody_accept", "native_evidence_record"},
    "auditor": {"search", "export_metadata", "export_verify"},
    "support": set(),
}
SENSITIVE_ACTIONS = {"invite", "grant_issue", "grant_revoke", "finding_record",
                     "profile_supersede",
                     # PR-3: independent policy approval, sealing, signing and
                     # decision verification always require MFA (PR-15).
                     "policy_approve", "submission_seal", "signing_challenge",
                     "signing_complete", "signing_refuse", "decision_verify",
                     "native_evidence_verify",
                     "hold_release", "hold_confirm", "closeout_exception",
                     # PR-63 (§03): the count is what a client is charged for, so
                     # naming the unit needs a verified session.
                     "case_count",
                     # PR-24..PR-28: exports, disclosure decisions,
                     # retention administration and exit delivery carry
                     # personal data and residual obligations.
                     "export_build", "retention_admin", "disclosure_review",
                     "exit_deliver", "verifier_admin", "key_rotate",
                     # PR-29: a measurement window is an assurance claim, so
                     # opening, sampling, defects and closure all need MFA.
                     "availability_admin",
                     # PR-30: receipts, reconciliation and reopening reliance.
                     "recovery_admin",
                     # PR-32: interrupting a dependency and reopening reliance
                     # are assurance acts, so they always need MFA.
                     "operations_admin",
                     # PR-53 (§31): a local decision lifts a default, so the
                     # signature behind it is an assurance act of its own.
                     "pilot_signoff"}

# PR-30: while a restored copy has not been reconciled (or reopened), nothing
# that would create, decide, transfer, disclose or dispose may proceed.  Reads
# and the recovery actions themselves stay reachable — otherwise the copy could
# be neither inspected nor reconciled.
RECOVERY_GATE_EXEMPT = {"recovery_admin", "search", "export_metadata",
                        "export_verify", "restricted_disclosure_access",
                        "operations_admin"}

# PR-32: while a reliance-bearing dependency check is unavailable nothing that
# creates new reliance may proceed.  The operations actions, reads, exports and
# recovery stay reachable: a blocked copy has to be inspectable and repairable.
OPERATIONS_GATE_EXEMPT = {"operations_admin", "recovery_admin", "search",
                          "export_metadata", "export_verify",
                          "restricted_disclosure_access",
                          # PR-39: an incident is raised, notified and closed
                          # exactly when something else is unavailable, so the
                          # incident actions must stay reachable while they are.
                          "incident_manage"}

SESSION_HOURS = 12


class Actor:
    """Authenticated context: person + explicit acting organisation."""

    def __init__(self, person_id, display_name, email, acting_org_id,
                 roles, mfa_verified, session_id):
        self.person_id = person_id
        self.display_name = display_name
        self.email = email
        self.acting_org_id = acting_org_id
        self.roles = roles  # roles held in the acting organisation
        self.mfa_verified = mfa_verified
        self.session_id = session_id

    def __repr__(self):
        return f"<Actor {self.person_id}@{self.acting_org_id} roles={self.roles}>"


def _memberships(conn, person_id, org_id=None):
    sql = "SELECT * FROM memberships WHERE person_id=? AND status='active'"
    params = [person_id]
    if org_id:
        sql += " AND organisation_id=?"
        params.append(org_id)
    return conn.execute(sql, params).fetchall()


def require_active_membership(store: Store, person_id, org_id):
    rows = store.q("SELECT * FROM memberships WHERE person_id=? AND"
                   " organisation_id=? AND status='active'", (person_id, org_id))
    if not rows:
        raise ApiError(403, "NOT_A_MEMBER",
                       "The acting organisation is not an active membership.",
                       next_actions=["USE_VERIFIED_ACTING_ORGANISATION"])
    return rows


def create_organisation(store: Store, *, legal_name, display_name, org_type,
                        created_by_person_id=None) -> dict:
    if not legal_name or not str(legal_name).strip():
        raise missing_basis("legal_name")
    if org_type not in {"contractor", "utility", "developer", "statutory_issuer",
                        "receiver", "laboratory", "transporter", "other"}:
        raise validation("org_type is not recognised.",
                         allowed=["contractor", "utility", "developer",
                                  "statutory_issuer", "receiver", "laboratory",
                                  "transporter", "other"])
    org_id = new_id("ORG")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO organisations(id,legal_name,display_name,org_type,created_at)"
            " VALUES(?,?,?,?,?)",
            (org_id, legal_name.strip(), (display_name or legal_name).strip(),
             org_type, now_iso()))
        store.append_event(
            conn, organisation_id=org_id, project_id=None,
            actor_person_id=created_by_person_id, action="ORG_REGISTERED",
            entity_type="organisation", entity_id=org_id,
            payload={"legal_name": legal_name.strip(), "org_type": org_type})
    return get_organisation(store, org_id)


def get_organisation(store: Store, org_id):
    row = store.q1("SELECT * FROM organisations WHERE id=?", (org_id,))
    return dict(row) if row else None


def verify_organisation(store: Store, actor: Actor, org_id) -> dict:
    """PR-01: the responsible administrator of the organisation verifies it.
    Only an org_admin of that same organisation may verify it; a platform
    support identity never can (PRD 22, privileged support)."""
    org = get_organisation(store, org_id)
    if not org:
        raise concealed_not_found()
    if actor.acting_org_id != org_id or "org_admin" not in actor.roles:
        raise ApiError(403, "OUT_OF_SCOPE",
                       "Only the organisation administrator may verify this organisation.",
                       next_actions=["ASK_ORG_ADMINISTRATOR"])
    _require_mfa(actor)
    with store.tx() as conn:
        conn.execute("UPDATE organisations SET status='verified', verified_by=?,"
                     " verified_at=? WHERE id=?",
                     (actor.person_id, now_iso(), org_id))
        store.append_event(conn, organisation_id=org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="ORG_VERIFIED", entity_type="organisation",
                           entity_id=org_id, payload={})
    return get_organisation(store, org_id)


def _require_mfa(actor: Actor):
    if actor.roles & SENSITIVE_ROLES and not actor.mfa_verified:
        raise ApiError(403, "MFA_REQUIRED",
                       "This role requires strong multifactor authentication.",
                       next_actions=["REAUTHENTICATE_WITH_MFA"])


def create_invitation(store: Store, actor: Actor, *, email, role,
                      expires_hours=72) -> dict:
    """Invite is org-scoped: an administrator invites into the acting org only."""
    if role not in MEMBERSHIP_ROLES:
        raise validation("role is not recognised.", allowed=sorted(MEMBERSHIP_ROLES))
    if not email or "@" not in str(email):
        raise missing_basis("email")
    if actor.acting_org_id is None:
        raise ApiError(403, "OUT_OF_SCOPE", "No acting organisation in session.")
    if "org_admin" not in actor.roles and "invite" not in _role_actions(actor):
        raise ApiError(403, "OUT_OF_SCOPE",
                       "Only an organisation administrator may invite members.",
                       next_actions=["ASK_ORG_ADMINISTRATOR"])
    _require_mfa(actor)
    try:
        hours = int(expires_hours)
    except Exception:
        raise validation("expires_hours must be an integer.")
    if not (1 <= hours <= 24 * 30):
        raise validation("expires_hours must be between 1 and 720.")
    token = new_token()
    invite_id = new_id("INV")
    expires_at = now_dt() + timedelta(hours=hours)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO invitations(id,token_hash,organisation_id,email,role,"
            "invited_by,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (invite_id, token_hash(token), actor.acting_org_id,
             str(email).strip().lower(), role, actor.person_id,
             expires_at.isoformat().replace("+00:00", "Z"), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="INVITE_CREATED",
                           entity_type="invitation", entity_id=invite_id,
                           payload={"email": str(email).strip().lower(), "role": role})
    # The raw token is returned once here (the e-mail delivery channel);
    # only its hash is stored.  It is never echoed by later reads.
    return {"invitation_id": invite_id, "token": token,
            "invite_path": f"/invite/{token}",
            "email": str(email).strip().lower(), "role": role,
            "organisation_id": actor.acting_org_id,
            "expires_at": expires_at.isoformat().replace("+00:00", "Z")}


def invitation_status(store: Store, token: str) -> dict:
    """Status probe for a landing page.  Reveals NO organisation case data,
    role roster or membership detail to whoever holds/forwards the link."""
    row = store.q1("SELECT * FROM invitations WHERE token_hash=?", (token_hash(token or ""),))
    if not row:
        return {"status": "unknown"}
    if row["revoked_at"]:
        status = "revoked"
    elif row["accepted_at"]:
        status = "accepted"
    elif parse_instant(row["expires_at"], "expires_at") <= now_dt():
        status = "expired"
    else:
        status = "pending"
    return {"status": status, "expires_at": row["expires_at"]}


def accept_invitation(store: Store, *, token, email, display_name,
                      mfa_verified=False) -> dict:
    """The intended recipient - and only that email - activates the invite.

    A forwarded link presented with a different email fails with no session
    and no case data, and does not consume the invitation (PR-01 test)."""
    row = store.q1("SELECT * FROM invitations WHERE token_hash=?", (token_hash(token or ""),))
    if not row or row["revoked_at"]:
        raise ApiError(403, "INVITE_INVALID", "This invitation is not valid.",
                       next_actions=["REQUEST_NEW_INVITATION"])
    if row["accepted_at"]:
        raise ApiError(403, "INVITE_INVALID", "This invitation was already used.",
                       next_actions=["REQUEST_NEW_INVITATION"])
    if parse_instant(row["expires_at"], "expires_at") <= now_dt():
        raise ApiError(422, "INVITE_EXPIRED", "This invitation has expired.",
                       next_actions=["REQUEST_NEW_INVITATION"])
    if (email or "").strip().lower() != row["email"]:
        raise ApiError(403, "INVITE_RECIPIENT_MISMATCH",
                       "This invitation was issued to a different recipient.",
                       next_actions=["OPEN_YOUR_OWN_INVITATION"])
    if not display_name or not str(display_name).strip():
        raise missing_basis("display_name")
    person = store.q1("SELECT * FROM persons WHERE email=?", (row["email"],))
    with store.tx() as conn:
        if not person:
            person_id = new_id("PER")
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                " VALUES(?,?,?, ?,?)",
                (person_id, row["email"], str(display_name).strip(),
                 1 if mfa_verified else 0, now_iso()))
        else:
            person_id = person["id"]
        membership_id = new_id("MEM")
        conn.execute(
            "INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
            " VALUES(?,?,?,?,?)",
            (membership_id, person_id, row["organisation_id"], row["role"], now_iso()))
        conn.execute("UPDATE invitations SET accepted_at=?, accepted_person_id=?"
                     " WHERE id=?", (now_iso(), person_id, row["id"]))
        store.append_event(conn, organisation_id=row["organisation_id"], project_id=None,
                           actor_person_id=person_id, action="INVITE_ACCEPTED",
                           entity_type="invitation", entity_id=row["id"],
                           payload={"role": row["role"]})
    session = create_session(store, person_id=person_id,
                             acting_org_id=row["organisation_id"],
                             mfa_verified=bool(mfa_verified))
    return {"person_id": person_id, "session_token": session["token"],
            "acting_organisation_id": row["organisation_id"], "role": row["role"]}


def revoke_invitation(store: Store, actor: Actor, invitation_id) -> dict:
    row = store.q1("SELECT * FROM invitations WHERE id=?", (invitation_id,))
    if not row or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    with store.tx() as conn:
        conn.execute("UPDATE invitations SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
                     (now_iso(), invitation_id))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id, action="INVITE_REVOKED",
                           entity_type="invitation", entity_id=invitation_id, payload={})
    return {"invitation_id": invitation_id, "revoked": True}


def create_session(store: Store, *, person_id, acting_org_id, mfa_verified) -> dict:
    person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    if not person or person["status"] != "active":
        raise ApiError(401, "SESSION_INVALID", "The identity is not active.",
                       next_actions=["REAUTHENTICATE"])
    require_active_membership(store, person_id, acting_org_id)
    token = new_token()
    session_id = new_id("SES")
    expires = now_dt() + timedelta(hours=SESSION_HOURS)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO sessions(id,token_hash,person_id,acting_organisation_id,"
            "mfa_verified,expires_at,created_at) VALUES(?,?,?,?,?,?,?)",
            (session_id, token_hash(token), person_id, acting_org_id,
             1 if mfa_verified else 0,
             expires.isoformat().replace("+00:00", "Z"), now_iso()))
    return {"token": token, "session_id": session_id,
            "expires_at": expires.isoformat().replace("+00:00", "Z")}


def actor_from_token(store: Store, token: str | None) -> Actor:
    if not token:
        raise ApiError(401, "SESSION_EXPIRED", "Authentication is required.",
                       next_actions=["REAUTHENTICATE"])
    row = store.q1("SELECT * FROM sessions WHERE token_hash=?", (token_hash(token),))
    if not row or row["revoked_at"] or parse_instant(row["expires_at"], "expires_at") <= now_dt():
        raise ApiError(401, "SESSION_EXPIRED", "Session expired or was revoked.",
                       next_actions=["REAUTHENTICATE"])
    # Re-resolve authority on every sensitive request (PRD 02): membership
    # revocation mid-session takes effect immediately.
    memberships = _memberships(store.conn, row["person_id"], row["acting_organisation_id"])
    if not memberships:
        raise ApiError(403, "MEMBERSHIP_REVOKED",
                       "Your membership in the acting organisation is no longer active.",
                       next_actions=["CONTACT_ORG_ADMINISTRATOR"])
    person = store.q1("SELECT * FROM persons WHERE id=?", (row["person_id"],))
    return Actor(person_id=row["person_id"], display_name=person["display_name"],
                 email=person["email"], acting_org_id=row["acting_organisation_id"],
                 roles={m["role"] for m in memberships},
                 mfa_verified=bool(row["mfa_verified"]), session_id=row["id"])


def revoke_membership(store: Store, actor: Actor, *, person_id, organisation_id) -> dict:
    """Revoking a delegate ends future actions and pending ceremonies.
    Historical audit evidence is preserved (PRD 02)."""
    if organisation_id != actor.acting_org_id or "org_admin" not in actor.roles:
        raise ApiError(403, "OUT_OF_SCOPE",
                       "Only the organisation administrator may revoke memberships.")
    _require_mfa(actor)
    with store.tx() as conn:
        conn.execute("UPDATE memberships SET status='revoked', revoked_at=?"
                     " WHERE person_id=? AND organisation_id=? AND status='active'",
                     (now_iso(), person_id, organisation_id))
        conn.execute("UPDATE sessions SET revoked_at=? WHERE person_id=?"
                     " AND acting_organisation_id=? AND revoked_at IS NULL",
                     (now_iso(), person_id, organisation_id))
        store.append_event(conn, organisation_id=organisation_id, project_id=None,
                           actor_person_id=actor.person_id, action="MEMBERSHIP_REVOKED",
                           entity_type="membership", entity_id=person_id,
                           payload={"revoked_person_id": person_id})
    return {"person_id": person_id, "revoked": True}


# ---------------------------------------------------------------- grants --
def _role_actions(actor: Actor) -> set:
    out = set()
    for r in actor.roles:
        out |= ROLE_ACTIONS.get(r, set())
    return out


def active_grant(store: Store, *, person_id, organisation_id, project_id=None,
                 action=None, at=None) -> dict | None:
    """Resolve a scoped grant at commit time (PR-02).  Window, revocation
    and action scope are all re-checked on every call."""
    at_dt = at or now_dt()
    rows = store.q("SELECT * FROM grants WHERE person_id=? AND organisation_id=?"
                   " AND revoked_at IS NULL", (person_id, organisation_id))
    for r in rows:
        if project_id is not None and r["project_id"] not in (None, project_id):
            continue
        if parse_instant(r["starts_at"], "starts_at") > at_dt:
            continue
        if parse_instant(r["expires_at"], "expires_at") <= at_dt:
            continue
        actions = set(json.loads(r["actions_json"] or "[]"))
        if action is not None and action not in actions and "*" not in actions:
            continue
        return dict(r)
    return None


def issue_grant(store: Store, actor: Actor, *, organisation_id, person_id, role,
                actions, starts_at, expires_at, delegation_ref, project_id=None) -> dict:
    """Scope every grant to org, project, role, actions, window, issuer and
    delegation evidence (PR-02).  Missing delegation evidence is refused."""
    if not delegation_ref or not str(delegation_ref).strip():
        raise missing_basis("delegation_ref", owner="Organisation administrator")
    if organisation_id != actor.acting_org_id or "grant_issue" not in _role_actions(actor):
        raise ApiError(403, "OUT_OF_SCOPE",
                       "Grants may only be issued for the acting organisation by its administrator.")
    _require_mfa(actor)
    require_active_membership(store, person_id, organisation_id)
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(expires_at, "expires_at")
    if end <= start:
        raise validation("expires_at must follow starts_at.")
    grant_id = new_id("GRT")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO grants(id,organisation_id,person_id,project_id,role,"
            "actions_json,starts_at,expires_at,issuer_person_id,delegation_ref,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (grant_id, organisation_id, person_id, project_id, role,
             json.dumps(sorted(set(actions or []))),
             start.isoformat().replace("+00:00", "Z"),
             end.isoformat().replace("+00:00", "Z"),
             actor.person_id, str(delegation_ref).strip(), now_iso()))
        store.append_event(conn, organisation_id=organisation_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="GRANT_ISSUED",
                           entity_type="grant", entity_id=grant_id,
                           payload={"person_id": person_id, "role": role,
                                    "actions": sorted(set(actions or [])),
                                    "delegation_ref": str(delegation_ref).strip()})
    return get_grant(store, grant_id)


def get_grant(store: Store, grant_id):
    row = store.q1("SELECT * FROM grants WHERE id=?", (grant_id,))
    if not row:
        return None
    out = dict(row)
    out["actions"] = json.loads(out.pop("actions_json") or "[]")
    out["revoked"] = bool(out.pop("revoked_at"))
    return out


def revoke_grant(store: Store, actor: Actor, grant_id) -> dict:
    grant = get_grant(store, grant_id)
    if not grant or grant["organisation_id"] != actor.acting_org_id \
            or "grant_revoke" not in _role_actions(actor):
        raise concealed_not_found()
    _require_mfa(actor)
    with store.tx() as conn:
        conn.execute("UPDATE grants SET revoked_at=? WHERE id=? AND revoked_at IS NULL",
                     (now_iso(), grant_id))
        store.append_event(conn, organisation_id=grant["organisation_id"],
                           project_id=grant["project_id"],
                           actor_person_id=actor.person_id, action="GRANT_REVOKED",
                           entity_type="grant", entity_id=grant_id,
                           payload={"person_id": grant["person_id"]})
    return {"grant_id": grant_id, "revoked": True}


def check_action(store: Store, actor: Actor, action: str, *,
                 organisation_id=None, project_id=None) -> None:
    """Authorisation recheck used at commit points.  Raises ApiError.

    Own-organisation actions come from the membership role; actions on a
    project owned by another organisation additionally require a live
    scoped grant naming this project and action (PR-02)."""
    org_id = organisation_id or actor.acting_org_id
    if action in SENSITIVE_ACTIONS or (actor.roles & SENSITIVE_ROLES):
        _require_mfa(actor)
    if action not in RECOVERY_GATE_EXEMPT:
        # PRD 11 / PR-30: "Block current reliance until reconciled."  A copy
        # that has been restored but not reconciled with the independent
        # receipts may not act on new reliance.
        from . import recovery as _recovery
        blocked, reasons = _recovery.reliance_gate(store)
        if blocked:
            raise ApiError(
                423, "RELIANCE_BLOCKED",
                "Reliance on this copy is blocked until recovery is "
                "reconciled and reopened.",
                next_actions=["COMPLETE_RECOVERY_RECONCILIATION"],
                blocking_reasons=reasons)
    if action not in OPERATIONS_GATE_EXEMPT:
        # PRD §11 / PR-32: an unavailable dependency check blocks new reliance
        # and names the check, rather than answering from a copy that cannot be
        # trusted.  Dispatch is not acknowledgement: only a closed incident
        # (with every required alert acknowledged) reopens this gate.
        from . import operations as _operations
        blocked = _operations.reliance_block(store)
        if blocked["blocked"]:
            raise ApiError(
                503, "DEPENDENCY_UNAVAILABLE",
                blocked["message"],
                next_actions=blocked["next_actions"],
                checks=blocked["checks"],
                blocked_by=blocked["blocked_by"],
                incident_ids=blocked["incident_ids"])
    if org_id == actor.acting_org_id and action in _role_actions(actor):
        if project_id is None:
            return
        # Cross-org project access needs a grant below; own-org project
        # access is covered by membership unless a grant exists that has
        # been revoked/expired for this person.
        proj = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
        if proj and proj["created_by_org"] == actor.acting_org_id:
            return
    if project_id is not None:
        grant = active_grant(store, person_id=actor.person_id,
                             organisation_id=actor.acting_org_id,
                             project_id=project_id, action=action)
        if grant:
            return
    if org_id == actor.acting_org_id and action in _role_actions(actor):
        return
    raise ApiError(403, "OUT_OF_SCOPE",
                   "The acting organisation, role or grant does not permit this action.",
                   next_actions=["ASK_DELEGATION_OWNER"])


def can_access_project(store: Store, actor: Actor, project) -> bool:
    """Read visibility: creator organisation, or a live project grant.
    Anything else is concealed as not-found by callers (PRD 17)."""
    if project["created_by_org"] == actor.acting_org_id:
        return True
    return active_grant(store, person_id=actor.person_id,
                        organisation_id=actor.acting_org_id,
                        project_id=project["id"], action="search") is not None


def visible_projects(store: Store, actor: Actor):
    rows = store.q("SELECT * FROM projects ORDER BY created_at, id")
    return [dict(r) for r in rows if can_access_project(store, actor, r)]


def accessible_project_or_404(store: Store, actor: Actor, project_id) -> dict:
    row = store.q1("SELECT * FROM projects WHERE id=?", (project_id,))
    if not row or not can_access_project(store, actor, row):
        raise concealed_not_found()
    return dict(row)


def resolve_party_refs(store: Store, person_id=None, org_id=None, *,
                       person_field="issuer_person_id",
                       org_field="issuer_org_id"):
    """Named parties must resolve (ADR 21/23/24): an existing
    organisation, an active person, and active membership when both are
    supplied.  Free-text refs remain the unstructured path."""
    if org_id and store.q1("SELECT id FROM organisations WHERE id=?",
                           (org_id,)) is None:
        raise validation(f"{org_field} does not resolve to an organisation.",
                         code="ORG_UNKNOWN", **{org_field: org_id})
    if person_id:
        person = store.q1("SELECT status FROM persons WHERE id=?", (person_id,))
        if not person or person["status"] != "active":
            raise validation(f"{person_field} does not resolve to an "
                             "active person.", code="PERSON_UNRESOLVED",
                             **{person_field: person_id})
        if org_id and store.q1(
                "SELECT id FROM memberships WHERE person_id=? "
                "AND organisation_id=? AND status='active'",
                (person_id, org_id)) is None:
            raise validation(f"{person_field} is not an active member of "
                             f"{org_field}.", code="PERSON_ORG_MISMATCH",
                             **{person_field: person_id, org_field: org_id})
