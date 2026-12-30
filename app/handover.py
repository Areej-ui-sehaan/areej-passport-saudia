"""PR-56: the returned handover file — §01's other buyer-side artefact.

Delivery Plan §01 asks the first customer to show two things:

    The first customer should be able to show an actual commissioning register and a
    returned handover file.

PR-55 reads the register.  The returned handover file is harder, because it arrives
from the other side of the transaction and speaks *about* a packet we sent.  Until
now the reviewer's answer entered the product as a receipt reference (PR-13), as
item-level questions (PR-14) and, for external documents, as a signed artefact
(PR-38) — but the file itself, the thing a utility actually returns, had nowhere to
go, and nothing reconciled what it said against what we sent.

**The file is kept, and the file has to identify its packet.**  The bytes, their
digest and the source name are stored against the submission, and a returned
manifest must state the digest of the packet it answers.  A file naming a different
digest is refused (`RETURNED_FOR_ANOTHER_PACKET`, with both digests); a file whose
bytes *are* our own sealed manifest is refused
(`RETURNED_FILE_IS_THE_OUTBOUND_PACKET`), because re-attaching the packet is not a
return.  A covering letter that cannot state a digest is filed with
`packet_verified: false` and the reason — an unproved return says so rather than
looking proved.

**A returned file is the issuer's statement, not this product's decision.**  Its
claimed outcome (`accepted`, `accepted_with_queries`, `refused`, `no_decision_yet`)
is stored as a *claim*, beside a snapshot of what the register actually held when the
file arrived — the reviewer receipt, open and resolved questions, and the decisions —
and the two are compared.  Where they differ the difference is named
(`RECORD_THE_DECISION`, `RAISE_A_QUESTION`, `REVIEW_THE_CLAIM`).  Nothing here
authorises, refuses, satisfies a check or changes a status: `changes_status` is
`false` in every answer, and no decision, signature or submission row is written.

**The recorder cannot be the issuer.**  The file's issuer must be a real
organisation and must not be the organisation that sent the packet
(`RETURNED_ISSUER_IS_THE_SUBMITTER`): a contractor cannot return its own submission
and call it the utility's answer.  The person filing the file is recorded separately,
because a contractor *receiving* the utility's return may legitimately file it.

**A line that names something we never sent is kept and refused.**  Each returned
manifest line is matched against the sealed inventory's artefact ids.  An unknown
reference is stored with `state='REFUSED'` and counted; it is not dropped, and it is
not allowed to become a question in somebody else's name — a claim by the reviewer
that an artefact was queried is reported as a difference, and the product-side
question is still raised by a person (PR-14).

**The receipt stays its own act.**  Filing a return does not record a reviewer
receipt.  When the caller supplies the reference the file carries, the product's own
`submissions.record_reviewer_receipt` is called, with its own refusals and its own
terminal semantics — dispatch, receipt and filing remain separate facts, and none
implies another.

**The same bytes are one return.**  The digest is unique per submission, so a retry
returns the first filing (`duplicate: true`); a re-return after queries is a
different file and therefore a second return, listed in order.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys

from . import auth, cases, submissions
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .register import norm_header
from .util import new_id, now_iso, parse_date, sha256_hex

#: The boundary, quoted in every answer this module returns.
RULE = ("A returned file is the issuer's statement about a packet. It is evidence "
        "of what came back, not a decision of this product: it does not authorise, "
        "refuse, satisfy a check or change a status.")

KINDS = ("RETURNED_MANIFEST", "COVERING_LETTER", "ACKNOWLEDGEMENT")

#: What the reviewer's file says about each line of the packet.
DISPOSITIONS = ("accepted", "queried", "refused", "not_reviewed")

#: Spellings read as the disposition beside them.  ``raw_json`` keeps the word the
#: file actually used, so the mapping is visible rather than a silent rewrite.
DISPOSITION_ALIASES = {"accept": "accepted", "accepted_with_note": "accepted",
                       "reject": "refused", "rejected": "refused",
                       "question": "queried", "queried_for_clarification":
                       "queried", "pending": "not_reviewed",
                       "not_checked": "not_reviewed", "not_reviewed_yet":
                       "not_reviewed"}

#: What the file claims about the whole packet.
CLAIMS = ("accepted", "accepted_with_queries", "refused", "no_decision_yet")

#: Header spellings a returned manifest uses for its three columns.
ALIASES = {
    "artefact_ref": {"artefact", "artefact_id", "artefact_ref", "evidence",
                     "evidence_id", "evidence_ref", "item", "reference", "ref"},
    "disposition": {"disposition", "outcome", "result", "decision", "status",
                    "review_outcome"},
    "note": {"note", "notes", "remark", "remarks", "comment", "comments",
             "reason"},
}

#: A returned file is a document, not a data dump.  The limit is stated so a
#: refusal names it.
MAX_BYTES = 2 * 1024 * 1024


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _content_bytes(content) -> tuple[bytes, str]:
    if isinstance(content, (bytes, bytearray)):
        data = bytes(content)
        try:
            return data, data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise validation(
                "The returned file is not UTF-8 text. Send the bytes a scanner "
                "produced, or a text transcription with its digest recorded.",
                code="RETURNED_FILE_NOT_UTF8", content_bytes=len(data))
    if not isinstance(content, str):
        raise validation("The returned file must be text or bytes.",
                         code="RETURNED_FILE_INVALID")
    return content.encode("utf-8"), content.lstrip("\ufeff")


# --------------------------------------------------------------- the manifest --
def parse_manifest(text: str) -> dict:
    """Read a returned manifest: one line per artefact, with a disposition."""
    reader = csv.reader(io.StringIO(text, newline=""))
    header = None
    index: dict[str, int] = {}
    unmapped: list[str] = []
    items: list[dict] = []
    previous_line = 0
    for cells in reader:
        start = previous_line + 1
        previous_line = reader.line_num
        if not any(_text(c) for c in cells):
            continue
        if header is None:
            header = cells
            for position, cell in enumerate(header):
                key = norm_header(cell)
                canonical = next((name for name, spellings in ALIASES.items()
                                  if key in spellings), None)
                if canonical is None:
                    if _text(cell):
                        unmapped.append(_text(cell))
                    continue
                index.setdefault(canonical, position)
            missing = [name for name in ("artefact_ref", "disposition")
                       if name not in index]
            if missing:
                raise validation(
                    "The returned manifest is missing a column the filing needs.",
                    code="RETURNED_MANIFEST_COLUMNS_MISSING", missing=missing,
                    present=sorted(index))
            continue
        item = {"line_no": start, "raw": [_text(c) for c in cells]}
        item["values"] = {name: (_text(cells[position])
                                 if position < len(cells) else "")
                          for name, position in index.items()}
        items.append(item)
    if header is None:
        raise validation("The returned manifest has no header row.",
                         code="RETURNED_MANIFEST_HEADER_MISSING")
    return {"items": items, "unmapped_columns": unmapped}


def _normalise_item(item: dict) -> dict:
    values = item["values"]
    ref = _text(values.get("artefact_ref"))
    raw_disposition = _text(values.get("disposition"))
    key = norm_header(raw_disposition)
    disposition = key if key in DISPOSITIONS else DISPOSITION_ALIASES.get(key)
    errors: list[dict] = []
    if not ref:
        errors.append({"code": "RETURNED_ITEM_WITHOUT_ARTEFACT",
                       "message": "The line names no artefact of the packet."})
    if not raw_disposition:
        errors.append({"code": "RETURNED_ITEM_WITHOUT_DISPOSITION",
                       "message": "The line records no disposition.",
                       "allowed": list(DISPOSITIONS)})
    elif disposition is None:
        errors.append({"code": "RETURNED_DISPOSITION_UNKNOWN",
                       "message": "The disposition is not one the filing reads.",
                       "disposition": raw_disposition,
                       "allowed": list(DISPOSITIONS)})
    return {"line_no": item["line_no"], "raw": item["raw"],
            "artefact_ref": ref,
            "disposition": disposition or "",
            "file_disposition": raw_disposition,
            "note": _text(values.get("note")), "errors": errors}


# ------------------------------------------------------------- the record side --
def _record_side(store: Store, submission) -> dict:
    """What the product's own records hold *right now*, as a snapshot."""
    revision_id = submission["revision_id"]
    decisions = [dict(row) for row in store.q(
        "SELECT id, intent, is_authorisation, issuer_org_id, issuer_ref, "
        "created_at FROM decisions WHERE revision_id=? ORDER BY created_at, id",
        (revision_id,))]
    questions = [dict(row) for row in store.q(
        "SELECT id, status, field_ref FROM review_questions WHERE revision_id=? "
        "ORDER BY created_at, id", (revision_id,))]
    open_questions = [q["id"] for q in questions if q["status"] == "open"]
    refusal = any(d["intent"] == "REFUSAL" for d in decisions)
    changes = any(d["intent"] == "REQUEST_CHANGES" for d in decisions)
    authorisation = any(d["is_authorisation"] for d in decisions)
    if refusal:
        sentence = "a refusal decision is recorded"
    elif authorisation:
        sentence = "an authorisation decision is recorded"
    elif changes:
        sentence = "a request for changes is recorded"
    elif decisions:
        sentence = "a receipt decision is recorded"
    else:
        sentence = "no decision is recorded"
    return {
        "reviewer_receipt_ref": submission["reviewer_receipt_ref"] or None,
        "reviewer_receipt_at": submission["reviewer_receipt_at"],
        "decisions": decisions,
        "decision_count": len(decisions),
        "authorisation": authorisation,
        "refusal": refusal,
        "changes_requested": changes,
        "open_questions": open_questions,
        "resolved_questions": [q["id"] for q in questions
                               if q["status"] == "resolved"],
        "question_field_refs": sorted({q["field_ref"] for q in questions
                                       if q["field_ref"]}),
        "sentence": sentence,
    }


