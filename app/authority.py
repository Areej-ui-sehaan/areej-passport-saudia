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
from .errors import concealed_not_found, missing_basis, validation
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
EVALUATOR_VERSION = "pr1-scope-evaluator-1"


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
                   timezone_name="Asia/Kolkata", instrument_ref="",
                   effective_from=None, effective_to=None, official_channel="",
                   suspension_scope="", assets=None, change_reason="Initial profile") -> dict:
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
            "parcel_ref,phase,created_by_org,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (profile_id, project_id, str(programme).strip(), str(facility_id).strip(),
             parcel_ref or "", str(phase).strip(), actor.acting_org_id, now_iso()))
        _insert_version(conn, store, actor, profile_id, 1, receiving_point, route,
                        timezone_name, instrument_ref, eff_from, eff_to,
                        official_channel, suspension_scope,
                        change_reason or "Initial profile", version_id)
        _insert_assets(conn, profile_id, facility_id, assets or [])
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="PROFILE_CREATED",
                           entity_type="authority_profile", entity_id=profile_id,
                           payload={"programme": str(programme).strip(),
                                    "receiving_point": receiving_point})
    return get_profile(store, actor, profile_id)


def _fmt(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def _insert_version(conn, store, actor, profile_id, version_no, receiving_point, route,
                    timezone_name, instrument_ref, eff_from, eff_to, official_channel,
                    suspension_scope, change_reason, version_id):
    conn.execute(
        "INSERT INTO authority_profile_versions(id,profile_id,version_no,receiving_point,"
        "route,timezone,instrument_ref,effective_from,effective_to,official_channel,"
        "suspension_scope,change_reason,created_by_person,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (version_id, profile_id, version_no, str(receiving_point), route,
         timezone_name or "Asia/Kolkata", instrument_ref or "", _fmt(eff_from),
         _fmt(eff_to), official_channel or "", suspension_scope or "",
         change_reason, actor.person_id, now_iso()))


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
                      suspension_scope=None, change_reason, assets=None) -> dict:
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
            " effective_from, effective_to, official_channel, suspension_scope"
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
                        str(change_reason).strip(), version_id)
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
def record_instrument(store: Store, actor: Actor, *, profile_version_id,
                      issuer_ref, instrument_type, source_ref, holder_org_id=None,
                      parcel_ref="", phase="", point_ref="", stream_category="",
                      validity_mode="unknown", printed_valid_from=None,
                      printed_valid_to=None, supersedes_id=None,
                      instrument_status="recorded") -> dict:
    """Record an instrument as its RECORDER, never as its issuer (PR-38
    distinction, applied early).  Printed dates are preserved verbatim;
    a blank ``printed_valid_to`` is stored as blank - and never passes."""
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
    if instrument_status not in {"recorded", "active", "superseded", "cancelled"}:
        raise validation("instrument_status is not recognised.")
    if printed_valid_from:
        parse_date(printed_valid_from, "printed_valid_from")
    if printed_valid_to:
        parse_date(printed_valid_to, "printed_valid_to")
    instrument_id = new_id("INS")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO instruments(id,issuer_ref,instrument_type,source_ref,holder_org_id,"
            "parcel_ref,phase,point_ref,stream_category,validity_mode,printed_valid_from,"
            "printed_valid_to,supersedes_id,instrument_status,recorded_by,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (instrument_id, str(issuer_ref).strip(), instrument_type, str(source_ref).strip(),
             holder_org_id or None, parcel_ref or "", phase or "", point_ref or "",
             stream_category or "", validity_mode, printed_valid_from or None,
             printed_valid_to or None, supersedes_id or None, instrument_status,
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="INSTRUMENT_RECORDED", entity_type="instrument",
                           entity_id=instrument_id,
                           payload={"issuer_ref": str(issuer_ref).strip(),
                                    "recorder_person_id": actor.person_id,
                                    "instrument_type": instrument_type,
                                    "source_ref": str(source_ref).strip()})
    row = store.q1("SELECT * FROM instruments WHERE id=?", (instrument_id,))
    out = dict(row)
    out["recorder_is_not_issuer"] = True
    return out


