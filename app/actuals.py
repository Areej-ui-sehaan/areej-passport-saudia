"""PR-20 Execution actuals and PR-21 Reconciliation / closeout.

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
from .quantities import parse_volume, litres_to_str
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


def _parse_amount(raw, unit="L", field="quantity") -> tuple[Decimal, str, str]:
    if raw is None or str(raw).strip() == "":
        raise missing_basis(field)
    text = str(raw).strip()
    if any(c.isalpha() for c in text):
        vol = parse_volume(text)
        if vol.is_rate or vol.litres is None:
            raise validation(f"{field} cannot be a rate unit.", field=field)
        return vol.litres, vol.raw, vol.unit
    vol = parse_volume(f"{text} {unit or 'L'}")
    if vol.is_rate or vol.litres is None:
        raise validation(f"{field} cannot be a rate unit.", field=field)
    return vol.litres, vol.raw, vol.unit


def _optional_amount(raw, field):
    if raw is None or str(raw).strip() == "":
        return None
    litres, _, _ = _parse_amount(raw, field=field)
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
    return out


def _superseded_ids(store: Store, batch_id) -> set:
    return {r["correction_of_id"] for r in store.q(
        "SELECT correction_of_id FROM execution_reports WHERE batch_id=? "
        "AND correction_of_id IS NOT NULL", (batch_id,))}


def _effective_executions(store: Store, batch_id) -> list:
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
                litres, _, _ = _parse_amount(raw, field="quantity_basis")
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
    litres, raw_text, unit_used = _parse_amount(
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
            "incident_review_status,reported_by_person,reported_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (exec_id, batch_id, revision_id, batch["project_id"], route or bucket_norm,
             bucket_norm, direction, iso_z(started), iso_z(ended) if ended else None,
             raw_text, litres_to_str(litres), unit_used, quantity_basis or "",
             operator_ref or "", operator_person_id, operator_org_id,
             receiving_point or "", source_ref, deviations_text or "",
             cited_id, json.dumps(flags, sort_keys=True),
             "required" if flags else "not_required",
             actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="MOVEMENT_REPORTED", entity_type="execution_report",
                           entity_id=exec_id,
                           payload={"bucket": bucket_norm,
                                    "quantity_litres": litres_to_str(litres),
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
    litres, raw_text, unit_used = _parse_amount(
        quantity_raw if quantity_raw is not None else
        (quantity_litres if quantity_litres is not None else
         f"{old['quantity_litres']} {old['unit']}"), unit=unit)
    started_raw = started_at or old["started_at"]
    started, ended = _parse_window(started_raw, ended_at or old["ended_at"])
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
            "reported_by_person,reported_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
             actor.person_id, actor.acting_org_id, now_iso()))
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


# ------------------------------------------------------------------ closeout
def _classify_consignment(cons) -> str:
    basis = (cons.get("movement_basis") or "") + " " + (cons.get("dispatch_ref") or "")
    return "NETWORK" if "NETWORK" in basis.upper() else "OFF_SITE"


def _transport_buckets(store: Store, batch_id) -> dict:
    out = {"NETWORK": {"accepted": Decimal(0), "returned": Decimal(0),
                       "rejected": Decimal(0), "declared": Decimal(0),
                       "in_transit": Decimal(0), "receipt_refs": set(),
                       "dispatch_refs": set(), "receipt_count": 0},
           "OFF_SITE": {"accepted": Decimal(0), "returned": Decimal(0),
                        "rejected": Decimal(0), "declared": Decimal(0),
                        "in_transit": Decimal(0), "receipt_refs": set(),
                        "dispatch_refs": set(), "receipt_count": 0}}
    for c in store.q("SELECT * FROM consignments WHERE batch_id=?", (batch_id,)):
        cls = _classify_consignment(dict(c))
        b = out[cls]
        declared = Decimal(c["declared_litres"])
        b["declared"] += declared
        b["dispatch_refs"].add(c["dispatch_ref"])
        acc = ret = rej = Decimal(0)
        for r in store.q("SELECT * FROM consignment_receipts WHERE consignment_id=?",
                         (c["id"],)):
            acc += Decimal(r["accepted_litres"]); ret += Decimal(r["returned_litres"])
            rej += Decimal(r["rejected_litres"])
            b["receipt_refs"].add(r["receipt_ref"]); b["receipt_count"] += 1
        b["accepted"] += acc; b["returned"] += ret; b["rejected"] += rej
        b["in_transit"] += max(declared - (acc + ret + rej), Decimal(0))
    return out


def _closeout_or_404(store: Store, closeout_id) -> dict:
    row = store.q1("SELECT * FROM closeout_runs WHERE id=?", (closeout_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _public_closeout(row: dict) -> dict:
    out = dict(row)
    out["counts_as_complete"] = bool(out["counts_as_complete"])
    out["retained_inferred"] = bool(out["retained_inferred"])
    out["blockers"] = json.loads(out.pop("blockers_json") or "[]")
    out["warnings"] = json.loads(out.pop("warnings_json") or "[]")
    out["buckets"] = json.loads(out.pop("buckets_json") or "{}")
    return out


def create_closeout(store: Store, actor: Actor, batch_id, *, revision_id=None,
                    tolerance_litres_raw=None, tolerance_litres=None,
                    tolerance_percent=None, tolerance_basis_ref="",
                    retained_observed_litres_raw=None, retained_source_ref="",
                    documented_change_litres_raw=None, documented_change_basis_ref="",
                    exception_close=False, exception_procedure_ref="",
                    exception_reason="", exception_accepted_by_person=None) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "closeout_exception" if exception_close else "closeout_run",
                      project_id=batch["project_id"])
    if not tolerance_basis_ref or not str(tolerance_basis_ref).strip():
        raise missing_basis("tolerance_basis_ref (authorised tolerance basis)")
    if exception_close and not exception_procedure_ref:
        raise missing_basis("exception_procedure_ref (approved procedure)")
    opening = Decimal(batch["opening_litres"]) if batch.get("opening_litres") is not None else None
    if tolerance_percent is not None:
        if opening is None:
            raise missing_basis("opening volume for percentage tolerance")
        pct = Decimal(str(tolerance_percent).replace(",", ""))
        if pct < 0:
            raise validation("tolerance_percent cannot be negative.")
        tolerance = opening * pct / Decimal(100)
    else:
        tol_raw = tolerance_litres_raw if tolerance_litres_raw is not None else tolerance_litres
        if tol_raw is None or str(tol_raw).strip() == "":
            # A stated zero tolerance is legitimate; absence is not.
            raise missing_basis("tolerance_litres (or tolerance_percent)")
        tolerance, _, _ = _parse_amount(tol_raw, field="tolerance_litres")

    buckets_t = _transport_buckets(store, batch_id)
    all_refs = set()
    for b in buckets_t.values():
        all_refs |= b["receipt_refs"] | b["dispatch_refs"]
    effective = _effective_executions(store, batch_id)
    def exec_sum(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket), Decimal(0))
    def exec_unmatched(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket and r["source_ref"] not in all_refs), Decimal(0))
    def exec_matched(bucket):
        return sum((Decimal(r["quantity_litres"]) for r in effective
                    if r["bucket"] == bucket and r["source_ref"] in all_refs), Decimal(0))

    network_exec_total = exec_sum("NETWORK_MOVEMENT")
    network_unmatched = exec_unmatched("NETWORK_MOVEMENT")
    network_matched = exec_matched("NETWORK_MOVEMENT")
    offsite_exec_total = exec_sum("OFF_SITE_ACCEPTED")
    offsite_unmatched = exec_unmatched("OFF_SITE_ACCEPTED")
    offsite_matched = exec_matched("OFF_SITE_ACCEPTED")
    offsite_dispatch_unmatched = exec_unmatched("OFF_SITE_DISPATCHED")
    internal_use = exec_sum("INTERNAL_USE")
    doc_exec_net = Decimal(0)
    for r in effective:
        if r["bucket"] == "DOCUMENTED_CHANGE":
            doc_exec_net += Decimal(r["quantity_litres"]) if r["direction"] != "incoming" \
                else -Decimal(r["quantity_litres"])
    splits = sum((Decimal(r["allocated_litres"]) for r in store.q(
        "SELECT allocated_litres FROM batch_splits WHERE parent_batch_id=?", (batch_id,))),
        Decimal(0))
    input_doc = _optional_amount(documented_change_litres_raw, "documented_change_litres") or Decimal(0)
    documented_changes = splits + doc_exec_net + input_doc

    network_litres = buckets_t["NETWORK"]["accepted"] + network_unmatched
    offsite_accepted = buckets_t["OFF_SITE"]["accepted"] + offsite_unmatched
    in_transit = sum((b["in_transit"] for b in buckets_t.values()), Decimal(0)) + offsite_dispatch_unmatched
    returned = sum((b["returned"] for b in buckets_t.values()), Decimal(0))
    rejected = sum((b["rejected"] for b in buckets_t.values()), Decimal(0))

    retained_rows = [r for r in effective if r["bucket"] == "RETAINED_OBSERVED"]
    retained_override = _optional_amount(retained_observed_litres_raw, "retained_observed_litres")
    retained_observed = None
    retained_ref = retained_source_ref or ""
    if retained_override is not None:
        retained_observed = retained_override
    elif retained_rows:
        last = sorted(retained_rows, key=lambda r: (r.get("ended_at") or r["started_at"],
                                                    r["created_at"], r["id"]))[-1]
        retained_observed = Decimal(last["quantity_litres"])
        retained_ref = retained_ref or last["source_ref"] or last["id"]

    blockers: list[dict] = []
    warnings: list[dict] = []
    def block(code, message, amount=None):
        item = {"code": code, "message": message}
        if amount is not None:
            item["litres"] = litres_to_str(amount)
        blockers.append(item)

    expected_retained = None
    unexplained = None
    if opening is None:
        block("OPENING_VOLUME_UNKNOWN", "Opening stock is unknown; the balance cannot be stated.")
    else:
        expected_retained = opening - network_litres - internal_use - offsite_accepted \
            - in_transit - documented_changes
        if expected_retained < 0:
            block("NEGATIVE_RESIDUAL", "Recorded outflows exceed opening stock.", expected_retained)
    if in_transit > 0:
        block("IN_TRANSIT_UNRESOLVED", "Material remains in transit without destination evidence.", in_transit)
    if buckets_t["OFF_SITE"]["declared"] > 0 and buckets_t["OFF_SITE"]["receipt_count"] == 0:
        block("OFFSITE_DESTINATION_EVIDENCE_MISSING",
              "An off-site dispatch has no destination receipt; complete closeout is blocked.",
              buckets_t["OFF_SITE"]["declared"])
    if retained_observed is None:
        block("RETAINED_NOT_OBSERVED",
              "The retained residual is inferred, not observed; complete closeout is blocked.")
    if expected_retained is not None and retained_observed is not None:
        unexplained = expected_retained - retained_observed
        if tolerance is not None and abs(unexplained) > tolerance:
            block("UNEXPLAINED_BEYOND_TOLERANCE",
                  "Unexplained difference exceeds the authorised tolerance.", unexplained)
    if network_matched and abs(network_matched - buckets_t["NETWORK"]["accepted"]) > 0:
        block("NETWORK_CROSSCHECK_MISMATCH",
              "Network execution reports matched to transport refs disagree with the transport ledger.",
              network_matched - buckets_t["NETWORK"]["accepted"])
    if offsite_matched and abs(offsite_matched - buckets_t["OFF_SITE"]["accepted"]) > 0:
        block("OFFSITE_CROSSCHECK_MISMATCH",
              "Off-site execution reports matched to transport refs disagree with the transport ledger.",
              offsite_matched - buckets_t["OFF_SITE"]["accepted"])
    if offsite_unmatched > 0:
        warnings.append({"code": "OFFSITE_UNMATCHED_EXECUTION_REPORTS",
                         "message": "Off-site acceptance reported without a transport receipt reference.",
                         "litres": litres_to_str(offsite_unmatched)})
    if expected_retained is not None and retained_observed is not None and abs(unexplained or 0) > 0:
        warnings.append({"code": "UNEXPLAINED_WITHIN_TOLERANCE",
                         "message": "A non-zero difference sits within the authorised tolerance.",
                         "litres": litres_to_str(unexplained)})

    retained_litres = retained_observed if retained_observed is not None else expected_retained
    retained_inferred = retained_observed is None
    if exception_close:
        outcome = "EXCEPTION_CLOSED"
    elif blockers:
        outcome = "BLOCKED"
    else:
        outcome = "COMPLETE"
    counts_complete = outcome == "COMPLETE"
    buckets = {
        "network_execution_matched_litres": litres_to_str(network_matched),
        "network_execution_unmatched_litres": litres_to_str(network_unmatched),
        "network_execution_total_litres": litres_to_str(network_exec_total),
        "off_site_execution_matched_litres": litres_to_str(offsite_matched),
        "off_site_execution_unmatched_litres": litres_to_str(offsite_unmatched),
        "off_site_execution_total_litres": litres_to_str(offsite_exec_total),
        "splits_documented_litres": litres_to_str(splits),
        "documented_change_executions_litres": litres_to_str(doc_exec_net),
        "documented_change_input_litres": litres_to_str(input_doc),
        "retained_source_ref": retained_ref,
        "returned_included_in_retained_basis": True,
        "conversion_version": "quantities-v1 (canonical litres)",
        "unit_family": "volume (litres)",
    }
    digest_src = {
        "batch_id": batch_id, "opening": litres_to_str(opening),
        "network": litres_to_str(network_litres),
        "internal_use": litres_to_str(internal_use),
        "off_site_accepted": litres_to_str(offsite_accepted),
        "in_transit": litres_to_str(in_transit),
        "documented_changes": litres_to_str(documented_changes),
        "returned": litres_to_str(returned), "rejected": litres_to_str(rejected),
        "expected_retained": litres_to_str(expected_retained),
        "retained_observed": litres_to_str(retained_observed),
        "unexplained": litres_to_str(unexplained),
        "tolerance": litres_to_str(tolerance), "outcome": outcome,
        "blocker_codes": [b["code"] for b in blockers],
    }
    digest = sha256_hex(canonical_json(digest_src))
    closeout_id = new_id("CLS")
    accepted_by = (exception_accepted_by_person or actor.person_id) if exception_close else None
    accepted_org = actor.acting_org_id if exception_close else None
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO closeout_runs(id,batch_id,revision_id,project_id,outcome,"
            "counts_as_complete,opening_litres,network_litres,internal_use_litres,"
            "off_site_accepted_litres,off_site_dispatched_litres,in_transit_litres,"
            "documented_changes_litres,returned_litres,rejected_litres,"
            "expected_retained_litres,retained_observed_litres,retained_litres,"
            "retained_inferred,unexplained_litres,tolerance_litres,"
            "tolerance_basis_ref,blockers_json,warnings_json,buckets_json,"
            "exception_procedure_ref,exception_accepted_by_person,"
            "exception_accepted_by_org,exception_reason,digest,created_by_person,"
            "created_by_org,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (closeout_id, batch_id, revision_id, batch["project_id"], outcome,
             1 if counts_complete else 0, litres_to_str(opening),
             litres_to_str(network_litres), litres_to_str(internal_use),
             litres_to_str(offsite_accepted), litres_to_str(buckets_t["OFF_SITE"]["declared"]),
             litres_to_str(in_transit), litres_to_str(documented_changes),
             litres_to_str(returned), litres_to_str(rejected),
             litres_to_str(expected_retained), litres_to_str(retained_observed),
             litres_to_str(retained_litres), 1 if retained_inferred else 0,
             litres_to_str(unexplained), litres_to_str(tolerance),
             str(tolerance_basis_ref).strip(), json.dumps(blockers, sort_keys=True),
             json.dumps(warnings, sort_keys=True), json.dumps(buckets, sort_keys=True),
             exception_procedure_ref or "", accepted_by, accepted_org,
             exception_reason or "", digest, actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action=("EXCEPTION_CLOSEOUT_RECORDED" if exception_close
                                   else "CLOSEOUT_RECORDED"),
                           entity_type="closeout_run", entity_id=closeout_id,
                           payload={"outcome": outcome, "digest": digest,
                                    "blocker_codes": [b["code"] for b in blockers]})
    return get_closeout(store, actor, closeout_id)


def get_closeout(store: Store, actor: Actor, closeout_id) -> dict:
    row = _closeout_or_404(store, closeout_id)
    cases.require_batch_access(store, actor, row["batch_id"])
    return _public_closeout(row)


def list_closeouts(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    return [_public_closeout(dict(r)) for r in store.q(
        "SELECT * FROM closeout_runs WHERE batch_id=? ORDER BY created_at, rowid",
        (batch_id,))]
