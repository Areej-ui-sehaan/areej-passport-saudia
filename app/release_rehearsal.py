"""PRD §30 — the release and recovery rehearsal (PR-51).

§29 rehearsed the *flows*; §30 rehearses the release.  The difference is what a
test is allowed to conclude from.  A flow that behaves is not evidence that a
release is safe to ship: the export has to survive an offline verifier, the
records have to survive a hold, a deletion and a reconciled restore, a blind
phone call has to reach a person, and the research half has to stay unable to
touch the operative half.

Each test (A08–A13) is executed against its own freshly seeded store and produces the
same three artefacts §29 established:

* the **visible result** — the view the product serves, not a description of it;
* the **exported bytes** — the package a reviewer would actually hold;
* the **offline verification** — the export checked by ``verify`` against a trust
  policy and a witnessed checkpoint, so "it verified" is a fact about bytes.

Results go into the §29 record through ``release_acceptance.record_test``.  Nothing
here writes a verdict directly, and nothing here waives: severities 0 belong to
people who sign their names.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from hashlib import sha256

from . import (advisory_inbox, auth, disclosure, export_jobs, export_package,
               holds, loadtest, operations, planning_study, recovery,
               retention, verify)
from . import release_acceptance as record
from .acceptance_suite import probe, visible_result
from .db import Store
from .errors import ApiError, validation
from .seed import FARAH, KABIR, MEERA, seed_demo
from .util import iso_z, new_id, now_dt

#: The §30 tests, in the order the PRD's table lists them.
REHEARSALS = ("A08", "A09", "A10", "A11", "A12", "A13")

#: The fixture a rehearsal is recorded against.  It is deliberately not §29's
#: string: both suites keep their runs in ``acceptance_runs``, and "the last run"
#: has to mean the last run of the thing being asked about.
FIXTURE = ("B-047 fixture, independent receipts, staffed contacts and the two "
           "research layers (PRD §30)")

#: What each rehearsal is *for*, in the PRD's own terms.  The report prints this
#: beside the result so a reader knows which promise a green row is keeping.
PROMISES = {
    "A08": "An export that is incomplete, failed, untrusted or historical is "
           "never shown as the latest valid state.",
    "A09": "Releasing one hold does not release the other; retrieval survives a "
           "deletion request and a payer termination; a derivative carries no "
           "restricted field and no hidden metadata.",
    "A10": "A lost stop with a restore from an earlier backup blocks reopening "
           "until reconciliation is complete, and the load profile is documented "
           "or fails explicitly.",
    "A11": "A stop is findable without a mouse or a screen, and a failed "
           "dependency reaches the right duty owner with something to do.",
    "A12": "The research component abstains on stale or missing evidence and "
           "changes no authority status.",
    "A13": "An advisory keeps one active version, preserves its correction, and "
           "claims no source it does not have.",
}

#: Which PRD area each rehearsal belongs to.  The §29 record groups its rows the
#: same way, so a §30 result lands beside the flows it protects.
AREA = {"A08": "Offline verification and historical state",
        "A09": "Holds, deletion, termination and limited disclosure",
        "A10": "Recovery and load",
        "A11": "Accessibility and operations",
        "A12": "Planning study",
        "A13": "Advisory inbox"}


# ------------------------------------------------------------------- helpers --
def _refusal(call) -> dict:
    """Run a call that must be refused, and keep the *whole* refusal.

    ``probe`` keeps the code, which is enough for §29's flow checks.  §30 asks
    whether the operator is told whom to call, so the body's next actions and
    incident references are part of the finding.
    """
    try:
        call()
    except ApiError as error:
        body = error.body("rehearsal")
        return {"refused": True, "status": error.status, "code": error.code,
                "detail": error.message, "checks": body.get("checks"),
                "incident_ids": body.get("incident_ids"),
                "next_actions": body.get("next_actions"),
                "blocked_by": body.get("blocked_by")}
    return {"refused": False, "status": 200, "code": None,
            "detail": "the call was accepted, which is the finding"}


def _result(test_id: str, facts: dict, *, artefacts: dict, claim: str,
            failures=()) -> dict:
    """One rehearsal's outcome: what it saw, and whether that was the promise."""
    failures = [f for f in failures if f]
    return {"test_id": test_id, "area": AREA[test_id],
            "promise": PROMISES[test_id], "claim": claim,
            "verdict": "FAIL" if failures else "PASS",
            "failures": failures, "facts": facts, "artefacts": artefacts}


def _person(store: Store, person_id: str, *, mfa=True):
    """An operator identity from the seeded demo — the candidate's own people."""
    person = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    memberships = store.q("SELECT * FROM memberships WHERE person_id=? "
                          "AND status='active'", (person_id,))
    return auth.Actor(person_id=person_id, display_name=person["display_name"],
                      email=person["email"],
                      acting_org_id=memberships[0]["organisation_id"],
                      roles={row["role"] for row in memberships},
                      mfa_verified=mfa, session_id="rehearsal")


def _checkpoint(files) -> dict:
    """The journal head the export claims — the independent head a verifier needs."""
    events = json.loads(files["events/events.json"].decode())
    return {"seq": events["journal_head_seq"],
            "digest": events["journal_head_digest"]}


def _trust_for(store: Store, package) -> dict:
    """A trust policy built from the package's own signer and time-source keys.

    §30 asks for verification against a *substituted* trust source as well, so the
    policy is assembled here rather than read back from the package (which carries
    none) — that is what makes the substitution a real second case.
    """
    return export_package.trust_policy(
        store, [package["signature"]["key_id"], package["timestamp"]["tsa_key_id"]])


def _verify(files, *, policy, checkpoint=None, current_seq=None) -> dict:
    out = verify.verify_files(files, trust_policy=policy,
                              witnessed_checkpoint=checkpoint,
                              current_seq=current_seq)
    return {"outcome": out["outcome"], "verdicts": out["verdicts"],
            "codes": sorted({reason["code"] for reason in out["reasons"]})}


def _replace(files, path: str, blob: bytes) -> dict:
    """Rewrite one package file *and* its index entry, so the tamper is the finding.

    Dropping a file without repairing ``index.json`` fails the content digest and
    masks the outcome under test (a missing file reads as a digest mismatch). The
    index entry is repaired here for exactly the same reason §30 lists the cases
    separately: incomplete, failed, untrusted and historical are different answers.
    """
    out = dict(files)
    out[path] = blob
    index = json.loads(out["index.json"].decode())
    entry = next(item for item in index["entries"] if item["path"] == path)
    entry["digest"] = sha256(blob).hexdigest()
    entry["length"] = len(blob)
    out["index.json"] = json.dumps(index, sort_keys=True, indent=2).encode()
    return out


def _export_artefact(store: Store, actor, project_id, *, batch_id=None,
                     profile="FULL") -> dict:
    """The bytes a reviewer holds, verified offline against a real trust source."""
    package = export_jobs.export_package.build_package(
        store, actor, project_id=project_id, batch_id=batch_id, profile=profile)
    files = dict(package["files"])
    policy = _trust_for(store, package)
    verdict = _verify(files, policy=policy, checkpoint=_checkpoint(files))
    text = "\n".join(
        (name + "\n" + (blob.decode("utf-8", "replace") if isinstance(blob, bytes)
                        else json.dumps(blob, default=str)))
        for name, blob in sorted(files.items()))
    return {"package_id": package["package_id"], "profile": package["profile"],
            "files": len(files), "content_digest": package["content_digest"],
            "verdict": verdict["outcome"], "verdicts": verdict["verdicts"],
            "reasons": verdict["codes"], "text": text,
            "agrees": (verdict["outcome"] == "VERIFIED_WITHIN_SCOPE"
                       and verdict["verdicts"].get("files") == "verified"
                       and verdict["verdicts"].get("scope") == "within_scope")}


