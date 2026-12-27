"""PR-30 recovery: an isolated copy, compared with independent receipts.

The target is recovery within four hours and at most five minutes of primary
database loss after a regional failure, with independent receipts preserved for
acknowledged evidence, and current reliance blocked until the restored copy is
reconciled.  The acceptance test is concrete:

> Restore an isolated copy. Compare sequence heads and object inventory with
> independent receipts. A missing committed stop must prevent reopening.

So this module does three things and refuses to pretend about any of them:

* :func:`snapshot` states what a copy actually holds — the committed head, the
  evidence objects (key, digest, bytes) and the committed stops.
* :func:`reconcile` compares that against the **journal** receipts
  (``app/receipts.py``), never against the copy's own mirror, and computes the
  recovery time against the declared incident, the receipted head gap, the loss
  window, the missing/changed objects and the missing stops.
* :func:`reopen` is a separate act.  It is refused while the verdict is
  ``BLOCKED`` — in particular when a receipted stop is missing, whatever else
  reconciles — and only after it does :func:`reliance_gate` stop blocking
  sensitive actions (PRD 11: "Block current reliance until reconciled").

``python3 -m app.recovery drill`` performs the whole thing end to end against a
real SQLite copy, optionally simulating loss, so the refusal can be seen rather
than asserted.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

from . import auth, receipts
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import new_id, now_iso, parse_instant

RTO_HOURS = 4
MAX_LOSS_MINUTES = 5
MAX_LOSS_SECONDS = MAX_LOSS_MINUTES * 60


# ------------------------------------------------------------------ helpers --
def _head(store: Store) -> int:
    return int(store.q1("SELECT COALESCE(MAX(seq), 0) AS n FROM audit_events")["n"])


def snapshot(store: Store, actor: Actor | None = None) -> dict:
    """What this copy actually holds, for comparison after a restore."""
    if actor is not None:
        auth.check_action(store, actor, "search")
    evidence = [{"key": r["id"], "digest": r["raw_digest"],
                 "bytes": r["file_length"]}
                for r in store.q("SELECT id, raw_digest, file_length "
                                 "FROM evidence_files ORDER BY id")]
    stops = [r["id"] for r in store.q(
        "SELECT id FROM holds WHERE status IN ('protective','confirmed') ORDER BY id")]
    return {"head_seq": _head(store), "evidence": evidence, "stops": stops,
            "evidence_count": len(evidence), "stop_count": len(stops)}


def _seconds_between(start, end) -> float:
    return round((parse_instant(end, "completed_at")
                  - parse_instant(start, "started_at")).total_seconds(), 3)


def reconcile(store: Store, actor: Actor, *, restored_copy_ref, journal=None,
              incident_at=None, started_at=None, loss_basis="") -> dict:
    """Compare this (restored) copy with the independent receipts."""
    auth.check_action(store, actor, "recovery_admin")
    restored_copy_ref = str(restored_copy_ref or "").strip()
    if not restored_copy_ref:
        raise missing_basis("restored_copy_ref (which copy was restored)")
    journal_doc = receipts.read_journal(journal)
    started = started_at or now_iso()
    facts = snapshot(store)
    receipts_seen = journal_doc["count"]

    # Receipted head and the loss window it pins.
    receipted = [r for r in journal_doc["receipts"] if r.get("audit_seq") is not None]
    receipted_head = max((int(r["audit_seq"]) for r in receipted), default=0)
    restored_head = facts["head_seq"]
    head_gap = max(receipted_head - restored_head, 0)
    missing_commits = [r for r in receipted if int(r["audit_seq"]) > restored_head]
    lost_commits = len({int(r["audit_seq"]) for r in missing_commits})
    # The loss window is the span of *receipted commits missing from the copy*:
    # from the copy's own head commit to the newest receipted commit that the
    # copy does not have.  A quiet period with nothing lost is not loss.
    loss_seconds = 0.0
    if missing_commits:
        head_row = (store.q1("SELECT recorded_at FROM audit_events WHERE seq=?",
                             (restored_head,)) if restored_head else None)
        start = (head_row["recorded_at"] if head_row
                 else min(r["committed_at"] for r in receipted))
        end = max(r["committed_at"] for r in missing_commits)
        loss_seconds = max(_seconds_between(start, end), 0.0)

    # Object inventory: what the journal says was acknowledged, versus this copy.
    expected = {r["object_key"]: r.get("object_digest") or ""
                for r in journal_doc["receipts"]
                if r.get("kind") == receipts.EVIDENCE_ACKNOWLEDGED
                and r.get("object_key")}
    actual = {row["key"]: row["digest"] for row in facts["evidence"]}
    missing_objects = sorted(set(expected) - set(actual))
    unreceipted_objects = sorted(set(actual) - set(expected))
    digest_mismatches = sorted(
        key for key in set(expected) & set(actual)
        if (expected[key] or "") and expected[key] != actual[key])

    # Committed stops: receipted stops must be present, or reopening is refused.
    receipted_stops = {r["subject_id"] for r in journal_doc["receipts"]
                       if r.get("kind") == receipts.COMMITTED_STOP}
    missing_stops = sorted(receipted_stops - set(facts["stops"]))

    completed = now_iso()
    incident = incident_at or started
    recovery_seconds = _seconds_between(incident, completed)
    reasons: list[str] = []
    if not journal_doc["chain_ok"]:
        reasons.append("RECEIPT_CHAIN_BROKEN")
    if receipts_seen == 0:
        reasons.append("NO_INDEPENDENT_RECEIPTS")
    if missing_stops:
        reasons.append("COMMITTED_STOP_MISSING")
    if missing_objects:
        reasons.append("ACKNOWLEDGED_EVIDENCE_MISSING")
    if digest_mismatches:
        reasons.append("EVIDENCE_DIGEST_MISMATCH")
    if loss_seconds > MAX_LOSS_SECONDS:
        reasons.append("LOSS_WINDOW_EXCEEDED")
    if recovery_seconds > RTO_HOURS * 3600:
        reasons.append("RECOVERY_TIME_EXCEEDED")
    verdict = "RECONCILED" if not reasons else "BLOCKED"
    next_actions = [] if verdict == "RECONCILED" else ["RESTORE_MISSING_FACTS"]
    if verdict == "RECONCILED":
        next_actions = ["REOPEN_RELIANCE"]

    run_id = new_id("RCV")
    report = {
        "run_id": run_id,
        "restored_copy_ref": restored_copy_ref,
        "journal_ref": journal_doc["journal_ref"],
        "verdict": verdict,
        "verdict_label": {
            "RECONCILED": "the copy matches the independent receipts",
            "BLOCKED": "reliance stays blocked; the copy is not reconciled",
        }[verdict],
        "blocking_reasons": reasons,
        "next_actions": next_actions,
        "reopen_allowed": verdict == "RECONCILED",
        "reliance_blocked": True,
        "receipts": {
            "seen": receipts_seen,
            "chain_ok": journal_doc["chain_ok"],
            "broken_at": journal_doc["broken_at"],
            "latest_digest": journal_doc["latest_digest"],
            "receipted_head_seq": receipted_head,
        },
        "heads": {
            "restored_head_seq": restored_head,
            "receipted_head_seq": receipted_head,
            "head_gap": head_gap,
            "lost_commits": lost_commits,
        },
        "objects": {
            "receipted": len(expected),
            "restored": len(actual),
            "missing": missing_objects,
            "unreceipted": unreceipted_objects,
            "digest_mismatches": digest_mismatches,
        },
        "stops": {
            "receipted": len(receipted_stops),
            "restored": len(facts["stops"]),
            "missing": missing_stops,
        },
        "loss": {
            "basis": loss_basis or "missing_commit_span",
            "seconds": loss_seconds,
            "minutes": round(loss_seconds / 60.0, 3),
            "target_seconds": MAX_LOSS_SECONDS,
            "within_target": loss_seconds <= MAX_LOSS_SECONDS,
        },
        "recovery": {
            "incident_at": incident,
            "started_at": started,
            "completed_at": completed,
            "seconds": recovery_seconds,
            "hours": round(recovery_seconds / 3600.0, 3),
            "target_hours": RTO_HOURS,
            "within_target": recovery_seconds <= RTO_HOURS * 3600,
        },
        "targets": {"rto_hours": RTO_HOURS,
                    "max_loss_minutes": MAX_LOSS_MINUTES,
                    "missing_stop_blocks_reopening": True},
        "reopened_at": None,
    }
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO recovery_runs(id,restored_copy_ref,journal_ref,"
            "receipts_seen,receipted_head_seq,restored_head_seq,head_gap,"
            "lost_commits,loss_window_seconds,recovery_seconds,"
            "receipts_chain_ok,missing_stops_json,missing_objects_json,"
            "digest_mismatches_json,unreceipted_objects_json,verdict,"
            "reopen_allowed,blocking_reasons_json,report_json,incident_at,"
            "started_at,completed_at,opened_by_person,opened_by_org) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, restored_copy_ref, journal_doc["journal_ref"],
             receipts_seen, receipted_head, restored_head, head_gap,
             lost_commits, loss_seconds, recovery_seconds,
             1 if journal_doc["chain_ok"] else 0,
             json.dumps(missing_stops), json.dumps(missing_objects),
             json.dumps(digest_mismatches), json.dumps(unreceipted_objects),
             verdict, 1 if verdict == "RECONCILED" else 0,
             json.dumps(reasons), json.dumps(report, sort_keys=True), incident,
             started, completed, actor.person_id, actor.acting_org_id))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id,
            action=("RECOVERY_RECONCILED" if verdict == "RECONCILED"
                    else "RECOVERY_BLOCKED"),
            entity_type="recovery_run", entity_id=run_id,
            payload={"restored_copy_ref": restored_copy_ref,
                     "verdict": verdict,
                     "blocking_reasons": reasons,
                     "restored_head_seq": restored_head,
                     "receipted_head_seq": receipted_head,
                     "lost_commits": lost_commits,
                     "loss_seconds": loss_seconds,
                     "missing_stops": missing_stops,
                     "missing_objects": len(missing_objects),
                     "recovery_seconds": recovery_seconds})
    return report


def _run_or_404(store: Store, run_id) -> dict:
    row = store.q1("SELECT * FROM recovery_runs WHERE id=?", (run_id,))
    if not row:
        raise ApiError(404, "NOT_FOUND", "Resource not found.",
                       next_actions=["CHECK_IDENTIFIER_OR_ACCESS"])
    return dict(row)


def _public_run(run: dict) -> dict:
    report = json.loads(run["report_json"] or "{}")
    report["reopened_at"] = run["reopened_at"]
    report["reopened_by_person"] = run["reopened_by_person"]
    report["reopen_note"] = run["reopen_note"]
    report["reliance_blocked"] = _blocked(run)
    return report


def _blocked(run: dict | None) -> bool:
    if not run:
        return False
    return run["reopened_at"] is None


def get_run(store: Store, actor: Actor, run_id) -> dict:
    auth.check_action(store, actor, "search")
    return _public_run(_run_or_404(store, run_id))


def list_runs(store: Store, actor: Actor) -> list:
    auth.check_action(store, actor, "search")
    return [{"run_id": r["id"], "restored_copy_ref": r["restored_copy_ref"],
             "verdict": r["verdict"],
             "reopen_allowed": bool(r["reopen_allowed"]),
             "reopened_at": r["reopened_at"],
             "blocking_reasons": json.loads(r["blocking_reasons_json"] or "[]"),
             "started_at": r["started_at"], "completed_at": r["completed_at"]}
            for r in store.q("SELECT * FROM recovery_runs "
                             "ORDER BY started_at DESC, id DESC")]


def reopen(store: Store, actor: Actor, run_id, *, note="") -> dict:
    """Resume reliance on the restored copy.  Refused unless reconciled."""
    auth.check_action(store, actor, "recovery_admin")
    run = _run_or_404(store, run_id)
    reasons = json.loads(run["blocking_reasons_json"] or "[]")
    if run["verdict"] != "RECONCILED" or not run["reopen_allowed"]:
        missing_stops = json.loads(run["missing_stops_json"] or "[]")
        raise ApiError(
            409, "RECOVERY_NOT_RECONCILED",
            "The restored copy has not been reconciled with the independent "
            "receipts, so reliance cannot resume.",
            next_actions=["COMPLETE_RECOVERY_RECONCILIATION"],
            blocking_reasons=reasons, missing_stops=missing_stops,
            run_id=run_id)
    if run["reopened_at"]:
        raise validation("Reliance on this copy was already reopened.",
                         code="ALREADY_REOPENED", run_id=run_id,
                         reopened_at=run["reopened_at"])
    note = str(note or "").strip()
    now = now_iso()
    with store.tx() as conn:
        conn.execute("UPDATE recovery_runs SET reopened_at=?, "
                     "reopened_by_person=?, reopen_note=? WHERE id=?",
                     (now, actor.person_id, note, run_id))
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=None, actor_person_id=actor.person_id,
                           action="RECOVERY_REOPENED", entity_type="recovery_run",
                           entity_id=run_id,
                           payload={"restored_copy_ref": run["restored_copy_ref"],
                                    "note": note,
                                    "reconciled_at": run["completed_at"]})
    return _public_run(_run_or_404(store, run_id))


def latest_run(store: Store):
    row = store.q1("SELECT * FROM recovery_runs ORDER BY started_at DESC, id DESC "
                   "LIMIT 1")
    return dict(row) if row else None


def reliance_gate(store: Store) -> tuple[bool, list]:
    """Whether sensitive actions are blocked on this copy, and why."""
    run = latest_run(store)
    if not run or run["reopened_at"]:
        return False, []
    reasons = json.loads(run["blocking_reasons_json"] or "[]")
    if run["verdict"] != "RECONCILED":
        return True, reasons or ["RECOVERY_NOT_RECONCILED"]
    return True, ["RECOVERY_NOT_REOPENED"]


def status(store: Store, actor: Actor) -> dict:
    """The reliance gate and the recovery targets, as the operator sees them."""
    auth.check_action(store, actor, "search")
    run = latest_run(store)
    blocked, reasons = reliance_gate(store)
    latest = _public_run(run) if run else None
    if latest:
        latest = {key: latest.get(key) for key in
                  ("run_id", "verdict", "blocking_reasons", "reopen_allowed",
                   "reliance_blocked", "heads", "objects", "stops", "loss",
                   "recovery", "reopened_at")}
        latest["completed_at"] = (latest.get("recovery") or {}).get("completed_at")
    return {
        "targets": {"rto_hours": RTO_HOURS,
                    "max_loss_minutes": MAX_LOSS_MINUTES,
                    "missing_stop_blocks_reopening": True},
        "reliance_blocked": blocked,
        "blocking_reasons": reasons,
        "next_actions": (["COMPLETE_RECOVERY_RECONCILIATION"] if blocked
                         else ["NONE"]),
        "latest_run": latest,
        "independent_receipts": {
            "journal_ref": receipts.journal_path(),
            "issuable_kinds": sorted(receipts.KINDS),
        },
    }


# -------------------------------------------------------------------- drill --
def _restore_copy(store: Store, isolate_path: str) -> Store:
    if os.path.exists(isolate_path):
        os.unlink(isolate_path)
    directory = os.path.dirname(isolate_path) or "."
    os.makedirs(directory, exist_ok=True)
    target = sqlite3.connect(isolate_path)
    try:
        store.conn.backup(target)
    finally:
        target.close()
    return Store(isolate_path)


def _simulate_loss(copy: Store, *, drop_evidence=0, drop_stops=0,
                   truncate_commits=0) -> dict:
    """Make the copy look like a restore from before the last few commits."""
    applied = {}
    if drop_evidence:
        rows = copy.q("SELECT id FROM evidence_files ORDER BY created_at DESC, id "
                      "DESC LIMIT ?", (int(drop_evidence),))
        with copy.tx() as conn:
            for row in rows:
                conn.execute("DELETE FROM evidence_attestations WHERE evidence_id=?",
                             (row["id"],))
                conn.execute("DELETE FROM evidence_files WHERE id=?", (row["id"],))
        applied["dropped_evidence"] = [r["id"] for r in rows]
    if drop_stops:
        rows = copy.q("SELECT id FROM holds WHERE status IN ('protective','confirmed') "
                      "ORDER BY created_at DESC, id DESC LIMIT ?", (int(drop_stops),))
        with copy.tx() as conn:
            for row in rows:
                conn.execute("DELETE FROM hold_field_confirmations WHERE hold_id=?",
                             (row["id"],))
                conn.execute("UPDATE escalation_notices SET hold_id=NULL "
                             "WHERE hold_id=?", (row["id"],))
                conn.execute("DELETE FROM holds WHERE id=?", (row["id"],))
        applied["dropped_stops"] = [r["id"] for r in rows]
    if truncate_commits:
        head = _head(copy)
        floor = max(head - int(truncate_commits), 0)
        with copy.tx() as conn:
            conn.execute("DELETE FROM audit_events WHERE seq > ?", (floor,))
        applied["truncated_to_seq"] = floor
    return applied


def drill(store: Store, actor: Actor, *, journal=None, isolate_path,
          incident_at=None, drop_evidence=0, drop_stops=0,
          truncate_commits=0, restored_copy_ref=None) -> dict:
    """Receipt the source, restore an isolated copy, reconcile it, stop there."""
    auth.check_action(store, actor, "recovery_admin")
    receipts.backfill(store, actor, journal=journal)
    copy = _restore_copy(store, isolate_path)
    applied = _simulate_loss(copy, drop_evidence=drop_evidence,
                             drop_stops=drop_stops,
                             truncate_commits=truncate_commits)
    report = reconcile(
        copy, actor, restored_copy_ref=restored_copy_ref or os.path.abspath(isolate_path),
        journal=journal, incident_at=incident_at,
        loss_basis=("simulated: " + json.dumps(applied) if applied
                    else "receipted_commit_window"))
    report["drill"] = {"isolate_path": os.path.abspath(isolate_path),
                       "source_head_seq": _head(store),
                       "simulated_loss": applied}
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.recovery",
        description="Restore an isolated copy and reconcile it with the "
                    "independent receipts (PR-30).")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("drill")
    run.add_argument("--db", default="data/batch_passport.db")
    run.add_argument("--journal", default=None)
    run.add_argument("--isolate", default="data/recovery/isolated-copy.db")
    run.add_argument("--incident-at", default=None,
                     help="ISO instant of the simulated regional failure")
    run.add_argument("--drop-evidence", type=int, default=0)
    run.add_argument("--drop-stops", type=int, default=0)
    run.add_argument("--truncate-commits", type=int, default=0)
    run.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    from .loadtest import actor_for                    # local import: CLI only
    from .seed import FARAH, seed_demo

    if args.db != ":memory:":
        os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    store = Store(args.db)
    if not store.q1("SELECT COUNT(*) AS n FROM persons")["n"]:
        seed_demo(store)
    actor = actor_for(store, FARAH)
    try:
        report = drill(store, actor, journal=args.journal,
                       isolate_path=args.isolate,
                       incident_at=args.incident_at,
                       drop_evidence=args.drop_evidence,
                       drop_stops=args.drop_stops,
                       truncate_commits=args.truncate_commits)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2), file=sys.stderr)
        return 2
    if args.json_out:
        os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
            handle.write("\n")
    print(json.dumps(report, sort_keys=True))
    print(f"\nverdict: {report['verdict']} — {report['verdict_label']}",
          file=sys.stderr)
    if report["blocking_reasons"]:
        print("blocking: " + ", ".join(report["blocking_reasons"]),
              file=sys.stderr)
    print(f"heads: restored {report['heads']['restored_head_seq']} vs receipted "
          f"{report['heads']['receipted_head_seq']} "
          f"(lost commits {report['heads']['lost_commits']})", file=sys.stderr)
    print(f"objects: {report['objects']['restored']} restored, "
          f"{len(report['objects']['missing'])} missing; stops: "
          f"{report['stops']['restored']} restored, "
          f"{len(report['stops']['missing'])} missing", file=sys.stderr)
    return 0 if report["verdict"] == "RECONCILED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
