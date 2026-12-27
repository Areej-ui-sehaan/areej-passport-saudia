"""Independent receipts for acknowledged evidence (PRD 11, PR-30).

A receipt is only independent if losing the database cannot lose it.  So a
receipt is written, in this order, to

1. a hash-chained append-only **journal file** outside the store
   (``BATCH_PASSPORT_RECEIPT_JOURNAL``, default ``data/receipts.jsonl``), and
2. a convenience mirror table inside the store, which is expected to die with
   the database and is named so.

Each line is canonical JSON carrying ``previous_receipt_digest`` and its own
``receipt_digest``, so the journal verifies as a chain: a deleted line, a
reordered line or an edited line is detectable, and :func:`read_journal` names
the first broken receipt.  A restored copy is compared with the journal — never
with its own mirror — which is what makes "compare object inventory with
independent receipts" mean something.

Three kinds are issued:

* ``EVIDENCE_ACKNOWLEDGED`` — an evidence object was acknowledged, with its
  digest and byte length (the object inventory).
* ``COMMITTED_STOP`` — a protective hold (a stop) was committed.  A stop that
  is receipted and missing from a restored copy must prevent reopening.
* ``COMMIT_BOUNDARY`` — the committed audit head at a checkpoint, so the
  sequence heads can be compared after a loss.
"""
from __future__ import annotations

import json
import os

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import canonical_json, now_iso, new_id, sha256_hex

JOURNAL_ENV = "BATCH_PASSPORT_RECEIPT_JOURNAL"
DEFAULT_JOURNAL = "data/receipts.jsonl"

EVIDENCE_ACKNOWLEDGED = "EVIDENCE_ACKNOWLEDGED"
COMMITTED_STOP = "COMMITTED_STOP"
COMMIT_BOUNDARY = "COMMIT_BOUNDARY"
KINDS = {EVIDENCE_ACKNOWLEDGED, COMMITTED_STOP, COMMIT_BOUNDARY}

STOP_STATES = ("protective", "confirmed")


def journal_path(explicit=None) -> str:
    return str(explicit or os.environ.get(JOURNAL_ENV) or DEFAULT_JOURNAL)


def _head(store: Store) -> int:
    return int(store.q1("SELECT COALESCE(MAX(seq), 0) AS n FROM audit_events")["n"])


def _journal_tail(path: str) -> str:
    """The digest of the last journal line — the chain's working head.

    The journal is authoritative and append-ordered, so the chain is extended
    from the file itself rather than from the store's mirror (which may be
    older, newer, or lost).
    """
    if not os.path.exists(path):
        return "GENESIS"
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(size - 65536, 0))
        tail = handle.read()
    lines = [line for line in tail.split(b"\n") if line.strip()]
    if not lines:
        return "GENESIS"
    try:
        return json.loads(lines[-1])["receipt_digest"]
    except (json.JSONDecodeError, KeyError):
        raise ApiError(
            409, "RECEIPT_JOURNAL_UNREADABLE",
            "The receipt journal's last line cannot be read, so no receipt "
            "can be chained onto it.",
            next_actions=["INSPECT_RECEIPT_JOURNAL"], journal_ref=path)


def _body(store: Store, actor: Actor, *, kind, subject_id, subject_digest,
          object_key, object_digest, object_bytes, detail, previous) -> dict:
    return {
        "receipt_ref": new_id("RCP"),
        "kind": kind,
        "subject_id": subject_id,
        "subject_digest": subject_digest,
        "object_key": object_key,
        "object_digest": object_digest,
        "object_bytes": object_bytes,
        "detail": detail,
        "audit_seq": _head(store),
        "committed_at": now_iso(),
        "issued_by_person": actor.person_id,
        "issued_by_org": actor.acting_org_id,
        "previous_receipt_digest": previous,
    }


