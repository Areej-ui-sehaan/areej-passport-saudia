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

import re
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import auth, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .quantities import (parse_volume, parse_decimal, parse_numeric_value,
                         litres_to_str, is_rate_unit, RATE_UNITS, VOLUME_UNITS,
                         derive_volume_from_rate, coerce_state, quantity_view,
                         render_ist, reporting_window, window_label)
from .util import new_id, now_iso, parse_instant

ASSET_TYPES = {"SYSTEM", "TANK", "VALVE", "POINT", "SOURCE"}
RELATED_RELATIONS = {"material_change", "replacement", "continuation"}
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
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _validate_responsible_person(store: Store, responsible_person_id):
    """PR-05 field contract: ``draft.case_id`` resolves from verified
    membership; client-supplied ownership is insufficient.  A named
    responsible person must therefore be a real, active person holding an
    active membership - a bare string is never stored as fact."""
    person_id = _text(responsible_person_id) or None
    if person_id is None:
        return None
    person = store.q1("SELECT status FROM persons WHERE id=?", (person_id,))
    member = store.q1(
        "SELECT id FROM memberships WHERE person_id=? AND status='active' LIMIT 1",
        (person_id,))
    if not person or person["status"] != "active" or not member:
        raise validation(
            "responsible_person_id does not resolve to a person with an "
            "active membership.",
            code="RESPONSIBLE_PERSON_UNRESOLVED",
            responsible_person_id=person_id)
    return person_id


def _parse_opening(opening_litres_raw):
    """Return ``(litres, raw_text, unit)``; the original text is never lost."""
    if opening_litres_raw is None or not str(opening_litres_raw).strip():
        return None, None, ""
    vol = parse_volume(str(opening_litres_raw))
    if vol.is_rate:
        # A16: "120 KLD" is a rate, never a quantity.  Substituting it for an
        # opening volume would invent a figure the reporter never stated; the
        # refusal names the unit and keeps the original text.
        raise validation(
            "A batch opening volume cannot be a rate unit; a daily rate is not a "
            "quantity until it is applied to a reporting window.",
            code="RATE_IS_NOT_A_QUANTITY", field="opening_litres_raw",
            raw=str(opening_litres_raw), rate_unit=vol.unit,
            interval_required_for_a_rate=True)
    return litres_to_str(vol.litres), str(opening_litres_raw).strip(), vol.unit


def _coerce_opening_state(opening_state):
    if (opening_state or "unknown").lower() == "unknown":
        return "unknown"
    return coerce_state(opening_state)


def _mint_batch(store: Store, actor: Actor, *, project_id, opening, state,
                event_purpose, responsible_person_id, source,
                physical_boundary, lineage=None, opening_raw=None,
                opening_unit="") -> str:
    """Insert batch + revision 1 atomically; with ``lineage`` also records
    the prior-batch link so a physical change keeps its predecessor."""
    batch_id = new_id("BAT")
    rev_id = new_id("REV")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO batches(id,project_id,opening_litres,opening_state,"
            "event_purpose,responsible_person_id,status,created_by_org,"
            "created_by_person,created_at,current_revision_no,opening_raw,"
            "opening_unit) VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)",
            (batch_id, project_id, opening, state, event_purpose,
             responsible_person_id, "draft", actor.acting_org_id,
             actor.person_id, now_iso(), opening_raw, opening_unit or ""))
        conn.execute(
            "INSERT INTO batch_revisions(id,batch_id,revision_no,kind,change_reason,"
            "source,physical_boundary,created_by_person,created_at) "
            "VALUES(?,?,1,'material','Initial draft',?,?,?,?)",
            (rev_id, batch_id, source, physical_boundary,
             actor.person_id, now_iso()))
        payload = {"opening_litres": opening, "state": state,
                   "opening_raw": opening_raw, "opening_unit": opening_unit or ""}
        action = "BATCH_REGISTERED"
        if lineage:
            conn.execute(
                "INSERT INTO batch_lineage_links(id,batch_id,prior_batch_id,"
                "relation,reason,created_by_person,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (new_id("LIN"), batch_id, lineage["prior_batch_id"],
                 lineage["relation"], lineage["reason"], actor.person_id,
                 now_iso()))
            action = "BATCH_RELATED_CREATED"
            payload.update({"prior_batch_id": lineage["prior_batch_id"],
                            "relation": lineage["relation"]})
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=project_id,
                           actor_person_id=actor.person_id, action=action,
                           entity_type="batch", entity_id=batch_id, payload=payload)
    return batch_id


def create_batch(store: Store, actor: Actor, *, project_id, opening_litres_raw=None,
                 opening_state="unknown", event_purpose="", responsible_person_id=None,
                 source="", physical_boundary="") -> dict:
    projects.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "batch_create", project_id=project_id)
    opening, opening_raw, opening_unit = _parse_opening(opening_litres_raw)
    state = _coerce_opening_state(opening_state)
    responsible = _validate_responsible_person(store, responsible_person_id)
    batch_id = _mint_batch(
        store, actor, project_id=project_id, opening=opening, state=state,
        event_purpose=_text(event_purpose), responsible_person_id=responsible,
        source=_text(source), physical_boundary=_text(physical_boundary),
        opening_raw=opening_raw, opening_unit=opening_unit)
    return get_batch(store, actor, batch_id)