def record_finding(store: Store, actor: Actor, *, profile_version_id, decision,
                   instrument_id=None, phase="", point_ref="", stream_category="",
                   basis_ref="", basis_kind="source_text", obligation="") -> dict:
    """A scope determination by an authorised reviewer.  Requires a live
    grant (or own-org authority) for ``finding_record`` at commit time."""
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
    grant = None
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
            "reviewer_grant_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (finding_id, profile_version_id, instrument_id or None, phase or "",
             point_ref or "", stream_category or "", decision, basis_ref or "",
             basis_kind or "source_text", obligation or "", actor.person_id, grant, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=profile["project_id"], actor_person_id=actor.person_id,
                           action="SCOPE_FINDING_RECORDED", entity_type="scope_finding",
                           entity_id=finding_id,
                           payload={"decision": decision, "instrument_id": instrument_id,
                                    "obligation": obligation or None})
    return dict(store.q1("SELECT * FROM scope_findings WHERE id=?", (finding_id,)))


def record_evidence_doc(store: Store, actor: Actor, *, profile_version_id, kind,
                        issuer_ref="", source_ref="", phase="", point_ref="",
                        stream_category="", verified=False) -> dict:
    version = store.q1("SELECT * FROM authority_profile_versions WHERE id=?",
                       (profile_version_id,))
    if not version:
        raise concealed_not_found()
    profile = _profile_or_404(store, actor, version["profile_id"])
    check_action(store, actor, "instrument_record", project_id=profile["project_id"])
    if kind not in EVIDENCE_KINDS:
        raise validation("kind is not recognised.", allowed=sorted(EVIDENCE_KINDS))
    doc_id = new_id("DOC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO evidence_docs(id,profile_version_id,kind,issuer_ref,source_ref,"
            "phase,point_ref,stream_category,verified,verified_by,recorded_by,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, profile_version_id, kind, issuer_ref or "", source_ref or "",
             phase or "", point_ref or "", stream_category or "",
             1 if verified else 0, actor.person_id if verified else None,
             actor.person_id, now_iso()))
    return dict(store.q1("SELECT * FROM evidence_docs WHERE id=?", (doc_id,)))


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


def _validity_ok(instrument, findings_for_instrument, now: datetime):
    """PR-33/A14.  Returns (state, reason) where state is ok|unknown|failed."""
    if instrument["instrument_status"] in {"superseded", "cancelled"}:
        return "failed", "INSTRUMENT_SUPERSEDED_OR_CANCELLED"
    if instrument["validity_mode"] == "fixed":
        if not instrument["printed_valid_to"]:
            return "unknown", "BLANK_EXPIRY_NEVER_PASSES"
        try:
            to_d = parse_date(instrument["printed_valid_to"], "printed_valid_to")
        except Exception:
            return "unknown", "PRINTED_VALIDITY_UNREADABLE"
        if now.date() > to_d:
            # Continuing validity cures an old printed date ONLY via a
            # documented scope determination - never a generic rule.
            for f in findings_for_instrument:
                if f["basis_kind"] == "documented_determination" and f["basis_ref"]:
                    return "ok", "CONTINUING_VALIDITY_DETERMINED"
            return "unknown", "EXPIRED_SCOPE_DETERMINATION_REQUIRED"
        return "ok", "WITHIN_PRINTED_VALIDITY"
    if instrument["validity_mode"] == "continuing":
        for f in findings_for_instrument:
            if f["basis_kind"] == "documented_determination" and f["basis_ref"]:
                return "ok", "CONTINUING_VALIDITY_DETERMINED"
        return "unknown", "CONTINUING_VALIDITY_DETERMINATION_REQUIRED"
    return "unknown", "VALIDITY_MODE_UNRESOLVED"


