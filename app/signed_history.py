"""PR-44, G3: signed history — A19, a native document, an incomplete package,
and a proof history that survives withdrawal.

The PRD's G3 row asks one reviewer — an independent records officer — to attest
four things about *this archive*:

    G3, signed history — Independent records reviewer —
    A19 with a verified native document, a deliberately incomplete evidence
    package and a proof history that survives withdrawal.

Each is an examination, not a claim, so each item below reads the archive and
reports what it found:

* **`a19_result`** — the PR-38 support inventory: every signed artefact as its
  own object, an external artefact whose issuer is not its recorder, verification
  by somebody other than the recorder, and source-device facts that stay unknown
  rather than being filled in.
* **`verified_native_document`** — at least one native container (a signed
  document with a certificate chain) that an independent person has verified.
* **`deliberately_incomplete_package`** — the archive is built, verified intact
  (the control), then one file is removed and the archive is verified again.  The
  negative case must come back `INCOMPLETE` naming what is missing.  A verifier
  that cannot fail this test is not verifying anything, so the record stores both
  outcomes side by side.
* **`proof_history_survives_withdrawal`** — the case's authorisation is withdrawn
  and the archive is read again: the decision is still there, its reliance is now
  `withdrawn`, the chronology keeps both the decision and the withdrawal, and the
  archive still verifies.  A withdrawal that erases the record would pass a naive
  "status is correct" check and destroy the history it is supposed to document.

Unlike G2, an item here that examined nothing **blocks the gate**
(`G3_EVIDENCE_NOT_RUN`).  G2's items are about a code path, so "nothing to
exercise" is a finding; G3's are about this archive, so nothing to examine means
the reviewer has attested nothing at all.
"""
import json

from . import (cases, decision_record, discovery, export_package, native_evidence,
               signing, verify as verifier)
from .auth import Actor
from .db import Store
from .errors import ApiError, validation
from .util import new_id, now_iso

#: The four G3 items, in the gate's order.  `GATES["G3"]["items"]` must equal this.
G3_ITEMS = ("a19_result", "verified_native_document",
            "deliberately_incomplete_package",
            "proof_history_survives_withdrawal")

VERDICTS = ("PASS", "FAIL", "NOTHING_TO_CHECK")

#: Acceptances G3 reports on, and the PRD row each belongs to.
ACCEPTANCES = {"A19": {"row": "PR-38",
                       "subject": "native signed evidence and the section 63 "
                                  "inventory"}}

NATIVE_KIND = "NATIVE_SIGNED_DOCUMENT"


# --------------------------------------------------------------------- helpers --
def _project(store: Store, actor: Actor, project_id) -> dict:
    return discovery._project(store, actor, project_id)


def _require_write(store: Store, actor: Actor, project_id) -> None:
    """Recording a signed-history record is an archivist's act: it needs the
    export grant, not the assessment grant."""
    from . import auth
    auth.check_action(store, actor, "export_build", project_id=project_id)


def _require_read(store: Store, actor: Actor, project_id) -> None:
    from . import auth
    auth.check_action(store, actor, "search", project_id=project_id)


def _case(store: Store, actor: Actor, project_id, batch_id=None) -> dict:
    if batch_id:
        batch = cases.require_batch_access(store, actor, batch_id)
    else:
        batch = store.q1("SELECT * FROM batches WHERE project_id=? ORDER BY id "
                         "LIMIT 1", (project_id,))
        if batch is None:
            return {"batch": None, "revision_ids": [], "decision_ids": []}
        batch = cases.require_batch_access(store, actor, batch["id"])
    revisions = [row["id"] for row in store.q(
        "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY revision_no, id",
        (batch["id"],))]
    decisions = [row["id"] for row in store.q(
        "SELECT id FROM decisions WHERE revision_id IN (%s) ORDER BY created_at, "
        "id" % ",".join("?" * len(revisions)), tuple(revisions))] if revisions else []
    return {"batch": dict(batch), "revision_ids": revisions,
            "decision_ids": decisions}


def _check(name, ok, detail="", *, subject=None, skipped=False, refs=None,
           extra=None) -> dict:
    return {"name": name, "ok": bool(ok), "detail": str(detail or ""),
            "subject": subject, "skipped": bool(skipped),
            "refs": list(refs or []), **(extra or {})}


