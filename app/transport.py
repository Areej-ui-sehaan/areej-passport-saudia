"""PR-36 Transport reconciliation.

Authoritative identity (PRD section 09 / A17):

    site_balance = opening - SUM(accepted)        (over all receipts)
    in_transit   = declared - (accepted + returned + rejected)   per trip

Returns and rejections are excluded from `accepted` because that material did
not permanently leave the site/batch: in the A17 example a 7 kL trip accepted
at 6.8 kL with 0.2 kL returned, together with a 4.5 kL network delivery,
reconciles a 12 kL opening to a 0.7 kL site balance
(4.5 + 6.8 + 0.7 = 12).  Receipts are idempotent by (consignment, receipt_ref):
a replayed slip adds nothing, and a conflicting replay is refused.  Waste
documents are recorded separately and never enter the volume identity, so they
cannot double-count.  See docs/what-and-why/04-transport-reconciliation.md.
"""
from __future__ import annotations

from decimal import Decimal

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .quantities import parse_volume, litres_to_str
from .util import new_id, now_iso, parse_instant, iso_z


def _parse_amount(raw, field, default="0 L") -> Decimal:
    text = default if raw is None or str(raw).strip() == "" else str(raw)
    vol = parse_volume(text)
    if vol.is_rate or vol.litres is None:
        raise validation(f"{field} cannot be a rate unit.", field=field)
    if vol.litres < 0:
        raise validation(f"{field} cannot be negative.", field=field)
    return vol.litres


