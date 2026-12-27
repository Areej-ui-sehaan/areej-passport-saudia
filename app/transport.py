"""PR-36 Transport reconciliation: dispatch, custody, proof, waste, one identity.

Authoritative identity (PRD section 09 / A17):

    site_balance = opening - SUM(accepted)        (over all receipts)
    in_transit   = declared - (accepted + returned + rejected)   per trip

Returns and rejections are excluded from `accepted` because that material did
not permanently leave the site/batch: in the A17 example a 7 kL trip accepted
at 6.8 kL with 0.2 kL returned, together with a 4.5 kL network delivery,
reconciles a 12 kL opening to a 0.7 kL site balance (4.5 + 6.8 + 0.7 = 12).
Receipts are idempotent by (consignment, receipt_ref): a replayed slip adds
nothing, and a conflicting replay is refused.

PRD section 09's event table is the shape of this module, not decoration:

* a **proposed trip** reserves stock and records no movement (`trip_state`);
* a **gate out** is the only event that increases transit, and it carries the
  challan, the vehicle, the custodian and the destination;
* **partial acceptance** moves only the accepted portion, and the balance stays
  in transit until it is received;
* a **rejection** earns no destination credit and keeps its own custody until a
  disposition names where the material went;
* a **return** places material back at source (it is inside the site balance,
  never newly produced water);
* **closure** needs source, transit and receiver balances plus the statutory
  records — so an acceptance whose receiver record has not arrived leaves the
  trip open (`DESTINATION_PROOF_MISSING`) even though the litres are accounted.

The custody ledger names every state a litre can be in — at source, in transit,
accepted at the destination, returned, rejected awaiting disposition, reused
internally — and calls the unresolved ones *unexplained* rather than spreading
them across the balance. Waste documents are recorded separately, under their
own regime and determination, and never enter the volume identity, so they
cannot double-count. See docs/what-and-why/04-transport-reconciliation.md and
docs/what-and-why/50-custody-is-a-place-not-an-absence.md.
"""
from __future__ import annotations

from decimal import Decimal

from . import auth, cases
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .quantities import parse_volume, litres_to_str
from .util import new_id, now_iso, parse_instant, iso_z

#: A trip is either reserved or moving; only a dispatched trip moves stock.
TRIP_STATES = ("proposed", "dispatched")

#: What a receiver's proof can be.  A receiver record is the ordinary case; the
#: others exist because different destinations issue different paper.
PROOF_TYPES = ("RECEIVER_RECORD", "WEIGHBRIDGE_SLIP", "GATE_ENTRY",
               "ACCEPTANCE_LETTER", "FORM_10")

#: Rejected material is somewhere until a disposition says where it went.
REJECTION_DISPOSITIONS = ("returned", "disposed_at_destination", "escalated")

#: Waste regimes the pilot recognises, and the documents each one requires
#: before a trip that falls inside it can be closed (PRD section 09).
HAZARDOUS = "HAZARDOUS_AND_OTHER_WASTES_2016"
WASTE_REGIMES = (HAZARDOUS,)
REQUIRED_WASTE_DOCUMENTS = {HAZARDOUS: ("AUTHORISATION", "MANIFEST")}

#: Document kinds.  A challan is a transport document; it is not a manifest and
#: cannot stand in for one, which is why the requirement set names the manifest.
WASTE_DOCUMENT_TYPES = ("AUTHORISATION", "MANIFEST", "FORM_10", "CHALLAN",
                        "ANALYSIS_REPORT", "DISPOSAL_ACKNOWLEDGEMENT",
                        "EWASTE_MANIFEST", "PLASTIC_WASTE_RECORD")
MANIFEST_DOCUMENT_TYPES = ("MANIFEST", "FORM_10", "EWASTE_MANIFEST")

#: Spellings a real desk uses.  They normalise onto the catalogue rather than
#: becoming a free-text document kind, so "is a manifest present?" stays a
#: question the system can answer.
WASTE_DOCUMENT_ALIASES = {
    "HAZ_WASTE_MANIFEST": "MANIFEST",
    "HAZWASTE_MANIFEST": "MANIFEST",
    "HAZARDOUS_WASTE_MANIFEST": "MANIFEST",
    "MANIFEST_FORM_10": "FORM_10",
    "FORM10": "FORM_10",
    "AUTHORISATION_FORM": "AUTHORISATION",
}

#: The custody ledger's states.  "Unexplained" is not a state of matter but a
#: statement of ignorance: litres that left the gate and are not yet resolved.
CUSTODY_STATES = ("at_source", "in_transit", "at_destination", "returned",
                  "rejected", "reused_internally", "unexplained")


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


def _receipts(store: Store, consignment_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM consignment_receipts WHERE consignment_id=? "
        "ORDER BY created_at, id", (consignment_id,))]


def _proofs(store: Store, consignment_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM consignment_proofs WHERE consignment_id=? "
        "ORDER BY created_at, id", (consignment_id,))]


def _waste_documents(store: Store, consignment_id) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM waste_documents WHERE consignment_id=? "
        "ORDER BY created_at, id", (consignment_id,))]


def _dispositions(store: Store, consignment_id) -> dict:
    return {r["receipt_ref"]: dict(r) for r in store.q(
        "SELECT * FROM rejection_dispositions WHERE consignment_id=?",
        (consignment_id,))}


def _public_consignment(store: Store, cons: dict) -> dict:
    out = {k: v for k, v in cons.items() if not k.startswith("_")}
    out["trip_state"] = out.get("trip_state") or "dispatched"
    out["receipts"] = _receipts(store, cons["id"])
    out["destination_proofs"] = _proofs(store, cons["id"])
    out["rejection_dispositions"] = list(_dispositions(store, cons["id"]).values())
    out["waste_documents"] = [
        {**doc, "enters_volume_identity": False}
        for doc in _waste_documents(store, cons["id"])]
    out["custody"] = _trip_custody(store, cons)
    return out