def create_related_batch(store: Store, actor: Actor, *, prior_batch_id,
                         opening_litres_raw=None, opening_state="unknown",
                         event_purpose="", responsible_person_id=None,
                         source=None, physical_boundary="",
                         relation="material_change", reason="") -> dict:
    """PR-05 material-change rule: when a physical change means the earlier
    description is no longer representative, mint a new related batch and
    link it to its prior batch in the same transaction.  The predecessor
    (signed or not) is retained untouched; corrections that do not change
    the physical description belong in a reasoned new revision instead."""
    prior = require_batch_access(store, actor, prior_batch_id)
    auth.check_action(store, actor, "batch_create", project_id=prior["project_id"])
    if not _text(reason):
        raise missing_basis("reason")
    if relation not in RELATED_RELATIONS:
        raise validation("relation is not recognised.",
                         allowed=sorted(RELATED_RELATIONS))
    responsible = _validate_responsible_person(store, responsible_person_id)
    opening, opening_raw, opening_unit = _parse_opening(opening_litres_raw)
    state = _coerce_opening_state(opening_state)
    cur = store.q1(
        "SELECT source, physical_boundary FROM batch_revisions WHERE batch_id=? "
        "ORDER BY revision_no DESC LIMIT 1", (prior["id"],))
    batch_id = _mint_batch(
        store, actor, project_id=prior["project_id"], opening=opening, state=state,
        event_purpose=_text(event_purpose) or prior["event_purpose"],
        responsible_person_id=responsible,
        source=_text(source) or (cur["source"] if cur else ""),
        physical_boundary=_text(physical_boundary)
        or (cur["physical_boundary"] if cur else ""),
        lineage={"prior_batch_id": prior["id"], "relation": relation,
                 "reason": _text(reason)},
        opening_raw=opening_raw, opening_unit=opening_unit)
    return get_batch(store, actor, batch_id)


def add_revision(store: Store, actor: Actor, *, batch_id, kind="material",
                 change_reason="", source=None, physical_boundary=None) -> dict:
    batch = require_batch_access(store, actor, batch_id)
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    if batch["status"] == "closed":
        raise validation("A closed batch cannot receive new revisions.",
                         code="BATCH_CLOSED")
    if kind not in {"material", "administrative"}:
        raise validation("revision kind must be material or administrative.",
                         allowed=["material", "administrative"])
    # Material-change rule: correcting a transcription error creates a new
    # revision WITH a reason; the predecessor revision is retained as-is.
    if not _text(change_reason):
        raise missing_basis("change_reason")
    rev_id = new_id("REV")
    with store.tx() as conn:
        cur = conn.execute(
            "SELECT id, revision_no, source, physical_boundary "
            "FROM batch_revisions WHERE batch_id=? "
            "ORDER BY revision_no DESC LIMIT 1", (batch_id,)).fetchone()
        next_no = (cur["revision_no"] + 1) if cur else 1
        # Source/boundary carry forward unless explicitly corrected on the
        # new revision; a successor never silently blanks its predecessor.
        source_text = _text(source) or (cur["source"] if cur else "")
        boundary_text = _text(physical_boundary) \
            or (cur["physical_boundary"] if cur else "")
        conn.execute(
            "INSERT INTO batch_revisions(id,batch_id,revision_no,parent_revision_id,"
            "kind,change_reason,source,physical_boundary,created_by_person,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rev_id, batch_id, next_no, cur["id"] if cur else None, kind,
             _text(change_reason), source_text, boundary_text,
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
    # PR-35/A16: the opening volume keeps its original text and gains its
    # renderings (1,20,000 L = 120 kL = 120 m3), derived from the stored litres.
    batch["opening"] = quantity_view(
        batch.get("opening_litres"), raw=batch.get("opening_raw"),
        unit=batch.get("opening_unit") or "L")
    batch["revisions"] = list_revisions(store, actor, batch_id)
    batch["remaining_opening_litres"] = remaining_parent_volume(store, batch_id)
    batch["lineage"] = batch_lineage(store, actor, batch_id)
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
    if out["quantity"]:
        out["quantity"]["presentation"] = quantity_view(
            q["requested_litres"], raw=q["requested_raw"], unit=q["unit"] or "L")
    out["declarations"] = [dict(r) for r in store.q(
        "SELECT * FROM batch_declarations WHERE revision_id=?", (revision_id,))]
    out["declaration_assertion"] = get_declaration_assertion(store, revision_id)
    return out


def list_revisions(store: Store, actor: Actor, batch_id):
    require_batch_access(store, actor, batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM batch_revisions WHERE batch_id=? ORDER BY revision_no",
        (batch_id,))]


