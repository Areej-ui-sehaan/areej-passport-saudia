"""PR-05 Case identity, PR-06 Quantity, PR-07 Declaration, PR-08 Lineage.

A batch passport is modelled as `batches` (physical identity + opening volume)
plus an append-only `batch_revisions` chain (sealed, immutable).  Declarations
and quantity capture live on a revision; splits reserve child volumes from the
parent opening exactly once.  See docs/what-and-why/02-batch-model.md.

Invariants:
* revision_no is server-allocated, monotonic per batch (UNIQUE backstop);
* a sealed revision is never updated - corrections are new revisions;
* split reservation fails closed: it runs inside store.tx() and rejects any
  allocation that would exceed the parent remainder or re-reserve a child.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from . import auth, projects
from .auth import Actor
from .db import Store
from .errors import validation, missing_basis, concealed_not_found
from .quantities import (parse_volume, parse_decimal, parse_numeric_value,
                         litres_to_str, is_rate_unit,
                         derive_volume_from_rate, coerce_state)
from .util import new_id, now_iso, parse_instant

ASSET_TYPES = {"SYSTEM", "TANK", "VALVE", "POINT", "SOURCE"}
BATCH_ACTIONS = {"batch_create", "batch_save", "revision_seal",
                 "declaration_record", "lineage_split", "lineage_merge"}


# ------------------------------------------------------------- access helper
def _project_for_batch(store: Store, batch_id) -> dict:
    row = store.q1("SELECT * FROM batches WHERE id=?", (batch_id,))
    if not row:
        raise concealed_not_found()
    return dict(row)


def require_batch_access(store: Store, actor, batch_id) -> dict:
    batch = _project_for_batch(store, batch_id)
    projects.accessible_project_or_404(store, actor, batch["project_id"])
    return batch



def require_unsealed(rev) -> None:
    """PR-13: a sealed revision is immutable; corrections are successors."""
    if rev and rev.get("sealed_at"):
        raise validation("This revision is sealed and cannot be changed; "
                         "create a successor revision instead.",
                         code="REVISION_SEALED", revision_id=rev.get("id"))

# ------------------------------------------------------------- batch + rev
def create_batch(store: Store, actor: Actor, *, project_id, opening_litres_raw=None,
                 opening_state="unknown", event_purpose="", responsible_person_id=None,
                 source="", physical_boundary="") -> dict:
    projects.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "batch_create", project_id=project_id)
    opening = None
    if opening_litres_raw is not None and str(opening_litres_raw).strip():
        vol = parse_volume(str(opening_litres_raw))
        if vol.is_rate:
            raise validation("A batch opening volume cannot be a rate unit.",
                             field="opening_litres_raw")
        opening = litres_to_str(vol.litres)
    if (opening_state or "unknown").lower() == "unknown":
        state = "unknown"
    else:
        state = coerce_state(opening_state)
    batch_id = new_id("BAT")
    rev_id = new_id("REV")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO batches(id,project_id,opening_litres,opening_state,"
            "event_purpose,responsible_person_id,status,created_by_org,"
            "created_by_person,created_at,current_revision_no) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            (batch_id, project_id, opening, state, (event_purpose or ""),
             responsible_person_id or None, "draft", actor.acting_org_id,
             actor.person_id, now_iso()))
        conn.execute(
            "INSERT INTO batch_revisions(id,batch_id,revision_no,kind,change_reason,"
            "source,physical_boundary,created_by_person,created_at) "
            "VALUES(?,?,1,'material','Initial draft',?,?,?,?)",
            (rev_id, batch_id, source or "", physical_boundary or "",
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action="BATCH_REGISTERED",
                           entity_type="batch", entity_id=batch_id,
                           payload={"opening_litres": opening, "state": state})
    return get_batch(store, actor, batch_id)


def add_revision(store: Store, actor: Actor, *, batch_id, kind="material",
                 change_reason="", source="", physical_boundary="") -> dict:
    batch = require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    if batch["status"] == "closed":
        raise validation("A closed batch cannot receive new revisions.",
                         code="BATCH_CLOSED")
    if kind not in {"material", "administrative"}:
        raise validation("revision kind must be material or administrative.",
                         allowed=["material", "administrative"])
    rev_id = new_id("REV")
    with store.tx() as conn:
        cur = conn.execute(
            "SELECT id, revision_no FROM batch_revisions WHERE batch_id=? "
            "ORDER BY revision_no DESC LIMIT 1", (batch_id,)).fetchone()
        next_no = (cur["revision_no"] + 1) if cur else 1
        conn.execute(
            "INSERT INTO batch_revisions(id,batch_id,revision_no,parent_revision_id,"
            "kind,change_reason,source,physical_boundary,created_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rev_id, batch_id, next_no, cur["id"] if cur else None, kind,
             change_reason or "", source or "", physical_boundary or "",
             actor.person_id, now_iso()))
        conn.execute("UPDATE batches SET current_revision_no=? WHERE id=?",
                     (next_no, batch_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="BATCH_REVISION_CREATED", entity_type="batch_revision",
                           entity_id=rev_id, payload={"revision_no": next_no, "kind": kind})
    return get_revision(store, actor, rev_id)


def get_batch(store: Store, actor: Actor, batch_id) -> dict:
    batch = require_batch_access(store, actor, batch_id)
    batch["revisions"] = list_revisions(store, actor, batch_id)
    batch["remaining_opening_litres"] = remaining_parent_volume(store, batch_id)
    return batch


def get_revision(store: Store, actor: Actor, revision_id) -> dict:
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not row:
        raise concealed_not_found()
    require_batch_access(store, actor, row["batch_id"])
    out = dict(row)
    out["assets"] = [dict(r) for r in store.q(
        "SELECT * FROM batch_assets WHERE revision_id=?", (revision_id,))]
    q = store.q1("SELECT * FROM batch_quantities WHERE revision_id=?", (revision_id,))
    out["quantity"] = dict(q) if q else None
    out["declarations"] = [dict(r) for r in store.q(
        "SELECT * FROM batch_declarations WHERE revision_id=?", (revision_id,))]
    return out


def list_revisions(store: Store, actor: Actor, batch_id):
    require_batch_access(store, actor, batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM batch_revisions WHERE batch_id=? ORDER BY revision_no",
        (batch_id,))]


# ------------------------------------------------------------- assets (PR-05)
def set_assets(store: Store, actor: Actor, *, revision_id, facility_id,
               assets) -> dict:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    require_unsealed(dict(rev))
    batch = require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    for a in assets or []:
        if not a.get("external_id") or not a.get("asset_type"):
            raise missing_basis("assets[].external_id/asset_type")
        atype = (a["asset_type"] or "").upper()
        if atype not in ASSET_TYPES:
            raise validation("asset_type is not recognised.", allowed=sorted(ASSET_TYPES))
        _assert_asset_context(store, batch["project_id"], facility_id, atype,
                              str(a["external_id"]))
    with store.tx() as conn:
        conn.execute("DELETE FROM batch_assets WHERE revision_id=?", (revision_id,))
        for a in assets or []:
            conn.execute(
                "INSERT OR IGNORE INTO batch_assets(revision_id,facility_id,"
                "asset_type,external_id,alias) VALUES(?,?,?,?,?)",
                (revision_id, facility_id, (a["asset_type"]).upper(),
                 str(a["external_id"]), a.get("alias") or ""))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="BATCH_ASSETS_SET", entity_type="batch_revision",
                           entity_id=revision_id,
                           payload={"facility_id": facility_id, "count": len(assets or [])})
    return get_revision(store, actor, revision_id)


def _assert_asset_context(store: Store, project_id, facility_id, asset_type,
                          external_id):
    """PR-05: an ID resolves only inside the verified context; ambiguity blocks
    binding.  The same (type, external_id) under a different facility in this
    project is ambiguous and must not be silently bound."""
    rows = store.q(
        "SELECT DISTINCT ba.facility_id FROM batch_assets ba "
        "JOIN batch_revisions r ON r.id=ba.revision_id "
        "JOIN batches b ON b.id=r.batch_id "
        "WHERE b.project_id=? AND ba.asset_type=? AND ba.external_id=?",
        (project_id, asset_type, external_id))
    facilities = {r["facility_id"] for r in rows}
    if facilities and facility_id not in facilities:
        raise validation(
            "Asset ID is ambiguous across facilities and cannot be bound here.",
            code="AMBIGUOUS_ASSET_BINDING", asset_type=asset_type,
            external_id=external_id, candidate_facilities=sorted(facilities))


# ------------------------------------------------------------- quantity (PR-06)
def set_quantity(store: Store, actor: Actor, *, revision_id, raw=None, unit="L",
                 precision="", basis_of_estimate="", state="measured",
                 rate_unit=None, rate_value=None, interval_start=None,
                 interval_end=None, time_zone="Asia/Kolkata",
                 measurement_source="") -> dict:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    require_unsealed(dict(rev))
    batch = require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    state = coerce_state(state)
    litres = None
    raw_text = None
    parsed_rate_value = None
    if raw is not None and str(raw).strip():
        vol = parse_volume(str(raw))
        raw_text = vol.raw
        if vol.is_rate:
            # Keep the raw rate text; a volume is derived only below, and
            # only with an explicit interval (PR-06/PR-35).
            parsed_rate_value = vol.value
        else:
            litres = litres_to_str(vol.litres)
    rate = (rate_unit or "").upper() if rate_unit else None
    if parsed_rate_value is not None and rate is None:
        rate = vol.unit  # type: ignore[name-defined]
    if rate_value is not None:
        parsed_rate_value = parse_decimal(str(rate_value).replace(",", ""))
        if raw_text is None:
            raw_text = f"{rate_value} {rate}" if rate else str(rate_value)
    i_start = parse_instant(interval_start, "proposed_interval_start") if interval_start else None
    i_end = parse_instant(interval_end, "proposed_interval_end") if interval_end else None
    if rate:
        if not is_rate_unit(rate):
            raise validation("rate_unit is not a recognised rate unit.",
                             allowed=sorted({"KLD", "CMD", "KLPD", "MLD"}))
        if parsed_rate_value is None:
            raise missing_basis("rate value (raw or rate_value)")
        if i_start and i_end:
            litres = litres_to_str(derive_volume_from_rate(
                parsed_rate_value, rate, i_start, i_end))
        else:
            # PR-06: reject an unqualified rate-vs-volume comparison.
            raise validation(
                "A rate requires an explicit proposed interval before it can be "
                "compared to a batch volume.", missing_field="proposed_interval")
    with store.tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO batch_quantities(revision_id,requested_raw,"
            "requested_litres,unit,precision,basis_of_estimate,state,rate_unit,"
            "proposed_interval_start,proposed_interval_end,time_zone,measurement_source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (revision_id, raw_text, litres, (unit or "L").upper(), precision or "",
             basis_of_estimate or "", state, rate,
             i_start.isoformat().replace("+00:00", "Z") if i_start else None,
             i_end.isoformat().replace("+00:00", "Z") if i_end else None,
             time_zone or "Asia/Kolkata", measurement_source or ""))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="BATCH_QUANTITY_SET", entity_type="batch_revision",
                           entity_id=revision_id,
                           payload={"litres": litres, "state": state})
    return get_revision(store, actor, revision_id)


# ------------------------------------------------------------- declaration (PR-07)
def add_declaration(store: Store, actor: Actor, *, revision_id, additive_name,
                    product_id="", supplier="", sds_version="",
                    reported_amount=None, unit="L", source="",
                    completeness_assertion="", restricted_ref=None,
                    status=None) -> dict:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    require_unsealed(dict(rev))
    batch = require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "declaration_record",
                      project_id=batch["project_id"])
    if not additive_name or not str(additive_name).strip():
        raise missing_basis("additive_name")
    if reported_amount is not None and str(reported_amount).strip():
        amt_text = str(reported_amount).strip()
        # Accept either a bare number (unit supplied separately) or a full
        # quantity string such as "5 L" / "0.2 kL".
        vol = parse_volume(amt_text if any(c.isalpha() for c in amt_text)
                           else f"{amt_text} {unit}")
        if vol.litres is None:
            raise validation("Reported amount cannot be a rate unit.",
                             field="reported_amount")
        amount = litres_to_str(vol.litres)
        unit_used = vol.unit
    else:
        amount, unit_used = None, (unit or "L").upper()
    if status is not None:
        status = str(status).lower()
        if status not in {"unknown", "declared", "disclosed", "restricted"}:
            raise validation("declaration status is not recognised.",
                             allowed=["unknown", "declared", "disclosed",
                                      "restricted"])
    elif restricted_ref:
        status = "restricted"
    elif completeness_assertion:
        status = "disclosed"
    else:
        status = "declared"
    dec_id = new_id("DEC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO batch_declarations(id,revision_id,additive_name,product_id,"
            "supplier,sds_version,reported_amount,unit,source,completeness_assertion,"
            "restricted_ref,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (dec_id, revision_id, str(additive_name).strip(), product_id or "",
             supplier or "", sds_version or "", amount, unit_used, source or "",
             completeness_assertion or "", restricted_ref or None, status, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECLARATION_RECORDED", entity_type="declaration",
                           entity_id=dec_id,
                           payload={"additive": str(additive_name).strip(),
                                    "status": status})
    return get_revision(store, actor, revision_id)


def declaration_completeness(store: Store, revision_id, *,
                             reviewer_can_access_restricted=False) -> dict:
    """PR-07: a restricted disclosure cannot satisfy a required check the
    reviewer lacks access to; an unknown component stays visible but blocks."""
    blockers = []
    for d in store.q("SELECT * FROM batch_declarations WHERE revision_id=?",
                     (revision_id,)):
        if d["status"] == "unknown":
            blockers.append({
                "code": "UNKNOWN_COMPONENT",
                "declaration_id": d["id"],
                "message": "An additive is recorded as unknown; it stays visible "
                           "and cannot satisfy a completeness check.",
                "additive_name": d["additive_name"]})
        if d["restricted_ref"] and not reviewer_can_access_restricted:
            blockers.append({
                "code": "RESTRICTED_DISCLOSURE_INACCESSIBLE",
                "declaration_id": d["id"],
                "message": "A required check cannot be satisfied: the authorised "
                           "reviewer lacks access to the restricted disclosure.",
                "restricted_ref": d["restricted_ref"]})
    return {"complete": not blockers, "blockers": blockers}


# ------------------------------------------------------------- lineage (PR-08)
def remaining_parent_volume(store: Store, parent_batch_id) -> str | None:
    parent = store.q1("SELECT opening_litres FROM batches WHERE id=?",
                      (parent_batch_id,))
    if not parent or parent["opening_litres"] is None:
        return None
    opening = Decimal(parent["opening_litres"])
    rows = store.q(
        "SELECT allocated_litres FROM batch_splits WHERE parent_batch_id=?",
        (parent_batch_id,))
    reserved = sum((Decimal(r["allocated_litres"]) for r in rows), Decimal(0))
    return litres_to_str(max(opening - reserved, Decimal(0)))


def split_batch(store: Store, actor: Actor, *, parent_batch_id, child_batch_id,
                allocated_litres_raw) -> dict:
    parent = require_batch_access(store, actor, parent_batch_id)
    child = require_batch_access(store, actor, child_batch_id)
    if parent["project_id"] != child["project_id"]:
        raise validation("Split parent and child must share a project.",
                         code="SPLIT_CROSS_PROJECT")
    auth.check_action(store, actor, "lineage_split",
                      project_id=parent["project_id"])
    if parent["opening_litres"] is None:
        raise missing_basis("parent opening_litres")
    vol = parse_volume(str(allocated_litres_raw))
    if vol.is_rate:
        raise validation("Split allocation cannot be a rate unit.",
                         field="allocated_litres_raw")
    allocated = vol.litres
    if allocated <= 0:
        raise validation("Split allocation must be positive.",
                         field="allocated_litres_raw")
    opening = Decimal(parent["opening_litres"])
    with store.tx() as conn:
        existing = conn.execute(
            "SELECT allocated_litres FROM batch_splits WHERE parent_batch_id=?",
            (parent_batch_id,)).fetchall()
        reserved = sum((Decimal(r["allocated_litres"]) for r in existing),
                       Decimal(0))
        dup = conn.execute(
            "SELECT id FROM batch_splits WHERE parent_batch_id=? AND child_batch_id=?",
            (parent_batch_id, child_batch_id)).fetchone()
        if dup:
            raise validation("This child volume is already reserved once.",
                             code="CHILD_ALREADY_RESERVED")
        if (reserved + allocated) > opening:
            raise validation(
                "Child allocation exceeds the parent remainder.",
                code="REMAINDER_EXCEEDED", opening_litres=str(opening),
                already_reserved=str(reserved),
                requested=str(format(allocated.normalize(), "f")))
        split_id = new_id("SPL")
        conn.execute(
            "INSERT INTO batch_splits(id,parent_batch_id,child_batch_id,"
            "allocated_litres,reserved_at,created_by_person) VALUES(?,?,?,?,?,?)",
            (split_id, parent_batch_id, child_batch_id, litres_to_str(allocated),
             now_iso(), actor.person_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=parent["project_id"], actor_person_id=actor.person_id,
                           action="BATCH_SPLIT_RESERVED", entity_type="batch_split",
                           entity_id=split_id,
                           payload={"parent": parent_batch_id, "child": child_batch_id,
                                    "allocated_litres": litres_to_str(allocated)})
    return {"split_id": split_id, "remaining_parent_litres":
            remaining_parent_volume(store, parent_batch_id)}


def list_splits(store: Store, actor: Actor, parent_batch_id) -> list:
    require_batch_access(store, actor, parent_batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM batch_splits WHERE parent_batch_id=?", (parent_batch_id,))]