# ------------------------------------------------------------------ custody --
def _proven_accepted_litres(receipts: list, proofs: list) -> Decimal:
    """Accepted litres a receiver's own record covers (PRD section 09 closure).

    A proof naming a receipt covers that receipt.  A trip-level proof covers up
    to its `proven_litres` (or the whole trip when the amount is left open).
    Everything else is recorded but unproven, and unproven acceptance does not
    close a trip.
    """
    accepted = sum((Decimal(r["accepted_litres"]) for r in receipts), Decimal(0))
    if accepted <= 0:
        return Decimal(0)
    by_receipt = {p["receipt_ref"] for p in proofs if p.get("receipt_ref")}
    proven = sum((Decimal(r["accepted_litres"]) for r in receipts
                  if r["receipt_ref"] in by_receipt), Decimal(0))
    for proof in proofs:
        if proof.get("receipt_ref"):
            continue
        covered = (Decimal(proof["proven_litres"])
                   if proof.get("proven_litres") not in (None, "") else accepted)
        proven = max(proven, min(covered, accepted))
    return proven


def _waste_status(documents: list) -> dict:
    """Which statutory records exist, which are missing, and why a challan is not
    a manifest (PRD section 09)."""
    regimes = sorted({d["regime"] for d in documents if d.get("regime")})
    present = {d["doc_type"] for d in documents}
    required: set = set()
    for regime in regimes:
        required |= set(REQUIRED_WASTE_DOCUMENTS.get(regime, ()))
    missing = sorted(required - present)
    codes = []
    if missing:
        codes.append("WASTE_RECORDS_MISSING")
    if "CHALLAN" in present and not (present & set(MANIFEST_DOCUMENT_TYPES)):
        codes.append("CHALLAN_IS_NOT_A_MANIFEST")
    return {
        "regimes": regimes,
        "document_types": sorted(present),
        "required_types": sorted(required),
        "missing_types": missing,
        "determined": bool(regimes),
        "codes": codes,
        "enters_volume_identity": False,
    }


def _trip_custody(store: Store, cons: dict) -> dict:
    """Where the declared litres of one trip are, state by state."""
    receipts = _receipts(store, cons["id"])
    proofs = _proofs(store, cons["id"])
    dispositions = _dispositions(store, cons["id"])
    documents = _waste_documents(store, cons["id"])
    declared = Decimal(cons["declared_litres"])
    if (cons.get("trip_state") or "dispatched") == "proposed":
        return {"state": "proposed", "declared_litres": litres_to_str(declared),
                "reserved_litres": litres_to_str(declared),
                "at_destination_litres": "0", "in_transit_litres": "0",
                "returned_litres": "0", "rejected_litres": "0",
                "unproven_accepted_litres": "0", "unexplained_litres": "0",
                "waste": _waste_status(documents)}
    accepted = sum((Decimal(r["accepted_litres"]) for r in receipts), Decimal(0))
    returned = sum((Decimal(r["returned_litres"]) for r in receipts), Decimal(0))
    rejected_rows = [r for r in receipts if Decimal(r["rejected_litres"]) > 0]
    # A rejection keeps its own custody until a disposition says where it went:
    # 'returned' puts it back at source, 'disposed_at_destination' takes it out of
    # the trip, 'escalated' and "no disposition yet" leave it off-site unresolved.
    rejected_pending = sum(
        (Decimal(r["rejected_litres"]) for r in rejected_rows
         if r["receipt_ref"] not in dispositions), Decimal(0))
    rejected_back_at_source = sum(
        (Decimal(r["rejected_litres"]) for r in rejected_rows
         if dispositions.get(r["receipt_ref"], {}).get("disposition") == "returned"),
        Decimal(0))
    rejected_offsite = sum(
        (Decimal(r["rejected_litres"]) for r in rejected_rows
         if dispositions.get(r["receipt_ref"], {}).get("disposition")
         != "returned"), Decimal(0))
    proven = _proven_accepted_litres(receipts, proofs)
    unproven = accepted - proven
    accounted = accepted + returned + sum(
        (Decimal(r["rejected_litres"]) for r in receipts), Decimal(0))
    in_transit = max(declared - accounted, Decimal(0))
    unexplained = in_transit + unproven + rejected_pending
    if in_transit > 0:
        state = "in_transit"
    elif rejected_pending > 0:
        state = "rejected"
    elif unproven > 0:
        state = "unproven"
    elif accepted > 0:
        state = "at_destination"
    elif returned > 0:
        state = "returned"
    else:
        state = "in_transit"
    return {
        "state": state,
        "declared_litres": litres_to_str(declared),
        "in_transit_litres": litres_to_str(in_transit),
        "at_destination_litres": litres_to_str(proven),
        "unproven_accepted_litres": litres_to_str(unproven),
        "returned_litres": litres_to_str(returned),
        "rejected_litres": litres_to_str(sum(
            (Decimal(r["rejected_litres"]) for r in receipts), Decimal(0))),
        "rejected_awaiting_disposition_litres": litres_to_str(rejected_pending),
        "rejected_offsite_litres": litres_to_str(rejected_offsite),
        "rejected_back_at_source_litres": litres_to_str(rejected_back_at_source),
        "accounted_litres": litres_to_str(accounted),
        "unexplained_litres": litres_to_str(unexplained),
        "destination_proofs": len(proofs),
        "waste": _waste_status(documents),
    }


def _internal_use_litres(store: Store, batch_id) -> Decimal:
    """Material reused internally: an execution bucket, never a consignment."""
    from . import actuals          # lazy: actuals imports cases, not transport
    total = Decimal(0)
    for row in actuals.effective_executions(store, batch_id):
        if row["bucket"] == "INTERNAL_USE":
            total += Decimal(row["quantity_litres"])
    return total


