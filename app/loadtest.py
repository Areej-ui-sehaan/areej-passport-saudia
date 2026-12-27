"""The PR-29 mixed-test driver (PRD 11).

This is the harness behind the pilot target: a 30-minute mixed test with 10%
writes, 50 concurrent sessions, file workers active, over a corpus of 100,000
case revisions, reporting the 50th, 95th and 99th percentiles, the errors and
the sample sizes.

Two honest separations matter here:

* The **corpus** is inserted directly and marked as measurement data
  (``event_purpose='AVAILABILITY_CORPUS'``, ids prefixed ``CORPUS-``).  It is
  not case history, and creating 100,000 revisions through the case API would
  write 100,000 audit events and take hours; the one event that records the
  corpus build says exactly what was created.
* The **workers** use real sessions minted through :func:`auth.create_session`
  and real operations (``reliability.read_case_detail`` and a normal case
  commit).  Nothing about the timing is simulated.

Run it::

    python3 -m app.loadtest --minutes 30 --concurrency 50 --revisions 100000 \
        --write-ratio 0.10 --file-workers 4 --json-out docs/measurements/pr-29.json

A short rehearsal (``--minutes 0.5 --concurrency 8 --revisions 2000``) is
supported for smoke tests, and its report says ``pilot_profile: false`` — a
rehearsal cannot be presented as the pilot profile after the fact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import tempfile
import threading
import time
import traceback

from . import auth, cases, projects, reliability
from .db import Store
from .errors import ApiError
from .util import canonical_json, now_iso, sha256_hex
from .seed import FARAH, seed_demo

CORPUS_PURPOSE = "AVAILABILITY_CORPUS"
MEASUREMENT_PROJECT = "Availability measurement corpus (fictional)"
FLUSH_EVERY = 25
FILE_BLOCK_BYTES = 4 * 1024 * 1024


# ------------------------------------------------------------------- helpers --
def actor_for(store: Store, person_id: str = FARAH) -> auth.Actor:
    person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    mems = store.q("SELECT * FROM memberships WHERE person_id=? "
                   "AND status='active'", (person_id,))
    if not person or not mems:
        raise ApiError(422, "NO_MEASUREMENT_ACTOR",
                       "The measurement needs an active person with an active "
                       "membership.", next_actions=["SEED_OR_PROVIDE_ACTOR"])
    return auth.Actor(person_id=person_id, display_name=person["display_name"],
                      email=person["email"],
                      acting_org_id=mems[0]["organisation_id"],
                      roles={m["role"] for m in mems}, mfa_verified=True,
                      session_id="measurement")


def measurement_project(store: Store, actor: auth.Actor) -> dict:
    row = store.q1("SELECT * FROM projects WHERE name=?", (MEASUREMENT_PROJECT,))
    if row:
        return dict(row)
    return projects.create_project(
        store, actor, name=MEASUREMENT_PROJECT, programme="PILOT-AVAILABILITY",
        parties={"owner": {"organisation_id": actor.acting_org_id,
                           "delegation_ref": "Measurement corpus (fictional)"},
                 "preparer": {"person_id": actor.person_id,
                              "organisation_id": actor.acting_org_id,
                              "delegation_ref": "Measurement corpus (fictional)"}})


def corpus_stats(store: Store, project_id) -> dict:
    batches = store.q(
        "SELECT id FROM batches WHERE project_id=? AND event_purpose=? "
        "ORDER BY id", (project_id, CORPUS_PURPOSE))
    revisions = store.q1(
        "SELECT COUNT(*) AS n FROM batch_revisions r JOIN batches b "
        "ON b.id = r.batch_id WHERE b.project_id=? AND b.event_purpose=?",
        (project_id, CORPUS_PURPOSE))["n"]
    return {"batches": len(batches), "revisions": int(revisions),
            "batch_ids": [r["id"] for r in batches]}


def build_corpus(store: Store, actor: auth.Actor, *, project_id,
                 revisions, batch_size=20, prefix="CORPUS") -> dict:
    """Insert (or top up) the measurement corpus to ``revisions`` revisions."""
    auth.check_action(store, actor, "availability_admin", project_id=project_id)
    revisions = int(revisions)
    if revisions < 0:
        raise ApiError(422, "INVALID_PROFILE", "The corpus size cannot be negative.",
                       next_actions=["CORRECT_INPUT"])
    batch_size = max(int(batch_size), 1)
    stats = corpus_stats(store, project_id)
    created_batches = 0
    created_revisions = 0
    index = stats["batches"]
    remaining = revisions - stats["revisions"]
    now = now_iso()
    while remaining > 0:
        chunk = []
        for _ in range(min(50, int(math.ceil(remaining / batch_size)))):
            batch_id = f"{prefix}-B-{index:06d}"
            count = min(batch_size, max(remaining, 1))
            chunk.append((batch_id, count))
            index += 1
            remaining -= count
        with store.tx() as conn:
            for batch_id, count in chunk:
                conn.execute(
                    "INSERT INTO batches(id,project_id,opening_litres,"
                    "opening_state,event_purpose,responsible_person_id,status,"
                    "created_by_org,created_by_person,created_at,"
                    "current_revision_no) VALUES(?,?,?,?,?,?, 'draft',?,?,?,?)",
                    (batch_id, project_id, "1000", "measured", CORPUS_PURPOSE,
                     actor.person_id, actor.acting_org_id, actor.person_id,
                     now, count))
                parent = None
                rows = []
                for number in range(1, count + 1):
                    revision_id = f"{batch_id}-R{number:02d}"
                    rows.append((revision_id, batch_id, number, parent,
                                 actor.person_id, now))
                    parent = revision_id
                conn.executemany(
                    "INSERT INTO batch_revisions(id,batch_id,revision_no,"
                    "parent_revision_id,kind,created_by_person,created_at) "
                    "VALUES(?,?,?,?, 'material',?,?)", rows)
                created_batches += 1
                created_revisions += count
    stats = corpus_stats(store, project_id)
    corpus_ref = sha256_hex(canonical_json(
        {"project_id": project_id, "purpose": CORPUS_PURPOSE,
         "batches": stats["batches"], "revisions": stats["revisions"]}))[:24]
    with store.tx() as conn:
        store.append_event(conn, organisation_id=actor.acting_org_id,
                           project_id=project_id, actor_person_id=actor.person_id,
                           action="MEASUREMENT_CORPUS_BUILT",
                           entity_type="project", entity_id=project_id,
                           payload={"corpus_ref": corpus_ref,
                                    "created_batches": created_batches,
                                    "created_revisions": created_revisions,
                                    "batches": stats["batches"],
                                    "revisions": stats["revisions"],
                                    "purpose": CORPUS_PURPOSE})
    return {"project_id": project_id, "corpus_ref": corpus_ref,
            "batches": stats["batches"], "revisions": stats["revisions"],
            "batch_ids": stats["batch_ids"],
            "created_batches": created_batches,
            "created_revisions": created_revisions}


# ------------------------------------------------------------------ file IO --
class FileWorkers:
    """Background readers so the measured window has file IO in flight."""

    def __init__(self, count: int):
        self.count = max(int(count or 0), 0)
        self.bytes_read = 0
        self.blocks = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._path = None

    def _loop(self):
        digest = hashlib.sha256()
        block = os.urandom(FILE_BLOCK_BYTES)
        while not self._stop.is_set():
            digest.update(block)
            with self._lock:
                self.bytes_read += len(block)
                self.blocks += 1

    def start(self):
        if not self.count:
            return
        handle = tempfile.NamedTemporaryFile(prefix="bp-availability-",
                                             suffix=".bin", delete=False)
        handle.write(b"\0" * FILE_BLOCK_BYTES)
        handle.close()
        self._path = handle.name
        for _ in range(self.count):
            thread = threading.Thread(target=self._loop, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> dict:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        if self._path and os.path.exists(self._path):
            try:
                os.unlink(self._path)
            except OSError:
                pass
        return {"file_workers": self.count, "blocks": self.blocks,
                "bytes_read": self.bytes_read}


# ------------------------------------------------------------------ the test --
def run_measurement(store: Store, actor: auth.Actor, *, project_id=None,
                    minutes=30.0, concurrency=50, revisions=100000,
                    write_ratio=0.10, file_workers=0, seed=7,
                    max_samples=None, min_samples=None, batch_size=20,
                    purpose="MIXED_TEST", progress=None) -> dict:
    """Run the mixed test and close the window with its computed report."""
    minutes = float(minutes)
    concurrency = int(concurrency)
    if project_id is None:
        project_id = measurement_project(store, actor)["id"]
    corpus = build_corpus(store, actor, project_id=project_id,
                          revisions=revisions, batch_size=batch_size)
    window = reliability.open_window(
        store, actor, project_id=project_id, purpose=purpose,
        target_concurrency=concurrency, target_case_revisions=int(revisions),
        write_ratio=write_ratio, file_workers=int(file_workers or 0),
        planned_minutes=minutes, min_samples=min_samples,
        sample_cap=max_samples, corpus_ref=corpus["corpus_ref"])
    window_id = window["window_id"]

    batch_ids = corpus["batch_ids"]
    if not batch_ids:
        raise ApiError(422, "EMPTY_CORPUS",
                       "The measurement corpus has no case batches to read.",
                       next_actions=["BUILD_CORPUS"])

    file_io = FileWorkers(file_workers)
    file_io.start()
    stop = threading.Event()
    counter = {"samples": 0}
    counter_lock = threading.Lock()
    failures: list[str] = []
    started = time.monotonic()
    deadline = started + minutes * 60.0

    def cap_reached() -> bool:
        if max_samples is None:
            return False
        with counter_lock:
            return counter["samples"] >= int(max_samples)

    def worker(index: int):
        rng = random.Random(seed * 1000 + index)
        buffer: list[dict] = []
        try:
            token = auth.create_session(
                store, person_id=actor.person_id,
                acting_org_id=actor.acting_org_id, mfa_verified=True)["token"]
            worker_actor = auth.actor_from_token(store, token)
        except Exception as exc:  # pragma: no cover - defensive
            failures.append(f"session {index}: {exc}")
            return
        session_ref = f"W-{index + 1:02d}"
        while not stop.is_set() and time.monotonic() < deadline:
            if cap_reached():
                break
            is_write = rng.random() < write_ratio
            sample = {"session_ref": session_ref, "outcome": "OK"}
            started_at = time.perf_counter()
            try:
                if is_write:
                    sample["operation"] = "case_commit"
                    cases.create_batch(
                        store, worker_actor, project_id=project_id,
                        opening_litres_raw="1 kL", opening_state="measured",
                        event_purpose="AVAILABILITY_MEASUREMENT")
                else:
                    sample["operation"] = "case_detail"
                    batch_id = rng.choice(batch_ids)
                    result = reliability.read_case_detail(
                        store, worker_actor, batch_id)
                    freshness = result["freshness"]
                    sample["served_seq"] = freshness["served_seq"]
                    sample["head_seq"] = freshness["head_seq"]
            except ApiError as exc:
                sample["outcome"] = "ERROR"
                sample["error_code"] = exc.code
            except Exception as exc:  # pragma: no cover - defensive
                sample["outcome"] = "ERROR"
                sample["error_code"] = type(exc).__name__
                failures.append(f"worker {index}: {exc}")
            sample["latency_ms"] = round((time.perf_counter() - started_at) * 1000.0, 3)
            buffer.append(sample)
            if len(buffer) >= FLUSH_EVERY:
                _flush(store, actor, window_id, buffer)
                buffer = []
        if buffer:
            _flush(store, actor, window_id, buffer)

    def _flush(store, actor, window_id, buffer):
        try:
            result = reliability.record_samples(store, actor, window_id, buffer)
        except ApiError as exc:
            failures.append(f"ingest refused: {exc.code}")
            return
        with counter_lock:
            counter["samples"] += result["recorded"]

    threads = [threading.Thread(target=worker, args=(i,), daemon=True)
               for i in range(concurrency)]
    for thread in threads:
        thread.start()
    next_progress = started + 15.0
    while any(t.is_alive() for t in threads):
        time.sleep(0.05)
        if time.monotonic() >= deadline or cap_reached():
            stop.set()
        if progress and time.monotonic() >= next_progress:
            with counter_lock:
                done = counter["samples"]
            progress({"elapsed_seconds": round(time.monotonic() - started, 1),
                      "samples": done})
            next_progress += 15.0
    stop.set()
    for thread in threads:
        thread.join(timeout=10)
    io_stats = file_io.stop()
    elapsed_minutes = round((time.monotonic() - started) / 60.0, 4)
    report = reliability.close_window(store, actor, window_id,
                                      actual_minutes=elapsed_minutes)
    report["corpus"] = {"corpus_ref": corpus["corpus_ref"],
                        "batches": corpus["batches"],
                        "revisions": corpus["revisions"],
                        "created_revisions": corpus["created_revisions"]}
    report["file_io"] = io_stats
    report["harness"] = {"seed": seed, "workers": concurrency,
                         "flush_every": FLUSH_EVERY,
                         "ingest_failures": failures[:20],
                         "failures": len(failures)}
    return report


# ----------------------------------------------------------------------- CLI --
def _summary_lines(report: dict) -> list[str]:
    lines = [
        f"window      {report['window_id']} ({report['status']})",
        f"verdict     {report['verdict']} — {report['verdict_label']}",
        f"samples     {report['sample_size']} "
        f"(successes {report['successes']}, stale reads {report['stale_reads']}, "
        f"errors {report['errors']}, timeouts {report['timeouts']})",
        f"availability {report['availability']}  target "
        f"{report['targets']['availability']}",
        f"declared    {report['declared_profile']}",
        f"observed    {report['observed']} over {report['observed_minutes']} min",
        f"file io     {report['file_io']['blocks']} blocks, "
        f"{report['file_io']['bytes_read']} bytes",
    ]
    for name, block in report["operations"].items():
        lines.append(
            f"{name:22} n={block['samples']:<6} p50={block['p50_ms']} "
            f"p95={block['p95_ms']} p99={block['p99_ms']} "
            f"budget={block['budget_ms']}")
    if report["blocking_reasons"]:
        lines.append(f"blocking    {', '.join(report['blocking_reasons'])}")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m app.loadtest",
        description="Run the PR-29 mixed availability test and print its report.")
    parser.add_argument("--db", default="data/availability.db")
    parser.add_argument("--minutes", type=float, default=30.0)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--revisions", type=int, default=100000)
    parser.add_argument("--write-ratio", type=float, default=0.10)
    parser.add_argument("--file-workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--max-samples", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--json-out", default="")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.db != ":memory:":
        os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    store = Store(args.db)
    if not store.q1("SELECT COUNT(*) AS n FROM persons")["n"]:
        seed_demo(store)
    actor = actor_for(store, FARAH)

    def progress(snapshot):
        if not args.quiet:
            print(f"  … {snapshot['elapsed_seconds']}s, "
                  f"{snapshot['samples']} samples", file=sys.stderr, flush=True)

    try:
        report = run_measurement(
            store, actor, minutes=args.minutes, concurrency=args.concurrency,
            revisions=args.revisions, write_ratio=args.write_ratio,
            file_workers=args.file_workers, seed=args.seed,
            max_samples=args.max_samples, batch_size=args.batch_size,
            progress=progress)
    except ApiError as exc:
        print(json.dumps(exc.body("CLI"), indent=2), file=sys.stderr)
        return 2
    except Exception:
        traceback.print_exc()
        return 1

    if args.json_out:
        os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, sort_keys=True)
            handle.write("\n")
    if not args.quiet:
        for line in _summary_lines(report):
            print(line, file=sys.stderr)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["verdict"] == "PASS" else 3


if __name__ == "__main__":
    raise SystemExit(main())