def _claim_agrees(claim: str, record: dict) -> bool:
    if claim == "accepted":
        return bool(record["authorisation"])
    if claim == "refused":
        return bool(record["refusal"])
    if claim == "accepted_with_queries":
        return bool(record["changes_requested"] or record["open_questions"]
                    or record["resolved_questions"])
    return record["decision_count"] == 0


def _differences(claim, record, items) -> list:
    found: list[dict] = []
    if not _claim_agrees(claim, record):
        # A disagreement has exactly two shapes: the register is blank where the
        # file claims an outcome (the decision has to be taken), or the register
        # holds something else (a person has to look at the claim).
        if record["decision_count"] == 0 and not record["open_questions"]:
            next_action = "RECORD_THE_DECISION"
        else:
            next_action = "REVIEW_THE_CLAIM"
        found.append({
            "kind": "claim", "claim": claim, "recorded": record["sentence"],
            "next_action": next_action,
            "message": ("The file claims one outcome and the register holds "
                        "another; the register is what the product can act on.")})
    queried_without_question = [
        item["artefact_ref"] for item in items
        if item["disposition"] == "queried" and not item["state"] == "REFUSED"
        and item["artefact_ref"] not in record["question_field_refs"]]
    for ref in queried_without_question:
        found.append({
            "kind": "item", "artefact_ref": ref, "disposition": "queried",
            "product_question": None, "next_action": "RAISE_A_QUESTION",
            "message": ("The file queries this artefact and no review question "
                        "exists for it; a question is raised by a reviewer, not "
                        "by a returned file.")})
    refused = [item["artefact_ref"] for item in items
               if item["disposition"] == "refused" and item["state"] == "MATCHED"]
    if refused and record["authorisation"]:
        found.append({
            "kind": "items", "artefacts": refused, "next_action":
            "REVIEW_THE_REFUSAL",
            "message": ("The file refuses artefacts the product's own records "
                        "authorise; the file does not undo the decision, and the "
                        "difference needs a person.")})
    return found


