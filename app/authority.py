"""PR-04 Site/authority profile, PR-33 Instrument scope, PR-34 Route
obligations (PRD 03, 06, 32).

Safety posture (non-negotiable in the copy and the codes):
* a profile version is immutable - changing the receiving point creates
  a new version, preserves the old one and CLEARS eligibility to
  ``pending_review`` (PR-04);
* a blank expiry never passes, and a generic continuing-validity rule
  never substitutes for a documented scope determination (A14, PR-33);
* membership, a connection record and a domestic-STP document do not
  prove industrial-stream acceptance - the result stays REVIEW_REQUIRED
  with the exact missing dimension named (A15, PR-34);
* a verified no-discharge prohibition outranks every positive reply and
  the overall result is HELD, with all reasons preserved;
* even REQUIREMENTS_RECORDED is an assessment of recorded evidence only.
  It is not a discharge permission, consent, or filing.
"""
from __future__ import annotations

import json
from datetime import datetime

from .auth import Actor, accessible_project_or_404, check_action
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_dt, now_iso, parse_date, parse_instant

ROUTES = {"INDUSTRIAL_NETWORK", "MUNICIPAL_SEWER", "INTERNAL_ETP",
          "PERMITTED_REUSE", "OFF_SITE", "RETAINED", "CANCELLED", "UNRESOLVED"}
INSTRUMENT_TYPES = {"EC", "CTE", "CTO", "EXEMPTION", "NETWORK_AGREEMENT",
                    "DRAINAGE_PERMISSION", "NETWORK_POINT_VERIFICATION",
                    "DESTINATION_ACCEPTANCE", "CETP_MEMBERSHIP", "CONNECTION",
                    "DOMESTIC_STP_ORDER", "PROHIBITION", "OTHER"}
EVIDENCE_KINDS = {"membership", "connection", "domestic_stp", "payment_receipt",
                  "generic_continuing_validity_rule", "standing_basis",
                  "event_decision", "prohibition", "gate_pass", "other"}
DIMENSION_BY_INSTRUMENT = {
    "EC": "site", "CTE": "site", "CTO": "site", "EXEMPTION": "site",
    "NETWORK_AGREEMENT": "network", "DRAINAGE_PERMISSION": "network",
    "NETWORK_POINT_VERIFICATION": "network",
    "DESTINATION_ACCEPTANCE": "destination",
}
EVALUATOR_VERSION = "pr33-scope-evaluator-2"
TRANSITION_STATES = {"none", "renewal_pending", "appeal_pending", "unresolved"}
BASIS_KINDS = {"source_text", "documented_determination", "issuer_clarification",
               "statutory_rule"}
SCOPE_DIMENSIONS = ("jurisdiction", "holder", "parcel", "phase", "building",
                    "process", "point", "stream")
OBLIGATIONS = ("site", "network", "destination")
SUPPORT_MODES = ("RECORDED_BASIS", "VERIFIED_INAPPLICABLE", "STANDING_BASIS",
                 "EVENT_SPECIFIC_DECISION", "EXEMPTION")
EVENT_OUTCOMES = ("accepted", "refused")
DEFAULT_JURISDICTION = "IN-MH (fictional)"


# ------------------------------------------------------------------ utils --
def _profile_or_404(store: Store, actor: Actor, profile_id) -> dict:
    row = store.q1("SELECT * FROM authority_profiles WHERE id=?", (profile_id,))
    if not row:
        raise concealed_not_found()
    accessible_project_or_404(store, actor, row["project_id"])
    return dict(row)


def current_version(store: Store, profile_id) -> dict | None:
    row = store.q1("SELECT * FROM authority_profile_versions WHERE profile_id=?"
                   " ORDER BY version_no DESC LIMIT 1", (profile_id,))
    return dict(row) if row else None


def list_versions(store: Store, actor: Actor, profile_id):
    _profile_or_404(store, actor, profile_id)
    rows = store.q("SELECT * FROM authority_profile_versions WHERE profile_id=?"
                   " ORDER BY version_no", (profile_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["eligibility"] = eligibility_for(store, d["id"])
        out.append(d)
    return out


def eligibility_for(store: Store, version_id) -> str:
    """Derived, never stored on the sealed version: the latest assessment
    on THIS version decides; a fresh version has no assessment and is
    therefore pending_review (PR-04: old eligibility never carries)."""
    row = store.q1("SELECT status FROM route_assessments WHERE profile_version_id=?"
                   " ORDER BY created_at DESC, rowid DESC LIMIT 1", (version_id,))
    if not row:
        return "pending_review"
    return {"REQUIREMENTS_RECORDED": "recorded_on_evidence",
            "REVIEW_REQUIRED": "pending_review",
            "HELD": "held"}[row["status"]]


# --------------------------------------------------------------- profiles --
def create_profile(store: Store, actor: Actor, *, project_id, programme, facility_id,
                   parcel_ref="", phase, receiving_point, route,
                   building_ref="", process_ref="",
                   timezone_name="Asia/Kolkata", instrument_ref="",
                   effective_from=None, effective_to=None, official_channel="",
                   suspension_scope="", assets=None, change_reason="Initial profile",
                   jurisdiction=DEFAULT_JURISDICTION) -> dict:
    accessible_project_or_404(store, actor, project_id)
    check_action(store, actor, "profile_create", project_id=project_id)
    for field, val in [("programme", programme), ("facility_id", facility_id),
                       ("phase", phase), ("receiving_point", receiving_point)]:
        if not val or not str(val).strip():
            raise missing_basis(field)
    if route not in ROUTES:
        raise validation("route is not recognised.", allowed=sorted(ROUTES))
    eff_from = parse_instant(effective_from, "effective_from") if effective_from else None
    eff_to = parse_instant(effective_to, "effective_to") if effective_to else None
    if eff_from and eff_to and eff_to <= eff_from:
        raise validation("effective_to must follow effective_from.")
    profile_id = new_id("SITE")
    version_id = new_id("SV")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO authority_profiles(id,project_id,programme,facility_id,"
            "parcel_ref,phase,building_ref,process_ref,created_by_org,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (profile_id, project_id, str(programme).strip(), str(facility_id).strip(),
             parcel_ref or "", str(phase).strip(), str(building_ref or "").strip(),
             str(process_ref or "").strip(), actor.acting_org_id, now_iso()))
        _insert_version(conn, store, actor, profile_id, 1, receiving_point, route,
                        timezone_name, instrument_ref, eff_from, eff_to,
                        official_channel, suspension_scope,
                        change_reason or "Initial profile", version_id,
                        jurisdiction)
        _insert_assets(conn, profile_id, facility_id, assets or [])
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="PROFILE_CREATED",
                           entity_type="authority_profile", entity_id=profile_id,
                           payload={"programme": str(programme).strip(),
                                    "receiving_point": receiving_point,
                                    "building_ref": str(building_ref or "").strip(),
                                    "process_ref": str(process_ref or "").strip()})
    return get_profile(store, actor, profile_id)


def _fmt(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def _insert_version(conn, store, actor, profile_id, version_no, receiving_point, route,
                    timezone_name, instrument_ref, eff_from, eff_to, official_channel,
                    suspension_scope, change_reason, version_id, jurisdiction=""):
    conn.execute(
        "INSERT INTO authority_profile_versions(id,profile_id,version_no,receiving_point,"
        "route,timezone,instrument_ref,effective_from,effective_to,official_channel,"
        "suspension_scope,change_reason,created_by_person,created_at,jurisdiction)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (version_id, profile_id, version_no, str(receiving_point), route,
         timezone_name or "Asia/Kolkata", instrument_ref or "", _fmt(eff_from),
         _fmt(eff_to), official_channel or "", suspension_scope or "",
         change_reason, actor.person_id, now_iso(),
         jurisdiction if jurisdiction is not None else DEFAULT_JURISDICTION))


def _insert_assets(conn, profile_id, facility_id, assets):
    for a in assets:
        if not a.get("external_id") or not a.get("asset_type"):
            raise missing_basis("assets[].external_id/asset_type")
        conn.execute(
            "INSERT OR IGNORE INTO profile_assets(profile_id,facility_id,external_id,"
            "asset_type,alias) VALUES(?,?,?,?,?)",
            (profile_id, facility_id, str(a["external_id"]), str(a["asset_type"]),
             a.get("alias") or ""))


