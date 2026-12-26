"""PR-07 declaration capture and completeness (audit PR-7, ADR 12).

Extracted from cases.py along the declaration seam so both modules stay
under the 1000-line ceiling.  ``cases`` re-exports these names for the
existing call sites; batch/revision access helpers are reached through
the cases module at call time (no import cycle at load time).
"""
from __future__ import annotations

from . import auth, cases as _cases
from .auth import Actor
from .db import Store
from .errors import ApiError, validation, missing_basis, concealed_not_found
from .quantities import parse_volume, litres_to_str, VOLUME_UNITS
from .util import new_id, now_iso


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


# ------------------------------------------------------------- declaration (PR-07)
def add_declaration(store: Store, actor: Actor, *, revision_id, additive_name,
                    product_id="", supplier="", sds_version="",
                    reported_amount=None, unit="L", source="",
                    completeness_assertion="", restricted_ref=None,
                    status=None) -> dict:
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    _cases.require_unsealed(dict(rev))
    batch = _cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "declaration_record",
                      project_id=batch["project_id"])
    if not additive_name or not str(additive_name).strip():
        raise missing_basis("additive_name")
    name = _text(additive_name)
    product = _text(product_id)
    supplier_text = _text(supplier)
    assertion_text = _text(completeness_assertion)
    ref = _text(restricted_ref) or None
    unit_norm = _text(unit).upper() or "L"
    if unit_norm not in VOLUME_UNITS:
        raise validation("unit is not a recognised volume unit.",
                         field="unit", allowed=sorted(VOLUME_UNITS))
    if reported_amount is not None and str(reported_amount).strip():
        amt_text = str(reported_amount).strip()
        # Accept either a bare number (unit supplied separately) or a full
        # quantity string such as "5 L" / "0.2 kL".
        vol = parse_volume(amt_text if any(c.isalpha() for c in amt_text)
                           else f"{amt_text} {unit_norm}")
        if vol.litres is None:
            raise validation("Reported amount cannot be a rate unit.",
                             field="reported_amount")
        amount = litres_to_str(vol.litres)
        unit_used = vol.unit
    else:
        amount, unit_used = None, unit_norm
    if status is not None:
        status = _text(status).lower()
        if status not in {"unknown", "declared", "disclosed", "restricted"}:
            raise validation("declaration status is not recognised.",
                             allowed=["unknown", "declared", "disclosed",
                                      "restricted"])
    elif ref:
        status = "restricted"
    elif assertion_text:
        status = "disclosed"
    else:
        status = "declared"
    # Status coherence (ADR 12): labels must not outrun their evidence -
    # a restricted claim without a reference, or a disclosed claim without
    # an assertion, would otherwise satisfy completeness checks vacuously.
    if ref and status != "restricted":
        raise validation(
            "A restricted_ref requires declaration status 'restricted'.",
            code="DECLARATION_STATUS_CONFLICT", declared_status=status)
    if status == "restricted" and not ref:
        raise missing_basis("restricted_ref")
    if status == "disclosed" and not assertion_text:
        raise missing_basis("completeness_assertion")
    # The same additive/product/supplier twice on one revision double-counts
    # the declaration (case/whitespace variants included).
    dup_key = (name.upper(), product.upper(), supplier_text.upper())
    for existing in store.q(
            "SELECT additive_name, product_id, supplier FROM batch_declarations "
            "WHERE revision_id=?", (revision_id,)):
        if (existing["additive_name"].upper(), existing["product_id"].upper(),
                existing["supplier"].upper()) == dup_key:
            raise validation(
                "This additive/product/supplier is already declared on "
                "this revision.",
                code="DUPLICATE_DECLARATION", additive_name=name)
    dec_id = new_id("DEC")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO batch_declarations(id,revision_id,additive_name,product_id,"
            "supplier,sds_version,reported_amount,unit,source,completeness_assertion,"
            "restricted_ref,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (dec_id, revision_id, name, product,
             supplier_text, _text(sds_version), amount, unit_used, _text(source),
             assertion_text, ref, status, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"], actor_person_id=actor.person_id,
                           action="DECLARATION_RECORDED", entity_type="declaration",
                           entity_id=dec_id,
                           payload={"additive": name, "status": status})
    return _cases.get_revision(store, actor, revision_id)


def get_declaration_assertion(store: Store, revision_id):
    row = store.q1("SELECT * FROM batch_declaration_assertions WHERE revision_id=?",
                   (revision_id,))
    return dict(row) if row else None