def _trip_totals(store: Store, batch_id) -> dict:
    """Every movement of one batch, computed once and reused by every caller."""
    consignments = [dict(r) for r in store.q(
        "SELECT * FROM consignments WHERE batch_id=? ORDER BY created_at, id",
        (batch_id,))]
    out = {"trips": [], "reserved": Decimal(0), "dispatched": Decimal(0),
           "accepted": Decimal(0), "proven": Decimal(0), "returned": Decimal(0),
           "rejected": Decimal(0), "in_transit": Decimal(0),
           "rejected_pending": Decimal(0), "rejected_offsite": Decimal(0),
           "unproven": Decimal(0)}
    for cons in consignments:
        declared = Decimal(cons["declared_litres"])
        if (cons.get("trip_state") or "dispatched") == "proposed":
            out["reserved"] += declared
            out["trips"].append({**_public_consignment(store, cons),
                                 "_proposed": True})
            continue
        receipts = _receipts(store, cons["id"])
        proofs = _proofs(store, cons["id"])
        dispositions = _dispositions(store, cons["id"])
        accepted = sum((Decimal(r["accepted_litres"]) for r in receipts), Decimal(0))
        returned = sum((Decimal(r["returned_litres"]) for r in receipts), Decimal(0))
        rejected = sum((Decimal(r["rejected_litres"]) for r in receipts), Decimal(0))
        pending = sum((Decimal(r["rejected_litres"]) for r in receipts
                       if r["receipt_ref"] not in dispositions and
                       Decimal(r["rejected_litres"]) > 0), Decimal(0))
        rejected_offsite = sum((Decimal(r["rejected_litres"]) for r in receipts
                                if dispositions.get(r["receipt_ref"], {})
                                .get("disposition") != "returned"), Decimal(0))
        proven = _proven_accepted_litres(receipts, proofs)
        in_transit = max(declared - (accepted + returned + rejected), Decimal(0))
        out["dispatched"] += declared
        out["accepted"] += accepted
        out["proven"] += proven
        out["returned"] += returned
        out["rejected"] += rejected
        out["in_transit"] += in_transit
        out["rejected_pending"] += pending
        out["rejected_offsite"] += rejected_offsite
        out["unproven"] += accepted - proven
        out["trips"].append({**_public_consignment(store, cons), "_proposed": False,
                             "_receipts": len(receipts)})
    return out


# -------------------------------------------------------------- consignments --
def create_consignment(store: Store, actor: Actor, *, batch_id, dispatch_ref,
                       carrier="", vehicle_ref="", receiving_ref="",
                       declared_litres_raw=None, declared_litres=None,
                       movement_basis="", dispatched_at=None,
                       trip_state="dispatched", destination_ref="",
                       challan_ref="", custodian_person_id=None,
                       custodian_org_id=None) -> dict:
    """A gate out — or, with ``trip_state='proposed'``, a reservation.

    PRD section 09: a proposed trip "reserves stock without recording a completed
    movement", so a proposal is never counted as dispatched, in transit or
    accepted.  The reservation is still bounded by the stock that exists, and a
    dispatch is bounded the same way, so no sequence of trips can move more than
    the batch holds.
    """
    batch = cases.require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "transport_dispatch",
                      project_id=batch["project_id"])
    # PR-08 (ADR 13): a closed (e.g. merged-away) batch asserts no new
    # movements.  Actuals arriving after closure are unaffected - they are
    # reports about the past, recorded through actuals.py.
    if batch.get("status") == "closed":
        raise validation("A closed batch cannot dispatch a new consignment.",
                         code="BATCH_CLOSED")
    trip_state = str(trip_state or "dispatched").strip().lower()
    if trip_state not in TRIP_STATES:
        raise validation("trip_state is not recognised.", field="trip_state",
                         allowed=list(TRIP_STATES))
    if not dispatch_ref or not str(dispatch_ref).strip():
        raise missing_basis("dispatch_ref")
    raw = declared_litres_raw if declared_litres_raw is not None else declared_litres
    if raw is None or str(raw).strip() == "":
        raise missing_basis("declared_litres")
    declared = _parse_amount(raw, "declared_litres")
    if declared <= 0:
        raise validation("Declared consignment volume must be positive.",
                         field="declared_litres")
    if trip_state == "proposed":
        # A reservation states where the material would go and who would carry
        # it; without both it is an intention, not a plan.
        if not str(destination_ref or "").strip():
            raise missing_basis("destination_ref (the proposed destination)")
        if not str(carrier or "").strip():
            raise missing_basis("carrier (the proposed transporter)")
    auth.resolve_party_refs(store, custodian_person_id, custodian_org_id,
                            person_field="custodian_person_id",
                            org_field="custodian_org_id")
    dispatched = parse_instant(str(dispatched_at), "dispatched_at") if dispatched_at else None
    totals = _trip_totals(store, batch_id)
    opening_raw = batch.get("opening_litres")
    if opening_raw is not None:
        opening = Decimal(opening_raw)
        committed = (totals["accepted"] + totals["in_transit"]
                     + totals["rejected"] + totals["reserved"])
        if committed + declared > opening:
            code = ("RESERVATION_EXCEEDS_BALANCE" if trip_state == "proposed"
                    else "OVER_DISPATCH")
            raise validation(
                "The declared volume exceeds the stock available for movement; "
                "counting it would move more material than the batch holds.",
                code=code, declared_litres=litres_to_str(declared),
                opening_litres=litres_to_str(opening),
                already_committed_litres=litres_to_str(committed),
                available_litres=litres_to_str(max(opening - committed, Decimal(0))))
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
            "created_by_person,created_at,trip_state,destination_ref,challan_ref,"
            "custodian_person_id,custodian_org_id,dispatched_by_person) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cons_id, batch_id, carrier or "", vehicle_ref or "",
             str(dispatch_ref).strip(), receiving_ref or "",
             litres_to_str(declared), movement_basis or "",
             "open",
             iso_z(dispatched) if dispatched else None,
             actor.person_id, now_iso(), trip_state,
             str(destination_ref or "").strip(), str(challan_ref or "").strip(),
             custodian_person_id, custodian_org_id,
             actor.person_id if trip_state == "dispatched" else None))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action=("CONSIGNMENT_PROPOSED" if trip_state == "proposed"
                                   else "CONSIGNMENT_DISPATCHED"),
                           entity_type="consignment", entity_id=cons_id,
                           payload={"batch_id": batch_id,
                                    "dispatch_ref": str(dispatch_ref).strip(),
                                    "declared_litres": litres_to_str(declared),
                                    "trip_state": trip_state,
                                    "destination_ref": str(destination_ref or "").strip(),
                                    "reserved": trip_state == "proposed"})
    return get_consignment(store, actor, cons_id)