def supersede_profile(store: Store, actor: Actor, profile_id, *, receiving_point=None,
                      route=None, timezone_name=None, instrument_ref=None,
                      effective_from=None, effective_to=None, official_channel=None,
                      suspension_scope=None, change_reason, assets=None,
                      jurisdiction=None) -> dict:
    """PR-04: a change preserves the old version and clears eligibility.
    There is deliberately no update path for a sealed version."""
    profile = _profile_or_404(store, actor, profile_id)
    check_action(store, actor, "profile_supersede", project_id=profile["project_id"])
    if not change_reason or not str(change_reason).strip():
        raise missing_basis("change_reason")
    cur = current_version(store, profile_id)
    if not cur:
        raise concealed_not_found()
    version_id = new_id("SV")
    eff_from = parse_instant(effective_from, "effective_from") if effective_from else \
        (parse_instant(cur["effective_from"], "effective_from") if cur["effective_from"] else None)
    eff_to = parse_instant(effective_to, "effective_to") if effective_to else \
        (parse_instant(cur["effective_to"], "effective_to") if cur["effective_to"] else None)
    if eff_from and eff_to and eff_to <= eff_from:
        raise validation("effective_to must follow effective_from.")
    with store.tx() as conn:
        # Allocate the version number inside the write transaction so two
        # concurrent supersessions cannot both claim the same version_no
        # (the UNIQUE(profile_id, version_no) constraint is the backstop).
        latest = conn.execute(
            "SELECT version_no, receiving_point, route, timezone, instrument_ref,"
            " effective_from, effective_to, official_channel, suspension_scope,"
            " jurisdiction"
            " FROM authority_profile_versions WHERE profile_id=?"
            " ORDER BY version_no DESC LIMIT 1", (profile_id,)).fetchone()
        cur = dict(latest)
        next_no = cur["version_no"] + 1
        _insert_version(conn, store, actor, profile_id, next_no,
                        receiving_point or cur["receiving_point"],
                        route or cur["route"], timezone_name or cur["timezone"],
                        instrument_ref if instrument_ref is not None else cur["instrument_ref"],
                        eff_from, eff_to,
                        official_channel or cur["official_channel"],
                        suspension_scope or cur["suspension_scope"],
                        str(change_reason).strip(), version_id,
                        jurisdiction if jurisdiction is not None else cur.get("jurisdiction", ""))
        if assets:
            _insert_assets(conn, profile_id, profile["facility_id"], assets)
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="PROFILE_VERSION_CREATED", entity_type="authority_profile",
                           entity_id=profile_id,
                           payload={"version_no": next_no, "previous_version": cur["version_no"],
                                    "receiving_point": receiving_point or cur["receiving_point"],
                                    "reason": str(change_reason).strip(),
                                    "eligibility_cleared_to": "pending_review"})
    return get_profile(store, actor, profile_id)


def get_profile(store: Store, actor: Actor, profile_id) -> dict:
    profile = _profile_or_404(store, actor, profile_id)
    profile["versions"] = list_versions(store, actor, profile_id)
    rows = store.q("SELECT * FROM profile_assets WHERE profile_id=? ORDER BY asset_type, external_id",
                   (profile_id,))
    profile["assets"] = [dict(r) for r in rows]
    return profile


# -------------------------------------------------------------- instruments --
def _require_instrument(store: Store, actor: Actor, instrument_id) -> dict:
    row = store.q1("SELECT * FROM instruments WHERE id=?", (instrument_id,))
    if not row:
        raise concealed_not_found()
    profile = _instrument_project_for(store, actor, dict(row))
    return {"instrument": dict(row), "profile": profile}


def _instrument_project_for(store: Store, actor: Actor, instrument) -> dict:
    version = None
    if instrument.get("profile_version_id"):
        version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                           (instrument["profile_version_id"],))
    if version is None:
        found = store.q1(
            "SELECT profile_version_id FROM scope_findings WHERE instrument_id=? "
            "ORDER BY created_at, rowid LIMIT 1", (instrument["id"],))
        if found:
            version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                               (found["profile_version_id"],))
    if version is None:
        raise concealed_not_found()
    profile = store.q1("SELECT * FROM authority_profiles WHERE id=?",
                       (version["profile_id"],))
    if not profile:
        raise concealed_not_found()
    project = accessible_project_or_404(store, actor, profile["project_id"])
    return {"project_id": project["id"], "profile": dict(profile)}


def _validate_supersedes(store: Store, supersedes_id, *, issuer_ref) -> dict:
    """A successor names the act it replaces, and only its own issuer may
    replace it (PR-33 supersession)."""
    if supersedes_id is None or not str(supersedes_id).strip():
        return {}
    previous = store.q1("SELECT * FROM instruments WHERE id=?",
                        (str(supersedes_id).strip(),))
    if previous is None:
        raise ApiError(422, "SUPERSEDES_UNKNOWN_INSTRUMENT",
                       "The instrument named as superseded does not exist.",
                       supersedes_id=str(supersedes_id).strip(),
                       next_actions=["NAME_AN_EXISTING_INSTRUMENT"])
    previous = dict(previous)
    if str(previous["instrument_status"]) == "cancelled":
        raise ApiError(409, "CANNOT_SUPERSEDE_CANCELLED",
                       "A cancelled instrument is not replaced by a successor; "
                       "record a fresh instrument with its own basis.",
                       instrument_id=previous["id"],
                       next_actions=["RECORD_A_FRESH_INSTRUMENT"])
    if previous["superseded_by_instrument_id"] or \
            str(previous["instrument_status"]) == "superseded":
        raise ApiError(409, "ALREADY_SUPERSEDED_INSTRUMENT",
                       "That instrument already has a successor; supersede the "
                       "latest instrument in the chain instead.",
                       instrument_id=previous["id"],
                       superseded_by=previous["superseded_by_instrument_id"],
                       next_actions=["NAME_THE_LATEST_INSTRUMENT"])
    if str(previous["issuer_ref"]).strip().lower() != str(issuer_ref).strip().lower():
        raise ApiError(422, "SUPERSEDES_DIFFERENT_ISSUER",
                       "Only the issuing authority can replace its own "
                       "instrument; name the actual issuer of the successor.",
                       instrument_id=previous["id"],
                       previous_issuer_ref=previous["issuer_ref"],
                       issuer_ref=issuer_ref)
    return previous