def set_declaration_assertion(store: Store, actor: Actor, *, revision_id,
                              assertion, basis="") -> dict:
    """PR-07 field contract: the declaration list plus a completeness
    assertion.  ``none`` is the explicit declaration that no additives are
    declared; ``complete`` asserts the recorded entries are the full list.
    Re-assertion replaces the row and is journalled each time."""
    rev = store.q1("SELECT * FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        raise concealed_not_found()
    _cases.require_unsealed(dict(rev))
    batch = _cases.require_batch_access(store, actor, rev["batch_id"])
    auth.check_action(store, actor, "declaration_record",
                      project_id=batch["project_id"])
    value = _text(assertion).lower()
    if value not in {"none", "complete"}:
        raise validation("assertion must be 'none' or 'complete'.",
                         allowed=["none", "complete"])
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO batch_declaration_assertions(revision_id,"
            "assertion,basis,asserted_by_person,asserted_by_org,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (revision_id, value, _text(basis), actor.person_id,
             actor.acting_org_id, now, now))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=batch["project_id"],
                           actor_person_id=actor.person_id,
                           action="DECLARATION_ASSERTION_SET",
                           entity_type="batch_revision", entity_id=revision_id,
                           payload={"assertion": value, "basis": _text(basis)})
    return get_declaration_assertion(store, revision_id)


def actor_can_access_restricted(store: Store, actor: Actor, revision_id) -> bool:
    """PR-07: restricted access is derived server-side from the actor's
    grants (ADR 12) - never from a client-supplied flag.  Fail-closed:
    any authorisation failure (including MFA) means no access."""
    rev = store.q1("SELECT batch_id FROM batch_revisions WHERE id=?", (revision_id,))
    if not rev:
        return False
    batch = store.q1("SELECT project_id FROM batches WHERE id=?", (rev["batch_id"],))
    if not batch:
        return False
    try:
        auth.check_action(store, actor, "restricted_disclosure_access",
                          project_id=batch["project_id"])
        return True
    except ApiError:
        return False


def declaration_completeness(store: Store, revision_id, *,
                             reviewer_can_access_restricted=False) -> dict:
    """PR-07: an unknown component stays visible and blocks; a restricted
    disclosure cannot satisfy a check the reviewer cannot access; an empty
    list is complete only with an explicit declaration of none.  Legacy
    incoherent rows (pre-PR-7 capture) surface as blockers, not passes."""
    blockers = []
    rows = store.q("SELECT * FROM batch_declarations WHERE revision_id=?",
                   (revision_id,))
    for d in rows:
        if d["status"] == "unknown":
            blockers.append({
                "code": "UNKNOWN_COMPONENT",
                "declaration_id": d["id"],
                "message": "An additive is recorded as unknown; it stays visible "
                           "and cannot satisfy a completeness check.",
                "additive_name": d["additive_name"]})
        if d["status"] == "restricted" and not d["restricted_ref"]:
            blockers.append({
                "code": "RESTRICTED_DISCLOSURE_UNREFERENCED",
                "declaration_id": d["id"],
                "message": "An additive is marked restricted but no restricted "
                           "disclosure reference is recorded.",
                "additive_name": d["additive_name"]})
        if d["status"] == "disclosed" and not (d["completeness_assertion"] or "").strip():
            blockers.append({
                "code": "DISCLOSURE_ASSERTION_MISSING",
                "declaration_id": d["id"],
                "message": "An additive is marked disclosed but no completeness "
                           "assertion is recorded.",
                "additive_name": d["additive_name"]})
        if d["restricted_ref"] and not reviewer_can_access_restricted:
            blockers.append({
                "code": "RESTRICTED_DISCLOSURE_INACCESSIBLE",
                "declaration_id": d["id"],
                "message": "A required check cannot be satisfied: the authorised "
                           "reviewer lacks access to the restricted disclosure.",
                "restricted_ref": d["restricted_ref"]})
    assertion_row = get_declaration_assertion(store, revision_id)
    assertion_value = assertion_row["assertion"] if assertion_row else None
    if not rows and assertion_value != "none":
        blockers.append({
            "code": "MISSING_DECLARATION_ASSERTION",
            "message": "No additives are declared and no explicit declaration "
                       "of none is recorded for this revision.",
            "additive_name": None})
    if rows and assertion_value == "none":
        blockers.append({
            "code": "DECLARATION_ASSERTION_CONTRADICTED",
            "message": "The revision asserts that no additives are declared, "
                       "but declaration entries exist.",
            "additive_name": None})
    return {"complete": not blockers, "blockers": blockers,
            "entry_count": len(rows), "assertion": assertion_row}