def _consignment_or_404(store: Store, consignment_id) -> dict:
    row = store.q1("SELECT * FROM consignments WHERE id=?", (consignment_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def _require_consignment_access(store: Store, actor: Actor, consignment_id) -> dict:
    cons = _consignment_or_404(store, consignment_id)
    batch = cases.require_batch_access(store, actor, cons["batch_id"])
    cons["_project_id"] = batch["project_id"]
    return cons


def _public_consignment(store: Store, cons: dict) -> dict:
    out = {k: v for k, v in cons.items() if not k.startswith("_")}
    out["receipts"] = [dict(r) for r in store.q(
        "SELECT * FROM consignment_receipts WHERE consignment_id=? "
        "ORDER BY created_at, id", (cons["id"],))]
    out["waste_documents"] = [dict(r) for r in store.q(
        "SELECT * FROM waste_documents WHERE consignment_id=? ORDER BY created_at, id",
        (cons["id"],))]
    return out


def create_consignment(store: Store, actor: Actor, *, batch_id, dispatch_ref,
                       carrier="", vehicle_ref="", receiving_ref="",
                       declared_litres_raw=None, declared_litres=None,
                       movement_basis="", dispatched_at=None) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "transport_dispatch",
                      project_id=batch["project_id"])
    # PR-08 (ADR 13): a closed (e.g. merged-away) batch asserts no new
    # movements.  Actuals arriving after closure are unaffected - they are
    # reports about the past, recorded through actuals.py.
    if batch.get("status") == "closed":
        raise validation("A closed batch cannot dispatch a new consignment.",
                         code="BATCH_CLOSED")
    if not dispatch_ref or not str(dispatch_ref).strip():
        raise missing_basis("dispatch_ref")
    raw = declared_litres_raw if declared_litres_raw is not None else declared_litres
    if raw is None or str(raw).strip() == "":
        raise missing_basis("declared_litres")
    declared = _parse_amount(raw, "declared_litres")
    if declared <= 0:
        raise validation("Declared consignment volume must be positive.",
                         field="declared_litres")
    dispatched = parse_instant(str(dispatched_at), "dispatched_at") if dispatched_at else None
    cons_id = new_id("CON")
    with store.tx() as conn:
        dup = conn.execute(
            "SELECT id FROM consignments WHERE batch_id=? AND dispatch_ref=?",
            (batch_id, str(dispatch_ref).strip())).fetchone()
        if dup:
            raise validation(
                "This dispatch reference already exists for the batch; a second "
                "movement would double-count.",
                code="DUPLICATE_DISPATCH_REF", consignment_id=dup["id"])
        conn.execute(
            "INSERT INTO consignments(id,batch_id,carrier,vehicle_ref,dispatch_ref,"
            "receiving_ref,declared_litres,movement_basis,status,dispatched_at,"
            "created_by_person,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (cons_id, batch_id, carrier or "", vehicle_ref or "",
             str(dispatch_ref).strip(), receiving_ref or "",
             litres_to_str(declared), movement_basis or "", "open",
             iso_z(dispatched) if dispatched else None,
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="CONSIGNMENT_DISPATCHED", entity_type="consignment",
                           entity_id=cons_id,
                           payload={"batch_id": batch_id,
                                    "dispatch_ref": str(dispatch_ref).strip(),
                                    "declared_litres": litres_to_str(declared)})
    return get_consignment(store, actor, cons_id)


def get_consignment(store: Store, actor: Actor, consignment_id) -> dict:
    return _public_consignment(
        store, _require_consignment_access(store, actor, consignment_id))


def list_consignments(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    rows = store.q("SELECT * FROM consignments WHERE batch_id=? "
                   "ORDER BY created_at, id", (batch_id,))
    return [_public_consignment(store, dict(r)) for r in rows]


def record_receipt(store: Store, actor: Actor, *, consignment_id, receipt_ref,
                   accepted_litres_raw=None, returned_litres_raw=None,
                   rejected_litres_raw=None, accepted_litres=None,
                   returned_litres=None, rejected_litres=None) -> dict:
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "transport_receipt",
                      project_id=cons["_project_id"])
    if not receipt_ref or not str(receipt_ref).strip():
        raise missing_basis("receipt_ref")
    accepted = _parse_amount(
        accepted_litres_raw if accepted_litres_raw is not None else accepted_litres,
        "accepted_litres")
    returned = _parse_amount(
        returned_litres_raw if returned_litres_raw is not None else returned_litres,
        "returned_litres")
    rejected = _parse_amount(
        rejected_litres_raw if rejected_litres_raw is not None else rejected_litres,
        "rejected_litres")
    declared = Decimal(cons["declared_litres"])
    receipt_id = new_id("RCT")
    with store.tx() as conn:
        existing = conn.execute(
            "SELECT * FROM consignment_receipts WHERE consignment_id=? AND receipt_ref=?",
            (consignment_id, str(receipt_ref).strip())).fetchone()
        if existing:
            same = (Decimal(existing["accepted_litres"]) == accepted
                    and Decimal(existing["returned_litres"]) == returned
                    and Decimal(existing["rejected_litres"]) == rejected)
            if same:
                # Duplicate slip: idempotent no-op, adds nothing (A17).
                return {"receipt_id": existing["id"], "duplicate": True,
                        "consignment_id": consignment_id,
                        "receipt_ref": str(receipt_ref).strip(),
                        "accepted_litres": existing["accepted_litres"],
                        "returned_litres": existing["returned_litres"],
                        "rejected_litres": existing["rejected_litres"],
                        "reconciliation": reconcile_batch(store, actor, cons["batch_id"])}
            raise validation(
                "This receipt reference already exists with different amounts.",
                code="RECEIPT_CONFLICT", existing_receipt_id=existing["id"])
        exact_rows = conn.execute(
            "SELECT accepted_litres, returned_litres, rejected_litres "
            "FROM consignment_receipts WHERE consignment_id=?",
            (consignment_id,)).fetchall()
        accounted = sum((Decimal(r["accepted_litres"]) + Decimal(r["returned_litres"])
                         + Decimal(r["rejected_litres"]) for r in exact_rows),
                        Decimal(0))
        if accounted + accepted + returned + rejected > declared:
            raise validation(
                "Receipt amounts exceed the declared consignment volume.",
                code="RECEIPT_EXCEEDS_DECLARED",
                declared_litres=litres_to_str(declared),
                already_accounted=litres_to_str(accounted))
        conn.execute(
            "INSERT INTO consignment_receipts(id,consignment_id,receipt_ref,"
            "accepted_litres,returned_litres,rejected_litres,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (receipt_id, consignment_id, str(receipt_ref).strip(),
             litres_to_str(accepted), litres_to_str(returned),
             litres_to_str(rejected), actor.person_id, now_iso()))
        new_accounted = accounted + accepted + returned + rejected
        new_status = "closed" if new_accounted >= declared else "in_transit"
        conn.execute("UPDATE consignments SET status=? WHERE id=?",
                     (new_status, consignment_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="TRANSPORT_RECEIPT_RECORDED",
                           entity_type="consignment_receipt", entity_id=receipt_id,
                           payload={"consignment_id": consignment_id,
                                    "receipt_ref": str(receipt_ref).strip(),
                                    "accepted_litres": litres_to_str(accepted),
                                    "returned_litres": litres_to_str(returned),
                                    "rejected_litres": litres_to_str(rejected)})
    return {"receipt_id": receipt_id, "duplicate": False,
            "consignment_id": consignment_id,
            "receipt_ref": str(receipt_ref).strip(),
            "accepted_litres": litres_to_str(accepted),
            "returned_litres": litres_to_str(returned),
            "rejected_litres": litres_to_str(rejected),
            "reconciliation": reconcile_batch(store, actor, cons["batch_id"])}


def record_waste_document(store: Store, actor: Actor, *, consignment_id,
                          doc_type, reference="") -> dict:
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "waste_record", project_id=cons["_project_id"])
    if not doc_type or not str(doc_type).strip():
        raise missing_basis("doc_type")
    doc_id = new_id("WST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO waste_documents(id,consignment_id,doc_type,reference,created_at) "
            "VALUES(?,?,?,?,?)",
            (doc_id, consignment_id, str(doc_type).strip(), reference or "",
             now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="WASTE_DOCUMENT_RECORDED", entity_type="waste_document",
                           entity_id=doc_id,
                           payload={"consignment_id": consignment_id,
                                    "doc_type": str(doc_type).strip(),
                                    "reference": reference or ""})
    return get_consignment(store, actor, consignment_id)


def reconcile_batch(store: Store, actor: Actor, batch_id) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    consignments = store.q(
        "SELECT * FROM consignments WHERE batch_id=? ORDER BY created_at, id",
        (batch_id,))
    total_dispatched = Decimal(0)
    total_accepted = Decimal(0)
    total_returned = Decimal(0)
    total_rejected = Decimal(0)
    open_trips = []
    for c in consignments:
        declared = Decimal(c["declared_litres"])
        total_dispatched += declared
        receipts = store.q(
            "SELECT * FROM consignment_receipts WHERE consignment_id=?", (c["id"],))
        acc = sum((Decimal(r["accepted_litres"]) for r in receipts), Decimal(0))
        ret = sum((Decimal(r["returned_litres"]) for r in receipts), Decimal(0))
        rej = sum((Decimal(r["rejected_litres"]) for r in receipts), Decimal(0))
        total_accepted += acc
        total_returned += ret
        total_rejected += rej
        in_transit = declared - (acc + ret + rej)
        if in_transit > 0:
            open_trips.append({
                "consignment_id": c["id"], "dispatch_ref": c["dispatch_ref"],
                "declared_litres": litres_to_str(declared),
                "in_transit_litres": litres_to_str(in_transit),
                "has_destination_evidence": bool(receipts),
                "status": c["status"]})
    total_in_transit = sum((Decimal(t["in_transit_litres"]) for t in open_trips),
                           Decimal(0))
    opening_raw = batch.get("opening_litres")
    if opening_raw is None:
        return {"batch_id": batch_id, "status": "unknown_balance",
                "opening_litres": None, "site_balance_litres": None,
                "total_dispatched_litres": litres_to_str(total_dispatched),
                "total_accepted_litres": litres_to_str(total_accepted),
                "total_returned_litres": litres_to_str(total_returned),
                "total_rejected_litres": litres_to_str(total_rejected),
                "total_in_transit_litres": litres_to_str(total_in_transit),
                "open_trips": open_trips,
                "blockers": [{"code": "OPENING_VOLUME_UNKNOWN",
                              "message": "Site balance cannot be stated without "
                                         "a known opening volume."}]}
    opening = Decimal(opening_raw)
    site_balance = opening - total_accepted
    return {"batch_id": batch_id,
            "status": "open" if open_trips else "reconciled",
            "opening_litres": litres_to_str(opening),
            "site_balance_litres": litres_to_str(site_balance),
            "site_balance_tentative": bool(open_trips),
            "total_dispatched_litres": litres_to_str(total_dispatched),
            "total_accepted_litres": litres_to_str(total_accepted),
            "total_returned_litres": litres_to_str(total_returned),
            "total_rejected_litres": litres_to_str(total_rejected),
            "total_in_transit_litres": litres_to_str(total_in_transit),
            "open_trips": open_trips, "blockers": []}