def batch_lineage(store: Store, actor: Actor, batch_id) -> dict:
    """PR-05 prior lineage, observable from both sides: the revision chain
    (parent links), volume splits in which this batch is parent or child,
    and related-batch links from physical (material) changes."""
    require_batch_access(store, actor, batch_id)
    revisions = [{
        "id": r["id"], "revision_no": r["revision_no"],
        "parent_revision_id": r["parent_revision_id"], "kind": r["kind"],
        "sealed_at": r["sealed_at"],
    } for r in store.q(
        "SELECT id, revision_no, parent_revision_id, kind, sealed_at "
        "FROM batch_revisions WHERE batch_id=? ORDER BY revision_no",
        (batch_id,))]
    prior, children = [], []
    for r in store.q(
            "SELECT id, parent_batch_id, allocated_litres, reserved_at "
            "FROM batch_splits WHERE child_batch_id=? ORDER BY reserved_at",
            (batch_id,)):
        prior.append({"relation": "split", "prior_batch_id": r["parent_batch_id"],
                      "child_batch_id": batch_id, "split_id": r["id"],
                      "allocated_litres": r["allocated_litres"],
                      "created_at": r["reserved_at"]})
    for r in store.q(
            "SELECT id, child_batch_id, allocated_litres, reserved_at "
            "FROM batch_splits WHERE parent_batch_id=? ORDER BY reserved_at",
            (batch_id,)):
        children.append({"relation": "split", "prior_batch_id": batch_id,
                         "child_batch_id": r["child_batch_id"],
                         "split_id": r["id"],
                         "allocated_litres": r["allocated_litres"],
                         "created_at": r["reserved_at"]})
    for r in store.q(
            "SELECT id, prior_batch_id, relation, reason, created_at "
            "FROM batch_lineage_links WHERE batch_id=? ORDER BY created_at",
            (batch_id,)):
        prior.append({"relation": r["relation"],
                      "prior_batch_id": r["prior_batch_id"],
                      "child_batch_id": batch_id, "lineage_link_id": r["id"],
                      "reason": r["reason"], "created_at": r["created_at"]})
    for r in store.q(
            "SELECT id, batch_id, relation, reason, created_at "
            "FROM batch_lineage_links WHERE prior_batch_id=? ORDER BY created_at",
            (batch_id,)):
        children.append({"relation": r["relation"], "prior_batch_id": batch_id,
                         "child_batch_id": r["batch_id"],
                         "lineage_link_id": r["id"], "reason": r["reason"],
                         "created_at": r["created_at"]})
    # PR-08 merges: contents flowing into this batch (prior direction) and
    # batches this batch was merged into (child direction).
    for r in store.q(
            "SELECT id, merged_batch_id, reason, created_at FROM batch_merges "
            "WHERE surviving_batch_id=? ORDER BY created_at", (batch_id,)):
        prior.append({"relation": "merge", "prior_batch_id": r["merged_batch_id"],
                      "child_batch_id": batch_id, "merge_id": r["id"],
                      "reason": r["reason"], "created_at": r["created_at"]})
    for r in store.q(
            "SELECT id, surviving_batch_id, reason, created_at FROM batch_merges "
            "WHERE merged_batch_id=? ORDER BY created_at", (batch_id,)):
        children.append({"relation": "merge", "prior_batch_id": batch_id,
                         "child_batch_id": r["surviving_batch_id"],
                         "merge_id": r["id"], "reason": r["reason"],
                         "created_at": r["created_at"]})
    return {"batch_id": batch_id, "revisions": revisions,
            "prior_batches": prior, "child_batches": children}


# ------------------------------------------------------------- assets (PR-05)
def _asset_candidates(store: Store, project_id, asset_type, external_id,
                      facility_id=None):
    """Facility-scoped asset bindings in this project for one typed/scanned
    ID.  Identity is (facility, type, external_id): matching is
    case-insensitive on the external ID (scanners and keyboards disagree
    on case and stray whitespace must not mint a second asset)."""
    sql = ("SELECT ba.facility_id, ba.asset_type, ba.external_id, ba.alias, "
           "ba.revision_id, b.id AS batch_id "
           "FROM batch_assets ba "
           "JOIN batch_revisions r ON r.id=ba.revision_id "
           "JOIN batches b ON b.id=r.batch_id "
           "WHERE b.project_id=? AND ba.asset_type=? "
           "AND UPPER(ba.external_id)=UPPER(?)")
    params = [project_id, asset_type, external_id]
    if facility_id is not None:
        sql += " AND ba.facility_id=?"
        params.append(facility_id)
    sql += " ORDER BY ba.facility_id, b.id, ba.revision_id"
    return [dict(r) for r in store.q(sql, tuple(params))]