# ------------------------------------------------------------------- filing --
def record_return(store: Store, actor: Actor, *, submission_id, content,
                  kind="RETURNED_MANIFEST", source_name="handover.txt",
                  issuer_org_id, claimed_outcome, packet_digest_claimed=None,
                  issuer_ref="", signatory_ref="", issued_on="",
                  reviewer_receipt_ref="", media_type="text/plain", note="",
                  items=None) -> dict:
    """File a returned handover file against a submission without deciding it."""
    row = store.q1("SELECT * FROM submissions WHERE id=?",
                   (_text(submission_id),))
    if not row:
        raise concealed_not_found()
    submission = dict(row)
    batch = cases.require_batch_access(store, actor, submission["batch_id"])
    auth.check_action(store, actor, "receipt_record",
                      project_id=batch["project_id"])
    kind = _text(kind).upper()
    if kind not in KINDS:
        raise validation("The returned file kind is not recognised.",
                         code="RETURNED_KIND_UNKNOWN", allowed=list(KINDS))
    claim = norm_header(claimed_outcome)
    if claim not in CLAIMS:
        raise validation("The claimed outcome is not one this product records.",
                         code="RETURNED_CLAIM_UNKNOWN",
                         allowed=list(CLAIMS))
    data, text = _content_bytes(content)
    if not data.strip():
        raise validation("The returned file is empty; there is nothing to file.",
                         code="RETURNED_FILE_EMPTY")
    if len(data) > MAX_BYTES:
        raise validation(
            "The returned file is larger than a handover filing accepts; file "
            "the covering letter and attach the bulk as evidence.",
            code="RETURNED_FILE_TOO_LARGE", content_bytes=len(data),
            limit_bytes=MAX_BYTES)
    digest = sha256_hex(data)
    if submission["dispatch_status"] != "dispatched":
        raise validation("A returned file cannot precede dispatch.",
                         code="NOT_DISPATCHED",
                         dispatch_status=submission["dispatch_status"])
    renderings = _packet_renderings(submission)
    matched = [name for name, value in renderings.items() if value == digest]
    if digest == submission["manifest_digest"]:
        matched.append("manifest_digest")
    if matched:
        raise validation(
            "These bytes are the sealed packet itself. A returned file is the "
            "reviewer's answer about the packet, not the packet.",
            code="RETURNED_FILE_IS_THE_OUTBOUND_PACKET",
            manifest_digest=submission["manifest_digest"],
            rendering=matched[0])
    claimed_digest = _text(packet_digest_claimed).lower()
    if claimed_digest and claimed_digest != submission["manifest_digest"]:
        raise validation(
            "The file states the digest of a different packet; filing it here "
            "would attach one packet's answer to another.",
            code="RETURNED_FOR_ANOTHER_PACKET",
            claimed_digest=claimed_digest,
            actual_digest=submission["manifest_digest"],
            submission_id=submission["id"])
    if not claimed_digest and kind == "RETURNED_MANIFEST":
        raise validation(
            "A returned manifest must state the digest of the packet it answers; "
            "without it the filing cannot show which packet was reviewed.",
            code="RETURNED_PACKET_UNIDENTIFIED")
    issuer = _text(issuer_org_id)
    if not issuer:
        raise missing_basis("issuer_org_id")
    if store.q1("SELECT id FROM organisations WHERE id=?", (issuer,)) is None:
        raise validation("The issuer does not resolve to an organisation.",
                         code="RETURNED_ISSUER_UNKNOWN", issuer_org_id=issuer)
    if issuer == batch["created_by_org"]:
        raise validation(
            "The organisation that sent the packet cannot also issue its return; "
            "name the receiving party that produced the file.",
            code="RETURNED_ISSUER_IS_THE_SUBMITTER", issuer_org_id=issuer)
    issued = _text(issued_on)
    if issued:
        try:
            parse_date(issued, "issued_on")
        except ApiError:
            raise validation(
                "issued_on must be the calendar date the file carries "
                "(YYYY-MM-DD), not a local time.",
                code="RETURNED_ISSUED_ON_NOT_A_DATE", issued_on=issued)

    existing = store.q1(
        "SELECT * FROM handover_returns WHERE submission_id=? AND "
        "content_digest=?", (submission["id"], digest))
    if existing:
        return _view(store, existing, duplicate=True)

    unmapped: list[str] = []
    if items is None:
        parsed = (parse_manifest(text) if kind == "RETURNED_MANIFEST"
                  else {"items": [], "unmapped_columns": []})
        unmapped = parsed["unmapped_columns"]
        normalised = [_normalise_item(item) for item in parsed["items"]]
    else:
        normalised = []
        for position, item in enumerate(items):
            item = item or {}
            ref = _text(item.get("artefact_ref") or item.get("artefact")
                        or item.get("artefact_id"))
            raw_disposition = _text(item.get("disposition"))
            normalised.append(_normalise_item({
                "line_no": position + 1,
                "raw": [_text(value) for value in item.values()],
                "values": {"artefact_ref": ref,
                           "disposition": raw_disposition,
                           "note": _text(item.get("note"))}}))
    inventory = _inventory_ids(store, submission)
    seen_refs: dict[str, int] = {}
    for item in normalised:
        if item["artefact_ref"] in seen_refs:
            item["errors"].append({"code": "RETURNED_ITEM_REPEATED",
                                   "message": "The artefact appears twice.",
                                   "first_line": seen_refs[item["artefact_ref"]]})
        else:
            seen_refs[item["artefact_ref"]] = item["line_no"]
        if item["artefact_ref"] and item["artefact_ref"] not in inventory:
            item["errors"].append({
                "code": "RETURNED_ITEM_NOT_IN_PACKET",
                "message": ("The line names an artefact the sealed packet does "
                            "not contain."),
                "artefact_ref": item["artefact_ref"],
                "inventory_size": len(inventory)})
        item["state"] = "REFUSED" if item["errors"] else "MATCHED"

    receipt_recorded = False
    if _text(reviewer_receipt_ref):
        # The receipt is its own fact (PR-13) and is recorded through the
        # product's own use-case, with its own refusals; it happens before the
        # snapshot so the snapshot says what the register then held.
        submissions.record_reviewer_receipt(
            store, actor, submission["id"],
            receipt_ref=_text(reviewer_receipt_ref))
        receipt_recorded = True
        submission = dict(store.q1("SELECT * FROM submissions WHERE id=?",
                                   (submission["id"],)))
    record = _record_side(store, submission)
    differences = _differences(claim, record, normalised)
    agrees = _claim_agrees(claim, record)
    packet_verified = bool(claimed_digest) and \
        claimed_digest == submission["manifest_digest"]
    unverified_reason = "" if packet_verified else (
        "the file does not state which packet it answers")
    return_id = new_id("HOV")
    now = now_iso()
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO handover_returns(id,project_id,submission_id,batch_id,"
            "revision_id,kind,source_name,media_type,content_digest,content_bytes,"
            "content_blob,packet_digest_claimed,packet_digest_actual,"
            "packet_verified,unverified_reason,issuer_org_id,issuer_ref,"
            "signatory_ref,issued_on,claimed_outcome,agrees,record_snapshot_json,"
            "differences_json,receipt_ref,state,recorded_by_person,recorded_by_org,"
            "note,created_at,unmapped_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
            "?,?,?,?,?,?,?)",
            (return_id, batch["project_id"], submission["id"], batch["id"],
             submission["revision_id"], kind, _text(source_name) or "handover.txt",
             _text(media_type) or "text/plain", digest, len(data), data,
             claimed_digest or None, submission["manifest_digest"],
             1 if packet_verified else 0, unverified_reason, issuer,
             _text(issuer_ref), _text(signatory_ref), issued, claim,
             1 if agrees else 0, json.dumps(record, sort_keys=True),
             json.dumps(differences, sort_keys=True), _text(reviewer_receipt_ref),
             "FILED", actor.person_id, actor.acting_org_id, _text(note), now,
             json.dumps(unmapped)))
        for item in normalised:
            conn.execute(
                "INSERT INTO handover_return_items(id,return_id,line_no,"
                "artefact_ref,disposition,file_disposition,note,state,"
                "errors_json,raw_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (new_id("HOI"), return_id, item["line_no"], item["artefact_ref"],
                 item["disposition"], item["file_disposition"], item["note"],
                 item["state"], json.dumps(item["errors"]),
                 json.dumps(item["raw"]), now))
        store.append_event(
            conn, organisation_id=actor.acting_org_id,
            project_id=batch["project_id"], actor_person_id=actor.person_id,
            action="HANDOVER_RETURN_FILED", entity_type="handover_return",
            entity_id=return_id,
            payload={"submission_id": submission["id"], "kind": kind,
                     "content_digest": digest, "issuer_org_id": issuer,
                     "claimed_outcome": claim, "agrees": agrees,
                     "packet_verified": packet_verified,
                     "items": len(normalised),
                     "items_refused": sum(1 for i in normalised
                                          if i["state"] == "REFUSED")})
    if receipt_recorded:
        with store.tx() as conn:
            store.append_event(
                conn, organisation_id=actor.acting_org_id,
                project_id=batch["project_id"], actor_person_id=actor.person_id,
                action="HANDOVER_RETURN_RECEIPT_LINKED",
                entity_type="handover_return", entity_id=return_id,
                payload={"receipt_ref": _text(reviewer_receipt_ref)})
    filed = store.q1("SELECT * FROM handover_returns WHERE id=?", (return_id,))
    out = _view(store, filed)
    out["receipt_recorded"] = receipt_recorded
    return out