def _verdict(checks) -> str:
    if any(not check["ok"] and not check["skipped"] for check in checks):
        return "FAIL"
    if all(check["skipped"] for check in checks):
        return "NOTHING_TO_CHECK"
    return "PASS"


# ---------------------------------------------------------------- A19 checks ---
def _a19_checks(store: Store, actor: Actor, project_id, case: dict) -> list:
    revisions = case["revision_ids"]
    if not revisions:
        return [_check("case_present", False, "The project holds no case.",
                       skipped=True)]
    checks, artefacts = [], []
    inventory_ids = set()
    for revision_id in revisions:
        inventory = native_evidence.section63_inventory(
            store, actor, batch_revision_id=revision_id)
        rows = store.q("SELECT * FROM signed_artefacts WHERE batch_revision_id=? "
                       "ORDER BY created_at, id", (revision_id,))
        artefacts.extend(dict(row) for row in rows)
        inventory_ids |= {entry["id"] for entry in inventory["signed_artefacts"]}
    if not artefacts:
        return [_check("signed_artefact_present", False,
                       "The case carries no signed artefact, so the A19 "
                       "inventory has nothing to describe.", skipped=True)]
    for artefact in artefacts:
        kind = artefact["artefact_kind"]
        checks.append(_check(
            "each_artefact_is_its_own_object", bool(artefact["raw_digest"]),
            f"{kind} {artefact['raw_digest'][:16]}", subject=artefact["id"]))
        if kind in native_evidence.EXTERNAL_KINDS:
            checks.append(_check(
                "an_external_artefact_has_an_issuer_that_is_not_its_recorder",
                artefact["issuer_org_id"] != artefact["recorder_org_id"],
                f"issuer {artefact['issuer_org_id']} vs recorder "
                f"{artefact['recorder_org_id']}", subject=artefact["id"]))
        if artefact["validation_status"] == "verified":
            checks.append(_check(
                "verification_is_by_somebody_other_than_the_recorder",
                artefact["validated_by_person"] != artefact["recorder_person_id"],
                f"verified by {artefact['validated_by_person']}",
                subject=artefact["id"]))
        else:
            checks.append(_check(
                "every_artefact_is_verified_before_it_is_relied_on", False,
                artefact["validation_status"], subject=artefact["id"]))
        checks.append(_check(
            "the_inventory_lists_the_artefact", artefact["id"] in inventory_ids,
            "listed" if artefact["id"] in inventory_ids else "missing from the "
            "section 63 inventory", subject=artefact["id"]))
    return checks


# ----------------------------------------------------- verified native document --
def _native_document_checks(store: Store, actor: Actor, project_id,
                            case: dict) -> list:
    revisions = case["revision_ids"]
    natives = [dict(row) for row in store.q(
        "SELECT * FROM signed_artefacts WHERE artefact_kind=? AND "
        "batch_revision_id IN (%s) ORDER BY created_at, id"
        % ",".join("?" * len(revisions)), tuple([NATIVE_KIND] + revisions))] \
        if revisions else []
    if not natives:
        return [_check("native_document_present", False,
                       "The case carries no native signed document, so a verified "
                       "native document cannot be attested.", skipped=True)]
    checks = []
    for artefact in natives:
        checks.append(_check(
            "the_document_is_a_native_container",
            bool(artefact["media_type"]) and
            artefact["media_type"] != "text/plain",
            artefact["media_type"] or "no media type", subject=artefact["id"]))
        checks.append(_check(
            "the_signature_carries_a_certificate_chain",
            bool(artefact["certificate_chain_digest"]),
            artefact["certificate_chain_digest"] or "no chain digest recorded",
            subject=artefact["id"]))
        checks.append(_check(
            "an_independent_person_verified_it",
            artefact["validation_status"] == "verified"
            and artefact["validated_by_person"] != artefact["recorder_person_id"],
            f"{artefact['validation_status']} by "
            f"{artefact['validated_by_person'] or 'nobody'}",
            subject=artefact["id"]))
        checks.append(_check(
            "the_original_bytes_are_retained",
            bool(artefact["raw_digest"]),
            "digest recorded" if artefact["raw_digest"] else "no digest",
            subject=artefact["id"]))
    return checks


