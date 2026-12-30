"""PR-59: the public record is a lead, not proof (Delivery Plan §02).

Delivery Plan §02 reads the Navi Mumbai public documents — MPCB committee minutes, the
MIDC drainage application, the CETP association's page — and draws one conclusion that
matters more than any of them:

> The Maharashtra Pollution Control Board (MPCB) committee minutes are discovery leads.
> The site team must supply operative orders, schedules, amendments and correspondence.
> Retrieve the document that was valid for the activity on the date in question. Flag
> contradictions in the record. No named company is represented as a customer or a
> violator.

Before this module the product had no way to say that. An external document could be
recorded as an ``evidence_doc`` and verified, but nothing distinguished *a published
minute saying a project was discussed* from *the consent order that governs the point*.
A reviewer who had only the minutes could put them in a file and a reader would have no
machine-readable answer to "is this proof?" — the honest answer being **no, and it never
can be**.

So a **lead** is its own kind of record, with its own status, and four rules:

* **A lead is a citation with a bounded claim.** Publisher, title, item, document
  reference, where it was retrieved from, when, and the page. Beside the claim it
  establishes, the record must state **what it does not establish** — the §02 table's
  whole content ("a proposed STP does not answer whether an industrial flush is within
  scope", "a campus name match cannot establish coverage for an extension"). A lead that
  cannot say what it fails to prove is refused, because that sentence is the value.
* **A lead cannot satisfy anything, ever.** ``satisfies`` is ``False`` by construction and
  :func:`cite_for` refuses with ``LEAD_CANNOT_SATISFY``; the next action is to supply the
  operative order. ``evidence.record_official_reference`` accepts ``lead_id=`` only in
  order to refuse it, so a caller who reaches for the minutes as the statutory basis is
  told, in the product's own words, that a published minute is not a statutory record.
* **Promotion needs the operative document.** A lead becomes ``OPERATIVE_SUPPLIED`` when
  the site team's copy exists *and* the instrument it cites matches the lead's own
  subject — parcel, phase, building, process, point, stream — and was **valid on the
  activity date**
  (§02: "retrieve the document that was valid for the activity on the date in
  question"). Anything else is a named refusal, not a downgrade: ``OPERATIVE_ORDER_NOT_
  SUPPLIED``, ``APPLICABILITY_MISMATCH`` (with the dimensions that differ),
  ``INSTRUMENT_NOT_VALID_ON_DATE``.
* **Contradictions are flagged, not resolved.** Two documents disagreeing about the same
  subject are both kept, the disagreement is a row naming both references, and closing it
  requires naming a later document — never deleting or editing either side.

And one discipline the section states as a boundary: **no named company is represented as
a customer or a violator.** There is no field for it, and a body that carries one is
refused ``NO_FINDING_AGAINST_A_NAMED_PARTY``: the product records what a document says
about a site, not a verdict about a business.

Nothing in this module creates a permission, satisfies a requirement, or cancels a hold.
A lead is a lead.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth, cases, projects
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: How far a project has got, as the published record can state it.  §02's first row is
#: precisely this: a Consent to Establish discussion is a *proposed* development, and a
#: proposed stage is not an operating one.
PROJECT_STAGES = ("PROPOSED", "UNDER_CONSTRUCTION", "OPERATING", "UNSTATED")

#: The two states a lead can be in.  There is no "verified lead" and no "accepted lead":
#: a lead is either still a lead or the operative document has been supplied.
LEAD_STATUSES = ("LEAD", "OPERATIVE_SUPPLIED")

#: What "was it valid on the date" can honestly answer.  Three states, because "no
#: validity is stated on the face of the document" is not "expired".
VALIDITY_STATES = ("VALID_ON_DATE", "NOT_VALID_ON_DATE", "VALIDITY_UNSTATED")

#: The dimensions an instrument must match before a lead can be promoted.  §02's second
#: row: "match phase, building, process and point to the actual order" — so the subject is
#: the parcel, the phase, the building, the process, the point and the stream.  PR-62 added
#: the middle two: without them a lead recorded against a campus promoted against an order
#: for one extension, which is the match §02 says cannot be made.
SUBJECT_DIMENSIONS = ("parcel_ref", "phase", "building_ref", "process_ref",
                      "point_ref", "stream_category")

#: Keys that would turn this register into a finding about a business.  Refused, because
#: §02 says no named company is represented as a customer or a violator.
FINDING_KEYS = ("customer", "is_customer", "violator", "is_violator", "offender",
                "responsible", "liable", "guilty")

RULE = ("A published record is a lead. It is cited, it is dated, it is preserved — and "
        "it satisfies nothing until the operative order, schedule, amendment or "
        "correspondence it points at has been supplied and matches the activity.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _project(store: Store, actor: Actor, project_id) -> dict:
    return projects.get_project(store, actor, _text(project_id))


def _lead_or_404(store: Store, actor: Actor, lead_id) -> dict:
    row = store.q1("SELECT * FROM discovery_leads WHERE id=?", (_text(lead_id),))
    if not row:
        raise concealed_not_found()
    _project(store, actor, row["project_id"])   # concealment, not disclosure
    return dict(row)


def _instrument_in_project(store: Store, actor: Actor, instrument_id,
                           project_id) -> dict:
    row = store.q1("SELECT * FROM instruments WHERE id=?", (_text(instrument_id),))
    if not row:
        raise concealed_not_found()
    owner = store.q1(
        "SELECT p.project_id FROM authority_profile_versions v "
        "JOIN authority_profiles p ON p.id=v.profile_id WHERE v.id=?",
        (row["profile_version_id"],))
    if owner is None or owner["project_id"] != project_id:
        raise concealed_not_found()
    return dict(row)


def _evidence_copy(store: Store, actor: Actor, evidence_id) -> dict:
    row = store.q1("SELECT * FROM evidence_files WHERE id=?", (_text(evidence_id),))
    if not row:
        raise concealed_not_found()
    if row["batch_revision_id"]:
        rev = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                       (row["batch_revision_id"],))
        if rev is None:
            raise concealed_not_found()
        cases.require_batch_access(store, actor, rev["batch_id"])
    return dict(row)


def _refuse_findings(body: dict) -> None:
    """A register of records, not a register of verdicts about companies."""
    present = sorted(key for key in FINDING_KEYS if key in (body or {}))
    if present:
        raise ApiError(
            422, "NO_FINDING_AGAINST_A_NAMED_PARTY",
            "This register records what a published document says about a site. It "
            "does not record a company as a customer, a violator or a party at fault, "
            "and no field here can carry that finding.",
            next_actions=["RECORD_WHAT_THE_DOCUMENT_SAYS"], fields=present)


def _validity_window(lead: dict) -> tuple:
    return lead.get("published_valid_from"), lead.get("published_valid_to")


def _public(row: dict) -> dict:
    """The lead as it is shown. `satisfies` is not a stored field: it cannot be true."""
    out = {key: row[key] for key in (
        "id", "project_id", "publisher", "title", "item_ref", "document_ref",
        "retrieved_from", "retrieved_at", "page_ref", "establishes",
        "does_not_establish", "parcel_ref", "phase", "building_ref", "process_ref",
        "point_ref", "stream_category",
        "project_stage", "published_valid_from", "published_valid_to", "status",
        "instrument_id", "evidence_id", "promoted_by", "promoted_at", "recorded_by",
        "created_at") if key in row}
    out["satisfies"] = False
    out["satisfies_basis"] = RULE
    out["next_action"] = ("SUPPLY_THE_OPERATIVE_ORDER"
                          if row.get("status") == "LEAD" else None)
    out["subject"] = {dim: row.get(dim) or "" for dim in SUBJECT_DIMENSIONS}
    out["is_proof"] = row.get("status") == "OPERATIVE_SUPPLIED"
    return out


# ------------------------------------------------------------------ records --
def record_lead(store: Store, actor: Actor, *, project_id, publisher, title,
                retrieved_from, retrieved_at, establishes, does_not_establish,
                item_ref="", document_ref="", page_ref="", parcel_ref="", phase="",
                building_ref="", process_ref="",
                point_ref="", stream_category="", project_stage="UNSTATED",
                published_valid_from=None, published_valid_to=None,
                extra=None) -> dict:
    """Record a published document **as a lead**: a citation with a bounded claim."""
    project = _project(store, actor, project_id)
    auth.check_action(store, actor, "evidence_record",
                      project_id=project["id"])
    _refuse_findings(extra or {})
    for field, value, hint in (
            ("publisher", publisher, "who published the document"),
            ("title", title, "what the document is called"),
            ("retrieved_from", retrieved_from, "where the copy was retrieved from"),
            ("retrieved_at", retrieved_at, "when it was retrieved"),
            ("establishes", establishes, "what the document establishes"),
            ("does_not_establish", does_not_establish,
             "what the document does not establish — the sentence that gives it its "
             "value")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    stage = _text(project_stage).upper() or "UNSTATED"
    if stage not in PROJECT_STAGES:
        raise validation("project_stage is not recognised.",
                         code="PROJECT_STAGE_UNKNOWN", allowed=list(PROJECT_STAGES))
    start = parse_date(published_valid_from, "published_valid_from") \
        if published_valid_from else None
    end = parse_date(published_valid_to, "published_valid_to") \
        if published_valid_to else None
    if start and end and end < start:
        raise ApiError(422, "VALIDITY_WINDOW_INVALID",
                       "The document's stated validity ends before it begins.",
                       valid_from=str(start), valid_to=str(end))
    retrieved = parse_date(str(retrieved_at).strip()[:10], "retrieved_at")
    lead_id = new_id("LEAD")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO discovery_leads(id,project_id,publisher,title,item_ref,"
            "document_ref,retrieved_from,retrieved_at,page_ref,establishes,"
            "does_not_establish,parcel_ref,phase,building_ref,process_ref,"
            "point_ref,stream_category,"
            "project_stage,published_valid_from,published_valid_to,status,recorded_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'LEAD',?,?)",
            (lead_id, project["id"], _text(publisher), _text(title),
             _text(item_ref), _text(document_ref), _text(retrieved_from),
             str(retrieved), _text(page_ref), _text(establishes),
             _text(does_not_establish), _text(parcel_ref), _text(phase),
             _text(building_ref), _text(process_ref),
             _text(point_ref), _text(stream_category), stage,
             str(start) if start else None, str(end) if end else None,
             actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project["id"],
                           actor_person_id=actor.person_id,
                           action="DISCOVERY_LEAD_RECORDED",
                           entity_type="discovery_lead", entity_id=lead_id,
                           payload={"publisher": _text(publisher),
                                    "document_ref": _text(document_ref),
                                    "item_ref": _text(item_ref),
                                    "project_stage": stage,
                                    "status": "LEAD"})
    return get_lead(store, actor, lead_id)


def get_lead(store: Store, actor: Actor, lead_id) -> dict:
    return _public(_lead_or_404(store, actor, lead_id))


def list_leads(store: Store, actor: Actor, project_id, *, status=None,
               stage=None) -> dict:
    project = _project(store, actor, project_id)
    clauses = ["project_id=?"]
    params: list = [project["id"]]
    if _text(status):
        wanted = _text(status).upper()
        if wanted not in LEAD_STATUSES:
            raise validation("status is not recognised.",
                             allowed=list(LEAD_STATUSES))
        clauses.append("status=?")
        params.append(wanted)
    if _text(stage):
        wanted = _text(stage).upper()
        if wanted not in PROJECT_STAGES:
            raise validation("project_stage is not recognised.",
                             allowed=list(PROJECT_STAGES))
        clauses.append("project_stage=?")
        params.append(wanted)
    rows = store.q(f"SELECT * FROM discovery_leads WHERE {' AND '.join(clauses)} "
                   f"ORDER BY created_at, id", tuple(params))
    items = [_public(dict(row)) for row in rows]
    return {"project_id": project["id"], "count": len(items), "leads": items,
            "by_status": {name: sum(1 for i in items if i["status"] == name)
                          for name in LEAD_STATUSES},
            "satisfies_anything": 0,
            "rule": RULE}


# ------------------------------------------------------------------ validity --
def lead_valid_on(store: Store, actor: Actor, lead_id, *, on_date=None) -> dict:
    """Was this document valid for the activity on the date in question?

    Three answers, kept distinct: valid, not valid, and *no validity stated on the face
    of the document*.  The last is the common case for committee minutes and it is not
    an expiry — it is an absence, and it names the next action.
    """
    lead = _lead_or_404(store, actor, lead_id)
    when = parse_date(on_date, "on_date") if on_date else parse_date(
        now_iso()[:10], "on_date")
    published_from, published_to = _validity_window(lead)
    operative = None
    if lead["instrument_id"]:
        row = store.q1("SELECT printed_valid_from, printed_valid_to, validity_mode, "
                       "instrument_status FROM instruments WHERE id=?",
                       (lead["instrument_id"],))
        if row:
            operative = {"printed_valid_from": row["printed_valid_from"],
                         "printed_valid_to": row["printed_valid_to"],
                         "validity_mode": row["validity_mode"],
                         "instrument_status": row["instrument_status"]}
    window = operative or {"printed_valid_from": published_from,
                           "printed_valid_to": published_to,
                           "validity_mode": ("PUBLISHED" if (published_from or
                                                             published_to) else ""),
                           "instrument_status": None}
    start = window["printed_valid_from"]
    end = window["printed_valid_to"]
    if not start and not end:
        state = "VALIDITY_UNSTATED"
        next_action = "SUPPLY_THE_OPERATIVE_ORDER"
    else:
        inside = ((not start or str(when) >= str(start))
                  and (not end or str(when) <= str(end)))
        state = "VALID_ON_DATE" if inside else "NOT_VALID_ON_DATE"
        next_action = None if inside else "RETRIEVE_THE_DOCUMENT_VALID_ON_THAT_DATE"
    return {"lead_id": lead["id"], "on_date": str(when), "state": state,
            "as_published": {"valid_from": published_from,
                             "valid_to": published_to},
            "operative": operative, "window_used": window,
            "status": lead["status"], "next_action": next_action,
            "means": ("The document governs an activity on this date."
                      if state == "VALID_ON_DATE" else
                      "The document does not cover this date; a different version "
                      "governed the activity." if state == "NOT_VALID_ON_DATE" else
                      "The document states no validity, so it cannot say which version "
                      "governed the activity on this date.")}


# ------------------------------------------------------------------ promotion --
def promote_lead(store: Store, actor: Actor, lead_id, *, instrument_id,
                 evidence_id, activity_date=None) -> dict:
    """Attach the operative document the lead pointed at, and check it matches."""
    lead = _lead_or_404(store, actor, lead_id)
    if lead["status"] != "LEAD":
        raise ApiError(409, "LEAD_ALREADY_PROMOTED",
                       "The operative document is already supplied for this lead; a "
                       "later order is a new lead, and supersession is recorded on the "
                       "instrument, not by overwriting this one.",
                       next_actions=["RECORD_THE_LATER_DOCUMENT"])
    auth.check_action(store, actor, "instrument_record",
                      project_id=lead["project_id"])
    instrument = _instrument_in_project(store, actor, instrument_id,
                                        lead["project_id"])
    if not _text(evidence_id):
        raise ApiError(422, "OPERATIVE_ORDER_NOT_SUPPLIED",
                       "A lead becomes proof only when the operative order, schedule, "
                       "amendment or correspondence itself is supplied as a stored "
                       "copy; a citation of it is still a lead.",
                       next_actions=["SUPPLY_THE_OPERATIVE_ORDER"])
    _evidence_copy(store, actor, evidence_id)
    differing = [dim for dim in SUBJECT_DIMENSIONS
                 if _text(lead.get(dim)) and _text(lead.get(dim)) != _text(
                     instrument.get(dim))]
    if differing:
        raise ApiError(422, "APPLICABILITY_MISMATCH",
                       "The operative document does not match the subject this lead "
                       "was recorded against. A name or campus match cannot establish "
                       "coverage for an extension, another building or process, a "
                       "different point or another stream.",
                       dimensions=differing,
                       lead_subject={d: lead.get(d) or "" for d in differing},
                       instrument_subject={d: instrument.get(d) or ""
                                           for d in differing},
                       next_actions=["MATCH_BUILDING_PROCESS_AND_POINT",
                                     "RECORD_A_LEAD_FOR_THE_RIGHT_SUBJECT"])
    when = parse_date(activity_date, "activity_date") if activity_date else \
        parse_date(now_iso()[:10], "activity_date")
    start = instrument.get("printed_valid_from")
    end = instrument.get("printed_valid_to")
    inside = ((not start or str(when) >= str(start))
              and (not end or str(when) <= str(end)))
    if not inside:
        raise ApiError(422, "INSTRUMENT_NOT_VALID_ON_DATE",
                       "The operative document was not in force on the activity date; "
                       "retrieve the document that was valid for the activity on the "
                       "date in question.",
                       instrument_id=instrument["id"],
                       activity_date=str(when),
                       valid_from=start, valid_to=end,
                       next_actions=["RETRIEVE_THE_DOCUMENT_VALID_ON_THAT_DATE"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE discovery_leads SET status='OPERATIVE_SUPPLIED', instrument_id=?, "
            "evidence_id=?, promoted_by=?, promoted_at=? WHERE id=?",
            (instrument["id"], _text(evidence_id), actor.person_id, now_iso(),
             lead["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=lead["project_id"],
                           actor_person_id=actor.person_id,
                           action="DISCOVERY_LEAD_PROMOTED",
                           entity_type="discovery_lead", entity_id=lead["id"],
                           payload={"instrument_id": instrument["id"],
                                    "instrument_type": instrument["instrument_type"],
                                    "instrument_ref": instrument["issuer_ref"],
                                    "evidence_id": _text(evidence_id),
                                    "activity_date": str(when)})
    return get_lead(store, actor, lead["id"])


# ------------------------------------------------------------------ the guard --
def satisfies(store: Store, actor: Actor, lead_id) -> dict:
    """What a lead satisfies: nothing. The answer is the same for every lead."""
    lead = _lead_or_404(store, actor, lead_id)
    return {"lead_id": lead["id"], "status": lead["status"], "satisfies": False,
            "because": RULE,
            "next_action": ("SUPPLY_THE_OPERATIVE_ORDER"
                            if lead["status"] == "LEAD"
                            else "CITE_THE_SUPPLIED_INSTRUMENT")}


def cite_for(store: Store, actor: Actor, lead_id, *, purpose="") -> dict:
    """Refuse to treat a lead as the basis of anything. Always raises."""
    lead = satisfies(store, actor, lead_id)
    raise ApiError(422, "LEAD_CANNOT_SATISFY",
                   "A published record is a discovery lead. It cannot be the recorded "
                   "basis of a requirement, a determination or a reference; supply the "
                   "operative order, schedule, amendment or correspondence it points "
                   "at and cite that instead.",
                   lead_id=lead["lead_id"], lead_status=lead["status"],
                   purpose=_text(purpose) or None,
                   next_actions=["SUPPLY_THE_OPERATIVE_ORDER"])


# ------------------------------------------------------------------ contradictions --
def record_contradiction(store: Store, actor: Actor, *, project_id, subject,
                         lead_id, other_ref, detail) -> dict:
    """Flag a disagreement between two documents. Neither side is altered."""
    project = _project(store, actor, project_id)
    auth.check_action(store, actor, "evidence_record",
                      project_id=project["id"])
    lead = _lead_or_404(store, actor, lead_id)
    if lead["project_id"] != project["id"]:
        raise concealed_not_found()
    if not _text(subject):
        raise missing_basis("subject (what the documents disagree about)")
    if not _text(other_ref):
        raise missing_basis("other_ref (the document that disagrees)")
    if not _text(detail):
        raise missing_basis("detail (how they disagree)")
    if _text(other_ref) in {lead["id"], lead["document_ref"]}:
        raise ApiError(422, "CONTRADICTION_NEEDS_TWO_DOCUMENTS",
                       "A document cannot contradict itself; name the other "
                       "document's reference.",
                       next_actions=["NAME_THE_OTHER_DOCUMENT"])
    existing = store.q1(
        "SELECT id FROM lead_contradictions WHERE project_id=? AND subject=? AND "
        "lead_id=? AND other_ref=?", (project["id"], _text(subject), lead["id"],
                                      _text(other_ref)))
    if existing:
        return {"contradiction_id": existing["id"], "duplicate": True,
                **get_contradiction(store, actor, existing["id"])}
    contradiction_id = new_id("CTR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO lead_contradictions(id,project_id,subject,lead_id,other_ref,"
            "detail,state,recorded_by,created_at) VALUES(?,?,?,?,?,?,'OPEN',?,?)",
            (contradiction_id, project["id"], _text(subject), lead["id"],
             _text(other_ref), _text(detail), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project["id"],
                           actor_person_id=actor.person_id,
                           action="LEAD_CONTRADICTION_RECORDED",
                           entity_type="lead_contradiction",
                           entity_id=contradiction_id,
                           payload={"subject": _text(subject),
                                    "lead_id": lead["id"],
                                    "other_ref": _text(other_ref)})
    return get_contradiction(store, actor, contradiction_id)


def _contradiction_public(row: dict, lead: dict) -> dict:
    out = {key: row[key] for key in (
        "id", "project_id", "subject", "lead_id", "other_ref", "detail", "state",
        "resolved_by_ref", "resolved_at", "resolved_by", "recorded_by",
        "created_at") if key in row}
    out["contradiction_id"] = out.pop("id")
    out["lead_reference"] = lead.get("document_ref") or ""
    out["lead_publisher"] = lead.get("publisher") or ""
    out["both_preserved"] = True
    out["resolves_nothing_automatically"] = True
    out["next_action"] = ("NAME_THE_LATER_DOCUMENT" if out["state"] == "OPEN" else None)
    return out


def get_contradiction(store: Store, actor: Actor, contradiction_id) -> dict:
    row = store.q1("SELECT * FROM lead_contradictions WHERE id=?",
                   (_text(contradiction_id),))
    if not row:
        raise concealed_not_found()
    _project(store, actor, row["project_id"])
    lead = store.q1("SELECT * FROM discovery_leads WHERE id=?", (row["lead_id"],))
    return _contradiction_public(dict(row), dict(lead) if lead else {})


def list_contradictions(store: Store, actor: Actor, project_id, *,
                        state=None) -> dict:
    project = _project(store, actor, project_id)
    clauses = ["project_id=?"]
    params: list = [project["id"]]
    if _text(state):
        wanted = _text(state).upper()
        if wanted not in {"OPEN", "RESOLVED_BY_LATER_DOCUMENT"}:
            raise validation("state is not recognised.",
                             allowed=["OPEN", "RESOLVED_BY_LATER_DOCUMENT"])
        clauses.append("state=?")
        params.append(wanted)
    rows = store.q(f"SELECT * FROM lead_contradictions WHERE "
                   f"{' AND '.join(clauses)} ORDER BY created_at, id", tuple(params))
    items = []
    for row in rows:
        lead = store.q1("SELECT * FROM discovery_leads WHERE id=?", (row["lead_id"],))
        items.append(_contradiction_public(dict(row), dict(lead) if lead else {}))
    return {"project_id": project["id"], "count": len(items),
            "open": sum(1 for i in items if i["state"] == "OPEN"),
            "contradictions": items,
            "neither_side_altered": True}


def resolve_contradiction(store: Store, actor: Actor, contradiction_id, *,
                          resolved_by_ref) -> dict:
    """Close a contradiction by naming the later document that settles it."""
    current = get_contradiction(store, actor, contradiction_id)
    if current["state"] != "OPEN":
        raise ApiError(409, "CONTRADICTION_ALREADY_RESOLVED",
                       "This contradiction already names the document that settled it.",
                       resolved_by_reference=current.get("resolved_by_ref"))
    if not _text(resolved_by_ref):
        raise missing_basis("resolved_by_ref (the later document that settles it)")
    if _text(resolved_by_ref) in {current["lead_id"], current["other_ref"],
                                  current["lead_reference"]}:
        raise ApiError(422, "CONTRADICTION_NEEDS_A_LATER_DOCUMENT",
                       "Settling a contradiction takes a later document, not one of "
                       "the two that disagree.",
                       next_actions=["NAME_THE_LATER_DOCUMENT"])
    auth.check_action(store, actor, "instrument_record",
                      project_id=current["project_id"])
    with store.tx() as conn:
        conn.execute(
            "UPDATE lead_contradictions SET state='RESOLVED_BY_LATER_DOCUMENT', "
            "resolved_by_ref=?, resolved_at=?, resolved_by=? WHERE id=?",
            (_text(resolved_by_ref), now_iso(), actor.person_id,
             current["contradiction_id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=current["project_id"],
                           actor_person_id=actor.person_id,
                           action="LEAD_CONTRADICTION_RESOLVED",
                           entity_type="lead_contradiction",
                           entity_id=current["contradiction_id"],
                           payload={"resolved_by_ref": _text(resolved_by_ref)})
    return get_contradiction(store, actor, current["contradiction_id"])


# ------------------------------------------------------------------ summary --
def summary(store: Store, actor: Actor, project_id) -> dict:
    """The project's public record: what is a lead, what is supplied, what disagrees."""
    project = _project(store, actor, project_id)
    leads = list_leads(store, actor, project["id"])["leads"]
    contradictions = list_contradictions(store, actor, project["id"])
    return {
        "project_id": project["id"],
        "leads": len(leads),
        "by_status": {name: sum(1 for i in leads if i["status"] == name)
                      for name in LEAD_STATUSES},
        "by_stage": {name: sum(1 for i in leads if i["project_stage"] == name)
                     for name in PROJECT_STAGES},
        "operative_supplied": [i["id"] for i in leads
                               if i["status"] == "OPERATIVE_SUPPLIED"],
        "still_leads": [i["id"] for i in leads if i["status"] == "LEAD"],
        "contradictions": contradictions["open"],
        "satisfies_anything": 0,
        "named_parties_characterised": 0,
        "rule": RULE,
        "discipline": ("No named company is represented as a customer or a violator: "
                       "this register records what a published document says about a "
                       "site."),
    }