def resolve_asset(store: Store, actor: Actor, *, project_id, facility_id=None,
                  asset_type, external_id) -> dict:
    """PR-05: a scan or typed ID resolves only inside the verified context.

    With ``facility_id`` pinned, only bindings at that facility can match -
    the same tank label at another site is a different asset and never
    leaks into the result.  Without a pinned facility, matches spanning
    more than one facility are ambiguous and block with
    ``AMBIGUOUS_ASSET_BINDING`` instead of guessing a site."""
    projects.accessible_project_or_404(store, actor, project_id)
    atype = _text(asset_type).upper()
    if atype not in ASSET_TYPES:
        raise validation("asset_type is not recognised.", allowed=sorted(ASSET_TYPES))
    ext = _text(external_id)
    if not ext:
        raise missing_basis("external_id")
    facility = _text(facility_id) or None
    if facility is not None:
        candidates = _asset_candidates(store, project_id, atype, ext, facility)
        return {"resolved": bool(candidates), "project_id": project_id,
                "facility_id": facility, "asset_type": atype, "external_id": ext,
                "candidates": candidates}
    candidates = _asset_candidates(store, project_id, atype, ext)
    facilities = sorted({c["facility_id"] for c in candidates})
    if len(facilities) > 1:
        raise validation(
            "Asset ID is ambiguous across facilities; pin the verified "
            "facility context before binding.",
            code="AMBIGUOUS_ASSET_BINDING", asset_type=atype, external_id=ext,
            candidate_facilities=facilities)
    return {"resolved": bool(candidates), "project_id": project_id,
            "facility_id": facilities[0] if facilities else None,
            "asset_type": atype, "external_id": ext, "candidates": candidates}


def set_assets(store: Store, actor: Actor, *, revision_id, facility_id,
               assets) -> dict:
    """Bind facility-scoped assets to a draft revision.

    The facility is the verified context and is mandatory: without it a
    typed/scanned ID cannot resolve unambiguously (see ``resolve_asset``).
    The same label may legitimately be reused at another facility - it is
    then a different facility-scoped asset.  IDs are normalised (trimmed,
    type upper-cased) so whitespace/case variants cannot bypass ambiguity
    checks, and a duplicate inside one binding is refused rather than
    silently de-duplicated."""
    facility = _text(facility_id)
    if not facility:
        raise missing_basis("facility_id")
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    require_unsealed(dict(rev))
    batch = require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    normalised, seen = [], set()
    for a in assets or []:
        if not isinstance(a, dict):
            raise validation("assets[] entries must be objects.")
        atype = _text(a.get("asset_type")).upper()
        ext = _text(a.get("external_id"))
        if not ext or not atype:
            raise missing_basis("assets[].external_id/asset_type")
        if atype not in ASSET_TYPES:
            raise validation("asset_type is not recognised.",
                             allowed=sorted(ASSET_TYPES))
        key = (atype, ext.upper())
        if key in seen:
            raise validation(
                "The same asset is bound twice in this revision.",
                code="DUPLICATE_ASSET_BINDING", asset_type=atype, external_id=ext)
        seen.add(key)
        normalised.append((atype, ext, _text(a.get("alias"))))
    with store.tx() as conn:
        conn.execute("DELETE FROM batch_assets WHERE revision_id=?", (revision_id,))
        for atype, ext, alias in normalised:
            conn.execute(
                "INSERT INTO batch_assets(revision_id,facility_id,"
                "asset_type,external_id,alias) VALUES(?,?,?,?,?)",
                (revision_id, facility, atype, ext, alias))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="BATCH_ASSETS_SET", entity_type="batch_revision",
            entity_id=revision_id,
            payload={"facility_id": facility, "count": len(normalised),
                     "assets": [{"asset_type": t, "external_id": e}
                                for t, e, _ in normalised]})
    return get_revision(store, actor, revision_id)


# ------------------------------------------------------------- quantity (PR-06)
_BARE_NUMBER = re.compile(r"^[0-9][0-9,]*(?:\.[0-9]+)?$")
_FIXED_OFFSET = re.compile(r"^([+-])(\d{2}):(\d{2})$")


def _validate_time_zone(value) -> str:
    """PR-06: the time zone is a captured field, not free text (ADR 11).
    Accepts IANA names (``Asia/Kolkata``, ``UTC``) and fixed ±HH:MM offsets."""
    tz = _text(value) or "Asia/Kolkata"
    try:
        ZoneInfo(tz)
        return tz
    except (ZoneInfoNotFoundError, ValueError):
        pass
    m = _FIXED_OFFSET.match(tz)
    if m and int(m.group(2)) <= 14 and int(m.group(3)) <= 59:
        return tz
    raise validation("time_zone is not a recognised IANA name or ±HH:MM offset.",
                     code="INVALID_TIME_ZONE", time_zone=tz,
                     example="Asia/Kolkata")