def _packet_renderings(submission) -> dict:
    """The digests of the packet the product itself would hand out.

    A returned file must not *be* the packet: re-attaching our own manifest and
    calling it the reviewer's answer is the cheapest way to fake a return.  Every
    rendering this product can produce is named here, so the refusal does not
    depend on which one a customer happened to export.
    """
    manifest = json.loads(submission["manifest_json"] or "{}")
    renderings = {
        "canonical": json.dumps(manifest, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False),
        "sorted_json": json.dumps(manifest, sort_keys=True),
        "indented_json": json.dumps(manifest, sort_keys=True, indent=2),
    }
    return {name: sha256_hex(text.encode("utf-8"))
            for name, text in renderings.items()}


def _inventory_ids(store: Store, submission) -> list:
    manifest = json.loads(submission["manifest_json"] or "{}")
    return [entry.get("artefact_id") for entry in
            manifest.get("evidence_inventory", []) if entry.get("artefact_id")]


# ------------------------------------------------------------------- reads --
def _view(store: Store, row, duplicate=False) -> dict:
    items = [dict(item) for item in store.q(
        "SELECT * FROM handover_return_items WHERE return_id=? ORDER BY line_no",
        (row["id"],))]
    by_disposition: dict[str, int] = {}
    for item in items:
        by_disposition[item["disposition"]] = (
            by_disposition.get(item["disposition"], 0) + 1)
    return {
        "return_id": row["id"],
        "project_id": row["project_id"],
        "submission_id": row["submission_id"],
        "batch_id": row["batch_id"],
        "revision_id": row["revision_id"],
        "kind": row["kind"],
        "state": row["state"],
        "source_name": row["source_name"],
        "media_type": row["media_type"],
        "content_digest": row["content_digest"],
        "content_bytes": row["content_bytes"],
        "content_retained": row["content_blob"] is not None,
        "packet_digest_claimed": row["packet_digest_claimed"],
        "packet_digest_actual": row["packet_digest_actual"],
        "packet_verified": bool(row["packet_verified"]),
        "unverified_reason": row["unverified_reason"],
        "issuer_org_id": row["issuer_org_id"],
        "issuer_ref": row["issuer_ref"],
        "signatory_ref": row["signatory_ref"],
        "issued_on": row["issued_on"],
        "claimed_outcome": row["claimed_outcome"],
        "agrees": bool(row["agrees"]),
        "recorded": json.loads(row["record_snapshot_json"] or "{}"),
        "differences": json.loads(row["differences_json"] or "[]"),
        "receipt_ref": row["receipt_ref"],
        "recorded_by_person": row["recorded_by_person"],
        "recorded_by_org": row["recorded_by_org"],
        "created_at": row["created_at"],
        "unmapped_columns": json.loads(row["unmapped_json"] or "[]"),
        "items": [{"row_id": item["id"], "line_no": item["line_no"],
                   "artefact_ref": item["artefact_ref"],
                   "disposition": item["disposition"],
                   "file_disposition": item["file_disposition"],
                   "note": item["note"], "state": item["state"],
                   "errors": json.loads(item["errors_json"] or "[]")}
                  for item in items],
        "item_counts": {"total": len(items),
                        "matched": sum(1 for i in items
                                       if i["state"] == "MATCHED"),
                        "refused": sum(1 for i in items
                                       if i["state"] == "REFUSED"),
                        "by_disposition": by_disposition},
        "changes_status": False,
        "rule": RULE,
        "duplicate": duplicate,
    }