def record_instrument(store: Store, actor: Actor, *, profile_version_id,
                      issuer_ref, instrument_type, source_ref, holder_org_id=None,
                      parcel_ref="", phase="", point_ref="", stream_category="",
                      building_ref="", process_ref="",
                      validity_mode="unknown", printed_valid_from=None,
                      printed_valid_to=None, supersedes_id=None,
                      instrument_status="recorded", jurisdiction=DEFAULT_JURISDICTION,
                      transition_state="none", transition_ref="") -> dict:
    """Record an instrument as its RECORDER, never as its issuer.

    The instrument is scoped on eight dimensions - jurisdiction, holder, parcel,
    phase, building, process, point and stream (PR-33's six, plus §02's building
    and process in PR-62) - and its printed dates are preserved verbatim.  A
    blank expiry is stored as blank and never passes (A14).  Supersession is
    recorded on both rows; cancellation is a separate act with its own basis.
    """
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "instrument_record", project_id=profile["project_id"])
    if instrument_type not in INSTRUMENT_TYPES:
        raise validation("instrument_type is not recognised.",
                         allowed=sorted(INSTRUMENT_TYPES))
    if not issuer_ref or not str(issuer_ref).strip():
        raise missing_basis("issuer_ref", owner="Recording reviewer")
    if not source_ref or not str(source_ref).strip():
        raise missing_basis("source_ref", owner="Recording reviewer")
    if validity_mode not in {"fixed", "continuing", "unknown"}:
        raise validation("validity_mode must be fixed, continuing or unknown.")
    if instrument_status not in {"recorded", "active"}:
        raise ApiError(422, "INSTRUMENT_STATUS_NOT_SETTABLE",
                       "An instrument is recorded as recorded or active; "
                       "supersession and cancellation are their own acts.",
                       allowed=["active", "recorded"],
                       next_actions=["SUPERSEDE_OR_CANCEL"])
    if transition_state not in TRANSITION_STATES:
        raise validation("transition_state is not recognised.",
                         allowed=sorted(TRANSITION_STATES))
    if transition_state != "none" and not str(transition_ref or "").strip():
        raise missing_basis("transition_ref", owner="Recording reviewer")
    if holder_org_id and not str(holder_org_id).strip():
        raise missing_basis("holder_org_id")
    if holder_org_id and store.q1("SELECT id FROM organisations WHERE id=?",
                                  (str(holder_org_id).strip(),)) is None:
        raise validation("holder_org_id does not resolve to an organisation.",
                         code="HOLDER_UNKNOWN", holder_org_id=holder_org_id)
    if printed_valid_from:
        parse_date(printed_valid_from, "printed_valid_from")
    if printed_valid_to:
        parse_date(printed_valid_to, "printed_valid_to")
    if printed_valid_from and printed_valid_to and \
            parse_date(printed_valid_to, "printed_valid_to") < \
            parse_date(printed_valid_from, "printed_valid_from"):
        raise ApiError(422, "VALIDITY_WINDOW_INVALID",
                       "The printed validity ends before it begins.",
                       printed_valid_from=printed_valid_from,
                       printed_valid_to=printed_valid_to)
    previous = _validate_supersedes(store, supersedes_id, issuer_ref=issuer_ref)
    instrument_id = new_id("INS")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO instruments(id,issuer_ref,instrument_type,source_ref,holder_org_id,"
            "parcel_ref,phase,point_ref,stream_category,building_ref,process_ref,"
            "validity_mode,printed_valid_from,"
            "printed_valid_to,supersedes_id,instrument_status,recorded_by,created_at,"
            "jurisdiction,profile_version_id,transition_state,transition_ref)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (instrument_id, str(issuer_ref).strip(), instrument_type,
             str(source_ref).strip(), (str(holder_org_id).strip() if holder_org_id else None),
             parcel_ref or "", phase or "", point_ref or "", stream_category or "",
             str(building_ref or "").strip(), str(process_ref or "").strip(),
             validity_mode, printed_valid_from or None, printed_valid_to or None,
             previous.get("id") or None, instrument_status,
             actor.person_id, now, jurisdiction or "",
             profile_version_id or None, transition_state,
             str(transition_ref or "").strip()))
        if previous:
            conn.execute(
                "UPDATE instruments SET instrument_status='superseded',"
                " superseded_at=?, superseded_by_instrument_id=? WHERE id=?",
                (now, instrument_id, previous["id"]))
            store.append_event(conn, organisation_id=actor.acting_org_id,
                               project_id=profile["project_id"],
                               actor_person_id=actor.person_id,
                               action="INSTRUMENT_SUPERSEDED",
                               entity_type="instrument", entity_id=previous["id"],
                               payload={"superseded_by_instrument_id": instrument_id})
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="INSTRUMENT_RECORDED", entity_type="instrument",
                           entity_id=instrument_id,
                           payload={"issuer_ref": str(issuer_ref).strip(),
                                    "recorder_person_id": actor.person_id,
                                    "instrument_type": instrument_type,
                                    "source_ref": str(source_ref).strip(),
                                    "supersedes_id": previous.get("id") or None,
                                    "jurisdiction": jurisdiction or "",
                                    "validity_mode": validity_mode})
    return get_instrument(store, actor, instrument_id)


def cancel_instrument(store: Store, actor: Actor, instrument_id, *, basis_ref,
                      reason="", effective_from=None) -> dict:
    """Cancellation is an act of the authority with its own basis, recorded
    beside the instrument - not a status someone edits into a row."""
    found = _require_instrument(store, actor, instrument_id)
    instrument, profile = found["instrument"], found["profile"]
    project_id = profile["project_id"]
    check_action(store, actor, "instrument_record", project_id=project_id)
    if not basis_ref or not str(basis_ref).strip():
        raise missing_basis("basis_ref", owner="Recording reviewer")
    if str(instrument["instrument_status"]) == "cancelled":
        raise ApiError(409, "ALREADY_CANCELLED",
                       "That instrument is already recorded as cancelled.",
                       instrument_id=instrument["id"],
                       cancelled_basis_ref=instrument["cancelled_basis_ref"])
    if str(instrument["instrument_status"]) == "superseded" or \
            instrument["superseded_by_instrument_id"]:
        raise ApiError(409, "CANNOT_CANCEL_SUPERSEDED",
                       "That instrument has been replaced; cancel its successor "
                       "instead of the act it replaced.",
                       instrument_id=instrument["id"],
                       superseded_by=instrument["superseded_by_instrument_id"])
    now = now_iso()
    eff = parse_instant(effective_from, "effective_from").isoformat() \
        if effective_from else None
    with store.tx() as conn:
        conn.execute(
            "UPDATE instruments SET instrument_status='cancelled', cancelled_at=?,"
            " cancelled_by=?, cancelled_basis_ref=?, cancellation_reason=? WHERE id=?",
            (eff or now, actor.person_id, str(basis_ref).strip(), reason or "",
             instrument["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="INSTRUMENT_CANCELLED", entity_type="instrument",
                           entity_id=instrument["id"],
                           payload={"basis_ref": str(basis_ref).strip(),
                                    "reason": reason or "",
                                    "effective_from": eff})
    return get_instrument(store, actor, instrument_id)


def _scope_summary(instrument) -> dict:
    return {
        "jurisdiction": instrument["jurisdiction"] or "",
        "holder_org_id": instrument["holder_org_id"] or "",
        "parcel_ref": instrument["parcel_ref"] or "",
        "phase": instrument["phase"] or "",
        "point_ref": instrument["point_ref"] or "",
        "stream_category": instrument["stream_category"] or "",
        "stated": {d: bool((instrument.get(d) or "").strip())
                   for d in ("jurisdiction", "holder_org_id", "parcel_ref",
                             "phase", "point_ref", "stream_category")},
    }


def instrument_chain(store: Store, actor: Actor, instrument_id) -> dict:
    """The supersession chain, both ways, so a reader sees what an instrument
    replaced and what replaced it."""
    current = _require_instrument(store, actor, instrument_id)["instrument"]
    predecessors, successors = [], []
    seen = {current["id"]}
    node = current
    for _ in range(40):
        prior_id = node.get("supersedes_id")
        if not prior_id or prior_id in seen:
            break
        row = store.q1("SELECT * FROM instruments WHERE id=?", (prior_id,))
        if not row:
            break
        seen.add(prior_id)
        predecessors.append(dict(row))
        node = dict(row)
    node = current
    for _ in range(40):
        nxt = node.get("superseded_by_instrument_id")
        if not nxt or nxt in seen:
            break
        row = store.q1("SELECT * FROM instruments WHERE id=?", (nxt,))
        if not row:
            break
        seen.add(nxt)
        successors.append(dict(row))
        node = dict(row)
    return {
        "instrument_id": current["id"],
        "predecessors": [{"id": r["id"], "issuer_ref": r["issuer_ref"],
                          "printed_valid_from": r["printed_valid_from"],
                          "printed_valid_to": r["printed_valid_to"]}
                         for r in reversed(predecessors)],
        "current": {"id": current["id"], "instrument_status": current["instrument_status"],
                    "printed_valid_from": current["printed_valid_from"],
                    "printed_valid_to": current["printed_valid_to"]},
        "successors": [{"id": r["id"], "issuer_ref": r["issuer_ref"],
                        "printed_valid_from": r["printed_valid_from"],
                        "printed_valid_to": r["printed_valid_to"]}
                       for r in successors],
        "linear": len(predecessors) + len(successors) == len(
            {current["id"]} | {r["id"] for r in predecessors} | {r["id"] for r in successors}) - 1,
    }


def get_instrument(store: Store, actor: Actor, instrument_id) -> dict:
    instrument = _require_instrument(store, actor, instrument_id)["instrument"]
    findings = [dict(r) for r in store.q(
        "SELECT * FROM scope_findings WHERE instrument_id=? ORDER BY created_at, rowid",
        (instrument["id"],))]
    state, reason = _validity_ok(instrument, findings, now_dt())
    out = dict(instrument)
    out["scope"] = _scope_summary(instrument)
    out["validity"] = {"state": state, "reason": reason,
                       "printed_valid_from": instrument["printed_valid_from"],
                       "printed_valid_to": instrument["printed_valid_to"],
                       "validity_mode": instrument["validity_mode"]}
    out["transition"] = {"state": instrument["transition_state"],
                         "ref": instrument["transition_ref"]}
    out["cancellation"] = ({"cancelled_at": instrument["cancelled_at"],
                            "cancelled_by": instrument["cancelled_by"],
                            "basis_ref": instrument["cancelled_basis_ref"],
                            "reason": instrument["cancellation_reason"]}
                           if instrument["instrument_status"] == "cancelled" else None)
    out["superseded_by"] = instrument["superseded_by_instrument_id"]
    out["recorder_is_not_issuer"] = True
    out["is_exemption"] = instrument["instrument_type"] == "EXEMPTION"
    return out


def list_instruments(store: Store, actor: Actor, profile_version_id) -> list:
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    _profile_or_404(store, actor, version["profile_id"])
    rows = store.q((
        "SELECT DISTINCT i.* FROM instruments i LEFT JOIN scope_findings f "
        "ON f.instrument_id = i.id "
        "WHERE i.profile_version_id = ? OR f.profile_version_id = ? "
        "ORDER BY i.created_at, i.rowid"),
        (profile_version_id, profile_version_id))
    return [get_instrument(store, actor, r["id"]) for r in rows]


def record_finding(store: Store, actor: Actor, *, profile_version_id, decision,
                   instrument_id=None, phase="", point_ref="", stream_category="",
                   basis_ref="", basis_kind="source_text", obligation="",
                   jurisdiction="", holder_org_id=None, parcel_ref="",
                   transition_ref="") -> dict:
    """A scope determination by an authorised reviewer, scoped like the
    instrument it speaks about."""
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "finding_record", project_id=profile["project_id"])
    if decision not in {"satisfied", "verified_inapplicable", "prohibited",
                        "unresolved", "mismatch"}:
        raise validation("decision is not recognised.")
    if obligation and obligation not in {"site", "network", "destination"}:
        raise validation("obligation must be site, network or destination.")
    if basis_kind not in BASIS_KINDS:
        raise validation("basis_kind is not recognised.",
                         allowed=sorted(BASIS_KINDS))
    if basis_kind == "documented_determination" and not str(basis_ref or "").strip():
        raise ApiError(422, "DOCUMENTED_DETERMINATION_REQUIRES_BASIS",
                       "A documented scope determination must name the document "
                       "that supports it.",
                       next_actions=["CITE_THE_DETERMINATION"])
    from .auth import active_grant
    g = active_grant(store, person_id=actor.person_id,
                     organisation_id=actor.acting_org_id,
                     project_id=profile["project_id"], action="finding_record")
    grant = g["id"] if g else None
    finding_id = new_id("FND")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO scope_findings(id,profile_version_id,instrument_id,phase,point_ref,"
            "stream_category,decision,basis_ref,basis_kind,obligation,reviewer_person_id,"
            "reviewer_grant_id,created_at,jurisdiction,holder_org_id,parcel_ref,"
            "transition_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (finding_id, profile_version_id, instrument_id or None, phase or "",
             point_ref or "", stream_category or "", decision, basis_ref or "",
             basis_kind or "source_text", obligation or "", actor.person_id, grant,
             now_iso(), jurisdiction or "", holder_org_id or None, parcel_ref or "",
             transition_ref or ""))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="SCOPE_FINDING_RECORDED", entity_type="scope_finding",
                           entity_id=finding_id,
                           payload={"decision": decision, "instrument_id": instrument_id,
                                    "obligation": obligation or None,
                                    "basis_kind": basis_kind,
                                    "transition_ref": transition_ref or None})
    return dict(store.q1("SELECT * FROM scope_findings WHERE id=?", (finding_id,)))