def dispatch_trip(store: Store, actor: Actor, consignment_id, *,
                  dispatch_ref=None, challan_ref=None, vehicle_ref=None,
                  custodian_person_id=None, custodian_org_id=None,
                  dispatched_at=None, declared_litres_raw=None) -> dict:
    """Turn a proposed trip into a gate out, exactly once.

    This is the boundary double counting would come from: a reservation that is
    dispatched twice would move stock twice, so a second attempt is refused
    rather than merged.
    """
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "transport_dispatch",
                      project_id=cons["_project_id"])
    if (cons.get("trip_state") or "dispatched") != "proposed":
        raise validation(
            "This trip has already been dispatched; a proposal moves stock once.",
            code="ALREADY_DISPATCHED", consignment_id=consignment_id,
            dispatched_at=cons.get("dispatched_at"))
    auth.resolve_party_refs(store, custodian_person_id, custodian_org_id,
                            person_field="custodian_person_id",
                            org_field="custodian_org_id")
    declared = (Decimal(cons["declared_litres"]) if declared_litres_raw in (None, "")
                else _parse_amount(declared_litres_raw, "declared_litres"))
    if declared <= 0:
        raise validation("A dispatched volume must be positive.",
                         field="declared_litres")
    batch = cases.require_batch_access(store, actor, cons["batch_id"])
    opening_raw = batch.get("opening_litres")
    if opening_raw is not None:
        totals = _trip_totals(store, cons["batch_id"])
        committed = (totals["accepted"] + totals["in_transit"]
                     + totals["rejected"] + totals["reserved"] - Decimal(cons["declared_litres"]))
        if committed + declared > Decimal(opening_raw):
            raise validation(
                "The dispatched volume exceeds the stock available for movement.",
                code="OVER_DISPATCH", declared_litres=litres_to_str(declared),
                opening_litres=litres_to_str(Decimal(opening_raw)),
                already_committed_litres=litres_to_str(committed))
    at = parse_instant(str(dispatched_at), "dispatched_at") if dispatched_at else None
    with store.tx() as conn:
        conn.execute(
            "UPDATE consignments SET trip_state='dispatched', dispatch_ref=?, "
            "challan_ref=?, vehicle_ref=?, custodian_person_id=?, "
            "custodian_org_id=?, dispatched_at=?, declared_litres=?, "
            "dispatched_by_person=? WHERE id=?",
            (str(dispatch_ref or cons["dispatch_ref"]).strip(),
             str(challan_ref if challan_ref is not None else cons.get("challan_ref") or "").strip(),
             str(vehicle_ref if vehicle_ref is not None else cons.get("vehicle_ref") or ""),
             custodian_person_id or cons.get("custodian_person_id"),
             custodian_org_id or cons.get("custodian_org_id"),
             iso_z(at) if at else cons.get("dispatched_at"),
             litres_to_str(declared), actor.person_id, consignment_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="CONSIGNMENT_DISPATCHED", entity_type="consignment",
                           entity_id=consignment_id,
                           payload={"batch_id": cons["batch_id"],
                                    "dispatch_ref": str(dispatch_ref or cons["dispatch_ref"]).strip(),
                                    "declared_litres": litres_to_str(declared),
                                    "reserved_before": cons["declared_litres"]})
    return get_consignment(store, actor, consignment_id)


def get_consignment(store: Store, actor: Actor, consignment_id) -> dict:
    return _public_consignment(
        store, _require_consignment_access(store, actor, consignment_id))


def list_consignments(store: Store, actor: Actor, batch_id) -> list:
    cases.require_batch_access(store, actor, batch_id)
    rows = store.q("SELECT * FROM consignments WHERE batch_id=? "
                   "ORDER BY created_at, id", (batch_id,))
    return [_public_consignment(store, dict(r)) for r in rows]


# ------------------------------------------------------------------ receipts --
def record_receipt(store: Store, actor: Actor, *, consignment_id, receipt_ref,
                   accepted_litres_raw=None, returned_litres_raw=None,
                   rejected_litres_raw=None, accepted_litres=None,
                   returned_litres=None, rejected_litres=None,
                   source="", observed_at=None, exceptions_text="",
                   received_by_org=None, received_by_person=None,
                   rejected_custody="") -> dict:
    """Record the receiver's record for a trip.

    ``source`` is the receiver's own document reference.  With it, the accepted
    portion is proven and the trip can close; without it the receipt is kept —
    evidence is never discarded — but the acceptance stays unproven and the trip
    stays open (``DESTINATION_PROOF_MISSING``), which is what a gate pass alone
    is worth.
    """
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "transport_receipt",
                      project_id=cons["_project_id"])
    if not receipt_ref or not str(receipt_ref).strip():
        raise missing_basis("receipt_ref")
    if (cons.get("trip_state") or "dispatched") == "proposed":
        raise validation(
            "A proposed trip has not moved, so it cannot be received; dispatch it "
            "first.", code="TRIP_NOT_DISPATCHED", consignment_id=consignment_id)
    accepted = _parse_amount(
        accepted_litres_raw if accepted_litres_raw is not None else accepted_litres,
        "accepted_litres")
    returned = _parse_amount(
        returned_litres_raw if returned_litres_raw is not None else returned_litres,
        "returned_litres")
    rejected = _parse_amount(
        rejected_litres_raw if rejected_litres_raw is not None else rejected_litres,
        "rejected_litres")
    received_by_org = received_by_org or None
    received_by_person = received_by_person or None
    auth.resolve_party_refs(store, received_by_person, received_by_org,
                            person_field="received_by_person",
                            org_field="received_by_org")
    observed = (parse_instant(str(observed_at), "observed_at")
                if observed_at else None)
    declared = Decimal(cons["declared_litres"])
    receipt_id = new_id("RCT")
    reference = str(receipt_ref).strip()
    with store.tx() as conn:
        existing = conn.execute(
            "SELECT * FROM consignment_receipts WHERE consignment_id=? AND receipt_ref=?",
            (consignment_id, reference)).fetchone()
        if existing:
            same = (Decimal(existing["accepted_litres"]) == accepted
                    and Decimal(existing["returned_litres"]) == returned
                    and Decimal(existing["rejected_litres"]) == rejected)
            if same:
                # Duplicate slip: idempotent no-op, adds nothing (A17).
                return {"receipt_id": existing["id"], "duplicate": True,
                        "consignment_id": consignment_id,
                        "receipt_ref": reference,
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
            "accepted_litres,returned_litres,rejected_litres,recorded_by,created_at,"
            "source,observed_at,exceptions_text,received_by_org,received_by_person,"
            "rejected_disposition_ref,rejected_custody) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (receipt_id, consignment_id, reference,
             litres_to_str(accepted), litres_to_str(returned),
             litres_to_str(rejected), actor.person_id, now_iso(),
             str(source or "").strip(), iso_z(observed) if observed else None,
             str(exceptions_text or ""), received_by_org, received_by_person,
             "",
             str(rejected_custody or ("at_destination" if rejected > 0 else ""))))
        if str(source or "").strip():
            # The receiver's own reference is the proof, recorded where it can be
            # read beside the receipt and counted once.
            conn.execute(
                "INSERT OR IGNORE INTO consignment_proofs(id,consignment_id,"
                "receipt_ref,proof_type,reference,issuer_ref,proven_litres,"
                "observed_at,recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (new_id("PRF"), consignment_id, reference, "RECEIVER_RECORD",
                 str(source).strip(), received_by_org or "", None,
                 iso_z(observed) if observed else None, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="TRANSPORT_RECEIPT_RECORDED",
                           entity_type="consignment_receipt", entity_id=receipt_id,
                           payload={"consignment_id": consignment_id,
                                    "receipt_ref": reference,
                                    "accepted_litres": litres_to_str(accepted),
                                    "returned_litres": litres_to_str(returned),
                                    "rejected_litres": litres_to_str(rejected),
                                    "source": str(source or "").strip()})
        _refresh_trip_status(store, conn, consignment_id)
    return {"receipt_id": receipt_id, "duplicate": False,
            "consignment_id": consignment_id,
            "receipt_ref": reference,
            "accepted_litres": litres_to_str(accepted),
            "returned_litres": litres_to_str(returned),
            "rejected_litres": litres_to_str(rejected),
            "proven": bool(str(source or "").strip()) or accepted == 0,
            "reconciliation": reconcile_batch(store, actor, cons["batch_id"])}