def _append(journal: str, body: dict) -> str:
    payload = {**body, "receipt_digest": sha256_hex(canonical_json(body))}
    line = canonical_json(payload).decode("utf-8")
    directory = os.path.dirname(journal) or "."
    os.makedirs(directory, exist_ok=True)
    with open(journal, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return json.loads(line)["receipt_digest"]


def issue(store: Store, actor: Actor, *, kind, subject_id, subject_digest="",
          object_key="", object_digest="", object_bytes=None, detail=None,
          journal=None) -> dict:
    """Issue one receipt into the journal and its mirror."""
    auth.check_action(store, actor, "recovery_admin")
    kind = str(kind or "").strip().upper()
    if kind not in KINDS:
        raise validation("Receipt kind is not recognised.", code="RECEIPT_KIND_UNKNOWN",
                         kind=kind, allowed=sorted(KINDS))
    subject_id = str(subject_id or "").strip()
    if not subject_id:
        raise missing_basis("subject_id (what was acknowledged)")
    if object_bytes is not None:
        try:
            object_bytes = int(object_bytes)
        except (TypeError, ValueError):
            raise validation("object_bytes must be a whole number.",
                             code="INVALID_OBJECT_SIZE")
        if object_bytes < 0:
            raise validation("object_bytes cannot be negative.",
                             code="INVALID_OBJECT_SIZE")
    journal = journal_path(journal)
    previous = _journal_tail(journal)
    body = _body(store, actor, kind=kind, subject_id=subject_id,
                 subject_digest=str(subject_digest or ""),
                 object_key=str(object_key or ""),
                 object_digest=str(object_digest or ""),
                 object_bytes=object_bytes, detail=detail or {},
                 previous=previous)
    digest = _append(journal, body)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO recovery_receipt_mirror(receipt_ref,kind,subject_id,"
            "subject_digest,object_key,object_digest,object_bytes,audit_seq,"
            "committed_at,issued_by_person,issued_by_org,previous_receipt_digest,"
            "receipt_digest,journal_ref,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (body["receipt_ref"], kind, subject_id, body["subject_digest"],
             body["object_key"], body["object_digest"], object_bytes,
             body["audit_seq"], body["committed_at"], actor.person_id,
             actor.acting_org_id, previous, digest, journal, now_iso()))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="INDEPENDENT_RECEIPT_ISSUED",
                           entity_type="evidence_receipt",
                           entity_id=body["receipt_ref"],
                           payload={"kind": kind, "subject_id": subject_id,
                                    "object_digest": body["object_digest"],
                                    "object_bytes": object_bytes,
                                    "audit_seq": body["audit_seq"],
                                    "receipt_digest": digest,
                                    "journal_ref": journal})
    return {**body, "receipt_digest": digest, "journal_ref": journal}


def list_receipts(store: Store, actor: Actor, *, kind=None, subject_id=None) -> list:
    auth.check_action(store, actor, "search")
    sql = "SELECT * FROM recovery_receipt_mirror WHERE 1=1"
    params: list = []
    if kind:
        sql += " AND kind=?"
        params.append(str(kind).upper())
    if subject_id:
        sql += " AND subject_id=?"
        params.append(subject_id)
    sql += " ORDER BY created_at, receipt_ref"
    return [dict(r) for r in store.q(sql, tuple(params))]


def has_receipt(store: Store, *, kind, subject_id) -> bool:
    return store.q1("SELECT receipt_ref FROM recovery_receipt_mirror "
                    "WHERE kind=? AND subject_id=?", (kind, subject_id)) is not None


def read_journal(journal=None) -> dict:
    """Verify the hash chain and return the receipts it contains."""
    path = journal_path(journal)
    receipts: list = []
    broken_at = None
    previous = "GENESIS"
    if not os.path.exists(path):
        return {"journal_ref": path, "receipts": [], "count": 0,
                "chain_ok": True, "broken_at": None, "exists": False,
                "latest_digest": None}
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                body = json.loads(line)
            except json.JSONDecodeError:
                broken_at = broken_at or {"reason": "UNPARSEABLE_LINE",
                                          "index": len(receipts)}
                break
            claimed = body.pop("receipt_digest", "")
            if body.get("previous_receipt_digest") != previous or \
                    sha256_hex(canonical_json(body)) != claimed:
                broken_at = {"reason": "CHAIN_BROKEN",
                             "index": len(receipts),
                             "receipt_ref": body.get("receipt_ref")}
                body["receipt_digest"] = claimed
                receipts.append(body)
                break
            body["receipt_digest"] = claimed
            receipts.append(body)
            previous = claimed
    return {"journal_ref": path, "receipts": receipts, "count": len(receipts),
            "chain_ok": broken_at is None, "broken_at": broken_at,
            "exists": True,
            "latest_digest": (receipts[-1]["receipt_digest"] if receipts else None)}