def record_evidence_doc(store: Store, actor: Actor, *, profile_version_id, kind,
                        issuer_ref="", source_ref="", phase="", point_ref="",
                        stream_category="", verified=False, obligation="",
                        event_ref="", event_class="", event_outcome="",
                        valid_from=None, valid_to=None) -> dict:
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "instrument_record", project_id=profile["project_id"])
    if kind not in EVIDENCE_KINDS:
        raise validation("kind is not recognised.", allowed=sorted(EVIDENCE_KINDS))
    if obligation and obligation not in OBLIGATIONS:
        raise validation("obligation must be site, network or destination.",
                         allowed=list(OBLIGATIONS))
    outcome = str(event_outcome or "").strip().lower()
    if outcome and outcome not in EVENT_OUTCOMES:
        raise validation("event_outcome must be accepted or refused.",
                         allowed=list(EVENT_OUTCOMES))
    if kind == "event_decision":
        if not str(event_ref or "").strip():
            raise ApiError(422, "EVENT_DECISION_REQUIRES_EVENT",
                           "An event-specific decision must name the event it "
                           "decides; a decision about 'an event' decides nothing.",
                           next_actions=["NAME_THE_EVENT"])
        if not outcome:
            raise ApiError(422, "EVENT_DECISION_REQUIRES_OUTCOME",
                           "An event-specific decision must record whether the "
                           "event was accepted or refused.",
                           allowed=list(EVENT_OUTCOMES),
                           next_actions=["RECORD_THE_OUTCOME"])
    elif event_ref or outcome:
        raise ApiError(422, "EVENT_FIELDS_WITHOUT_EVENT_DECISION",
                       "Only an event-specific decision carries an event and an "
                       "outcome; this document kind speaks to a class or a scope.")
    eff_from = parse_date(valid_from, "valid_from") if valid_from else None
    eff_to = parse_date(valid_to, "valid_to") if valid_to else None
    if eff_from and eff_to and eff_to < eff_from:
        raise ApiError(422, "VALIDITY_WINDOW_INVALID",
                       "The document's validity ends before it begins.",
                       valid_from=str(eff_from), valid_to=str(eff_to))
    doc_id = new_id("DOC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO evidence_docs(id,profile_version_id,kind,issuer_ref,source_ref,"
            "phase,point_ref,stream_category,verified,verified_by,recorded_by,created_at,"
            "obligation,event_ref,event_class,event_outcome,valid_from,valid_to,"
            "verified_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, profile_version_id, kind, issuer_ref or "", source_ref or "",
             phase or "", point_ref or "", stream_category or "",
             1 if verified else 0, actor.person_id if verified else None,
             actor.person_id, now_iso(), obligation or "",
             str(event_ref or "").strip(), event_class or "", outcome,
             str(eff_from) if eff_from else None,
             str(eff_to) if eff_to else None,
             now_iso() if verified else None))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"],
                           actor_person_id=actor.person_id,
                           action="EVIDENCE_DOC_RECORDED", entity_type="evidence_doc",
                           entity_id=doc_id,
                           payload={"kind": kind, "obligation": obligation or None,
                                    "event_ref": str(event_ref or "").strip() or None,
                                    "event_outcome": outcome or None,
                                    "verified": bool(verified)})
    return dict(store.q1("SELECT * FROM evidence_docs WHERE id=?", (doc_id,)))


def _evidence_doc_or_404(store: Store, actor: Actor, doc_id) -> dict:
    row = store.q1("SELECT * FROM evidence_docs WHERE id=?", (doc_id,))
    if not row:
        raise concealed_not_found()
    if row["profile_version_id"]:
        version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                           (row["profile_version_id"],))
        if version:
            _profile_or_404(store, actor, version["profile_id"])
    return dict(row)