def set_quantity(store: Store, actor: Actor, *, revision_id, raw=None, unit=None,
                 precision="", basis_of_estimate="", state="measured",
                 rate_unit=None, rate_value=None, rate_basis="",
                 interval_start=None, interval_end=None,
                 time_zone="Asia/Kolkata", measurement_source="") -> dict:
    """Capture a proposal quantity on a draft revision (PR-06, ADR 11).

    Structural rules enforced at this boundary (drafts may still be
    *incomplete* - positivity for a proposal is a check-stage rule):
    raw and normalised values are both retained (including the submitted
    unit); a rate derives a volume only with a complete ordered interval
    and a recorded rate basis; state and value must cohere (``missing``
    has no value, ``zero`` is 0 L, ``measured``/``estimated`` are positive).
    """
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    require_unsealed(dict(rev))
    batch = require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    state = coerce_state(state)
    explicit_unit = _text(unit).upper() or None
    if explicit_unit and explicit_unit not in VOLUME_UNITS \
            and explicit_unit not in RATE_UNITS:
        raise validation("unit is not a recognised volume or rate unit.",
                         field="unit", allowed=sorted(VOLUME_UNITS | RATE_UNITS))
    litres_dec = None
    raw_text = None
    rate_value_parsed = None
    rate_unit_final = None
    unit_used = None
    raw_is_volume = False
    if raw is not None and str(raw).strip():
        original = str(raw).strip()
        parse_text = original
        # Bare number + explicit unit: the number is expressed in that unit.
        if explicit_unit and _BARE_NUMBER.match(original):
            parse_text = f"{original} {explicit_unit}"
        vol = parse_volume(parse_text)
        raw_text = original
        if explicit_unit and explicit_unit != vol.unit:
            same_factor = (
                explicit_unit in VOLUME_UNITS and vol.unit in VOLUME_UNITS
                and VOLUME_UNITS[explicit_unit] == VOLUME_UNITS[vol.unit])
            if not same_factor:
                raise validation(
                    "unit conflicts with the unit in the quantity text.",
                    code="QUANTITY_UNIT_CONFLICT", unit=explicit_unit,
                    raw=original)
        unit_used = vol.unit
        if vol.is_rate:
            rate_value_parsed = vol.value
            rate_unit_final = vol.unit
        else:
            raw_is_volume = True
            litres_dec = vol.litres
    # Separate rate fields must agree with any rate stated in raw text, and
    # must never accompany a volume raw (previously silently ignored).
    rate_unit_param = _text(rate_unit).upper() or None
    if rate_unit_param and not is_rate_unit(rate_unit_param):
        raise validation("rate_unit is not a recognised rate unit.",
                         allowed=sorted(RATE_UNITS))
    if explicit_unit and is_rate_unit(explicit_unit) and raw_text is None \
            and rate_unit_param is None:
        rate_unit_param = explicit_unit
    if rate_value_parsed is None and rate_value is not None:
        if raw_is_volume:
            raise validation(
                "rate_value cannot accompany a volume quantity.",
                code="QUANTITY_FORM_CONFLICT")
        rate_value_parsed = parse_decimal(_text(rate_value))
        if rate_value_parsed < 0:
            raise validation("A rate value cannot be negative.",
                             code="NEGATIVE_QUANTITY", field="rate_value")
        if rate_value_parsed is not None and raw_text is None:
            raw_text = f"{_text(rate_value)} {rate_unit_param}" \
                if rate_unit_param else _text(rate_value)
    elif rate_value_parsed is not None and rate_value is not None:
        supplied = parse_decimal(_text(rate_value))
        if supplied < 0:
            raise validation("A rate value cannot be negative.",
                             code="NEGATIVE_QUANTITY", field="rate_value")
        if supplied != rate_value_parsed:
            raise validation(
                "rate_value conflicts with the rate in the quantity text.",
                code="RATE_VALUE_CONFLICT", rate_value=_text(rate_value))
    if raw_is_volume and rate_unit_param:
        raise validation("rate_unit cannot accompany a volume quantity.",
                         code="QUANTITY_FORM_CONFLICT")
    if rate_unit_param and rate_unit_final and rate_unit_param != rate_unit_final:
        raise validation("rate_unit conflicts with the rate in the quantity text.",
                         code="RATE_VALUE_CONFLICT", rate_unit=rate_unit_param)
    rate_unit_final = rate_unit_final or rate_unit_param
    if rate_value_parsed is not None and rate_unit_final is None:
        raise missing_basis("rate_unit")
    if rate_unit_final and rate_value_parsed is None:
        raise missing_basis("rate value (raw or rate_value)")
    # Proposed window: both bounds or neither, end strictly after start;
    # original bound texts (with their offsets) are retained verbatim.
    start_raw = _text(interval_start) or None
    end_raw = _text(interval_end) or None
    if bool(start_raw) != bool(end_raw):
        raise missing_basis("proposed_interval_end" if start_raw
                            else "proposed_interval_start")
    i_start = parse_instant(start_raw, "proposed_interval_start") if start_raw else None
    i_end = parse_instant(end_raw, "proposed_interval_end") if end_raw else None
    if i_start and i_end and i_end <= i_start:
        raise validation("proposed_interval_end must follow proposed_interval_start.",
                         code="PROPOSED_INTERVAL_INVALID",
                         missing_field="proposed_interval")
    precision_text = _text(precision)
    if precision_text:
        pv = parse_volume(precision_text)
        if pv.is_rate or pv.litres is None or pv.litres <= 0:
            raise validation("precision must be a positive volume.",
                             code="INVALID_PRECISION", precision=precision_text)
    tz_used = _validate_time_zone(time_zone)
    if rate_value_parsed is not None:
        # PR-06/PR-35: no unqualified rate comparison - a complete interval
        # AND a confirmed instrument rate basis are both required (ADR 11).
        if not (i_start and i_end):
            raise validation(
                "A rate requires an explicit proposed interval before it can be "
                "compared to a batch volume.", missing_field="proposed_interval")
        if not _text(rate_basis):
            raise missing_basis("rate_basis")
        litres_dec = derive_volume_from_rate(rate_value_parsed, rate_unit_final,
                                             i_start, i_end)
        unit_used = rate_unit_final
    if unit_used is None:
        unit_used = explicit_unit or "L"
    # State/value coherence: downstream checks key off state, so an
    # incoherent row would adjudicate wrongly (ADR 11).
    incoherent = (
        (state == "missing" and litres_dec is not None)
        or (state == "zero" and litres_dec != Decimal(0))
        or (state in {"measured", "estimated"}
            and (litres_dec is None or litres_dec <= 0)))
    if incoherent:
        raise validation(
            "Quantity state does not cohere with its value: missing has no "
            "value, zero is 0 L, measured/estimated are positive.",
            code="INCONSISTENT_QUANTITY_STATE", state=state,
            litres=litres_to_str(litres_dec))
    litres = litres_to_str(litres_dec)
    with store.tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO batch_quantities(revision_id,requested_raw,"
            "requested_litres,unit,precision,basis_of_estimate,state,rate_unit,"
            "rate_value,rate_basis,proposed_interval_start,proposed_interval_end,"
            "proposed_interval_start_raw,proposed_interval_end_raw,time_zone,"
            "measurement_source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (revision_id, raw_text, litres, unit_used, precision_text,
             _text(basis_of_estimate), state, rate_unit_final,
             litres_to_str(rate_value_parsed), _text(rate_basis),
             i_start.isoformat().replace("+00:00", "Z") if i_start else None,
             i_end.isoformat().replace("+00:00", "Z") if i_end else None,
             start_raw, end_raw, tz_used, _text(measurement_source)))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="BATCH_QUANTITY_SET", entity_type="batch_revision",
                           entity_id=revision_id,
                           payload={"litres": litres, "state": state,
                                    "unit": unit_used})
    return get_revision(store, actor, revision_id)