def acknowledge_evidence(store: Store, actor: Actor, evidence_file_id,
                         journal=None) -> dict:
    """Issue an acknowledgement receipt for a recorded evidence object."""
    row = store.q1("SELECT * FROM evidence_files WHERE id=?", (evidence_file_id,))
    if not row:
        raise ApiError(404, "NOT_FOUND", "Resource not found.",
                       next_actions=["CHECK_IDENTIFIER_OR_ACCESS"])
    if has_receipt(store, kind=EVIDENCE_ACKNOWLEDGED, subject_id=row["id"]):
        existing = store.q1(
            "SELECT * FROM recovery_receipt_mirror WHERE kind=? AND subject_id=?",
            (EVIDENCE_ACKNOWLEDGED, row["id"]))
        return dict(existing)
    return issue(store, actor, kind=EVIDENCE_ACKNOWLEDGED, subject_id=row["id"],
                 subject_digest=row["raw_digest"],
                 object_key=row["id"], object_digest=row["raw_digest"],
                 object_bytes=row["file_length"],
                 detail={"issuer": row["issuer"], "report_id": row["report_id"],
                         "media_type": row["media_type"]},
                 journal=journal)


def commit_stop(store: Store, actor: Actor, hold_id, journal=None) -> dict:
    """Issue a receipt that a protective stop was committed."""
    row = store.q1("SELECT * FROM holds WHERE id=?", (hold_id,))
    if not row:
        raise ApiError(404, "NOT_FOUND", "Resource not found.",
                       next_actions=["CHECK_IDENTIFIER_OR_ACCESS"])
    if row["status"] not in STOP_STATES:
        raise validation("Only a protective or confirmed stop is receipted.",
                         code="STOP_NOT_COMMITTED", hold_id=hold_id,
                         hold_status=row["status"])
    if has_receipt(store, kind=COMMITTED_STOP, subject_id=row["id"]):
        return dict(store.q1(
            "SELECT * FROM recovery_receipt_mirror WHERE kind=? AND subject_id=?",
            (COMMITTED_STOP, row["id"])))
    scope = {"scope_type": row["scope_type"], "scope_id": row["scope_id"],
             "kind": row["kind"], "status": row["status"],
             "project_id": row["project_id"], "batch_id": row["batch_id"],
             "created_at": row["created_at"]}
    return issue(store, actor, kind=COMMITTED_STOP, subject_id=row["id"],
                 subject_digest=sha256_hex(canonical_json(scope)),
                 detail=scope, journal=journal)


def commit_boundary(store: Store, actor: Actor, *, note="", journal=None) -> dict:
    """Receipt the committed audit head so a later head comparison has a basis."""
    head = _head(store)
    return issue(store, actor, kind=COMMIT_BOUNDARY,
                 subject_id=f"HEAD-{head:08d}", subject_digest=str(head),
                 detail={"head_seq": head, "note": note or ""}, journal=journal)


def backfill(store: Store, actor: Actor, *, journal=None, limit=None) -> dict:
    """Issue any missing receipts for evidence, stops and the current head."""
    auth.check_action(store, actor, "recovery_admin")
    evidence = store.q("SELECT id FROM evidence_files ORDER BY created_at, id")
    stops = store.q("SELECT id FROM holds WHERE status IN ('protective','confirmed') "
                    "ORDER BY created_at, id")
    issued = {"evidence": 0, "stops": 0, "boundary": 0}
    skipped = {"evidence": 0, "stops": 0}
    for row in evidence[:limit] if limit else evidence:
        if has_receipt(store, kind=EVIDENCE_ACKNOWLEDGED, subject_id=row["id"]):
            skipped["evidence"] += 1
            continue
        acknowledge_evidence(store, actor, row["id"], journal=journal)
        issued["evidence"] += 1
    for row in stops[:limit] if limit else stops:
        if has_receipt(store, kind=COMMITTED_STOP, subject_id=row["id"]):
            skipped["stops"] += 1
            continue
        commit_stop(store, actor, row["id"], journal=journal)
        issued["stops"] += 1
    commit_boundary(store, actor, note="RECOVERY_BACKFILL", journal=journal)
    issued["boundary"] = 1
    return {"issued": issued, "skipped": skipped,
            "journal_ref": journal_path(journal),
            "receipted_head_seq": _head(store)}