#: How a trip's custody state reads as the stored trip status.  Only a trip
#: whose material is provably at a destination is closed; everything else is
#: still moving or still unexplained.
TRIP_STATUS_FOR_CUSTODY = {
    "at_destination": "closed",
    "in_transit": "in_transit",
    "unproven": "open",
    "rejected": "open",
    "returned": "closed",
    "proposed": "open",
}


def _refresh_trip_status(store: Store, conn, consignment_id) -> str:
    """Trip status is derived: closed only when nothing is left unresolved."""
    custody = _trip_custody(store, _consignment_or_404(store, consignment_id))
    status = TRIP_STATUS_FOR_CUSTODY.get(custody["state"], "open")
    conn.execute("UPDATE consignments SET status=? WHERE id=?",
                 (status, consignment_id))
    return status


def record_destination_proof(store: Store, actor: Actor, consignment_id, *,
                             reference, proof_type="RECEIVER_RECORD",
                             receipt_ref="", issuer_ref="", proven_litres_raw=None,
                             observed_at=None) -> dict:
    """Record a receiver's document after the fact, closing a gate-only trip."""
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "transport_receipt",
                      project_id=cons["_project_id"])
    proof_type = str(proof_type or "RECEIVER_RECORD").strip().upper()
    if proof_type not in PROOF_TYPES:
        raise validation("proof_type is not recognised.", field="proof_type",
                         allowed=list(PROOF_TYPES))
    if not str(reference or "").strip():
        raise missing_basis("reference (the receiver's document reference)")
    receipt_ref = str(receipt_ref or "").strip()
    if receipt_ref:
        row = store.q1("SELECT id FROM consignment_receipts WHERE consignment_id=? "
                       "AND receipt_ref=?", (consignment_id, receipt_ref))
        if not row:
            raise validation(
                "A destination proof naming a receipt must name one of this "
                "trip's receipts.", code="PROOF_RECEIPT_UNKNOWN",
                receipt_ref=receipt_ref)
    proven = (None if proven_litres_raw in (None, "")
              else _parse_amount(proven_litres_raw, "proven_litres"))
    observed = (parse_instant(str(observed_at), "observed_at")
                if observed_at else None)
    with store.tx() as conn:
        dup = conn.execute(
            "SELECT id FROM consignment_proofs WHERE consignment_id=? AND "
            "receipt_ref=? AND proof_type=? AND reference=?",
            (consignment_id, receipt_ref, proof_type, str(reference).strip())).fetchone()
        if dup:
            return {"proof_id": dup["id"], "duplicate": True,
                    "consignment_id": consignment_id,
                    "consignment": get_consignment(store, actor, consignment_id)}
        proof_id = new_id("PRF")
        conn.execute(
            "INSERT INTO consignment_proofs(id,consignment_id,receipt_ref,proof_type,"
            "reference,issuer_ref,proven_litres,observed_at,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (proof_id, consignment_id, receipt_ref, proof_type,
             str(reference).strip(), str(issuer_ref or ""),
             litres_to_str(proven) if proven is not None else None,
             iso_z(observed) if observed else None, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="DESTINATION_PROOF_RECORDED",
                           entity_type="consignment_proof", entity_id=proof_id,
                           payload={"consignment_id": consignment_id,
                                    "receipt_ref": receipt_ref,
                                    "proof_type": proof_type,
                                    "reference": str(reference).strip()})
        _refresh_trip_status(store, conn, consignment_id)
    return {"proof_id": proof_id, "duplicate": False,
            "consignment_id": consignment_id,
            "consignment": get_consignment(store, actor, consignment_id)}