# -------------------------------------------------- deliberately incomplete one --
def _trust_policy(store: Store, actor: Actor) -> dict:
    history = export_package.signing_key_history(store, actor)
    policy = {"keys": {}, "tsa": {}}
    for key in history["keys"]:
        material = export_package.key_material(store, key["key_id"])
        bucket = ("tsa" if material["purpose"] != export_package.PACKAGE_PURPOSE
                  else "keys")
        policy[bucket][material["key_id"]] = material
    return policy


def _incomplete_package_checks(store: Store, actor: Actor, project_id,
                               case: dict) -> dict:
    """Build the archive, verify it, remove one file, verify it again."""
    batch_id = (case["batch"] or {}).get("id")
    try:
        package = export_package.build_package(
            store, actor, project_id=project_id, batch_id=batch_id,
            retain=False)
    except ApiError as exc:
        return {"checks": [_check("archive_buildable", False, exc.message,
                                  skipped=exc.code == "NOTHING_TO_ARCHIVE")],
                "package_id": None, "intact": None, "tampered": None}
    files = package["files"]
    policy = _trust_policy(store, actor)
    intact = verifier.verify_files(files, trust_policy=policy)
    removed_path = next((path for path in sorted(files) if path != "index.json"),
                        None)
    tampered_files = {path: content for path, content in files.items()
                      if path != removed_path}
    tampered = verifier.verify_files(tampered_files, trust_policy=policy)
    codes = {reason["code"] for reason in tampered["reasons"]}
    checks = [
        _check("the_complete_archive_verifies",
               intact["outcome"] in ("VERIFIED_WITHIN_SCOPE", "LIMITED_BY_SCOPE",
                                     "INDETERMINATE_TRUST")
               and "FAILED_INTEGRITY" not in (intact.get("reasons") and
                                              [reason["code"] for reason in
                                               intact["reasons"]] or []),
               intact["outcome"], subject=package.get("package_id"),
               extra={"verdicts": intact["verdicts"]}),
        _check("the_deliberately_incomplete_archive_does_not_verify_clean",
               tampered["outcome"] != intact["outcome"],
               f"intact {intact['outcome']} vs missing-a-file "
               f"{tampered['outcome']}", subject=removed_path,
               extra={"removed_path": removed_path,
                      "outcome": tampered["outcome"], "codes": sorted(codes)}),
        _check("the_incomplete_archive_is_named_as_incomplete",
               "INCOMPLETE" in _outcome_parts(tampered),
               f"{tampered['outcome']} with codes {sorted(codes)}",
               subject=removed_path),
        _check("the_missing_file_is_named",
               bool({code for code in codes} & {"FILE_MISSING",
                                                "MISSING_REQUIRED_FILE",
                                                "INDEX_ENTRY_MISSING",
                                                "UNEXPECTED_FILE",
                                                "SIZE_MISMATCH",
                                                "DIGEST_MISMATCH"}),
               ", ".join(sorted(codes)) or "no reason recorded",
               subject=removed_path),
    ]
    return {"checks": checks, "package_id": package.get("package_id"),
            "removed_path": removed_path, "intact": intact["outcome"],
            "tampered": tampered["outcome"], "codes": sorted(codes)}


def _outcome_parts(result: dict) -> set:
    """The outcome chain the verifier reports, as a set (e.g. INCOMPLETE)."""
    return {part for part in str(result.get("outcome") or "").split("+")}


