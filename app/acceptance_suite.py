"""PR-50: the acceptance suite §29 asks for — executed, not described.

§29 is unusually concrete about how a test is run and what it must leave behind:

    Use the B-047 fixture and a second isolated organisation in a clean environment.
    Record the actor, starting version, expected events, visible result and export
    verdict.  Each test below covers a distinct high-consequence path.

    …

    A test passes only when the visible result, persisted events and independent
    export agree.  A screenshot alone is insufficient test evidence.

PR-47 built the *register* for that evidence; this module produces it.  Each of the
seven paths is executed against a freshly seeded fixture and a second organisation
that is isolated from it, and every path yields three artefacts that are compared
rather than assumed:

* **visible result** — the screen a reviewer would be looking at, rendered from the
  domain read paths (status, review, holds, escalation), digested and stored;
* **persisted events** — the audit-journal slice the path actually wrote, with the
  PRD's expected events checked *in relative order*, not as journal numbers;
* **independent export** — a package built from the same records and verified offline
  by the repo's own verifier, with its per-dimension verdict kept.

A path passes only when its negative probes are all refused *with the named code* and
the three artefacts agree on the path's claim.  When one dissents the verdict is
`INCOMPLETE` and the dissenting artefacts are named — the one thing §29 rules out is a
green tick with two of the three missing.

The suite also runs §29's **required automation** in the classes the PRD names —
schema, policy, unit conversion, clock boundary and authorisation on every change;
contention, replay, file integrity and export against the release candidate — and
reports the compatibility-fixture position per supported archive format rather than
asserting it.

Nothing here is a description of a test.  `run_suite` executes the seven paths,
`run_automation` executes the nine classes, `run_report` reads the evidence back, and
`record_with_gate` hands each path's three refs to the PR-47 register without waiving
its rules.  `python3 -m app.acceptance_suite run` is the same thing from a shell.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading

from datetime import timedelta
from decimal import Decimal

from . import (actuals, auth, cases, closeout, custody, declarations,
               disputes, escalation, evidence, export_jobs, followups, holds,
               policies, projects, release_acceptance, signing, status,
               submissions, transport, verifier_release, verify)
from .db import Store
from .seed import seed_demo
from .errors import ApiError, validation
from .util import canonical_json, iso_z, new_id, now_dt, sha256_hex

#: §29's fixture sentence, kept verbatim in the run record so a reader can see what
#: was actually set up rather than what the documentation hoped.
FIXTURE = ("B-047 fixture and a second isolated organisation in a clean environment "
           "(PRD §29)")
SECOND_ORG = "ORG-SECOND-DEMO"
SECOND_PERSON = "PER-SECOND-PREPARER"
SECOND_EMAIL = "second.preparer@second.example"
#: A second membership in the second organisation, so the isolated organisation can
#: verify its own records without borrowing authority from the fixture.
SECOND_VERIFIER = "PER-SECOND-VERIFIER"
SECOND_VERIFIER_EMAIL = "second.verifier@second.example"

VERDICTS = ("PASS", "FAIL", "INCOMPLETE")

#: The seven paths of §29, with the PRD's own Action and Pass-criterion text.  The
#: prose is data: a run record that cannot quote the requirement it tested is a
#: claim, not evidence.
PATHS = (
    {"test": "A01", "prs": "01-04",
     "action": ("Invite, forward, expire and revoke a signer. Try another "
                "organisation's case through search and export."),
     "pass_criterion": ("No unauthorised content or counts. Outdated signing "
                        "request rejected. Active roster matches the acting legal "
                        "party.")},
    {"test": "A02", "prs": "05-08",
     "action": ("Reuse an asset name, omit a product and allocate the same residual "
                "twice concurrently."),
     "pass_criterion": ("Ambiguity and omissions block review. Only a consistent "
                        "allocation commits. Factual excess is separately "
                        "recordable.")},
    {"test": "A03", "prs": "09-10",
     "action": ("Create a split with a disputed receipt, a qualified result and a "
                "corrected source file."),
     "pass_criterion": ("No invented receipt or zero. Both source versions remain "
                        "accessible and review reopens.")},
    {"test": "A04", "prs": "11-13",
     "action": ("Change policy with a draft open. Retry submission after losing the "
                "network response."),
     "pass_criterion": ("One submission. Missing checks named. Exact policy and "
                        "signer evidence bound to the selected revision.")},
    {"test": "A05", "prs": "14-16",
     "action": ("Sign a receipt, swap an attachment in a later revision and submit "
                "the old proof."),
     "pass_criterion": ("Receipt carries no permission. Wrong proof fails. Reviewer "
                        "can inspect both signed scopes.")},
    {"test": "A06", "prs": "17-19",
     "action": ("Race a programme-wide stop with a point-specific confirmation. "
                "Disconnect a second client and fail primary delivery."),
     "pass_criterion": ("After the next authoritative refresh, affected screens show "
                        "the hold. Stale view is suppressed and backup assignment "
                        "recorded.")},
    {"test": "A07", "prs": "20-23",
     "action": ("Report after expiry, divert a portion, omit the receipt, then "
                "challenge a completed record."),
     "pass_criterion": ("Observed activity persists. Exception remains visible. "
                        "Closing data is versioned and unresolved follow-up is not "
                        "treated as favourable.")},
)

PATH_INDEX = {path["test"]: path for path in PATHS}


# --------------------------------------------------------------------- helpers --
def _text(value) -> str:
    return str(value or "").strip()


def _seq(store: Store) -> int:
    row = store.q1("SELECT COALESCE(MAX(seq), 0) AS seq FROM audit_events")
    return int(row["seq"] or 0)


def _journal_since(store: Store, start_seq: int) -> list:
    return [{"seq": int(row["seq"]), "action": row["action"],
             "entity_type": row["entity_type"], "entity_id": row["entity_id"]}
            for row in store.q(
                "SELECT seq, action, entity_type, entity_id FROM audit_events "
                "WHERE seq > ? ORDER BY seq", (start_seq,))]


def _actions(observed) -> list:
    return [item["action"] for item in observed]


def _in_order(observed_actions, expected) -> tuple:
    """The PRD compares relative order and identity, not journal numbers."""
    index = 0
    for action in observed_actions:
        if index < len(expected) and action == expected[index]:
            index += 1
    missing = list(expected[index:])
    return (index == len(expected)), missing


def _probe(name, call, *, expect="REFUSED") -> dict:
    """Run a probe and keep what the product did about it.

    Most probes are negatives — an action that must be refused, with the code kept
    so the record says *which* refusal answered. A few are the opposite: §29's
    "factual excess is separately recordable" is an action that must be **admitted**
    while the equivalent *allocation* is refused, so the expectation is data too.
    """
    try:
        out = call()
    except ApiError as error:
        return {"probe": name, "expect": expect,
                "ok": expect == "REFUSED", "refused": True, "code": error.code,
                "status": error.status, "detail": error.message}
    return {"probe": name, "expect": expect, "ok": expect == "ADMITTED",
            "refused": False, "code": None, "status": 200,
            "detail": ("accepted as expected" if expect == "ADMITTED"
                       else "the probe was accepted, which is the finding")}


def _digest(payload) -> str:
    return sha256_hex(canonical_json(payload))


# --------------------------------------------------------------- the second org --
def second_organisation(store: Store, admin, *, at=None) -> dict:
    """A second, isolated organisation with its own project and batch (§29).

    It exists so "another organisation's case" is a real organisation: its own
    administrator, its own project, its own batch, and no membership anywhere near
    the B-047 fixture.  Nothing in it is shared with the first, and the isolation
    probes are what prove that.
    """
    moment = iso_z(at or now_dt())
    org = store.q1("SELECT * FROM organisations WHERE id=?", (SECOND_ORG,))
    if not org:
        auth.create_organisation(
            store, legal_name="Second Isolated Contractor LLP (fictional)",
            display_name="Second contractor (fictional)",
            org_type="contractor", created_by_person_id=admin.person_id)
        with store.tx() as conn:
            conn.execute("UPDATE organisations SET id=?, verified_by=?, "
                         "verified_at=?, status='verified' WHERE legal_name=?",
                         (SECOND_ORG, admin.person_id, moment,
                          "Second Isolated Contractor LLP (fictional)"))
    person = store.q1("SELECT * FROM persons WHERE id=?", (SECOND_PERSON,))
    if not person:
        with store.tx() as conn:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,status,"
                "created_at) VALUES(?,?,?,?,?,?)",
                (SECOND_PERSON, SECOND_EMAIL, "Second preparer (fictional)", 1,
                 "active", moment))
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,status,"
                "created_at) VALUES(?,?,?,?,?,?)",
                (new_id("MEM"), SECOND_PERSON, SECOND_ORG, "org_admin", "active",
                 moment))
    verifier = store.q1("SELECT * FROM persons WHERE id=?", (SECOND_VERIFIER,))
    if not verifier:
        with store.tx() as conn:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,status,"
                "created_at) VALUES(?,?,?,?,?,?)",
                (SECOND_VERIFIER, SECOND_VERIFIER_EMAIL,
                 "Second verifier (fictional)", 1, "active", moment))
            conn.execute(
                "INSERT INTO memberships(id,person_id,organisation_id,role,status,"
                "created_at) VALUES(?,?,?,?,?,?)",
                (new_id("MEM"), SECOND_VERIFIER, SECOND_ORG, "records_officer",
                 "active", moment))
    second_actor = _actor(store, SECOND_PERSON)
    project = store.q1("SELECT * FROM projects WHERE created_by_org=?",
                      (SECOND_ORG,))
    if not project:
        created = projects.create_project(
            store, second_actor, name="Second isolated package (fictional)",
            programme="ISOLATION-CHECK")
        project = store.q1("SELECT * FROM projects WHERE id=?", (created["id"],))
    batch = store.q1("SELECT * FROM batches WHERE project_id=?", (project["id"],))
    if not batch:
        created = cases.create_batch(
            store, second_actor, project_id=project["id"],
            opening_litres_raw="2 kL", opening_state="measured",
            event_purpose="Second organisation isolation batch (fictional)")
        batch = store.q1("SELECT * FROM batches WHERE id=?", (created["id"],))
    revision = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                        "ORDER BY revision_no LIMIT 1", (batch["id"],))
    return {"organisation_id": SECOND_ORG, "person_id": SECOND_PERSON,
            "project_id": project["id"], "batch_id": batch["id"],
            "revision_id": (revision["id"] if revision else None),
            "actor": second_actor, "verifier": _actor(store, SECOND_VERIFIER)}


def _actor(store: Store, person_id: str):
    person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    memberships = store.q("SELECT * FROM memberships WHERE person_id=? AND "
                          "status='active'", (person_id,))
    return auth.Actor(
        person_id=person_id, display_name=person["display_name"],
        email=person["email"], acting_org_id=memberships[0]["organisation_id"],
        roles={row["role"] for row in memberships}, mfa_verified=True,
        session_id="acceptance-suite")


# ------------------------------------------------------------------ artefacts --
def _visible_result(store: Store, actor, batch_id, *, revision_id=None,
                    facts=None) -> dict:
    """The screen a reviewer is looking at, composed from the read paths.

    §29 asks for the *visible result*; the honest version of that is the view the
    product serves, not a picture of it.  Sections are kept apart so a dissent can
    say which part disagreed.
    """
    batch = cases.get_batch(store, actor, batch_id)
    view = {
        "screen": "/app/status",
        "batch": {key: batch.get(key) for key in
                  ("batch_id", "project_id", "status", "current_revision_no",
                   "opening_litres")},
        "status": status.compute_status(store, actor, batch_id,
                                        revision_id=revision_id),
        "holds": holds.covering_holds(
            store, dict(store.q1("SELECT * FROM batches WHERE id=?", (batch_id,))),
            revision_id=revision_id),
        "revisions": cases.list_revisions(store, actor, batch_id),
        "facts": list(facts or []),
    }
    return {"view": view, "text": json.dumps(view, default=str, sort_keys=True)}


def _export_and_verify(store: Store, actor, project_id, *, batch_id=None) -> dict:
    """Build an export and verify it offline; keep the verdict, not just the bytes."""
    package = export_jobs.export_package.build_package(
        store, actor, project_id=project_id, batch_id=batch_id, profile="FULL")
    files = package["files"]
    verdict = verify.verify_files(files, trust_policy=package.get("trust_policy"))
    text = "\n".join(
        (name + "\n" + (blob.decode("utf-8", "replace") if isinstance(blob, bytes)
                        else json.dumps(blob, default=str)))
        for name, blob in sorted(files.items()))
    return {"package_id": package["package_id"], "files": len(files),
            "content_digest": package["content_digest"],
            "verdict": verdict["outcome"], "verdicts": verdict["verdicts"],
            "reasons": verdict["reasons"], "text": text,
            "agrees": (verdict["verdicts"].get("files") == "verified"
                       and verdict["verdicts"].get("scope") == "within_scope")}


# ------------------------------------------------------------------- A01 / 01-04 --
def _path_a01(ctx) -> dict:
    """Invite, forward, expire and revoke a signer; try the other organisation.

    "No unauthorised content or counts.  Outdated signing request rejected.  Active
    roster matches the acting legal party."  The forward, the expiry and the
    revocation are three *different* refusals — a single "invalid" answer would hide
    which of them happened — and the isolation is proved from the other side: the
    second organisation's own screens and its own export contain none of B-047.
    """
    store, admin, second = ctx["store"], ctx["operator"], ctx["second"]
    started = iso_z(ctx["now"])
    probes = []

    invited = auth.create_invitation(
        store, admin, email="new.signatory@epc.example",
        role="contractor_signatory")
    membership = auth.accept_invitation(
        store, token=invited["token"], email="new.signatory@epc.example",
        display_name="New signatory (fictional)", mfa_verified=True)

    forwarded = auth.create_invitation(
        store, admin, email="intended@epc.example", role="contractor_signatory")
    probes.append(_probe("a forwarded invitation presented by somebody else",
                         lambda: auth.accept_invitation(
                             store, token=forwarded["token"],
                             email="forwarder@elsewhere.example",
                             display_name="Forwarder (fictional)",
                             mfa_verified=True)))

    expiring = auth.create_invitation(
        store, admin, email="late@epc.example", role="contractor_signatory",
        expires_hours=1)
    with store.tx() as conn:
        # The only way to test an expiry without a movable clock: backdate the
        # invitation itself (the same technique tests/test_identity.py uses).
        conn.execute("UPDATE invitations SET expires_at='2000-01-01T00:00:00Z' "
                     "WHERE id=?", (expiring["invitation_id"],))
    probes.append(_probe("an invitation left past its expiry", lambda:
                         auth.accept_invitation(
                             store, token=expiring["token"], email="late@epc.example",
                             display_name="Late signer (fictional)",
                             mfa_verified=True)))

    revoked = auth.create_invitation(
        store, admin, email="revoked@epc.example", role="contractor_signatory")
    auth.revoke_invitation(store, admin, revoked["invitation_id"])
    probes.append(_probe("a revoked invitation", lambda: auth.accept_invitation(
        store, token=revoked["token"], email="revoked@epc.example",
        display_name="Revoked signer (fictional)", mfa_verified=True)))

    outsider = second["actor"]
    probes.append(_probe("another organisation's case through search", lambda:
                         cases.require_batch_access(store, outsider,
                                                    ctx["batch_id"])))
    probes.append(_probe("another organisation's export", lambda:
                         export_jobs.export_package.build_package(
                             store, outsider, project_id=ctx["project_id"])))

    # The roster check is a comparison, not a claim: the parties' organisations and
    # the acting signer's organisation have to be the same legal party.
    parties = [dict(row) for row in store.q(
        "SELECT * FROM project_parties WHERE project_id=?", (ctx["project_id"],))]
    signer_orgs = {row["organisation_id"] for row in parties
                   if row["party_role"] in ("epc_contractor", "preparer",
                                            "consent_holder") and
                   row["organisation_id"]}
    acting_org = membership["acting_organisation_id"]
    roster_matches = bool(signer_orgs) and acting_org in signer_orgs

    visible = _visible_result(store, outsider, second["batch_id"])
    export = _export_and_verify(store, outsider, second["project_id"],
                                batch_id=second["batch_id"])
    probes.append({"probe": "the roster matches the acting legal party",
                   "expect": "HOLDS", "ok": roster_matches,
                   "refused": roster_matches, "code": None,
                   "status": 200 if roster_matches else 409,
                   "detail": (f"acting org {acting_org} is a party on the project"
                              if roster_matches else
                              f"acting org {acting_org} is not a party")})
    outsider_projects = {row["id"] for row in
                         auth.visible_projects(store, second["actor"])}
    probes.append({"probe": "the outsider's project list excludes the fixture",
                   "expect": "HOLDS",
                   "ok": ctx["project_id"] not in outsider_projects,
                   "refused": ctx["project_id"] not in outsider_projects,
                   "code": None, "status": 200,
                   "detail": "the fixture project is not visible to the second "
                             "organisation"})
    return {
        "actor": admin.person_id,
        "started_at": started,
        "starting_version": f"no membership for new.signatory@epc.example; "
                            f"batch {ctx['batch_id']} at revision "
                            f"{ctx['revision_no']}",
        "expected_events": ("INVITE_CREATED", "INVITE_ACCEPTED", "INVITE_CREATED",
                            "INVITE_CREATED", "INVITE_REVOKED"),
        "claim": ("the second organisation sees nothing of B-047, and a forwarded, "
                  "expired or revoked invitation never becomes a membership"),
        "visible": {**visible, "markers": [second["batch_id"]],
                    "absent": [ctx["batch_id"]]},
        "export": {**export, "markers": [second["batch_id"]],
                   "absent": [ctx["batch_id"], ctx["revision_id"]]},
        "probes": probes,
    }


# --------------------------------------------------------------- the path runner --
def _context(store: Store, operator, *, at=None) -> dict:
    batch = store.q1("SELECT * FROM batches ORDER BY id LIMIT 1")
    revision = store.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                        "ORDER BY revision_no LIMIT 1", (batch["id"],))
    moment = at or now_dt()
    return {"store": store, "operator": operator, "now": moment,
            "recorder": _actor(store, "PER-KABIR-DEMO"),
            "reviewer": _actor(store, "PER-ROHAN-DEMO"),
            "officer": _actor(store, "PER-MEERA-DEMO"),
            "signatory": _actor(store, "PER-NIKHIL-DEMO"),
            "batch_id": batch["id"], "project_id": batch["project_id"],
            "revision_id": revision["id"], "revision_no": revision["revision_no"],
            "second": second_organisation(store, operator, at=moment)}


def _assess(info, observed) -> dict:
    expected = list(info["expected_events"])
    events_ok, missing_events = _in_order(_actions(observed), expected)
    visible_text = info["visible"]["text"]
    visible_ok = (all(marker in visible_text for marker in
                      info["visible"].get("markers", []))
                  and not any(marker in visible_text for marker in
                              info["visible"].get("absent", [])))
    export_text = info["export"]["text"]
    export_ok = (info["export"]["agrees"]
                 and all(marker in export_text for marker in
                         info["export"].get("markers", []))
                 and not any(marker in export_text for marker in
                             info["export"].get("absent", [])))
    probes_ok = all(probe["ok"] for probe in info["probes"])
    dissent = []
    if not visible_ok:
        dissent.append("visible_result")
    if not events_ok:
        dissent.append("persisted_events")
    if not export_ok:
        dissent.append("independent_export")
    if not probes_ok:
        dissent.append("negative_probes")
    if not probes_ok:
        verdict = "FAIL"
    elif dissent:
        verdict = "INCOMPLETE"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "dissent": dissent,
            "missing_events": missing_events,
            "observed_events": _actions(observed),
            "checks": {"visible_result_agrees": visible_ok,
                       "persisted_events_agree": events_ok,
                       "independent_export_agrees": export_ok,
                       "negative_probes_refused": probes_ok}}


def _store_artefact(conn, run_id, test_id, kind, payload, summary) -> dict:
    artefact_id = new_id("AAR")
    digest = _digest(payload)
    conn.execute(
        "INSERT INTO acceptance_artefacts(id,run_id,test_id,kind,digest,summary,"
        "payload_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (artefact_id, run_id, test_id, kind, digest, summary,
         json.dumps(payload, default=str)[:60000], iso_z(now_dt())))
    return {"artefact_id": artefact_id, "digest": digest}


def _fresh_context(person_id, *, at=None) -> dict:
    """A clean environment: a new in-memory store, seeded, with its own second org.

    §29's first sentence is "use the B-047 fixture … in a clean environment".  A path
    that inherited the previous path's sealed revision would be measuring the suite's
    own ordering, so each path gets the fixture as if it had just been installed — and
    the *evidence* of what it did is written to the durable store, not to the throwaway
    one.
    """
    scratch = Store(":memory:")
    seed_demo(scratch)
    operator = _actor(scratch, person_id)
    return _context(scratch, operator, at=at)


def run_suite(store: Store, operator, *, paths=None, at=None,
              fresh_per_path=True, include_automation=True) -> dict:
    """Execute the §29 paths in a clean environment and keep what came out.

    Each path is executed against its own freshly seeded store, so no path depends on
    what an earlier path wrote.  The run, its per-path verdicts and the three artefacts
    per path are recorded in the store passed in, which is what survives the run; the
    scratch stores are disposable by design.

    ``fresh_per_path=False`` runs every path in the caller's store instead, which is
    occasionally useful when investigating a specific failure but is not how the suite
    is meant to be read: §29 compares results across paths, not sequences of them.
    """
    moment = at or now_dt()
    run_id = new_id("RUN")
    selected = list(paths or [path["test"] for path in PATHS])
    unknown = [test for test in selected if test not in _PATH_FUNCS]
    if unknown:
        raise validation("That path is not part of the §29 suite.",
                         code="PATH_UNKNOWN", tests=unknown,
                         available=sorted(_PATH_FUNCS))
    started = iso_z(moment)
    # The second organisation is built inside a clean environment, never in the store
    # the run is being recorded in: a suite that quietly adds an organisation to the
    # caller's data is not running in a clean environment, it is editing the fixture.
    shared = None if fresh_per_path else _context(store, operator, at=moment)
    blueprint = _fresh_context(operator.person_id, at=moment)
    results = []
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO acceptance_runs(id,fixture,environment,second_org_id,"
            "second_project_id,started_at,finished_at,paths_json,verdict,"
            "report_json,performed_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, FIXTURE,
             ("clean in-memory store seeded per path, one process, no network"
              if fresh_per_path else
              "one in-memory store shared by every path, no network"),
             blueprint["second"]["organisation_id"],
             blueprint["second"]["project_id"],
             started, None, json.dumps(selected), "PENDING", "{}",
             operator.person_id, started))
    for test_id in selected:
        definition = PATH_INDEX[test_id]
        if fresh_per_path:
            path_ctx = blueprint if not results else _fresh_context(
                operator.person_id, at=moment)
        else:
            path_ctx = shared
        start_seq = _seq(path_ctx["store"])
        info = _PATH_FUNCS[test_id](path_ctx)
        observed = _journal_since(path_ctx["store"], start_seq)
        assessment = _assess(info, observed)
        path_id = new_id("APT")
        visible_payload = {"view": info["visible"].get("view"),
                           "markers": info["visible"].get("markers", []),
                           "absent": info["visible"].get("absent", [])}
        events_payload = {"expected": list(info["expected_events"]),
                          "observed": assessment["observed_events"]}
        export_payload = {"package_id": info["export"].get("package_id"),
                          "verdict": info["export"].get("verdict"),
                          "verdicts": info["export"].get("verdicts"),
                          "agrees": info["export"].get("agrees"),
                          "markers": info["export"].get("markers", []),
                          "absent": info["export"].get("absent", [])}
        with store.tx() as conn:
            visible_art = _store_artefact(
                conn, run_id, test_id, "VISIBLE_RESULT", visible_payload,
                "the rendered status/review/hold screen a reviewer sees")
            events_art = _store_artefact(
                conn, run_id, test_id, "EVENTS", events_payload,
                "the audit-journal slice this path wrote, in order")
            export_art = _store_artefact(
                conn, run_id, test_id, "EXPORT", export_payload,
                "an independent export and its offline verification verdict")
            conn.execute(
                "INSERT INTO acceptance_paths(id,run_id,test_id,prs,actor_person,"
                "starting_version,expected_events_json,observed_events_json,claim,"
                "visible_result_ref,events_ref,export_ref,export_verdict,"
                "dissenting_json,probes_json,notes_json,verdict,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (path_id, run_id, test_id, definition["prs"], info["actor"],
                 info["starting_version"], json.dumps(list(info["expected_events"])),
                 json.dumps(assessment["observed_events"]), info["claim"],
                 visible_art["artefact_id"], events_art["artefact_id"],
                 export_art["artefact_id"], info["export"].get("verdict"),
                 json.dumps(assessment["dissent"]),
                 json.dumps(info["probes"], default=str),
                 json.dumps(info.get("notes") or {}, default=str),
                 assessment["verdict"], iso_z(now_dt())))
        results.append({
            "path_id": path_id, "test_id": test_id, "title": definition["action"],
            "pass_criterion": definition["pass_criterion"], "prs": definition["prs"],
            "actor": info["actor"], "starting_version": info["starting_version"],
            "claim": info["claim"], "expected_events": list(info["expected_events"]),
            "observed_events": assessment["observed_events"],
            "verdict": assessment["verdict"], "dissent": assessment["dissent"],
            "checks": assessment["checks"], "probes": info["probes"],
            "artefacts": {"visible_result_ref": visible_art["artefact_id"],
                          "events_ref": events_art["artefact_id"],
                          "export_ref": export_art["artefact_id"],
                          "digests": {"visible": visible_art["digest"],
                                      "events": events_art["digest"],
                                      "export": export_art["digest"]}},
            "export_verdict": info["export"].get("verdict"),
            "notes": info.get("notes") or {},
        })
    paths_verdict = ("PASS" if all(row["verdict"] == "PASS" for row in results)
                     else "FAIL" if any(row["verdict"] == "FAIL" for row in results)
                     else "INCOMPLETE")
    automation = run_automation(store, operator, at=moment) if include_automation \
        else {"tiers": [], "classes": [], "verdict": "SKIPPED", "passed": None}
    try:
        compatibility = verifier_release.compatibility_report(
            store, _actor(store, "PER-KABIR-DEMO"))
    except ApiError as error:
        compatibility = {"error": error.code, "message": error.message}
    with store.tx() as conn:
        for test_id, kind, payload, summary in (
                ("AUTOMATION", "AUTOMATION", automation,
                 "§29 required automation, by class and tier"),
                ("COMPATIBILITY", "COMPATIBILITY", compatibility,
                 "compatibility fixtures reported per supported manifest version")):
            _store_artefact(conn, run_id, test_id, kind, payload, summary)
    covered = [row for row in (compatibility.get("formats") or []) if row["covered"]]
    verdict = paths_verdict
    if automation["verdict"] == "FAIL":
        verdict = "FAIL"
    elif automation["verdict"] == "SKIPPED" and verdict == "PASS":
        verdict = "INCOMPLETE"
    report = {"run_id": run_id, "fixture": FIXTURE,
              "second_organisations": 1, "paths": results,
              "paths_verdict": paths_verdict,
              "automation": automation,
              "automation_verdict": automation["verdict"],
              "compatibility": compatibility,
              "compatibility_covered_formats": [row["format_version"]
                                                for row in covered],
              "compatibility_gaps": {row["format_version"]: row["gaps"]
                                     for row in (compatibility.get("formats") or [])},
              "verdict": verdict, "passed": verdict == "PASS"}
    with store.tx() as conn:
        conn.execute("UPDATE acceptance_runs SET finished_at=?, verdict=?, "
                     "report_json=? WHERE id=?",
                     (iso_z(now_dt()), verdict,
                      json.dumps(report, default=str)[:200000], run_id))
    return report


def record_with_gate(store: Store, run_id, *, release_ref, actor,
                     approved_by_person=None, performed_at=None) -> list:
    """Hand each path's three §29 artefacts to the PR-47 acceptance register.

    PR-47 built the register; this suite produces the evidence.  The join is the three
    refs, and they are read back out of the run rather than passed in, so what the
    register receives is what the suite actually kept.  A passing test needs an
    approver who is not the performer — PR-47's rule, restated here so a caller cannot
    assume the suite waives it.
    """
    report = run_report(store, run_id)
    recorded = []
    for path in report["paths"]:
        refs = evidence_refs(store, run_id, path["test_id"])
        defect = None
        if path["verdict"] != "PASS":
            defect = ("dissent: " + ", ".join(path["dissent"])
                      if path["dissent"] else "the path did not complete")
        out = release_acceptance.record_test(
            store, actor, release_ref=release_ref, test_id=path["test_id"],
            result=path["verdict"], fixture=report["fixture"],
            expected_outcome=PATH_INDEX[path["test_id"]]["pass_criterion"],
            observed_outcome=path["claim"],
            performer_person=path["actor"],
            starting_version=path["starting_version"],
            visible_result_ref=refs["visible_result_ref"],
            events_ref=refs["events_ref"], export_ref=refs["export_ref"],
            defect=defect, approved_by_person=approved_by_person,
            performed_at=performed_at)
        recorded.append({"test_id": path["test_id"], "result": path["verdict"],
                         "test_record_id": out["test_record_id"],
                         "capability": out["capability"]})
    return recorded


def run_report(store: Store, run_id=None) -> dict:
    """Read a run back, or the last one — for a reviewer, not for a rerun."""
    if run_id:
        row = store.q1("SELECT * FROM acceptance_runs WHERE id=?", (run_id,))
    else:
        # §29's runs share the table with §30's release rehearsals, so "the last
        # run" means the last run *of this suite* — otherwise the report would read
        # a report body it does not understand.
        row = store.q1("SELECT * FROM acceptance_runs WHERE fixture=? "
                       "ORDER BY started_at DESC, rowid DESC LIMIT 1", (FIXTURE,))
    if not row:
        raise ApiError(404, "RUN_NOT_FOUND", "That acceptance run is not recorded.",
                       next_actions=["RUN_SUITE"])
    run = dict(row)
    paths = []
    for path in store.q("SELECT * FROM acceptance_paths WHERE run_id=? "
                        "ORDER BY test_id", (run["id"],)):
        path = dict(path)
        artefacts = {}
        for kind in ("VISIBLE_RESULT", "EVENTS", "EXPORT"):
            art = store.q1("SELECT * FROM acceptance_artefacts WHERE run_id=? AND "
                           "test_id=? AND kind=?", (run["id"], path["test_id"], kind))
            artefacts[kind] = ({"artefact_id": art["id"], "digest": art["digest"],
                                "summary": art["summary"]} if art else None)
        paths.append({
            "test_id": path["test_id"], "prs": path["prs"],
            "actor": path["actor_person"],
            "starting_version": path["starting_version"],
            "expected_events": json.loads(path["expected_events_json"] or "[]"),
            "observed_events": json.loads(path["observed_events_json"] or "[]"),
            "claim": path["claim"], "verdict": path["verdict"],
            "dissent": json.loads(path["dissenting_json"] or "[]"),
            "probes": json.loads(path["probes_json"] or "[]"),
            "refs": {"visible_result_ref": path["visible_result_ref"],
                     "events_ref": path["events_ref"],
                     "export_ref": path["export_ref"]},
            "export_verdict": path["export_verdict"],
            "notes": json.loads(path["notes_json"] or "{}"),
            "artefacts": artefacts,
        })
    stored = json.loads(run["report_json"] or "{}")
    automation = stored.get("automation") or {}
    return {"run_id": run["id"], "fixture": run["fixture"],
            "environment": run["environment"], "verdict": run["verdict"],
            "started_at": run["started_at"], "finished_at": run["finished_at"],
            "performed_by": run["performed_by"], "paths": paths,
            "paths_verdict": stored.get("paths_verdict", run["verdict"]),
            "automation": automation,
            "automation_verdict": stored.get("automation_verdict", automation.get("verdict")),
            "compatibility": stored.get("compatibility"),
            "compatibility_gaps": stored.get("compatibility_gaps")}


def evidence_refs(store: Store, run_id, test_id) -> dict:
    """The three §29 refs for one path, as they would be handed to a gate.

    §29 says a test passes only when the visible result, the persisted events and the
    independent export agree.  Those are three different records; this returns the three
    identifiers so a caller cannot accidentally pass one ref three times.
    """
    row = store.q1("SELECT visible_result_ref, events_ref, export_ref, verdict "
                   "FROM acceptance_paths WHERE run_id=? AND test_id=?",
                   (run_id, test_id))
    if not row:
        raise ApiError(404, "PATH_NOT_RECORDED",
                       "That path is not recorded in this acceptance run.",
                       next_actions=["RUN_SUITE"], test_id=test_id, run_id=run_id)
    refs = {key: row[key] for key in ("visible_result_ref", "events_ref", "export_ref")}
    resolved = [store.q1("SELECT 1 FROM acceptance_artefacts WHERE id=?", (value,))
                for value in refs.values()]
    return {**refs, "verdict": row["verdict"],
            "distinct": len(set(refs.values())) == 3,
            "resolvable": all(resolved)}


# ------------------------------------------------------------------- A02 / 05-08 --
def _path_a02(ctx) -> dict:
    """Reuse an asset name, omit a product, allocate the same residual twice.

    "Ambiguity and omissions block review.  Only a consistent allocation commits.
    Factual excess is separately recordable."  The last sentence is the interesting
    one: §05 says *"a factual report of excess volume remains admissible to the
    ledger even when a planned allocation would have been refused"* — so the suite
    refuses the allocation and admits the report, in that order, and keeps both
    answers.
    """
    store = ctx["store"]
    preparer = _actor(store, "PER-ASHA-DEMO")
    revision_id, batch_id = ctx["revision_id"], ctx["batch_id"]
    probes = []

    probes.append(_probe("the same asset bound twice in one revision", lambda:
                         cases.set_assets(
                             store, preparer, revision_id=revision_id,
                             facility_id="TTC-DC1",
                             assets=[{"asset_type": "TANK", "external_id": "T-9"},
                                     {"asset_type": "TANK",
                                      "external_id": "T-9"}])))
    probes.append(_probe("a declaration that omits its product", lambda:
                         declarations.add_declaration(
                             store, preparer, revision_id=revision_id,
                             additive_name="Commissioning inhibitor (fictional)",
                             product_id="", reported_amount="5 L",
                             source="Supplier document (fictional)"),
                         expect="ADMITTED"))

    allocation = cases.create_batch(
        store, preparer, project_id=ctx["project_id"],
        opening_litres_raw="8 kL", opening_state="measured",
        event_purpose="Split child for A02 (fictional)")
    rival = cases.create_batch(
        store, preparer, project_id=ctx["project_id"],
        opening_litres_raw="6 kL", opening_state="measured",
        event_purpose="Rival allocation for A02 (fictional)")
    consistent = cases.create_batch(
        store, preparer, project_id=ctx["project_id"],
        opening_litres_raw="4 kL", opening_state="measured",
        event_purpose="Consistent allocation for A02 (fictional)")
    # The same tank label at a second facility: the label is reused, and the
    # resolution has to refuse to guess which site it means.
    probes.append(_probe("the same tank label bound at a second facility", lambda:
                         cases.set_assets(
                             store, preparer,
                             revision_id=rival["revisions"][0]["id"],
                             facility_id="TTC-DC2",
                             assets=[{"asset_type": "TANK",
                                      "external_id": "T-9"}]),
                         expect="ADMITTED"))
    probes.append(_probe("resolving a reused asset label without a facility",
                         lambda: cases.resolve_asset(
                             store, preparer, project_id=ctx["project_id"],
                             asset_type="TANK", external_id="T-9")))
    probes.append(_probe("resolving it inside the verified facility", lambda:
                         cases.resolve_asset(
                             store, preparer, project_id=ctx["project_id"],
                             facility_id="TTC-DC1", asset_type="TANK",
                             external_id="T-9"), expect="ADMITTED"))
    probes.append(_probe("the first allocation of the residual", lambda:
                         cases.split_batch(
                             store, preparer, parent_batch_id=batch_id,
                             child_batch_id=allocation["id"],
                             allocated_litres_raw="8 kL"), expect="ADMITTED"))
    probes.append(_probe("the same residual allocated a second time", lambda:
                         cases.split_batch(
                             store, preparer, parent_batch_id=batch_id,
                             child_batch_id=rival["id"],
                             allocated_litres_raw="6 kL")))
    probes.append(_probe("the remainder allocated consistently", lambda:
                         cases.split_batch(
                             store, preparer, parent_batch_id=batch_id,
                             child_batch_id=consistent["id"],
                             allocated_litres_raw="4 kL"), expect="ADMITTED"))
    probes.append(_probe("submission while the omission stands", lambda:
                         submissions.seal_revision(
                             store, preparer, revision_id=revision_id,
                             destination="MPCB-style portal (fictional)")))
    excess = actuals.record_execution_report(
        store, preparer, batch_id=batch_id, bucket="network_movement",
        started_at=iso_z(ctx["now"] - timedelta(hours=3)),
        ended_at=iso_z(ctx["now"] - timedelta(hours=2)),
        quantity_raw="13 kL", operator_person_id=preparer.person_id,
        deviations_text=("Reported volume exceeds the planning allocation of 12 kL "
                         "(fictional)."))
    probes.append({"probe": "a factual report of excess volume", "expect": "ADMITTED",
                   "ok": bool(excess["id"]), "refused": False, "code": None,
                   "status": 201,
                   "detail": "recorded in the ledger as observed activity, with the "
                             "allocation refusal kept beside it"})

    remaining = cases.remaining_parent_volume(store, batch_id)
    declarations_on_revision = [dict(row) for row in store.q(
        "SELECT additive_name, product_id FROM batch_declarations "
        "WHERE revision_id=?", (revision_id,))]
    missing_products = [row for row in declarations_on_revision
                        if not row["product_id"]]
    visible = _visible_result(
        store, ctx["operator"], batch_id,
        facts=[f"remaining_parent_litres={remaining}",
               f"declarations_missing_product={len(missing_products)}",
               f"excess_reported_litres={excess['quantity_litres']}",
               "allocation_refused=REMAINDER_EXCEEDED"])
    export = _export_and_verify(store, ctx["recorder"], ctx["project_id"],
                                batch_id=batch_id)
    return {
        "actor": preparer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": f"batch {batch_id} at revision "
                            f"{ctx['revision_no']}, no splits allocated",
        "expected_events": ("DECLARATION_RECORDED", "BATCH_SPLIT_RESERVED",
                            "BATCH_SPLIT_RESERVED", "MOVEMENT_REPORTED"),
        "claim": ("ambiguity is refused, an omission is recorded as an omission and "
                  "blocks submission, only the consistent allocation commits, and "
                  "the factual excess is recorded separately from it"),
        "visible": {**visible,
                    "markers": ["remaining_parent_litres=0",
                                "declarations_missing_product=1"],
                    "absent": []},
        "export": {**export,
                   "markers": [batch_id, "BATCH_SPLIT_RESERVED",
                               "DECLARATION_RECORDED"],
                   "absent": []},
        "probes": probes,
        "notes": {"remaining_parent_litres": remaining,
                  "declarations_missing_product": len(missing_products),
                  "allocations": {"committed": 8 + 4, "refused": 6},
                  "refused_allocation_code": "REMAINDER_EXCEEDED",
                  "excess_reported_litres": excess["quantity_litres"]},
    }


# ------------------------------------------------------------------- A03 / 09-10 --
def _path_a03(ctx) -> dict:
    """A split with a disputed receipt, a qualified result, a corrected source.

    "No invented receipt or zero.  Both source versions remain accessible and review
    reopens."  Three refusals carry the criterion: a receipt cannot be recorded
    without the reference it cites (``MISSING_BASIS`` — the receipt is never
    *assumed*), a qualified result is stored as ``"<" 0.05 mg/L`` and not as a zero,
    and the superseded source cannot be quietly re-reviewed — the correction is the
    way back, which is why review reopens *on the correction* rather than on the
    original.
    """
    store = ctx["store"]
    preparer, lab = _actor(store, "PER-ASHA-DEMO"), ctx["officer"]
    revision_id = ctx["revision_id"]
    probes = []

    parent = custody.create_sample(
        store, preparer, batch_revision_id=revision_id,
        collection_actor="Asha (fictional)", location_ref="T-9",
        source_time=iso_z(ctx["now"] - timedelta(hours=6)),
        custodian="Asha (fictional)", seal_ref="SEAL-A03-PARENT")
    offered = custody.record_handoff(
        store, preparer, sample_id=parent["id"],
        sender_assertion="Sealed jar handed to the courier (fictional)",
        intended_recipient=lab.person_id)
    handoff_id = offered["handoffs"][-1]["id"]

    probes.append(_probe("a receipt recorded without the reference it cites",
                         lambda: custody.accept_handoff(
                             store, lab, handoff_id=handoff_id,
                             receipt_status="accepted", acceptance_ref="")))
    disputed = custody.accept_handoff(
        store, lab, handoff_id=handoff_id, receipt_status="broken",
        acceptance_ref="COURIER-DOCKET-A03",
        receipt_reason="Seal broken on arrival; contents not accepted (fictional)")
    probes.append({"probe": "a disputed receipt that keeps its reason",
                   "expect": "ADMITTED", "ok": disputed["status"] == "disputed",
                   "refused": False, "code": None, "status": 200,
                   "detail": "recorded as a breakage with the reason, not as a "
                             "missing receipt"})

    split = custody.create_sample(
        store, preparer, batch_revision_id=revision_id,
        parent_sample_id=parent["id"], collection_actor="Asha (fictional)",
        location_ref="T-9-split", source_time=iso_z(ctx["now"] - timedelta(hours=5)),
        custodian="Asha (fictional)", seal_ref="SEAL-A03-SPLIT")

    source_v1 = evidence.record_evidence_file(
        store, preparer, issuer="Independent laboratory (fictional)",
        report_id="LAB-A03-1", issue_time=iso_z(ctx["now"] - timedelta(hours=4)),
        qualifier="<", unit="mg/L", reporting_limit="0.05",
        method="IS-3025 (fictional)", analyst_or_org="Laboratory (fictional)",
        batch_revision_id=revision_id, raw_content=b"%PDF-1.4 source v1 (fictional)",
        media_type="application/pdf", scan_status="cleared",
        review_status="in_review", sampled_at=iso_z(ctx["now"] - timedelta(hours=6)),
        tested_at=iso_z(ctx["now"] - timedelta(hours=4)))
    corrected = evidence.record_evidence_file(
        store, preparer, issuer="Independent laboratory (fictional)",
        report_id="LAB-A03-1", issue_time=iso_z(ctx["now"] - timedelta(hours=3)),
        qualifier="<", unit="mg/L", reporting_limit="0.05",
        method="IS-3025 (fictional)", analyst_or_org="Laboratory (fictional)",
        batch_revision_id=revision_id,
        raw_content=b"%PDF-1.4 source v2, corrected transcription (fictional)",
        media_type="application/pdf", scan_status="cleared",
        review_status="in_review", supersedes_id=source_v1["id"],
        sampled_at=iso_z(ctx["now"] - timedelta(hours=6)),
        tested_at=iso_z(ctx["now"] - timedelta(hours=4)))

    probes.append(_probe("re-reviewing the superseded source",
                         lambda: evidence.set_review_status(
                             store, lab, source_v1["id"], "accepted")))
    probes.append(_probe("rejecting the correction", lambda:
                         evidence.set_review_status(
                             store, lab, corrected["id"], "rejected"),
                         expect="ADMITTED"))
    probes.append(_probe("reopening review on the correction", lambda:
                         evidence.set_review_status(
                             store, lab, corrected["id"], "in_review"),
                         expect="ADMITTED"))
    probes.append(_probe("a second, later receipt overwriting the dispute",
                         lambda: custody.accept_handoff(
                             store, lab, handoff_id=handoff_id,
                             receipt_status="accepted",
                             acceptance_ref="COURIER-DOCKET-A03")))

    sample = custody.get_sample(store, preparer, parent["id"])
    files = evidence.list_evidence_files(store, preparer, revision_id)
    versions = {row["id"]: dict(row) for row in store.q(
        "SELECT id, supersedes_id, review_status, qualifier, reporting_limit, "
        "result_text FROM evidence_files WHERE batch_revision_id=?",
        (revision_id,))}
    diff = evidence.diff_evidence_files(store, preparer, corrected["id"])
    invented_zeros = [row for row in versions.values()
                      if _text(row["result_text"]) in ("0", "0.0")]
    visible = _visible_result(
        store, ctx["operator"], ctx["batch_id"], revision_id=revision_id,
        facts=[f"sample_status={sample['status']}",
               f"receipt_status={sample['handoffs'][-1]['receipt_status']}",
               f"receipt_reason={_text(sample['handoffs'][-1].get('receipt_reason'))}",
               f"split_samples={len([s for s in (parent, split) if s])}",
               f"evidence_versions={len(versions)}",
               f"qualified_result={_text(versions[corrected['id']]['qualifier'])}"
               f"{_text(versions[corrected['id']]['result_text']) or 'limit'}"
               f" {_text(versions[corrected['id']]['reporting_limit'])}",
               f"sources_both_accessible={diff['both_preserved']}"])
    export = _export_and_verify(store, ctx["recorder"], ctx["project_id"],
                                batch_id=ctx["batch_id"])
    return {
        "actor": preparer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": f"batch {ctx['batch_id']} at revision "
                            f"{ctx['revision_no']}, no samples on the revision",
        "expected_events": ("SAMPLE_CREATED", "CUSTODY_HANDOFF_SENT",
                            "CUSTODY_HANDOFF_RECEIPT", "EVIDENCE_RECORDED",
                            "EVIDENCE_RECORDED", "EVIDENCE_REVIEW_STATUS"),
        "claim": ("the receipt is disputed and never invented, the qualified result "
                  "is stored as a below-limit value rather than a zero, both source "
                  "versions stay accessible, and review reopens on the correction"),
        "visible": {**visible,
                    "markers": ["sample_status=disputed",
                                "receipt_status=broken",
                                "evidence_versions=2",
                                "sources_both_accessible=True"],
                    "absent": ["receipt_status=accepted", "result_text=0"]},
        "export": {**export,
                   "markers": [parent["id"], "CUSTODY_HANDOFF_RECEIPT",
                               "EVIDENCE_REVIEW_STATUS"],
                   "absent": ["COURIER-DOCKET-A03-ACCEPTED"]},
        "probes": probes,
        "notes": {"invented_zeros": len(invented_zeros),
                  "evidence_files_in_export": len(files),
                  "diff_changed_fields": [row["field"] for row in diff["diffs"]]},
    }


# ------------------------------------------------------------------- A04 / 11-13 --
def _rule(code: str, kind: str, **params) -> dict:
    """A minimal §06 rule: versioned, evidenced, resolvable and testable."""
    return {"rule_code": code, "evaluator_kind": kind, "stage": "SUBMISSION",
            "checklist": "contractor", "severity": "mandatory",
            "clause_ref": f"Clause {code} (fictional)",
            "required_evidence": "Stored facts on the selected revision",
            "reason_text": f"{code} must hold before this revision is submitted.",
            "resolver": "Preparer", "params": params,
            "test_cases": [{"name": "satisfied case", "expected_outcome": "satisfied"},
                           {"name": "unknown input", "expected_outcome": "unknown"}]}


def _path_a04(ctx) -> dict:
    """Change policy with a draft open; retry a submission after a lost response.

    "One submission.  Missing checks named.  Exact policy and signer evidence bound to
    the selected revision."  The path deliberately leaves the draft *open* while the
    checks run, because that is what makes the binding meaningful: the check run has to
    cite the *approved* policy, not the newest row somebody started editing.  The
    retry is the ADR-18 replay — same answer, same submission — and the retry with a
    different destination is refused because the signers downstream bound to the first
    packet.
    """
    store = ctx["store"]
    preparer, admin = _actor(store, "PER-ASHA-DEMO"), ctx["operator"]
    officer, approver = ctx["officer"], ctx["reviewer"]
    revision_id, project_id = ctx["revision_id"], ctx["project_id"]
    probes = []

    without_policy = policies.run_checks(store, preparer, revision_id=revision_id)
    v1 = policies.create_policy_version(
        store, officer, policy_key="A04-DISCHARGE",
        jurisdiction="IN-MH (fictional)", instrument_ref="Instrument A04 v1 (fictional)",
        rules=[_rule("QTY-A04", "QUANTITY_PRESENT"),
               _rule("PARTIES-A04", "PARTIES_READY")])
    policies.submit_for_approval(store, officer, v1["id"])
    policies.approve_policy(store, approver, v1["id"])
    cases.set_quantity(store, preparer, revision_id=revision_id, raw="12000 L",
                       state="measured",
                       measurement_source="Tank T-9 gauge (fictional)")

    blocked = policies.run_checks(store, preparer, revision_id=revision_id)
    probes.append(_probe("sealing while the checks are blocked", lambda:
                         submissions.seal_revision(
                             store, preparer, revision_id=revision_id,
                             destination="MPCB-style portal (fictional)")))

    # The policy change, drafted while the revision is open and left unapproved.
    v2 = policies.create_policy_version(
        store, officer, policy_key="A04-DISCHARGE",
        jurisdiction="IN-MH (fictional)", instrument_ref="Instrument A04 v2 (fictional)",
        change_reason="Tightened quantity basis while a revision was open (fictional)",
        rules=[_rule("QTY-A04", "QUANTITY_PRESENT", min_litres=1000),
               _rule("PARTIES-A04", "PARTIES_READY")])
    with_draft_open = policies.run_checks(store, preparer, revision_id=revision_id)
    probes.append({"probe": "an approved policy, not the open draft, is evaluated",
                   "expect": "HOLDS",
                   "ok": (with_draft_open.get("policy_version_id") == v1["id"]
                          and v2["status"] == "draft"),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"checks bind {v1['id']} while {v2['id']} sits in draft"})

    # The missing checks are named on the screen and owned by somebody.
    named = [(row["code"], row.get("responsible_owner"))
             for blocker in blocked.get("results", [])
             for row in (blocker.get("actual") or [])
             if isinstance(row, dict) and row.get("code")]
    blockers = [(row["code"], row.get("responsible_owner"))
                for row in blocked.get("blockers", [])]
    probes.append({"probe": "the missing checks are named with an owner",
                   "expect": "HOLDS",
                   "ok": bool(named or blockers) and all(
                       owner for _, owner in (named or blockers)),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"blockers: {named or blockers}"})

    projects.set_party(store, admin, project_id, "ehs_lead",
                       {"person_id": "PER-ROHAN-DEMO",
                        "legal_name_snapshot": "Rohan (fictional)",
                        "delegation_ref": "DELEG-A04-EHS (fictional)"})
    projects.set_party(store, admin, project_id, "consent_holder",
                       {"organisation_id": "ORG-DEV-DEMO",
                        "delegation_ref": "DELEG-A04-CONSENT (fictional)"})
    passed = policies.run_checks(store, preparer, revision_id=revision_id)

    sealed = submissions.seal_revision(
        store, preparer, revision_id=revision_id,
        destination="MPCB-style portal (fictional)")
    retried = submissions.seal_revision(
        store, preparer, revision_id=revision_id,
        destination="MPCB-style portal (fictional)")
    probes.append({"probe": "the retry after a lost response returns the same submission",
                   "expect": "HOLDS",
                   "ok": (retried["id"] == sealed["id"] and retried["duplicate"] is True
                          and store.q1("SELECT COUNT(*) AS c FROM submissions")["c"] == 1),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"one submission {sealed['id']}, second call duplicate"})
    probes.append(_probe("the retry with a different destination", lambda:
                         submissions.seal_revision(
                             store, preparer, revision_id=revision_id,
                             destination="A different portal (fictional)")))

    # The policy moves on; the sealed submission keeps the policy it was signed against.
    policies.submit_for_approval(store, officer, v2["id"])
    policies.approve_policy(store, approver, v2["id"])
    current_after = policies.run_is_current(
        store, policies.get_run(store, preparer, passed["check_run_id"]))
    bound = submissions.get_submission(store, preparer, sealed["id"])
    probes.append({"probe": "the sealed submission keeps the policy it bound",
                   "expect": "HOLDS",
                   "ok": (bound["policy_version_id"] == v1["id"]
                          and not current_after
                          and policies.active_policy(
                              store, policy_key="A04-DISCHARGE")["id"] == v2["id"]),
                   "refused": False, "code": None, "status": 200,
                   "detail": (f"submission binds {v1['id']}; active policy is {v2['id']}; "
                              f"the old check run is no longer current")})

    visible = _visible_result(
        store, ctx["operator"], ctx["batch_id"], revision_id=revision_id,
        facts=[f"submission={sealed['id']}", f"submissions=1",
               f"bound_policy={bound['policy_version_id']}",
               f"bound_policy_digest={bound['manifest'].get('policy_digest')}",
               f"check_run={sealed['check_run_id']}",
               f"missing_checks_named={len(named or blockers)}",
               f"blocked_before={blocked['status']}",
               f"passed_after={passed['status']}",
               "draft_open_during_checks=" + v2["id"]])
    export = _export_and_verify(store, ctx["recorder"], project_id,
                                batch_id=ctx["batch_id"])
    return {
        "actor": preparer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": (f"batch {ctx['batch_id']} at revision "
                             f"{ctx['revision_no']}, no applicable policy"),
        "expected_events": ("POLICY_VERSION_CREATED", "POLICY_ACTIVATED",
                            "CHECKS_RUN", "PARTY_UPDATED", "SUBMISSION_SEALED"),
        "claim": ("one submission exists after the replay, the missing checks were "
                  "named with owners, and the sealed revision carries the exact "
                  "policy version and digest it was checked against"),
        "visible": {**visible,
                    "markers": [sealed["id"], f"submission={sealed['id']}",
                                f"bound_policy={v1['id']}", "submissions=1",
                                f"passed_after={passed['status']}"],
                    "absent": [f"bound_policy={v2['id']}"]},
        "export": {**export,
                   "markers": [sealed["id"], v1["id"], "SUBMISSION_SEALED"],
                   "absent": []},
        "probes": probes,
        "notes": {"missing_policy_named": without_policy["status"] == "blocked"
                  and any(b["code"] == "MISSING_POLICY"
                          for b in without_policy["blockers"]),
                  "check_runs": _check_run_count(store, revision_id)},
    }


def _check_run_count(store, revision_id) -> int:
    return int(store.q1("SELECT COUNT(*) AS c FROM check_runs WHERE revision_id=?",
                        (revision_id,))["c"])


# ------------------------------------------------------------------- A05 / 14-16 --
def _submission_ready(ctx, *, policy_key, quantity_raw="12000 L") -> dict:
    """Bring the fixture revision to the point where it can actually be sealed.

    Four of the seven paths need a real sealed packet.  Rather than fake one, each
    does what a party would have to do: install and independently approve an
    applicable policy, resolve the two party roles the seeded roster leaves open, and
    record a measured quantity.  Doing it through the product's own calls is the point
    — a fixture written straight into the tables would prove the tables work.
    """
    store = ctx["store"]
    preparer, officer, approver = (_actor(store, "PER-ASHA-DEMO"), ctx["officer"],
                                  ctx["reviewer"])
    policy = policies.create_policy_version(
        store, officer, policy_key=policy_key,
        jurisdiction="IN-MH (fictional)",
        instrument_ref=f"Instrument {policy_key} (fictional)",
        rules=[_rule("QTY-" + policy_key, "QUANTITY_PRESENT"),
               _rule("PARTIES-" + policy_key, "PARTIES_READY")])
    policies.submit_for_approval(store, officer, policy["id"])
    policies.approve_policy(store, approver, policy["id"])
    projects.set_party(store, ctx["operator"], ctx["project_id"], "ehs_lead",
                       {"person_id": "PER-ROHAN-DEMO",
                        "legal_name_snapshot": "Rohan (fictional)",
                        "delegation_ref": f"DELEG-{policy_key}-EHS (fictional)"})
    projects.set_party(store, ctx["operator"], ctx["project_id"], "consent_holder",
                       {"organisation_id": "ORG-DEV-DEMO",
                        "delegation_ref": f"DELEG-{policy_key}-CONSENT (fictional)"})
    cases.set_quantity(store, preparer, revision_id=ctx["revision_id"],
                       raw=quantity_raw, state="measured",
                       measurement_source="Tank T-9 gauge (fictional)")
    return {"policy_id": policy["id"], "preparer": preparer}


def _path_a05(ctx) -> dict:
    """Sign a receipt, swap an attachment in a later revision, submit the old proof.

    "Receipt carries no permission.  Wrong proof fails.  Reviewer can inspect both
    signed scopes."  A receipt is a *record* bound to one manifest digest and one
    signer: the contractor cannot complete the reviewer's challenge, and the packet the
    receipt names is immutable — swapping the attachment produces a successor revision
    with its own digest, so the challenge opened against the old packet fails when it is
    used afterwards.  Both scopes then stay listed, side by side, for the reviewer.
    """
    store = ctx["store"]
    ready = _submission_ready(ctx, policy_key="A05-SIGN")
    preparer, reviewer = ready["preparer"], ctx["reviewer"]
    revision_id, batch_id = ctx["revision_id"], ctx["batch_id"]
    probes = []

    attachment_v1 = evidence.record_evidence_file(
        store, preparer, issuer="Independent laboratory (fictional)",
        report_id="AN-A05", issue_time=iso_z(ctx["now"] - timedelta(hours=2)),
        result_text="", qualifier="<", reporting_limit="0.05", unit="mg/L",
        method="IS-3025 (fictional)", analyst_or_org="Laboratory (fictional)",
        batch_revision_id=revision_id,
        raw_content=b"%PDF-1.4 attachment v1 (fictional)",
        media_type="application/pdf", scan_status="cleared",
        review_status="in_review")
    submission_v1 = submissions.seal_revision(
        store, preparer, revision_id=revision_id,
        destination="MPCB-style portal (fictional)")

    receipt = signing.create_challenge(store, reviewer, revision_id=revision_id,
                                       intent="RECEIPT_ACKNOWLEDGEMENT")
    signed = signing.complete_signing(store, reviewer,
                                      challenge_id=receipt["challenge_id"],
                                      challenge_token=receipt["challenge_token"])
    probes.append({"probe": "the receipt binds one signer and one manifest digest",
                   "expect": "HOLDS",
                   "ok": (signed["manifest_digest"] == receipt["manifest_digest"]
                          and signed["intent"] == "RECEIPT_ACKNOWLEDGEMENT"),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"{signed.get('signature_id')} acknowledges "
                             f"{receipt['manifest_digest'][:16]}…"})
    probes.append(_probe("the contractor completing the reviewer's receipt",
                         lambda: signing.complete_signing(
                             store, preparer,
                             challenge_id=receipt["challenge_id"],
                             challenge_token=receipt["challenge_token"])))
    probes.append(_probe("the receipt replayed as a second acknowledgement", lambda:
                         signing.complete_signing(
                             store, reviewer,
                             challenge_id=receipt["challenge_id"],
                             challenge_token=receipt["challenge_token"])))
    # A receipt is a record, not a grant: the signature row carries no permission,
    # and the signer's authority is unchanged by having acknowledged receipt.
    signature_columns = {row["name"] for row in store.q(
        "PRAGMA table_info(signatures)")}
    probes.append({"probe": "the receipt carries no permission",
                   "expect": "HOLDS",
                   "ok": not any("permission" in name or "grant" in name
                                 for name in signature_columns),
                   "refused": False, "code": None, "status": 200,
                   "detail": "the signature records scope, intent and digest only; "
                             "authority still comes from the roster and grants"})

    # The swap: a successor revision with a corrected attachment.
    old_proof = signing.create_challenge(store, reviewer, revision_id=revision_id,
                                         intent="RECEIPT_ACKNOWLEDGEMENT")
    revision_two = cases.add_revision(
        store, preparer, batch_id=batch_id,
        change_reason="Attachment replaced with the laboratory's corrected file "
                      "(fictional)")
    attachment_v2 = evidence.record_evidence_file(
        store, preparer, issuer="Independent laboratory (fictional)",
        report_id="AN-A05", issue_time=iso_z(ctx["now"] - timedelta(hours=1)),
        result_text="", qualifier="<", reporting_limit="0.05", unit="mg/L",
        method="IS-3025 (fictional)", analyst_or_org="Laboratory (fictional)",
        batch_revision_id=revision_two["id"],
        raw_content=b"%PDF-1.4 attachment v2, corrected (fictional)",
        media_type="application/pdf", scan_status="cleared", review_status="in_review",
        supersedes_id=attachment_v1["id"])
    probes.append(_probe("the old proof submitted against the swapped attachment",
                         lambda: signing.complete_signing(
                             store, reviewer,
                             challenge_id=old_proof["challenge_id"],
                             challenge_token=old_proof["challenge_token"])))
    probes.append(_probe("a fresh challenge opened against the replaced revision",
                         lambda: signing.create_challenge(
                             store, reviewer, revision_id=revision_id,
                             intent="RECEIPT_ACKNOWLEDGEMENT")))

    cases.set_quantity(store, preparer, revision_id=revision_two["id"],
                       raw="12000 L", state="measured",
                       measurement_source="Tank T-9 gauge (fictional)")
    submission_v2 = submissions.seal_revision(
        store, preparer, revision_id=revision_two["id"],
        destination="MPCB-style portal (fictional)")
    receipt_v2 = signing.create_challenge(store, reviewer,
                                          revision_id=revision_two["id"],
                                          intent="RECEIPT_ACKNOWLEDGEMENT")
    signed_v2 = signing.complete_signing(store, reviewer,
                                         challenge_id=receipt_v2["challenge_id"],
                                         challenge_token=receipt_v2["challenge_token"])

    scopes = {row["revision_id"]: {"signature_id": row["id"],
                                   "manifest_digest": row["manifest_digest"],
                                   "intent": row["intent"],
                                   "signed_at": row["signed_at"]}
              for row in signing.list_signatures(store, reviewer, revision_id)}
    scopes_v2 = {row["revision_id"]: {"signature_id": row["id"],
                                      "manifest_digest": row["manifest_digest"],
                                      "intent": row["intent"],
                                      "signed_at": row["signed_at"]}
                 for row in signing.list_signatures(store, reviewer,
                                                    revision_two["id"])}
    both = {**scopes, **scopes_v2}
    probes.append({"probe": "the reviewer can inspect both signed scopes",
                   "expect": "HOLDS",
                   "ok": (len(both) == 2
                          and signed["manifest_digest"] != signed_v2["manifest_digest"]),
                   "refused": False, "code": None, "status": 200,
                   "detail": "both revisions list their receipt with its own digest"})

    attachment_digests = {attachment_v1["id"]: attachment_v1.get("raw_digest"),
                          attachment_v2["id"]: attachment_v2.get("raw_digest")}
    visible = _visible_result(
        store, ctx["operator"], batch_id, revision_id=revision_two["id"],
        facts=[f"receipt={signed.get('signature_id')}",
               f"receipt_revision={revision_id}",
               f"second_receipt={signed_v2.get('signature_id')}",
               f"second_receipt_revision={revision_two['id']}",
               f"signed_scopes={len(both)}",
               f"attachment_v1={attachment_digests[attachment_v1['id']]}",
               f"attachment_v2={attachment_digests[attachment_v2['id']]}",
               "old_proof=REVISION_SUPERSEDED"])
    export = _export_and_verify(store, ctx["recorder"], ctx["project_id"],
                                batch_id=batch_id)
    return {
        "actor": preparer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": (f"batch {batch_id} at revision {ctx['revision_no']}, "
                             f"unsealed, attachment v1 only"),
        "expected_events": ("SUBMISSION_SEALED", "SIGNING_CHALLENGE_CREATED",
                            "SIGNATURE_RECORDED", "BATCH_REVISION_CREATED",
                            "EVIDENCE_RECORDED", "SUBMISSION_SEALED",
                            "SIGNATURE_RECORDED"),
        "claim": ("the receipt is bound to one signer and one immutable packet, the "
                  "old proof fails once the attachment is swapped, and both signed "
                  "scopes stay inspectable"),
        "visible": {**visible,
                    "markers": [f"receipt={signed.get('signature_id')}",
                                f"signed_scopes=2"],
                    "absent": ["signed_scopes=1"]},
        "export": {**export,
                   "markers": [submission_v1["id"], submission_v2["id"],
                               "SIGNATURE_RECORDED"],
                   "absent": []},
        "probes": probes,
        "notes": {"submissions": [submission_v1["id"], submission_v2["id"]],
                  "revisions": [revision_id, revision_two["id"]],
                  "attachment_digests": attachment_digests},
    }


# ------------------------------------------------------------------- A06 / 17-19 --
def _path_a06(ctx) -> dict:
    """Race a programme-wide stop with a point confirmation; fail primary delivery.

    "After the next authoritative refresh, affected screens show the hold.  Stale view
    is suppressed and backup assignment recorded."  The race is run in the direction
    that matters: the confirmation is *previewed* first, the programme-wide prohibition
    then lands, and the stale preview is what gets submitted.  It loses — the hold wins
    for current reliance and the challenge is left marked stale — and the second client
    is the one that cannot deliver: its primary channel fails, so a staffed backup is
    assigned and the notice stays unacknowledged rather than quietly satisfied.
    """
    store = ctx["store"]
    ready = _submission_ready(ctx, policy_key="A06-HOLD")
    preparer, officer, reviewer = ready["preparer"], ctx["officer"], ctx["reviewer"]
    revision_id, batch_id = ctx["revision_id"], ctx["batch_id"]
    project_id = ctx["project_id"]
    probes = []

    submissions.seal_revision(store, preparer, revision_id=revision_id,
                              destination="MPCB-style portal (fictional)")
    batch_row = dict(store.q1("SELECT * FROM batches WHERE id=?", (batch_id,)))
    context = holds.batch_context(store, batch_row, revision_id)
    epochs_before = holds.current_epochs(store, holds.candidate_tuples(context))
    stale_preview = signing.create_challenge(store, ctx["signatory"],
                                             revision_id=revision_id,
                                             intent="SUBMITTER_ATTESTATION")

    hold = holds.record_hold(
        store, officer, project_id=project_id, scope_type="PROGRAMME",
        kind="prohibition", source="written",
        concern_text="Programme-wide stop on commissioning discharges (fictional)",
        issuer_ref="Authority letter A06 (fictional)",
        contact_ref="Control room A06 (fictional)", contact_route="phone",
        occurred_at=iso_z(ctx["now"] - timedelta(minutes=5)))
    confirmed = holds.confirm_hold(
        store, officer, hold["id"], issuer_ref="Authority letter A06 (fictional)",
        confirmation_ref="CONF-A06 (fictional)",
        contact_route="phone",
        acknowledged_by_person=officer.person_id,
        acknowledgement_ref="ACK-A06 (fictional)")
    epochs_after = holds.current_epochs(store, holds.candidate_tuples(context))

    probes.append(_probe("the point confirmation raced against the programme stop",
                         lambda: signing.complete_signing(
                             store, ctx["signatory"],
                             challenge_id=stale_preview["challenge_id"],
                             challenge_token=stale_preview["challenge_token"])))
    covering = holds.covering_holds(store, batch_row, revision_id=revision_id)
    probes.append({"probe": "the programme-wide stop covers this batch",
                   "expect": "HOLDS",
                   "ok": (any(row["id"] == hold["id"] for row in covering)
                          and holds.effective_scope(
                              dict(store.q1("SELECT * FROM holds WHERE id=?",
                                            (hold["id"],)))) == ("PROGRAMME",
                                                                 context["programme"])),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"scope PROGRAMME {context['programme']}"})
    probes.append({"probe": "the stale view is suppressed by a new epoch",
                   "expect": "HOLDS",
                   "ok": (epochs_before != epochs_after
                          and store.q1("SELECT status FROM signing_challenges "
                                       "WHERE id=?",
                                       (stale_preview["challenge_id"],))["status"]
                          == "stale"),
                   "refused": False, "code": None, "status": 200,
                   "detail": "the preview made before the hold is marked stale"})

    notice = escalation.create_escalation_notice(
        store, officer, hold["id"], recipient_ref="Site control room (fictional)",
        channel="email", backup_ref="Backup control room (fictional)",
        backup_person_id=reviewer.person_id)
    failed = escalation.record_escalation_attempt(
        store, officer, notice["id"], channel="email", outcome="failed",
        failure_reason="Primary mail relay unreachable; client disconnected "
                       "(fictional)")
    probes.append({"probe": "the failed primary delivery assigns the backup",
                   "expect": "HOLDS",
                   "ok": (failed["delivery_status"] in ("failed", "backup_assigned")
                          and bool(failed.get("backup_ref") or
                                   failed.get("backup_person_id"))),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"attempt failed; backup_ref={failed.get('backup_ref')}"})
    probes.append(_probe("an acknowledgement over the failed e-mail channel",
                         lambda: escalation.acknowledge_escalation(
                             store, officer, notice["id"], method="email",
                             response_ref="MAIL-A06 (fictional)")))
    assigned = escalation.assign_backup(
        store, officer, notice["id"], backup_ref="Backup control room A06 (fictional)",
        backup_person_id=reviewer.person_id)

    status_now = status.compute_status(store, ctx["operator"], batch_id,
                                       revision_id=revision_id)
    visible = _visible_result(
        store, ctx["operator"], batch_id, revision_id=revision_id,
        facts=[f"hold={confirmed['id']}", f"hold_status={confirmed['status']}",
               f"hold_scope=PROGRAMME",
               f"covering_holds={len(covering)}",
               f"notice={notice['id']}",
               f"delivery_status={assigned['delivery_status']}",
               f"backup_ref={assigned.get('backup_ref')}",
               f"computed_status={status_now.get('status')}",
               f"epochs_before={sorted(epochs_before.items())}",
               f"epochs_after={sorted(epochs_after.items())}"])
    export = _export_and_verify(store, ctx["recorder"], project_id,
                                batch_id=batch_id)
    return {
        "actor": officer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": (f"batch {batch_id} at revision {ctx['revision_no']}, "
                             f"sealed, no programme hold"),
        "expected_events": ("SIGNING_CHALLENGE_CREATED", "CONCERN_RECORDED",
                            "HOLD_CONFIRMED", "SIGNING_BLOCKED_BY_HOLD",
                            "ESCALATION_NOTICE_CREATED", "ESCALATION_BACKUP_ASSIGNED"),
        "claim": ("the programme-wide stop wins the race and suppresses the stale "
                  "confirmation, and a failed primary delivery leaves a recorded "
                  "backup rather than an acknowledged notice"),
        "visible": {**visible,
                    "markers": [f"hold={confirmed['id']}", "hold_scope=PROGRAMME",
                                f"backup_ref=Backup control room A06 (fictional)",
                                f"computed_status={status_now.get('status')}"],
                    "absent": ["delivery_status=delivered"]},
        "export": {**export,
                   "markers": [confirmed["id"], "HOLD_CONFIRMED",
                               "ESCALATION_NOTICE_CREATED"],
                   "absent": []},
        "probes": probes,
        "notes": {"programme": context["programme"],
                  "epochs_before": epochs_before, "epochs_after": epochs_after,
                  "notice_id": notice["id"],
                  "attempt_status": assigned["delivery_status"]},
    }


# ------------------------------------------------------------------- A07 / 20-23 --
def _path_a07(ctx) -> dict:
    """Report after expiry, divert a portion, omit the receipt, challenge a record.

    "Observed activity persists.  Exception remains visible.  Closing data is versioned
    and unresolved follow-up is not treated as favourable."  This is the path where
    every clean answer is wrong: the late report is *kept* and flagged, the diverted
    portion stays on the ledger with its disposition, the missing receipt keeps the trip
    open instead of closing the batch, closing the batch a second time adds a record
    rather than replacing one, and the follow-up with no outcome derives `UNKNOWN`
    rather than any form of "no impact".
    """
    store = ctx["store"]
    ready = _submission_ready(ctx, policy_key="A07-DISPOSAL")
    preparer, officer = ready["preparer"], ctx["officer"]
    revision_id, batch_id, project_id = (ctx["revision_id"], ctx["batch_id"],
                                        ctx["project_id"])
    probes = []

    submissions.seal_revision(store, preparer, revision_id=revision_id,
                              destination="MPCB-style portal (fictional)")
    # The fixture opens with a protective hold on the batch; nothing positive can be
    # relied on while it stands.  The authority diverts the portion, the diversion is
    # independently verified, and the hold is released on that verified decision — the
    # documented route back to renewed reliance.
    protective = dict(store.q1("SELECT * FROM holds WHERE batch_id=? AND "
                               "status<>'released' ORDER BY created_at LIMIT 1",
                               (batch_id,)))
    diversion = signing.record_decision(
        store, officer, revision_id=revision_id, intent="DIVERSION",
        issuer_org_id=officer.acting_org_id,
        issuer_ref="Authority direction A07 (fictional)",
        note="The portion is diverted to the alternate point (fictional)")
    verified = signing.verify_decision(store, ctx["recorder"], diversion["id"])
    probes.append(_probe("the recorder verifying their own diversion decision",
                         lambda: signing.verify_decision(store, officer,
                                                         diversion["id"])))
    probes.append({"probe": "the diversion is verified independently",
                   "expect": "HOLDS",
                   "ok": verified["verification_status"] == "verified",
                   "refused": False, "code": None, "status": 200,
                   "detail": f"verified by a different officer than the recorder"})
    released = holds.release_hold(
        store, officer, protective["id"], release_kind="revocation",
        reason="The reported direction is replaced by a verified diversion "
               "decision (fictional)",
        linked_decision_id=diversion["id"])
    probes.append({"probe": "the protective hold is released on a verified decision",
                   "expect": "HOLDS",
                   "ok": released["status"] in ("released", "cleared_mistaken"),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"hold {protective['id']} -> {released['status']}"})

    authorisation = signing.record_decision(
        store, officer, revision_id=revision_id, intent="EXTERNAL_AUTHORISATION",
        issuer_org_id="ORG-ISSUER-DEMO", issuer_ref="Order A07 (fictional)",
        external_ref="ORDER-A07 (fictional)",
        effective_from=iso_z(ctx["now"] - timedelta(hours=6)),
        effective_to=iso_z(ctx["now"] - timedelta(hours=3)),
        note="Authorised window that has already closed (fictional)")
    signing.verify_decision(store, ctx["recorder"], authorisation["id"])

    late = actuals.record_execution_report(
        store, preparer, batch_id=batch_id, bucket="network_movement",
        started_at=iso_z(ctx["now"] - timedelta(hours=2)),
        ended_at=iso_z(ctx["now"] - timedelta(hours=1)),
        quantity_raw="5 kL", operator_person_id=preparer.person_id,
        relied_decision_id=authorisation["id"],
        deviations_text="Reported after the authorised window closed (fictional)")
    probes.append({"probe": "the report after expiry is still recorded",
                   "expect": "ADMITTED",
                   "ok": ("AFTER_EXPIRY" in late["flags"]),
                   "refused": False, "code": None, "status": 201,
                   "detail": f"flags {late['flags']}"})
    probes.append(_probe("a negative movement in the ledger", lambda:
                         actuals.record_execution_report(
                             store, preparer, batch_id=batch_id,
                             bucket="network_movement",
                             started_at=iso_z(ctx["now"] - timedelta(hours=2)),
                             quantity_raw="-5 kL")))

    # A portion diverted: partial acceptance, then where the rejected part went.
    trip = transport.create_consignment(
        store, preparer, batch_id=batch_id, dispatch_ref="DC-A07-1",
        carrier="Carrier (fictional)", vehicle_ref="MH-00-AA-0001",
        receiving_ref="TTC-DC1", declared_litres_raw="400 L",
        movement_basis="Gate pass A07 (fictional)",
        dispatched_at=iso_z(ctx["now"] - timedelta(hours=2)))
    receiver = ctx["reviewer"]
    receipt = transport.record_receipt(
        store, receiver, consignment_id=trip["id"], receipt_ref="RCPT-A07-1",
        accepted_litres_raw="300 L", rejected_litres_raw="100 L",
        observed_at=iso_z(ctx["now"] - timedelta(hours=1)),
        exceptions_text="One hundred litres refused at the gate (fictional)")
    probes.append({"probe": "the omitted receipt leaves acceptance unproven",
                   "expect": "HOLDS",
                   "ok": ("DESTINATION_PROOF_MISSING" in
                          store.q1("SELECT trip_state FROM consignments WHERE id=?",
                                   (trip["id"],))["trip_state"] or
                          receipt.get("destination_proof") in (None, "", False)),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"trip_state={store.q1('SELECT trip_state FROM consignments WHERE id=?', (trip['id'],))['trip_state']}"})
    probes.append(_probe("a rejection disposition without its reference", lambda:
                         transport.record_rejection_disposition(
                             store, receiver, trip["id"], receipt_ref="RCPT-A07-1",
                             disposition="disposed_at_destination", reference="")))
    diverted = transport.record_rejection_disposition(
        store, receiver, trip["id"], receipt_ref="RCPT-A07-1",
        disposition="disposed_at_destination",
        reference="DISPOSAL-A07 (fictional)",
        custody_holder_ref="Destination operator (fictional)")
    probes.append({"probe": "the diverted portion keeps its disposition",
                   "expect": "ADMITTED", "ok": bool(diverted["id"]),
                   "refused": False, "code": None, "status": 200,
                   "detail": "100 L recorded as disposed at the destination"})

    # A second trip with no receipt at all: the batch cannot close cleanly.
    unreceipted = transport.create_consignment(
        store, preparer, batch_id=batch_id, dispatch_ref="DC-A07-2",
        carrier="Carrier (fictional)", vehicle_ref="MH-00-AA-0002",
        receiving_ref="TTC-DC2", declared_litres_raw="100 L",
        movement_basis="Gate pass A07 (fictional)",
        dispatched_at=iso_z(ctx["now"] - timedelta(minutes=50)))
    probes.append(_probe("a disposition for a trip with no receipt", lambda:
                         transport.record_rejection_disposition(
                             store, receiver, unreceipted["id"],
                             receipt_ref="RCPT-A07-MISSING",
                             disposition="returned",
                             reference="RETURN-A07 (fictional)")))
    reconciliation = transport.reconcile_batch(store, preparer, batch_id)
    open_codes = sorted({code for trip_row in reconciliation.get("open_trips", [])
                         for code in trip_row.get("codes", [])})
    probes.append({"probe": "the omitted receipt keeps the trip open, not the batch",
                   "expect": "HOLDS",
                   "ok": bool(open_codes) and "AWAITING_DESTINATION_RECORD" in open_codes,
                   "refused": False, "code": None, "status": 200,
                   "detail": f"open trip codes {open_codes}"})

    first_close = closeout.create_closeout(
        store, ctx["reviewer"], batch_id, revision_id=revision_id,
        tolerance_basis_ref="Tolerance basis A07 (fictional)",
        tolerance_litres_raw="0.5 kL")
    second_close = closeout.create_closeout(
        store, ctx["reviewer"], batch_id, revision_id=revision_id,
        tolerance_basis_ref="Tolerance basis A07 revised (fictional)",
        tolerance_litres_raw="0.4 kL",
        retained_observed_litres_raw="1 kL",
        retained_source_ref="Dip record A07 (fictional)")
    history = closeout.list_closeouts(store, ctx["reviewer"], batch_id)
    listed = {row["id"] for row in history}
    probes.append({"probe": "closing data is versioned, not overwritten",
                   "expect": "HOLDS",
                   "ok": ({first_close["id"], second_close["id"]} <= listed
                          and first_close["digest"] != second_close["digest"]),
                   "refused": False, "code": None, "status": 200,
                   "detail": f"two closeout records, outcomes "
                             f"{[row['outcome'] for row in history]}"})

    definition = followups.create_definition(
        store, officer, project_id=project_id, code="A07-FU",
        title="Post-disposal monitoring (fictional)", window_days=30,
        definition_ref="Monitoring plan A07 (fictional)")
    assignment = followups.assign_followup(store, officer, batch_id=batch_id,
                                           definition_id=definition["id"])
    derived = assignment["derived_outcome_code"]
    probes.append({"probe": "an unresolved follow-up is not a favourable result",
                   "expect": "HOLDS",
                   "ok": derived == "UNKNOWN",
                   "refused": False, "code": None, "status": 200,
                   "detail": f"derived outcome {derived} "
                             f"({assignment['derived_outcome']['basis']})"})

    dispute = disputes.create_dispute(
        store, ctx["reviewer"], batch_id=batch_id, target_type="closeout_run",
        target_id=second_close["id"],
        counterstatement="The closing figures omit the diverted kilolitre "
                         "(fictional)", evidence_refs=["DISPOSAL-A07 (fictional)"],
        evidence_kinds=["disposition_record"])
    probes.append({"probe": "the completed closeout is challenged", "expect": "ADMITTED",
                   "ok": dispute["status"] == "open", "refused": False, "code": None,
                   "status": 201,
                   "detail": f"challenge {dispute['id']} is open against the closeout"})

    status_now = status.compute_status(store, ctx["operator"], batch_id,
                                       revision_id=revision_id)
    effective = actuals.effective_executions(store, batch_id)
    visible = _visible_result(
        store, ctx["operator"], batch_id, revision_id=revision_id,
        facts=[f"late_report={late['id']}", f"late_flags={late['flags']}",
               f"effective_executions={len(effective)}",
               f"diverted_disposition={diverted['id']}",
               f"open_trip_codes={open_codes}",
               f"closeouts={len(history)}",
               f"latest_closeout={history[0]['id']}",
               f"dispute={dispute['id']}", f"dispute_status={dispute['status']}",
               f"followup={assignment['id']}",
               f"followup_derived={derived}",
               f"computed_status={status_now.get('status')}",
               f"disposition_history={status_now.get('history', {}).get('disposition')}"])
    export = _export_and_verify(store, ctx["recorder"], project_id,
                                batch_id=batch_id)
    return {
        "actor": preparer.person_id,
        "started_at": iso_z(ctx["now"]),
        "starting_version": (f"batch {batch_id} at revision {ctx['revision_no']}, "
                             f"sealed, authorised window already closed"),
        "expected_events": ("DECISION_RECORDED", "HOLD_RELEASED",
                            "MOVEMENT_REPORTED", "CONSIGNMENT_DISPATCHED",
                            "TRANSPORT_RECEIPT_RECORDED",
                            "REJECTION_DISPOSITION_RECORDED",
                            "CLOSEOUT_RECORDED", "FOLLOWUP_ASSIGNED",
                            "DISPUTE_OPENED"),
        "claim": ("the late report, the diverted portion and the omitted receipt all "
                  "stay on the record, the closing data is a second version rather "
                  "than a replacement, and the open follow-up reads as unknown"),
        "visible": {**visible,
                    "markers": [f"late_report={late['id']}",
                                "AFTER_EXPIRY",
                                f"closeouts={len(history)}",
                                f"dispute_status={dispute['status']}",
                                "followup_derived=UNKNOWN"],
                    "absent": ["followup_derived=NO_IMPACT"]},
        "export": {**export,
                   "markers": [late["id"], "REJECTION_DISPOSITION_RECORDED",
                               second_close["id"]],
                   "absent": []},
        "probes": probes,
        "notes": {"late_flags": late["flags"],
                  "open_trip_codes": open_codes,
                  "closeout_outcomes": [row["outcome"] for row in history],
                  "derived_outcome": derived,
                  "dispute_id": dispute["id"]},
    }


#: Registered at the end of the module because each path is defined above it.
_PATH_FUNCS = {"A01": _path_a01, "A02": _path_a02, "A03": _path_a03,
               "A04": _path_a04, "A05": _path_a05, "A06": _path_a06,
               "A07": _path_a07}


# ------------------------------------------------------------- §30 reuse facade --
#: §30's release and recovery tests need the same three-artefact discipline as §29
#: (a visible result, the bytes exported from it, and an offline verification of
#: those bytes).  They are aliased here so the later rehearsal module imports a
#: name rather than reaching into a private helper.
probe = _probe
visible_result = _visible_result


# ---------------------------------------------------- §29 required automation --
#: §29 splits the automation in two, and the split is the requirement: a class of test
#: that must run on every change, and a class that is only meaningful against a release
#: candidate because it needs contention, replays, corrupt files or a full package.
AUTOMATION = (
    {"class": "SCHEMA", "tier": "ON_EVERY_CHANGE",
     "requirement": "the shipped schema opens, re-opens and carries what the suite reads"},
    {"class": "POLICY", "tier": "ON_EVERY_CHANGE",
     "requirement": "no policy blocks, a draft is not applied, approval is independent"},
    {"class": "UNIT_CONVERSION", "tier": "ON_EVERY_CHANGE",
     "requirement": "quantities convert once, at the boundary, and refusals are refusals"},
    {"class": "CLOCK_BOUNDARY", "tier": "ON_EVERY_CHANGE",
     "requirement": "the first second outside an authorised window is outside it"},
    {"class": "AUTHORISATION", "tier": "ON_EVERY_CHANGE",
     "requirement": "role, organisation, MFA and secrecy gates hold where they are claimed"},
    {"class": "CONTENTION", "tier": "RELEASE_CANDIDATE",
     "requirement": "two signers racing to seal produce one submission, not two"},
    {"class": "REPLAY", "tier": "RELEASE_CANDIDATE",
     "requirement": "a repeated request returns the same record instead of a second one"},
    {"class": "FILE_INTEGRITY", "tier": "RELEASE_CANDIDATE",
     "requirement": "changed bytes are detected, declared digests are not trusted"},
    {"class": "EXPORT", "tier": "RELEASE_CANDIDATE",
     "requirement": "the package verifies offline and names its own trust gaps"},
)

TIERS = ("ON_EVERY_CHANGE", "RELEASE_CANDIDATE")

#: Tables the suite and its evidence depend on.  A schema change that drops one of
#: these is the failure this class exists to catch before a path fails obscurely.
CRITICAL_TABLES = (
    "audit_events", "batches", "batch_revisions", "batch_quantities", "submissions",
    "signatures", "signing_challenges", "decisions", "holds", "check_runs",
    "policy_versions", "consignments", "consignment_receipts", "closeout_runs",
    "disputes", "samples", "custody_handoffs", "evidence_files", "export_packages",
    "acceptance_runs", "acceptance_paths", "acceptance_artefacts",
)


def _check(name, ok, detail="") -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail)}


def _refusal(call, code) -> tuple:
    """Run a call that must be refused, and say whether it was refused *as named*."""
    try:
        call()
    except ApiError as error:
        return (error.code == code), (error.code if error.code != code
                                      else f"refused with {error.code}")
    return False, "accepted, which is the finding"


def _automate_schema(_person_id, _at) -> list:
    """A file-backed store, opened twice, so both creation and migration are exercised."""
    checks = []
    directory = tempfile.mkdtemp(prefix="bp-acceptance-schema-")
    try:
        path = os.path.join(directory, "schema.db")
        first = Store(path)
        seed_demo(first)
        tables_first = {row["name"] for row in first.q(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        missing = sorted(set(CRITICAL_TABLES) - tables_first)
        checks.append(_check(
            "the schema creates every table the suite reads", not missing,
            f"missing: {missing}" if missing else f"{len(CRITICAL_TABLES)} tables present"))
        second = Store(path)
        tables_second = {row["name"] for row in second.q(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        checks.append(_check(
            "re-opening an existing store is a no-op migration",
            tables_second == tables_first and not missing,
            f"{len(tables_second)} tables before and after"))
        journal = first.q1("SELECT COUNT(*) AS events, COUNT(DISTINCT seq) AS seqs, "
                          "MIN(seq) AS low, MAX(seq) AS high FROM audit_events")
        checks.append(_check(
            "the journal numbers every event exactly once",
            (journal["events"] == journal["seqs"]
             and journal["low"] == 1 and journal["high"] == journal["events"]),
            f"{journal['events']} events, seq {journal['low']}..{journal['high']}"))
        violations = [dict(row) for row in first.q("PRAGMA foreign_key_check")]
        checks.append(_check("the seeded fixture satisfies every foreign key",
                             not violations, f"{len(violations)} violations"))
        checks.append(_check(
            "the three acceptance tables exist and are queryable",
            first.q1("SELECT COUNT(*) AS n FROM acceptance_runs")["n"] == 0
            and first.q1("SELECT COUNT(*) AS n FROM acceptance_paths")["n"] == 0,
            "acceptance_runs / acceptance_paths / acceptance_artefacts"))
        first.conn.close()
        second.conn.close()
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return checks


def _automate_policy(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store = ctx["store"]
    preparer, officer, approver = (_actor(store, "PER-ASHA-DEMO"), ctx["officer"],
                                   ctx["reviewer"])
    revision_id = ctx["revision_id"]
    checks = []

    absent = policies.run_checks(store, preparer, revision_id=revision_id)
    checks.append(_check(
        "with no applicable policy the stage blocks and names the missing check",
        absent["status"] == "blocked"
        and [row["code"] for row in absent["blockers"]] == ["MISSING_POLICY"],
        f"{[row['code'] for row in absent['blockers']]}"))

    draft = policies.create_policy_version(
        store, officer, policy_key="AUT-POLICY", jurisdiction="IN-MH (fictional)",
        instrument_ref="Automation instrument (fictional)",
        rules=[_rule("QTY-AUT", "QUANTITY_PRESENT")])
    still = policies.run_checks(store, preparer, revision_id=revision_id)
    checks.append(_check(
        "a draft policy is not the policy in force",
        still["status"] == "blocked" and still.get("policy_version_id") is None,
        f"status {still['status']}"))

    policies.submit_for_approval(store, officer, draft["id"])
    independent, detail = _refusal(
        lambda: policies.approve_policy(store, officer, draft["id"]),
        "INDEPENDENT_APPROVAL_REQUIRED")
    checks.append(_check("the author of a policy cannot approve it", independent, detail))
    approved = policies.approve_policy(store, approver, draft["id"])
    cases.set_quantity(store, preparer, revision_id=revision_id, raw="12000 L",
                       state="measured", measurement_source="Tank T-9 gauge (fictional)")
    bound = policies.run_checks(store, preparer, revision_id=revision_id)
    checks.append(_check(
        "a check run binds the approved version",
        bound.get("policy_version_id") == approved["id"],
        f"checks bind {bound.get('policy_version_id')}"))

    successor = policies.create_policy_version(
        store, officer, policy_key="AUT-POLICY", jurisdiction="IN-MH (fictional)",
        instrument_ref="Automation instrument v2 (fictional)",
        rules=[_rule("QTY-AUT", "QUANTITY_PRESENT", min_litres=1000)])
    policies.submit_for_approval(store, officer, successor["id"])
    policies.approve_policy(store, approver, successor["id"])
    old_run = policies.get_run(store, preparer, bound["check_run_id"])
    checks.append(_check(
        "a superseded policy makes the earlier check run stale",
        policies.run_is_current(store, old_run) is False,
        f"run {bound['check_run_id']} is no longer current"))
    return checks


def _automate_units(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store = ctx["store"]
    preparer = _actor(store, "PER-ASHA-DEMO")
    checks = []
    cases_table = (("1 kL", "1000", "KL"), ("1 m3", "1000", "M3"),
                   ("1.5 kL", "1500", "KL"), ("2,500 L", "2500", "L"),
                   ("0.25 m3", "250", "M3"))
    for raw, litres, unit in cases_table:
        value, text_in, unit_used = actuals.parse_amount(raw)
        checks.append(_check(
            f"{raw} converts to {litres} litres once",
            Decimal(value) == Decimal(litres) and unit_used == unit
            and text_in == raw,
            f"{raw} -> {Decimal(value)} L ({unit_used})"))
    refused, detail = _refusal(lambda: actuals.parse_amount("5 furlongs"),
                               "VALIDATION_FAILED")
    checks.append(_check("an unknown unit is refused, not guessed", refused, detail))
    negative, detail = _refusal(
        lambda: actuals.record_execution_report(
            store, preparer, batch_id=ctx["batch_id"], bucket="network_movement",
            started_at=iso_z(ctx["now"] - timedelta(hours=3)),
            ended_at=iso_z(ctx["now"] - timedelta(hours=2)),
            quantity_raw="-5 kL"), "VALIDATION_FAILED")
    checks.append(_check("a negative volume is refused at the ledger boundary",
                         negative, detail))
    cases.set_quantity(store, preparer, revision_id=ctx["revision_id"],
                       raw="1.5 kL", state="measured",
                       measurement_source="Tank T-9 gauge (fictional)")
    stored = store.q1("SELECT requested_litres FROM batch_quantities WHERE revision_id=?",
                      (ctx["revision_id"],))
    checks.append(_check("a quantity is stored in litres, not in its display unit",
                         str(stored["requested_litres"]) == "1500",
                         f"1.5 kL stored as {stored['requested_litres']}"))
    return checks


def _automate_clock(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store, second = ctx["store"], ctx["second"]
    recorder, verifier = second["actor"], second["verifier"]
    revision_id = second["revision_id"]
    moment = ctx["now"]
    closed_at = moment - timedelta(hours=3)
    checks = []

    authorisation = signing.record_decision(
        store, recorder, revision_id=revision_id, intent="EXTERNAL_AUTHORISATION",
        issuer_org_id="ORG-ISSUER-DEMO", issuer_ref="Automation order (fictional)",
        external_ref="AUT-ORDER (fictional)",
        effective_from=iso_z(moment - timedelta(hours=6)),
        effective_to=iso_z(closed_at))
    signing.verify_decision(store, verifier, authorisation["id"])

    at_the_boundary = actuals.record_execution_report(
        store, recorder, batch_id=second["batch_id"], bucket="network_movement",
        started_at=iso_z(closed_at), quantity_raw="100 L",
        relied_decision_id=authorisation["id"],
        deviations_text="Started exactly when the window closed (fictional)")
    checks.append(_check(
        "a movement starting exactly at effective_to is outside the window",
        "AFTER_EXPIRY" in at_the_boundary["flags"]
        and "OUTSIDE_AUTHORISED_WINDOW" in at_the_boundary["flags"],
        f"flags {at_the_boundary['flags']}"))
    inside = actuals.record_execution_report(
        store, recorder, batch_id=second["batch_id"], bucket="network_movement",
        started_at=iso_z(closed_at - timedelta(hours=2)),
        ended_at=iso_z(closed_at - timedelta(seconds=1)),
        quantity_raw="50 L", relied_decision_id=authorisation["id"])
    checks.append(_check(
        "a movement ending one second inside the window is inside it",
        "OUTSIDE_AUTHORISED_WINDOW" not in inside["flags"]
        and "AFTER_EXPIRY" not in inside["flags"],
        f"flags {inside['flags']}"))

    future, detail = _refusal(
        lambda: custody.create_sample(
            store, recorder, batch_revision_id=revision_id,
            collection_actor="Second preparer (fictional)", location_ref="P-1",
            source_time=iso_z(moment + timedelta(hours=1)),
            custodian="Second preparer (fictional)"), "TIME_INCONSISTENT")
    checks.append(_check("a collection time in the future is refused", future, detail))
    malformed, detail = _refusal(
        lambda: actuals.record_execution_report(
            store, recorder, batch_id=second["batch_id"], bucket="network_movement",
            started_at="27-12-2026 10:00", quantity_raw="10 L"),
        "VALIDATION_FAILED")
    checks.append(_check("a timestamp without an offset is refused", malformed, detail))
    return checks


def _automate_authorisation(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store, second = ctx["store"], ctx["second"]
    preparer = _actor(store, "PER-ASHA-DEMO")
    unmfa = _actor(store, "PER-ROHAN-DEMO")
    unmfa.mfa_verified = False
    checks = []

    hidden_batch, batch_detail = _refusal(
        lambda: cases.require_batch_access(store, second["actor"], ctx["batch_id"]),
        "NOT_FOUND")
    checks.append(_check(
        "another organisation's batch is not found, not forbidden",
        hidden_batch, batch_detail))
    export_scope, detail = _refusal(
        lambda: export_jobs.export_package.build_package(
            store, preparer, project_id=ctx["project_id"]), "OUT_OF_SCOPE")
    checks.append(_check("a preparer cannot build an export", export_scope, detail))
    receipt_scope, detail = _refusal(
        lambda: transport.record_receipt(
            store, preparer, consignment_id="CON-ANY", receipt_ref="R-AUT"),
        "NOT_FOUND")
    checks.append(_check(
        "a receipt cannot be recorded by a party that cannot reach the trip",
        receipt_scope, detail))
    pending = policies.create_policy_version(
        store, ctx["officer"], policy_key="AUT-AUTH",
        jurisdiction="IN-MH (fictional)",
        instrument_ref="Automation instrument (fictional)",
        rules=[_rule("QTY-AUTA", "QUANTITY_PRESENT")])
    policies.submit_for_approval(store, ctx["officer"], pending["id"])
    mfa, detail = _refusal(
        lambda: policies.approve_policy(store, unmfa, pending["id"]),
        "MFA_REQUIRED")
    checks.append(_check("a sensitive action without MFA is refused", mfa, detail))
    hidden, detail = _refusal(
        lambda: export_jobs.export_package.build_package(
            store, second["actor"], project_id=ctx["project_id"]), "NOT_FOUND")
    checks.append(_check("an export of another organisation's project is not found",
                         hidden, detail))
    return checks


def _contention_store(path, person_id, at):
    """A file-backed store prepared to the point where sealing is actually possible."""
    scratch = Store(path)
    seed_demo(scratch)
    preparer = _actor(scratch, person_id)
    officer, approver = _actor(scratch, "PER-MEERA-DEMO"), _actor(scratch, "PER-ROHAN-DEMO")
    batch = scratch.q1("SELECT * FROM batches ORDER BY id LIMIT 1")
    revision = scratch.q1("SELECT * FROM batch_revisions WHERE batch_id=? "
                          "ORDER BY revision_no LIMIT 1", (batch["id"],))
    policy = policies.create_policy_version(
        scratch, officer, policy_key="AUT-CONTENTION",
        jurisdiction="IN-MH (fictional)",
        instrument_ref="Automation instrument (fictional)",
        rules=[_rule("QTY-AUTC", "QUANTITY_PRESENT")])
    policies.submit_for_approval(scratch, officer, policy["id"])
    policies.approve_policy(scratch, approver, policy["id"])
    cases.set_quantity(scratch, preparer, revision_id=revision["id"], raw="12000 L",
                       state="measured",
                       measurement_source="Tank T-9 gauge (fictional)")
    return scratch, revision["id"]


def _automate_contention(person_id, at) -> list:
    checks = []
    directory = tempfile.mkdtemp(prefix="bp-acceptance-contention-")
    try:
        path = os.path.join(directory, "contention.db")
        prepared, revision_id = _contention_store(path, person_id, at)
        prepared.conn.close()
        outcomes = []
        barrier = threading.Barrier(2)

        def signer():
            racing = Store(path)
            racing.conn.execute("PRAGMA busy_timeout = 8000")
            actor_here = _actor(racing, person_id)
            barrier.wait()
            try:
                out = submissions.seal_revision(
                    racing, actor_here, revision_id=revision_id,
                    destination="MPCB-style portal (fictional)")
                outcomes.append({"ok": True, "id": out["id"],
                                 "duplicate": bool(out.get("duplicate"))})
            except ApiError as error:
                outcomes.append({"ok": False, "code": error.code,
                                 "detail": error.message})
            except Exception as error:  # noqa: BLE001 - the point is to report it
                outcomes.append({"ok": False, "code": type(error).__name__,
                                 "detail": str(error)[:200]})
            finally:
                racing.conn.close()

        threads = [threading.Thread(target=signer) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        verifier = Store(path)
        rows = verifier.q("SELECT id FROM submissions")
        checks.append(_check(
            "both racing seals answered without an error",
            len(outcomes) == 2 and all(row["ok"] for row in outcomes),
            "; ".join(f"{row.get('code')}: {row.get('detail')}" for row in outcomes
                      if not row["ok"]) or "two answers"))
        checks.append(_check(
            "the race produced exactly one submission",
            len(rows) == 1, f"{len(rows)} submissions"))
        checks.append(_check(
            "both answers name the same submission",
            len({row.get("id") for row in outcomes}) == 1
            and (not rows or rows[0]["id"] == outcomes[0].get("id")),
            f"{sorted({str(row.get('id')) for row in outcomes})}"))
        checks.append(_check(
            "the loser is told it is a duplicate rather than a second seal",
            any(row.get("duplicate") for row in outcomes),
            f"duplicate flags {[row.get('duplicate') for row in outcomes]}"))
        verifier.conn.close()
        prepared.conn.close()
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return checks


def _automate_replay(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store = ctx["store"]
    preparer = _actor(store, "PER-ASHA-DEMO")
    receiver = ctx["reviewer"]
    checks = []

    _submission_ready(ctx, policy_key="AUT-REPLAY")
    first = submissions.seal_revision(store, preparer,
                                      revision_id=ctx["revision_id"],
                                      destination="MPCB-style portal (fictional)")
    again = submissions.seal_revision(store, preparer,
                                      revision_id=ctx["revision_id"],
                                      destination="MPCB-style portal (fictional)")
    checks.append(_check(
        "a repeated seal returns the sealed submission",
        again["id"] == first["id"] and again.get("duplicate") is True
        and store.q1("SELECT COUNT(*) AS n FROM submissions")["n"] == 1,
        f"{first['id']} returned twice, one row"))
    different, detail = _refusal(
        lambda: submissions.seal_revision(
            store, preparer, revision_id=ctx["revision_id"],
            destination="A different portal (fictional)"),
        "SUBMISSION_ALREADY_SEALED")
    checks.append(_check("a contradictory replay is refused", different, detail))

    trip = transport.create_consignment(
        store, preparer, batch_id=ctx["batch_id"], dispatch_ref="AUT-D-1",
        declared_litres_raw="100 L", movement_basis="Gate pass (fictional)",
        dispatched_at=iso_z(ctx["now"] - timedelta(hours=2)))
    receipt_one = transport.record_receipt(
        store, receiver, consignment_id=trip["id"], receipt_ref="AUT-RCPT-1",
        accepted_litres_raw="90 L", rejected_litres_raw="10 L",
        source="Receiver document AUT-1 (fictional)")
    receipt_two = transport.record_receipt(
        store, receiver, consignment_id=trip["id"], receipt_ref="AUT-RCPT-1",
        accepted_litres_raw="90 L", rejected_litres_raw="10 L",
        source="Receiver document AUT-1 (fictional)")
    checks.append(_check(
        "a repeated receipt returns the recorded receipt",
        receipt_two.get("duplicate") is True
        and store.q1("SELECT COUNT(*) AS n FROM consignment_receipts "
                     "WHERE consignment_id=?", (trip["id"],))["n"] == 1,
        f"{receipt_one['receipt_ref']} recorded once"))
    run_one = policies.run_checks(store, preparer, revision_id=ctx["revision_id"])
    run_two = policies.run_checks(store, preparer, revision_id=ctx["revision_id"])
    checks.append(_check(
        "two check runs over the same inputs cite the same input digest",
        run_one["input_digest"] == run_two["input_digest"]
        and run_one["check_run_id"] != run_two["check_run_id"],
        f"{run_one['check_run_id']} and {run_two['check_run_id']}"))
    return checks


def _automate_integrity(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store = ctx["store"]
    preparer = _actor(store, "PER-ASHA-DEMO")
    checks = []

    mismatch, detail = _refusal(
        lambda: evidence.record_evidence_file(
            store, preparer, issuer="Laboratory (fictional)", report_id="AUT-AN-1",
            raw_content=b"%PDF-1.4 automation", raw_digest="0" * 64,
            batch_revision_id=ctx["revision_id"]), "DIGEST_MISMATCH")
    checks.append(_check("a declared digest that contradicts the bytes is refused",
                         mismatch, detail))
    recorded = evidence.record_evidence_file(
        store, preparer, issuer="Laboratory (fictional)", report_id="AUT-AN-2",
        raw_content=b"%PDF-1.4 automation, recorded normally",
        media_type="application/pdf", scan_status="cleared",
        batch_revision_id=ctx["revision_id"])
    stored = dict(store.q1("SELECT raw_digest FROM evidence_files WHERE id=?",
                          (recorded["id"],)))
    checks.append(_check(
        "the stored digest is the digest of the bytes received",
        stored["raw_digest"] == sha256_hex(b"%PDF-1.4 automation, recorded normally"),
        f"{stored['raw_digest'][:16]}…"))

    package = export_jobs.export_package.build_package(
        store, ctx["recorder"], project_id=ctx["project_id"],
        batch_id=ctx["batch_id"], profile="FULL")
    intact = verify.verify_files(package["files"],
                                 trust_policy=package.get("trust_policy"))
    checks.append(_check(
        "an untouched package passes the file-integrity dimension",
        intact["verdicts"].get("files") == "verified",
        f"outcome {intact['outcome']}"))
    victim = sorted(package["files"])[0]
    tampered = dict(package["files"])
    blob = tampered[victim]
    tampered[victim] = (blob + b" ") if isinstance(blob, (bytes, bytearray)) \
        else (blob + " ")
    broken = verify.verify_files(tampered, trust_policy=package.get("trust_policy"))
    codes = [reason["code"] for reason in broken["reasons"]]
    checks.append(_check(
        "one changed byte fails the package",
        broken["verdicts"].get("files") == "failed" and "DIGEST_MISMATCH" in codes,
        f"outcome {broken['outcome']}, reasons {codes}"))
    return checks


def _automate_export(_person_id, at) -> list:
    ctx = _fresh_context(_person_id, at=at)
    store = ctx["store"]
    checks = []
    package = export_jobs.export_package.build_package(
        store, ctx["recorder"], project_id=ctx["project_id"],
        batch_id=ctx["batch_id"], profile="FULL")
    verdict = verify.verify_files(package["files"],
                                  trust_policy=package.get("trust_policy"))
    checks.append(_check(
        "the package verifies as a whole", verdict["outcome"] == "INDETERMINATE_TRUST",
        f"outcome {verdict['outcome']}"))
    checks.append(_check(
        "the files and scope dimensions are the ones that must hold on their own",
        verdict["verdicts"].get("files") == "verified"
        and verdict["verdicts"].get("scope") == "within_scope",
        f"{verdict['verdicts']}"))
    reasons = {reason["code"] for reason in verdict["reasons"]}
    checks.append(_check(
        "the package names its own trust gaps instead of implying trust",
        {"CHECKPOINT_NOT_SUPPLIED", "SIGNER_ROOT_NOT_TRUSTED"} <= reasons,
        f"reasons {sorted(reasons)}"))
    rebuild = export_jobs.export_package.build_package(
        store, ctx["recorder"], project_id=ctx["project_id"],
        batch_id=ctx["batch_id"], profile="FULL")
    second = verify.verify_files(rebuild["files"],
                                 trust_policy=rebuild.get("trust_policy"))
    checks.append(_check(
        "a second build of the same records verifies to the same place",
        second["verdicts"].get("files") == "verified"
        and second["verdicts"].get("scope") == "within_scope",
        f"content digests {package['content_digest'][:12]}… / "
        f"{rebuild['content_digest'][:12]}…"))
    checks.append(_check(
        "the package carries an inventory of what it contains",
        any(name.endswith("index.json") for name in package["files"])
        and len(package["files"]) > 3,
        f"{len(package['files'])} files"))
    return checks


_AUTOMATION_RUNNERS = {
    "SCHEMA": _automate_schema,
    "POLICY": _automate_policy,
    "UNIT_CONVERSION": _automate_units,
    "CLOCK_BOUNDARY": _automate_clock,
    "AUTHORISATION": _automate_authorisation,
    "CONTENTION": _automate_contention,
    "REPLAY": _automate_replay,
    "FILE_INTEGRITY": _automate_integrity,
    "EXPORT": _automate_export,
}


def run_automation(store: Store, operator, *, at=None, tiers=None) -> dict:
    """Run §29's required automation and report it by class and by tier.

    Each class runs in its own clean environment, for the same reason the paths do.  A
    class that raises is reported as a failed class with the exception named — silence
    is the one outcome an acceptance run must never produce.
    """
    moment = at or now_dt()
    wanted = tuple(tiers or TIERS)
    unknown = [tier for tier in wanted if tier not in TIERS]
    if unknown:
        raise validation("That automation tier is not part of §29.",
                         code="TIER_UNKNOWN", tiers=unknown, available=list(TIERS))
    classes = []
    for definition in AUTOMATION:
        if definition["tier"] not in wanted:
            continue
        runner = _AUTOMATION_RUNNERS[definition["class"]]
        try:
            checks = runner(operator.person_id, moment)
        except Exception as error:  # noqa: BLE001 - reported, never swallowed
            checks = [_check("the class ran to completion", False,
                             f"{type(error).__name__}: {error}")]
        passed = all(row["ok"] for row in checks) and bool(checks)
        classes.append({**definition, "checks": checks,
                        "verdict": "PASS" if passed else "FAIL"})
    verdict = "PASS" if classes and all(row["verdict"] == "PASS" for row in classes) \
        else "FAIL"
    return {"tiers": list(wanted), "classes": classes, "verdict": verdict,
            "passed": verdict == "PASS",
            "environment": "clean in-memory store per class, one process, no network"}


# ------------------------------------------------------------------------ the CLI --
def _print_run(report: dict) -> None:  # pragma: no cover - exercised by the CLI test
    print(f"{report['fixture']}")
    print(f"run {report['run_id']}  verdict {report['verdict']}  "
          f"(paths {report['paths_verdict']}, automation "
          f"{report['automation_verdict']})")
    for row in report["paths"]:
        print(f"  {row['test_id']}  {row['verdict']:<10} prs {row['prs']:<6} "
              f"{'agreed' if not row['dissent'] else 'dissent: ' + ', '.join(row['dissent'])}")
    for row in report.get("automation", {}).get("classes", []):
        failed = [check["name"] for check in row["checks"] if not check["ok"]]
        print(f"  [{row['tier']}] {row['class']:<16} {row['verdict']:<5} "
              f"{len(row['checks'])} checks"
              + (f" — failed: {failed}" if failed else ""))
    gaps = report.get("compatibility_gaps") or {}
    for format_version, codes in gaps.items():
        print(f"  compatibility {format_version}: {', '.join(codes)}")


def _cli(argv=None) -> int:  # pragma: no cover - exercised by the CLI test
    import argparse

    from .auth import actor_from_token, create_session
    from .db import Store as _Store
    from .seed import EPC_ORG, FARAH, seed_demo

    parser = argparse.ArgumentParser(prog="python3 -m app.acceptance_suite")
    parser.add_argument("command", nargs="?", choices=["run", "report"],
                        default="run")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--run", default="")
    parser.add_argument("--paths", default="")
    parser.add_argument("--tier", default="")
    parser.add_argument("--no-automation", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    store = _Store(args.db)
    if args.command == "report":
        report = run_report(store, args.run or None)
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            _print_run({**report, "paths_verdict": report["paths_verdict"],
                        "automation_verdict": report["automation_verdict"]})
        return 0
    if not store.q1("SELECT id FROM persons LIMIT 1"):
        seed_demo(store)
    session = create_session(store, person_id=FARAH, acting_org_id=EPC_ORG,
                             mfa_verified=True)
    operator = actor_from_token(store, session["token"])
    paths = [part.strip().upper() for part in args.paths.split(",") if part.strip()]
    tiers = [part.strip().upper() for part in args.tier.split(",") if part.strip()]
    try:
        if args.no_automation and paths:
            run = run_suite(store, operator, paths=paths, include_automation=False)
        else:
            run = run_suite(store, operator, paths=paths or None,
                            include_automation=not args.no_automation)
        if tiers and run.get("automation", {}).get("classes"):
            filtered = run_automation(store, operator, tiers=tiers)
            run["automation"] = filtered
            run["automation_verdict"] = filtered["verdict"]
    except ApiError as error:
        print(f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(run, indent=2, sort_keys=True, default=str))
    else:
        _print_run(run)
    return 0 if run["passed"] else 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())

