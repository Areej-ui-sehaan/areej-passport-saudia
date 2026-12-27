"""PR-20 Execution actuals.  (PR-21 closeout lives in app/closeout.py
since ADR 26.)

Factual reports are accepted even with no (or an expired) authorisation:
flags and incident review record the exception, never a manufactured
approval.  Closeout runs are immutable snapshots balancing opening stock
against network movements, off-site accepted/in-transit amounts from the
transport ledger, internal use, documented changes and the retained
residual against an explicit authorised tolerance basis.  Amounts already
counted in the transport ledger (matched by dispatch/receipt reference)
are cross-checked, not double-counted.  ``EXCEPTION_CLOSED`` is available
only under an approved procedure and never counts as complete.
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

from . import auth, cases, holds as holdsvc, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .quantities import (parse_volume, litres_to_str, quantity_view,
                         render_ist, reporting_window)
from .util import new_id, now_dt, now_iso, parse_instant, iso_z, canonical_json, sha256_hex

BUCKETS = {
    "network": "NETWORK_MOVEMENT", "network_movement": "NETWORK_MOVEMENT",
    "NETWORK_MOVEMENT": "NETWORK_MOVEMENT", "network_discharge": "NETWORK_MOVEMENT",
    "off_site_accepted": "OFF_SITE_ACCEPTED", "OFF_SITE_ACCEPTED": "OFF_SITE_ACCEPTED",
    "offsite_accepted": "OFF_SITE_ACCEPTED", "destination_acceptance": "OFF_SITE_ACCEPTED",
    "off_site_dispatched": "OFF_SITE_DISPATCHED", "OFF_SITE_DISPATCHED": "OFF_SITE_DISPATCHED",
    "offsite_dispatched": "OFF_SITE_DISPATCHED", "dispatched": "OFF_SITE_DISPATCHED",
    "internal_use": "INTERNAL_USE", "INTERNAL_USE": "INTERNAL_USE",
    "internal_reuse": "INTERNAL_USE", "reuse": "INTERNAL_USE",
    "retained": "RETAINED_OBSERVED", "retained_observed": "RETAINED_OBSERVED",
    "RETAINED_OBSERVED": "RETAINED_OBSERVED", "residual_observed": "RETAINED_OBSERVED",
    "documented_change": "DOCUMENTED_CHANGE", "DOCUMENTED_CHANGE": "DOCUMENTED_CHANGE",
    "adjustment": "DOCUMENTED_CHANGE",
    "other": "OTHER", "OTHER": "OTHER",
}
EXTERNAL_BUCKETS = {"NETWORK_MOVEMENT", "OFF_SITE_ACCEPTED", "OFF_SITE_DISPATCHED"}
DIRECTIONS = {"observation", "outgoing", "incoming"}


def parse_amount(raw, unit="L", field="quantity") -> tuple[Decimal, str, str]:
    if raw is None or str(raw).strip() == "":
        raise missing_basis(field)
    text = str(raw).strip()
    if any(c.isalpha() for c in text):
        vol = parse_volume(text)
        if vol.is_rate or vol.litres is None:
            raise validation(
                f"{field} cannot be a rate unit; a daily rate is not a quantity.",
                code="RATE_IS_NOT_A_QUANTITY", field=field,
                raw=text, rate_unit=vol.unit,
                interval_required_for_a_rate=True)
        return vol.litres, vol.raw, vol.unit
    vol = parse_volume(f"{text} {unit or 'L'}")
    if vol.is_rate or vol.litres is None:
        raise validation(
            f"{field} cannot be a rate unit; a daily rate is not a quantity.",
            code="RATE_IS_NOT_A_QUANTITY", field=field,
            raw=text, rate_unit=vol.unit,
            interval_required_for_a_rate=True)
    return vol.litres, vol.raw, vol.unit


def optional_amount(raw, field):
    if raw is None or str(raw).strip() == "":
        return None
    litres, _, _ = parse_amount(raw, field=field)
    return litres


def _parse_window(started_raw, ended_raw):
    """Reported activity window (ADR 25): date-only bounds are whole
    days (ADR 21 helper); future-dated actuals are plans, not facts, and
    refuse.  A date-only `ended_at` is an exclusive whole-day sentinel,
    so the future guard applies to instant-form ends only."""
    started = holdsvc._bound_instant(started_raw, "started_at")
    if started is None:
        raise missing_basis("started_at")
    ended = holdsvc._bound_instant(ended_raw, "ended_at", is_end=True)
    if ended and ended < started:
        raise validation("ended_at must not precede started_at.")
    horizon = now_dt() + timedelta(seconds=60)
    if started > horizon:
        raise validation("started_at is in the future; execution reports "
                         "record reported activity, not plans.",
                         code="EXECUTION_IN_FUTURE", field="started_at")
    if ended and ended > horizon and "T" in str(ended_raw):
        raise validation("ended_at is in the future; execution reports "
                         "record reported activity, not plans.",
                         code="EXECUTION_IN_FUTURE", field="ended_at")
    return started, ended


def _execution_or_404(store: Store, execution_id) -> dict:
    row = store.q1("SELECT * FROM execution_reports WHERE id=?", (execution_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _public_execution(row: dict) -> dict:
    out = dict(row)
    out["flags"] = json.loads(out.pop("flags_json") or "[]")
    out["exception"] = bool(out["flags"])
    # PR-35/A16: the original text and its Indian grouping stay beside the
    # canonical litres; the instants are rendered in IST from the stored UTC.
    out["quantity"] = quantity_view(out.get("quantity_litres"),
                                    raw=out.get("quantity_raw"),
                                    unit=out.get("unit") or "L")
    for field in ("started_at", "ended_at", "created_at"):
        value = out.get(field)
        out[f"{field}_ist"] = render_ist(value) if value else None
    window = reporting_window(out["started_at"]) if out.get("started_at") else None
    out["reporting_window"] = {
        "day": out.get("reporting_day") or (window["day"] if window else None),
        "label": window["label"] if window else None,
        "start_utc": out.get("window_start_utc") or (window["start_utc"] if window else None),
        "end_utc": out.get("window_end_utc") or (window["end_utc"] if window else None),
        "start_hour": out.get("window_start_hour", 0),
        "time_zone": "Asia/Kolkata",
    }
    if out.get("ended_at") and out.get("started_at"):
        out["reporting_window"]["crosses_local_day"] = (
            reporting_window(out["ended_at"])["day"] != reporting_window(out["started_at"])["day"])
    return out


def _superseded_ids(store: Store, batch_id) -> set:
    return {r["correction_of_id"] for r in store.q(
        "SELECT correction_of_id FROM execution_reports WHERE batch_id=? "
        "AND correction_of_id IS NOT NULL", (batch_id,))}


def effective_executions(store: Store, batch_id) -> list:
    gone = _superseded_ids(store, batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM execution_reports WHERE batch_id=? "
        "ORDER BY started_at, created_at, rowid",
        (batch_id,)) if r["id"] not in gone]


def _selected_decision(store: Store, batch_id, revision_id, relied_decision_id):
    """(cover, cited_id) — ADR 25.  Cover is the verified authorisation
    flags may rely on; cited_id is the decision the reporter named.  A
    citation is stored as a fact, but only a verified authorisation
    earns cover — an unverified or non-authorising citation flags
    WITHOUT_AUTHORISATION instead of manufacturing approval.  Uncited
    reports auto-pick only within their own revision (exact revision,
    §08/§09)."""
    if relied_decision_id:
        row = store.q1("SELECT * FROM decisions WHERE id=?", (relied_decision_id,))
        if not row:
            raise concealed_not_found()
        rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?",
                       (row["revision_id"],))
        if not rev or rev["batch_id"] != batch_id:
            raise validation("relied_decision_id belongs to a different batch.",
                             code="DECISION_BATCH_MISMATCH")
        row = dict(row)
        cover = row if (row["verification_status"] == "verified"
                        and row["is_authorisation"]) else None
        return cover, row["id"]
    rows = [dict(r) for r in store.q(
        "SELECT d.* FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.revision_id=? AND d.is_authorisation=1 "
        "AND d.verification_status='verified' "
        "ORDER BY d.verified_at DESC, d.rowid DESC",
        (batch_id, revision_id or ""))]
    cover = rows[0] if rows else None
    return cover, (cover["id"] if cover else None)


def _decision_cap(store: Store, decision, revision_id):
    if decision:
        raw = decision.get("quantity_basis")
        if raw and str(raw).strip():
            try:
                litres, _, _ = parse_amount(raw, field="quantity_basis")
                return litres
            except Exception:
                pass
    if revision_id:
        q = store.q1("SELECT requested_litres FROM batch_quantities WHERE revision_id=?",
                     (revision_id,))
        if q and q["requested_litres"]:
            try:
                return Decimal(q["requested_litres"])
            except Exception:
                return None
    return None


def _compute_flags(store: Store, batch, *, revision_id, bucket, started, ended,
                   litres, decision, exclude_id=None) -> list:
    flags: list[str] = []
    if bucket not in EXTERNAL_BUCKETS:
        return flags
    if decision is None:
        flags.append("WITHOUT_AUTHORISATION")
    else:
        eff_from = parse_instant(decision["effective_from"], "effective_from") \
            if decision.get("effective_from") else None
        eff_to = parse_instant(decision["effective_to"], "effective_to") \
            if decision.get("effective_to") else None
        end_ref = ended or started
        if eff_from and started < eff_from:
            flags.append("BEFORE_AUTHORISED_WINDOW")
        if eff_to and end_ref >= eff_to:
            flags.append("OUTSIDE_AUTHORISED_WINDOW")
            if started >= eff_to:
                flags.append("AFTER_EXPIRY")
        cap = _decision_cap(store, decision, revision_id)
        if cap is not None:
            prior = Decimal(0)
            gone = _superseded_ids(store, batch["id"])
            for er in store.q("SELECT * FROM execution_reports WHERE batch_id=?",
                              (batch["id"],)):
                if er["bucket"] in EXTERNAL_BUCKETS and er["id"] not in gone \
                        and er["id"] != exclude_id:
                    prior += Decimal(er["quantity_litres"])
            if prior + litres > cap:
                flags.append("EXCEEDS_AUTHORISED_QUANTITY")
    covering = holdsvc.covering_holds(store, batch, revision_id=revision_id, at=started)
    if covering:
        flags.append("DURING_HOLD")
    return sorted(set(flags))


def record_execution_report(store: Store, actor: Actor, *, batch_id, revision_id=None,
                            route="", bucket, started_at, ended_at=None,
                            quantity_raw=None, quantity_litres=None, unit="L",
                            quantity_basis="", operator_ref="", operator_person_id=None,
                            operator_org_id=None, receiving_point="", source_ref="",
                            deviations_text="", relied_decision_id=None,
                            direction="observation") -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "execution_report", project_id=batch["project_id"])
    bucket_norm = BUCKETS.get(str(bucket or "").strip())
    if bucket_norm is None:
        raise validation("bucket is not recognised.", allowed=sorted(set(BUCKETS.values())))
    direction = (direction or "observation").strip().lower()
    if direction not in DIRECTIONS:
        raise validation("direction must be observation, outgoing or incoming.")
    auth.resolve_party_refs(store, operator_person_id, operator_org_id,
                            person_field="operator_person_id",
                            org_field="operator_org_id")
    litres, raw_text, unit_used = parse_amount(
        quantity_raw if quantity_raw is not None else quantity_litres, unit=unit)
    if litres < 0:
        raise validation("quantity cannot be negative.", field="quantity")
    started, ended = _parse_window(started_at, ended_at)
    if revision_id:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=? AND batch_id=?",
                       (revision_id, batch_id))
        if not rev:
            raise concealed_not_found()
    else:
        rev = store.q1("SELECT id FROM batch_revisions WHERE batch_id=? "
                       "ORDER BY revision_no DESC LIMIT 1", (batch_id,))
        revision_id = rev["id"] if rev else None
    source_ref = str(source_ref or "").strip()
    if source_ref:
        existing = store.q1("SELECT * FROM execution_reports WHERE batch_id=? AND source_ref=? "
                            "ORDER BY created_at, rowid LIMIT 1", (batch_id, source_ref))
        if existing:
            same = (Decimal(existing["quantity_litres"]) == litres
                    and existing["bucket"] == bucket_norm
                    and existing["started_at"] == iso_z(started)
                    and existing["ended_at"] == (iso_z(ended) if ended else None)
                    and existing["direction"] == direction
                    and existing["receiving_point"] == (receiving_point or "")
                    and existing["deviations_text"] == (deviations_text or ""))
            if same:
                out = _public_execution(dict(existing))
                out["duplicate"] = True
                return out
            raise validation("This source record was already reported with different facts.",
                             code="EXECUTION_SOURCE_CONFLICT",
                             existing_execution_id=existing["id"])
    # PR-35: the report belongs to a local (IST) reporting window, computed once
    # and stored, so a 00:10 IST receipt is never filed under the UTC date.
    window = reporting_window(started)
    decision, cited_id = _selected_decision(store, batch_id, revision_id, relied_decision_id)
    flags = _compute_flags(store, batch, revision_id=revision_id, bucket=bucket_norm,
                           started=started, ended=ended, litres=litres, decision=decision)
    exec_id = new_id("EXE")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO execution_reports(id,batch_id,revision_id,project_id,route,"
            "bucket,direction,started_at,ended_at,quantity_raw,quantity_litres,unit,"
            "quantity_basis,operator_ref,operator_person_id,operator_org_id,"
            "receiving_point,source_ref,deviations_text,relied_decision_id,flags_json,"
            "incident_review_status,reported_by_person,reported_by_org,created_at,"
            "reporting_day,window_start_utc,window_end_utc,window_start_hour) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (exec_id, batch_id, revision_id, batch["project_id"], route or bucket_norm,
             bucket_norm, direction, iso_z(started), iso_z(ended) if ended else None,
             raw_text, litres_to_str(litres), unit_used, quantity_basis or "",
             operator_ref or "", operator_person_id, operator_org_id,
             receiving_point or "", source_ref, deviations_text or "",
             cited_id, json.dumps(flags, sort_keys=True),
             "required" if flags else "not_required",
             actor.person_id, actor.acting_org_id, now_iso(),
             window["day"], window["start_utc"], window["end_utc"],
             window["start_hour"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="MOVEMENT_REPORTED", entity_type="execution_report",
                           entity_id=exec_id,
                           payload={"bucket": bucket_norm,
                                    "quantity_litres": litres_to_str(litres),
                                    "quantity_raw": raw_text,
                                    "reporting_day": window["day"],
                                    "source_ref": source_ref, "flags": flags,
                                    "incident_review_required": bool(flags)})
    out = get_execution_report(store, actor, exec_id)
    out["duplicate"] = False
    return out


def get_execution_report(store: Store, actor: Actor, execution_id) -> dict:
    row = _execution_or_404(store, execution_id)
    cases.require_batch_access(store, actor, row["batch_id"])
    return _public_execution(row)


def list_execution_reports(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_execution(dict(r)) for r in store.q(
        "SELECT * FROM execution_reports WHERE batch_id=? "
        "ORDER BY started_at, created_at, rowid",
        (batch_id,))]


def amend_execution_report(store: Store, actor: Actor, execution_id, *,
                           quantity_raw=None, quantity_litres=None, unit="L",
                           started_at=None, ended_at=None, source_ref="",
                           deviations_text="", quantity_basis="", operator_ref="",
                           receiving_point="", route="", bucket=None,
                           direction=None) -> dict:
    """A correction is a successor report; the original stays readable.
    Amending a report on a closed batch creates a dispute linked to the
    retained closeout (PR-23) rather than rewriting it."""
    old = _execution_or_404(store, execution_id)
    batch = cases.require_batch_access(store, actor, old["batch_id"])
    auth.check_action(store, actor, "execution_report", project_id=batch["project_id"])
    new_bucket = BUCKETS.get(str(bucket).strip(), old["bucket"]) if bucket else old["bucket"]
    litres, raw_text, unit_used = parse_amount(
        quantity_raw if quantity_raw is not None else
        (quantity_litres if quantity_litres is not None else
         f"{old['quantity_litres']} {old['unit']}"), unit=unit)
    started_raw = started_at or old["started_at"]
    started, ended = _parse_window(started_raw, ended_at or old["ended_at"])
    window = reporting_window(started)
    decision, cited_id = _selected_decision(store, old["batch_id"], old.get("revision_id"), None)
    flags = _compute_flags(store, batch, revision_id=old.get("revision_id"),
                           bucket=new_bucket, started=started, ended=ended,
                           litres=litres, decision=decision, exclude_id=old["id"])
    new_id_value = new_id("EXE")
    explicit_source = str(source_ref or "").strip()
    if explicit_source:
        amend_source = explicit_source
    elif old["source_ref"]:
        amend_source = f"{old['source_ref']}#amendment-{new_id_value}"
    else:
        amend_source = ""
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO execution_reports(id,batch_id,revision_id,project_id,"
            "correction_of_id,supersedes_id,route,bucket,direction,started_at,ended_at,"
            "quantity_raw,quantity_litres,unit,quantity_basis,operator_ref,"
            "operator_person_id,operator_org_id,receiving_point,source_ref,"
            "deviations_text,relied_decision_id,flags_json,incident_review_status,"
            "reported_by_person,reported_by_org,created_at,reporting_day,"
            "window_start_utc,window_end_utc,window_start_hour) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id_value, old["batch_id"], old.get("revision_id"), batch["project_id"],
             old["id"], old["id"], route or old["route"], new_bucket,
             direction or old["direction"], iso_z(started),
             iso_z(ended) if ended else None, raw_text, litres_to_str(litres), unit_used,
             quantity_basis or old["quantity_basis"],
             operator_ref or old["operator_ref"], old["operator_person_id"], old["operator_org_id"],
             receiving_point or old["receiving_point"], amend_source,
             deviations_text or old["deviations_text"],
             cited_id, json.dumps(flags, sort_keys=True),
             "required" if flags else "not_required",
             actor.person_id, actor.acting_org_id, now_iso(),
             window["day"], window["start_utc"], window["end_utc"],
             window["start_hour"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="EXECUTION_REPORT_AMENDED", entity_type="execution_report",
                           entity_id=new_id_value,
                           payload={"corrects": old["id"], "flags": flags})
    out = get_execution_report(store, actor, new_id_value)
    latest_closeout = store.q1("SELECT * FROM closeout_runs WHERE batch_id=? "
                               "ORDER BY created_at DESC, rowid DESC LIMIT 1", (old["batch_id"],))
    out["reopened_closeout"] = False
    if latest_closeout and latest_closeout["outcome"] in {"COMPLETE", "EXCEPTION_CLOSED"}:
        from . import disputes as disputesvc
        dispute = disputesvc.create_dispute(
            store, actor, batch_id=old["batch_id"], revision_id=old.get("revision_id"),
            target_type="execution_report", target_id=new_id_value,
            challenger_person_id=actor.person_id, challenger_org_id=actor.acting_org_id,
            counterstatement=(f"Report {old['id']} amended by {new_id_value} after "
                              f"closeout {latest_closeout['id']} (fictional)."),
            evidence_refs=[amend_source] if amend_source else [],
            closeout_run_id=latest_closeout["id"])
        out["reopened_closeout"] = True
        out["dispute_id"] = dispute["id"]
        out["retained_closeout_id"] = latest_closeout["id"]
    return out


def record_incident_review(store: Store, actor: Actor, execution_id, *, outcome_ref,
                           note="") -> dict:
    row = _execution_or_404(store, execution_id)
    batch = cases.require_batch_access(store, actor, row["batch_id"])
    auth.check_action(store, actor, "execution_report", project_id=batch["project_id"])
    if not outcome_ref or not str(outcome_ref).strip():
        raise missing_basis("outcome_ref")
    if row["incident_review_status"] == "reviewed":
        raise validation("This incident review was already recorded; its "
                         "attribution is preserved.",
                         code="INCIDENT_REVIEW_ALREADY_RECORDED",
                         execution_id=execution_id)
    if not json.loads(row["flags_json"] or "[]"):
        raise validation("This report carries no exception flags; no "
                         "incident review is required.",
                         code="INCIDENT_REVIEW_NOT_REQUIRED",
                         execution_id=execution_id)
    if actor.person_id == row["reported_by_person"]:
        raise ApiError(403, "REVIEWER_IS_REPORTER",
                       "The reporter cannot record the incident review of "
                       "their own report; an independent authorised person "
                       "must review it.",
                       next_actions=["ASK_INDEPENDENT_REVIEWER"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE execution_reports SET incident_review_status='reviewed', "
            "incident_review_ref=?, incident_review_by_person=?, incident_review_at=? "
            "WHERE id=?",
            (str(outcome_ref).strip(), actor.person_id, now_iso(), execution_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="INCIDENT_REVIEW_RECORDED", entity_type="execution_report",
                           entity_id=execution_id,
                           payload={"incident_review_ref": str(outcome_ref).strip(),
                                    "note": note or ""})
    return get_execution_report(store, actor, execution_id)