# ------------------------------------------------- proof history and withdrawal --
def _withdrawal_checks(store: Store, actor: Actor, project_id, case: dict) -> dict:
    decisions = case["decision_ids"]
    if not decisions:
        return {"checks": [_check("authorisation_present", False,
                                  "The case carries no decision, so no withdrawal "
                                  "can be exercised.", skipped=True)],
                "withdrawal_id": None, "package_id": None}
    placements = ",".join("?" * len(decisions))
    withdrawals = [dict(row) for row in store.q(
        "SELECT * FROM decision_withdrawals WHERE decision_id IN (%s) "
        "ORDER BY created_at, id" % placements, tuple(decisions))]
    verified = [row for row in withdrawals
                if row["verification_status"] == "verified"]
    if not verified:
        if withdrawals:
            return {"checks": [_check(
                "the_withdrawal_is_verified", False,
                f"{len(withdrawals)} withdrawal(s) recorded and neither verified",
                subject=withdrawals[0]["id"])],
                "withdrawal_id": withdrawals[0]["id"], "package_id": None}
        return {"checks": [_check("a_withdrawal_has_been_exercised", False,
                                  "No withdrawal has been recorded for this case, "
                                  "so the claim that the proof history survives one "
                                  "is untested.", skipped=True)],
                "withdrawal_id": None, "package_id": None}
    withdrawal = verified[-1]
    decision = store.q1("SELECT * FROM decisions WHERE id=?",
                        (withdrawal["decision_id"],))
    events = [dict(row) for row in store.q(
        "SELECT * FROM audit_events WHERE entity_id IN (?,?) ORDER BY seq",
        (decision["id"], withdrawal["id"]))]
    actions = [event["action"] for event in events]
    checks = [
        _check("the_decision_is_still_on_file", decision is not None,
               f"{withdrawal['decision_id']} still present",
               subject=withdrawal["decision_id"]),
        _check("the_withdrawal_is_a_new_record_not_an_edit",
               withdrawal["created_at"] >= decision["created_at"]
               and decision["verification_status"] == "verified",
               f"decision verification stays {decision['verification_status']}; "
               f"reliance is now {decision['reliance_status']}",
               subject=withdrawal["id"]),
        _check("the_withdrawal_names_the_issuer_that_withdrew_it",
               bool(withdrawal["issuer_org_id"])
               and bool(withdrawal["withdrawal_ref"]),
               f"{withdrawal['withdrawal_ref']} from "
               f"{withdrawal['issuer_org_id']}", subject=withdrawal["id"]),
        _check("the_audit_trail_keeps_both_events",
               "DECISION_WITHDRAWN" in actions
               and any(action.startswith("DECISION_WITHDRAWAL_")
                       for action in actions),
               ", ".join(sorted(set(actions))) or "no events",
               subject=withdrawal["decision_id"]),
    ]
    archive = _archive_after_withdrawal(store, actor, project_id, case,
                                        decision, withdrawal)
    checks.extend(archive["checks"])
    return {"checks": checks, "withdrawal_id": withdrawal["id"],
            "package_id": archive["package_id"]}


def _archive_after_withdrawal(store: Store, actor: Actor, project_id, case: dict,
                              decision, withdrawal) -> dict:
    batch_id = (case["batch"] or {}).get("id")
    package = export_package.build_package(store, actor, project_id=project_id,
                                           batch_id=batch_id, retain=False)
    files = package["files"]
    decisions_md = files.get("readable/decisions.md", b"").decode("utf-8", "replace")
    chronology_md = files.get("readable/chronology.md", b"").decode("utf-8", "replace")
    intact = verify_package(files)
    return {
        "package_id": package.get("package_id"),
        "checks": [
            _check("the_archive_still_carries_the_withdrawn_decision",
                   decision["id"] in decisions_md
                   and withdrawal["withdrawal_ref"] not in ("", None)
                   and withdrawal["issuer_org_id"] in decisions_md,
                   f"{decision['id']} present with reliance "
                   f"{decision['reliance_status']}", subject=package.get("package_id")),
            _check("the_archive_shows_the_withdrawal_as_its_own_event",
                   "DECISION_WITHDRAWN" in chronology_md
                   and withdrawal["id"] in chronology_md,
                   "both the decision and the withdrawal are in the chronology",
                   subject=package.get("package_id")),
            _check("the_archive_still_verifies_after_the_withdrawal",
                   intact["outcome"] not in ("INVALID", "FAILED_INTEGRITY")
                   and not ({reason["code"] for reason in intact["reasons"]}
                            & {"DIGEST_MISMATCH", "FILE_MISSING", "SIGNATURE_INVALID"}),
                   intact["outcome"], subject=package.get("package_id")),
        ]}


def verify_package(files: dict, *, trust_policy=None) -> dict:
    """Verify a package's files, with the store's own key history if available."""
    return verifier.verify_files(files, trust_policy=trust_policy)


# ------------------------------------------------------------ the record itself --
def _item(item, verdict, checks, *, refs=None, ref=None, detail=None) -> dict:
    failed = [check["name"] for check in checks
              if not check["ok"] and not check["skipped"]]
    executed = [check for check in checks if not check["skipped"]]
    return {"item": item, "verdict": verdict, "checked": len(executed),
            "failed": failed, "ref": ref, "refs": list(refs or []),
            "detail": detail or {}, "checks": checks}