def evaluate(store: Store, actor: Actor, *, profile_version_id,
             stream_category=""):
    """PR-34: evaluate site / network / destination obligations
    independently.  A verified prohibition forces HELD overall."""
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
    instruments = {}
    for f in findings:
        if f["instrument_id"] and f["instrument_id"] not in instruments:
            row = store.q1("SELECT * FROM instruments WHERE id=?", (f["instrument_id"],))
            if row:
                instruments[row["id"]] = dict(row)

    by_instrument = {}
    for f in findings:
        by_instrument.setdefault(f["instrument_id"], []).append(f)

    dimensions = {d: {"outcome": "UNKNOWN", "mode": None, "reasons": []}
                  for d in ("site", "network", "destination")}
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
            ok_scope, scope_reasons = _scope_matches(f, profile, version, stream_category)
            if not ok_scope:
                for code in scope_reasons:
                    dimensions[dim]["reasons"].append(code)
                    all_reasons.append({"code": code, "dimension": dim, "source": f["id"],
                                        "message": f"Finding scope does not match the proposal ({code})."})
                continue
            if inst is not None:
                vstate, vreason = _validity_ok(inst, by_instrument.get(inst["id"], []), now)
                if vstate != "ok":
                    dimensions[dim]["reasons"].append(vreason)
                    all_reasons.append({"code": vreason, "dimension": dim, "source": inst["id"],
                                        "message": "Instrument validity is not established for reliance."})
                    continue
                # Instrument's own printed scope (when present) must also match.
                if inst["phase"] and inst["phase"] != profile["phase"]:
                    dimensions[dim]["reasons"].append("PHASE_MISMATCH")
                    continue
                if inst["point_ref"] and inst["point_ref"] != version["receiving_point"]:
                    dimensions[dim]["reasons"].append("POINT_MISMATCH")
                    continue
            mode = "VERIFIED_INAPPLICABLE" if f["decision"] == "verified_inapplicable" else "RECORDED_BASIS"
            satisfied_modes[dim].append(mode)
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

    # --- document-backed destination/network proofs ---
    for doc in docs:
        if not doc["verified"]:
            continue
        scoped = (doc["point_ref"] in ("", version["receiving_point"]) and
                  doc["phase"] in ("", profile["phase"]) and
                  doc["stream_category"] in ("", stream_category))
        if doc["kind"] in {"standing_basis", "event_decision"} and scoped and \
                doc["stream_category"] == stream_category and stream_category:
            dim = "destination"
            satisfied_modes[dim].append(
                "STANDING_BASIS" if doc["kind"] == "standing_basis" else "EVENT_SPECIFIC_DECISION")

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

    for dim, modes in satisfied_modes.items():
        if modes and dimensions[dim]["outcome"] != "PROHIBITED":
            if "CONFLICTING_FINDINGS" in dimensions[dim]["reasons"]:
                dimensions[dim]["outcome"] = "UNKNOWN"
            else:
                dimensions[dim]["outcome"] = "SATISFIED"
                dimensions[dim]["mode"] = modes[0]

    if prohibited:
        overall = "HELD"
    elif all(d["outcome"] == "SATISFIED" for d in dimensions.values()):
        overall = "REQUIREMENTS_RECORDED"
    else:
        overall = "REVIEW_REQUIRED"
        for name, d in dimensions.items():
            if d["outcome"] == "UNKNOWN" and not d["reasons"]:
                d["reasons"].append(f"{name.upper()}_BASIS_MISSING")
                all_reasons.append({"code": f"{name.upper()}_BASIS_MISSING", "dimension": name,
                                    "message": f"No recorded basis proves the {name} obligation."})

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
                                    "profile_version_id": profile_version_id})
    return {
        "assessment_id": assessment_id, "profile_version_id": profile_version_id,
        "profile_id": profile["id"], "status": overall,
        "meaning": ("Assessment of recorded evidence only. This is not a "
                    "discharge permission, consent or filing."),
        "dimensions": dimensions, "reasons": all_reasons,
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