def verify_evidence_doc(store: Store, actor: Actor, doc_id, *,
                        note="") -> dict:
    """Verify a standing basis or an event decision (PR-34).

    The recorder may not verify their own document: the pilot's whole posture is
    that evidence is read by someone who did not assemble it.
    """
    doc = _evidence_doc_or_404(store, actor, doc_id)
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (doc["profile_version_id"],)) if doc["profile_version_id"] else None
    profile = _profile_or_404(store, actor, version["profile_id"]) if version else None
    check_action(store, actor, "finding_verify",
                 project_id=profile["project_id"] if profile else None)
    if doc["verified"]:
        raise ApiError(409, "ALREADY_VERIFIED",
                       "That document is already verified.",
                       evidence_doc_id=doc["id"], verified_by=doc["verified_by"])
    if actor.person_id == doc["recorded_by"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The recorder cannot verify their own evidence; an "
                       "independent officer must read it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE evidence_docs SET verified=1, verified_by=?, verified_at=? "
            "WHERE id=?", (actor.person_id, now, doc["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"] if profile else None,
                           actor_person_id=actor.person_id,
                           action="EVIDENCE_DOC_VERIFIED", entity_type="evidence_doc",
                           entity_id=doc["id"],
                           payload={"kind": doc["kind"], "note": note or ""})
    out = dict(store.q1("SELECT * FROM evidence_docs WHERE id=?", (doc["id"],)))
    out["verification_note"] = note or ""
    return out


def verify_inapplicability(store: Store, actor: Actor, finding_id, *,
                           note="") -> dict:
    """A verified inapplicability is a finding plus an independent check.

    The reviewer who recorded "this obligation does not arise here" is not the
    officer who verifies it, exactly as with a decision (PR-16) or a withdrawal
    (§01): one person's reading of the law is not a verified reading.
    """
    row = store.q1("SELECT * FROM scope_findings WHERE id=?", (finding_id,))
    if not row:
        raise concealed_not_found()
    finding = dict(row)
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (finding["profile_version_id"],))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "finding_verify", project_id=profile["project_id"])
    if finding["decision"] != "verified_inapplicable":
        raise ApiError(422, "NOT_AN_INAPPLICABILITY_FINDING",
                       "Only a verified-inapplicability finding can be verified.",
                       decision=finding["decision"])
    if finding["verification_status"] == "verified":
        raise ApiError(409, "ALREADY_VERIFIED",
                       "That inapplicability is already verified.",
                       verified_by=finding["verified_by"])
    if actor.person_id == finding["reviewer_person_id"]:
        raise ApiError(403, "VERIFIER_MUST_DIFFER",
                       "The reviewer who recorded the inapplicability cannot "
                       "verify it; an independent officer must confirm it.",
                       next_actions=["ASK_INDEPENDENT_VERIFIER"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "UPDATE scope_findings SET verification_status='verified',"
            " verified_by=?, verified_at=?, verification_note=? WHERE id=?",
            (actor.person_id, now, note or "", finding["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"],
                           actor_person_id=actor.person_id,
                           action="SCOPE_INAPPLICABILITY_VERIFIED",
                           entity_type="scope_finding", entity_id=finding["id"],
                           payload={"obligation": finding["obligation"] or None,
                                    "note": note or ""})
    return dict(store.q1("SELECT * FROM scope_findings WHERE id=?", (finding["id"],)))


# -------------------------------------------------------------- evaluator --
def _scope_matches(finding, profile, version, stream_category):
    """Return (ok, reason_codes).  Blank finding scope never inherits."""
    reasons = []
    if finding["phase"] != profile["phase"]:
        reasons.append("PHASE_MISMATCH")
    if finding["point_ref"] != version["receiving_point"]:
        reasons.append("POINT_MISMATCH")
    if stream_category and finding["stream_category"] != stream_category:
        reasons.append("STREAM_MISMATCH")
    return (not reasons), reasons


def instrument_scope_check(instrument, profile, version, *, jurisdiction="",
                           holder_org_id=None, parcel_ref="",
                           stream_category="") -> tuple:
    """PR-33 (six dimensions) and PR-62 (building and process): the instrument must be
    scoped to the proposal on jurisdiction, holder, parcel, phase, building, process,
    point and stream.

    A blank on the instrument is reported, never inherited: an order that does
    not say whose it is, or which parcel it covers, cannot be relied on.  A
    blank phase, building, process, point or stream is a *narrowing* left to the
    finding, so those compare only when the instrument states them.

    PR-62 closes §02's gap: an order that names a building or a process cannot be
    relied on for a proposal that names a different one, and cannot be relied on
    at all for a proposal that names none — *"a campus name match cannot
    establish coverage for an extension."*
    """
    reasons = []
    version_jurisdiction = (version["jurisdiction"] if "jurisdiction" in version.keys()
                            else "") or ""
    target_jurisdiction = jurisdiction or version_jurisdiction
    if not str(instrument["jurisdiction"] or "").strip():
        reasons.append("JURISDICTION_UNSTATED")
    elif target_jurisdiction and \
            str(instrument["jurisdiction"]).strip() != str(target_jurisdiction).strip():
        reasons.append("JURISDICTION_MISMATCH")
    if not str(instrument["holder_org_id"] or "").strip():
        reasons.append("HOLDER_UNSTATED")
    elif holder_org_id and \
            str(instrument["holder_org_id"]).strip() != str(holder_org_id).strip():
        reasons.append("HOLDER_MISMATCH")
    if not str(instrument["parcel_ref"] or "").strip():
        reasons.append("PARCEL_UNSTATED")
    elif parcel_ref and \
            str(instrument["parcel_ref"]).strip() != str(parcel_ref).strip():
        reasons.append("PARCEL_MISMATCH")
    if instrument["phase"] and instrument["phase"] != profile["phase"]:
        reasons.append("PHASE_MISMATCH")
    # PR-62: a building and a process are dimensions of coverage, not decoration.  An
    # order that states one is *narrower* than the parcel; it can only be relied on where
    # the proposal says the activity is in that building, running that process.
    if str(instrument["building_ref"] or "").strip():
        site_building = str(profile["building_ref"] or "").strip() \
            if "building_ref" in profile.keys() else ""
        if not site_building:
            reasons.append("BUILDING_NOT_STATED_FOR_ACTIVITY")
        elif str(instrument["building_ref"]).strip() != site_building:
            reasons.append("BUILDING_MISMATCH")
    if str(instrument["process_ref"] or "").strip():
        site_process = str(profile["process_ref"] or "").strip() \
            if "process_ref" in profile.keys() else ""
        if not site_process:
            reasons.append("PROCESS_NOT_STATED_FOR_ACTIVITY")
        elif str(instrument["process_ref"]).strip() != site_process:
            reasons.append("PROCESS_MISMATCH")
    if instrument["point_ref"] and \
            instrument["point_ref"] != version["receiving_point"]:
        reasons.append("POINT_MISMATCH")
    if instrument["stream_category"] and stream_category and \
            instrument["stream_category"] != stream_category:
        reasons.append("STREAM_MISMATCH")
    return (not reasons), reasons


def _determination(findings_for_instrument):
    """The documented determinations recorded for this instrument, latest last."""
    return [f for f in findings_for_instrument
            if f.get("basis_kind") == "documented_determination"
            and str(f.get("basis_ref") or "").strip()]


def _validity_ok(instrument, findings_for_instrument, now: datetime):
    """PR-33/A14.  Returns (state, reason) where state is ok|unknown|failed.

    A blank printed expiry never passes - not even with a determination, which
    speaks to continuing validity, not to an unstated date.  Cancellation and
    supersession are failures that no determination cures.
    """
    status = str(instrument["instrument_status"])
    if status == "cancelled":
        return "failed", "INSTRUMENT_CANCELLED"
    if status == "superseded":
        return "failed", "INSTRUMENT_SUPERSEDED"
    determinations = _determination(findings_for_instrument)
    mode = instrument["validity_mode"]
    if mode == "fixed":
        if not instrument["printed_valid_to"]:
            return "failed", "BLANK_EXPIRY_NEVER_PASSES"
        try:
            to_d = parse_date(instrument["printed_valid_to"], "printed_valid_to")
        except Exception:
            return "unknown", "PRINTED_VALIDITY_UNREADABLE"
        if now.date() > to_d:
            transition = str(instrument.get("transition_state") or "none")
            if transition != "none":
                ref = str(instrument.get("transition_ref") or "").strip()
                if any(str(d.get("transition_ref") or "").strip() == ref
                       for d in determinations):
                    return "ok", "TRANSITION_DETERMINED"
                return "unknown", "UNRESOLVED_TRANSITION"
            if determinations:
                return "ok", "CONTINUING_VALIDITY_DETERMINED"
            return "unknown", "EXPIRED_SCOPE_DETERMINATION_REQUIRED"
        return "ok", "WITHIN_PRINTED_VALIDITY"
    if mode == "continuing":
        if determinations:
            return "ok", "CONTINUING_VALIDITY_DETERMINED"
        return "unknown", "CONTINUING_VALIDITY_DETERMINATION_REQUIRED"
    return "unknown", "VALIDITY_MODE_UNRESOLVED"


def record_scope_determination(store: Store, actor: Actor, *, profile_version_id,
                               instrument_id, basis_ref, decision="satisfied",
                               obligation="", jurisdiction="", holder_org_id=None,
                               parcel_ref="", phase="", point_ref="",
                               stream_category="", transition_ref="") -> dict:
    """A documented scope determination (A14).

    This is the only thing that cures an expired printed date or a continuing
    validity claim: a reviewer, with a grant, naming the instrument, the
    dimension and the document that supports the determination.  A generic
    continuing-validity rule is evidence *about* the regime; it is never a
    determination.
    """
    if not str(basis_ref or "").strip():
        raise ApiError(422, "DOCUMENTED_DETERMINATION_REQUIRES_BASIS",
                       "A documented scope determination must name the document "
                       "that supports it.",
                       next_actions=["CITE_THE_DETERMINATION"])
    instrument = _require_instrument(store, actor, instrument_id)["instrument"]
    if instrument["profile_version_id"] and \
            str(instrument["profile_version_id"]) != str(profile_version_id):
        raise ApiError(422, "DETERMINATION_WRONG_PROFILE_VERSION",
                       "The instrument belongs to a different profile version.",
                       instrument_profile_version_id=instrument["profile_version_id"])
    if transition_ref:
        if str(instrument["transition_ref"] or "").strip() != str(transition_ref).strip():
            raise ApiError(422, "TRANSITION_REF_MISMATCH",
                           "The determination names a transition that is not "
                           "recorded on this instrument.",
                           instrument_transition_ref=instrument["transition_ref"],
                           transition_ref=transition_ref)
    finding = record_finding(
        store, actor, profile_version_id=profile_version_id, decision=decision,
        instrument_id=instrument_id, phase=phase, point_ref=point_ref,
        stream_category=stream_category, basis_ref=str(basis_ref).strip(),
        basis_kind="documented_determination", obligation=obligation,
        jurisdiction=jurisdiction, holder_org_id=holder_org_id,
        parcel_ref=parcel_ref, transition_ref=transition_ref)
    return finding


def evaluate(store: Store, actor: Actor, *, profile_version_id,
             stream_category="", jurisdiction="", holder_org_id=None,
             parcel_ref="", event_ref=""):
    """PR-33/PR-34: evaluate site / network / destination obligations
    independently.  A verified prohibition forces HELD overall.

    Every instrument is checked on the eight scope dimensions and on its
    validity before it may satisfy anything (A14)."""
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "assessment_run", project_id=profile["project_id"])
    now = now_dt()

    # Profile effective interval (PR-04): outside it, nothing is current.
    interval_reason = None
    if version["effective_from"] and parse_instant(version["effective_from"], "effective_from") > now:
        interval_reason = "PROFILE_NOT_YET_EFFECTIVE"
    elif version["effective_to"] and parse_instant(version["effective_to"], "effective_to") <= now:
        interval_reason = "PROFILE_INTERVAL_EXPIRED"

    findings = [dict(r) for r in store.q(
        "SELECT * FROM scope_findings WHERE profile_version_id=? ORDER BY created_at, rowid",
        (profile_version_id,))]
    docs = [dict(r) for r in store.q(
        "SELECT * FROM evidence_docs WHERE profile_version_id=? ORDER BY created_at, rowid",
        (profile_version_id,))]
    # Every instrument recorded for this profile version is reported on, plus
    # any cited by a finding (rows recorded before the version link existed).
    instruments = {r["id"]: dict(r) for r in store.q(
        "SELECT * FROM instruments WHERE profile_version_id=? ORDER BY created_at, rowid",
        (profile_version_id,))}
    for f in findings:
        if f["instrument_id"] and f["instrument_id"] not in instruments:
            row = store.q1("SELECT * FROM instruments WHERE id=?", (f["instrument_id"],))
            if row:
                instruments[row["id"]] = dict(row)

    by_instrument = {}
    for f in findings:
        by_instrument.setdefault(f["instrument_id"], []).append(f)

    dimensions = {d: {"outcome": "UNKNOWN", "mode": None, "reasons": [],
                      "supports": []}
                  for d in OBLIGATIONS}
    all_reasons = []
    if interval_reason:
        all_reasons.append({"code": interval_reason,
                            "message": "Authority profile interval does not cover now; eligibility cleared.",
                            "dimension": None})
        for d in dimensions.values():
            d["reasons"].append(interval_reason)

    # --- prohibition outranks positives (PR-34) ---
    prohibited = False
    for f in findings:
        if f["decision"] == "prohibited":
            ob = f["obligation"] or None
            if ob in dimensions:
                dimensions[ob]["outcome"] = "PROHIBITED"
                dimensions[ob]["reasons"].append("VERIFIED_PROHIBITION")
            else:
                for d in dimensions.values():
                    d["outcome"] = "PROHIBITED"
                    d["reasons"].append("VERIFIED_PROHIBITION")
            prohibited = True
            all_reasons.append({"code": "VERIFIED_PROHIBITION", "dimension": ob,
                                "source": f["id"],
                                "message": "A verified no-discharge restriction covers this scope."})
    for doc in docs:
        if doc["kind"] == "prohibition" and doc["verified"]:
            prohibited = True
            for d in dimensions.values():
                if d["outcome"] != "PROHIBITED":
                    d["outcome"] = "PROHIBITED"
                d["reasons"].append("VERIFIED_PROHIBITION_DOCUMENT")
            all_reasons.append({"code": "VERIFIED_PROHIBITION_DOCUMENT", "dimension": None,
                                "source": doc["id"],
                                "message": "A verified prohibition document covers this route."})

    # --- instrument-backed dimensions ---
    satisfied_modes = {"site": [], "network": [], "destination": []}
    for f in findings:
        inst = instruments.get(f["instrument_id"] or "")
        if f["decision"] in {"satisfied", "verified_inapplicable"}:
            dim = f["obligation"] or (DIMENSION_BY_INSTRUMENT.get(inst["instrument_type"]) if inst else None)
            if dim not in dimensions:
                continue
            if f["decision"] == "verified_inapplicable" and \
                    str(f.get("verification_status") or "recorded") != "verified":
                # A reviewer's reading that the obligation does not arise is a
                # claim until a second officer confirms it (PR-34).
                dimensions[dim]["reasons"].append("INAPPLICABILITY_UNVERIFIED")
                all_reasons.append({
                    "code": "INAPPLICABILITY_UNVERIFIED", "dimension": dim,
                    "source": f["id"],
                    "message": "A recorded inapplicability is not yet verified by "
                               "an independent officer; it proves nothing yet."})
                continue
            ok_scope, scope_reasons = _scope_matches(f, profile, version, stream_category)
            if not ok_scope:
                for code in scope_reasons:
                    dimensions[dim]["reasons"].append(code)
                    all_reasons.append({"code": code, "dimension": dim, "source": f["id"],
                                        "message": f"Finding scope does not match the proposal ({code})."})
                continue
            if inst is not None:
                if inst["instrument_type"] == "EXEMPTION" and dim != "site":
                    dimensions[dim]["reasons"].append("EXEMPTION_DIMENSION_UNSUPPORTED")
                    all_reasons.append({
                        "code": "EXEMPTION_DIMENSION_UNSUPPORTED", "dimension": dim,
                        "source": inst["id"],
                        "message": "An exemption order cannot stand in for a "
                                   "network or destination obligation."})
                    continue
                scope_ok, scope_codes = instrument_scope_check(
                    inst, profile, version, jurisdiction=jurisdiction,
                    holder_org_id=holder_org_id, parcel_ref=parcel_ref,
                    stream_category=stream_category)
                if not scope_ok:
                    for code in scope_codes:
                        dimensions[dim]["reasons"].append(code)
                        all_reasons.append({
                            "code": code, "dimension": dim, "source": inst["id"],
                            "message": "The instrument's scope does not cover "
                                       "this proposal on every dimension."})
                    continue
                vstate, vreason = _validity_ok(inst, by_instrument.get(inst["id"], []), now)
                if vstate != "ok":
                    dimensions[dim]["reasons"].append(vreason)
                    all_reasons.append({"code": vreason, "dimension": dim, "source": inst["id"],
                                        "message": "Instrument validity is not established for reliance."})
                    continue
            if inst is not None and inst["instrument_type"] == "EXEMPTION":
                mode = "EXEMPTION"
            elif f["decision"] == "verified_inapplicable":
                mode = "VERIFIED_INAPPLICABLE"
            else:
                mode = "RECORDED_BASIS"
            satisfied_modes[dim].append(mode)
            dimensions[dim]["supports"].append(
                {"mode": mode, "source": f["id"], "source_kind": "scope_finding",
                 "verified": (True if mode != "VERIFIED_INAPPLICABLE"
                              else True)})
        elif f["decision"] == "unresolved":
            dim = f["obligation"] or None
            code = "SCOPE_UNRESOLVED"
            if dim in dimensions:
                dimensions[dim]["reasons"].append(code)
            all_reasons.append({"code": code, "dimension": dim, "source": f["id"],
                                "message": "A reviewer recorded this scope as unresolved."})

    # Conflicting findings on the same instrument -> UNKNOWN/CONFLICT.
    for inst_id, flist in by_instrument.items():
        decisions = {f["decision"] for f in flist}
        if inst_id and "satisfied" in decisions and "mismatch" in decisions:
            all_reasons.append({"code": "CONFLICTING_FINDINGS", "dimension": None,
                                "source": inst_id,
                                "message": "Conflicting scope findings exist for one instrument."})
            for dim in dimensions.values():
                dim["reasons"].append("CONFLICTING_FINDINGS")

    # --- documents: a standing basis, an event decision, kept apart (PR-34) --
    # A standing basis speaks to a class of events and has its own window; an
    # event-specific decision speaks to exactly one event and can accept or
    # refuse it.  Neither is inferred from the other, and neither counts until
    # it is verified.
    refusals = {}
    for doc in docs:
        if doc["kind"] not in {"standing_basis", "event_decision"}:
            continue
        dim = doc["obligation"] or "destination"
        if dim not in dimensions:
            all_reasons.append({
                "code": "EVIDENCE_OBLIGATION_UNKNOWN", "dimension": None,
                "source": doc["id"],
                "message": "The document names an obligation that is not in "
                           "scope of this assessment."})
            continue
        if not doc["verified"]:
            code = ("STANDING_BASIS_UNVERIFIED" if doc["kind"] == "standing_basis"
                    else "EVENT_DECISION_UNVERIFIED")
            dimensions[dim]["reasons"].append(code)
            all_reasons.append({
                "code": code, "dimension": dim, "source": doc["id"],
                "message": "The document is recorded but not verified; it is "
                           "evidence of a claim, not of an acceptance."})
            continue
        scoped = (doc["point_ref"] in ("", version["receiving_point"]) and
                  doc["phase"] in ("", profile["phase"]) and
                  doc["stream_category"] in ("", stream_category))
        if not scoped:
            dimensions[dim]["reasons"].append("DOCUMENT_SCOPE_MISMATCH")
            all_reasons.append({
                "code": "DOCUMENT_SCOPE_MISMATCH", "dimension": dim,
                "source": doc["id"],
                "message": "The document does not cover this point, phase or stream."})
            continue
        if doc["kind"] == "standing_basis":
            window_from = doc.get("valid_from")
            window_to = doc.get("valid_to")
            if (window_from and now.date() < parse_date(window_from, "valid_from")) or \
                    (window_to and now.date() > parse_date(window_to, "valid_to")):
                dimensions[dim]["reasons"].append("STANDING_BASIS_OUT_OF_WINDOW")
                all_reasons.append({
                    "code": "STANDING_BASIS_OUT_OF_WINDOW", "dimension": dim,
                    "source": doc["id"],
                    "message": "The standing basis does not cover today's date."})
                continue
            satisfied_modes[dim].append("STANDING_BASIS")
            dimensions[dim]["supports"].append(
                {"mode": "STANDING_BASIS", "source": doc["id"],
                 "source_kind": "evidence_doc",
                 "event_class": doc.get("event_class") or ""})
            continue
        # An event-specific decision covers one event only.
        if not event_ref:
            dimensions[dim]["reasons"].append("EVENT_REFERENCE_REQUIRED")
            all_reasons.append({
                "code": "EVENT_REFERENCE_REQUIRED", "dimension": dim,
                "source": doc["id"],
                "message": "An event-specific decision cannot be applied to an "
                           "assessment that names no event."})
            continue
        if str(doc["event_ref"]).strip() != str(event_ref).strip():
            dimensions[dim]["reasons"].append("EVENT_DECISION_OTHER_EVENT")
            all_reasons.append({
                "code": "EVENT_DECISION_OTHER_EVENT", "dimension": dim,
                "source": doc["id"],
                "message": "The event decision is about a different event; it "
                           "cannot be relied on for this one."})
            continue
        if str(doc["event_outcome"]).strip() == "refused":
            refusals.setdefault(dim, []).append(doc["id"])
            all_reasons.append({
                "code": "EVENT_SPECIFIC_REFUSAL", "dimension": dim,
                "source": doc["id"],
                "message": "The destination's own decision refuses this event."})
            continue
        satisfied_modes[dim].append("EVENT_SPECIFIC_DECISION")
        dimensions[dim]["supports"].append(
            {"mode": "EVENT_SPECIFIC_DECISION", "source": doc["id"],
             "source_kind": "evidence_doc", "event_ref": doc["event_ref"]})

    # Insufficient documents named precisely (A15).
    insufficient = {"membership": ("destination", "MEMBERSHIP_NOT_STREAM_ACCEPTANCE"),
                    "connection": ("network", "CONNECTION_WITHOUT_STREAM_SCOPE"),
                    "domestic_stp": ("site", "DOMESTIC_DOCUMENT_NOT_INDUSTRIAL_SCOPE"),
                    "payment_receipt": ("site", "PAYMENT_RECEIPT_NOT_SCOPE_EVIDENCE"),
                    "gate_pass": ("destination", "GATE_PASS_NOT_DESTINATION_PROOF"),
                    "generic_continuing_validity_rule": (None, "GENERIC_RULE_NOT_A_SCOPE_DETERMINATION")}
    for doc in docs:
        if doc["kind"] in insufficient:
            dim, code = insufficient[doc["kind"]]
            all_reasons.append({"code": code, "dimension": dim, "source": doc["id"],
                                "message": f"Document kind '{doc['kind']}' does not by itself prove its dimension."})
            if dim:
                dimensions[dim]["reasons"].append(code)

    # An event-specific refusal outranks a standing basis (the class covers the
    # event; the destination's own decision refuses *this* one), but never
    # outranks a verified prohibition.
    for dim, doc_ids in refusals.items():
        if dimensions[dim]["outcome"] != "PROHIBITED":
            dimensions[dim]["outcome"] = "REFUSED"
            dimensions[dim]["mode"] = "EVENT_SPECIFIC_REFUSAL"
            dimensions[dim]["reasons"].append("EVENT_SPECIFIC_REFUSAL")

    for dim, modes in satisfied_modes.items():
        if modes and dimensions[dim]["outcome"] not in {"PROHIBITED", "REFUSED"}:
            if "CONFLICTING_FINDINGS" in dimensions[dim]["reasons"]:
                dimensions[dim]["outcome"] = "UNKNOWN"
            else:
                dimensions[dim]["outcome"] = "SATISFIED"
                dimensions[dim]["mode"] = modes[0]

    refused_dims = [d for d, info in dimensions.items()
                    if info["outcome"] == "REFUSED"]
    # A dimension with nothing recorded against it is named, whatever the
    # overall status: under HELD the reasons of the positive reply are kept
    # beside the restriction, not replaced by it (A15).
    for name, d in dimensions.items():
        if d["outcome"] in {"UNKNOWN", "REFUSED"} and not d["reasons"]:
            d["reasons"].append(f"{name.upper()}_BASIS_MISSING")
            all_reasons.append({"code": f"{name.upper()}_BASIS_MISSING",
                                "dimension": name,
                                "message": f"No recorded basis proves the "
                                           f"{name} obligation."})
    if prohibited:
        overall = "HELD"
    elif all(d["outcome"] == "SATISFIED" for d in dimensions.values()):
        overall = "REQUIREMENTS_RECORDED"
    else:
        overall = "REVIEW_REQUIRED"

    instrument_states = []
    for inst_id, inst in instruments.items():
        state, reason = _validity_ok(inst, by_instrument.get(inst_id, []), now)
        scope_ok, scope_codes = instrument_scope_check(
            inst, profile, version, jurisdiction=jurisdiction,
            holder_org_id=holder_org_id, parcel_ref=parcel_ref,
            stream_category=stream_category)
        instrument_states.append({
            "instrument_id": inst_id, "instrument_type": inst["instrument_type"],
            "instrument_status": inst["instrument_status"],
            "superseded_by": inst["superseded_by_instrument_id"],
            "transition_state": inst["transition_state"],
            "validity": {"state": state, "reason": reason},
            "scope_ok": scope_ok, "scope_reasons": scope_codes,
            "is_exemption": inst["instrument_type"] == "EXEMPTION",
        })

    assessment_id = new_id("ASM")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO route_assessments(id,profile_version_id,status,dimensions_json,"
            "reasons_json,evaluator_version,assessed_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (assessment_id, profile_version_id, overall, json.dumps(dimensions),
             json.dumps(all_reasons), EVALUATOR_VERSION, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="ROUTE_ASSESSED", entity_type="route_assessment",
                           entity_id=assessment_id,
                           payload={"status": overall, "stream_category": stream_category,
                                    "profile_version_id": profile_version_id,
                                    "jurisdiction": jurisdiction,
                                    "event_ref": event_ref or ""})
    return {
        "assessment_id": assessment_id, "profile_version_id": profile_version_id,
        "profile_id": profile["id"], "status": overall,
        "meaning": ("Assessment of recorded evidence only. This is not a "
                    "discharge permission, consent or filing."),
        "dimensions": dimensions, "reasons": all_reasons,
        "instruments": instrument_states,
        "event_ref": event_ref or "",
        "supports": {d: [s["mode"] for s in info["supports"]]
                     for d, info in dimensions.items()},
        "refused_dimensions": refused_dims,
        "jurisdiction": jurisdiction or (
            version["jurisdiction"] if "jurisdiction" in version.keys() else ""),
        "evaluator_version": EVALUATOR_VERSION, "assessed_at": now_iso(),
        "eligibility": eligibility_for(store, profile_version_id),
    }


def list_assessments(store: Store, actor: Actor, profile_version_id):
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    _profile_or_404(store, actor, version["profile_id"])
    rows = store.q("SELECT * FROM route_assessments WHERE profile_version_id=?"
                   " ORDER BY created_at, rowid", (profile_version_id,))
    return [dict(r) for r in rows]


# ------------------------------------------------------------------- CLI ----
def instrument_snapshot(store: Store, actor: Actor, profile_version_id,
                        stream_category="") -> dict:
    """What the pilot has on file for one profile version, and what each
    instrument is worth: scope on eight dimensions, validity, transition."""
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    now = now_dt()
    rows = list_instruments(store, actor, profile_version_id)
    states = []
    for inst in rows:
        findings = [dict(r) for r in store.q(
            "SELECT * FROM scope_findings WHERE instrument_id=? "
            "ORDER BY created_at, rowid", (inst["id"],))]
        state, reason = _validity_ok(inst, findings, now)
        ok, codes = instrument_scope_check(inst, profile, version,
                                            stream_category=stream_category)
        states.append({
            "instrument_id": inst["id"],
            "instrument_type": inst["instrument_type"],
            "issuer_ref": inst["issuer_ref"],
            "source_ref": inst["source_ref"],
            "status": inst["instrument_status"],
            "validity": {"state": state, "reason": reason},
            "printed_valid_from": inst["printed_valid_from"],
            "printed_valid_to": inst["printed_valid_to"],
            "scope_ok": ok, "scope_reasons": codes,
            "transition_state": inst["transition_state"],
            "transition_ref": inst["transition_ref"],
            "determinations": [f["basis_ref"] for f in findings
                               if f["basis_kind"] == "documented_determination"],
        })
    unresolved = [s for s in states
                  if s["validity"]["state"] != "ok" and s["status"] not in
                  {"cancelled", "superseded"}]
    overdue = [s for s in states if s["validity"]["reason"] ==
               "EXPIRED_SCOPE_DETERMINATION_REQUIRED"]
    return {
        "profile_version_id": profile_version_id,
        "profile_id": profile["id"],
        "jurisdiction": version["jurisdiction"] or "",
        "instruments": states,
        "unresolved_count": len(unresolved),
        "awaiting_determination": [s["instrument_id"] for s in overdue],
        "state": ("DETERMINATION_REQUIRED" if unresolved else "SCOPE_RECORDED"),
    }


def _cli(argv=None) -> int:  # pragma: no cover - exercised by the CLI tests
    import argparse
    import sys

    from .auth import actor_from_token, create_session
    from .db import Store as _Store
    from .seed import MEERA, UTIL_ORG, seed_demo

    parser = argparse.ArgumentParser(prog="python3 -m app.authority")
    parser.add_argument("command", nargs="?",
                        choices=["scope", "instruments", "determine", "cancel",
                                 "history"], default="scope")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--profile-version", default=None)
    parser.add_argument("--stream", default="INDUSTRIAL_COMMISSIONING")
    parser.add_argument("--event-ref", default="")
    parser.add_argument("--basis-ref", default="")
    parser.add_argument("--transition-ref", default="")
    parser.add_argument("--obligation", default="site")
    parser.add_argument("--person", default=MEERA)
    parser.add_argument("--org", default=UTIL_ORG)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    store = _Store(args.db)
    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)
    try:
        session = create_session(store, person_id=args.person,
                                 acting_org_id=args.org, mfa_verified=True)
        actor = actor_from_token(store, session["token"])
    except ApiError:
        print("The demo identities are not seeded in this database; run "
              "python3 -m app.seed first.", file=sys.stderr)
        return 2
    try:
        if not args.profile_version:
            vid, _pid = current_profile(store, actor)
        else:
            vid = args.profile_version
        if args.command == "instruments":
            out = instrument_snapshot(store, actor, vid,
                                      stream_category=args.stream)
        elif args.command == "scope":
            out = evaluate(store, actor, profile_version_id=vid,
                           stream_category=args.stream,
                           event_ref=args.event_ref)
        elif args.command == "determine":
            out = record_scope_determination(
                store, actor, profile_version_id=vid,
                instrument_id=args.target or "", basis_ref=args.basis_ref,
                obligation=args.obligation, transition_ref=args.transition_ref)
        elif args.command == "cancel":
            out = cancel_instrument(store, actor, args.target or "",
                                    basis_ref=args.basis_ref)
        else:
            out = instrument_chain(store, actor, args.target or "")
    except ApiError as error:
        print(f"REFUSED {error.code}: {error.message}", file=sys.stderr)
        return 2
    if args.command == "instruments":
        code = 0 if out["state"] == "SCOPE_RECORDED" else 3
    elif args.command == "scope":
        code = 0 if out["status"] == "REQUIREMENTS_RECORDED" else 3
    else:
        code = 0
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return code
    if args.command == "history":
        print(f"instrument {out['instrument_id']}")
        for item in out["predecessors"]:
            print(f"  replaced {item['id']} {item['printed_valid_from']} - "
                  f"{item['printed_valid_to']}")
        print(f"  current  {out['current']['id']} "
              f"{out['current']['printed_valid_from']} - "
              f"{out['current']['printed_valid_to']}")
        for item in out["successors"]:
            print(f"  replaced by {item['id']} {item['printed_valid_from']} - "
                  f"{item['printed_valid_to']}")
        return 0
    if args.command in {"determine", "cancel"}:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "instruments":
        print(f"profile version {out['profile_version_id']} "
              f"(jurisdiction {out['jurisdiction'] or 'unstated'})")
        for item in out["instruments"]:
            print(f"  {item['instrument_id']} {item['instrument_type']:<22} "
                  f"{item['status']:<10} {item['validity']['reason']:<40} "
                  f"printed {item['printed_valid_from']} to "
                  f"{item['printed_valid_to']}")
            if item["scope_reasons"]:
                print(f"      scope: {', '.join(item['scope_reasons'])}")
            if item["determinations"]:
                print(f"      determinations: {len(item['determinations'])}")
        print("result:", out["state"],
              f"({out['unresolved_count']} instrument(s) not established)")
        return 0 if out["state"] == "SCOPE_RECORDED" else 3
    print(f"status: {out['status']}"
          + (f"  (event {out['event_ref']})" if out.get("event_ref") else ""))
    for dim, info in out["dimensions"].items():
        supports = ", ".join(s["mode"] for s in info.get("supports", []))
        print(f"  {dim:<12} {info['outcome']:<10} {info['mode'] or '':<22} "
              f"supports: {supports or 'none'}")
    for reason in out["reasons"]:
        print(f"  reason {reason['code']}"
              + (f" ({reason['dimension']})" if reason.get("dimension") else ""))
    print("meaning:", out["meaning"])
    return 0 if out["status"] == "REQUIREMENTS_RECORDED" else 3


def current_profile(store: Store, actor: Actor):
    """The pilot's only profile and its current version (or the first)."""
    row = store.q1("SELECT * FROM authority_profiles ORDER BY created_at, rowid LIMIT 1")
    if not row:
        raise concealed_not_found()
    accessible_project_or_404(store, actor, row["project_id"])
    cur = current_version(store, row["id"])
    return (cur["id"] if cur else None), row["id"]


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