def get_return(store: Store, actor: Actor, return_id) -> dict:
    row = store.q1("SELECT * FROM handover_returns WHERE id=?",
                   (_text(return_id),))
    if not row:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, row["batch_id"])
    return _view(store, row)


def list_returns(store: Store, actor: Actor, submission_id) -> dict:
    row = store.q1("SELECT * FROM submissions WHERE id=?",
                   (_text(submission_id),))
    if not row:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, row["batch_id"])
    rows = store.q("SELECT * FROM handover_returns WHERE submission_id=? "
                   "ORDER BY created_at, id", (row["id"],))
    return {"submission_id": row["id"],
            "returns": [_view(store, item) for item in rows],
            "count": len(rows), "rule": RULE}


def project_returns(store: Store, actor: Actor, project_id) -> dict:
    auth.accessible_project_or_404(store, actor, project_id)
    rows = store.q("SELECT * FROM handover_returns WHERE project_id=? "
                   "ORDER BY created_at, id", (project_id,))
    items = [_view(store, row) for row in rows]
    return {"project_id": project_id, "returns": items, "count": len(items),
            "outstanding": _outstanding(store, actor, project_id, items),
            "rule": RULE}


def _outstanding(store: Store, actor: Actor, project_id, filed) -> list:
    """Dispatched packets with no returned file — the quiet half of §01."""
    answered = {item["submission_id"] for item in filed}
    rows = store.q(
        "SELECT s.id, s.revision_id, s.dispatch_status FROM submissions s "
        "WHERE s.project_id=? AND s.dispatch_status='dispatched' "
        "ORDER BY s.created_at, s.id", (project_id,))
    return [{"submission_id": row["id"], "revision_id": row["revision_id"]}
            for row in rows if row["id"] not in answered]