# ------------------------------------------------------------- declaration (PR-07)
# Implementation extracted to app/declarations.py (PR-7, ADR 12); the names
# are re-exported into this module's namespace for existing call sites.
from .declarations import (add_declaration, actor_can_access_restricted,
                           declaration_completeness, get_declaration_assertion,
                           set_declaration_assertion)


# ------------------------------------------------------------- lineage (PR-08)
def _prior_edges(executor, batch_id) -> set:
    """Direct predecessors of a batch over the union lineage graph:
    split parents, related-link priors, and batches merged into it."""
    priors = set()
    for sql in (
            "SELECT parent_batch_id AS prior FROM batch_splits WHERE child_batch_id=?",
            "SELECT prior_batch_id AS prior FROM batch_lineage_links WHERE batch_id=?",
            "SELECT merged_batch_id AS prior FROM batch_merges WHERE surviving_batch_id=?"):
        for r in executor(sql, (batch_id,)):
            priors.add(r["prior"])
    return priors


def _ancestors(executor, batch_id) -> set:
    """All lineage ancestors of a batch (visited-set bounded, so even a
    hypothetical pre-existing cycle terminates instead of looping)."""
    seen, stack = set(), [batch_id]
    while stack:
        for prior in _prior_edges(executor, stack.pop()):
            if prior not in seen:
                seen.add(prior)
                stack.append(prior)
    return seen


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
        # Graph-integrity checks run inside the write transaction (ADR 13):
        # they read the splits graph, so racing writers must not both pass
        # them before either commits.
        if parent_batch_id == child_batch_id:
            raise validation("A batch cannot split volume into itself.",
                             code="SPLIT_SELF")
        fresh = {r["id"]: dict(r) for r in conn.execute(
            "SELECT id, status, opening_litres FROM batches WHERE id IN (?,?)",
            (parent_batch_id, child_batch_id))}
        if fresh[parent_batch_id]["status"] == "closed" \
                or fresh[child_batch_id]["status"] == "closed":
            raise validation("A closed batch cannot participate in a split.",
                             code="BATCH_CLOSED")
        # Exact re-reservation of the same pair keeps its original code,
        # ahead of the broader coherence checks below.
        dup = conn.execute(
            "SELECT id FROM batch_splits WHERE parent_batch_id=? AND child_batch_id=?",
            (parent_batch_id, child_batch_id)).fetchone()
        if dup:
            raise validation("This child volume is already reserved once.",
                             code="CHILD_ALREADY_RESERVED")
        child_opening = fresh[child_batch_id]["opening_litres"]
        if child_opening is not None and Decimal(child_opening) != allocated:
            raise validation(
                "Split allocation must equal the child's recorded opening "
                "volume; otherwise the child's volume is unaccounted.",
                code="SPLIT_ALLOCATION_MISMATCH",
                allocated_litres=litres_to_str(allocated),
                child_opening_litres=str(child_opening))
        other_parent = conn.execute(
            "SELECT parent_batch_id FROM batch_splits WHERE child_batch_id=?",
            (child_batch_id,)).fetchone()
        if other_parent:
            raise validation(
                "This child batch already has a split parent; its volume "
                "cannot be reserved twice.",
                code="CHILD_ALREADY_HAS_PARENT",
                existing_parent_batch_id=other_parent["parent_batch_id"])
        executor = lambda sql, params: conn.execute(sql, params).fetchall()
        if child_batch_id in _ancestors(executor, parent_batch_id):
            raise validation(
                "This split would make the child's lineage its own ancestor.",
                code="SPLIT_CYCLE")
        existing = conn.execute(
            "SELECT allocated_litres FROM batch_splits WHERE parent_batch_id=?",
            (parent_batch_id,)).fetchall()
        reserved = sum((Decimal(r["allocated_litres"]) for r in existing),
                       Decimal(0))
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


