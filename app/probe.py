"""PR-60: the field question that can disprove the thesis (Delivery Plan §02).

§02 ends with a test rather than a claim:

> **A field question that can disprove the thesis.** Ask the commissioning lead for the
> last three closed-loop flush records. For each, request a redacted link between the
> physical system, the identified route, the documented basis for using it, the party
> accepting custody and the final quantity. A team that can already reconstruct all three
> reliably in minutes may have little reason to buy.

That sentence is a product surface, not a sales habit. A team that can produce those five
links for its last three flushes is not short of a record; a team that cannot is short of
exactly the thing this product exists to hold. So the probe is written down: five links,
three records, the minutes it took, and an honest finding.

**The probe measures retrieval and refuses to conclude about buying.** ``finding`` is one
of ``NO_RECONSTRUCTION_DIFFICULTY``, ``PARTIAL_RECONSTRUCTION``,
``RECONSTRUCTION_FAILED`` or ``INCONCLUSIVE``, and every report carries
``not_a_purchase_recommendation: true`` with the same sentence: this is evidence about
how hard the chain was to rebuild, not a verdict on whether anybody should buy anything.
The price, the deal and the decision are not in this module and never were.

Five decisions make the measurement honest:

* **A link is a pointer, not a document.** §02 asks for a *redacted* link, so a record
  stores a reference plus who supplied it — never content, never an upload, never a name.
  A body carrying ``content``, ``document``, ``file`` or ``attachment`` is refused
  ``PROBE_STORES_REFERENCES_NOT_DOCUMENTS``, and there is no column a copy could live in.
* **"Reconstructed" means followable.** A link marked ``RECONSTRUCTED`` must carry a
  reference a reviewer could follow; one that cannot is refused
  ``LINK_NEEDS_A_REFERENCE``. A link that was asked for and not produced is ``MISSING``;
  one that was produced but contradicts itself or the calendar is ``CONTESTED``; one that
  was never attempted is ``NOT_ATTEMPTED``. Four states, because "we did not look" and
  "we looked and it is not there" are different findings.
* **The basis link is where §02's own trap lives.** The documented basis for using a route
  is an operative order, not a published minute. Passing a discovery lead (PR-59) as the
  basis is refused ``LEAD_CANNOT_FILL_THE_BASIS_LINK`` — a minute cited as the basis means
  the chain was *not* reconstructed. When the basis names an instrument this product
  holds, the probe checks it against the flush date and **reports** a mismatch
  (``NOT_VALID_ON_DATE``) rather than editing the team's claim: the probe records what the
  team said and what the order says, side by side.
* **A rate is not a volume (PR-35).** The final quantity link needs a volume with a unit;
  ``KLD`` and ``CMD`` are refused, because "600 KLD" does not say how much water moved.
* **Fewer than three records is a finding, not a gap.** §02 asks for the last three. A
  probe that produced two says so — ``shortfall: 1`` and ``INCONCLUSIVE`` — because the
  inability to produce the third is itself the answer, and quietly accepting two would
  overstate what the exercise showed.

The probe belongs to a project, not to a case: it happens before any case exists, on a
prospect's own records. It creates no permission, satisfies no requirement, and cannot be
cited as evidence for anything — its only output is a report.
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

#: The five links §02 asks for, in the order it asks for them.
LINKS = ("PHYSICAL_SYSTEM", "IDENTIFIED_ROUTE", "DOCUMENTED_BASIS",
         "ACCEPTING_PARTY", "FINAL_QUANTITY")

#: Where each link's reference and state live in the record row.
LINK_COLUMNS = {
    "PHYSICAL_SYSTEM": "physical_system",
    "IDENTIFIED_ROUTE": "route",
    "DOCUMENTED_BASIS": "basis",
    "ACCEPTING_PARTY": "accepting_party",
    "FINAL_QUANTITY": "quantity",
}

#: Four states, because "we did not look" is not "it is not there".
LINK_STATES = ("RECONSTRUCTED", "MISSING", "CONTESTED", "NOT_ATTEMPTED")

#: A probe is open while records are being added, closed when the report is the answer.
PROBE_STATES = ("OPEN", "CLOSED")

#: What the probe can honestly conclude — about retrieval, never about buying.
FINDINGS = ("NO_RECONSTRUCTION_DIFFICULTY", "PARTIAL_RECONSTRUCTION",
            "RECONSTRUCTION_FAILED", "INCONCLUSIVE")

#: §02 asks for three.
RECORDS_REQUESTED = 3

#: Keys that would turn a redacted link into a copy of the record.
CONTENT_KEYS = ("content", "document", "document_bytes", "file", "files",
                "attachment", "attachments", "upload", "pdf", "body_text")

RULE = ("This probe measures how hard it was to reconstruct a chain from a team's own "
        "records. It is evidence about retrieval, not a purchase recommendation: the "
        "record says which links were found, which were missing and how long it took, "
        "and it never converts that into a verdict on buying.")

BASIS_NOT_CHECKED = ("The basis reference was recorded as the team gave it. Nothing in "
                     "this product holds the instrument it names, so the probe neither "
                     "confirms nor disputes it.")


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _project(store: Store, actor: Actor, project_id) -> dict:
    from . import projects
    return projects.get_project(store, actor, _text(project_id))


def _probe_or_404(store: Store, actor: Actor, probe_id) -> dict:
    row = store.q1("SELECT * FROM flush_probes WHERE id=?", (_text(probe_id),))
    if not row:
        raise concealed_not_found()
    _project(store, actor, row["project_id"])
    return dict(row)


def _record_or_404(store: Store, actor: Actor, record_id) -> dict:
    row = store.q1("SELECT * FROM flush_probe_records WHERE id=?", (_text(record_id),))
    if not row:
        raise concealed_not_found()
    _probe_or_404(store, actor, row["probe_id"])
    return dict(row)


def _refuse_content(body: dict) -> None:
    present = sorted(key for key in CONTENT_KEYS if key in (body or {}))
    if present:
        raise ApiError(
            422, "PROBE_STORES_REFERENCES_NOT_DOCUMENTS",
            "A probe link is a redacted reference, not a document. Nothing here stores "
            "content, uploads or names: the probe needs to know that a pointer exists "
            "and where it leads, not what the record says.",
            next_actions=["SUPPLY_A_REFERENCE_INSTEAD"], fields=present)


def _quantity(raw, unit) -> dict:
    """A volume with a unit. A rate is refused — it does not say how much moved."""
    from . import quantities
    text = _text(raw)
    unit_text = _text(unit)
    if not text:
        raise missing_basis("quantity (the final volume the record states)")
    combined = f"{text} {unit_text}".strip()
    try:
        volume = quantities.parse_volume(combined)
    except ApiError as error:
        raise ApiError(422, "QUANTITY_NOT_READABLE",
                       "The final quantity must be a number and a unit, for example "
                       "'12 kL'.",
                       detail=error.message, raw=combined,
                       next_actions=["GIVE_THE_VOLUME_AND_THE_UNIT"])
    if volume.is_rate:
        raise ApiError(422, "QUANTITY_IS_A_RATE_NOT_A_VOLUME",
                       "A rate unit does not say how much water moved; the final "
                       "quantity is a volume with its unit.",
                       rate_unit=volume.unit, raw=combined,
                       next_actions=["GIVE_THE_VOLUME_AND_THE_INTERVAL"])
    return {"raw": volume.raw, "value": str(volume.value), "unit": volume.unit,
            "litres": quantities.litres_to_str(volume.litres)}


def _basis_check(store: Store, project_id, record) -> dict:
    """Does the instrument the basis names actually cover the flush date?"""
    instrument_id = record.get("basis_instrument_id")
    if not instrument_id:
        return {"state": "NOT_CHECKED", "means": BASIS_NOT_CHECKED,
                "instrument_id": None, "on_date": record.get("occurred_on")}
    row = store.q1(
        "SELECT i.* FROM instruments i JOIN authority_profile_versions v ON "
        "v.id=i.profile_version_id JOIN authority_profiles p ON p.id=v.profile_id "
        "WHERE i.id=? AND p.project_id=?", (instrument_id, project_id))
    if row is None:
        return {"state": "NOT_CHECKED", "means": BASIS_NOT_CHECKED,
                "instrument_id": instrument_id,
                "on_date": record.get("occurred_on")}
    start, end = row["printed_valid_from"], row["printed_valid_to"]
    when = record.get("occurred_on")
    inside = ((not start or str(when) >= str(start))
              and (not end or str(when) <= str(end)))
    return {
        "state": "VALID_ON_DATE" if inside else "NOT_VALID_ON_DATE",
        "instrument_id": instrument_id,
        "instrument_type": row["instrument_type"],
        "instrument_ref": row["issuer_ref"],
        "on_date": when,
        "printed_valid_from": start, "printed_valid_to": end,
        "means": ("The instrument this product holds covers the flush date."
                  if inside else
                  "The basis the team gave was not in force on the flush date; the "
                  "chain is not reconstructed by a document that had expired."),
    }


def _record_public(store: Store, probe: dict, record: dict) -> dict:
    check = _basis_check(store, probe["project_id"], record)
    links = {}
    for link in LINKS:
        column = LINK_COLUMNS[link]
        state = record.get(f"{column}_state") or "NOT_ATTEMPTED"
        reference = record.get(f"{column}_ref") or ""
        resolved = state == "RECONSTRUCTED"
        if link == "DOCUMENTED_BASIS" and check["state"] == "NOT_VALID_ON_DATE":
            resolved = False
        links[link] = {"state": state, "reference": reference,
                       "resolved": resolved,
                       "quantity": (_quantity_view(record)
                                    if link == "FINAL_QUANTITY" else None)}
    return {
        "record_id": record["id"], "probe_id": record["probe_id"],
        "label": record["label"], "occurred_on": record["occurred_on"],
        "minutes_spent": record["minutes_spent"],
        "links": links,
        "links_resolved": sum(1 for link in links.values() if link["resolved"]),
        "chain_complete": all(link["resolved"] for link in links.values()),
        "contested": [name for name, link in links.items()
                      if link["state"] == "CONTESTED"],
        "missing": [name for name, link in links.items()
                    if link["state"] == "MISSING"],
        "not_attempted": [name for name, link in links.items()
                          if link["state"] == "NOT_ATTEMPTED"],
        "basis_check": check,
        "supplied_by": record["supplied_by"],
        "created_at": record["created_at"],
        "redacted": True,
    }


def _quantity_view(record: dict):
    if not record.get("quantity_raw"):
        return None
    return {"raw": record["quantity_raw"], "unit": record["quantity_unit"],
            "litres": record.get("quantity_litres")}


def _probe_public(probe: dict) -> dict:
    return {key: probe[key] for key in (
        "id", "project_id", "selection_basis", "selection_on",
        "commissioning_lead_ref", "asked_at", "records_requested", "state",
        "closed_at", "closed_by", "recorded_by", "created_at") if key in probe}


# ------------------------------------------------------------------ records --
def open_probe(store: Store, actor: Actor, *, project_id, selection_basis,
               selection_on, commissioning_lead_ref="", asked_at=None) -> dict:
    """Open the exercise: which three records, as at when, asked of whom."""
    project = _project(store, actor, project_id)
    auth.check_action(store, actor, "evidence_record", project_id=project["id"])
    if not _text(selection_basis):
        raise missing_basis("selection_basis (which records were asked for, e.g. the "
                            "last three closed-loop flushes)")
    if not _text(selection_on):
        raise missing_basis("selection_on (the date the 'last three' is relative to)")
    when = parse_date(selection_on, "selection_on")
    asked = parse_date(asked_at, "asked_at") if asked_at else None
    probe_id = new_id("PRB")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO flush_probes(id,project_id,selection_basis,selection_on,"
            "commissioning_lead_ref,asked_at,records_requested,state,recorded_by,"
            "created_at) VALUES(?,?,?,?,?,?,?,'OPEN',?,?)",
            (probe_id, project["id"], _text(selection_basis), str(when),
             _text(commissioning_lead_ref), now_iso() if asked is None else str(asked),
             RECORDS_REQUESTED, actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project["id"], actor_person_id=actor.person_id,
                           action="FLUSH_PROBE_OPENED", entity_type="flush_probe",
                           entity_id=probe_id,
                           payload={"selection_basis": _text(selection_basis),
                                    "selection_on": str(when),
                                    "records_requested": RECORDS_REQUESTED})
    return get_probe(store, actor, probe_id)


def get_probe(store: Store, actor: Actor, probe_id) -> dict:
    probe = _probe_or_404(store, actor, probe_id)
    out = _probe_public(probe)
    records = [_record_public(store, probe, dict(row)) for row in store.q(
        "SELECT * FROM flush_probe_records WHERE probe_id=? ORDER BY occurred_on, id",
        (probe["id"],))]
    out["records"] = records
    out["records_supplied"] = len(records)
    out["shortfall"] = max(0, probe["records_requested"] - len(records))
    out["rule"] = RULE
    out["not_a_purchase_recommendation"] = True
    return out


def list_probes(store: Store, actor: Actor, project_id, *, state=None) -> dict:
    project = _project(store, actor, project_id)
    clauses = ["project_id=?"]
    params: list = [project["id"]]
    if _text(state):
        wanted = _text(state).upper()
        if wanted not in PROBE_STATES:
            raise validation("state is not recognised.", allowed=list(PROBE_STATES))
        clauses.append("state=?")
        params.append(wanted)
    rows = store.q(f"SELECT * FROM flush_probes WHERE {' AND '.join(clauses)} "
                   f"ORDER BY created_at, id", tuple(params))
    items = []
    for row in rows:
        probe = dict(row)
        found = report(store, actor, probe["id"])
        items.append({**_probe_public(probe),
                      "records_supplied": found["records_supplied"],
                      "finding": found["finding"],
                      "links_resolved": found["totals"]["links_resolved"],
                      "links_total": found["totals"]["links_total"]})
    return {"project_id": project["id"], "count": len(items), "probes": items,
            "by_finding": {name: sum(1 for i in items if i["finding"] == name)
                           for name in FINDINGS},
            "not_a_purchase_recommendation": True,
            "rule": RULE}


def record_flush(store: Store, actor: Actor, probe_id, *, label, occurred_on,
                 links=None, minutes_spent=None, basis_instrument_id=None,
                 basis_lead_id=None, extra=None) -> dict:
    """Add one flush record's reconstruction: five links, each with a state.

    ``links`` maps a link name to ``{"state": ..., "reference": ...}``; a link omitted
    is ``NOT_ATTEMPTED``, which is a different answer from ``MISSING``.
    """
    probe = _probe_or_404(store, actor, probe_id)
    if probe["state"] == "CLOSED":
        raise ApiError(409, "PROBE_CLOSED",
                       "This probe is closed; its report is the answer, and a later "
                       "record is a new probe rather than an edit.",
                       next_actions=["OPEN_A_NEW_PROBE"])
    auth.check_action(store, actor, "evidence_record", project_id=probe["project_id"])
    _refuse_content(extra or {})
    if not _text(label):
        raise missing_basis("label (which flush record this is)")
    if not _text(occurred_on):
        raise missing_basis("occurred_on (the date of the flush)")
    when = parse_date(occurred_on, "occurred_on")
    if str(when) > str(probe["selection_on"]):
        raise ApiError(422, "RECORD_OUTSIDE_THE_SELECTION",
                       "This record is later than the date the selection was made "
                       "against, so it cannot be one of the records that were asked "
                       "for.",
                       occurred_on=str(when), selection_on=probe["selection_on"],
                       next_actions=["RECORD_THE_FLUSH_IN_THE_SELECTION"])
    minutes = None
    if minutes_spent is not None and _text(minutes_spent) != "":
        try:
            minutes = int(minutes_spent)
        except (TypeError, ValueError):
            raise validation("minutes_spent must be a whole number of minutes.",
                             field="minutes_spent")
        if minutes < 0:
            raise validation("minutes_spent cannot be negative.")
    if basis_lead_id:
        from . import leads as _leads
        lead = _leads.satisfies(store, actor, basis_lead_id)
        raise ApiError(422, "LEAD_CANNOT_FILL_THE_BASIS_LINK",
                       "A published record is a discovery lead, not the documented "
                       "basis for using a route. A chain whose basis is a minute has "
                       "not been reconstructed; supply the operative order it points "
                       "at.",
                       lead_id=lead["lead_id"], lead_status=lead["status"],
                       next_actions=["SUPPLY_THE_OPERATIVE_ORDER",
                                     "CITE_THE_INSTRUMENT_INSTEAD"])
    instrument_id = None
    if basis_instrument_id:
        row = store.q1(
            "SELECT i.id FROM instruments i JOIN authority_profile_versions v ON "
            "v.id=i.profile_version_id JOIN authority_profiles p ON p.id=v.profile_id "
            "WHERE i.id=? AND p.project_id=?",
            (_text(basis_instrument_id), probe["project_id"]))
        if row is None:
            raise concealed_not_found()
        instrument_id = row["id"]

    given = dict(links or {})
    unknown = sorted(set(given) - set(LINKS))
    if unknown:
        raise validation("links names a link that does not exist.",
                         code="LINK_UNKNOWN", allowed=list(LINKS), unknown=unknown)
    values: dict[str, str] = {}
    states: dict[str, str] = {}
    quantity = None
    for link in LINKS:
        spec = given.get(link) or {}
        if isinstance(spec, str):
            spec = {"state": spec}
        state = _text(spec.get("state")).upper() or "NOT_ATTEMPTED"
        if state not in LINK_STATES:
            raise validation("A link state is not recognised.",
                             code="LINK_STATE_UNKNOWN", link=link,
                             allowed=list(LINK_STATES))
        reference = _text(spec.get("reference"))
        if link == "FINAL_QUANTITY":
            if state == "RECONSTRUCTED":
                quantity = _quantity(spec.get("quantity_raw"),
                                     spec.get("quantity_unit"))
            elif _text(spec.get("quantity_raw")):
                # A contested quantity is preserved verbatim; a rate in it is not the
                # probe's business to reject, so the raw text is kept as given.
                try:
                    quantity = _quantity(spec.get("quantity_raw"),
                                         spec.get("quantity_unit"))
                except ApiError:
                    quantity = {"raw": _text(spec.get("quantity_raw")),
                                "unit": _text(spec.get("quantity_unit")),
                                "litres": None, "value": None}
            states["quantity"] = state
            values["quantity"] = reference
            continue
        if state in {"RECONSTRUCTED", "CONTESTED"} and not reference:
            raise ApiError(422, "LINK_NEEDS_A_REFERENCE",
                           "A link that was found has a reference a reviewer could "
                           "follow; without one the link is still missing.",
                           link=link, state=state,
                           next_actions=["GIVE_THE_REFERENCE",
                                         "MARK_THE_LINK_MISSING"])
        states[LINK_COLUMNS[link]] = state
        values[LINK_COLUMNS[link]] = reference

    record_id = new_id("FLR")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO flush_probe_records(id,probe_id,label,occurred_on,"
            "minutes_spent,physical_system_ref,route_ref,basis_ref,"
            "accepting_party_ref,quantity_ref,physical_system_state,route_state,"
            "basis_state,accepting_party_state,quantity_state,basis_instrument_id,"
            "quantity_raw,quantity_unit,quantity_litres,supplied_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, probe["id"], _text(label), str(when), minutes,
             values.get("physical_system", ""), values.get("route", ""),
             values.get("basis", ""), values.get("accepting_party", ""),
             values.get("quantity", ""),
             states.get("physical_system", "NOT_ATTEMPTED"),
             states.get("route", "NOT_ATTEMPTED"),
             states.get("basis", "NOT_ATTEMPTED"),
             states.get("accepting_party", "NOT_ATTEMPTED"),
             states.get("quantity", "NOT_ATTEMPTED"), instrument_id,
             (quantity or {}).get("raw", ""), (quantity or {}).get("unit", ""),
             (quantity or {}).get("litres"), actor.person_id, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=probe["project_id"],
                           actor_person_id=actor.person_id,
                           action="FLUSH_PROBE_RECORDED",
                           entity_type="flush_probe_record", entity_id=record_id,
                           payload={"probe_id": probe["id"],
                                    "label": _text(label),
                                    "occurred_on": str(when),
                                    "states": states,
                                    "minutes_spent": minutes,
                                    "basis_instrument_id": instrument_id})
    return get_probe(store, actor, probe["id"])


def close_probe(store: Store, actor: Actor, probe_id) -> dict:
    probe = _probe_or_404(store, actor, probe_id)
    if probe["state"] == "CLOSED":
        raise ApiError(409, "PROBE_ALREADY_CLOSED",
                       "This probe is already closed.",
                       closed_at=probe.get("closed_at"))
    auth.check_action(store, actor, "evidence_record", project_id=probe["project_id"])
    supplied = store.q1("SELECT COUNT(*) AS n FROM flush_probe_records WHERE probe_id=?",
                        (probe["id"],))["n"]
    if not supplied:
        raise ApiError(422, "PROBE_HAS_NO_RECORDS",
                       "A probe with no records has nothing to report; record the "
                       "flushes that were asked for, including the ones that could not "
                       "be produced.",
                       next_actions=["RECORD_THE_FLUSHES"])
    with store.tx() as conn:
        conn.execute("UPDATE flush_probes SET state='CLOSED', closed_at=?, closed_by=? "
                     "WHERE id=?", (now_iso(), actor.person_id, probe["id"]))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=probe["project_id"],
                           actor_person_id=actor.person_id,
                           action="FLUSH_PROBE_CLOSED",
                           entity_type="flush_probe", entity_id=probe["id"],
                           payload={"records_supplied": int(supplied)})
    return report(store, actor, probe["id"])


# ------------------------------------------------------------------ report --
def _finding(records: list, requested: int) -> tuple:
    supplied = len(records)
    if supplied == 0:
        return "INCONCLUSIVE", ("No flush record was produced at all. That is an answer "
                                "about retrieval, and the probe makes no claim beyond "
                                "it.")
    if supplied < requested:
        return "INCONCLUSIVE", (
            f"{supplied} of the {requested} records asked for were produced. The probe "
            f"cannot say whether the chain is reconstructable in general from a short "
            f"selection, and it does not read the shortfall as a conclusion.")
    complete = [r for r in records if r["chain_complete"]]
    if len(complete) == supplied:
        return "NO_RECONSTRUCTION_DIFFICULTY", (
            f"All {supplied} records were reconstructed in full, on the team's own "
            f"records. On this evidence the reconstruction burden the probe looks for "
            f"is not present — which is a statement about retrieval here, not about "
            f"whether this product is needed.")
    if not complete:
        return "RECONSTRUCTION_FAILED", (
            f"No record out of {supplied} had all five links. The gaps are listed per "
            f"link and per record: they are what the team could not produce, not a "
            f"judgement about the team.")
    return "PARTIAL_RECONSTRUCTION", (
        f"{len(complete)} of {supplied} records were reconstructed in full. The "
        f"remaining links are what a reader would have to chase by hand.")


def report(store: Store, actor: Actor, probe_id) -> dict:
    """The probe's answer: what was found, what was missing, how long it took."""
    probe = _probe_or_404(store, actor, probe_id)
    rows = [dict(row) for row in store.q(
        "SELECT * FROM flush_probe_records WHERE probe_id=? ORDER BY occurred_on, id",
        (probe["id"],))]
    records = [_record_public(store, probe, row) for row in rows]
    by_link = {link: {state: 0 for state in LINK_STATES} for link in LINKS}
    for record in records:
        for link in LINKS:
            by_link[link][record["links"][link]["state"]] += 1
    resolved = sum(record["links_resolved"] for record in records)
    total = len(records) * len(LINKS)
    minutes = [record["minutes_spent"] for record in records
               if record["minutes_spent"] is not None]
    finding, means = _finding(records, probe["records_requested"])
    return {
        "probe_id": probe["id"], "project_id": probe["project_id"],
        "state": probe["state"], "selection_basis": probe["selection_basis"],
        "selection_on": probe["selection_on"],
        "records_requested": probe["records_requested"],
        "records_supplied": len(records),
        "shortfall": max(0, probe["records_requested"] - len(records)),
        "records": records,
        "by_link": by_link,
        "totals": {
            "links_total": total, "links_resolved": resolved,
            "links_unresolved": total - resolved,
            "records_complete": sum(1 for r in records if r["chain_complete"]),
            "minutes_total": sum(minutes) if minutes else None,
            "minutes_unmeasured": len(records) - len(minutes),
            "contested_links": sum(1 for r in records for link, spec in
                                   r["links"].items() if spec["state"] == "CONTESTED"),
            "basis_checks_failed": sum(1 for r in records
                                       if r["basis_check"]["state"] ==
                                       "NOT_VALID_ON_DATE"),
        },
        "unresolved": [{"record_id": r["record_id"], "label": r["label"],
                        "link": link}
                       for r in records for link, spec in r["links"].items()
                       if not spec["resolved"]],
        "finding": finding,
        "means": means,
        "not_a_purchase_recommendation": True,
        "rule": RULE,
        "discipline": ("A link is a redacted reference. No document, no content and no "
                       "name is stored by this probe."),
    }


