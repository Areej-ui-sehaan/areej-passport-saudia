"""PR-66: the smallest sale, rebuilt from the client's redacted copies (Delivery Plan §03).

§03's last instruction before anyone scales anything is to sell the smallest possible thing
once, and then prove it happened in a way a stranger could check:

> Rebuild one phase's trail from the client's redacted copies. Success criteria agreed in
> advance. Four deliverables. An outside reviewer identifies the revision, the receiving party
> and the quantity unaided.

Each of those four sentences is a refusal when it is not met.

**From the client's redacted copies.** The vendor does not hold the originals; it holds copies,
and the client has redacted parts of them. So a copy records its revision, who issued it, who
received it, the direction and quantity of any movement, and **what was redacted and why**
(``REDACTION_NOT_DISCLOSED``). The trail is a *reconstruction* and says so
(``is_a_reconstruction: True``); a redaction over a field the outside reviewer needs — the
revision, the quantity, the receiving party — is a named gap
(``REDACTION_HIDES_A_NEEDED_FIELD``), not a detail.

**Success criteria agreed in advance.** A criterion carries a ``satisfied_when`` and the date it
was agreed, and the phase carries its start date. A criterion dated after the work started is
``CRITERIA_NOT_AGREED_IN_ADVANCE``: a description of the outcome is not a criterion. A threshold
of ``TBD``, ``SATISFACTORY`` or ``GOOD`` is ``CRITERION_IS_NOT_MEASURABLE``. An outcome needs
its evidence (``OUTCOME_NEEDS_EVIDENCE``) and cannot predate the phase.

**Four deliverables.** Not three and not five: the four kinds are one per thing the proof needs
— the signed offer (which revision), the movement record (how much), the receiving record (who)
and the acceptance record (what was agreed). A fifth is
``SMALLEST_SALE_HAS_FOUR_DELIVERABLES``; a missing one is a named gap in the trail.

**An outside reviewer, unaided.** The reviewer states, in their own words, the revision, the
receiving party and the quantity they read. The service compares those to the copies. A
reviewer from the selling organisation is ``REVIEW_IS_NOT_INDEPENDENT``; a review where somebody
helped is ``REVIEW_WAS_NOT_UNAIDED``; a trail with open conflicts cannot be read at all
(``TRAIL_HAS_OPEN_CONFLICTS``); and a wrong or blank reading is
``INDEX_IS_NOT_INDEPENDENTLY_READABLE``, naming which question failed and what the copies say.

**The movement balance is derived, never asserted.** Opening quantity from the signed offer,
plus movements in, less movements out, equals the closing quantity — and where the phase records
a stated closing that disagrees, the report says so rather than choosing a side. Two copies
disagreeing are both kept; the disagreement is a row naming both, and closing it requires naming
a *later* copy (``LATER_DOCUMENT_IS_NOT_LATER`` otherwise), never editing either side.

Nothing here approves a sale, grades a client or pronounces on whether the thing worked. The
report ends at what the copies show and what they cannot (``decides: False``).
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: The four deliverables, one per kind, because that is the smallest sale.
DELIVERABLE_KINDS = ("SIGNED_OFFER", "MOVEMENT_RECORD", "RECEIVING_RECORD",
                     "ACCEPTANCE_RECORD")

#: What a client copy may be.  ``OTHER`` exists so an unexpected document can be kept.
COPY_KINDS = DELIVERABLE_KINDS + ("OTHER",)

#: What the client may have redacted, and what was removed is recorded, never guessed.
REDACTION_CODES = ("REVISION", "QUANTITY", "RECEIVING_PARTY", "PERSON_NAME",
                   "COMMERCIAL_TERMS", "OTHER")

#: Redacting one of these makes the trail unreadable by an outsider.
NEEDED_REDACTIONS = ("REVISION", "QUANTITY", "RECEIVING_PARTY")

#: ``OPENING`` is the quantity the signed offer declares — without a copy of it, an outside
#: reader cannot compute a closing balance from the copies alone.
DIRECTIONS = ("IN", "OUT", "NONE", "OPENING")

#: Thresholds that are not thresholds.
VAGUE_THRESHOLDS = ("TBD", "TBC", "AS AGREED", "SATISFACTORY", "SUFFICIENT",
                    "ACCEPTABLE", "REASONABLE", "GOOD", "NICE", "OK")

RULE = ("One phase of the smallest sale is rebuilt from the client's redacted copies: success "
        "criteria agreed before the work started, four deliverables, a movement balance derived "
        "from the copies, and an outside reviewer who reads the revision, the receiving party "
        "and the quantity unaided. A copy is not an original, a criterion written afterwards is "
        "not a criterion, and a reconstruction is never a verdict on the client.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor):
    auth.check_action(store, actor, "smallest_sale")


def quantity(value) -> str:
    """Indian digit grouping for a quantity: 12000 → ``12,000``, 1000000 → ``10,00,000``."""
    number = int(value)
    digits = str(abs(number))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + tail
    return ("-" if number < 0 else "") + digits


def _phase_or_404(store: Store, actor: Actor, phase_id) -> dict:
    row = store.q1("SELECT * FROM smallest_sales WHERE id=?", (_text(phase_id),))
    if row is None or row["organisation_id"] != actor.acting_org_id:
        raise concealed_not_found()
    return dict(row)


def _require_phase(store: Store, actor: Actor, phase_id) -> dict:
    _org(store, actor)
    return _phase_or_404(store, actor, phase_id)


# -------------------------------------------------------------------- phase --
def open_phase(store: Store, actor: Actor, *, label, scope, client_ref, agreed_on,
               started_on, opening_quantity_raw=0, unit="litres",
               stated_closing_quantity_raw=None) -> dict:
    """One phase of the smallest sale, with the opening quantity the signed offer declares."""
    _org(store, actor)
    for field, value, hint in (
            ("label", label, "what this phase is"),
            ("scope", scope, "what the smallest sale covers"),
            ("client_ref", client_ref, "who the client is (fictional)")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    agreed = parse_date(agreed_on, "agreed_on")
    started = parse_date(started_on, "started_on")
    if agreed > started:
        raise ApiError(422, "OFFER_AGREED_AFTER_THE_PHASE_STARTED",
                       "The offer is agreed before the work starts; otherwise the criteria in "
                       "it cannot have been agreed in advance.",
                       agreed_on=str(agreed), started_on=str(started),
                       next_actions=["CORRECT_THE_DATES"])
    try:
        opening = int(opening_quantity_raw or 0)
    except (TypeError, ValueError):
        raise validation("opening_quantity_raw must be a whole number.",
                         code="QUANTITY_NOT_A_NUMBER")
    if opening < 0:
        raise validation("An opening quantity cannot be negative.", code="QUANTITY_NEGATIVE")
    stated = None
    if stated_closing_quantity_raw is not None and str(stated_closing_quantity_raw) != "":
        try:
            stated = int(stated_closing_quantity_raw)
        except (TypeError, ValueError):
            raise validation("stated_closing_quantity_raw must be a whole number.",
                             code="QUANTITY_NOT_A_NUMBER")
    phase_id = new_id("SSP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO smallest_sales(id,organisation_id,label,scope,client_ref,agreed_on,"
            "started_on,opening_quantity_raw,unit,stated_closing_quantity_raw,created_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (phase_id, actor.acting_org_id, _text(label), _text(scope), _text(client_ref),
             str(agreed), str(started), opening, _text(unit) or "litres", stated,
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="SMALLEST_SALE_OPENED", entity_type="smallest_sale",
                           entity_id=phase_id,
                           payload={"label": _text(label), "client_ref": _text(client_ref),
                                    "opening_quantity_raw": opening})
    return rebuild_trail(store, actor, phase_id)


def _criteria(store: Store, phase: dict) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM sale_criteria WHERE phase_id=? ORDER BY agreed_on, criterion_ref",
        (phase["id"],))]


def _deliverables(store: Store, phase: dict) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM sale_deliverables WHERE phase_id=? ORDER BY kind", (phase["id"],))]


def _copies(store: Store, phase: dict) -> list:
    return [dict(r) for r in store.q(
        "SELECT * FROM client_copies WHERE phase_id=? ORDER BY document_date, copy_ref",
        (phase["id"],))]


def _public_phase(phase: dict) -> dict:
    return {key: phase[key] for key in (
        "id", "label", "scope", "client_ref", "agreed_on", "started_on",
        "opening_quantity_raw", "unit", "stated_closing_quantity_raw",
        "created_by", "created_at")}


# ---------------------------------------------------------------- criteria --
def record_criterion(store: Store, actor: Actor, phase_id, *, criterion_ref, statement,
                     satisfied_when, agreed_on, agreed_with, basis_ref) -> dict:
    """A success criterion, agreed before the work started, with a threshold to measure."""
    phase = _require_phase(store, actor, phase_id)
    ref = _text(criterion_ref)
    if not ref:
        raise missing_basis("criterion_ref")
    for field, value, hint in (
            ("statement", statement, "what is being promised"),
            ("satisfied_when", satisfied_when, "the threshold that settles it"),
            ("agreed_with", agreed_with, "the party who agreed it"),
            ("basis_ref", basis_ref, "where the agreement is recorded")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    agreed = parse_date(agreed_on, "agreed_on")
    started = parse_date(phase["started_on"], "started_on")
    if agreed > started:
        raise ApiError(
            422, "CRITERIA_NOT_AGREED_IN_ADVANCE",
            "This criterion is dated after the phase started. A threshold written once the "
            "outcome is known describes the outcome; it cannot judge it.",
            criterion_ref=ref, agreed_on=str(agreed), phase_started_on=str(started),
            next_actions=["AGREE_THE_CRITERIA_BEFORE_THE_WORK",
                          "WITHDRAW_THE_CRITERION_AND_RECORD_A_NEW_ONE"])
    threshold = _text(satisfied_when).upper()
    if threshold.strip(" .") in VAGUE_THRESHOLDS:
        raise ApiError(
            422, "CRITERION_IS_NOT_MEASURABLE",
            "That threshold cannot settle anything: somebody will argue about it afterwards. "
            "State what a reader would measure — a number, a count, a signed acceptance.",
            criterion_ref=ref, satisfied_when=_text(satisfied_when),
            next_actions=["STATE_A_MEASURABLE_THRESHOLD"])
    if store.q1("SELECT id FROM sale_criteria WHERE phase_id=? AND criterion_ref=?",
                (phase["id"], ref)) is not None:
        raise ApiError(409, "CRITERION_ALREADY_RECORDED",
                       "That criterion reference is already on this phase.",
                       criterion_ref=ref, next_actions=["AMEND_THE_EXISTING_CRITERION"])
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO sale_criteria(id,phase_id,criterion_ref,statement,satisfied_when,"
            "agreed_on,agreed_with,basis_ref,recorded_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (new_id("CRT"), phase["id"], ref, _text(statement), _text(satisfied_when),
             str(agreed), _text(agreed_with), _text(basis_ref), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="SUCCESS_CRITERION_AGREED", entity_type="sale_criterion",
                           entity_id=f"{phase['id']}:{ref}",
                           payload={"criterion_ref": ref, "agreed_on": str(agreed),
                                    "satisfied_when": _text(satisfied_when)})
    return rebuild_trail(store, actor, phase_id)


def record_criterion_outcome(store: Store, actor: Actor, phase_id, criterion_ref, *,
                             met, evidence_ref, on) -> dict:
    """What happened against the criterion — with the evidence, or not at all."""
    phase = _require_phase(store, actor, phase_id)
    row = store.q1("SELECT * FROM sale_criteria WHERE phase_id=? AND criterion_ref=?",
                   (phase["id"], _text(criterion_ref)))
    if row is None:
        raise concealed_not_found()
    if row["met"] is not None:
        raise ApiError(409, "OUTCOME_ALREADY_RECORDED",
                       "That criterion already has an outcome on this phase.",
                       criterion_ref=row["criterion_ref"], next_actions=["AMEND_THE_OUTCOME"])
    if not _text(evidence_ref):
        raise ApiError(
            422, "OUTCOME_NEEDS_EVIDENCE",
            "An outcome is recorded with what shows it — the acceptance, the log, the count. "
            "Otherwise the phase reports an opinion about itself.",
            criterion_ref=row["criterion_ref"], next_actions=["RECORD_THE_EVIDENCE"])
    when = parse_date(on, "on")
    if when < parse_date(phase["started_on"], "started_on"):
        raise ApiError(422, "OUTCOME_PRECEDES_THE_PHASE",
                       "An outcome cannot be dated before the phase began.",
                       criterion_ref=row["criterion_ref"], on=str(when),
                       next_actions=["CORRECT_THE_DATE"])
    with store.tx() as conn:
        conn.execute("UPDATE sale_criteria SET met=?, met_evidence_ref=?, met_on=? WHERE id=?",
                     (1 if met else 0, _text(evidence_ref), str(when), row["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="CRITERION_OUTCOME_RECORDED", entity_type="sale_criterion",
                           entity_id=row["id"],
                           payload={"criterion_ref": row["criterion_ref"], "met": bool(met),
                                    "evidence_ref": _text(evidence_ref), "on": str(when)})
    return rebuild_trail(store, actor, phase_id)


# -------------------------------------------------------------- deliverables --
def record_deliverable(store: Store, actor: Actor, phase_id, *, deliverable_ref, kind,
                       what, due_on="", delivered_on="", source_ref="") -> dict:
    """One of exactly four deliverables."""
    phase = _require_phase(store, actor, phase_id)
    ref = _text(deliverable_ref)
    if not ref:
        raise missing_basis("deliverable_ref")
    wanted = _text(kind).upper()
    if wanted not in DELIVERABLE_KINDS:
        raise validation("deliverable kind is not recognised.", code="DELIVERABLE_KIND_NOT_RECOGNISED",
                         allowed=list(DELIVERABLE_KINDS))
    if not _text(what):
        raise missing_basis("what (the deliverable, in words)")
    existing = _deliverables(store, phase)
    if any(item["kind"] == wanted for item in existing):
        raise ApiError(
            409, "SMALLEST_SALE_HAS_FOUR_DELIVERABLES",
            "This phase already has its deliverable of that kind. The smallest sale has four "
            "deliverables — signed offer, movement record, receiving record, acceptance record "
            "— and a fifth is a bigger sale pretending to be this one.",
            kind=wanted, recorded=[item["kind"] for item in existing],
            allowed=list(DELIVERABLE_KINDS),
            next_actions=["RECORD_THE_ONE_THAT_IS_MISSING", "SCOPE_A_SEPARATE_PHASE"])
    if len(existing) >= len(DELIVERABLE_KINDS):
        raise ApiError(
            409, "SMALLEST_SALE_HAS_FOUR_DELIVERABLES",
            "All four deliverables are already recorded on this phase. Anything further belongs "
            "to a second phase, so the smallest sale stays the smallest.",
            recorded=list(DELIVERABLE_KINDS), next_actions=["SCOPE_A_SEPARATE_PHASE"])
    delivered = ""
    if _text(delivered_on):
        delivered = str(parse_date(delivered_on, "delivered_on"))
        if delivered < phase["started_on"]:
            raise ApiError(422, "DELIVERED_BEFORE_THE_PHASE_STARTED",
                           "A deliverable cannot be delivered before the phase it belongs to.",
                           deliverable_ref=ref, delivered_on=delivered,
                           phase_started_on=phase["started_on"],
                           next_actions=["CORRECT_THE_DATE"])
    due = str(parse_date(due_on, "due_on")) if _text(due_on) else ""
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO sale_deliverables(id,phase_id,deliverable_ref,kind,what,due_on,"
            "delivered_on,source_ref,recorded_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (new_id("DLV"), phase["id"], ref, wanted, _text(what), due, delivered,
             _text(source_ref), now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="DELIVERABLE_RECORDED", entity_type="sale_deliverable",
                           entity_id=f"{phase['id']}:{wanted}",
                           payload={"deliverable_ref": ref, "kind": wanted,
                                    "delivered_on": delivered})
    return rebuild_trail(store, actor, phase_id)


# --------------------------------------------------------------- client copies --
def record_copy(store: Store, actor: Actor, phase_id, *, copy_ref, document_ref, doc_kind,
                revision_label, document_date, source_ref, issued_by="", received_by="",
                direction="NONE", quantity_raw=None, redacted=False, redactions=None,
                legible=True) -> dict:
    """One redacted copy the client sent — the only thing the trail is rebuilt from."""
    phase = _require_phase(store, actor, phase_id)
    ref = _text(copy_ref)
    if not ref:
        raise missing_basis("copy_ref")
    kind = _text(doc_kind).upper()
    if kind not in COPY_KINDS:
        raise validation("doc_kind is not recognised.", code="COPY_KIND_NOT_RECOGNISED",
                         allowed=list(COPY_KINDS))
    document = _text(document_ref)
    if not document:
        raise ApiError(422, "COPY_NEEDS_A_DOCUMENT_REF",
                       "A copy is filed under the reference the document itself carries. Two "
                       "copies of one document that disagree are a conflict; two documents that "
                       "both moved water are not.",
                       copy_ref=ref, next_actions=["RECORD_THE_DOCUMENTS_OWN_REFERENCE"])
    revision = _text(revision_label)
    if not revision:
        raise ApiError(422, "COPY_NEEDS_A_REVISION",
                       "A copy is filed under the revision it carries; without it the trail "
                       "cannot say which version the reviewer is reading.",
                       copy_ref=ref, next_actions=["RECORD_THE_REVISION_LABEL"])
    if not _text(source_ref):
        raise ApiError(422, "COPY_NEEDS_A_SOURCE",
                       "A copy records where it came from — which client, on what date, by what "
                       "channel — because a copy with no provenance is an assertion.",
                       copy_ref=ref, next_actions=["RECORD_WHERE_THE_COPY_CAME_FROM"])
    when = str(parse_date(document_date, "document_date"))
    codes = [_text(code).upper() for code in (redactions or []) if _text(code)]
    unknown = [code for code in codes if code not in REDACTION_CODES]
    if unknown:
        raise validation("A redaction code is not recognised.",
                         code="REDACTION_CODE_NOT_RECOGNISED", given=unknown,
                         allowed=list(REDACTION_CODES))
    if redacted and not codes:
        raise ApiError(
            422, "REDACTION_NOT_DISCLOSED",
            "This copy is marked redacted, so it says what was removed and why. An undisclosed "
            "redaction is indistinguishable from a document that never had the field.",
            copy_ref=ref, next_actions=["RECORD_WHAT_WAS_REDACTED"])
    if codes and not redacted:
        raise ApiError(422, "REDACTIONS_WITHOUT_A_REDACTION_FLAG",
                       "Redactions are listed on a copy that is marked redacted; otherwise the "
                       "record contradicts itself.", copy_ref=ref,
                       next_actions=["MARK_THE_COPY_AS_REDACTED"])
    move = _text(direction).upper() or "NONE"
    if move not in DIRECTIONS:
        raise validation("direction is not recognised.", code="DIRECTION_NOT_RECOGNISED",
                         allowed=list(DIRECTIONS))
    amount = None
    if move in ("IN", "OUT", "OPENING"):
        if quantity_raw is None or str(quantity_raw) == "":
            raise ApiError(422, "MOVEMENT_NEEDS_A_QUANTITY",
                           "A movement copy carries the quantity that moved; without it there "
                           "is no movement to trace.", copy_ref=ref, direction=move,
                           next_actions=["RECORD_THE_QUANTITY"])
        try:
            amount = int(quantity_raw)
        except (TypeError, ValueError):
            raise validation("quantity_raw must be a whole number.",
                             code="QUANTITY_NOT_A_NUMBER")
        if amount < 0 or (amount == 0 and move != "OPENING"):
            raise ApiError(422, "QUANTITY_NOT_POSITIVE",
                           "A movement of nothing is not a movement; direction says which way it "
                           "went.", copy_ref=ref, next_actions=["CORRECT_THE_QUANTITY"])
    elif quantity_raw is not None and str(quantity_raw) != "":
        raise ApiError(
            422, "QUANTITY_WITHOUT_A_DIRECTION",
            "A quantity on a copy whose direction is NONE would be counted twice or not at "
            "all. Record the direction the quantity moved.",
            copy_ref=ref, next_actions=["RECORD_THE_DIRECTION"])
    if kind == "RECEIVING_RECORD" and not _text(received_by):
        raise ApiError(422, "RECEIVING_RECORD_NEEDS_A_PARTY",
                       "A receiving record names who received it; that party is one of the three "
                       "things the outside reviewer has to identify.",
                       copy_ref=ref, next_actions=["RECORD_THE_RECEIVING_PARTY"])
    if store.q1("SELECT id FROM client_copies WHERE phase_id=? AND copy_ref=?",
                (phase["id"], ref)) is not None:
        raise ApiError(409, "COPY_ALREADY_RECORDED",
                       "That copy reference is already on this phase.",
                       copy_ref=ref, next_actions=["AMEND_THE_EXISTING_COPY"])
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO client_copies(id,phase_id,copy_ref,document_ref,doc_kind,"
            "revision_label,issued_by,received_by,direction,quantity_raw,document_date,redacted,"
            "redactions_json,legible,source_ref,recorded_by,recorded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("CPY"), phase["id"], ref, document, kind, revision, _text(issued_by),
             _text(received_by), move, amount, when, 1 if redacted else 0,
             json.dumps(sorted(set(codes))), 1 if legible else 0, _text(source_ref),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="CLIENT_COPY_RECORDED", entity_type="client_copy",
                           entity_id=f"{phase['id']}:{ref}",
                           payload={"copy_ref": ref, "document_ref": document,
                                    "doc_kind": kind, "revision": revision,
                                    "direction": move, "quantity_raw": amount,
                                    "redactions": sorted(set(codes))})
    return rebuild_trail(store, actor, phase_id)


# ---------------------------------------------------------------- the trail --
def _conflict_keys(copies: list) -> dict:
    """Group copies by the document they are copies of — the place a reader could be misled.

    Two copies of *the same document* disagreeing is a conflict. Two different documents that
    both moved water are not: a phase legitimately has an inbound and an outbound note with
    different quantities on the same revision.
    """
    groups = {}
    for copy in copies:
        key = f"{copy['doc_kind']}:{copy['document_ref'].strip().casefold()}"
        groups.setdefault(key, {"doc_kind": copy["doc_kind"],
                                "document_ref": copy["document_ref"],
                                "revision_label": copy["revision_label"],
                                "copies": []})
        groups[key]["copies"].append(copy)
    return groups


def _conflicts(copies: list, closures: dict) -> list:
    out = []
    for key, group in _conflict_keys(copies).items():
        members = group["copies"]
        if len(members) < 2:
            continue
        for dimension in ("quantity_raw", "revision_label", "received_by", "direction"):
            values = {str(member[dimension]).strip().casefold() for member in members}
            if len(values) < 2:
                continue
            closure = closures.get(key)
            out.append({
                "key": key,
                "doc_kind": group["doc_kind"],
                "document_ref": group["document_ref"],
                "dimension": dimension,
                "values": [{"copy_ref": member["copy_ref"],
                            "value": member[dimension],
                            "document_date": member["document_date"]}
                           for member in members],
                "closed_by": ({"later_copy_ref": closure["later_copy_ref"],
                               "basis_ref": closure["basis_ref"]} if closure else None),
                "is_open": closure is None,
                "means": ("Two copies of the same document disagree here. Both are kept; the "
                          "disagreement is closed by naming a later document, never by editing "
                          "either side."),
            })
    return out


def _revision_the_trail_stands_at(copies: list):
    """The revision on the signed offer — the version of the deal this phase ran under.

    Not the revision of the newest copy in the pile: a later movement note or acceptance does
    not re-version what was sold. If no offer copy has been filed yet, the latest copy answers.
    """
    if not copies:
        return None, ""
    offers = [copy for copy in copies if copy["doc_kind"] == "SIGNED_OFFER"] or copies
    latest = sorted(offers, key=lambda copy: (copy["document_date"], copy["copy_ref"]))[-1]
    return latest["revision_label"], latest["copy_ref"]


def _receiving_party(copies: list):
    for kind in ("RECEIVING_RECORD", "ACCEPTANCE_RECORD", "SIGNED_OFFER", "MOVEMENT_RECORD"):
        named = [copy for copy in copies if copy["doc_kind"] == kind and copy["received_by"]]
        if named:
            latest = sorted(named, key=lambda copy: (copy["document_date"],
                                                     copy["copy_ref"]))[-1]
            return latest["received_by"], latest["copy_ref"]
    with_party = [copy for copy in copies if copy["received_by"]]
    if with_party:
        latest = sorted(with_party, key=lambda copy: (copy["document_date"],
                                                     copy["copy_ref"]))[-1]
        return latest["received_by"], latest["copy_ref"]
    return None, ""


def _effective(copies: list) -> list:
    """One copy per document: the latest it was re-issued.

    A client may send the same document twice — a re-issue, a re-scan, a corrected revision. The
    trail counts each *document* once, using its latest copy, so a phase cannot double-count a
    movement by filing the same note twice.
    """
    latest = {}
    for copy in copies:
        key = (copy["doc_kind"], copy["document_ref"].strip().casefold())
        current = latest.get(key)
        if current is None or (copy["document_date"], copy["copy_ref"]) > (
                current["document_date"], current["copy_ref"]):
            latest[key] = copy
    return sorted(latest.values(), key=lambda copy: (copy["document_date"], copy["copy_ref"]))


def _trail(store: Store, phase: dict, criteria: list, deliverables: list,
           copies: list, closures: dict) -> dict:
    conflicts = _conflicts(copies, closures)
    open_conflicts = [item for item in conflicts if item["is_open"]]
    effective = _effective(copies)
    ins = sum(copy["quantity_raw"] or 0 for copy in effective if copy["direction"] == "IN")
    outs = sum(copy["quantity_raw"] or 0 for copy in effective if copy["direction"] == "OUT")
    openings = [copy for copy in effective if copy["direction"] == "OPENING"]
    opening_on_the_copies = (sorted(openings, key=lambda copy: (copy["document_date"],
                                                                copy["copy_ref"]))[-1]
                             if openings else None)
    phase_opening = int(phase["opening_quantity_raw"] or 0)
    opening = (int(opening_on_the_copies["quantity_raw"] or 0)
               if opening_on_the_copies is not None else phase_opening)
    closing = opening + ins - outs
    unit = phase["unit"]

    missing = []
    recorded_kinds = {item["kind"] for item in deliverables}
    for kind in DELIVERABLE_KINDS:
        if kind not in recorded_kinds:
            missing.append({"what": "DELIVERABLE_NOT_RECORDED", "kind": kind,
                            "next_action": "RECORD_THE_DELIVERABLE"})
        elif not any(copy["doc_kind"] == kind for copy in effective):
            missing.append({"what": "NO_CLIENT_COPY", "kind": kind,
                            "next_action": "OBTAIN_THE_CLIENT_COPY"})
    moving = any(copy["direction"] in ("IN", "OUT") for copy in effective)
    if effective and not moving:
        missing.append({"what": "NO_MOVEMENT_RECORDS",
                        "next_action": "OBTAIN_A_MOVEMENT_COPY"})
    if effective and opening_on_the_copies is None:
        missing.append({"what": "NO_OPENING_QUANTITY_ON_THE_COPIES",
                        "next_action": "OBTAIN_THE_SIGNED_OFFER_COPY_WITH_THE_OPENING"})
    elif opening_on_the_copies is not None and int(
            opening_on_the_copies["quantity_raw"] or 0) != phase_opening:
        missing.append({"what": "OPENING_QUANTITY_DIFFERS_FROM_THE_COPY",
                        "on_the_phase": phase_opening,
                        "on_the_copies": int(opening_on_the_copies["quantity_raw"] or 0),
                        "copy_ref": opening_on_the_copies["copy_ref"],
                        "next_action": "CORRECT_THE_PHASE_RECORD"})
    for copy in effective:
        codes = json.loads(copy["redactions_json"] or "[]")
        hidden = [code for code in codes if code in NEEDED_REDACTIONS]
        if hidden:
            missing.append({"what": "REDACTION_HIDES_A_NEEDED_FIELD", "copy_ref": copy["copy_ref"],
                            "redacted": hidden,
                            "next_action": "ASK_THE_CLIENT_FOR_THE_UNREDACTED_FIELD"})
        if not copy["legible"]:
            missing.append({"what": "COPY_NOT_LEGIBLE", "copy_ref": copy["copy_ref"],
                            "next_action": "OBTAIN_A_LEGIBLE_COPY"})
        if copy["direction"] in ("IN", "OUT", "OPENING") and "QUANTITY" in codes:
            missing.append({"what": "MOVEMENT_QUANTITY_IS_REDACTED",
                            "copy_ref": copy["copy_ref"],
                            "next_action": "ASK_THE_CLIENT_FOR_THE_QUANTITY"})

    quantity_conflicts = [item for item in open_conflicts
                          if item["dimension"] == "quantity_raw"]
    quantity_hidden = any("QUANTITY" in json.loads(copy["redactions_json"] or "[]")
                          and copy["direction"] in ("IN", "OUT", "OPENING")
                          for copy in effective)
    illegible_movement = any(not copy["legible"]
                             and copy["direction"] in ("IN", "OUT", "OPENING")
                             for copy in effective)
    reliable = not quantity_conflicts and not quantity_hidden and not illegible_movement
    balance_derivable = reliable and opening_on_the_copies is not None
    stated = phase["stated_closing_quantity_raw"]
    reconciles = None
    note = ""
    if not reliable:
        reconciles = False
        note = ("The balance is not reliable: the copies disagree, hide or cannot be read where "
                "the quantities are.")
    elif stated is None:
        reconciles = True
        note = "No closing quantity was stated, so the movement balance stands on the copies."
    elif int(stated) == closing:
        reconciles = True
        note = "The stated closing quantity agrees with the movements in the copies."
    else:
        reconciles = False
        note = (f"The stated closing quantity ({quantity(stated)}) differs from the movements in "
                f"the copies ({quantity(closing)}). Both are kept; the report does not choose.")

    revision, revision_copy = _revision_the_trail_stands_at(effective)
    party, party_copy = _receiving_party(effective)
    return {
        "copies": [{**{key: copy[key] for key in (
            "copy_ref", "document_ref", "doc_kind", "revision_label", "issued_by",
            "received_by", "direction", "quantity_raw", "document_date", "source_ref")},
            "redacted": bool(copy["redacted"]),
            "redactions": json.loads(copy["redactions_json"] or "[]"),
            "legible": bool(copy["legible"]),
            "effective": copy["copy_ref"] in {item["copy_ref"] for item in effective},
        } for copy in copies],
        "count": len(copies),
        "documents_counted": len(effective),
        "superseded_copies": len(copies) - len(effective),
        "movements": {"in": ins, "out": outs,
                      "in_display": quantity(ins), "out_display": quantity(outs)},
        "opening_quantity_raw": opening,
        "opening_read_from": (opening_on_the_copies["copy_ref"]
                              if opening_on_the_copies is not None else "the phase record"),
        "opening_on_the_copies_raw": (int(opening_on_the_copies["quantity_raw"] or 0)
                                      if opening_on_the_copies is not None else None),
        "closing_quantity_raw": closing,
        "closing_display": f"{quantity(closing)} {unit}",
        "stated_closing_quantity_raw": stated,
        "reconciles": reconciles,
        "balance_note": note,
        "reliable": reliable,
        "balance_derivable_from_the_copies": balance_derivable,
        "revision_the_trail_stands_at": revision,
        "revision_read_from": revision_copy,
        "receiving_party_on_the_record": party,
        "receiving_party_read_from": party_copy,
        "conflicts": conflicts,
        "open_conflict_count": len(open_conflicts),
        "missing": missing,
        "gap_count": len(missing) + len(open_conflicts),
        "is_a_reconstruction": True,
        "origins_held_by": "the client",
        "originals_held_by": phase["client_ref"],
        "a_copy_is_not_an_original": True,
        "the_copies_win": ("Where a copy and this record disagree about a quantity, the trail "
                           "uses the copy and reports the difference."),
        "counting_rule": ("One contribution per document, from its latest copy — so the same "
                          "movement filed twice is not counted twice."),
    }


def _review(store: Store, phase: dict) -> dict:
    rows = [dict(r) for r in store.q(
        "SELECT * FROM outside_reviews WHERE phase_id=? ORDER BY reviewed_on, recorded_at",
        (phase["id"],))]
    if not rows:
        return None
    latest = rows[-1]
    return {
        "reviewer_ref": latest["reviewer_ref"],
        "reviewer_org_ref": latest["reviewer_org_ref"],
        "from_the_selling_organisation": bool(latest["from_the_selling_organisation"]),
        "unaided": bool(latest["unaided"]),
        "revision_said": latest["revision_said"],
        "receiving_party_said": latest["receiving_party_said"],
        "quantity_said": latest["quantity_said"],
        "basis_ref": latest["basis_ref"],
        "reviewed_on": latest["reviewed_on"],
        "outcome": latest["outcome"],
        "independently_readable": latest["outcome"] == "INDEPENDENTLY_READABLE",
        "review_count": len(rows),
        "means": ("An outside party read the client's redacted copies without help and stated "
                  "the revision, the receiving party and the quantity in their own words; the "
                  "record compares their reading to what the copies say."),
    }


def rebuild_trail(store: Store, actor: Actor, phase_id) -> dict:
    """Rebuild the phase's trail from the client's redacted copies."""
    phase = _require_phase(store, actor, phase_id)
    criteria = _criteria(store, phase)
    deliverables = _deliverables(store, phase)
    copies = _copies(store, phase)
    closures = {row["conflict_key"]: dict(row) for row in store.q(
        "SELECT * FROM conflict_closures WHERE phase_id=?", (phase["id"],))}
    trail = _trail(store, phase, criteria, deliverables, copies, closures)
    review = _review(store, phase)
    started = phase["started_on"]
    public_criteria = [{
        "criterion_ref": row["criterion_ref"],
        "statement": row["statement"],
        "satisfied_when": row["satisfied_when"],
        "agreed_on": row["agreed_on"],
        "agreed_with": row["agreed_with"],
        "agreed_in_advance": row["agreed_on"] <= started,
        "met": None if row["met"] is None else bool(row["met"]),
        "met_evidence_ref": row["met_evidence_ref"],
        "met_on": row["met_on"],
    } for row in criteria]
    public_deliverables = [{
        "deliverable_ref": row["deliverable_ref"],
        "kind": row["kind"],
        "what": row["what"],
        "due_on": row["due_on"],
        "delivered_on": row["delivered_on"],
        "copy_present": any(copy["doc_kind"] == row["kind"] for copy in copies),
    } for row in deliverables]
    missing_kinds = [kind for kind in DELIVERABLE_KINDS
                     if kind not in {row["kind"] for row in deliverables}]
    if not copies:
        state = "NO_COPIES_YET"
    elif trail["gap_count"]:
        state = "TRAIL_REBUILT_WITH_GAPS"
    elif review and review["independently_readable"]:
        state = "TRAIL_REBUILT_AND_INDEPENDENTLY_READ"
    else:
        state = "TRAIL_REBUILT"
    return {
        "phase": _public_phase(phase),
        "state": state,
        "success_criteria": public_criteria,
        "criteria_count": len(public_criteria),
        "criteria_all_agreed_in_advance": all(item["agreed_in_advance"]
                                              for item in public_criteria),
        "unrecorded_outcomes": [item["criterion_ref"] for item in public_criteria
                                if item["met"] is None],
        "deliverables": public_deliverables,
        "four_deliverables": {
            "required": list(DELIVERABLE_KINDS),
            "recorded": [row["kind"] for row in deliverables],
            "missing": missing_kinds,
            "counted": len(deliverables),
        },
        "trail": trail,
        "review": review,
        "independently_readable": bool(review and review["independently_readable"]),
        "decides": False,
        "not_a_purchase_recommendation": True,
        "no_verdict_on_the_client": True,
        "rule": RULE,
    }


def list_phases(store: Store, actor: Actor) -> dict:
    _org(store, actor)
    rows = [dict(r) for r in store.q(
        "SELECT id FROM smallest_sales WHERE organisation_id=? ORDER BY started_on, id",
        (actor.acting_org_id,))]
    return {"count": len(rows), "phases": [rebuild_trail(store, actor, row["id"])
                                           for row in rows], "rule": RULE}


def get_phase(store: Store, actor: Actor, phase_id) -> dict:
    return rebuild_trail(store, actor, phase_id)


# ------------------------------------------------------------------ conflicts --
def close_conflict(store: Store, actor: Actor, phase_id, conflict_key, *,
                   later_copy_ref, basis_ref) -> dict:
    """Close a disagreement between two copies by naming a later document."""
    phase = _require_phase(store, actor, phase_id)
    copies = _copies(store, phase)
    closures = {row["conflict_key"]: dict(row) for row in store.q(
        "SELECT * FROM conflict_closures WHERE phase_id=?", (phase["id"],))}
    conflicts = {item["key"]: item for item in _conflicts(copies, closures)}
    conflict = conflicts.get(_text(conflict_key))
    if conflict is None:
        raise concealed_not_found()
    if not conflict["is_open"]:
        raise ApiError(409, "CONFLICT_ALREADY_CLOSED",
                       "That disagreement is already closed by a later document.",
                       conflict_key=conflict_key,
                       closed_by=conflict["closed_by"], next_actions=["READ_THE_CLOSURE"])
    later = store.q1("SELECT * FROM client_copies WHERE phase_id=? AND copy_ref=?",
                     (phase["id"], _text(later_copy_ref)))
    if later is None:
        raise ApiError(422, "LATER_DOCUMENT_IS_NOT_LATER",
                       "The document closing a disagreement has to be a copy on this phase.",
                       conflict_key=conflict_key, later_copy_ref=_text(later_copy_ref),
                       next_actions=["RECORD_THE_LATER_COPY"])
    if later["document_ref"].strip().casefold() != conflict["document_ref"].strip().casefold():
        raise ApiError(
            422, "CLOSING_COPY_IS_A_DIFFERENT_DOCUMENT",
            "A disagreement between copies of one document is closed by a later copy of that "
            "same document — a re-issue, a corrected revision. A different document cannot "
            "settle which of two copies is right.",
            conflict_key=conflict_key, document_ref=conflict["document_ref"],
            later_copy_ref=later["copy_ref"], later_document_ref=later["document_ref"],
            next_actions=["OBTAIN_A_LATER_COPY_OF_THE_SAME_DOCUMENT"])
    others = [item["document_date"] for item in conflict["values"]
              if item["copy_ref"] != later["copy_ref"]]
    if not others or later["document_date"] <= max(others):
        raise ApiError(422, "LATER_DOCUMENT_IS_NOT_LATER",
                       "The closing copy is not dated later than the copies it closes.",
                       conflict_key=conflict_key, later_copy_ref=later["copy_ref"],
                       later_document_date=later["document_date"],
                       next_actions=["NAME_A_GENUINELY_LATER_COPY"])
    if not _text(basis_ref):
        raise missing_basis("basis_ref (why the later document settles it)")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO conflict_closures(id,phase_id,conflict_key,later_copy_ref,basis_ref,"
            "created_by,created_at) VALUES(?,?,?,?,?,?,?)",
            (new_id("CFC"), phase["id"], conflict["key"], later["copy_ref"], _text(basis_ref),
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="COPY_CONFLICT_CLOSED", entity_type="conflict_closure",
                           entity_id=f"{phase['id']}:{conflict['key']}",
                           payload={"conflict_key": conflict["key"],
                                    "later_copy_ref": later["copy_ref"],
                                    "basis_ref": _text(basis_ref)})
    return rebuild_trail(store, actor, phase_id)


# ------------------------------------------------------------------- review --
def _digits(value) -> str:
    return "".join(ch for ch in _text(value) if ch.isdigit())


def record_review(store: Store, actor: Actor, phase_id, *, reviewer_ref, unaided,
                  revision_said, receiving_party_said, quantity_said, basis_ref,
                  reviewed_on, reviewer_org_ref="", from_the_selling_organisation=False) -> dict:
    """An outside reviewer's unaided reading of the copies, compared to what they say."""
    phase = _require_phase(store, actor, phase_id)
    if not _text(reviewer_ref):
        raise missing_basis("reviewer_ref")
    if not _text(basis_ref):
        raise ApiError(422, "REVIEW_NEEDS_A_BASIS",
                       "A review records how it was done — what the reviewer was given, and that "
                       "nothing else was explained to them.",
                       next_actions=["RECORD_HOW_THE_REVIEW_WAS_DONE"])
    if from_the_selling_organisation:
        raise ApiError(
            422, "REVIEW_IS_NOT_INDEPENDENT",
            "Somebody from the selling organisation cannot be the outside reviewer. The point "
            "of the exercise is that a stranger can read the copies; a colleague reads the "
            "seller's intentions too.",
            reviewer_ref=_text(reviewer_ref),
            next_actions=["FIND_A_REVIEWER_OUTSIDE_THE_SELLING_ORGANISATION"])
    if not unaided:
        raise ApiError(
            422, "REVIEW_WAS_NOT_UNAIDED",
            "The reviewer was helped, so this reviews the help. Hand over the copies and "
            "nothing else, then record what they read.",
            reviewer_ref=_text(reviewer_ref),
            next_actions=["HAND_OVER_THE_COPIES_AND_NOTHING_ELSE"])
    copies = _copies(store, phase)
    if not copies:
        raise ApiError(422, "NOTHING_TO_READ",
                       "There are no client copies on this phase yet, so there is nothing for an "
                       "outside reviewer to read.",
                       next_actions=["RECORD_THE_CLIENT_COPIES"])
    when = parse_date(reviewed_on, "reviewed_on")
    latest_copy_date = max(copy["document_date"] for copy in copies)
    if str(when) < latest_copy_date:
        raise ApiError(422, "REVIEW_PRECEDES_THE_COPIES",
                       "The review is dated before the last copy it is meant to be reading.",
                       reviewed_on=str(when), latest_copy_date=latest_copy_date,
                       next_actions=["CORRECT_THE_DATE"])
    closures = {row["conflict_key"]: dict(row) for row in store.q(
        "SELECT * FROM conflict_closures WHERE phase_id=?", (phase["id"],))}
    trail = _trail(store, phase, _criteria(store, phase), _deliverables(store, phase),
                   copies, closures)
    if trail["open_conflict_count"]:
        raise ApiError(
            422, "TRAIL_HAS_OPEN_CONFLICTS",
            "The copies disagree with each other, so no reviewer could read them unaided. Close "
            "the disagreement with a later document first.",
            open_conflicts=[{"key": item["key"], "document_ref": item["document_ref"],
                             "dimension": item["dimension"]}
                            for item in trail["conflicts"] if item["is_open"]],
            next_actions=["CLOSE_THE_CONFLICT_WITH_A_LATER_DOCUMENT"])
    if not trail["balance_derivable_from_the_copies"]:
        raise ApiError(
            422, "TRAIL_IS_NOT_RELIABLE_ENOUGH_TO_READ",
            "A closing balance cannot be derived from the copies — the opening quantity, a "
            "movement or a quantity field is missing, hidden or illegible — so there is nothing "
            "a reviewer could read. Obtain the missing field first.",
            gaps=[item for item in trail["missing"]
                  if item["what"] in ("REDACTION_HIDES_A_NEEDED_FIELD",
                                      "MOVEMENT_QUANTITY_IS_REDACTED", "COPY_NOT_LEGIBLE",
                                      "NO_MOVEMENT_RECORDS",
                                      "NO_OPENING_QUANTITY_ON_THE_COPIES")],
            next_actions=["OBTAIN_THE_MISSING_FIELD"])

    could_not_tell, mismatched = [], []
    said_revision = _text(revision_said)
    if not said_revision:
        could_not_tell.append("revision")
    elif said_revision.strip().casefold() != _text(
            trail["revision_the_trail_stands_at"]).strip().casefold():
        mismatched.append({"question": "revision", "said": said_revision,
                           "record": trail["revision_the_trail_stands_at"]})
    said_party = _text(receiving_party_said)
    if not said_party:
        could_not_tell.append("receiving_party")
    elif " ".join(said_party.casefold().split()) != " ".join(
            _text(trail["receiving_party_on_the_record"]).casefold().split()):
        mismatched.append({"question": "receiving_party", "said": said_party,
                           "record": trail["receiving_party_on_the_record"]})
    said_quantity = _text(quantity_said)
    if not said_quantity or not _digits(said_quantity):
        could_not_tell.append("quantity")
    elif int(_digits(said_quantity)) != int(trail["closing_quantity_raw"]):
        mismatched.append({"question": "quantity", "said": said_quantity,
                           "record": f"{trail['closing_quantity_raw']} {phase['unit']}"})
    if could_not_tell or mismatched:
        raise ApiError(
            422, "INDEX_IS_NOT_INDEPENDENTLY_READABLE",
            "The outside reviewer could not identify the revision, the receiving party and the "
            "quantity from the copies alone, so this index is not independently readable — and "
            "an index only a colleague can read is not an index.",
            reviewer_ref=_text(reviewer_ref),
            could_not_tell=could_not_tell,
            mismatched=mismatched,
            what_the_copies_say={
                "revision": trail["revision_the_trail_stands_at"],
                "receiving_party": trail["receiving_party_on_the_record"],
                "quantity": f"{trail['closing_quantity_raw']} {phase['unit']}",
            },
            next_actions=["MAKE_THE_COPIES_READABLE_ON_THEIR_OWN",
                          "ASK_THE_CLIENT_FOR_AN_UNREDACTED_COPY"])
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO outside_reviews(id,phase_id,reviewer_ref,reviewer_org_ref,"
            "from_the_selling_organisation,unaided,revision_said,receiving_party_said,"
            "quantity_said,basis_ref,outcome,reviewed_on,recorded_by,recorded_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("RVV"), phase["id"], _text(reviewer_ref), _text(reviewer_org_ref),
             1 if from_the_selling_organisation else 0, 1 if unaided else 0,
             said_revision, said_party, said_quantity, _text(basis_ref),
             "INDEPENDENTLY_READABLE", str(when), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id, project_id=None,
                           actor_person_id=actor.person_id,
                           action="OUTSIDE_REVIEW_RECORDED", entity_type="outside_review",
                           entity_id=f"{phase['id']}:{_text(reviewer_ref)}",
                           payload={"reviewer_ref": _text(reviewer_ref),
                                    "unaided": True,
                                    "revision_said": said_revision,
                                    "receiving_party_said": said_party,
                                    "quantity_said": said_quantity,
                                    "outcome": "INDEPENDENTLY_READABLE"})
    return rebuild_trail(store, actor, phase_id)


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.smallest_sale",
        description="PR-66: the smallest sale, rebuilt from the client's redacted copies (§03).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    opening = sub.add_parser("open", parents=[common])
    opening.add_argument("--label", required=True)
    opening.add_argument("--scope", required=True)
    opening.add_argument("--client", dest="client_ref", required=True)
    opening.add_argument("--agreed-on", required=True)
    opening.add_argument("--started-on", required=True)
    opening.add_argument("--opening", dest="opening_quantity_raw", type=int, default=0)
    opening.add_argument("--unit", default="litres")
    opening.add_argument("--stated-closing", dest="stated_closing_quantity_raw",
                         type=int, default=None)

    criterion = sub.add_parser("criterion", parents=[common])
    criterion.add_argument("--phase", dest="phase_id", required=True)
    criterion.add_argument("--ref", dest="criterion_ref", required=True)
    criterion.add_argument("--statement", required=True)
    criterion.add_argument("--satisfied-when", required=True)
    criterion.add_argument("--agreed-on", required=True)
    criterion.add_argument("--agreed-with", required=True)
    criterion.add_argument("--basis", dest="basis_ref", required=True)

    deliverable = sub.add_parser("deliverable", parents=[common])
    deliverable.add_argument("--phase", dest="phase_id", required=True)
    deliverable.add_argument("--ref", dest="deliverable_ref", required=True)
    deliverable.add_argument("--kind", required=True)
    deliverable.add_argument("--what", required=True)
    deliverable.add_argument("--due-on", default="")
    deliverable.add_argument("--delivered-on", default="")
    deliverable.add_argument("--source", dest="source_ref", default="")

    copy = sub.add_parser("copy", parents=[common])
    copy.add_argument("--phase", dest="phase_id", required=True)
    copy.add_argument("--ref", dest="copy_ref", required=True)
    copy.add_argument("--document", dest="document_ref", required=True)
    copy.add_argument("--kind", dest="doc_kind", required=True)
    copy.add_argument("--revision", dest="revision_label", required=True)
    copy.add_argument("--date", dest="document_date", required=True)
    copy.add_argument("--source", dest="source_ref", required=True)
    copy.add_argument("--issued-by", default="")
    copy.add_argument("--received-by", default="")
    copy.add_argument("--direction", default="NONE")
    copy.add_argument("--quantity", dest="quantity_raw", type=int, default=None)
    copy.add_argument("--redacted", action="store_true")
    copy.add_argument("--redacted-field", dest="redactions", action="append", default=[])
    copy.add_argument("--illegible", action="store_true")

    trail = sub.add_parser("trail", parents=[common])
    trail.add_argument("--phase", dest="phase_id", required=True)

    review = sub.add_parser("review", parents=[common])
    review.add_argument("--phase", dest="phase_id", required=True)
    review.add_argument("--reviewer", dest="reviewer_ref", required=True)
    review.add_argument("--reviewer-org", dest="reviewer_org_ref", default="")
    review.add_argument("--revision-said", required=True)
    review.add_argument("--party-said", required=True)
    review.add_argument("--quantity-said", required=True)
    review.add_argument("--basis", dest="basis_ref", required=True)
    review.add_argument("--reviewed-on", required=True)
    review.add_argument("--helped", action="store_true")
    review.add_argument("--from-seller", action="store_true")

    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND status='active'",
        (args.person,))
    if membership is None:
        print("That person has no active membership in this database.", file=sys.stderr)
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "open":
            out = open_phase(store, actor, label=args.label, scope=args.scope,
                             client_ref=args.client_ref, agreed_on=args.agreed_on,
                             started_on=args.started_on,
                             opening_quantity_raw=args.opening_quantity_raw,
                             unit=args.unit,
                             stated_closing_quantity_raw=args.stated_closing_quantity_raw)
        elif args.command == "criterion":
            out = record_criterion(store, actor, args.phase_id,
                                   criterion_ref=args.criterion_ref,
                                   statement=args.statement,
                                   satisfied_when=args.satisfied_when,
                                   agreed_on=args.agreed_on, agreed_with=args.agreed_with,
                                   basis_ref=args.basis_ref)
        elif args.command == "deliverable":
            out = record_deliverable(store, actor, args.phase_id,
                                     deliverable_ref=args.deliverable_ref, kind=args.kind,
                                     what=args.what, due_on=args.due_on,
                                     delivered_on=args.delivered_on,
                                     source_ref=args.source_ref)
        elif args.command == "copy":
            out = record_copy(store, actor, args.phase_id, copy_ref=args.copy_ref,
                              document_ref=args.document_ref, doc_kind=args.doc_kind,
                              revision_label=args.revision_label,
                              document_date=args.document_date, source_ref=args.source_ref,
                              issued_by=args.issued_by, received_by=args.received_by,
                              direction=args.direction, quantity_raw=args.quantity_raw,
                              redacted=args.redacted, redactions=args.redactions,
                              legible=not args.illegible)
        elif args.command == "review":
            out = record_review(store, actor, args.phase_id, reviewer_ref=args.reviewer_ref,
                                reviewer_org_ref=args.reviewer_org_ref,
                                unaided=not args.helped,
                                from_the_selling_organisation=args.from_seller,
                                revision_said=args.revision_said,
                                receiving_party_said=args.party_said,
                                quantity_said=args.quantity_said,
                                basis_ref=args.basis_ref, reviewed_on=args.reviewed_on)
        else:
            out = rebuild_trail(store, actor, args.phase_id)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2, sort_keys=True))
        return 2
    if args.command == "trail" and not args.json:
        trail = out["trail"]
        print(f"{out['state']}  —  {trail['count']} copies, "
              f"balance {trail['closing_display']}, gaps {trail['gap_count']}")
        for item in trail["missing"]:
            print(f"  MISSING  {item['what']}  {item.get('kind') or item.get('copy_ref')}")
        for item in trail["conflicts"]:
            if item["is_open"]:
                print(f"  CONFLICT {item['key']}  {item['dimension']}")
        if out["review"]:
            print(f"  REVIEW   {out['review']['outcome']} by {out['review']['reviewer_ref']}")
    else:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