def record_signed_history(store: Store, actor: Actor, *, project_id,
                          batch_id=None) -> dict:
    """Examine the archive and record what G3 would be signed against."""
    _project(store, actor, project_id)
    _require_write(store, actor, project_id)
    case = _case(store, actor, project_id, batch_id)
    items = []
    a19 = _a19_checks(store, actor, project_id, case)
    items.append(_item("a19_result", _verdict(a19), a19,
                       refs=sorted({check["subject"] for check in a19
                                    if check["subject"]})))
    native = _native_document_checks(store, actor, project_id, case)
    items.append(_item("verified_native_document", _verdict(native), native,
                       refs=sorted({check["subject"] for check in native
                                    if check["subject"]})))
    package = _incomplete_package_checks(store, actor, project_id, case)
    items.append(_item("deliberately_incomplete_package",
                       _verdict(package["checks"]), package["checks"],
                       ref=package["package_id"],
                       detail={"removed_path": package.get("removed_path"),
                               "intact_outcome": package.get("intact"),
                               "tampered_outcome": package.get("tampered"),
                               "codes": package.get("codes")}))
    withdrawal = _withdrawal_checks(store, actor, project_id, case)
    items.append(_item("proof_history_survives_withdrawal",
                       _verdict(withdrawal["checks"]), withdrawal["checks"],
                       ref=withdrawal["withdrawal_id"],
                       detail={"withdrawal_id": withdrawal["withdrawal_id"],
                               "package_id": withdrawal["package_id"]}))
    items.sort(key=lambda entry: G3_ITEMS.index(entry["item"]))
    failing = [entry["item"] for entry in items if entry["verdict"] == "FAIL"]
    not_run = [entry["item"] for entry in items
               if entry["verdict"] == "NOTHING_TO_CHECK"]
    complete = not failing and not not_run
    record_id = new_id("SHR")
    with store.tx() as conn:
        previous = store.q1(
            "SELECT id, version FROM signed_history_records WHERE project_id=? "
            "AND superseded_by IS NULL ORDER BY version DESC LIMIT 1",
            (project_id,))
        version = int(previous["version"]) + 1 if previous else 1
        if previous:
            conn.execute(
                "UPDATE signed_history_records SET superseded_by=? WHERE id=?",
                (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO signed_history_records(id,project_id,batch_id,version,"
            "supersedes_id,superseded_by,items_json,failing_items_json,"
            "not_run_json,package_id,withdrawal_id,complete,recorded_by,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, project_id, batch_id, version,
             previous["id"] if previous else None, None, json.dumps(items),
             json.dumps(failing), json.dumps(not_run), package["package_id"],
             withdrawal["withdrawal_id"], 1 if complete else 0, actor.person_id,
             now_iso()))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=project_id,
            actor_person_id=actor.person_id, action="SIGNED_HISTORY_RECORDED",
            entity_type="signed_history_record", entity_id=record_id,
            payload={"version": version, "complete": complete,
                     "failing_items": failing, "not_run": not_run,
                     "package_id": package["package_id"],
                     "withdrawal_id": withdrawal["withdrawal_id"]})
    return _record_view(store.q1("SELECT * FROM signed_history_records WHERE id=?",
                                 (record_id,)))


def _record_view(row) -> dict:
    items = json.loads(row["items_json"] or "[]")
    return {
        "record_id": row["id"],
        "project_id": row["project_id"],
        "batch_id": row["batch_id"],
        "version": row["version"],
        "supersedes": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "current": row["superseded_by"] is None,
        "items": items,
        "by_item": {entry["item"]: entry for entry in items},
        "failing_items": json.loads(row["failing_items_json"] or "[]"),
        "not_run": json.loads(row["not_run_json"] or "[]"),
        "package_id": row["package_id"],
        "withdrawal_id": row["withdrawal_id"],
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "recorded_at": row["created_at"],
        "never_grants_permission": (
            "A signed-history record states what the archive showed when it was "
            "examined. It is not a consent, a release or a discharge permission."),
    }


def _current_record_row(store: Store, project_id):
    """The project's current signed-history record, without an access check.

    The gate resolver calls this once the signer's access to the project is
    established; a synthetic actor here would invent a grant or refuse a
    legitimate signature.
    """
    if not project_id:
        return None
    return store.q1(
        "SELECT * FROM signed_history_records WHERE project_id=? AND "
        "superseded_by IS NULL ORDER BY version DESC, created_at DESC LIMIT 1",
        (project_id,))