def decision_snapshot(store: Store, actor: Actor, revision_id) -> dict:
    """What the register holds for a revision — the other side of the comparison."""
    row = store.q1("SELECT * FROM batch_revisions WHERE id=?",
                   (_text(revision_id),))
    if not row:
        raise concealed_not_found()
    cases.require_batch_access(store, actor, row["batch_id"])
    sealed = submissions.get_submission_for_revision(store, revision_id)
    if not sealed:
        raise validation("The revision has no sealed packet to compare against.",
                         code="NO_SEALED_PACKET", revision_id=revision_id)
    return {"revision_id": revision_id, "submission_id": sealed["id"],
            "manifest_digest": sealed["manifest_digest"],
            "recorded": _record_side(store, sealed), "rule": RULE}


# -------------------------------------------------------------------- CLI --
def _default_project(store: Store) -> str:
    row = store.q1("SELECT id FROM projects ORDER BY created_at, id LIMIT 1")
    if not row:
        raise ApiError(404, "NOT_FOUND", "No project exists in this database.")
    return row["id"]


def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.handover",
        description="PR-56: file a returned handover file against a sealed packet.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    # Filing reuses the reviewer's receipt action (PR-13); the demo records
    # officer holds no receipt action, so the default is the reviewer.
    common.add_argument("--person", default="PER-ROHAN-DEMO",
                        help="whose session files the return")
    sub = parser.add_subparsers(dest="command")
    filing = sub.add_parser("record", parents=[common])
    filing.add_argument("--submission", required=True)
    filing.add_argument("--file", required=True)
    filing.add_argument("--kind", default="RETURNED_MANIFEST")
    filing.add_argument("--issuer", required=True)
    filing.add_argument("--outcome", required=True)
    filing.add_argument("--digest", default=None,
                        help="the packet digest the file states")
    filing.add_argument("--issuer-ref", default="")
    filing.add_argument("--signatory", default="")
    filing.add_argument("--issued-on", default="")
    filing.add_argument("--receipt-ref", default="")
    filing.add_argument("--note", default="")
    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--submission", default=None)
    listing.add_argument("--project", default=None)
    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--return-id", required=True)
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
    try:
        if args.command == "record":
            with open(args.file, "rb") as handle:
                content = handle.read()
            out = record_return(
                store, actor, submission_id=args.submission, content=content,
                kind=args.kind, source_name=args.file.rsplit("/", 1)[-1],
                issuer_org_id=args.issuer, claimed_outcome=args.outcome,
                packet_digest_claimed=args.digest, issuer_ref=args.issuer_ref,
                signatory_ref=args.signatory, issued_on=args.issued_on,
                reviewer_receipt_ref=args.receipt_ref, note=args.note)
        elif args.command == "show":
            out = get_return(store, actor, args.return_id)
        elif args.submission:
            out = list_returns(store, actor, args.submission)
        else:
            out = project_returns(store, actor, args.project or
                                  _default_project(store))
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    if args.command == "record" or args.command == "show":
        print(f"{out['return_id']}  {out['kind']}  packet_verified="
              f"{out['packet_verified']}  claim={out['claimed_outcome']}  "
              f"agrees={out['agrees']}  items={out['item_counts']['total']}")
        for difference in out["differences"]:
            print(f"  difference: {difference['next_action']} — "
                  f"{difference['message']}")
    else:
        for item in out.get("returns", []):
            print(f"{item['return_id']}  {item['state']}  "
                  f"{item['source_name']}  claim={item['claimed_outcome']}  "
                  f"agrees={item['agrees']}")
        if out.get("outstanding") is not None:
            print(f"{len(out['outstanding'])} dispatched packet(s) with no "
                  f"returned file")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