def project_report(store: Store, actor: Actor, project_id) -> dict:
    """Every probe on the project, and how many found a reconstructed chain."""
    project = _project(store, actor, project_id)
    rows = store.q("SELECT id FROM flush_probes WHERE project_id=? "
                   "ORDER BY created_at, id", (project["id"],))
    reports = [report(store, actor, row["id"]) for row in rows]
    return {
        "project_id": project["id"],
        "probes": len(reports),
        "by_finding": {name: sum(1 for r in reports if r["finding"] == name)
                       for name in FINDINGS},
        "links_resolved": sum(r["totals"]["links_resolved"] for r in reports),
        "links_total": sum(r["totals"]["links_total"] for r in reports),
        "reports": [{key: r[key] for key in
                     ("probe_id", "finding", "records_supplied", "shortfall")}
                    for r in reports],
        "not_a_purchase_recommendation": True,
        "rule": RULE,
    }


# --------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if row is None:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.probe",
        description="PR-60: the field question that can disprove the thesis (§02).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-ASHA-DEMO")
    sub = parser.add_subparsers(dest="command")

    opening = sub.add_parser("open", parents=[common])
    opening.add_argument("--project", default=None)
    opening.add_argument("--basis", required=True)
    opening.add_argument("--selection-on", required=True)
    opening.add_argument("--lead-ref", default="")

    recording = sub.add_parser("record", parents=[common])
    recording.add_argument("--probe", required=True)
    recording.add_argument("--label", required=True)
    recording.add_argument("--occurred-on", required=True)
    recording.add_argument("--minutes", default=None)
    recording.add_argument("--system", default="")
    recording.add_argument("--route", default="")
    recording.add_argument("--basis-ref", default="")
    recording.add_argument("--party", default="")
    recording.add_argument("--quantity", default="")
    recording.add_argument("--unit", default="")

    closing = sub.add_parser("close", parents=[common])
    closing.add_argument("--probe", required=True)
    reporting = sub.add_parser("report", parents=[common])
    reporting.add_argument("--probe", required=True)
    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--project", default=None)
    overview = sub.add_parser("project", parents=[common])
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
        if args.command == "open":
            out = open_probe(store, actor,
                             project_id=args.project or _default_project(store),
                             selection_basis=args.basis,
                             selection_on=args.selection_on,
                             commissioning_lead_ref=args.lead_ref)
        elif args.command == "record":
            links = {}
            for link, reference in (("PHYSICAL_SYSTEM", args.system),
                                    ("IDENTIFIED_ROUTE", args.route),
                                    ("DOCUMENTED_BASIS", args.basis_ref),
                                    ("ACCEPTING_PARTY", args.party)):
                if reference:
                    links[link] = {"state": "RECONSTRUCTED", "reference": reference}
            if args.quantity:
                links["FINAL_QUANTITY"] = {
                    "state": "RECONSTRUCTED", "quantity_raw": args.quantity,
                    "quantity_unit": args.unit}
            out = record_flush(store, actor, args.probe, label=args.label,
                               occurred_on=args.occurred_on, links=links,
                               minutes_spent=args.minutes)
        elif args.command == "close":
            out = close_probe(store, actor, args.probe)
        elif args.command == "report":
            out = report(store, actor, args.probe)
        elif args.command == "list":
            out = list_probes(store, actor,
                              args.project or _default_project(store))
        else:
            out = project_report(store, actor,
                                 args.project or _default_project(store))
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command in {"report", "close"}:
        print(f"{out['probe_id']}  {out['finding']}  "
              f"records={out['records_supplied']}/{out['records_requested']}  "
              f"links={out['totals']['links_resolved']}/{out['totals']['links_total']}")
        print(f"  {out['means']}")
        for item in out["unresolved"]:
            print(f"  unresolved: {item['label']} — {item['link']}")
        print(f"  not a purchase recommendation: "
              f"{out['not_a_purchase_recommendation']}")
        return 0
    if args.command == "open":
        print(f"{out['id']}  OPEN  {out['records_requested']} record(s) asked for "
              f"as at {out['selection_on']}")
        return 0
    if args.command == "record":
        print(f"{out['id']}  {out['records_supplied']} record(s)  "
              f"shortfall={out['shortfall']}")
        return 0
    if args.command == "list":
        print(f"{out['count']} probe(s)")
        for item in out["probes"]:
            print(f"  {item['id']}  {item['state']}  {item['finding']}  "
                  f"{item['links_resolved']}/{item['links_total']} links")
        return 0
    print(f"{out['project_id']}  probes={out['probes']}  "
          f"links={out['links_resolved']}/{out['links_total']}")
    for name, count in out["by_finding"].items():
        print(f"  {name}: {count}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