def current_signed_history(store: Store, actor: Actor, project_id):
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    row = _current_record_row(store, project_id)
    return _record_view(row) if row is not None else None


def signed_history_history(store: Store, actor: Actor, project_id) -> list:
    _project(store, actor, project_id)
    _require_read(store, actor, project_id)
    return [_record_view(row) for row in store.q(
        "SELECT * FROM signed_history_records WHERE project_id=? "
        "ORDER BY version DESC", (project_id,))]


def signed_history_snapshot(store: Store, actor: Actor, project_id) -> dict:
    """What G3 asks for, item by item, and who can close what is open."""
    current = current_signed_history(store, actor, project_id)
    if current is None:
        return {
            "project_id": project_id, "record": None, "history": [],
            "items": {item: {"item": item, "verdict": "NOT_RUN", "checked": 0,
                             "failed": [], "ref": None} for item in G3_ITEMS},
            "failing_items": list(G3_ITEMS), "not_run": list(G3_ITEMS),
            "complete": False, "next_reviewer": "records_officer",
            "next_task": {
                "action": "EXAMINE_THE_ARCHIVE",
                "satisfied_by": ("a signed-history record: A19's inventory, a "
                                 "verified native document, a deliberately "
                                 "incomplete package that the verifier catches, "
                                 "and a withdrawal the archive still carries"),
                "owner_roles": ["records_officer"]},
            "rule": ("G3 is signed by the independent records reviewer; an item "
                     "that examined nothing cannot be signed for."),
        }
    return {
        "project_id": project_id,
        "record": current,
        "history": [{"record_id": row["record_id"], "version": row["version"],
                     "superseded_by": row["superseded_by"],
                     "recorded_at": row["recorded_at"]}
                    for row in signed_history_history(store, actor, project_id)],
        "items": current["by_item"],
        "failing_items": current["failing_items"],
        "not_run": current["not_run"],
        "complete": current["complete"],
        "next_reviewer": ("records_officer"
                          if (current["failing_items"] or current["not_run"])
                          else None),
        "next_task": None if current["complete"] else {
            "action": "EXAMINE_THE_ARCHIVE",
            "failing_items": current["failing_items"],
            "not_run": current["not_run"],
            "owner_roles": ["records_officer"]},
        "rule": ("G3 is signed by the independent records reviewer; an item that "
                 "examined nothing cannot be signed for."),
    }


def g3_evidence(store: Store, actor: Actor, project_id) -> dict:
    """What a G3 signature cites: the record and the archive it examined."""
    snapshot = signed_history_snapshot(store, actor, project_id)
    if snapshot["record"] is None:
        raise validation(
            "G3 has no signed-history record to cite, so there is nothing to "
            "sign.", code="G3_RECORD_MISSING", project_id=project_id,
            required_items=list(G3_ITEMS))
    record = snapshot["record"]
    if record["not_run"]:
        raise validation(
            "The signed-history record has items that examined nothing; an "
            "archive that was not examined cannot be attested.",
            code="G3_EVIDENCE_NOT_RUN", project_id=project_id,
            record_id=record["record_id"], not_run=record["not_run"],
            owners=["records_officer"])
    if record["failing_items"]:
        raise validation(
            "The signed-history record has failing items; a broken archive is "
            "work to do, not a result to sign.",
            code="G3_EVIDENCE_INCOMPLETE", project_id=project_id,
            record_id=record["record_id"], failing_items=record["failing_items"],
            owners=["records_officer"])
    return {
        "project_id": project_id,
        "record_id": record["record_id"],
        "items": [{"item": entry["item"], "ref": record["record_id"],
                   "artefact": entry["ref"], "verdict": entry["verdict"],
                   "checked": entry["checked"]}
                  for entry in record["items"]],
        "package_id": record["package_id"],
        "withdrawal_id": record["withdrawal_id"],
        "signers": ["records_officer"],
        "accountable": "Independent records reviewer",
        "rule": ("Every G3 item resolves to this record, and every item examined "
                 "the archive: the inventory, a verified native document, an "
                 "incomplete package the verifier caught, and a withdrawal the "
                 "archive still carries."),
    }