def record_rejection_disposition(store: Store, actor: Actor, consignment_id, *,
                                 receipt_ref, disposition, reference,
                                 custody_holder_ref="") -> dict:
    """Say where rejected material went.  Nothing else can close that trip."""
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "transport_receipt",
                      project_id=cons["_project_id"])
    disposition = str(disposition or "").strip().lower()
    if disposition not in REJECTION_DISPOSITIONS:
        raise validation("disposition is not recognised.", field="disposition",
                         allowed=list(REJECTION_DISPOSITIONS))
    if not str(reference or "").strip():
        raise missing_basis("reference (the disposition record)")
    receipt = store.q1(
        "SELECT * FROM consignment_receipts WHERE consignment_id=? AND receipt_ref=?",
        (consignment_id, str(receipt_ref or "").strip()))
    if not receipt:
        raise concealed_not_found()
    if Decimal(receipt["rejected_litres"]) <= 0:
        raise validation("This receipt records no rejected volume.",
                         code="NOT_A_REJECTION_RECEIPT",
                         receipt_ref=receipt["receipt_ref"])
    with store.tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO rejection_dispositions(id,consignment_id,"
            "receipt_ref,disposition,reference,custody_holder_ref,recorded_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,?)",
            (new_id("RJD"), consignment_id, receipt["receipt_ref"], disposition,
             str(reference).strip(), str(custody_holder_ref or ""),
             actor.person_id, now_iso()))
        conn.execute("UPDATE consignment_receipts SET rejected_disposition_ref=? "
                     "WHERE id=?", (str(reference).strip(), receipt["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="REJECTION_DISPOSITION_RECORDED",
                           entity_type="rejection_disposition",
                           entity_id=receipt["receipt_ref"],
                           payload={"consignment_id": consignment_id,
                                    "disposition": disposition,
                                    "reference": str(reference).strip()})
        _refresh_trip_status(store, conn, consignment_id)
    return get_consignment(store, actor, consignment_id)


# -------------------------------------------------------------------- waste --
def record_waste_document(store: Store, actor: Actor, *, consignment_id,
                          doc_type, reference="", regime="",
                          determination_ref="", issued_by="",
                          counted_litres_raw=None) -> dict:
    """Record a separately applicable statutory document (PRD section 09).

    A waste document describes a regime, not a movement: it is stored with
    ``enters_volume_identity = 0`` and never changes a balance.  Naming a regime
    means a competent determination placed this movement inside it, so the
    determination is required; and a challan cannot stand in for a manifest, so
    the requirement set names the manifest explicitly.
    """
    cons = _require_consignment_access(store, actor, consignment_id)
    auth.check_action(store, actor, "waste_record", project_id=cons["_project_id"])
    doc_type = str(doc_type or "").strip().upper().replace(" ", "_")
    doc_type = WASTE_DOCUMENT_ALIASES.get(doc_type, doc_type)
    if not doc_type:
        raise missing_basis("doc_type")
    if doc_type not in WASTE_DOCUMENT_TYPES:
        raise validation("doc_type is not a recognised waste document.",
                         code="UNKNOWN_WASTE_DOCUMENT_TYPE", doc_type=doc_type,
                         allowed=list(WASTE_DOCUMENT_TYPES))
    regime = str(regime or "").strip().upper()
    if regime and regime not in WASTE_REGIMES:
        raise validation("regime is not recognised.", field="regime",
                         allowed=list(WASTE_REGIMES))
    if regime and not str(determination_ref or "").strip():
        raise validation(
            "Placing a movement inside a waste regime needs the competence "
            "determination that placed it there.",
            code="WASTE_DETERMINATION_REQUIRED", regime=regime,
            doc_type=doc_type)
    counted = (None if counted_litres_raw in (None, "")
               else _parse_amount(counted_litres_raw, "counted_litres"))
    doc_id = new_id("WST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO waste_documents(id,consignment_id,doc_type,reference,"
            "created_at,regime,determination_ref,issued_by,enters_volume_identity,"
            "counted_litres) VALUES(?,?,?,?,?,?,?,?,0,?)",
            (doc_id, consignment_id, doc_type, str(reference or ""), now_iso(),
             regime, str(determination_ref or "").strip(), str(issued_by or ""),
             litres_to_str(counted) if counted is not None else None))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=cons["_project_id"],
                           actor_person_id=actor.person_id,
                           action="WASTE_DOCUMENT_RECORDED",
                           entity_type="waste_document", entity_id=doc_id,
                           payload={"consignment_id": consignment_id,
                                    "doc_type": doc_type,
                                    "reference": str(reference or ""),
                                    "regime": regime,
                                    "enters_volume_identity": False})
    return get_consignment(store, actor, consignment_id)


# --------------------------------------------------------- reconciliation ----
def reconcile_batch(store: Store, actor: Actor, batch_id) -> dict:
    batch = cases.require_batch_access(store, actor, batch_id)
    totals = _trip_totals(store, batch_id)
    internal_use = _internal_use_litres(store, batch_id)
    open_trips = []
    for trip in totals["trips"]:
        if trip["_proposed"]:
            continue
        custody = trip["custody"]
        pending = Decimal(custody["rejected_awaiting_disposition_litres"])
        transit = Decimal(custody["in_transit_litres"])
        unproven = Decimal(custody["unproven_accepted_litres"])
        if transit == 0 and pending == 0 and unproven == 0:
            continue
        codes = []
        if transit > 0:
            codes.append("AWAITING_DESTINATION_RECORD")
        if unproven > 0:
            codes.append("DESTINATION_PROOF_MISSING")
        if pending > 0:
            codes.append("REJECTION_AWAITING_DISPOSITION")
        open_trips.append({
            "consignment_id": trip["id"],
            "dispatch_ref": trip["dispatch_ref"],
            "declared_litres": trip["declared_litres"],
            "in_transit_litres": custody["in_transit_litres"],
            "unproven_accepted_litres": custody["unproven_accepted_litres"],
            "rejected_awaiting_disposition_litres":
                custody["rejected_awaiting_disposition_litres"],
            "has_destination_evidence": bool(trip["_receipts"]),
            "has_destination_proof": custody["destination_proofs"] > 0,
            "custody_state": custody["state"],
            "codes": codes,
            "waste": custody["waste"],
            "status": trip["status"],
        })
    reserved = totals["reserved"]
    opening_raw = batch.get("opening_litres")
    if opening_raw is None:
        return {"batch_id": batch_id, "status": "unknown_balance",
                "opening_litres": None, "site_balance_litres": None,
                "reserved_litres": litres_to_str(reserved),
                "available_litres": None,
                "total_dispatched_litres": litres_to_str(totals["dispatched"]),
                "total_accepted_litres": litres_to_str(totals["accepted"]),
                "total_returned_litres": litres_to_str(totals["returned"]),
                "total_rejected_litres": litres_to_str(totals["rejected"]),
                "total_in_transit_litres": litres_to_str(totals["in_transit"]),
                "trips": _strip_internal(totals["trips"]),
                "open_trips": open_trips,
                "custody": _custody_ledger(None, totals, internal_use),
                "blockers": [{"code": "OPENING_VOLUME_UNKNOWN",
                              "message": "Site balance cannot be stated without "
                                         "a known opening volume."}]}
    opening = Decimal(opening_raw)
    site_balance = opening - totals["accepted"]
    custody = _custody_ledger(opening, totals, internal_use)
    blockers = []
    if site_balance < 0:
        blockers.append({"code": "NEGATIVE_SITE_BALANCE",
                         "message": "Recorded acceptance exceeds the opening "
                                    "volume; the ledger cannot balance.",
                         "litres": litres_to_str(site_balance)})
    if Decimal(custody["unexplained_litres"]) > 0:
        unresolved = [t for t in open_trips]
        blockers.append({"code": "UNEXPLAINED_MATERIAL",
                         "message": "Material has left the source and is not yet "
                                    "resolved at a destination.",
                         "litres": custody["unexplained_litres"],
                         "trips": [t["dispatch_ref"] for t in unresolved]})
    for trip in open_trips:
        for code in trip["waste"]["codes"]:
            if code not in [b["code"] for b in blockers]:
                blockers.append({"code": code,
                                 "message": ("A statutory waste record required by "
                                             "the applicable regime is missing or "
                                             "has been substituted."),
                                 "dispatch_ref": trip["dispatch_ref"]})
    return {"batch_id": batch_id,
            "status": "open" if open_trips else "reconciled",
            "opening_litres": litres_to_str(opening),
            "site_balance_litres": litres_to_str(site_balance),
            "site_balance_tentative": bool(open_trips),
            "reserved_litres": litres_to_str(reserved),
            "available_litres": litres_to_str(
                max(opening - totals["accepted"] - totals["in_transit"]
                    - totals["rejected"] - reserved, Decimal(0))),
            "total_dispatched_litres": litres_to_str(totals["dispatched"]),
            "total_accepted_litres": litres_to_str(totals["accepted"]),
            "total_proven_accepted_litres": litres_to_str(totals["proven"]),
            "total_returned_litres": litres_to_str(totals["returned"]),
            "total_rejected_litres": litres_to_str(totals["rejected"]),
            "total_in_transit_litres": litres_to_str(totals["in_transit"]),
            "total_internal_use_litres": litres_to_str(internal_use),
            "trips": _strip_internal(totals["trips"]),
            "open_trips": open_trips,
            "custody": custody,
            "blockers": blockers}


def _strip_internal(trips: list) -> list:
    out = []
    for trip in trips:
        clean = {k: v for k, v in trip.items() if not k.startswith("_")}
        out.append(clean)
    return out


def _custody_ledger(opening, totals: dict, internal_use: Decimal) -> dict:
    """Name every state a litre can be in, and the ones we cannot yet name.

    ``at_source`` is what is physically at the site: the opening less everything
    that has gone somewhere with a record (accepted at a destination, rejected
    and awaiting disposition, in transit) and less material reused internally.
    ``unexplained`` is the part of the ledger that has left the gate and not been
    resolved — it is a statement of ignorance, deliberately not folded into
    ``at_source``.
    """
    if opening is None:
        return {"at_source_litres": None, "in_transit_litres":
                litres_to_str(totals["in_transit"]),
                "accepted_at_destination_litres": litres_to_str(totals["proven"]),
                "unproven_acceptance_litres": litres_to_str(totals["unproven"]),
                "returned_to_source_litres": litres_to_str(totals["returned"]),
                "rejected_awaiting_disposition_litres":
                    litres_to_str(totals["rejected_pending"]),
                "reused_internally_litres": litres_to_str(internal_use),
                "rejected_offsite_litres": litres_to_str(totals["rejected_offsite"]),
                "unexplained_litres": None, "reserved_litres":
                    litres_to_str(totals["reserved"]),
                "closes": False, "states": list(CUSTODY_STATES)}
    at_source = (opening - totals["accepted"] - totals["rejected_offsite"]
                 - totals["in_transit"] - internal_use)
    unexplained = (totals["in_transit"] + totals["unproven"]
                   + totals["rejected_pending"])
    return {
        "at_source_litres": litres_to_str(at_source),
        "in_transit_litres": litres_to_str(totals["in_transit"]),
        "accepted_at_destination_litres": litres_to_str(totals["proven"]),
        "unproven_acceptance_litres": litres_to_str(totals["unproven"]),
        "returned_to_source_litres": litres_to_str(totals["returned"]),
        "rejected_awaiting_disposition_litres": litres_to_str(totals["rejected_pending"]),
        "reused_internally_litres": litres_to_str(internal_use),
        "unexplained_litres": litres_to_str(unexplained),
        "reserved_litres": litres_to_str(totals["reserved"]),
        "closes": at_source >= 0 and unexplained == 0,
        "rejected_offsite_litres": litres_to_str(totals["rejected_offsite"]),
        "rejected_back_at_source_litres": litres_to_str(
            totals["rejected"] - totals["rejected_offsite"]),
        "matches_opening": (at_source + totals["proven"] + totals["unproven"]
                            + totals["rejected_offsite"] + totals["in_transit"]
                            + internal_use) == opening,
        "states": list(CUSTODY_STATES),
    }


# ----------------------------------------------------------------------- CLI --
def _print_reconciliation(out: dict) -> None:
    print(f"status: {out['status']}")
    if out.get("opening_litres") is None:
        print("  opening: unknown — the balance cannot be stated")
    else:
        print(f"  opening {out['opening_litres']} L   "
              f"site balance {out['site_balance_litres']} L"
              + ("  (tentative: trips unresolved)" if out["site_balance_tentative"] else ""))
        print(f"  dispatched {out['total_dispatched_litres']} L   "
              f"accepted {out['total_accepted_litres']} L "
              f"(proven {out['total_proven_accepted_litres']} L)   "
              f"returned {out['total_returned_litres']} L   "
              f"rejected {out['total_rejected_litres']} L   "
              f"in transit {out['total_in_transit_litres']} L")
        print(f"  reserved {out['reserved_litres']} L   "
              f"available {out['available_litres']} L")
    for trip in out["trips"]:
        custody = trip["custody"]
        print(f"  {trip['dispatch_ref']:<28} {trip.get('trip_state', 'dispatched'):<10} "
              f"custody {custody['state']:<14} "
              f"declared {custody['declared_litres']:<7} "
              f"accepted {custody['at_destination_litres']:<7} "
              f"returned {custody['returned_litres']:<5} "
              f"rejected {custody['rejected_litres']:<5} "
              f"transit {custody['in_transit_litres']:<6} "
              f"proofs {custody['destination_proofs']}")
        if trip["receipts"]:
            for receipt in trip["receipts"]:
                source = receipt.get("source") or "—"
                print(f"      receipt {receipt['receipt_ref']:<24} "
                      f"accepted {receipt['accepted_litres']:<6} "
                      f"returned {receipt['returned_litres']:<5} "
                      f"rejected {receipt['rejected_litres']:<5} source {source}")
        for doc in trip["waste_documents"]:
            print(f"      waste   {doc['doc_type']:<22} {doc['reference'] or '—':<28} "
                  f"regime {doc['regime'] or 'unclassified'}  "
                  f"(separate: no volume effect)")
    custody = out["custody"]
    if custody.get("at_source_litres") is not None:
        print(f"custody ledger: at source {custody['at_source_litres']} L · "
              f"in transit {custody['in_transit_litres']} L · "
              f"accepted at destination {custody['accepted_at_destination_litres']} L · "
              f"unproven {custody['unproven_acceptance_litres']} L · "
              f"returned to source {custody['returned_to_source_litres']} L · "
              f"rejected awaiting disposition "
              f"{custody['rejected_awaiting_disposition_litres']} L · "
              f"reused internally {custody['reused_internally_litres']} L")
        print(f"unexplained: {custody['unexplained_litres']} L   "
              f"closes: {'yes' if custody['closes'] else 'no'}")
    for trip in out["open_trips"]:
        print(f"  open {trip['dispatch_ref']}: {', '.join(trip['codes'])}")
    for blocker in out["blockers"]:
        print(f"  blocker {blocker['code']}: {blocker['message']}")


def a17_replay(store: Store) -> dict:  # pragma: no cover - used by the CLI
    """The A17 story from zero, on a throwaway batch (PRD section 09)."""
    from . import projects
    from .seed import ASHA, FARAH, MEERA, seed_demo

    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)
    pid = store.q1("SELECT id FROM projects WHERE programme='IN-MH-TTC-DEMO'")["id"]
    projects.set_party(store, auth.actor_from_token(
        store, auth.create_session(store, person_id=FARAH, acting_org_id="ORG-EPC-DEMO",
                                   mfa_verified=True)["token"]),
        pid, "ehs_lead", {"organisation_id": "ORG-EPC-DEMO",
                          "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
    preparer = auth.actor_from_token(store, auth.create_session(
        store, person_id=ASHA, acting_org_id="ORG-EPC-DEMO", mfa_verified=True)["token"])
    officer = auth.actor_from_token(store, auth.create_session(
        store, person_id=MEERA, acting_org_id="ORG-UTIL-DEMO", mfa_verified=True)["token"])
    batch = cases.create_batch(store, preparer, project_id=pid,
                               opening_litres_raw="12 kL", opening_state="measured",
                               event_purpose="COMMISSIONING_DISCHARGE",
                               responsible_person_id=ASHA)
    route1 = create_consignment(store, preparer, batch_id=batch["id"],
                                dispatch_ref="D-ROUTE1 (fictional)",
                                declared_litres_raw="4.5 kL")
    record_receipt(store, officer, consignment_id=route1["id"],
                   receipt_ref="RCPT-R1 (fictional)", accepted_litres_raw="4.5 kL",
                   source="Network receiving log NR-1 (fictional)")
    route2 = create_consignment(store, preparer, batch_id=batch["id"],
                                dispatch_ref="D-7 (fictional)",
                                declared_litres_raw="7 kL")
    record_receipt(store, officer, consignment_id=route2["id"],
                   receipt_ref="RCPT-D7 (fictional)", accepted_litres_raw="6.8 kL",
                   returned_litres_raw="0.2 kL",
                   source="Receiving slip RS-7 (fictional)")
    # The duplicate slip: same reference, same bytes, no second movement.
    record_receipt(store, officer, consignment_id=route2["id"],
                   receipt_ref="RCPT-D7 (fictional)", accepted_litres_raw="6.8 kL",
                   returned_litres_raw="0.2 kL",
                   source="Receiving slip RS-7 (fictional)")
    return reconcile_batch(store, officer, batch["id"])


def _cli(argv=None) -> int:  # pragma: no cover - exercised by the CLI test
    import argparse
    import json
    import sys

    from .auth import actor_from_token, create_session
    from .db import Store as _Store
    from .seed import MEERA, UTIL_ORG, seed_demo

    parser = argparse.ArgumentParser(prog="python3 -m app.transport")
    parser.add_argument("command", nargs="?",
                        choices=["reconcile", "replay"], default="reconcile")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--person", default=MEERA)
    parser.add_argument("--org", default=UTIL_ORG)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    store = _Store(args.db)
    if not store.q1("SELECT id FROM projects LIMIT 1"):
        seed_demo(store)
    session = create_session(store, person_id=args.person, acting_org_id=args.org,
                             mfa_verified=True)
    actor = actor_from_token(store, session["token"])
    if args.command == "replay":
        out = a17_replay(_Store(":memory:"))
    else:
        batch_id = args.target
        if not batch_id:
            row = store.q1("SELECT batch_id AS id FROM consignments ORDER BY rowid LIMIT 1")
            if not row:
                print("No consignment is recorded; run `python3 -m app.transport replay`.",
                      file=sys.stderr)
                return 2
            batch_id = row["id"]
        try:
            out = reconcile_batch(store, actor, batch_id)
        except ApiError as error:
            print(f"REFUSED {error.code}: {error.message}", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    else:
        _print_reconciliation(out)
    return 0 if out["status"] == "reconciled" else 3


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
