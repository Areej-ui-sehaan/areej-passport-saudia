"""PR-55: the commissioning register — ingest the customer's own sheet.

Delivery Plan §01 starts from the buyer, not from us:

    The first customer should be able to show an actual commissioning register and
    a returned handover file. For each event, identify the site, phase, route,
    party that could accept or refuse it, evidence available at decision time and
    final quantity. Record a refusal or change of plan as a valid business
    outcome.

The product could already *produce* that register — one case at a time, with
identity, quantity, custody, evidence and review. It could not start from one. A
customer arrives with a sheet already in use, and the honest first move is to read
it rather than ask them to retype a season of events. This module is that read:

**The file is evidence, so the file is kept.**  The digest of the bytes read, the
name it arrived under, the site label the sheet uses and every cell exactly as sent
are stored against the rows they became. A row is never rewritten to fit the model;
`raw_json` keeps what the customer wrote and the parsed columns keep what we
understood, side by side.

**Nothing is manufactured.**  An imported row becomes a *draft* case: no
submission, no signature, no approval, no closeout. The sheet's row is a claim about
the past; the draft is where a claim can be examined. The batch's own
`BATCH_REGISTERED` event is written by `cases`, not here.

**A site label has to be proved.**  The import names the site as the sheet spells
it, and that label must match something this project can actually establish — the
project name, its facility id, or an asset id/alias already bound to a case or an
authority profile. A whole file for another site is refused before a row is read; a
single row carrying another site is a refused row. This is PRD §4's "reuse a tank
name on another site" hazard, met at the door.

**Absent columns are named, not assumed.**  §01 asks for six attributes per event.
When the sheet has no `phase`, `route` or `evidence_ref` column, the report says so
(`absent_columns`) and the register view counts what is missing per case
(`unrecorded`). A blank that means "not recorded" must not look like a value.

**A refusal is a valid outcome, and so is "unknown".**  `accepted`, `refused`,
`withdrawn`, `superseded` and `unknown` are all stored; a blank outcome is *not*
silently read as accepted — the row is refused with `OUTCOME_NOT_RECORDED` and told
to write `unknown` if the outcome was never recorded.

**A refused row stays refused, in the table.**  Every data line is stored with its
reasons, so the customer can see which lines did not make it and why. An importer
that silently drops a line is indistinguishable from one that never saw it.

**The same bytes are one import.**  The content digest is the idempotency key for a
project; a retry after a lost response returns the first import, and the same bytes
offered under another spelling of the site are refused (`IMPORT_LABEL_CONFLICT`)
because two imports of one file would duplicate every event. A
caller-supplied digest is *checked*, never trusted. A dry run validates and stores
its report with `state='DRY_RUN'` and creates no cases, so a rehearsal is citable
without being mistaken for an import.

`list_cases` is the other half of the gap: one project-scoped read of every case with
the §01 attributes it can and cannot answer, and whether it arrived by import or
through the product's own workflow.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys

from . import auth, cases, evidence_levels, plan_changes, projects, quantities
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import new_id, now_iso, parse_date, sha256_hex

#: §01's sentence, quoted where a refusal or a report needs it.
RULE = ("For each event, identify the site, phase, route, party that could accept "
        "or refuse it, evidence available at decision time and final quantity. "
        "Record a refusal or change of plan as a valid business outcome.")

#: The canonical columns, in the order the report reads them.  ``required``
#: columns must exist in the header; ``optional`` ones are accepted when present
#: and named in ``absent_columns`` when they are not.
COLUMNS = (
    ("event_ref", "required"),
    ("site", "required"),
    ("quantity", "required"),
    ("acceptor_party", "required"),
    ("outcome", "required"),
    ("phase", "optional"),
    ("route", "optional"),
    ("evidence_ref", "optional"),
    ("occurred_on", "optional"),
    ("event_purpose", "optional"),
    ("source", "optional"),
    ("boundary", "optional"),
    ("unit", "optional"),
    ("responsible_person", "optional"),
    ("note", "optional"),
)

#: Header spellings a real sheet uses for each canonical column.  A header is
#: normalised (lower-case, runs of non-alphanumerics collapsed to ``_``) before it
#: is looked up, so "Event Ref" and "event-ref" both resolve.
ALIASES = {
    "event_ref": {"event_ref", "event", "event_id", "ref", "reference",
                  "event_reference", "sl_no", "sr_no", "serial_no", "serial"},
    "site": {"site", "site_name", "plant", "plant_name", "facility", "location"},
    "phase": {"phase", "stage", "project_phase", "project_stage"},
    "route": {"route", "discharge_route", "outfall", "path", "line"},
    "acceptor_party": {"acceptor_party", "acceptor", "accepting_party",
                       "reviewer", "accepting_role", "party"},
    "evidence_ref": {"evidence_ref", "evidence", "evidence_at_decision",
                     "evidence_available", "evidence_available_at_decision",
                     "evidence_available_at_decision_time"},
    "quantity": {"quantity", "qty", "volume", "final_quantity",
                 "discharged_quantity"},
    "unit": {"unit", "uom", "units"},
    "outcome": {"outcome", "decision", "decision_outcome", "result",
                "business_outcome"},
    "occurred_on": {"occurred_on", "date", "event_date", "occurred", "event_on"},
    "event_purpose": {"event_purpose", "purpose", "event_class", "event_type"},
    "source": {"source", "source_ref", "origin"},
    "boundary": {"boundary", "physical_boundary", "system_boundary"},
    "responsible_person": {"responsible_person", "responsible", "site_lead",
                           "person_responsible"},
    "note": {"note", "notes", "remarks", "comment", "comments"},
}

#: The outcomes a register may record.  ``refused``, ``withdrawn`` and
#: ``superseded`` are how a refusal or a change of plan is stated; ``unknown`` says
#: the outcome was never recorded, which is a fact about the register.
OUTCOMES = ("accepted", "refused", "withdrawn", "superseded", "unknown")

#: Spellings mapped onto the vocabulary above.  Every mapping is reported on the
#: row (`mapped_json`) so a reader can see that "declined" was read as "refused".
OUTCOME_ALIASES = {
    "accept": "accepted",
    "accepted_at_gate": "accepted",
    "refuse": "refused",
    "declined": "refused",
    "not_accepted": "refused",
    "rejected": "refused",
    "withdrawn_by_party": "withdrawn",
    "change_of_plan": "superseded",
    "superseded_by_plan": "superseded",
    "not_recorded": "unknown",
    "not_known": "unknown",
}

#: What §01 asks a register to identify, minus the two columns every row must
#: carry anyway (``site`` and ``quantity`` are required columns).
ATTRIBUTES = ("phase", "route", "acceptor_party", "evidence_ref", "occurred_on",
              "outcome")


# --------------------------------------------------------------- utilities --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def norm_header(value) -> str:
    """Header normalisation: lower-case, runs of non-alphanumerics to ``_``."""
    out, last = [], False
    for ch in _text(value).lower():
        if ch.isalnum():
            out.append(ch)
            last = False
        elif not last:
            out.append("_")
            last = True
    return "".join(out).strip("_")


def norm_label(value) -> str:
    """Site labels compare on letters and digits only, case-folded."""
    return "".join(ch for ch in _text(value).casefold() if ch.isalnum())


#: A register is a document a customer sends, not a data lake.  The limits are
#: stated here so a refusal names them instead of a worker dying at 3 GB.
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 5000


def _content_bytes(content) -> tuple[bytes, str]:
    if isinstance(content, (bytes, bytearray)):
        data = bytes(content)
        try:
            return data, data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise validation(
                "The register is not UTF-8 text. Save it as UTF-8 (a BOM is "
                "accepted) and send it again — guessing an encoding would "
                "change the cells the file is evidence for.",
                code="REGISTER_NOT_UTF8", content_bytes=len(data))
    if not isinstance(content, str):
        raise validation("The register content must be text or bytes.",
                         code="REGISTER_CONTENT_INVALID")
    return content.encode("utf-8"), content.lstrip("\ufeff")


def site_labels(store: Store, project) -> dict:
    """Every site label this project can prove, keyed by ``norm_label``.

    The project's own name, the facility id on its authority profiles, and the
    asset ids/aliases already bound to a profile or a case revision.  A label
    outside this set is not "wrong", it is *unproved*, and the refusal says so.
    """
    labels: dict[str, str] = {}

    def add(value):
        text = _text(value)
        key = norm_label(text)
        if text and key and key not in labels:
            labels[key] = text

    add(project.get("name"))
    for row in store.q(
            "SELECT facility_id, parcel_ref FROM authority_profiles "
            "WHERE project_id=?", (project["id"],)):
        add(row["facility_id"])
    for row in store.q(
            "SELECT a.external_id, a.alias FROM profile_assets a "
            "JOIN authority_profiles p ON p.id=a.profile_id WHERE p.project_id=?",
            (project["id"],)):
        add(row["external_id"])
        add(row["alias"])
    for row in store.q(
            "SELECT a.external_id, a.alias FROM batch_assets a "
            "JOIN batch_revisions r ON r.id=a.revision_id "
            "JOIN batches b ON b.id=r.batch_id WHERE b.project_id=?",
            (project["id"],)):
        add(row["external_id"])
        add(row["alias"])
    return labels


# ------------------------------------------------------------------ parse --
def parse_register(text: str) -> dict:
    """Read the sheet: header mapping, then one record per data line.

    Structural failures (a missing required column, a duplicated header, a row
    whose width does not match the header) raise here or per row — never a silent
    reinterpretation of the file.
    """
    reader = csv.reader(io.StringIO(text, newline=""))
    header = None
    header_line = 0
    rows: list[dict] = []
    blank_rows = 0
    previous_line = 0
    for cells in reader:
        start_line = previous_line + 1
        previous_line = reader.line_num
        if not any(_text(c) for c in cells):
            blank_rows += 1
            continue
        if header is None:
            header = cells
            header_line = start_line
            continue
        rows.append({"line_no": start_line, "cells": cells})

    if header is None:
        raise validation("The register has no header row.",
                         code="REGISTER_HEADER_MISSING")

    index: dict[str, int] = {}
    duplicate_columns: list[str] = []
    unmapped: list[str] = []
    for position, cell in enumerate(header):
        key = norm_header(cell)
        canonical = next((name for name, spellings in ALIASES.items()
                          if key in spellings), None)
        if canonical is None:
            if _text(cell):
                unmapped.append(_text(cell))
            continue
        if canonical in index:
            duplicate_columns.append(_text(cell))
            continue
        index[canonical] = position
    if duplicate_columns:
        raise validation("Two columns carry the same field.",
                         code="REGISTER_COLUMNS_DUPLICATED",
                         duplicated=duplicate_columns)

    required = [name for name, kind in COLUMNS if kind == "required"]
    missing = [name for name in required if name not in index]
    if missing:
        raise validation(
            "The register is missing a column the import cannot infer.",
            code="REGISTER_COLUMNS_MISSING", missing=missing,
            present=sorted(index), expected=required)

    absent = [name for name, kind in COLUMNS
              if kind == "optional" and name not in index]
    width = len(header)
    for row in rows:
        cells = row["cells"]
        row["values"] = {name: (_text(cells[position])
                                if position < len(cells) else "")
                         for name, position in index.items()}
        row["raw"] = [_text(c) for c in cells]
        row["width_mismatch"] = len(cells) != width
    return {"header": [_text(c) for c in header], "header_line": header_line,
            "index": index, "unmapped_columns": unmapped,
            "absent_columns": absent, "rows": rows,
            "blank_rows": blank_rows}


def _quantity_text(values) -> tuple[str, dict | None]:
    """Join a bare number to its unit column, and notice a contradiction.

    A sheet that says "12 kL" in one column and "L" in another has contradicted
    itself; the import keeps the sheet's text and refuses the row, because picking
    one of the two would be choosing which number the customer meant.
    """
    raw = _text(values.get("quantity"))
    unit = _text(values.get("unit"))
    if not raw or not unit:
        return raw, None
    bare = raw.replace(".", "", 1).replace(",", "").isdigit()
    if bare:
        return f"{raw} {unit}", None
    try:
        volume = quantities.parse_volume(raw)
    except ApiError:
        return raw, None  # the quantity parse reports it with its own reason
    wanted = unit.upper()
    if (not volume.is_rate and wanted in quantities.VOLUME_UNITS
            and quantities.VOLUME_UNITS[wanted]
            != quantities.VOLUME_UNITS[volume.unit]):
        return raw, {
            "code": "QUANTITY_UNIT_CONFLICT",
            "message": ("The quantity and the unit column disagree; record one "
                        "volume with its own unit."),
            "quantity": raw, "unit_column": unit}


def _validate_row(row, *, seen: dict, label: str, person_exists=None) -> dict:
    """Parse one row into attributes and refusal reasons.

    Every check runs; a row can carry several reasons, because a customer fixing
    one problem at a time deserves to see all of them at once.
    """
    values = row["values"]
    errors: list[dict] = []
    mapped: dict[str, str] = {}
    event_ref = _text(values.get("event_ref"))
    if row["width_mismatch"]:
        errors.append({"code": "ROW_WIDTH_MISMATCH",
                       "message": "The row does not have one cell per column.",
                       "cells": len(row["raw"])})
    if not event_ref:
        errors.append({"code": "EVENT_REF_MISSING",
                       "message": "Every row needs the sheet's own event "
                                  "reference."})
    elif event_ref.casefold() in seen:
        errors.append({"code": "EVENT_REF_DUPLICATED",
                       "message": "This event reference already appeared.",
                       "first_line": seen[event_ref.casefold()]})
    else:
        seen[event_ref.casefold()] = row["line_no"]

    site = _text(values.get("site"))
    if not site:
        errors.append({"code": "SITE_MISSING",
                       "message": "Every row needs the site the event happened at."})
    elif norm_label(site) != norm_label(label):
        errors.append({
            "code": "SITE_NOT_THIS_PROJECT",
            "message": ("The row names a different site from the label this "
                        "import was opened for."),
            "row_site": site, "site_label": label})

    acceptor_raw = _text(values.get("acceptor_party"))
    acceptor = norm_header(acceptor_raw)
    if not acceptor:
        errors.append({"code": "ACCEPTOR_PARTY_MISSING",
                       "message": ("Name the party that could accept or refuse "
                                   "the event."),
                       "allowed": list(projects.PARTY_ROLES)})
    elif acceptor not in projects.PARTY_ROLES:
        errors.append({"code": "ACCEPTOR_PARTY_UNKNOWN",
                       "message": "The party is not a role the product can bind.",
                       "acceptor_party": acceptor,
                       "allowed": list(projects.PARTY_ROLES)})
    if acceptor in projects.PARTY_ROLES and acceptor != acceptor_raw:
        mapped["acceptor_party"] = acceptor

    outcome_raw = _text(values.get("outcome"))
    outcome_key = norm_header(outcome_raw)
    outcome = outcome_key if outcome_key in OUTCOMES else None
    if outcome is None and outcome_key in OUTCOME_ALIASES:
        outcome = OUTCOME_ALIASES[outcome_key]
        mapped["outcome"] = outcome
    if not outcome_raw:
        errors.append({
            "code": "OUTCOME_NOT_RECORDED",
            "message": ("Record the outcome. Write \"unknown\" if the outcome "
                        "was never recorded — a blank is not an acceptance."),
            "allowed": list(OUTCOMES)})
    elif outcome is None:
        errors.append({"code": "OUTCOME_UNKNOWN",
                       "message": "The outcome is not one the register records.",
                       "outcome": outcome_raw, "allowed": list(OUTCOMES)})

    quantity_text, conflict = _quantity_text(values)
    if conflict:
        errors.append(conflict)
    litres = None
    if not quantity_text:
        errors.append({"code": "QUANTITY_MISSING",
                       "message": "Every row needs the event's final quantity."})
    else:
        try:
            volume = quantities.parse_volume(quantity_text)
        except ApiError as error:
            errors.append({"code": error.code, "message": error.message,
                           "quantity": quantity_text})
        else:
            if volume.is_rate:
                errors.append({
                    "code": "QUANTITY_IS_A_RATE",
                    "message": ("A rate is not a quantity until it is applied to "
                                "a window; record the volume the event ended at."),
                    "quantity": quantity_text, "rate_unit": volume.unit})
            else:
                litres = quantities.litres_to_str(volume.litres)

    occurred_on = _text(values.get("occurred_on"))
    if occurred_on:
        try:
            parse_date(occurred_on, "occurred_on")
        except ApiError:
            errors.append({
                "code": "OCCURRED_ON_NOT_A_DATE",
                "message": ("The event date must be a calendar date "
                            "(YYYY-MM-DD); a local time would need its own "
                            "offset and is not read from a sheet."),
                "occurred_on": occurred_on})

    responsible = _text(values.get("responsible_person")) or None
    store_person = bool(responsible and person_exists and person_exists(responsible))
    warnings: list[dict] = []
    if responsible and not store_person:
        warnings.append({
            "warning": True,
            "code": "RESPONSIBLE_PERSON_UNRESOLVED",
            "message": ("The sheet names a responsible person who does not "
                        "resolve to an active member; the name is kept as the "
                        "sheet wrote it and the case names nobody."),
            "responsible_person": responsible})
        responsible = None

    purpose = _text(values.get("event_purpose")) or "COMMISSIONING_DISCHARGE"
    attrs = {
        "event_ref": event_ref, "site": site,
        "phase": _text(values.get("phase")), "route": _text(values.get("route")),
        "acceptor_party": acceptor if acceptor in projects.PARTY_ROLES else "",
        "evidence_ref": _text(values.get("evidence_ref")),
        "quantity_raw": quantity_text, "quantity_litres": litres,
        "outcome": outcome or "", "occurred_on": occurred_on,
        "event_purpose": purpose, "source": _text(values.get("source")),
        "boundary": _text(values.get("boundary")),
        "note": _text(values.get("note")),
        "responsible_person": responsible,
        "responsible_person_raw": _text(values.get("responsible_person")),
    }
    return {"line_no": row["line_no"], "raw": row["raw"], "attrs": attrs,
            "errors": errors, "warnings": warnings,
            "mapped": {k: v for k, v in mapped.items() if v}}


# ----------------------------------------------------------------- import --
def _insert_import(store: Store, actor: Actor, *, project_id, source_name,
                   site_label, digest, size, state, parsed, note) -> str:
    import_id = new_id("IMP")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO register_imports(id,project_id,source_name,site_label,"
            "content_digest,content_bytes,state,rows_total,absent_columns_json,"
            "unmapped_columns_json,imported_by_person,imported_by_org,created_at,"
            "note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (import_id, project_id, _text(source_name) or "register.csv",
             site_label, digest, size, state, len(parsed["rows"]),
             json.dumps(parsed["absent_columns"]),
             json.dumps(parsed["unmapped_columns"]), actor.person_id,
             actor.acting_org_id, now_iso(), note))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id,
            action="REGISTER_IMPORT_STARTED" if state != "DRY_RUN"
            else "REGISTER_DRY_RUN",
            entity_type="register_import", entity_id=import_id,
            payload={"source_name": _text(source_name), "site_label": site_label,
                     "content_digest": digest, "rows_total": len(parsed["rows"]),
                     "state": state})
    return import_id


def _reasons(result) -> list:
    return list(result["errors"]) + list(result.get("warnings") or [])


def _insert_row(store: Store, *, import_id, result, state) -> str:
    row_id = new_id("RGR")
    attrs = result["attrs"]
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO register_rows(id,import_id,line_no,event_ref,site,phase,"
            "route,acceptor_party,evidence_ref,quantity_raw,quantity_litres,outcome,"
            "occurred_on,event_purpose,source,boundary,note,responsible_person,"
            "raw_json,mapped_json,state,errors_json,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row_id, import_id, result["line_no"], attrs["event_ref"],
             attrs["site"], attrs["phase"], attrs["route"],
             attrs["acceptor_party"], attrs["evidence_ref"],
             attrs["quantity_raw"], attrs["quantity_litres"], attrs["outcome"],
             attrs["occurred_on"], attrs["event_purpose"], attrs["source"],
             attrs["boundary"], attrs["note"],
             attrs["responsible_person_raw"] or attrs["responsible_person"],
             json.dumps(result["raw"]), json.dumps(result["mapped"]), state,
             json.dumps(_reasons(result)), now_iso()))
    return row_id


def _settle_row(store: Store, actor: Actor, *, project_id, row_id, import_id,
                action, state, batch_id=None, revision_id=None, errors=None):
    with store.tx() as conn:
        conn.execute(
            "UPDATE register_rows SET state=?, batch_id=?, revision_id=?, "
            "errors_json=? WHERE id=?",
            (state, batch_id, revision_id, json.dumps(errors or []), row_id))
        row = conn.execute("SELECT * FROM register_rows WHERE id=?",
                           (row_id,)).fetchone()
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action=action,
            entity_type="register_row", entity_id=row_id,
            payload={"import_id": import_id, "line_no": row["line_no"],
                     "event_ref": row["event_ref"], "state": state,
                     "outcome": row["outcome"], "batch_id": batch_id,
                     "errors": [e.get("code") for e in (errors or [])
                                if not e.get("warning")],
                     "warnings": [e.get("code") for e in (errors or [])
                                  if e.get("warning")]})


def _create_case(store: Store, actor: Actor, *, project_id, attrs) -> dict:
    """One row becomes one draft case, through the product's own use-cases.

    A zero is not a measured opening (PR-06): it is the product's ``zero`` state,
    so a refused event that ended at 0 L is recorded as 0 L rather than as an
    unknown volume with a number attached.
    """
    zero = attrs["quantity_litres"] in ("0", "0.0", "")
    batch = cases.create_batch(
        store, actor, project_id=project_id,
        opening_litres_raw=None if zero else attrs["quantity_raw"],
        opening_state="unknown" if zero else "measured",
        event_purpose=attrs["event_purpose"],
        responsible_person_id=attrs.get("responsible_person"),
        source=attrs["source"], physical_boundary=attrs["boundary"])
    revision_id = batch["revisions"][0]["id"]
    cases.set_quantity(store, actor, revision_id=revision_id,
                       raw=attrs["quantity_raw"],
                       state="zero" if zero else "measured",
                       measurement_source=f"register {attrs['event_ref']}")
    return {"batch_id": batch["id"], "revision_id": revision_id}


def _report(store: Store, import_row, *, idempotent=False, include_rows=False,
            limit=200, extra=None) -> dict:
    rows = store.q("SELECT * FROM register_rows WHERE import_id=? "
                   "ORDER BY line_no", (import_row["id"],))
    counts = {"IMPORTED": 0, "REFUSED": 0, "PENDING": 0, "DRY_RUN": 0}
    by_outcome: dict[str, int] = {}
    unrecorded = {name: 0 for name in ATTRIBUTES}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
        if row["state"] == "IMPORTED":
            by_outcome[row["outcome"]] = by_outcome.get(row["outcome"], 0) + 1
            for name in ATTRIBUTES:
                if not _text(row[name]):
                    unrecorded[name] += 1
    state = import_row["state"]
    report = {
        "import_id": import_row["id"],
        "project_id": import_row["project_id"],
        "source_name": import_row["source_name"],
        "site_label": import_row["site_label"],
        "content_digest": import_row["content_digest"],
        "content_bytes": import_row["content_bytes"],
        "state": state,
        "dry_run": state == "DRY_RUN",
        "idempotent": idempotent,
        "created_at": import_row["created_at"],
        "imported_by_person": import_row["imported_by_person"],
        "note": import_row["note"],
        "rows_total": len(rows),
        "rows_imported": counts.get("IMPORTED", 0),
        "rows_refused": counts.get("REFUSED", 0),
        "rows_pending": counts.get("PENDING", 0),
        "rows_would_import": (len(rows) - counts.get("REFUSED", 0)
                              if state == "DRY_RUN" else None),
        "by_outcome": by_outcome,
        "unrecorded": unrecorded,
        "duplicate_refs": json.loads(import_row["duplicate_refs_json"] or "[]"),
        "absent_columns": json.loads(import_row["absent_columns_json"] or "[]"),
        "unmapped_columns": json.loads(import_row["unmapped_columns_json"] or "[]"),
        "rule": RULE,
    }
    report.update(extra or {})
    if include_rows:
        report["rows"] = [_row_view(r) for r in rows[:limit]]
        report["rows_returned"] = len(report["rows"])
    return report


def _row_view(row) -> dict:
    return {
        "row_id": row["id"], "line_no": row["line_no"],
        "event_ref": row["event_ref"], "state": row["state"],
        "site": row["site"], "phase": row["phase"], "route": row["route"],
        "acceptor_party": row["acceptor_party"],
        "evidence_ref": row["evidence_ref"],
        "quantity_raw": row["quantity_raw"],
        "quantity_litres": row["quantity_litres"],
        "outcome": row["outcome"], "occurred_on": row["occurred_on"],
        "batch_id": row["batch_id"], "revision_id": row["revision_id"],
        "errors": [e for e in json.loads(row["errors_json"] or "[]")
                   if not e.get("warning")],
        "warnings": [w for w in json.loads(row["errors_json"] or "[]")
                     if w.get("warning")],
        "mapped": json.loads(row["mapped_json"] or "{}"),
        "raw": json.loads(row["raw_json"] or "[]"),
    }


def import_register(store: Store, actor: Actor, *, project_id, site_label,
                    content, source_name="register.csv", content_sha256=None,
                    dry_run=False, note="", include_rows=False,
                    limit=200) -> dict:
    """Read a customer's commissioning register into draft cases.

    The file's digest is the idempotency key for the project: the same bytes are one
    import (a retry after a lost response returns the first), and the same bytes
    offered under a second spelling of the site are refused rather than duplicated.
    """
    project = auth.accessible_project_or_404(store, actor, project_id)
    auth.check_action(store, actor, "batch_create", project_id=project_id)
    data, text = _content_bytes(content)
    if len(data) > MAX_BYTES:
        raise validation(
            "The register is larger than this import accepts; split it by site "
            "or season and send each part as its own import.",
            code="REGISTER_TOO_LARGE", content_bytes=len(data),
            limit_bytes=MAX_BYTES)
    digest = sha256_hex(data)
    supplied = _text(content_sha256).lower()
    if supplied and supplied != digest:
        raise validation(
            "The content digest does not match the bytes received; the file "
            "changed in transit or was assembled from different parts.",
            code="CONTENT_DIGEST_MISMATCH", supplied_digest=supplied,
            computed_digest=digest)
    label = _text(site_label)
    if not label:
        raise missing_basis("site_label")
    labels = site_labels(store, project)
    if norm_label(label) not in labels:
        raise validation(
            "The site label is not one this project can prove. Name the site as "
            "the project or one of its bound assets is recorded.",
            code="SITE_LABEL_NOT_THIS_PROJECT", site_label=label,
            allowed_labels=sorted(set(labels.values())))

    already = store.q1(
        "SELECT * FROM register_imports WHERE project_id=? AND content_digest=? "
        "AND state='IMPORTED'", (project_id, digest))
    if already:
        if norm_label(already["site_label"]) != norm_label(label):
            raise validation(
                "These exact bytes are already imported for this project under a "
                "different site label; importing them again under this one would "
                "duplicate every event.",
                code="IMPORT_LABEL_CONFLICT",
                existing_import=already["id"],
                existing_site_label=already["site_label"],
                requested_site_label=label)
        if not dry_run:
            return _report(store, already, idempotent=True,
                           include_rows=include_rows, limit=limit)

    parsed = parse_register(text)
    if len(parsed["rows"]) > MAX_ROWS:
        raise validation(
            "The register has more rows than one import accepts; split it and "
            "send each part as its own import so every line is reviewable.",
            code="REGISTER_TOO_MANY_ROWS", rows=len(parsed["rows"]),
            limit_rows=MAX_ROWS)
    state = "DRY_RUN" if dry_run else ("EMPTY" if not parsed["rows"] else "IMPORTED")
    import_id = _insert_import(
        store, actor, project_id=project_id, source_name=source_name,
        site_label=label, digest=digest, size=len(data),
        state=state, parsed=parsed, note=note)

    seen: dict[str, int] = {}
    duplicates: list[dict] = []
    def person_exists(person_id):
        return store.q1("SELECT id FROM persons WHERE id=? AND status='active'",
                        (person_id,)) is not None

    for row in parsed["rows"]:
        result = _validate_row(row, seen=seen, label=label,
                              person_exists=person_exists)
        duplicates.extend(e for e in result["errors"]
                          if e["code"] == "EVENT_REF_DUPLICATED")
        if dry_run:
            _insert_row(store, import_id=import_id, result=result,
                        state="DRY_RUN")
            continue
        if result["errors"]:
            row_id = _insert_row(store, import_id=import_id, result=result,
                                 state="REFUSED")
            _settle_row(store, actor, project_id=project_id, row_id=row_id,
                        import_id=import_id, action="REGISTER_ROW_REFUSED",
                        state="REFUSED", errors=_reasons(result))
            continue
        row_id = _insert_row(store, import_id=import_id, result=result,
                            state="PENDING")
        try:
            made = _create_case(store, actor, project_id=project_id,
                                attrs=result["attrs"])
        except ApiError as error:
            errors = result["errors"] + [{"code": error.code,
                                          "message": error.message}]
            _settle_row(store, actor, project_id=project_id, row_id=row_id,
                        import_id=import_id, action="REGISTER_ROW_REFUSED",
                        state="REFUSED", errors=errors)
            continue
        _settle_row(store, actor, project_id=project_id, row_id=row_id,
                    import_id=import_id, action="REGISTER_ROW_IMPORTED",
                    state="IMPORTED", batch_id=made["batch_id"],
                    revision_id=made["revision_id"],
                    errors=result.get("warnings") or [])

    with store.tx() as conn:
        conn.execute(
            "UPDATE register_imports SET rows_imported=("
            "SELECT COUNT(*) FROM register_rows WHERE import_id=? AND "
            "state='IMPORTED'), rows_refused=("
            "SELECT COUNT(*) FROM register_rows WHERE import_id=? AND "
            "state='REFUSED'), rows_pending=("
            "SELECT COUNT(*) FROM register_rows WHERE import_id=? AND "
            "state='PENDING'), duplicate_refs_json=? WHERE id=?",
            (import_id, import_id, import_id, json.dumps(duplicates), import_id))
        import_row = conn.execute("SELECT * FROM register_imports WHERE id=?",
                                  (import_id,)).fetchone()
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id,
            action="REGISTER_IMPORTED" if not dry_run else "REGISTER_DRY_RUN_DONE",
            entity_type="register_import", entity_id=import_id,
            payload={"source_name": _text(source_name), "site_label": label,
                     "content_digest": digest,
                     "rows_total": import_row["rows_total"],
                     "rows_imported": import_row["rows_imported"],
                     "rows_refused": import_row["rows_refused"],
                     "absent_columns": parsed["absent_columns"],
                     "unmapped_columns": parsed["unmapped_columns"]})
    return _report(store, import_row, include_rows=include_rows, limit=limit,
                   extra={"already_imported": already["id"] if already else None})


# ------------------------------------------------------------------ reads --
def list_imports(store: Store, actor: Actor, project_id) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT * FROM register_imports WHERE project_id=? "
                   "ORDER BY created_at, id", (project_id,))
    return {"project_id": project_id,
            "items": [_report(store, row) for row in rows]}


def get_import(store: Store, actor: Actor, project_id, import_id, *,
               limit=200) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    row = store.q1("SELECT * FROM register_imports WHERE id=? AND project_id=?",
                   (_text(import_id), project_id))
    if not row:
        from .errors import concealed_not_found
        raise concealed_not_found()
    return _report(store, row, include_rows=True, limit=limit)


def list_cases(store: Store, actor: Actor, project_id, *, outcome=None,
               imported=None, limit=None) -> dict:
    """One project's cases, with §01's attributes and what is missing from them."""
    auth.accessible_project_or_404(store, actor, project_id)
    clauses = ["b.project_id=?"]
    params: list = [project_id]
    if _text(outcome):
        clauses.append("rr.outcome=?")
        params.append(_text(outcome).lower())
    if imported is True:
        clauses.append("rr.batch_id IS NOT NULL")
    elif imported is False:
        clauses.append("rr.batch_id IS NULL")
    sql = (
        "SELECT b.id AS batch_id, b.status, b.event_purpose, "
        "b.responsible_person_id, b.opening_raw, b.opening_litres, b.opening_unit, "
        "b.created_at, b.current_revision_no, r.id AS revision_id, r.revision_no, "
        "r.source, r.physical_boundary, q.requested_raw, q.requested_litres, "
        "q.unit AS quantity_unit, q.state AS quantity_state, rr.id AS row_id, "
        "rr.event_ref, rr.phase, rr.route, rr.acceptor_party, rr.evidence_ref, "
        "rr.occurred_on, rr.outcome, rr.import_id, rr.state AS register_state "
        "FROM batches b "
        "LEFT JOIN batch_revisions r ON r.batch_id=b.id AND "
        "r.revision_no=b.current_revision_no "
        "LEFT JOIN batch_quantities q ON q.revision_id=r.id "
        "LEFT JOIN register_rows rr ON rr.batch_id=b.id "
        f"WHERE {' AND '.join(clauses)} ORDER BY b.created_at, b.id")
    rows = store.q(sql, tuple(params))
    items = []
    for row in rows:
        quantity = None
        raw = row["requested_raw"] or row["opening_raw"]
        litres = row["requested_litres"] or row["opening_litres"]
        if raw or litres:
            quantity = {"raw": raw, "litres": litres,
                        "unit": row["quantity_unit"] or row["opening_unit"] or "L"}
        register = None
        if row["row_id"]:
            register = {"event_ref": row["event_ref"], "phase": row["phase"],
                        "route": row["route"],
                        "acceptor_party": row["acceptor_party"],
                        "evidence_ref": row["evidence_ref"],
                        "occurred_on": row["occurred_on"],
                        "outcome": row["outcome"],
                        "import_id": row["import_id"],
                        "row_state": row["register_state"]}
        items.append({
            "batch_id": row["batch_id"], "status": row["status"],
            "event_purpose": row["event_purpose"],
            "responsible_person_id": row["responsible_person_id"],
            "opened_at": row["created_at"],
            "revision": {"id": row["revision_id"], "no": row["revision_no"],
                         "source": row["source"],
                         "boundary": row["physical_boundary"]},
            "quantity": quantity,
            "outcome": row["outcome"] or None,
            "imported": row["row_id"] is not None,
            "register": register,
        })
    if limit:
        items = items[:int(limit)]
    by_outcome: dict[str, int] = {}
    unrecorded = {name: 0 for name in ATTRIBUTES}
    imported_count = 0
    for item in items:
        if not item["imported"]:
            continue
        imported_count += 1
        by_outcome[item["outcome"] or "unknown"] = (
            by_outcome.get(item["outcome"] or "unknown", 0) + 1)
        for name in ATTRIBUTES:
            if not _text((item["register"] or {}).get(name)):
                unrecorded[name] += 1
    # PR-57: §01's "change of plan" half. A case whose plan changed is listed with
    # the plan that is actually in force, and the project says how many cases are no
    # longer evidence for the plan they were sealed under (PRD §25).
    summaries = plan_changes.plan_summaries(store, project_id)
    for item in items:
        summary = summaries.get(item["batch_id"])
        item["plan"] = {
            "plan_status": summary["plan_status"] if summary else "AS_SEALED",
            "presentation_basis": (summary["presentation_basis"] if summary
                                   else plan_changes.PRESENTATION["AS_SEALED"]),
            "evidence_for_original_plan": (summary["evidence_for_original_plan"]
                                           if summary else True),
            "change_count": summary["count"] if summary else 0,
            "kinds": summary["kinds"] if summary else [],
            "effective_destination": (summary["effective_destination"]
                                      if summary else None),
            "effective_litres": summary["effective_litres"] if summary else None,
            "effective_change_id": (summary["effective_change_id"]
                                    if summary else None),
        }
    # PR-58: §01's "evidence available at decision time", counted on the scale rather
    # than narrated. A case reports how many artefacts reach each rung and how many
    # are unrecorded, so the register can say what the evidence was worth checking.
    evidence_counts = {"basis": "listed_cases", "files": 0,
                       "by_level": {name: 0 for name in evidence_levels.LEVELS},
                       "with_holes": 0, "disputed": 0, "usable_by_rules": 0,
                       "unrecorded": {"not_cleared": 0, "fields_unverified": 0,
                                      "scope_unverified": 0,
                                      "not_externally_signed": 0}}
    for item in items:
        ladder = evidence_levels.ladder(store, actor, item["batch_id"])
        item["evidence"] = {
            "files": ladder["count"], "by_level": ladder["by_level"],
            "reaches": ladder["reached"], "with_holes": ladder["with_holes"],
            "disputed": len(ladder["disputed"]),
            "usable_by_rules": len(ladder["usable_by_rules"]),
            "unrecorded": ladder["unrecorded"],
        }
        for name, count in ladder["by_level"].items():
            evidence_counts["by_level"][name] = (
                evidence_counts["by_level"].get(name, 0) + count)
        evidence_counts["files"] += ladder["count"]
        evidence_counts["with_holes"] += ladder["with_holes"]
        evidence_counts["disputed"] += len(ladder["disputed"])
        evidence_counts["usable_by_rules"] += len(ladder["usable_by_rules"])
        for name, count in ladder["unrecorded"].items():
            evidence_counts["unrecorded"][name] += count
    plan_counts = {"count": 0, "changed_cases": 0, "abandoned_cases": 0,
                   "by_kind": {},
                   "not_evidence_for_the_original_plan": 0}
    for item in items:
        plan = item["plan"]
        plan_counts["count"] += plan["change_count"]
        for kind in plan["kinds"]:
            plan_counts["by_kind"][kind] = plan_counts["by_kind"].get(kind, 0) + 1
        if plan["plan_status"] == "CHANGED":
            plan_counts["changed_cases"] += 1
        elif plan["plan_status"] == "ABANDONED":
            plan_counts["abandoned_cases"] += 1
        if not plan["evidence_for_original_plan"]:
            plan_counts["not_evidence_for_the_original_plan"] += 1
    return {"project_id": project_id, "cases": items, "count": len(items),
            "imported": imported_count,
            "by_outcome": by_outcome, "unrecorded": unrecorded,
            "plan_changes": plan_counts,
            "evidence_levels": evidence_counts,
            "rule": RULE}


# -------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if not row:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through subprocess
    parser = argparse.ArgumentParser(
        prog="python3 -m app.register",
        description="PR-55: read a customer's commissioning register into the "
                    "product, and list a project's cases.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--project", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO",
                        help="whose session runs the import")
    sub = parser.add_subparsers(dest="command")
    reading = sub.add_parser("import", parents=[common])
    reading.add_argument("--file", required=True)
    reading.add_argument("--site", required=True,
                         help="the site as the sheet spells it")
    reading.add_argument("--dry-run", action="store_true")
    reading.add_argument("--digest", default=None)
    reading.add_argument("--note", default="")
    listing = sub.add_parser("cases", parents=[common])
    listing.add_argument("--outcome", default=None)
    listing.add_argument("--imported", default=None,
                         choices=["yes", "no"])
    listing.add_argument("--limit", type=int, default=None)
    report = sub.add_parser("imports", parents=[common])
    report.add_argument("--import-id", default=None)
    args = parser.parse_args(argv)

    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active "
              f"membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or _default_project(store)
    try:
        if args.command == "import":
            with open(args.file, "rb") as handle:
                content = handle.read()
            out = import_register(
                store, actor, project_id=project_id, site_label=args.site,
                content=content, source_name=args.file.rsplit("/", 1)[-1],
                content_sha256=args.digest, dry_run=args.dry_run,
                note=args.note, include_rows=True)
        elif args.command == "imports":
            if args.import_id:
                out = get_import(store, actor, project_id, args.import_id)
            else:
                out = list_imports(store, actor, project_id)
        else:
            out = list_cases(
                store, actor, project_id, outcome=args.outcome,
                imported=None if args.imported is None else args.imported == "yes",
                limit=args.limit)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.command == "import":
        print(f"{out['state']}  {out['import_id']}  site={out['site_label']}  "
              f"rows={out['rows_total']} imported={out['rows_imported']} "
              f"refused={out['rows_refused']}")
        for row in out.get("rows", []):
            state = row["state"]
            detail = ", ".join(e["code"] for e in row["errors"])
            print(f"  line {row['line_no']:>3}  {row['event_ref']:<18} "
                  f"{state:<9} {row['outcome']:<10} {detail}")
    elif args.command == "imports":
        for item in out.get("items", [out]):
            print(f"{item['import_id']}  {item['state']:<9} "
                  f"{item['site_label']}  rows={item['rows_total']} "
                  f"imported={item['rows_imported']} "
                  f"refused={item['rows_refused']}")
    else:
        print(f"{out['count']} cases ({out['imported']} imported) — "
              f"{out['by_outcome']}")
        for item in out["cases"]:
            ref = (item["register"] or {}).get("event_ref", "-")
            print(f"  {item['batch_id']}  {item['status']:<8} {ref:<18} "
                  f"{item['outcome'] or '-':<10} "
                  f"{(item['quantity'] or {}).get('raw') or '-'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