def merge_batches(store: Store, actor: Actor, *, surviving_batch_id,
                  merged_batch_id, reason="") -> dict:
    """PR-08: link two batches by an explicit, reasoned merge.

    The merged batch's contents henceforth belong to the surviving batch's
    lineage; the merged batch closes in the same transaction.  Openings,
    splits, consignments and revisions of both batches are history and are
    never rewritten (ADR 13).  This is a preparer act - distinct from
    duplicate detection, which never merges similar cases automatically.
    """
    survivor = require_batch_access(store, actor, surviving_batch_id)
    merged = require_batch_access(store, actor, merged_batch_id)
    if survivor["project_id"] != merged["project_id"]:
        raise validation("Merged batches must share a project.",
                         code="MERGE_CROSS_PROJECT")
    auth.check_action(store, actor, "lineage_merge",
                      project_id=survivor["project_id"])
    if surviving_batch_id == merged_batch_id:
        raise validation("A batch cannot merge into itself.", code="MERGE_SELF")
    if not _text(reason):
        raise missing_basis("reason")
    merge_id = new_id("MRG")
    with store.tx() as conn:
        if conn.execute("SELECT id FROM batch_merges WHERE merged_batch_id=?",
                        (merged_batch_id,)).fetchone():
            raise validation("This batch has already been merged away.",
                             code="BATCH_ALREADY_MERGED")
        if conn.execute("SELECT id FROM batch_merges WHERE merged_batch_id=?",
                        (surviving_batch_id,)).fetchone():
            raise validation(
                "The surviving batch has itself been merged away; merge "
                "into the batch that absorbed it.",
                code="SURVIVOR_MERGED_AWAY")
        executor = lambda sql, params: conn.execute(sql, params).fetchall()
        if merged_batch_id in _ancestors(executor, surviving_batch_id):
            raise validation(
                "Merging an ancestor into its descendant would cycle the "
                "lineage.",
                code="MERGE_CYCLE")
        stamp = now_iso()
        conn.execute(
            "INSERT INTO batch_merges(id,surviving_batch_id,merged_batch_id,"
            "reason,created_by_person,created_at) VALUES(?,?,?,?,?,?)",
            (merge_id, surviving_batch_id, merged_batch_id, _text(reason),
             actor.person_id, stamp))
        conn.execute(
            "UPDATE batches SET status='closed', closed_at=? WHERE id=?",
            (stamp, merged_batch_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=survivor["project_id"],
                           actor_person_id=actor.person_id,
                           action="BATCH_MERGED", entity_type="batch_merge",
                           entity_id=merge_id,
                           payload={"surviving": surviving_batch_id,
                                    "merged": merged_batch_id,
                                    "reason": _text(reason)})
    return {"merge_id": merge_id, "surviving_batch_id": surviving_batch_id,
            "merged_batch_id": merged_batch_id,
            "lineage": batch_lineage(store, actor, surviving_batch_id)}


# ------------------------------------------- duplicate detection (PRD 04)
def _batch_asset_keys(store: Store, batch_id):
    """Asset bindings of a batch keyed by facility-scoped identity."""
    keys = {}
    for r in store.q(
            "SELECT DISTINCT ba.facility_id, ba.asset_type, ba.external_id, "
            "ba.alias FROM batch_assets ba "
            "JOIN batch_revisions r ON r.id=ba.revision_id "
            "WHERE r.batch_id=? ORDER BY ba.facility_id, ba.asset_type, "
            "ba.external_id", (batch_id,)):
        keys[(r["facility_id"], r["asset_type"], r["external_id"].upper())] = {
            "facility_id": r["facility_id"], "asset_type": r["asset_type"],
            "external_id": r["external_id"], "alias": r["alias"]}
    return keys


def _batch_intervals(store: Store, batch_id) -> list:
    return [{
        "revision_id": r["revision_id"],
        "start": r["proposed_interval_start"],
        "end": r["proposed_interval_end"],
    } for r in store.q(
        "SELECT q.revision_id, q.proposed_interval_start, "
        "q.proposed_interval_end FROM batch_quantities q "
        "JOIN batch_revisions r ON r.id=q.revision_id "
        "WHERE r.batch_id=? AND q.proposed_interval_start IS NOT NULL "
        "AND q.proposed_interval_end IS NOT NULL "
        "ORDER BY q.proposed_interval_start", (batch_id,))]


def _batch_summary(store: Store, batch) -> dict:
    """Side-by-side comparison shape for duplicate review."""
    return {
        "id": batch["id"], "project_id": batch["project_id"],
        "opening_litres": batch["opening_litres"],
        "opening_state": batch["opening_state"],
        "event_purpose": batch["event_purpose"],
        "responsible_person_id": batch["responsible_person_id"],
        "status": batch["status"],
        "current_revision_no": batch["current_revision_no"],
        "created_at": batch["created_at"],
        "assets": sorted(_batch_asset_keys(store, batch["id"]).values(),
                         key=lambda a: (a["facility_id"], a["asset_type"],
                                        a["external_id"].upper())),
        "intervals": _batch_intervals(store, batch["id"]),
    }


def duplicate_candidates(store: Store, actor: Actor, *, batch_id) -> dict:
    """Warn on another batch in the same project reusing the same
    facility/asset external reference, flagging overlapping proposed
    windows.  This only warns and offers a side-by-side review: physical
    records are never merged automatically."""
    batch = require_batch_access(store, actor, batch_id)
    mine = _batch_asset_keys(store, batch["id"])
    my_intervals = _batch_intervals(store, batch["id"])
    warnings = []
    for other in store.q(
            "SELECT * FROM batches WHERE project_id=? AND id<>? "
            "ORDER BY created_at, id", (batch["project_id"], batch["id"])):
        theirs = _batch_asset_keys(store, other["id"])
        shared_keys = sorted(set(mine) & set(theirs))
        # A reused external reference at another facility is legitimate
        # (facility-scoped identity) but still worth a reviewer's eye.
        reused = []
        for (fac, atype, ext), asset in sorted(theirs.items()):
            if fac not in {k[0] for k in mine if k[1:] == (atype, ext)} \
                    and any(k[1:] == (atype, ext) for k in mine):
                reused.append(asset)
        if not shared_keys and not reused:
            continue
        shared = [mine[k] for k in shared_keys]
        other_intervals = _batch_intervals(store, other["id"])
        # Stored instants are UTC-canonical ISO strings, so lexicographic
        # comparison is chronological here.
        overlap = any(i["start"] < j["end"] and j["start"] < i["end"]
                      for i in my_intervals for j in other_intervals)
        if overlap:
            code = "POSSIBLE_DUPLICATE_OVERLAP"
        elif shared_keys:
            code = "POSSIBLE_DUPLICATE_SHARED_ASSET"
        else:
            code = "POSSIBLE_DUPLICATE_REUSED_REFERENCE"
        warnings.append({
            "code": code,
            "other_batch_id": other["id"],
            "shared_assets": shared,
            "reused_references": reused,
            "overlapping_window": overlap,
            "side_by_side": {"batch": _batch_summary(store, batch),
                             "other": _batch_summary(store, other)},
        })
    return {"batch_id": batch["id"], "project_id": batch["project_id"],
            "warnings": warnings, "auto_merge": False}


def record_distinctness(store: Store, actor: Actor, *, batch_id,
                        other_batch_id, basis) -> dict:
    """Log the person and basis for treating two similar cases as distinct.
    There is deliberately no merge path: both records stay independent."""
    batch = require_batch_access(store, actor, batch_id)
    other = require_batch_access(store, actor, other_batch_id)
    if batch["id"] == other["id"]:
        raise validation("A batch cannot be reviewed against itself.",
                         code="DISTINCTNESS_SELF")
    if batch["project_id"] != other["project_id"]:
        raise validation("Distinctness review is within one project.",
                         code="DISTINCTNESS_CROSS_PROJECT")
    if not _text(basis):
        raise missing_basis("basis")
    auth.check_action(store, actor, "batch_save", project_id=batch["project_id"])
    review_id = new_id("DST")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO batch_distinctness_reviews(id,batch_id,other_batch_id,"
            "basis,reviewed_by_person,reviewed_by_org,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (review_id, batch["id"], other["id"], _text(basis),
             actor.person_id, actor.acting_org_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="BATCH_DISTINCTNESS_RECORDED",
                           entity_type="batch", entity_id=batch["id"],
                           payload={"other_batch_id": other["id"],
                                    "basis": _text(basis),
                                    "review_id": review_id})
    row = store.q1("SELECT * FROM batch_distinctness_reviews WHERE id=?",
                   (review_id,))
    return dict(row)


def list_distinctness_reviews(store: Store, actor: Actor, batch_id) -> list:
    require_batch_access(store, actor, batch_id)
    return [dict(r) for r in store.q(
        "SELECT * FROM batch_distinctness_reviews WHERE batch_id=? "
        "ORDER BY created_at, id", (batch_id,))]