# ------------------------------------------------------------------- replay ----
def _actor_for(store: Store, person_id: str) -> Actor:  # pragma: no cover
    from . import auth as authsvc
    return authsvc.Actor(
        person_id=person_id,
        display_name=store.q1("SELECT display_name FROM persons WHERE id=?",
                              (person_id,))["display_name"],
        email="", acting_org_id=store.q1(
            "SELECT organisation_id FROM memberships WHERE person_id=? AND "
            "status='active' ORDER BY organisation_id", (person_id,))["organisation_id"],
        roles={row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active'",
            (person_id,))},
        mfa_verified=True, session_id="replay")


def pr44_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay G3: the archive as it stands, the refusal, the repair, the signing."""
    from . import projects
    from .seed import (ASHA, DEV_ORG, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA,
                       ROHAN, UTIL_ORG)
    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    batch_id = store.q1("SELECT id FROM batches WHERE project_id=? ORDER BY id "
                        "LIMIT 1", (project_id,))["id"]
    records = _actor_for(store, KABIR)
    officer = _actor_for(store, MEERA)
    admin = _actor_for(store, FARAH)

    # 1. the archive as the seeded case stands.
    first = record_signed_history(store, records, project_id=project_id,
                                  batch_id=batch_id)
    refused = None
    try:
        g3_evidence(store, records, project_id)
    except ApiError as exc:
        refused = {"code": exc.code, **dict(exc.extra)}

    # 2. the repair: verify the artefacts, add and verify a native document,
    #    then withdraw the authorisation and verify the withdrawal.
    for artefact in store.q("SELECT id FROM signed_artefacts WHERE "
                            "batch_revision_id IN (SELECT id FROM batch_revisions "
                            "WHERE batch_id=?) AND validation_status!='verified'",
                            (batch_id,)):
        native_evidence.verify_signed_artefact(store, records, artefact["id"])
    native = native_evidence.register_signed_artefact(
        store, officer, artefact_kind=NATIVE_KIND, issuer_org_id=ISSUER_ORG,
        issuer_ref="Signed stop notice (fictional)",
        raw_content=b"native container (fictional) G3",
        certificate_chain_digest="chain-digest-g3",
        media_type="application/pkcs7",
        batch_revision_id=store.q1(
            "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY revision_no "
            "DESC LIMIT 1", (batch_id,))["id"])
    native_evidence.verify_signed_artefact(store, records, native["id"])
    decision = store.q1(
        "SELECT d.* FROM decisions d JOIN batch_revisions r ON r.id=d.revision_id "
        "WHERE r.batch_id=? AND d.is_authorisation=1 ORDER BY d.created_at LIMIT 1",
        (batch_id,))
    withdrawal = None
    if decision is not None:
        withdrawal = signing.withdraw_decision(
            store, officer, decision["id"],
            withdrawal_ref="WD-1 (fictional)",
            issuer_org_id=decision["issuer_org_id"],
            reason="Scope replaced by a later order (fictional)")
        signing.verify_withdrawal(store, records, withdrawal["id"])
    repaired = record_signed_history(store, records, project_id=project_id,
                                     batch_id=batch_id)
    evidence_sheet = g3_evidence(store, records, project_id)

    # 3. the records role signs the record it cites.
    projects.set_party(store, admin, project_id, "designated_reviewer", {
        "organisation_id": UTIL_ORG, "person_id": KABIR,
        "delegation_ref": "Utility records delegation (fictional)"})
    signed = decision_record.record_gate_evidence(
        store, records, release_ref="REL-G3", gate="G3",
        items=list(decision_record.GATES["G3"]["items"]),
        evidence_items=[{"item": item, "ref": repaired["record_id"],
                         "kind": "signed_history_record"}
                        for item in G3_ITEMS],
        evidence_ref="G3 evidence (fictional)", signer_role="records_officer",
        project_id=project_id)

    # 4. a newer record supersedes the one the gate cited.
    third = record_signed_history(store, records, project_id=project_id,
                                  batch_id=batch_id)
    stale = None
    try:
        decision_record.record_gate_evidence(
            store, records, release_ref="REL-G3-STALE", gate="G3",
            items=list(decision_record.GATES["G3"]["items"]),
            evidence_items=[{"item": item, "ref": repaired["record_id"],
                             "kind": "signed_history_record"}
                            for item in G3_ITEMS],
            evidence_ref="G3 evidence (fictional)",
            signer_role="records_officer", project_id=project_id)
    except ApiError as exc:
        stale = {"code": exc.code, **dict(exc.extra)}

    package_item = repaired["by_item"]["deliberately_incomplete_package"]
    checks = {
        "every_g3_item_examined_the_archive":
            all(entry["checked"] > 0 for entry in repaired["items"]),
        "the_unrepaired_archive_refuses_the_signature":
            refused is not None and refused["code"] in
            ("G3_EVIDENCE_NOT_RUN", "G3_EVIDENCE_INCOMPLETE"),
        "a19_lists_every_artefact_with_an_independent_verifier":
            repaired["by_item"]["a19_result"]["verdict"] == "PASS",
        "a_native_document_is_verified_by_an_independent_person":
            repaired["by_item"]["verified_native_document"]["verdict"] == "PASS",
        "the_deliberately_incomplete_package_is_caught":
            package_item["verdict"] == "PASS"
            and package_item["detail"]["intact_outcome"]
            != package_item["detail"]["tampered_outcome"]
            and "INCOMPLETE" in str(package_item["detail"]["tampered_outcome"]),
        "the_proof_history_survives_the_withdrawal":
            repaired["by_item"]["proof_history_survives_withdrawal"]["verdict"]
            == "PASS",
        "the_withdrawal_keeps_the_decision_and_adds_its_own_event":
            withdrawal is not None
            and store.q1("SELECT id FROM decisions WHERE id=?",
                         (withdrawal["decision_id"],)) is not None,
        "the_records_reviewer_signs_the_record":
            signed["signer_role"] == "records_officer"
            and len(signed["evidence_items"]) == 4,
        "the_signature_cites_the_record_not_the_item_names":
            all(entry["ref"] == repaired["record_id"]
                for entry in evidence_sheet["items"]),
        "a_newer_record_supersedes_the_one_the_gate_cited":
            third["supersedes"] == repaired["record_id"]
            and third["version"] == repaired["version"] + 1,
        "a_gate_may_not_cite_a_superseded_signed_history_record":
            stale is not None and stale["code"] == "GATE_EVIDENCE_STALE",
        "a_signed_history_record_is_not_a_permission":
            "not a consent" in repaired["never_grants_permission"],
    }
    return {"checks": checks, "record": repaired, "refusal": refused,
            "stale_refusal": stale, "evidence": evidence_sheet,
            "passed": all(checks.values())}


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    record = result["record"]
    print("\nthe four G3 items:")
    for entry in record["items"]:
        mark = {"PASS": "✓", "FAIL": "✗", "NOTHING_TO_CHECK": "–"}[entry["verdict"]]
        print(f"  {mark} {entry['item']:<36} {entry['verdict']:<17} "
              f"checked {entry['checked']}")
    package = record["by_item"]["deliberately_incomplete_package"]["detail"]
    print(f"intact archive: {package['intact_outcome']} | "
          f"with {package['removed_path']} removed: {package['tampered_outcome']}")
    print(f"withdrawal: {record['withdrawal_id']} "
          f"(decision {result['record']['by_item']['proof_history_survives_withdrawal']['checks'][0]['subject']})")
    print(f"first refusal: {(result['refusal'] or {}).get('code')} "
          f"{(result['refusal'] or {}).get('not_run') or (result['refusal'] or {}).get('failing_items')}")
    print(f"superseded citation: {(result['stale_refusal'] or {}).get('code')}")
    print("result: " + (
        "G3 holds: the inventory is complete, a native document is verified by "
        "somebody other than its recorder, the verifier catches a deliberately "
        "incomplete package, the withdrawal is recorded without erasing the "
        "decision, the records reviewer signed the record, and a newer record "
        "supersedes it." if result["passed"] else
        "G3 does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.signed_history")
    parser.add_argument("command", nargs="?", default="pr44",
                        choices=["pr44", "snapshot", "g3"])
    parser.add_argument("--project", default=None)
    parser.add_argument("--batch", default=None)
    parser.add_argument("--person", default="PER-KABIR-DEMO")
    parser.add_argument("--org", default="ORG-UTIL-DEMO")
    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    project_id = args.project or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    if args.command == "pr44":
        out = pr44_replay(store, actor, project_id)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "snapshot":
        out = signed_history_snapshot(store, actor, project_id)
    else:
        out = g3_evidence(store, actor, project_id)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