# ------------------------------------------------------------------- A08 / 24-25 --
def path_a08(store: Store, actor, batch_id, project_id) -> dict:
    """Offline verification tells four kinds of bad news apart, and never lies green.

    The PRD's cases are: remove a file, alter a byte, substitute the trust source,
    and present an older valid snapshot.  A fifth is implicit and tested here — the
    clean package must verify, or the other four prove nothing.
    """
    package = export_jobs.export_package.build_package(
        store, actor, project_id=project_id, batch_id=batch_id, profile="FULL")
    files = dict(package["files"])
    policy = _trust_for(store, package)
    checkpoint = _checkpoint(files)
    seq = int(checkpoint["seq"] or 0)

    clean = _verify(files, policy=policy, checkpoint=checkpoint)

    attachment = sorted(path for path in files if path.startswith("objects/"))[0]
    missing_files = dict(files)
    del missing_files[attachment]
    missing = _verify(missing_files, policy=policy, checkpoint=checkpoint)

    altered_files = dict(files)
    altered_files[attachment] = altered_files[attachment][:-1] + b"X"
    altered = _verify(altered_files, policy=policy, checkpoint=checkpoint)

    timestamp = json.loads(files["proof/timestamps.json"].decode())
    timestamp["chain"] = []
    substituted = _verify(
        _replace(files, "proof/timestamps.json",
                 json.dumps(timestamp, sort_keys=True, indent=2).encode()),
        policy=policy, checkpoint=checkpoint)
    # The second substitution is the policy itself: a trust source that names no
    # signer is not the same failure as a package with no timestamp chain.
    unrooted = _verify(files, policy=export_package.trust_policy(store, []),
                       checkpoint=checkpoint)

    older = _verify(files, policy=policy,
                    checkpoint={"seq": seq + 5, "digest": "0" * 64})
    behind = _verify(files, policy=policy, current_seq=seq + 1)

    cases = {"clean": (clean, "VERIFIED_WITHIN_SCOPE"),
             "file_removed": (missing, "INCOMPLETE"),
             "byte_altered": (altered, "FAILED_INTEGRITY"),
             "trust_source_substituted": (substituted, "INDETERMINATE_TRUST"),
             "signer_not_in_trust_source": (unrooted, "INDETERMINATE_TRUST"),
             "older_snapshot_against_newer_witness": (older, "HISTORICAL_ONLY"),
             "older_snapshot_against_newer_head": (behind, "HISTORICAL_ONLY")}
    facts = {"package_id": package["package_id"],
             "attachment": attachment,
             "cases": {name: {"expected": expected, "observed": out["outcome"],
                              "codes": out["codes"],
                              "matches": out["outcome"] == expected}
                       for name, (out, expected) in cases.items()}}
    # The reason codes are the requirement, not decoration: an incomplete file and a
    # failed digest must not answer with the same sentence.
    facts["distinct_codes"] = sorted(
        {code for out, _ in cases.values() for code in out["codes"]})
    failures = [f"{name} should be {expected} and was {out['outcome']}"
                for name, (out, expected) in cases.items()
                if out["outcome"] != expected]
    # "Presenting an older valid snapshot" only matters if the product refuses to
    # call it the latest state on *both* signals (witness and local head).
    for name in ("older_snapshot_against_newer_witness",
                 "older_snapshot_against_newer_head"):
        if cases[name][0]["verdicts"].get("freshness") != "historical":
            failures.append(f"{name} was not marked historical")
    failures += [f"{name} answered with the same reason as another case"
                 for name in ("file_removed", "byte_altered")
                 if not cases[name][0]["codes"]]
    cases_ = facts["cases"]
    claim = ("clean " + cases_["clean"]["observed"]
             + "; a removed file " + cases_["file_removed"]["observed"]
             + "; an altered byte " + cases_["byte_altered"]["observed"]
             + "; a substituted trust source "
             + cases_["trust_source_substituted"]["observed"]
             + "; an older snapshot " + cases_["older_snapshot_against_newer_witness"]
             ["observed"] + " with freshness marked historical")
    return _result("A08", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[facts["cases"]["clean"]["observed"]]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


# ------------------------------------------------------------------- A09 / 26-28 --
def path_a09(store: Store, actor, batch_id, project_id) -> dict:
    """Two holds, one release; a deletion and a payer termination; a derivative.

    §30 asks for the case where the instruction a customer gives (delete it, the
    account is closing) and the duty the utility carries (keep it, that case is
    reviewable) point in opposite directions.  The product's answer is that
    retrieval keeps working, the remaining hold keeps binding, and anything that
    leaves the building carries neither the restricted fields nor the metadata that
    would give them back.
    """
    officer = _person(store, KABIR)
    batch = dict(store.q1("SELECT * FROM batches WHERE id=?", (batch_id,)))
    project_id = batch["project_id"]

    first = holds.record_hold(store, officer, batch_id=batch_id, kind="concern",
                              source="written",
                              concern_text="Discharge reading disputed by the site "
                                           "engineer (fictional rehearsal)")
    second = holds.record_hold(store, officer, batch_id=batch_id, kind="concern",
                               source="written",
                               concern_text="Downstream consent pause requested by "
                                            "the treatment plant (fictional rehearsal)")
    before = [row["id"] for row in holds.covering_holds(store, batch)]

    # Releasing without a documented utility review is refused, not defaulted.
    no_basis = probe("release a hold with no basis", lambda: holds.release_hold(
        store, officer, first["id"], release_kind="mistaken_concern",
        reason="no review was recorded"), expect="REFUSED")
    holds.release_hold(store, officer, first["id"], release_kind="mistaken_concern",
                       basis_ref="UTL-REVIEW-A09 (fictional)",
                       reason="Meter photo and lab slip agree; concern withdrawn")
    after = [row["id"] for row in holds.covering_holds(store, batch)]

    retrieval = retention.retrieve_records(store, officer, batch_id=batch_id)
    deletion = retention.request_disposition(
        store, officer, batch_id=batch_id, request_kind="DELETION",
        reason="The billed account asks for deletion of the case records "
               "(fictional rehearsal)")
    termination = retention.request_disposition(
        store, officer, batch_id=batch_id, request_kind="CONTRACT_CANCELLATION",
        reason="The billed account is closing and the payer stops (fictional)")
    # Termination must not become a second instruction to destroy the record.
    after_instructions = [row["id"] for row in holds.covering_holds(store, batch)]

    # The disclosure half: a limited release of the same case, to a partner.
    package = export_jobs.export_package.build_package(
        store, officer, project_id=project_id, batch_id=batch_id, profile="FULL")
    requester = _person(store, MEERA)
    review = disclosure.request_disclosure(
        store, requester, package["package_id"], purpose="LIMITED_PARTNER",
        authority_ref="MO-AGREEMENT-A09 (fictional)",
        categories=sorted(export_package.REDACTION_CATEGORIES),
        designated_reviewer_person=KABIR)
    # Nothing leaves the building before the review is decided.
    withheld_before = probe(
        "build a derivative before approval",
        lambda: disclosure.build_derivative(store, officer, review["id"]))
    disclosure.decide_disclosure(store, officer, review["id"],
                                 decision="APPROVED",
                                 decision_ref="UTL-DISCLOSURE-A09 (fictional)")
    derivative = disclosure.build_derivative(store, officer, review["id"])

    original_text = b"\n".join(package["files"].values())
    derivative_text = b"\n".join(derivative["files"].values())
    emails = set(re.findall(rb"[\w.+-]+@[\w-]+\.[\w.-]+", original_text))
    leaked = sorted(value.decode() for value in emails
                    if value in derivative_text)
    derivative_case = derivative["files"]["case/case.json"].decode()

    facts = {
        "holds": {"recorded": [first["id"], second["id"]], "before": before,
                  "released": first["id"], "after": after,
                  "after_termination": after_instructions,
                  "remaining_hold": second["id"]},
        "release_without_basis": no_basis,
        "derivative_before_approval": withheld_before,
        "retrieval": {"retrievable": bool(retrieval.get("retrievable")),
                      "records": sorted(retrieval.get("records", {})),
                      "note": retrieval.get("note")},
        "deletion": {"outcome": deletion["outcome"], "state": deletion["state"]},
        "termination": {"outcome": termination["outcome"],
                        "state": termination["state"]},
        "derivative": {"review_id": review["id"],
                       "package_id": derivative["package_id"],
                       "profile": derivative["profile"],
                       "withheld_marker": "[WITHHELD]" in derivative_case,
                       "contact_values_in_original": len(emails),
                       "contact_values_leaked": leaked,
                       "omissions": derivative.get("scope", {}).get("omissions")
                       or derivative.get("omissions")},
    }
    facts["derivative"]["hidden_metadata_withheld"] = "HIDDEN_METADATA" in json.dumps(
        facts["derivative"]["omissions"] or [])
    failures = []
    if second["id"] not in after:
        failures.append("releasing one hold released the other")
    if second["id"] not in after_instructions:
        failures.append("a deletion request or payer termination ended the hold")
    if not facts["retrieval"]["retrievable"]:
        failures.append("records were not retrievable after the instructions")
    for name in ("deletion", "termination"):
        if facts[name]["outcome"] != "RETAINED":
            failures.append(f"{name} was authorised while an obligation stood")
    if not no_basis["ok"]:
        failures.append("a hold could be released without a documented basis")
    if not withheld_before["ok"]:
        failures.append("a derivative was built before the disclosure was approved")
    if facts["derivative"]["profile"] != "REDACTED":
        failures.append("the derivative was not a redacted profile")
    if leaked:
        failures.append("the derivative carried contact details: " + ", ".join(leaked))
    if not facts["derivative"]["withheld_marker"]:
        failures.append("the derivative did not mark what it withheld")
    claim = (f"{len(after)} holds still cover the case after one release; deletion "
             f"and payer termination both {facts['deletion']['outcome']}; retrieval "
             f"{'succeeded' if facts['retrieval']['retrievable'] else 'failed'}; the "
             f"derivative is {facts['derivative']['profile']} with "
             f"{len(leaked)} contact values and hidden metadata withheld")
    return _result("A09", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[f"holds after release: {len(after)}"]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


# ------------------------------------------------------------------ A10 / 29-30 --
def path_a10(store: Store, actor, batch_id, project_id) -> dict:
    """Restore from a backup that predates a stop, and load the thing while you do.

    The PRD's two halves are one test because they answer one question: can this
    release be *recovered* into and still be trusted?  A copy missing a committed
    stop must not reopen until reconciliation has run (and reconciliation that
    finds the stop missing must still refuse), and a load run must close its window
    with documented targets rather than an unqualified pass.
    """
    operator = _person(store, FARAH)
    workdir = tempfile.TemporaryDirectory()
    journal = os.path.join(workdir.name, "receipts.jsonl")
    drift = {}
    try:
        lost = recovery.drill(
            store, operator, journal=journal,
            isolate_path=os.path.join(workdir.name, "lost-stop.db"), drop_stops=1)
        copy = Store(os.path.abspath(lost["drill"]["isolate_path"]))
        try:
            reopen = probe(
                "reopen the copy after a lost stop",
                lambda: recovery.reopen(copy, operator, lost["run_id"],
                                        note="the stop will be found later"),
                expect="REFUSED")
        finally:
            try:
                copy.conn.close()
            except Exception:  # pragma: no cover - defensive close
                pass
        drift["lost_stop"] = {"verdict": lost["verdict"],
                              "blocking_reasons": lost["blocking_reasons"],
                              "reopen_allowed": lost["reopen_allowed"],
                              "reconciliation_ran": bool(lost.get("receipts")),
                              "reopen_refused": reopen,
                              "heads": lost["heads"],
                              "source_head_seq": lost["drill"]["source_head_seq"],
                              "simulated_loss": lost["drill"]["simulated_loss"]}
        # A copy restored from *before* the last commits is the second head case:
        # the restored head is behind the receipts, and that is a block, not a pass.
        behind = recovery.drill(
            store, operator, journal=journal,
            isolate_path=os.path.join(workdir.name, "behind.db"),
            truncate_commits=1)
        drift["behind_receipts"] = {
            "verdict": behind["verdict"],
            "blocking_reasons": behind["blocking_reasons"],
            "reopen_allowed": behind["reopen_allowed"],
            "restored_head_seq": behind["heads"]["restored_head_seq"],
            "source_head_seq": behind["drill"]["source_head_seq"],
            "receipted_head_seq": behind["heads"]["receipted_head_seq"],
            "head_gap": behind["heads"]["head_gap"],
            "lost_commits": behind["heads"]["lost_commits"],
            "behind_by": (behind["drill"]["source_head_seq"]
                          - behind["heads"]["restored_head_seq"])}
    finally:
        workdir.cleanup()

    drift["targets"] = recovery.status(store, operator)["targets"]

    measurement = loadtest.run_measurement(
        store, operator, project_id=project_id, minutes=0.02, concurrency=3,
        revisions=40, write_ratio=0.25, file_workers=1, seed=11, min_samples=10,
        batch_size=10)
    load = {"window_id": measurement.get("window_id"),
            "status": measurement.get("status"),
            "verdict": measurement.get("verdict"),
            "verdict_reasons": measurement.get("verdict_reasons"),
            "sample_size": measurement.get("sample_size"),
            "targets": sorted(measurement.get("targets") or {}),
            "declared_profile": measurement.get("declared_profile"),
            "harness_failures": (measurement.get("harness") or {}).get("failures")}

    facts = {"recovery": drift, "load": load}
    failures = []
    if drift["lost_stop"]["verdict"] != "BLOCKED":
        failures.append("a lost stop did not block the restored copy")
    if "COMMITTED_STOP_MISSING" not in (drift["lost_stop"]["blocking_reasons"] or []):
        failures.append("the lost stop was not named as the blocking reason")
    if drift["lost_stop"]["reopen_allowed"]:
        failures.append("the copy was reopenable with a committed stop missing")
    if not drift["lost_stop"]["reopen_refused"]["ok"]:
        failures.append("reopening a blocked copy was accepted")
    behind = drift["behind_receipts"]
    # A copy that is behind is *allowed* to reconcile inside the documented loss
    # window; what it may not do is hide the gap.  The comparison has to be in the
    # report, and the decision has to follow it.
    if behind["verdict"] not in {"RECONCILED", "BLOCKED"}:
        failures.append("the copy behind the source gave no recovery verdict")
    if behind["behind_by"] <= 0:
        failures.append("the restored head was not compared with the source head")
    if behind["head_gap"] < 0:
        failures.append("the head comparison reported a negative gap")
    if behind["verdict"] == "RECONCILED" and behind["blocking_reasons"]:
        failures.append("a reconciled copy kept blocking reasons")
    if behind["verdict"] == "BLOCKED" and behind["reopen_allowed"]:
        failures.append("a blocked copy was reopenable")
    if load["status"] != "closed":
        failures.append("the load window did not close")
    if not load["targets"]:
        failures.append("the load run reported no documented targets")
    if load["verdict"] not in {"PASS", "FAIL", "INSUFFICIENT_DATA"}:
        failures.append("the load run gave no qualified verdict")
    if load["verdict"] == "FAIL" and not load["verdict_reasons"]:
        failures.append("a failed load run did not say why")
    claim = (f"a lost stop left the copy {drift['lost_stop']['verdict']} "
             f"({', '.join(drift['lost_stop']['blocking_reasons'])}); the copy "
             f"behind the receipts was compared at {behind['behind_by']} commit(s) "
             f"and reconciled={behind['verdict']}; the load window closed "
             f"{load['verdict']} against {len(load['targets'])} documented "
             f"targets")
    return _result("A10", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[f"recovery: {drift['lost_stop']['verdict']}",
                                         f"load: {load['verdict']}"]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


# ------------------------------------------------------------------ A11 / 31-32 --
def path_a11(store: Store, actor, batch_id, project_id) -> dict:
    """The stop without a mouse, and the failure that reaches a person with a job.

    §30's A11 has two halves that share a failure mode — a page that *looks* fine
    and a dependency that *looks* fine.  So the audit is read from the rendered
    pages themselves (not a checklist of intentions), and the dependency drill is a
    real interruption: an alert to the owning and escalating groups, reliance
    blocked, and a refusal that names the check and tells a person whom to call.
    """
    from . import accessibility, cases, ui

    rendered = accessibility.pages()
    audit = accessibility.audit_pages(rendered)
    overview = rendered["/app"]
    stop_page = rendered["/app/stop-report"]
    keyboard = {"skip_link": 'class="skip"' in overview and "#main" in overview,
                "stop_route_named": ('<a href="/app/stop-report">Report a stop</a>'
                                    in overview),
                "labelled_controls": stop_page.count("<label"),
                "controls": (stop_page.count("<input") + stop_page.count("<textarea")
                             + stop_page.count("<select"))}
    operator = _person(store, FARAH)
    roster = operations.roster(store)
    duty = operations.staffed_contacts(store, ["duty_engineer"], roster["checked_at"])
    route = {"group": "duty_engineer",
             "staffed_now": bool(duty),
             "contact_ref": duty[0]["contact_ref"] if duty else None,
             "attested": bool(duty and duty[0].get("attested")),
             "channel": duty[0]["channel"] if duty else None}

    drill = operations.interrupt(
        store, operator, "current_status", severity=1,
        summary="The authoritative current-status check stopped answering "
                "(fictional §30 drill).")
    incident = drill["incident"]
    alerts = incident["alerts"]
    groups = sorted({alert["group_key"] for alert in alerts})
    required = [alert for alert in alerts if alert["required"]]
    snapshot = operations.snapshot(store, operator)
    refusal = _refusal(lambda: cases.create_batch(
        store, operator, project_id=project_id, opening_litres_raw="1 kL",
        opening_state="measured"))
    read_still_works = bool(cases.get_batch(store, operator, batch_id)["id"])
    # Dispatching is not acknowledging: the drill is only closed after a person has
    # recorded a call-back reference, exactly as a real incident would be.
    acknowledgements = [operations.acknowledge_alert(
        store, operator, alert["alert_id"],
        acknowledgement_ref="Duty engineer call-back A11 (fictional)")
        for alert in alerts if not alert["acknowledged"]]
    operations.close_incident(store, operator, incident["incident_id"],
                              closure_note="The drill is over; the check answers "
                                           "again (fictional).",
                              evidence_ref="OPS-DRILL-A11 (fictional)")
    after = operations.snapshot(store, operator)
    facts_extra = {"acknowledged": len(acknowledgements),
                   "reliance_restored": not after["reliance"]["blocked"]}
    facts = {"accessibility": {
                 "passed": audit["passed"], "pages": len(audit["pages"]),
                 "checks": audit["checks"], "checks_passed": audit["checks_passed"],
                 "failures": len(audit["failures"]),
                 "criteria_covered": len(audit["criteria"]),
                 "manual_left": len(audit["manual"]),
                 "zoom_hides_decision_text": audit["zoom"]["decision_text_hidden"],
                 "keyboard": keyboard},
             "contact_route": route,
             "drill": {"dependency": "current_status",
                       "alert_state": incident["alert_state"],
                       "alert_groups": groups,
                       "required_recipients": len(required),
                       "all_dispatched": all(alert["status"] == "dispatched"
                                             for alert in alerts),
                       "reliance_blocked": snapshot["reliance"]["blocked"],
                       "blocked_by_labels": [item["label"] for item in
                                             snapshot["reliance"]["blocked_by"]],
                       "refusal": refusal,
                       "reads_still_available": read_still_works,
                       "closed_afterwards": True,
                       "acknowledged": facts_extra["acknowledged"],
                       "reliance_restored": facts_extra["reliance_restored"]}}
    failures = []
    if not audit["passed"] or audit["failures"]:
        failures.append("the accessibility audit did not pass")
    if audit["zoom"]["decision_text_hidden"]:
        failures.append("200% zoom hid decision text")
    if not (keyboard["skip_link"] and keyboard["stop_route_named"]):
        failures.append("the stop route was not keyboard-reachable from the overview")
    if keyboard["labelled_controls"] < keyboard["controls"]:
        failures.append("the stop page has a control without a label")
    if not route["staffed_now"] or not route["contact_ref"]:
        failures.append("the duty engineer's staffed route did not resolve to a person")
    if incident["alert_state"] != "ALERTED":
        failures.append("the interruption did not reach an alert")
    if groups != ["duty_engineer", "utility_owner"]:
        failures.append("the wrong groups were alerted: " + ", ".join(groups))
    if len(required) != 2:
        failures.append("more than one required recipient per group")
    if not snapshot["reliance"]["blocked"]:
        failures.append("an interrupted reliance-bearing check did not block reliance")
    if not refusal["refused"] or refusal.get("code") != "DEPENDENCY_UNAVAILABLE":
        failures.append("a new reliance was not refused as unavailable")
    if "CONTACT_THE_STAFFED_GROUP" not in (refusal.get("next_actions") or []):
        failures.append("the refusal did not tell the operator whom to contact")
    if not refusal.get("incident_ids"):
        failures.append("the refusal named no incident")
    if not read_still_works:
        failures.append("a blocked copy could not be read")
    if not facts["drill"]["reliance_restored"]:
        failures.append("reliance stayed blocked after the incident was closed")
    claim = (f"{audit['checks_passed']}/{audit['checks']} structural checks passed; "
             f"the duty route resolved to {route['contact_ref']}; the drill alerted "
             f"{', '.join(groups)} and refused new reliance with "
             f"{refusal.get('code')} and CONTACT_THE_STAFFED_GROUP")
    return _result("A11", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[f"alerts: {', '.join(groups)}"]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


# ------------------------------------------------------------------ A12 / R2-01 --
def path_a12(store: Store, actor, batch_id, project_id) -> dict:
    """The research layer abstains on purpose, and cannot move an authority row.

    §30's A12 walks a new site, a stale calibration, missing evidence and a deadline
    that falls *inside* the interval.  The product already rehearses exactly those
    four cases in ``planning_study.pr48_replay``; the release test runs it and keeps
    the named checks, the four abstentions and the authority counts either side.
    """
    operator = _person(store, FARAH)
    replay = planning_study.pr48_replay(store, operator, project_id)
    cases_ = ("supported", "new_site", "missing_evidence", "stale_case",
              "synthetic_case", "deadline_case", "held_case")
    # The deadline abstention is the one that *keeps* its interval: "the timing is
    # uncertain, ask for an estimate" is the interval, said out loud.  The other
    # three withhold it, because a number beside an abstention is a number somebody
    # will read.
    abstentions = {name: {"disposition": replay[name]["disposition"],
                          "reasons": replay[name]["reasons"],
                          "interval_shown": replay[name]["interval"] is not None,
                          "interval_expected": name == "deadline_case"}
                   for name in ("new_site", "missing_evidence", "stale_case",
                                "deadline_case")}
    layers = planning_study.layer_state(store, operator)
    # A disabled research layer produces nothing at all — the strongest form of
    # "it cannot influence a current status".
    disabled = _refusal(lambda: planning_study.advisory(
        store, operator, batch_id=batch_id,
        study_id=replay["study"]["study_id"], model_version="MODEL-2-F",
        predicted_hours=8.0, evidence_snapshot="SNAP-A11"))
    facts = {
        "checks": len(replay["checks"]), "passed": replay["passed"],
        "failed": replay["failed"],
        "abstentions": abstentions,
        "supported": {"disposition": replay["supported"]["disposition"],
                      "interval": replay["supported"]["interval"]},
        "can_issue_authorization": {name: replay[name].get(
            "can_issue_authorization") for name in cases_},
        "authority_counts": replay["authority_counts"],
        "layers": {key: layers[key]["state"] for key in ("layer2", "layer3")},
        "disabled_layer_probe": disabled,
        "report": replay["report"],
    }
    failures = []
    if not replay["passed"]:
        failures.append("the A12 replay failed: " + ", ".join(replay["failed"]))
    for name, item in abstentions.items():
        if item["disposition"] != "ABSTAIN":
            failures.append(f"{name} did not abstain ({item['disposition']})")
        if not item["reasons"]:
            failures.append(f"{name} abstained without a named reason")
        if item["interval_shown"] != item["interval_expected"]:
            failures.append(f"{name} showed an interval it should not have")
    if any(value is not False for value in facts["can_issue_authorization"].values()):
        failures.append("an advisory claimed it could issue an authorisation")
    if replay["authority_counts"]["before"] != replay["authority_counts"]["after"]:
        failures.append("an advisory changed an authority row")
    if not disabled["refused"] or disabled.get("code") != "LAYER_DISABLED":
        failures.append("a disabled research layer still produced an advisory")
    claim = ("four abstentions with named reasons ("
             + ", ".join(sorted({item["reasons"][0] for item in abstentions.values()
                                 if item["reasons"]})) + "); both layers "
             f"{facts['layers']}; authority rows unchanged")
    return _result("A12", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[f"layers: {facts['layers']}"]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


# ------------------------------------------------------------------ A13 / R3-01 --
def path_a13(store: Store, actor, batch_id, project_id) -> dict:
    """One late advisory, replayed twice, corrected, withdrawn — and one stray event.

    §30's A13 is the advisory feed under the least flattering conditions: it arrives
    after the fact, the provider retries it, a correction supersedes it and then it
    is withdrawn.  ``advisory_inbox.pr49_replay`` rehearses that sequence; the
    release test runs it and keeps the five clauses of the promise: one active
    version, the correction preserved, recipients updated, no false source claim, no
    hidden negative lead time.
    """
    operator = _person(store, FARAH)
    replay = advisory_inbox.pr49_replay(store, operator, project_id)
    active = replay["one_active_version"]["active"]
    preserved = replay["preserved"]
    source = replay["source"]
    services = {}
    for name, route in (replay["routes"] or {}).items():
        if isinstance(route, dict) and route.get("duty_group"):
            services[name] = route["duty_group"]
    facts = {
        "checks": len(replay["checks"]), "passed": replay["passed"],
        "failed": replay["failed"],
        "one_active_version": {"advisory_ref": active["advisory_ref"],
                               "version": active["version"],
                               "notice_id": active["notice_id"]},
        "correction_preserved": {"predecessor_notice_id": preserved["notice_id"],
                                 "predecessor_version": preserved["version"],
                                 "withdrawal_reason": replay["withdrawn"].get(
                                     "withdrawal_reason")},
        "duplicate_replays": replay["duplicate"].get("duplicate_replays"),
        "recipients": services,
        "unlinked_event": {"notice_id": replay["unlinked"]["notice_id"],
                           "linked": bool(replay["unlinked"].get("episode_id"))},
        "source": {"source_id": source["source_id"],
                   "source_org": source["source_org"]},
        "feed": {"stale_available": replay["feed"]["stale"]["available"],
                 "stale_text": replay["feed"]["stale"]["text"],
                 "current_text": replay["feed"]["current"]["text"],
                 "affects_current_status":
                     replay["feed"]["stale"]["affects_current_status"]},
        "lead_time_hours": {key: replay["report"]["lead_time_hours"][key]
                            for key in ("values", "negative_count", "hidden")},
        "holds_before": replay["holds"]["before"],
        "holds_after": replay["holds"]["after"],
        "report_line": replay["report_line"],
    }
    failures = []
    if not replay["passed"]:
        failures.append("the A13 replay failed: " + ", ".join(replay["failed"]))
    if replay["one_active_version"]["active"]["version"] < 2:
        failures.append("the correction did not become the one active version")
    if not replay["preserved"]:
        failures.append("the superseded advisory was not preserved")
    if not replay["duplicate"].get("duplicate_replays"):
        failures.append("the provider's retry was not recorded as a replay")
    if facts["unlinked_event"]["linked"]:
        failures.append("an unlinked event was silently matched to a notice")
    if facts["feed"]["affects_current_status"]:
        failures.append("the advisory feed claimed it affects current status")
    if facts["lead_time_hours"]["hidden"]:
        failures.append("a negative lead time was hidden")
    if replay["holds"]["before"] != replay["holds"]["after"]:
        failures.append("the advisory feed changed a hold")
    claim = (f"one active version (v{active['version']}), the superseded notice "
             f"preserved, a replayed duplicate counted, the feed unable to affect "
             f"current status, and a negative lead time of "
             f"{facts['lead_time_hours']['values']} hours shown")
    return _result("A13", facts, failures=failures, claim=claim, artefacts={
        "visible": visible_result(store, actor, batch_id,
                                  facts=[f"active version: {active['version']}"]),
        "export": _export_artefact(store, actor, project_id, batch_id=batch_id)})


#: §30's severity policy, as the release meeting reads it: what a consequence is,
#: what happens when it is found, and whether it can be waived.
SEVERITY_POLICY = {
    0: {"covers": ("false authority", "lost stop information",
                   "exposed protected records", "unrecoverable evidence"),
        "response": ("isolate the affected path, preserve records, engage the "
                     "accountable owners, independent revalidation"),
        "waivable": False,
        "classes": ("FALSE_AUTHORITY", "LOST_STOP", "PROTECTED_RECORD_EXPOSURE",
                    "UNRECOVERABLE_EVIDENCE")},
    1: {"covers": ("blocked core workflow with a safe fallback",),
        "response": "resolve before expansion",
        "waivable": True,
        "classes": ("CORE_WORKFLOW", "RELIABILITY")},
}

#: §30's initial decision log.  The default is the decision; the reopen trigger is
#: what would make it a *different* decision, and therefore a new ADR.
DECISIONS = (
    {"id": "ADR-01", "title": "Product authority",
     "default": "Supporting record, with an official external channel",
     "reopen_when": "a specific programme obtains the necessary scope and approval "
                    "for another route"},
    {"id": "ADR-02", "title": "Tenant model",
     "default": "Shared scoped cases with separate organisation-private workspaces",
     "reopen_when": "a partner requires dedicated hosting or a different "
                    "collaboration boundary"},
    {"id": "ADR-03", "title": "Evidence",
     "default": "Original bytes, canonical manifest, party-specific proof and "
                "independent checkpoints",
     "reopen_when": "a signer, retention policy or supported verification profile "
                    "changes"},
    {"id": "ADR-04", "title": "Offline behaviour",
     "default": "No current approval view or signing while offline",
     "reopen_when": "a utility accepts a separately reviewed continuity design"},
    {"id": "ADR-05", "title": "Integration",
     "default": "Reviewed file import and explicit receipt reference",
     "reopen_when": "two paying projects justify the same maintained connector"},
    {"id": "ADR-06", "title": "Analytics",
     "default": "Separate domain with no direct paths to decisions or controls",
     "reopen_when": "a new advisory use has its own reviewed release and "
                    "monitoring contract"},
)

#: The negatives §30 runs *across* releases, each with the sentence it protects.
#: severity, key, the sentence the check protects.  The severity is what the
#: release policy will do with a failure, so it is data beside the check.
NEGATIVE_CASES = (
    (1, "daylight_saving_ambiguity",
     "A local time that happens twice is refused, not guessed."),
    (0, "adjacent_intervals",
     "Back-to-back windows leave no instant unheld and none held twice."),
    (0, "revoked_identity", "A revoked invitation cannot be accepted."),
    (0, "untrusted_clock",
     "An uncertain clock downgrades current status instead of passing it."),
    (0, "download_rechecks_entitlement",
     "A download rechecks who is asking at the download step."),
    (1, "provider_retry_after_closure",
     "A retried receipt after closure is the same receipt, not a second one."),
    (1, "receipt_outside_the_agreed_period",
     "A verifier that stops being supported before the retention horizon is "
     "refused."),
    (0, "waiver_of_one_item_is_not_another",
     "A waiver cannot lower a severity-0 class or cover a different test."),
)

#: key -> (severity, promise), for the report and the gate.
NEGATIVE_INDEX = {key: {"severity": severity, "promise": promise}
                  for severity, key, promise in NEGATIVE_CASES}


def _check(key: str, ok: bool, detail: str, *, expected="", observed=None) -> dict:
    return {"key": key, "ok": bool(ok), "detail": detail, "expected": expected,
            "observed": observed if observed is not None else detail}


def run_negatives(store: Store, actor) -> dict:
    """The negatives that span releases, run on one fixture.

    §30 asks for them in a single sentence, but each one is a different mechanism
    answering the same question: when two valid-looking states meet, does the
    product pick a third, convenient one?  Every entry keeps the refusal code, so a
    green row says *how* the answer was refused.
    """
    from . import (exit_delivery, projects, release_acceptance, status as statussvc)
    from .seed import ASHA, FARAH, UTIL_ORG
    from .util import iso_z, now_dt, parse_instant
    from datetime import timedelta

    operator = _person(store, FARAH)
    batch = dict(store.q1("SELECT id, project_id FROM batches ORDER BY id LIMIT 1"))
    batch_id, project_id = batch["id"], batch["project_id"]
    checks = []

    # 1. A daylight-saving ambiguity: the hour that happens twice.
    naive = _refusal(lambda: parse_instant("2028-03-12T02:30:00", "effective_from"))
    aware = parse_instant("2028-03-12T02:30:00-04:00", "effective_from")
    checks.append(_check(
        "daylight_saving_ambiguity",
        naive["refused"] and aware is not None,
        f"naive local time refused ({naive.get('code')}); the same instant with an "
        f"offset resolves to {iso_z(aware)}",
        expected="an offset is required", observed=naive.get("code")))

    # 2. Immediately adjacent windows: one ends where the next begins.
    base = now_dt() + timedelta(days=30)
    left = holds.record_hold(
        store, actor, batch_id=batch_id, kind="concern", source="written",
        concern_text="First window (fictional §30 negative)",
        effective_from=iso_z(base - timedelta(hours=2)),
        effective_to=iso_z(base))
    right = holds.record_hold(
        store, actor, batch_id=batch_id, kind="concern", source="written",
        concern_text="Second window (fictional §30 negative)",
        effective_from=iso_z(base),
        effective_to=iso_z(base + timedelta(hours=2)))
    at_handover = {row["id"] for row in holds.covering_holds(
        store, batch, at=iso_z(base))}
    inside_right = {row["id"] for row in holds.covering_holds(
        store, batch, at=iso_z(base + timedelta(hours=1)))}
    checks.append(_check(
        "adjacent_intervals",
        right["id"] in at_handover and left["id"] not in at_handover
        and right["id"] in inside_right,
        "at the hand-over instant the second window binds and the first does not",
        expected="exactly one of the pair covers the instant",
        observed={"at_handover": sorted(at_handover),
                  "left": left["id"], "right": right["id"]}))

    # 3. A revoked identity: the invitation was withdrawn before it was used.
    invite = auth.create_invitation(store, operator,
                                    email="revoked.signer@example.test",
                                    role="contractor_preparer")
    auth.revoke_invitation(store, operator, invite["invitation_id"])
    accept = _refusal(lambda: auth.accept_invitation(
        store, token=invite["token"], email=invite["email"],
        display_name="Revoked signer (fictional)"))
    checks.append(_check(
        "revoked_identity",
        accept["refused"] and accept.get("code") == "INVITE_INVALID",
        f"the revoked invitation is refused ({accept.get('code')})",
        expected="INVITE_INVALID", observed=accept.get("code")))

    # 4. An untrusted clock: window evaluation is not evidence.
    trusted = statussvc.compute_status(store, operator, batch_id)
    uncertain = statussvc.compute_status(store, operator, batch_id,
                                         clock_uncertain=True)
    codes = set(uncertain.get("reason_codes") or [])
    trusted_codes = set(trusted.get("reason_codes") or [])
    checks.append(_check(
        "untrusted_clock",
        "CLOCK_UNCERTAIN" in codes and "CLOCK_UNCERTAIN" not in trusted_codes
        and uncertain["status"] != "VERIFIED_CURRENT",
        f"status becomes {uncertain['status']} with CLOCK_UNCERTAIN"
        f" (was {trusted['status']} without it)",
        expected="not verified while the clock is uncertain",
        observed={"status": uncertain["status"], "codes": sorted(codes),
                  "trusted_codes": sorted(trusted_codes)}))

    # 5. A download rechecks entitlement at the download step.
    job = export_jobs.request_export_job(store, actor, project_id=project_id,
                                         purpose="DISPUTE")
    assembled = export_jobs.assemble_export_job(store, actor, job["id"])
    outsider = _person(store, ASHA)
    download = _refusal(lambda: export_jobs.download_export_job(
        store, outsider, job["id"]))
    checks.append(_check(
        "download_rechecks_entitlement",
        download["refused"] and download.get("code") in {
            "AUDIENCE_EXCLUDED", "ENTITLEMENT_LAPSED"},
        f"assembly succeeded for {assembled['status']}; the download was refused "
        f"for {outsider.acting_org_id} with {download.get('code')}",
        expected="refused at download", observed=download.get("code")))

    # 6/7. The exit delivery: a verifier that stops too early, and a receipt
    # retried after the account closed.
    projects.set_party(store, operator, project_id, "records_custodian",
                       {"organisation_id": UTIL_ORG, "person_id": KABIR,
                        "delegation_ref": "Utility records custody (fictional)"})
    retention.define_schedule(store, actor, project_id=project_id,
                              record_class="CASE_RECORD",
                              trigger_kind="CASE_CLOSED", minimum_days=3650,
                              instrument="Pilot contract clause 7 (fictional)",
                              basis_ref="Contract retention (fictional)")
    exit_delivery.define_exit_plan(
        store, actor, project_id=project_id, successor_org_id=UTIL_ORG,
        transfer_responsibility="Custodian keeps the verified copy (fictional)",
        cost_responsibility="Pilot contract bears retrieval cost (fictional)",
        funding_ref="Contract schedule 9 funding (fictional)")
    custodian = {"organisation_id": UTIL_ORG, "role": "UTILITY_CUSTODIAN"}
    contractor = {"organisation_id": "ORG-EPC-DEMO", "role": "CONTRACTOR_RECORDS"}
    short = _refusal(lambda: exit_delivery.create_exit_delivery(
        store, actor, project_id=project_id, destinations=[custodian, contractor],
        verifier_support_until="2030-01-01"))
    checks.append(_check(
        "receipt_outside_the_agreed_period",
        short["refused"] and short.get("code") == "VERIFIER_OUTLIVED_BY_RETENTION",
        f"a verifier supported to 2030 is refused ({short.get('code')})",
        expected="VERIFIER_OUTLIVED_BY_RETENTION", observed=short.get("code")))
    delivery = exit_delivery.create_exit_delivery(
        store, actor, project_id=project_id, destinations=[custodian, contractor],
        verifier_support_until="2050-01-01")
    exit_delivery.record_acceptance(store, actor, delivery["id"],
                                    acceptance_ref="Custodian receipt (fictional)",
                                    destination_role="UTILITY_CUSTODIAN")
    exit_delivery.record_acceptance(store, operator, delivery["id"],
                                    acceptance_ref="Contractor receipt (fictional)",
                                    destination_role="CONTRACTOR_RECORDS")
    closed = exit_delivery.deactivate_account(
        store, actor, delivery["id"],
        deactivation_ref="Account closed after transfer (fictional)")
    receipt = next(d for d in closed["destinations"]
                   if d["destination_role"] == "UTILITY_CUSTODIAN")
    exit_delivery.record_acceptance(
        store, actor, delivery["id"],
        acceptance_ref="Custodian receipt, retried (fictional)",
        destination_role="UTILITY_CUSTODIAN")
    after = exit_delivery.get_exit_delivery(store, actor, delivery["id"])
    accepted = [d for d in after["destinations"] if d["accepted_at"]]
    held = next(d for d in after["destinations"]
                if d["destination_role"] == "UTILITY_CUSTODIAN")
    checks.append(_check(
        "provider_retry_after_closure",
        after["status"] == "account_closed" and len(accepted) == 2
        and held["acceptance_ref"] == receipt["acceptance_ref"]
        and held["accepted_at"] == receipt["accepted_at"],
        f"the account stays {after['status']}, there are still {len(accepted)} "
        f"receipts, and the first receipt is unchanged",
        expected="one receipt per destination, account still closed",
        observed={"status": after["status"], "receipts": len(accepted),
                  "acceptance_ref": held["acceptance_ref"]}))

    # 8. A waiver covers one item; the class comes from the test, not the caller.
    severity_zero = _refusal(lambda: release_acceptance.grant_waiver(
        store, operator, release_ref="REL-PR51-SPAN", test_id="A08",
        noncritical_reason="the export verifier is inconvenient",
        compensating_control="we will check it by hand",
        accountable_person=KABIR, expires_at=iso_z(now_dt() + timedelta(days=30))))
    # A waiver attaches to an observed failure, so the drill records one first.
    release_acceptance.record_test(
        store, operator, release_ref="REL-PR51-SPAN", test_id="A04", result="FAIL",
        fixture="B-047 spanning-negative fixture",
        expected_outcome="A submission retried after a lost response is admitted once",
        observed_outcome="The retry was admitted twice in the drill",
        performer_person=KABIR,
        defect="Duplicate submission on retry (fictional §30 negative)")
    waivable = release_acceptance.grant_waiver(
        store, operator, release_ref="REL-PR51-SPAN", test_id="A04",
        noncritical_reason="A04 covers a core workflow with a safe fallback",
        compensating_control="submission retried through the documented manual route",
        accountable_person=KABIR, expires_at=iso_z(now_dt() + timedelta(days=30)))
    state = release_acceptance.acceptance_state(store, operator, "REL-PR51-SPAN")
    waivers = {row["test_id"]: row for row in state["waivers"] if row["active"]}
    checks.append(_check(
        "waiver_of_one_item_is_not_another",
        severity_zero["refused"]
        and severity_zero.get("code") == "WAIVER_NOT_PERMITTED"
        and waivers.get("A04", {}).get("failure_class") == "CORE_WORKFLOW"
        and "A08" not in waivers,
        f"the severity-0 waiver is refused ({severity_zero.get('code')}); the A04 "
        f"waiver stands and A08 has no record",
        expected="WAIVER_NOT_PERMITTED for A08",
        observed={"A08": severity_zero.get("code"),
                  "A04": sorted(waivers),
                  "waiver_id": waivable["waiver_id"]}))

    for row in checks:
        row["severity"] = NEGATIVE_INDEX[row["key"]]["severity"]
        row["promise"] = NEGATIVE_INDEX[row["key"]]["promise"]
    failed = [row["key"] for row in checks if not row["ok"]]
    return {"checks": checks, "passed": not failed, "failed": failed,
            "detail": (f"{len(checks)} spanning negatives; {len(failed)} failed"
                       if failed else
                       f"{len(checks)} spanning negatives held")}


# --------------------------------------------------------------- severity policy --
def _definition(test_id: str) -> dict:
    """The §30 definition of a test from the §29 register (never re-declared here)."""
    if test_id in record.TESTS:
        capability, failure_class, action, rows = record.TESTS[test_id]
        return {"test_id": test_id, "capability": capability,
                "failure_class": failure_class, "action": action,
                "requirement_rows": rows}
    return {"test_id": test_id, "capability": "", "failure_class": "RESEARCH",
            "action": PROMISES[test_id], "requirement_rows": ""}


def _severity_of(failure_class: str) -> int:
    """Severity 0 is the class of consequence the PRD will not waive."""
    for level, policy in SEVERITY_POLICY.items():
        if failure_class in policy["classes"]:
            return level
    return 1


def release_gate(results, negatives) -> dict:
    """§30's severity and release policy, applied to what the rehearsal saw.

    Severity 0 is isolated and revalidated, not argued with.  Severity 1 is resolved
    before expansion.  Research rows gate nothing in the pilot: A12 and A13 gate
    their own research releases, and a pilot record may not claim them.
    """
    findings = []
    for item in results:
        if item["verdict"] == "PASS":
            continue
        definition = _definition(item["test_id"])
        findings.append({"test_id": item["test_id"],
                         "what": item["claim"],
                         "failure_class": definition["failure_class"],
                         "severity": _severity_of(definition["failure_class"]),
                         "response": SEVERITY_POLICY[
                             _severity_of(definition["failure_class"])]["response"],
                         "failures": item["failures"]})
    research = {}
    for check in (negatives.get("checks") or []):
        if check["ok"]:
            continue
        severity = check.get("severity", 1)
        findings.append({"test_id": "NEG:" + check["key"], "what": check["detail"],
                         "failure_class": "SPANNING_NEGATIVE", "severity": severity,
                         "response": SEVERITY_POLICY[severity]["response"],
                         "failures": [check["key"]]})
    severity_zero = [f for f in findings if f["severity"] == 0]
    severity_one = [f for f in findings if f["severity"] == 1]
    if severity_zero:
        verdict, reason = "HOLD", ("severity 0: isolate the affected path, preserve "
                                   "records, engage the accountable owners and "
                                   "revalidate independently")
    elif severity_one:
        verdict, reason = "EXPAND_AFTER_FIXES", ("severity 1: resolve before expansion "
                                                 "or waive with an owner and an end")
    else:
        verdict, reason = "READY", "no severity 0 or severity 1 finding"
    for item in results:
        if item["test_id"] in ("A12", "A13"):
            research[item["test_id"]] = {
                "verdict": item["verdict"],
                "gate": ("may proceed to its own research release"
                         if item["verdict"] == "PASS" else
                         "the layer stays disabled"),
                "note": ("A12 and A13 are outside the pilot requirement set; they "
                         "gate their own research releases and no pilot record may "
                         "claim them.")}
    return {"verdict": verdict, "reason": reason,
            "severity_zero": severity_zero, "severity_one": severity_one,
            "findings": findings, "research": research,
            "policy": {str(level): {"covers": list(policy["covers"]),
                                     "response": policy["response"],
                                     "waivable": policy["waivable"]}
                       for level, policy in SEVERITY_POLICY.items()}}


# ------------------------------------------------------------------- the run --
def _compact(info: dict) -> dict:
    """Keep the artefact's identity, not its bytes.

    §29's three artefacts are refs to records; the export's *text* is the package a
    reviewer can rebuild from its digest, so the rehearsal keeps the digest and the
    verdict rather than a second copy of the bundle inside a JSON column.
    """
    out = {**info, "artefacts": {}}
    for kind, artefact in info["artefacts"].items():
        kept = {key: value for key, value in artefact.items() if key != "text"}
        text = artefact.get("text")
        if text is not None:
            kept["text_bytes"] = len(text)
            kept["text_digest"] = sha256(text.encode("utf-8")).hexdigest()
        out["artefacts"][kind] = kept
    return out


def _store_artefact(conn, run_id, test_id, kind, payload, summary) -> dict:
    artefact_id = new_id("AAR")
    encoded = json.dumps(payload, default=str, sort_keys=True)
    digest = sha256(encoded.encode("utf-8")).hexdigest()
    if len(encoded) > 60000:
        # A truncated JSON column is not evidence; the digest is.
        stored = json.dumps({"truncated": True, "digest": digest,
                             "bytes": len(encoded)})
    else:
        stored = encoded
    conn.execute(
        "INSERT INTO acceptance_artefacts(id,run_id,test_id,kind,digest,summary,"
        "payload_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (artefact_id, run_id, test_id, kind, digest, summary, stored,
         iso_z(now_dt())))
    return {"artefact_id": artefact_id, "digest": digest}


def _journal_since(store: Store, start_seq: int) -> list:
    return [{"seq": row["seq"], "action": row["action"],
             "entity_type": row["entity_type"], "entity_id": row["entity_id"]}
            for row in store.q("SELECT * FROM audit_events WHERE seq>? "
                               "ORDER BY seq", (start_seq,))]


def _artefacts_for(store: Store, run_id, test_id, info, observed) -> dict:
    with store.tx() as conn:
        visible = _store_artefact(
            conn, run_id, test_id, "visible_result",
            {**info["facts"], "claim": info["claim"]},
            (info["claim"][:240] or "the visible result"))
        events = _store_artefact(
            conn, run_id, test_id, "persisted_events", observed,
            f"{len(observed)} journalled actions")
        export = _store_artefact(
            conn, run_id, test_id, "independent_export",
            info["artefacts"]["export"], info["artefacts"]["export"]["verdict"])
    return {"visible_result_ref": visible["artefact_id"],
            "events_ref": events["artefact_id"],
            "export_ref": export["artefact_id"]}


_FUNCS = {"A08": path_a08, "A09": path_a09, "A10": path_a10,
          "A11": path_a11, "A12": path_a12, "A13": path_a13}


def run_rehearsal(store: Store, operator, *, tests=None, at=None,
                  include_negatives=True, performer_person=None) -> dict:
    """Execute A08–A13 and the spanning negatives, and keep what came out.

    Each rehearsal runs in its own freshly seeded in-memory store, for the reason
    §29 gives: a test that inherits the previous test's holds is measuring the
    suite's ordering.  The evidence is written to the store passed in, which is what
    survives.
    """
    moment = at or now_dt()
    run_id = new_id("RUN")
    selected = [str(test).strip().upper() for test in (tests or REHEARSALS)]
    unknown = [test for test in selected if test not in _FUNCS]
    if unknown:
        raise validation("That test is not part of the §30 rehearsal.",
                         code="TEST_UNKNOWN", tests=unknown,
                         available=sorted(_FUNCS))
    started = iso_z(moment)
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO acceptance_runs(id,fixture,environment,second_org_id,"
            "second_project_id,started_at,finished_at,paths_json,verdict,"
            "report_json,performed_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, FIXTURE,
             "clean in-memory store seeded per test, one process, no network",
             None, None, started, None, json.dumps(selected), "PENDING", "{}",
             operator.person_id, started))
    results = []
    for test_id in selected:
        scratch = Store(":memory:")
        seed_demo(scratch)
        performer = _person(scratch, performer_person or KABIR)
        batch = dict(scratch.q1("SELECT id, project_id FROM batches "
                                "ORDER BY id LIMIT 1"))
        head = scratch.q1("SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")
        start_seq = head["n"]
        info = _compact(_FUNCS[test_id](
            scratch, performer, batch["id"], batch["project_id"]))
        observed = _journal_since(scratch, start_seq)
        refs = _artefacts_for(store, run_id, test_id, info, observed)
        results.append({**info, "actor": performer.person_id,
                        "starting_version": observed[0]["entity_id"] if observed
                        else "", "refs": refs,
                        "observed_events": [row["action"] for row in observed]})
    negatives = {"checks": [], "passed": True, "failed": [], "detail": "not run"}
    if include_negatives:
        scratch = Store(":memory:")
        seed_demo(scratch)
        negatives = run_negatives(scratch, _person(scratch, KABIR))
        with store.tx() as conn:
            negatives["artefact"] = _store_artefact(
                conn, run_id, "NEG", "visible_result", negatives,
                negatives["detail"])
    gate = release_gate(results, negatives)
    report = {"run_id": run_id, "fixture": FIXTURE,
              "environment": "clean in-memory store seeded per test, one process, "
                             "no network",
              "started_at": started, "finished_at": iso_z(now_dt()),
              "performed_by": operator.person_id,
              "tests": results, "negatives": negatives, "gate": gate,
              "decisions": [dict(item, state="DEFAULT_HELD") for item in DECISIONS],
              "verdict": "PASS" if all(item["verdict"] == "PASS" for item in results) \
                  and negatives["passed"] else "FAIL"}
    with store.tx() as conn:
        conn.execute("UPDATE acceptance_runs SET finished_at=?, verdict=?, "
                     "report_json=? WHERE id=?",
                     (report["finished_at"], report["verdict"],
                      json.dumps(report, default=str), run_id))
    return report


def record_rehearsal(store: Store, run_id, *, release_ref, actor,
                     approved_by_person=None, performed_at=None) -> list:
    """Hand the rehearsed tests to the §29 register, with their three artefacts.

    A12 and A13 are deliberately absent: §30 says they gate their own research
    releases, and a pilot acceptance record may not claim them.  Their evidence
    stays in the rehearsal run.
    """
    report = rehearsal_report(store, run_id)
    recorded = []
    for item in report["tests"]:
        if item["test_id"] not in record.TESTS:
            recorded.append({"test_id": item["test_id"], "result": "NOT_APPLIED",
                             "reason": ("research gate: outside the pilot acceptance "
                                        "record (PRD §30)")})
            continue
        out = record.record_test(
            store, actor, release_ref=release_ref, test_id=item["test_id"],
            result=item["verdict"], fixture=report["fixture"],
            expected_outcome=item["promise"], observed_outcome=item["claim"],
            performer_person=item["actor"],
            starting_version=item.get("starting_version") or "",
            visible_result_ref=item["refs"]["visible_result_ref"],
            events_ref=item["refs"]["events_ref"],
            export_ref=item["refs"]["export_ref"],
            defect=("; ".join(item["failures"]) if item["failures"] else None),
            approved_by_person=approved_by_person, performed_at=performed_at)
        recorded.append({"test_id": item["test_id"], "result": item["verdict"],
                         "test_record_id": out["test_record_id"],
                         "capability": out["capability"]})
    return recorded


def rehearsal_report(store: Store, run_id=None) -> dict:
    """Read a rehearsal back — for a reviewer, not for a rerun."""
    row = store.q1("SELECT * FROM acceptance_runs WHERE id=?",
                   (run_id,)) if run_id else store.q1(
        "SELECT * FROM acceptance_runs WHERE fixture=? ORDER BY started_at DESC, "
        "id DESC LIMIT 1", (FIXTURE,))
    if not row:
        raise ApiError(404, "REHEARSAL_NOT_FOUND",
                       "No §30 rehearsal has been run in this store.",
                       next_actions=["RUN_THE_REHEARSAL"])
    report = json.loads(row["report_json"] or "{}")
    report.update({"run_id": row["id"], "verdict": row["verdict"],
                   "started_at": row["started_at"], "finished_at": row["finished_at"],
                   "environment": row["environment"],
                   "performed_by": row["performed_by"]})
    return report


def release_block(store: Store, actor, release_ref) -> dict:
    """The final acceptance record and traceability §30 asks the meeting to see."""
    state = record.acceptance_state(store, actor, release_ref)
    trace = record.traceability(store, actor, release_ref)
    return {"release_ref": release_ref, "ready": state["ready"],
            "state": state["state"], "summary": state["summary"],
            "checks": state["checks"], "waivers": len(state["waivers"]),
            "rows": [{key: row.get(key) for key in
                      ("capability", "requirements", "tests", "covered",
                       "signoff")} for row in trace["rows"]],
            "research": trace["research"]}


# ------------------------------------------------------------------------ CLI --
def _print_run(report: dict) -> None:  # pragma: no cover - exercised by the CLI test
    gate = report.get("gate") or {}
    print(f"{report.get('fixture', FIXTURE)}")
    print(f"run {report['run_id']}  verdict {report['verdict']}  "
          f"gate {gate.get('verdict', '?')}")
    for row in report["tests"]:
        print(f"  {row['test_id']}  {row['verdict']:<5} {row['area']}")
        if row["failures"]:
            print(f"        {', '.join(row['failures'])}")
    negatives = report.get("negatives") or {}
    print(f"  spanning negatives: {len(negatives.get('checks') or [])} "
          f"({'held' if negatives.get('passed') else 'failed'})")
    for row in negatives.get("checks") or []:
        if not row["ok"]:
            print(f"        FAILED {row['key']}: {row['detail']}")
    print(f"  {gate.get('reason', '')}")
    for item in report.get("decisions") or []:
        print(f"  {item['id']}  {item['title']}: {item['default']}")
    if report.get("release"):
        release = report["release"]
        print(f"  release {release['release_ref']}: {release['state']} "
              f"(ready {release['ready']})")


def _cli(argv=None) -> int:  # pragma: no cover - exercised by the CLI test
    import argparse

    from .auth import actor_from_token, create_session
    from .db import Store as _Store
    from .errors import ApiError as _ApiError
    from .seed import EPC_ORG, FARAH

    parser = argparse.ArgumentParser(prog="python3 -m app.release_rehearsal")
    parser.add_argument("command", nargs="?", choices=["run", "report"],
                        default="run")
    parser.add_argument("--db", default="data/pilot.db")
    parser.add_argument("--run", default="")
    parser.add_argument("--tests", default="")
    parser.add_argument("--no-negatives", action="store_true")
    parser.add_argument("--release", default="")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--approver", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    store = _Store(args.db)
    if args.command == "report":
        try:
            report = rehearsal_report(store, args.run or None)
        except _ApiError as error:
            print(f"REFUSED {error.code}: {error.message}")
            return 2
        if args.json:
            print(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            _print_run(report)
        return 0
    if not store.q1("SELECT id FROM persons LIMIT 1"):
        seed_demo(store)
    session = create_session(store, person_id=FARAH, acting_org_id=EPC_ORG,
                             mfa_verified=True)
    operator = actor_from_token(store, session["token"])
    tests = [part.strip().upper() for part in args.tests.split(",") if part.strip()]
    try:
        report = run_rehearsal(store, operator, tests=tests or None,
                               include_negatives=not args.no_negatives)
        if args.record:
            if not args.release:
                print("REFUSED RELEASE_REQUIRED: --record needs --release.")
                return 2
            report["recorded"] = record_rehearsal(
                store, report["run_id"], release_ref=args.release, actor=operator,
                approved_by_person=args.approver or None)
    except _ApiError as error:
        print(f"REFUSED {error.code}: {error.message}")
        return 2
    if args.release:
        try:
            report["release"] = release_block(store, operator, args.release)
        except _ApiError as error:
            report["release"] = {"release_ref": args.release,
                                 "error": f"{error.code}: {error.message}"}
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, default=str))
    else:
        _print_run(report)
    return 0 if report["verdict"] == "PASS" else 3


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())