# --------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.leads",
        description="PR-59: published records as discovery leads (Delivery Plan §02).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-ASHA-DEMO")
    sub = parser.add_subparsers(dest="command")

    recording = sub.add_parser("record", parents=[common])
    recording.add_argument("--project", default=None)
    recording.add_argument("--publisher", required=True)
    recording.add_argument("--title", required=True)
    recording.add_argument("--document-ref", default="")
    recording.add_argument("--item-ref", default="")
    recording.add_argument("--retrieved-from", required=True)
    recording.add_argument("--retrieved-at", required=True)
    recording.add_argument("--establishes", required=True)
    recording.add_argument("--does-not-establish", required=True)
    recording.add_argument("--parcel", default="")
    recording.add_argument("--phase", default="")
    recording.add_argument("--building", default="")
    recording.add_argument("--process", dest="process_ref", default="")
    recording.add_argument("--point", default="")
    recording.add_argument("--stream", default="")
    recording.add_argument("--stage", default="UNSTATED")
    recording.add_argument("--valid-from", default=None)
    recording.add_argument("--valid-to", default=None)

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--project", default=None)
    listing.add_argument("--status", default=None)
    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--lead", required=True)
    promoting = sub.add_parser("promote", parents=[common])
    promoting.add_argument("--lead", required=True)
    promoting.add_argument("--instrument", required=True)
    promoting.add_argument("--evidence", required=True)
    promoting.add_argument("--activity-date", default=None)
    valid = sub.add_parser("valid-on", parents=[common])
    valid.add_argument("--lead", required=True)
    valid.add_argument("--on", default=None)
    contradicting = sub.add_parser("contradict", parents=[common])
    contradicting.add_argument("--project", default=None)
    contradicting.add_argument("--lead", required=True)
    contradicting.add_argument("--subject", required=True)
    contradicting.add_argument("--other-ref", required=True)
    contradicting.add_argument("--detail", required=True)
    disagreements = sub.add_parser("contradictions", parents=[common])
    disagreements.add_argument("--project", default=None)
    overview = sub.add_parser("summary", parents=[common])
    overview.add_argument("--project", default=None)

    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "record":
            out = record_lead(
                store, actor, project_id=args.project or _default_project(store),
                publisher=args.publisher, title=args.title,
                document_ref=args.document_ref, item_ref=args.item_ref,
                retrieved_from=args.retrieved_from, retrieved_at=args.retrieved_at,
                establishes=args.establishes,
                does_not_establish=args.does_not_establish,
                parcel_ref=args.parcel, phase=args.phase,
                building_ref=args.building, process_ref=args.process_ref,
                point_ref=args.point,
                stream_category=args.stream, project_stage=args.stage,
                published_valid_from=args.valid_from,
                published_valid_to=args.valid_to)
        elif args.command == "list":
            out = list_leads(store, actor,
                             args.project or _default_project(store),
                             status=args.status)
        elif args.command == "show":
            out = get_lead(store, actor, args.lead)
        elif args.command == "promote":
            out = promote_lead(store, actor, args.lead,
                               instrument_id=args.instrument,
                               evidence_id=args.evidence,
                               activity_date=args.activity_date)
        elif args.command == "valid-on":
            out = lead_valid_on(store, actor, args.lead, on_date=args.on)
        elif args.command == "contradict":
            out = record_contradiction(
                store, actor, project_id=args.project or _default_project(store),
                subject=args.subject, lead_id=args.lead, other_ref=args.other_ref,
                detail=args.detail)
        elif args.command == "contradictions":
            out = list_contradictions(store, actor,
                                      args.project or _default_project(store))
        else:
            out = summary(store, actor, args.project or _default_project(store))
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command in {"record", "show", "promote"}:
        print(f"{out['id']}  {out['status']}  {out['publisher']} — {out['title']}")
        print(f"  satisfies: {out['satisfies']}   ({out['next_action'] or 'supplied'})")
        print(f"  establishes: {out['establishes']}")
        print(f"  does not establish: {out['does_not_establish']}")
        return 0
    if args.command == "valid-on":
        print(f"{out['lead_id']}  {out['state']}  on {out['on_date']}")
        print(f"  {out['means']}")
        return 0
    if args.command == "list":
        print(f"{out['count']} lead(s)  " + "  ".join(
            f"{name}={count}" for name, count in out["by_status"].items()))
        for item in out["leads"]:
            print(f"  {item['id']}  {item['status']}  "
                  f"{item['document_ref'] or item['title']}")
        return 0
    if args.command == "contradictions":
        print(f"{out['count']} contradiction(s)  open={out['open']}")
        for item in out["contradictions"]:
            print(f"  {item['contradiction_id']}  {item['state']}  {item['subject']}")
        return 0
    print(f"{out['project_id']}  leads={out['leads']}  "
          f"contradictions={out['contradictions']}  "
          f"satisfies_anything={out['satisfies_anything']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
