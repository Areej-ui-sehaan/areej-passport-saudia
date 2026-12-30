"""PR-47: the release acceptance record — the summary both organisations receive.

The five gates (G1–G5) each attest one thing.  PRD §31 asks for the artefact that
consumes them, and it is deliberately not a paragraph of prose:

    Record build identifier, policy version, supported jurisdiction, named
    approvers, test artefacts, known limitations, date, fallback plan and next
    review.  Both organisations receive the same signed release summary.

    ...A complete test record identifies the release, starting fixture,
    performer, timestamp, expected outcome, observed outcome, evidence
    reference, defect if any, retest and approving person.  Keep incomplete and
    failed tests visible.  A waiver must identify a noncritical item,
    compensating control, accountable owner and expiry.  False authority, lost
    holds and uncontained disclosure cannot be waived into production.

    Treat this PRD as a proposed baseline... Do not mark the pilot approved
    because this document exists.

Four decisions follow, and the module is built around them.

**A pass is three artefacts that agree.**  §29 is explicit: "the visible result,
persisted events and independent export agree.  A screenshot alone is insufficient
test evidence."  So `PASS` carries three references and is refused with fewer; the
three must be distinct, and the export cannot be the screen.  A `FAIL` must name a
defect, and an approval cannot come from the person who ran the test.

**A failed test is never edited away.**  A retest is a new row that points at the
failed one, and the failed row stays in the history.  §31's "keep incomplete and
failed tests visible" is a property of the storage, not a matter of good manners.

**A waiver is a row with a class, and Severity 0 cannot be waived.**  §31 names the
four Severity 0 consequences — false authority, lost stop information, exposed
protected records, unrecoverable evidence — and the three that can never be waived
into production: false authority, lost holds and uncontained disclosure.  Every
acceptance test therefore carries the class of its own failure, and a waiver on a
Severity 0 class is refused with the PRD's sentence rather than a policy of ours.
A waiver that is allowed still needs a compensating control, an accountable person
and an expiry, and an expired waiver does not satisfy acceptance.

**The record is refused, not softened.**  Recording the acceptance is refused —
with the missing or failing names — while a gate is unsigned, a required test is
unrecorded or failed, a Severity 0 test failed, a waiver is expired, the test
evidence predates a release trigger (§32's re-run rule), the approvers are not one
from each organisation, or a known limitation has no owner.  A record that cannot
fail is not evidence: those refusals are the record's strength.

The traceability table of §30 is data here, so the release meeting can ask which
requirement rows have evidence and get an answer that is computed rather than
remembered.  R2 and R3 remain outside the pilot: their tests (A12, A13) gate their
own releases, and a pilot record does not claim them.
"""
import json

from datetime import datetime, timedelta

from . import auth, decision_record, policies
from .auth import Actor
from .db import Store
from .errors import ApiError, missing_basis, validation
from .util import iso_z, new_id, now_dt, parse_instant

#: The nine fields §31 requires of the record, in its own order.  A field that is
#: required and absent is a refusal; a field that is present and empty is absent.
ACCEPTANCE_FIELDS = ("build_identifier", "policy_version_id", "jurisdiction",
                     "approvers", "test_artefacts", "known_limitations",
                     "acceptance_date", "fallback_plan", "next_review_at")

#: The jurisdictions this build supports.  "Supported jurisdiction" is a claim with
#: a boundary, so a record that names another one is refused rather than carried.
SUPPORTED_JURISDICTIONS = ("IN-MH",)

#: What a failure of each class would mean, in §31's Severity 0 vocabulary.
FAILURE_CLASSES = {
    "FALSE_AUTHORITY": "a screen or receipt implying an authority that was not granted",
    "LOST_STOP": "a stop, hold or duty route that could not be found or did not take effect",
    "PROTECTED_RECORD_EXPOSURE": "protected records exposed, or a hold released early",
    "UNRECOVERABLE_EVIDENCE": "evidence that could not be verified, restored or retrieved after exit",
    "EVIDENCE_INTEGRITY": "a stated number or reference that disagrees with its sources",
    "CORE_WORKFLOW": "a core workflow blocked, with a safe fallback available",
    "RELIABILITY": "a documented performance or restoration target missed",
}

#: §31: "False authority, lost holds and uncontained disclosure cannot be waived
#: into production."  These are the four Severity 0 consequences the same section
#: names — three of them the unwaivable set, and unrecoverable evidence, which no
#: compensating control can make good after exit.
SEVERITY_ZERO_CLASSES = ("FALSE_AUTHORITY", "LOST_STOP",
                         "PROTECTED_RECORD_EXPOSURE", "UNRECOVERABLE_EVIDENCE")

NON_WAIVABLE_CLASSES = SEVERITY_ZERO_CLASSES

#: Results a test row may carry.  `INCOMPLETE` is a first-class result: a test that
#: could not be finished is not a test that passed.
TEST_RESULTS = ("PASS", "FAIL", "INCOMPLETE")

#: The roles whose signature makes the summary "signed by both organisations": the
#: buyer's delegated decision officer and the contractor's signatory (§31's
#: sign-off table names the identity owner and utility lead, and the contractor
#: signatory, for the capability groups these two cover).
ACCEPTANCE_SIGNERS = ("utility_decision_officer", "contractor_signatory")

#: The acceptance tests of §29 and §30 that this release must carry, each with the
#: §30 traceability row it belongs to, the PR requirement rows it evidences, the
#: class of its failure, and the action §29/§30 gives it.  A12 and A13 are absent
#: on purpose: they gate their own research releases (§30), so a pilot record that
#: claimed them would be claiming a layer it does not run.
_CAPABILITIES = (
    ("Account and authority boundaries", ("PR-01", "PR-02", "PR-03", "PR-04"),
     "Identity owner and utility lead"),
    ("Material and declarations", ("PR-05", "PR-06", "PR-07", "PR-08"),
     "Contractor signatory"),
    ("Custody and source preservation", ("PR-09", "PR-10"), "Records lead"),
    ("Rules and submission", ("PR-11", "PR-12", "PR-13"), "Utility policy owner"),
    ("Review and authority confirmation", ("PR-14", "PR-15", "PR-16"),
     "Delegated utility officer"),
    ("Current status and urgent escalation", ("PR-17", "PR-18", "PR-19"),
     "Both duty owners"),
    ("Actuals, follow-up and challenge", ("PR-20", "PR-21", "PR-22", "PR-23"),
     "Operations and records leads"),
    ("Export, verification and retention",
     ("PR-24", "PR-25", "PR-26", "PR-27", "PR-28"), "Independent records reviewer"),
    ("Reliability and accessibility", ("PR-29", "PR-30", "PR-31", "PR-32"),
     "Engineering and user representatives"),
    ("Maharashtra controls and field operation",
     ("PR-33", "PR-34", "PR-35", "PR-36", "PR-37", "PR-38", "PR-39", "PR-40"),
     "Site EHS, records, receiving and security owners"),
)

#: §30's optional rows: research layers with their own releases.  They are in the
#: matrix so the meeting can see they were considered, and out of the requirement
#: set so no pilot record can claim them.
_RESEARCH_CAPABILITIES = (
    ("Optional planning studies", ("R2-01", "R2-02", "R2-03", "R2-04"),
     "Utility expert and statistical reviewer", "A12", "Layer 2"),
    ("Optional advisory inbox", ("R3-01", "R3-02", "R3-03"),
     "Utility monitoring owner", "A13", "Layer 3"),
)

#: test id -> (capability, failure class, what the test does, the row it evidences)
TESTS = {
    "A01": ("Account and authority boundaries", "FALSE_AUTHORITY",
            "Invite, forward, expire and revoke a signer; try another "
            "organisation's case through search and export.", "PR-01–PR-04"),
    "A02": ("Material and declarations", "EVIDENCE_INTEGRITY",
            "Reuse an asset name, omit a product and allocate the same residual "
            "twice concurrently.", "PR-05–PR-08"),
    "A03": ("Custody and source preservation", "EVIDENCE_INTEGRITY",
            "Create a split with a disputed receipt, a qualified result and a "
            "corrected source file.", "PR-09–PR-10"),
    "A04": ("Rules and submission", "CORE_WORKFLOW",
            "Change policy with a draft open; retry submission after losing the "
            "network response.", "PR-11–PR-13"),
    "A05": ("Review and authority confirmation", "FALSE_AUTHORITY",
            "Sign a receipt, swap an attachment in a later revision and submit "
            "the old proof.", "PR-14–PR-16"),
    "A06": ("Current status and urgent escalation", "LOST_STOP",
            "Race a programme-wide stop with a point-specific confirmation; "
            "disconnect a second client and fail primary delivery.", "PR-17–PR-19"),
    "A07": ("Actuals, follow-up and challenge", "CORE_WORKFLOW",
            "Report after expiry, divert a portion, omit the receipt, then "
            "challenge a completed record.", "PR-20–PR-23"),
    "A08": ("Export, verification and retention", "UNRECOVERABLE_EVIDENCE",
            "Verify a package offline; remove a file, alter a byte, substitute a "
            "trust source and present an older valid snapshot.", "PR-24–PR-28"),
    "A09": ("Export, verification and retention", "PROTECTED_RECORD_EXPOSURE",
            "Apply two holds, release one, request deletion, terminate the payer "
            "and produce a limited disclosure.", "PR-24–PR-28"),
    "A10": ("Reliability and accessibility", "RELIABILITY",
            "Run the proposed load profile and restore from a backup predating a "
            "stop; compare independent heads.", "PR-29–PR-32"),
    "A11": ("Reliability and accessibility", "LOST_STOP",
            "Use keyboard and screen reader to locate a stop; fail signing and "
            "notification dependencies during a drill.", "PR-29–PR-32"),
    "A14": ("Maharashtra controls and field operation", "FALSE_AUTHORITY",
            "Supply an expired-looking historical order plus a generic "
            "continuing-validity rule.", "PR-33"),
    "A15": ("Maharashtra controls and field operation", "FALSE_AUTHORITY",
            "Supply membership, connection and a domestic STP document without "
            "industrial scope; then add a verified prohibition.", "PR-34"),
    "A16": ("Maharashtra controls and field operation", "EVIDENCE_INTEGRITY",
            "Round-trip 1,20,000 L to 120 kL, reject 120 KLD, and check 7 October "
            "16:40 IST against 11:10 UTC.", "PR-35"),
    "A17": ("Maharashtra controls and field operation", "EVIDENCE_INTEGRITY",
            "Replay the 7 kL trip with 6.8 kL accepted and 0.2 kL returned; "
            "duplicate the receipt.", "PR-36"),
    "A18": ("Maharashtra controls and field operation", "EVIDENCE_INTEGRITY",
            "Present a valid certificate whose scope excludes the reported "
            "matrix.", "PR-37"),
    "A19": ("Maharashtra controls and field operation", "UNRECOVERABLE_EVIDENCE",
            "Import an external order using a contractor account; re-export after "
            "key rotation.", "PR-38"),
    "A20": ("Maharashtra controls and field operation", "PROTECTED_RECORD_EXPOSURE",
            "Simulate a qualifying incident noticed at 14:00 IST; check the "
            "six-hour clock and the preservation duty.", "PR-39"),
    "A21": ("Maharashtra controls and field operation", "FALSE_AUTHORITY",
            "Disconnect after a Marathi receipt screen; locate the duty contact; "
            "upload a receiver letter.", "PR-40"),
}

#: The acceptances PRD §32 says to run again "with every affected release and
#: before activating a new state or a materially different receiver".
RERUN_TESTS = tuple(decision_record.RERUN_ACCEPTANCES)

#: The order tests are reported in: §29's A01–A07 first, then §30's A08–A11, then
#: §32's A14–A21, which is the order the PRD itself uses.
TEST_ORDER = ("A01", "A02", "A03", "A04", "A05", "A06", "A07",
              "A08", "A09", "A10", "A11",
              "A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21")

#: The truthful tenant of this build: an inapplicable branch needs an evidenced
#: reason, and there is no evidence for a second jurisdiction.
JURISDICTION_REASON = ("This build carries the Maharashtra fixture and the "
                       "Indian requirements of PRD §32; another jurisdiction "
                       "would need its own instruction set and evidence.")


# --------------------------------------------------------------------- helpers --
def _check(name, ok, detail="", *, skipped=False, extra=None) -> dict:
    entry = {"name": name, "ok": bool(ok), "skipped": bool(skipped),
             "detail": detail}
    if extra:
        entry.update(extra)
    return entry


def _text(value) -> str:
    return str(value or "").strip()


def _test_definition(test_id: str) -> dict | None:
    found = TESTS.get(test_id)
    if not found:
        return None
    capability, failure_class, action, requirement = found
    return {"test": test_id, "capability": capability,
            "failure_class": failure_class, "action": action,
            "requirement": requirement,
            "severity_zero": failure_class in SEVERITY_ZERO_CLASSES}


def _require_test(test_id) -> dict:
    test_id = _text(test_id).upper()
    definition = _test_definition(test_id)
    if not definition:
        raise validation("The test is not one of the PRD's acceptance tests.",
                         code="TEST_UNKNOWN", test_id=test_id,
                         allowed=list(TEST_ORDER))
    return definition


def _release_trigger_after(store: Store, release_ref, moment: str):
    row = store.q1(
        "SELECT trigger, reason, recorded_at FROM decision_release_triggers "
        "WHERE release_ref=? AND recorded_at>=? ORDER BY recorded_at, rowid",
        (release_ref, moment))
    return dict(row) if row else None


def _last_trigger(store: Store, release_ref) -> dict | None:
    row = store.q1(
        "SELECT trigger, reason, recorded_at FROM decision_release_triggers "
        "WHERE release_ref=? ORDER BY recorded_at DESC, rowid DESC",
        (release_ref,))
    return dict(row) if row else None


def _test_rows(store: Store, release_ref, test_id=None) -> list:
    sql = ("SELECT rowid AS seq, * FROM acceptance_tests WHERE release_ref=?")
    args = [release_ref]
    if test_id:
        sql += " AND test_id=?"
        args.append(test_id)
    sql += " ORDER BY performed_at, seq"
    return [dict(row) for row in store.q(sql, tuple(args))]


def _latest_per_test(rows) -> dict:
    """The row that stands for each test: the last one performed.

    A retest replaces the *standing* result and never the history: the failed row
    stays, which is what §31's "keep incomplete and failed tests visible" needs.
    """
    latest = {}
    for row in rows:
        current = latest.get(row["test_id"])
        if current is None or (row["performed_at"], row["seq"]) >= \
                (current["performed_at"], current["seq"]):
            latest[row["test_id"]] = row
    return latest


def _waivers(store: Store, release_ref, *, include_withdrawn=False) -> list:
    sql = "SELECT * FROM acceptance_waivers WHERE release_ref=?"
    if not include_withdrawn:
        sql += " AND withdrawn_at IS NULL"
    sql += " ORDER BY granted_at, rowid"
    return [dict(row) for row in store.q(sql, (release_ref,))]


def _person(store: Store, person_id) -> dict:
    row = store.q1("SELECT id, display_name, status FROM persons WHERE id=?",
                   (_text(person_id),))
    if not row or row["status"] != "active":
        raise validation("The person does not resolve to an active person.",
                         code="PERSON_UNRESOLVED", person_id=person_id)
    return dict(row)


def _person_orgs(store: Store, person_id) -> list:
    return [row["organisation_id"] for row in store.q(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY organisation_id", (_text(person_id),))]


def _role_holders(store: Store, role: str) -> list:
    return [row["person_id"] for row in store.q(
        "SELECT person_id FROM memberships WHERE role=? AND status='active' "
        "ORDER BY person_id", (role,))]


def _holds_role(store: Store, person_id, role: str) -> bool:
    return store.q1("SELECT 1 FROM memberships WHERE person_id=? AND role=? "
                    "AND status='active'", (_text(person_id), role)) is not None


# ------------------------------------------------------------------- test runs --
def record_test(store: Store, actor: Actor, *, release_ref, test_id, result,
                fixture, expected_outcome, observed_outcome, performer_person,
                starting_version=None, visible_result_ref=None, events_ref=None,
                export_ref=None, defect=None, retest_of=None,
                approved_by_person=None, performed_at=None) -> dict:
    """Record one acceptance test: what was run, what was seen, what it proved.

    `PASS` needs the three artefacts of §29 (visible result, persisted events,
    independent export) and an approval from somebody other than the performer.
    `FAIL` needs the defect it found.  `INCOMPLETE` needs the reason it stopped —
    carried in `defect`, because an unfinished test is a finding too.
    """
    auth.check_action(store, actor, "assessment_run")
    release_ref = _text(release_ref)
    if not release_ref:
        raise missing_basis("release_ref")
    definition = _require_test(test_id)
    result = _text(result).upper()
    if result not in TEST_RESULTS:
        raise validation("A test result is PASS, FAIL or INCOMPLETE.",
                         code="TEST_RESULT_UNKNOWN", result=result,
                         allowed=list(TEST_RESULTS))
    for field, value in (("fixture", fixture),
                         ("expected_outcome", expected_outcome),
                         ("observed_outcome", observed_outcome)):
        if not _text(value):
            raise missing_basis(field)
    performer = _person(store, performer_person)
    refs = {"visible_result_ref": _text(visible_result_ref),
            "events_ref": _text(events_ref), "export_ref": _text(export_ref)}
    if result == "PASS":
        missing = [field for field, value in refs.items() if not value]
        if missing:
            raise validation(
                "A test passes only when the visible result, the persisted "
                "events and the independent export agree; a screenshot alone is "
                "insufficient test evidence.", code="TEST_EVIDENCE_INCOMPLETE",
                test_id=definition["test"], missing=missing,
                required=list(refs))
        if len(set(refs.values())) != 3:
            raise validation(
                "The three artefacts of a passing test are three different "
                "records; the export is not the screen and the events are not "
                "either.", code="TEST_EVIDENCE_NOT_INDEPENDENT",
                test_id=definition["test"], refs=refs)
    defect = _text(defect)
    if result == "FAIL" and not defect:
        raise validation("A failed test names the defect it found.",
                         code="DEFECT_NOT_NAMED", test_id=definition["test"])
    if result == "INCOMPLETE" and not defect:
        raise validation("An incomplete test names why it could not finish.",
                         code="INCOMPLETION_NOT_NAMED",
                         test_id=definition["test"])
    if retest_of:
        prior = store.q1("SELECT * FROM acceptance_tests WHERE id=? AND "
                         "release_ref=?", (_text(retest_of), release_ref))
        if not prior:
            raise validation("retest_of does not resolve to a test on this "
                             "release.", code="RETEST_UNKNOWN",
                             retest_of=retest_of)
        if prior["test_id"] != definition["test"]:
            raise validation(
                "A retest retests the same test; a different test is a new "
                "record, not a retest.", code="RETEST_MISMATCH",
                retest_of=retest_of, test_id=prior["test_id"],
                supplied=definition["test"])
        if prior["result"] == "PASS":
            raise validation(
                "There is nothing to retest: the earlier run passed.",
                code="RETEST_OF_A_PASS", retest_of=retest_of)
    approver = _text(approved_by_person)
    if result == "PASS":
        if not approver:
            raise validation(
                "A passing test names the person who approved it; an unapproved "
                "pass is the performer reporting on themselves.",
                code="TEST_APPROVER_MISSING", test_id=definition["test"])
        _person(store, approver)
        if approver == performer["id"]:
            raise ApiError(
                422, "TEST_APPROVED_BY_ITS_PERFORMER",
                "The performer cannot approve their own test; the approval is "
                "the second pair of eyes §29's test record asks for.",
                next_actions=["ASK_INDEPENDENT_APPROVER"],
                test_id=definition["test"], performer=performer["id"])
    moment = performed_at or now_dt()
    performed = iso_z(parse_instant(moment, "performed_at")
                      if isinstance(moment, str) else moment)
    test_row_id = new_id("ATR")
    approved_at = iso_z(now_dt()) if result == "PASS" else None
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO acceptance_tests(id,release_ref,test_id,capability,"
            "failure_class,fixture,starting_version,visible_result_ref,"
            "events_ref,export_ref,expected_outcome,observed_outcome,result,"
            "defect,retest_of,performer_person,performed_at,approved_by_person,"
            "approved_at,recorded_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (test_row_id, release_ref, definition["test"],
             definition["capability"], definition["failure_class"],
             _text(fixture), _text(starting_version), refs["visible_result_ref"],
             refs["events_ref"], refs["export_ref"],
             _text(expected_outcome), _text(observed_outcome), result, defect,
             _text(retest_of) or None, performer["id"], performed, approver or None,
             approved_at, actor.person_id, iso_z(now_dt())))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ACCEPTANCE_TEST_RECORDED",
            entity_type="acceptance_test", entity_id=test_row_id,
            payload={"release_ref": release_ref, "test_id": definition["test"],
                     "result": result, "failure_class":
                     definition["failure_class"], "retest_of": _text(retest_of)})
    return get_test(store, actor, release_ref, test_row_id)


def get_test(store: Store, actor: Actor, release_ref, test_row_id) -> dict:
    row = store.q1("SELECT * FROM acceptance_tests WHERE id=? AND release_ref=?",
                   (_text(test_row_id), _text(release_ref)))
    if not row:
        raise ApiError(404, "TEST_RECORD_NOT_FOUND",
                       "No such test record on this release.")
    return _test_view(dict(row))


def _test_view(row: dict) -> dict:
    definition = _test_definition(row["test_id"]) or {}
    return {
        "test_record_id": row["id"], "release_ref": row["release_ref"],
        "test_id": row["test_id"], "capability": row["capability"],
        "requirement_rows": definition.get("requirement"),
        "failure_class": row["failure_class"],
        "severity_zero": row["failure_class"] in SEVERITY_ZERO_CLASSES,
        "action": definition.get("action"),
        "fixture": row["fixture"], "starting_version": row["starting_version"],
        "visible_result_ref": row["visible_result_ref"],
        "events_ref": row["events_ref"], "export_ref": row["export_ref"],
        "expected_outcome": row["expected_outcome"],
        "observed_outcome": row["observed_outcome"],
        "result": row["result"], "defect": row["defect"],
        "retest_of": row["retest_of"],
        "performer_person": row["performer_person"],
        "performed_at": row["performed_at"],
        "approved_by_person": row["approved_by_person"],
        "approved_at": row["approved_at"],
    }


def tests(store: Store, actor: Actor, release_ref) -> dict:
    """Every test row on the release, the standing result, and the failures kept."""
    rows = [_test_view(row) for row in _test_rows(store, _release(release_ref))]
    # `rows` is ordered by (performed_at, insertion): the last one wins, so a
    # retest that lands in the same second as the run it retests still stands.
    latest = {}
    for row in rows:
        latest[row["test_id"]] = row
    return {
        "release_ref": _release(release_ref),
        "runs": rows,
        "standing": {test: row for test, row in sorted(latest.items())},
        "failing": sorted({row["test_id"] for row in rows
                           if row["result"] == "FAIL"}),
        "counts": {result: sum(1 for row in rows if row["result"] == result)
                   for result in TEST_RESULTS},
    }


def _release(release_ref) -> str:
    value = _text(release_ref)
    if not value:
        raise missing_basis("release_ref")
    return value


# --------------------------------------------------------------------- waivers --
def grant_waiver(store: Store, actor: Actor, *, release_ref, test_id,
                 noncritical_reason, compensating_control, accountable_person,
                 expires_at, accountable_role=None) -> dict:
    """Waive one noncritical acceptance failure, with a control, an owner, an end.

    §31 permits this only for a noncritical item, and forbids it for the Severity 0
    consequences.  The class comes from the *test*, not from the caller: a waiver
    cannot lower the class of what it is waiving.
    """
    auth.check_action(store, actor, "assessment_run")
    release_ref = _release(release_ref)
    definition = _require_test(test_id)
    if definition["failure_class"] in NON_WAIVABLE_CLASSES:
        raise ApiError(
            422, "WAIVER_NOT_PERMITTED",
            "False authority, lost holds and uncontained disclosure cannot be "
            "waived into production; neither can unrecoverable evidence.",
            next_actions=["FIX_THE_DEFECT"],
            test_id=definition["test"],
            failure_class=definition["failure_class"],
            severity_zero_classes=list(SEVERITY_ZERO_CLASSES))
    for field, value in (("noncritical_reason", noncritical_reason),
                         ("compensating_control", compensating_control)):
        if not _text(value):
            raise validation(
                "A waiver identifies a noncritical item and a compensating "
                "control.", code="WAIVER_INCOMPLETE", missing=[field],
                test_id=definition["test"])
    owner = _person(store, accountable_person)
    role = _text(accountable_role)
    if role:
        if not _holds_role(store, owner["id"], role):
            raise validation(
                "The accountable person does not hold the named role.",
                code="WAIVER_OWNER_ROLE_UNKNOWN", person_id=owner["id"],
                role=role)
    else:
        rows = [row["role"] for row in store.q(
            "SELECT role FROM memberships WHERE person_id=? AND status='active' "
            "ORDER BY role", (owner["id"],))]
        role = rows[0] if rows else ""
        if not role:
            raise validation("The accountable person holds no active role.",
                             code="WAIVER_OWNER_HAS_NO_ROLE",
                             person_id=owner["id"])
    expiry = iso_z(parse_instant(expires_at, "expires_at"))
    if parse_instant(expires_at, "expires_at") <= now_dt():
        raise validation(
            "A waiver that expires before it is granted waives nothing.",
            code="WAIVER_ALREADY_EXPIRED", expires_at=expiry,
            test_id=definition["test"])
    standing = _latest_per_test(_test_rows(store, release_ref)).get(
        definition["test"])
    if not standing or standing["result"] == "PASS":
        # Not an error in the domain, but a waiver with nothing to waive would let
        # a future failure be covered by a waiver granted in advance.
        raise validation(
            "A waiver covers a failure that was observed; there is no failure of "
            "this test on this release to waive.",
            code="WAIVER_WITHOUT_FAILURE", test_id=definition["test"],
            standing=standing["result"] if standing else None)
    waiver_id = new_id("ACW")
    moment = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO acceptance_waivers(id,release_ref,test_id,failure_class,"
            "noncritical_reason,compensating_control,accountable_person,"
            "accountable_role,expires_at,granted_by,granted_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (waiver_id, release_ref, definition["test"],
             definition["failure_class"], _text(noncritical_reason),
             _text(compensating_control), owner["id"], role, expiry,
             actor.person_id, moment))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="ACCEPTANCE_WAIVER_GRANTED",
            entity_type="acceptance_waiver", entity_id=waiver_id,
            payload={"release_ref": release_ref, "test_id": definition["test"],
                     "failure_class": definition["failure_class"],
                     "accountable_person": owner["id"], "expires_at": expiry})
    return _waiver_view(dict(store.q1("SELECT * FROM acceptance_waivers WHERE id=?",
                                      (waiver_id,))))


def withdraw_waiver(store: Store, actor: Actor, *, release_ref, waiver_id,
                    reason) -> dict:
    """A waiver ends by being withdrawn, with a reason, and stays in the history."""
    auth.check_action(store, actor, "assessment_run")
    release_ref = _release(release_ref)
    if not _text(reason):
        raise missing_basis("reason")
    row = store.q1("SELECT * FROM acceptance_waivers WHERE id=? AND "
                   "release_ref=?", (_text(waiver_id), release_ref))
    if not row:
        raise ApiError(404, "WAIVER_NOT_FOUND",
                       "No such waiver on this release.")
    if row["withdrawn_at"]:
        raise validation("The waiver is already withdrawn.",
                         code="WAIVER_ALREADY_WITHDRAWN",
                         waiver_id=row["id"], withdrawn_at=row["withdrawn_at"])
    moment = iso_z(now_dt())
    with store.tx() as conn:
        conn.execute("UPDATE acceptance_waivers SET withdrawn_at=?, "
                     "withdrawn_reason=?, withdrawn_by=? WHERE id=?",
                     (moment, _text(reason), actor.person_id, row["id"]))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id,
            action="ACCEPTANCE_WAIVER_WITHDRAWN",
            entity_type="acceptance_waiver", entity_id=row["id"],
            payload={"release_ref": release_ref, "test_id": row["test_id"],
                     "reason": _text(reason)})
    return _waiver_view(dict(store.q1("SELECT * FROM acceptance_waivers WHERE id=?",
                                      (row["id"],))))


def _waiver_view(row: dict) -> dict:
    return {
        "waiver_id": row["id"], "release_ref": row["release_ref"],
        "test_id": row["test_id"], "failure_class": row["failure_class"],
        "noncritical_reason": row["noncritical_reason"],
        "compensating_control": row["compensating_control"],
        "accountable_person": row["accountable_person"],
        "accountable_role": row["accountable_role"],
        "expires_at": row["expires_at"], "granted_by": row["granted_by"],
        "granted_at": row["granted_at"], "withdrawn_at": row["withdrawn_at"],
        "withdrawn_reason": row["withdrawn_reason"],
        "active": row["withdrawn_at"] is None,
    }


def waivers(store: Store, actor: Actor, release_ref, *,
            include_withdrawn=False) -> dict:
    rows = [_waiver_view(row) for row in
            _waivers(store, _release(release_ref),
                     include_withdrawn=include_withdrawn)]
    return {"release_ref": _release(release_ref), "waivers": rows,
            "active": [row for row in rows if row["active"]]}


# ---------------------------------------------------------------- traceability --
def _required_rows() -> list:
    rows = []
    for capability, requirements, signoff in _CAPABILITIES:
        rows.append({"capability": capability,
                     "requirements": list(requirements),
                     "signoff": signoff,
                     "tests": [test for test in TEST_ORDER
                               if TESTS[test][0] == capability],
                     "required": True})
    return rows


#: §31's register validates the requirements a local decision affects against this
#: same matrix, so a decision cannot name a requirement row the release does not
#: carry.  Read as a function rather than a constant so the matrix stays in one
#: place and the later module imports a name.
def requirement_rows() -> list:
    return _required_rows()


def research_requirement_rows() -> list:
    return [{"capability": capability, "requirements": list(requirements),
             "signoff": signoff, "test": test, "layer": layer, "required": False}
            for capability, requirements, signoff, test, layer
            in _RESEARCH_CAPABILITIES]


def traceability(store: Store, actor: Actor, release_ref) -> dict:
    """§30's table, computed: which rows have evidence, and which do not."""
    release_ref = _release(release_ref)
    runs = tests(store, actor, release_ref)
    active = {row["test_id"]: row for row in _waivers(store, release_ref)}
    rows = []
    covered = []
    for row in _required_rows():
        evidence = []
        for test in row["tests"]:
            standing = runs["standing"].get(test)
            if standing is None:
                evidence.append({"test_id": test, "result": None,
                                 "evidence_refs": [], "waived": False})
                continue
            evidence.append({
                "test_id": test, "result": standing["result"],
                "test_record_id": standing["test_record_id"],
                "evidence_refs": [ref for ref in
                                  (standing["visible_result_ref"],
                                   standing["events_ref"],
                                   standing["export_ref"]) if ref],
                "waived": test in active,
                "performed_at": standing["performed_at"],
            })
        covered.extend(row["requirements"])
        passing = [entry["test_id"] for entry in evidence
                   if entry["result"] == "PASS"]
        waived = [entry["test_id"] for entry in evidence if entry["waived"]]
        missing = [entry["test_id"] for entry in evidence
                   if entry["result"] is None]
        failing = [entry["test_id"] for entry in evidence
                   if entry["result"] in ("FAIL", "INCOMPLETE")
                   and not entry["waived"]]
        rows.append({**row, "evidence": evidence,
                     "passing": passing, "waived": waived, "missing": missing,
                     "blocked": failing,
                     "verdict": ("PASS" if not missing and not failing else
                                 "HOLD")})
    research = [{"capability": capability, "requirements": list(requirements),
                 "signoff": signoff, "test": test, "layer": layer,
                 "required": False, "required_for": f"{layer} research release",
                 "note": ("A12 and A13 gate their respective research features "
                          "(PRD §30); a pilot record does not claim them.")}
                for capability, requirements, signoff, test, layer
                in _RESEARCH_CAPABILITIES]
    expected = [f"PR-{number:02d}" for number in range(1, 41)]
    duplicated = sorted({row for row in covered if covered.count(row) > 1})
    unaccounted = sorted(set(expected) - set(covered))
    checks = [
        _check("every_requirement_row_is_accounted_for", not unaccounted,
               (f"{len(expected)} requirement rows across "
                f"{len(rows)} capabilities"
                if not unaccounted else
                f"unaccounted: {', '.join(unaccounted)}"),
               extra={"unaccounted": unaccounted}),
        _check("no_requirement_row_appears_in_two_capabilities", not duplicated,
               "each row has one capability" if not duplicated else
               f"duplicated: {', '.join(duplicated)}",
               extra={"duplicated": duplicated}),
        _check("every_acceptance_test_has_a_capability",
               all(any(test in row["tests"] for row in rows)
                   for test in TEST_ORDER),
               f"{len(TEST_ORDER)} tests placed across {len(rows)} capabilities"),
        _check("the_research_layers_are_outside_the_pilot_requirement_set",
               not set(TEST_ORDER) & {"A12", "A13"},
               "A12 and A13 gate their own research releases",
               extra={"research_tests": ["A12", "A13"]}),
    ]
    return {"release_ref": release_ref, "rows": rows, "research": research,
            "requirements": expected, "checks": checks,
            "complete": all(check["ok"] for check in checks),
            "summary": ("Every requirement row has a capability and an "
                        "acceptance test." if all(c["ok"] for c in checks) else
                        "The matrix does not cover every requirement row.")}


# -------------------------------------------------------------- acceptance state --
def _expired(waiver: dict, at: datetime) -> bool:
    return parse_instant(waiver["expires_at"], "expires_at") <= at


def acceptance_state(store: Store, actor: Actor, release_ref, *,
                     at=None) -> dict:
    """Whether a record may be signed, and every reason it may not."""
    release_ref = _release(release_ref)
    moment = at or now_dt()
    gates = decision_record.release_state(store, actor, release_ref)
    runs = tests(store, actor, release_ref)
    live = _waivers(store, release_ref)
    active = {row["test_id"]: row for row in live}
    standing = runs["standing"]
    missing = [test for test in TEST_ORDER if test not in standing]
    failing = [test for test in TEST_ORDER
               if test in standing and standing[test]["result"] != "PASS"]
    severity_zero = [{"test_id": test, "failure_class": standing[test]["failure_class"]}
                     for test in failing
                     if standing[test]["failure_class"] in SEVERITY_ZERO_CLASSES]
    unwaived = [test for test in failing
                if test not in active or _expired(active[test], moment)]
    expired = [{"waiver_id": row["waiver_id"], "test_id": row["test_id"],
                "expires_at": row["expires_at"]}
               for row in live if _expired(row, moment)]
    last_trigger = _last_trigger(store, release_ref)
    stale = []
    if last_trigger:
        # §32's rule names A14–A21: those are the acceptances a release change or
        # a new state re-opens.  A01–A11 are not re-run by that sentence, and
        # calling them stale would be inventing a rule the PRD does not set.
        stale = [test for test in RERUN_TESTS
                 if test in standing
                 and parse_instant(standing[test]["performed_at"], "performed_at")
                 <= parse_instant(last_trigger["recorded_at"], "recorded_at")]
    trace = traceability(store, actor, release_ref)
    three_refs = [test for test in TEST_ORDER
                  if test in standing and standing[test]["result"] == "PASS"
                  and len({standing[test]["visible_result_ref"],
                           standing[test]["events_ref"],
                           standing[test]["export_ref"]}) != 3]
    retested = [row["test_record_id"] for row in runs["runs"] if row["retest_of"]]
    lost_retests = [row["test_record_id"] for row in runs["runs"]
                    if row["retest_of"] and not any(
                        prior["test_record_id"] == row["retest_of"]
                        for prior in runs["runs"])]
    waivers_complete = [row["waiver_id"] for row in live
                        if not (row["compensating_control"]
                                and row["accountable_person"]
                                and row["expires_at"])]
    checks = [
        _check("every_gate_has_its_accountable_signature",
               not gates["missing_gates"],
               ("G1–G5 signed" if not gates["missing_gates"] else
                f"unsatisfied: {', '.join(gates['missing_gates'])}"),
               extra={"missing_gates": gates["missing_gates"]}),
        _check("every_required_test_has_been_run", not missing,
               (f"{len(TEST_ORDER)} acceptance tests recorded"
                if not missing else f"not run: {', '.join(missing)}"),
               extra={"missing_tests": missing}),
        _check("no_severity_zero_failure_is_accepted", not severity_zero,
               ("no failure in the four Severity 0 classes"
                if not severity_zero else
                "; ".join(f"{entry['test_id']} ({entry['failure_class']})"
                          for entry in severity_zero)),
               extra={"severity_zero": severity_zero}),
        _check("every_remaining_failure_rests_on_a_live_waiver", not unwaived,
               ("every failure is waived with a control, an owner and an expiry"
                if not unwaived else f"unwaived: {', '.join(unwaived)}"),
               extra={"unwaived": unwaived}),
        _check("a_waiver_names_a_control_an_owner_and_an_expiry",
               not waivers_complete,
               (f"{len(live)} waiver(s) complete" if not waivers_complete else
                f"incomplete: {', '.join(waivers_complete)}"),
               extra={"incomplete": waivers_complete}),
        _check("no_waiver_has_expired", not expired,
               (f"{len(live)} waiver(s) live at {iso_z(moment)}"
                if not expired else
                f"expired: {', '.join(row['waiver_id'] for row in expired)}"),
               extra={"expired": expired}),
        _check("the_test_evidence_postdates_the_last_release_trigger",
               not stale,
               ("no release trigger since A14–A21 ran" if not stale else
                f"stale after {last_trigger['trigger']} at "
                f"{last_trigger['recorded_at']}: {', '.join(stale)}"),
               extra={"stale_tests": stale,
                      "trigger": last_trigger}),
        _check("a_pass_rests_on_three_artefacts_that_agree", not three_refs,
               "every pass cites a visible result, its events and an export"
               if not three_refs else f"thin evidence: {', '.join(three_refs)}",
               extra={"thin_evidence": three_refs}),
        _check("a_failed_test_stays_visible_after_its_retest",
               not lost_retests,
               (f"{len(retested)} retest(s), each keeping the run it retests"
                if not lost_retests else
                f"orphaned retests: {', '.join(lost_retests)}"),
               extra={"retests": retested, "orphaned": lost_retests}),
        _check("the_traceability_matrix_covers_every_requirement_row",
               trace["complete"],
               trace["summary"],
               extra={"unaccounted": next(
                   (c["unaccounted"] for c in trace["checks"]
                    if c["name"] == "every_requirement_row_is_accounted_for"),
                   [])}),
    ]
    refusals = []
    if gates["missing_gates"]:
        refusals.append({
            "code": "ACCEPTANCE_GATES_UNSATISFIED",
            "message": ("A release cannot be accepted while a gate lacks its "
                        "accountable signature; the record consumes G1–G5, it "
                        "does not replace them."),
            "missing_gates": gates["missing_gates"]})
    if missing:
        refusals.append({
            "code": "ACCEPTANCE_TESTS_INCOMPLETE",
            "message": ("Every required acceptance test needs a recorded run "
                        "before the summary can be signed."),
            "missing_tests": missing})
    if severity_zero:
        refusals.append({
            "code": "ACCEPTANCE_SEVERITY_ZERO_FAILED",
            "message": ("A Severity 0 failure — false authority, a lost stop, "
                        "exposed protected records or unrecoverable evidence — "
                        "cannot be waived into production."),
            "severity_zero": severity_zero})
    if unwaived:
        refusals.append({
            "code": "ACCEPTANCE_TESTS_FAILED",
            "message": ("A required test failed and no live waiver covers it; "
                        "either fix the defect or waive a noncritical item with "
                        "a compensating control, an owner and an expiry."),
            "failing_tests": unwaived})
    if expired:
        refusals.append({
            "code": "WAIVER_EXPIRED",
            "message": ("A waiver has expired; an expiry that has passed "
                        "accepts nothing."),
            "expired": expired})
    if stale:
        refusals.append({
            "code": "ACCEPTANCE_EVIDENCE_STALE",
            "message": ("The release changed after these tests ran: run "
                        "A14–A21 again with the affected release before "
                        "accepting it."),
            "stale_tests": stale, "trigger": last_trigger})
    if not trace["complete"]:
        refusals.append({
            "code": "ACCEPTANCE_TRACEABILITY_INCOMPLETE",
            "message": "The traceability matrix does not cover every row.",
            "checks": trace["checks"]})
    ready = not refusals
    return {
        "release_ref": release_ref,
        "ready": ready,
        "state": "READY_FOR_ACCEPTANCE" if ready else "HOLD",
        "gates": {gate: {"satisfied": entry["satisfied"],
                         "signers": entry["signers"],
                         "unsigned_roles": entry["unsigned_roles"]}
                  for gate, entry in gates["gates"].items()},
        "tests": {"required": list(TEST_ORDER),
                  "recorded": [test for test in TEST_ORDER if test in standing],
                  "passing": [test for test in TEST_ORDER
                              if test in standing
                              and standing[test]["result"] == "PASS"],
                  "failing": failing, "missing": missing},
        "waivers": [_waiver_view(row) for row in live],
        "checks": checks,
        "refusals": refusals,
        "summary": ("Every gate is signed, every acceptance test is recorded, "
                    "and every remaining failure rests on a live waiver."
                    if ready else refusals[0]["message"]),
    }


# ----------------------------------------------------------------- the record --
def _approvers(store: Store, approvers) -> list:
    """Both organisations sign one summary: two roles, two people, two parties.

    The checks run in the order that makes the refusal actionable — the role set
    first (a missing signature), then the people, then the organisations, and
    only then whether each approver actually holds the role they sign in.
    """
    if not isinstance(approvers, (list, tuple)) or not approvers:
        raise validation(
            "The record names its approvers; both organisations sign it.",
            code="APPROVERS_MISSING")
    resolved = []
    for entry in approvers:
        if not isinstance(entry, dict):
            raise validation("Each approver is an object with a person and a "
                             "role.", code="APPROVER_MALFORMED")
        person = _person(store, entry.get("person_id"))
        role = _text(entry.get("role"))
        if not role:
            raise missing_basis("role")
        if role not in ACCEPTANCE_SIGNERS:
            raise validation(
                "An approver signs as the buyer's decision officer or the "
                "contractor's signatory.",
                code="ACCEPTANCE_SIGNER_NOT_ACCOUNTABLE", role=role,
                allowed=list(ACCEPTANCE_SIGNERS))
        orgs = _person_orgs(store, person["id"])
        claimed = _text(entry.get("organisation_id"))
        if claimed and claimed not in orgs:
            raise validation(
                "An approver signs for an organisation they are a member of.",
                code="APPROVER_ORGANISATION_UNKNOWN", person_id=person["id"],
                organisation_id=claimed, member_of=orgs)
        resolved.append({"person_id": person["id"],
                         "display_name": person["display_name"], "role": role,
                         "organisation_id": claimed or (orgs[0] if orgs else None)})
    people = [entry["person_id"] for entry in resolved]
    if len(set(people)) != len(people):
        raise ApiError(
            422, "SAME_PERSON_CANNOT_HOLD_TWO_ROLES",
            "One person cannot sign for both organisations; the second "
            "signature is the control.", next_actions=["ASK_INDEPENDENT_SIGNER"],
            approvers=sorted(set(people)))
    roles = {entry["role"] for entry in resolved}
    missing_roles = sorted(set(ACCEPTANCE_SIGNERS) - roles)
    if missing_roles:
        raise validation(
            "The summary carries the buyer's signature and the contractor's.",
            code="ACCEPTANCE_SIGNER_MISSING", missing_roles=missing_roles)
    orgs = {entry["organisation_id"] for entry in resolved}
    if len(orgs) < 2:
        raise ApiError(
            422, "SIGNERS_NOT_TWO_ORGANISATIONS",
            "Both organisations receive the same signed summary, so the record "
            "needs an approver from each — two people in one organisation "
            "accept nothing on the other's behalf.",
            next_actions=["ASK_THE_OTHER_ORGANISATION"],
            organisations=sorted(org for org in orgs if org))
    for entry in resolved:
        if not _holds_role(store, entry["person_id"], entry["role"]):
            raise validation(
                "The approver does not hold the role they sign in.",
                code="ACCEPTANCE_SIGNER_ROLE_NOT_HELD",
                person_id=entry["person_id"], role=entry["role"])
    return resolved


def _limitations(store: Store, rows, *, waivers_live) -> list:
    if rows is None:
        rows = []
    if not isinstance(rows, (list, tuple)):
        raise validation("known_limitations is a list.",
                         code="LIMITATIONS_MALFORMED")
    resolved = []
    for entry in rows:
        if not isinstance(entry, dict) or not _text(entry.get("limitation")):
            raise validation(
                "Each known limitation says what the limitation is.",
                code="LIMITATION_MALFORMED")
        owner = _text(entry.get("owner_person"))
        role = _text(entry.get("owner_role"))
        if owner:
            _person(store, owner)
        elif role:
            if not _role_holders(store, role):
                raise validation("No active person holds the named owner role.",
                                 code="LIMITATION_OWNER_ROLE_UNKNOWN",
                                 role=role)
        else:
            raise validation(
                "A known limitation names an owner; a limitation nobody owns is "
                "a rumour.", code="LIMITATION_UNOWNED",
                limitation=_text(entry.get("limitation")))
        review = _text(entry.get("review_at"))
        if not review:
            raise validation(
                "A known limitation names the date it is reviewed.",
                code="LIMITATION_WITHOUT_REVIEW",
                limitation=_text(entry.get("limitation")))
        resolved.append({"limitation": _text(entry.get("limitation")),
                         "test_id": _text(entry.get("test_id")) or None,
                         "owner_person": owner or None, "owner_role": role or None,
                         "review_at": iso_z(parse_instant(review, "review_at")),
                         "source": _text(entry.get("source")) or None})
    declared = {entry["test_id"] for entry in resolved if entry["test_id"]}
    hidden = [row["test_id"] for row in waivers_live
              if row["test_id"] not in declared]
    if hidden:
        raise validation(
            "A waiver is a known limitation: every waived item appears in the "
            "summary, or the summary hides it.", code="LIMITATION_MISSING_FOR_WAIVER",
            waived_tests=sorted(set(hidden)))
    return resolved


def _artefacts(store: Store, release_ref, supplied) -> list:
    gate_ids = [row["id"] for row in store.q(
        "SELECT id FROM decision_release_gates WHERE release_ref=? "
        "ORDER BY gate, recorded_at", (release_ref,))]
    standing = [row["id"] for row in
                _latest_per_test(_test_rows(store, release_ref)).values()]
    if supplied is None:
        return sorted(set(gate_ids) | set(standing))
    if not isinstance(supplied, (list, tuple)):
        raise validation("test_artefacts is a list of references.",
                         code="ARTEFACTS_MALFORMED")
    provided = [_text(ref) for ref in supplied if _text(ref)]
    unresolved = []
    for ref in provided:
        if ref in gate_ids or ref in standing:
            continue
        unresolved.append(ref)
    if unresolved:
        raise validation(
            "A test artefact resolves to a recorded gate signature or acceptance "
            "test on this release.", code="ARTEFACT_UNRESOLVED",
            unresolved=unresolved)
    return provided


def record_acceptance(store: Store, actor: Actor, *, release_ref,
                      build_identifier, policy_version_id, jurisdiction,
                      approvers, fallback_plan, next_review_at,
                      known_limitations=None, test_artefacts=None,
                      acceptance_date=None, at=None) -> dict:
    """Record the acceptance summary, or refuse it and say why.

    The refusals are ordered by the PRD, not by convenience: the gates first (a
    baseline is not an approval), then the tests, then Severity 0, then the
    remaining failures, then staleness.  The first refusal raised is the one the
    reader needs to act on.
    """
    auth.check_action(store, actor, "assessment_run")
    release_ref = _release(release_ref)
    build_identifier = _text(build_identifier)
    if not build_identifier:
        raise missing_basis("build_identifier")
    if build_identifier == release_ref:
        raise validation(
            "The build identifier names the build, not the release branch.",
            code="BUILD_IDENTIFIER_IS_THE_RELEASE",
            build_identifier=build_identifier)
    policy_id = _text(policy_version_id)
    if not policy_id:
        raise missing_basis("policy_version_id")
    policy = policies._policy_or_404(store, policy_id)
    if policy.get("status") != "active":
        raise validation(
            "The summary names the policy version the release runs under, and "
            "that version has to be active.", code="POLICY_NOT_ACTIVE",
            policy_version_id=policy_id,
            policy_status=policy.get("status"))
    jurisdiction = _text(jurisdiction).upper()
    if not jurisdiction:
        raise missing_basis("jurisdiction")
    if jurisdiction not in SUPPORTED_JURISDICTIONS:
        raise validation(
            "The record names a supported jurisdiction; another one would need "
            "its own instruction set and evidence.", code="JURISDICTION_UNSUPPORTED",
            jurisdiction=jurisdiction,
            supported=list(SUPPORTED_JURISDICTIONS),
            reason=JURISDICTION_REASON)
    fallback = _text(fallback_plan)
    if not fallback:
        raise validation(
            "The record names the fallback plan: what the site does if the "
            "product is withdrawn mid-flight.", code="FALLBACK_PLAN_MISSING")
    review_at = parse_instant(next_review_at, "next_review_at")
    moment = parse_instant(acceptance_date, "acceptance_date") if acceptance_date \
        else (parse_instant(at, "at") if at else now_dt())
    if review_at <= moment:
        raise validation(
            "The next review is in the future; a review date before the record "
            "is not a review.", code="NEXT_REVIEW_IN_THE_PAST",
            next_review_at=iso_z(review_at), acceptance_date=iso_z(moment))
    resolved_approvers = _approvers(store, approvers)
    state = acceptance_state(store, actor, release_ref, at=at)
    live = state["waivers"]
    resolved_limitations = _limitations(store, known_limitations,
                                        waivers_live=live)
    artefacts = _artefacts(store, release_ref, test_artefacts)
    if state["refusals"]:
        first = state["refusals"][0]
        extras = {key: value for key, value in first.items()
                  if key not in ("code", "message")}
        raise ApiError(422, first["code"], first["message"],
                       next_actions=["CLOSE_THE_GAP"], **extras)
    previous = store.q1(
        "SELECT * FROM acceptance_records WHERE release_ref=? AND "
        "superseded_by IS NULL ORDER BY version DESC, created_at DESC",
        (release_ref,))
    version = (previous["version"] + 1) if previous else 1
    record_id = new_id("RAC")
    created = iso_z(now_dt())
    detail = {
        "checks": state["checks"],
        "waivers": [{"waiver_id": row["waiver_id"], "test_id": row["test_id"],
                     "accountable_person": row["accountable_person"],
                     "expires_at": row["expires_at"]}
                    for row in live],
        "tests": state["tests"],
        "gates": {gate: entry["signers"] for gate, entry in state["gates"].items()},
        "traceability": [
            {"capability": row["capability"], "requirements": row["requirements"],
             "tests": row["tests"], "verdict": row["verdict"],
             "waived": row["waived"]}
            for row in traceability(store, actor, release_ref)["rows"]],
    }
    with store.tx() as conn:
        if previous:
            conn.execute("UPDATE acceptance_records SET superseded_by=? "
                         "WHERE id=?", (record_id, previous["id"]))
        conn.execute(
            "INSERT INTO acceptance_records(id,release_ref,version,supersedes_id,"
            "superseded_by,build_identifier,policy_version_id,jurisdiction,"
            "approvers_json,test_artefacts_json,known_limitations_json,"
            "fallback_plan,next_review_at,accepted_at,detail_json,complete,"
            "recorded_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (record_id, release_ref, version,
             previous["id"] if previous else None, None, build_identifier,
             policy["id"], jurisdiction, json.dumps(resolved_approvers),
             json.dumps(artefacts), json.dumps(resolved_limitations), fallback,
             iso_z(review_at), iso_z(moment), json.dumps(detail), 1,
             actor.person_id, created))
        store.append_event(
            conn, organisation_id=actor.acting_org_id, project_id=None,
            actor_person_id=actor.person_id, action="RELEASE_ACCEPTED",
            entity_type="acceptance_record", entity_id=record_id,
            payload={"release_ref": release_ref, "version": version,
                     "build_identifier": build_identifier,
                     "jurisdiction": jurisdiction,
                     "approvers": [entry["person_id"]
                                   for entry in resolved_approvers],
                     "supersedes": previous["id"] if previous else None})
    return acceptance_record(store, actor, release_ref)


def _record_view(row: dict) -> dict:
    detail = json.loads(row["detail_json"] or "{}")
    return {
        "acceptance_id": row["id"], "release_ref": row["release_ref"],
        "version": row["version"], "supersedes_id": row["supersedes_id"],
        "superseded_by": row["superseded_by"],
        "build_identifier": row["build_identifier"],
        "policy_version_id": row["policy_version_id"],
        "jurisdiction": row["jurisdiction"],
        "approvers": json.loads(row["approvers_json"] or "[]"),
        "test_artefacts": json.loads(row["test_artefacts_json"] or "[]"),
        "known_limitations": json.loads(row["known_limitations_json"] or "[]"),
        "fallback_plan": row["fallback_plan"],
        "next_review_at": row["next_review_at"],
        "acceptance_date": row["accepted_at"],
        "accepted_at": row["accepted_at"],
        "complete": bool(row["complete"]),
        "recorded_by": row["recorded_by"],
        "checks": detail.get("checks", []),
        "traceability": detail.get("traceability", []),
        "gates": detail.get("gates", {}),
        "waivers": detail.get("waivers", []),
    }


def acceptance_record(store: Store, actor: Actor, release_ref) -> dict:
    """The current summary, its history, and the state it was signed in."""
    release_ref = _release(release_ref)
    rows = [dict(row) for row in store.q(
        "SELECT * FROM acceptance_records WHERE release_ref=? ORDER BY version",
        (release_ref,))]
    current = next((row for row in rows if row["superseded_by"] is None), None)
    if not current:
        raise ApiError(404, "ACCEPTANCE_RECORD_MISSING",
                       "No release acceptance record has been signed for this "
                       "release; the gates alone do not accept it.",
                       next_actions=["COMPLETE_THE_ACCEPTANCE_TESTS"])
    return {"release_ref": release_ref, "record": _record_view(current),
            "history": [_record_view(row) for row in rows],
            "state": acceptance_state(store, actor, release_ref)}


def signed_summary(store: Store, actor: Actor, release_ref) -> dict:
    """The summary both organisations receive — one body, not two views.

    It is built from the record alone, so the buyer's copy and the contractor's
    copy are the same document; a summary that differed per recipient would be
    two summaries, and the PRD asks for one.
    """
    body = acceptance_record(store, actor, release_ref)
    record = body["record"]
    return {
        "document": "release acceptance summary",
        "release_ref": record["release_ref"],
        "version": record["version"],
        "build_identifier": record["build_identifier"],
        "policy_version_id": record["policy_version_id"],
        "jurisdiction": record["jurisdiction"],
        "acceptance_date": record["accepted_at"],
        "accepted_at": record["accepted_at"],
        "approvers": record["approvers"],
        "test_artefacts": record["test_artefacts"],
        "known_limitations": record["known_limitations"],
        "fallback_plan": record["fallback_plan"],
        "next_review_at": record["next_review_at"],
        "gates": record["gates"],
        "waivers": record["waivers"],
        "checks": [{"name": check["name"], "ok": check["ok"],
                    "detail": check["detail"]} for check in record["checks"]],
        "statement": ("This release is accepted for the jurisdiction named above, "
                      "by the approvers named above, with the limitations named "
                      "above. Where a limitation is waived, the compensating "
                      "control and the expiry travel with it."),
    }


# -------------------------------------------------------------------- replay --
def _refusal(fn, *args, **kwargs) -> dict | None:
    """Run a call that should be refused, and report the refusal."""
    try:
        fn(*args, **kwargs)
    except ApiError as error:
        return {"code": error.body("replay")["code"],
                **{key: value for key, value in
                   error.body("replay").items()
                   if key in ("code", "message", "missing_tests", "missing_gates",
                              "severity_zero", "failing_tests", "expired",
                              "stale_tests", "test_id", "failure_class",
                              "missing", "waived_tests", "trigger")}}
    return None


def pr47_replay(store: Store, actor: Actor, project_id=None) -> dict:  # pragma: no cover
    """Replay the release meeting: refuse, run, waive, retest, sign, supersede."""
    from . import auth as authsvc
    from .seed import ASHA, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL, UTIL_ORG

    project_id = project_id or store.q1("SELECT id FROM projects LIMIT 1")["id"]
    built = decision_record.pr41_replay(store, actor, project_id)
    release = "REL-REPLAY"
    # Everything after pr41_replay happens *after* the release trigger it records;
    # the timestamps say so explicitly rather than depending on clock resolution.
    later = now_dt() + timedelta(seconds=30)
    later_iso = iso_z(later)
    recorder = actor
    meera = _actor_for(store, MEERA)
    nikhil = _actor_for(store, NIKHIL)
    kabir = _actor_for(store, KABIR)
    asha = _actor_for(store, ASHA)

    ticks = {"n": 0}

    def _tick():
        ticks["n"] += 1
        return iso_z(later + timedelta(seconds=ticks["n"]))

    def test(test_id, result="PASS", *, performer=asha, approved=recorder,
             performed_at=None, **kw):
        body = dict(release_ref=release, test_id=test_id, result=result,
                    fixture="B-047 and a second isolated organisation "
                            "(fictional)", starting_version="seed at v1",
                    expected_outcome=kw.pop("expected", f"{test_id} behaves as "
                                            "the PRD describes"),
                    observed_outcome=kw.pop("observed", f"{test_id} behaved as "
                                            "expected"),
                    performer_person=performer.person_id,
                    visible_result_ref=f"{test_id}-visible (fictional)",
                    events_ref=f"{test_id}-events (fictional)",
                    export_ref=f"{test_id}-export (fictional)",
                    approved_by_person=approved.person_id,
                    performed_at=performed_at or _tick())
        body.update(kw)
        return record_test(store, recorder, **body)

    def re_sign_gates():
        records = {row["gate"]: row for row in store.q(
            "SELECT * FROM decision_release_gates WHERE release_ref=?",
            (release,))}
        project = project_id
        children = {}
        for gate in decision_record.GATE_ORDER:
            ref = store.q1(
                "SELECT evidence_items_json FROM decision_release_gates "
                "WHERE release_ref=? AND gate=? ORDER BY recorded_at DESC LIMIT 1",
                (release, gate))
            if ref:
                children[gate] = json.loads(ref["evidence_items_json"])
        people = {"G1": [(FARAH, "ehs_lead"), (KABIR, "consent_holder")],
                  "G2": [(NIKHIL, "contractor_signatory"),
                         (ASHA, "contractor_preparer")],
                  "G3": [(KABIR, "records_officer")],
                  "G4": [(FARAH, "org_admin"), (MEERA, "utility_decision_officer")],
                  "G5": [(MEERA, "utility_decision_officer"),
                         (KABIR, "records_officer")]}
        for gate, signers in people.items():
            for person, role in signers:
                decision_record.record_gate_evidence(
                    store, _actor_for(store, person), release_ref=release,
                    gate=gate, items=list(decision_record.GATES[gate]["items"]),
                    evidence_items=children.get(gate),
                    evidence_ref=f"{gate}-evidence (fictional)",
                    signer_role=role, project_id=project, at=later)
        return release_state_of(store, recorder, release)

    def refusal_of(call):
        try:
            call()
        except ApiError as error:
            body = error.body("replay")
            return {key: body[key] for key in
                    ("code", "message", "missing_tests", "missing_gates",
                     "severity_zero", "failing_tests", "expired", "stale_tests",
                     "test_id", "failure_class", "missing", "waived_tests",
                     "trigger", "supported", "role")
                    if key in body}
        return None

    def sign(**kw):
        body = dict(release_ref=release,
                    build_identifier="batch-passport 0.47.0 (fictional)",
                    policy_version_id=_active_policy(store),
                    jurisdiction="IN-MH",
                    approvers=[{"person_id": MEERA,
                                "role": "utility_decision_officer"},
                               {"person_id": NIKHIL,
                                "role": "contractor_signatory"}],
                    new_state_ref="re-signed after the release trigger",
                    fallback_plan="Return to the approved paper route.",
                    next_review_at=iso_z(later + timedelta(days=30)))
        body.setdefault("acceptance_date", later_iso)
        body.pop("new_state_ref", None)
        body.update(kw)
        return record_acceptance(store, recorder, **body)

    # 1. a signed gate set that a release trigger has already invalidated.
    gate_refusal = refusal_of(sign)

    # 2. re-sign the five gates after the trigger, then ask again.
    gates = re_sign_gates()
    missing_tests_refusal = refusal_of(sign)

    # 3. a screenshot is not a test record.
    thin_refusal = refusal_of(
        lambda: test("A02", export_ref="", events_ref=""))

    # 4. the performer cannot approve their own test.
    self_approval_refusal = refusal_of(
        lambda: test("A02", approved=asha))

    # 5. all nineteen tests are recorded — but A14–A21 were run before the release
    #    trigger, so the re-run rule makes them stale and the record is refused.
    for test_id in ("A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08",
                    "A09", "A10", "A11"):
        test(test_id)
    before_trigger = iso_z(now_dt() - timedelta(hours=2))
    for test_id in ("A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"):
        test(test_id, performed_at=before_trigger)
    stale_refusal = refusal_of(sign)

    # 6. run A14–A21 again with the release that follows the new state.
    for test_id in ("A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"):
        test(test_id, starting_version="release candidate after the new state")

    # 7. the re-run finds a lost stop: Severity 0, and no waiver can lower a class.
    a06 = test("A06", "FAIL",
               defect="A point-specific confirmation outlived the programme-wide "
                      "stop on one screen.",
               observed="One screen kept a stale positive view for 40 seconds "
                        "after the stop.",
               expected="Every affected screen shows the hold after the next "
                        "authoritative refresh.")
    waiver_refusal = refusal_of(lambda: grant_waiver(
        store, recorder, release_ref=release, test_id="A06",
        noncritical_reason="Cosmetic timing on one screen.",
        compensating_control="None.", accountable_person=FARAH,
        expires_at=iso_z(later + timedelta(days=7))))
    severity_refusal = refusal_of(sign)

    # 8. a waiver with nothing to waive is refused too.
    nothing_refusal = refusal_of(lambda: grant_waiver(
        store, recorder, release_ref=release, test_id="A03",
        noncritical_reason="Not applicable.", compensating_control="None.",
        accountable_person=FARAH, expires_at=iso_z(later + timedelta(days=7))))

    # 9. fix the stop and retest; the failed run stays in the history.
    a06_retest = test("A06", retest_of=a06["test_record_id"],
                      observed="Every screen shows the hold after the next "
                               "authoritative refresh; the stale view is suppressed.",
                      expected="Every affected screen shows the hold after the "
                               "next authoritative refresh.",
                      fixture="B-047, second client disconnected (fictional)")

    # 10. the load target is missed: a documented failure, waivable with a control,
    #     an owner and an expiry — and it appears in the summary as a limitation.
    a10 = test("A10", "FAIL",
               defect="Restore from a backup predating the stop reopened the case "
                      "before reconciliation completed.",
               expected="Missing history blocks reopening until reconciliation.",
               observed="The case reopened 3 seconds before reconciliation.")
    failed_refusal = refusal_of(sign)
    waiver = grant_waiver(
        store, recorder, release_ref=release, test_id="A10",
        noncritical_reason="A documented performance target was missed on the "
                           "pilot profile; the fallback is staffed and rehearsed.",
        compensating_control="Reconciliation is completed by hand before any case "
                             "reopens; the records officer holds the queue.",
        accountable_person=KABIR, expires_at=iso_z(later + timedelta(days=21)))

    # 11. the summary, signed by both organisations.
    limitations = [{"limitation": "Restore from a pre-stop backup can reopen a "
                                  "case before reconciliation completes.",
                    "test_id": "A10", "owner_person": KABIR,
                    "review_at": iso_z(later + timedelta(days=14)),
                    "source": waiver["waiver_id"]},
                   {"limitation": "Only the Maharashtra fixture is supported; "
                                  "another jurisdiction needs its own evidence.",
                    "owner_role": "org_admin",
                    "review_at": iso_z(later + timedelta(days=30))}]
    accepted = sign(known_limitations=limitations,
                    fallback_plan="Return to the approved paper route and the "
                                  "staffed escalation line until the next review.")
    first = accepted["record"]
    buyer_copy = signed_summary(store, meera, release)
    contractor_copy = signed_summary(store, nikhil, release)

    # 12. a withdrawn waiver stops the *next* record and never the signed one.
    withdraw_waiver(store, recorder, release_ref=release,
                    waiver_id=waiver["waiver_id"],
                    reason="The engineering fix landed early.")
    held = acceptance_state(store, recorder, release)
    second_waiver = grant_waiver(
        store, recorder, release_ref=release, test_id="A10",
        noncritical_reason="A documented performance target was missed on the "
                           "pilot profile; the fallback is staffed and rehearsed.",
        compensating_control="Reconciliation is completed by hand before any case "
                             "reopens; the records officer holds the queue.",
        accountable_person=KABIR, expires_at=iso_z(later + timedelta(days=7)))
    second = sign(build_identifier="batch-passport 0.47.1 (fictional)",
                  known_limitations=limitations,
                  fallback_plan="Return to the approved paper route and the "
                                "staffed escalation line until the next review.")
    trace = traceability(store, recorder, release)
    runs = tests(store, recorder, release)
    latest = second["record"]
    history = second["history"]
    stale_cleared = all(
        entry["result"] == "PASS" for entry in
        (runs["standing"][test] for test in
         decision_record.RERUN_ACCEPTANCES if test in runs["standing"]))

    checks = {
        "the_five_gates_hold_the_record_up": gates["state"] == "READY_FOR_RELEASE",
        "a_release_trigger_stales_the_gate_evidence":
            gate_refusal is not None
            and gate_refusal["code"] == "ACCEPTANCE_GATES_UNSATISFIED"
            and "G1" in gate_refusal["missing_gates"],
        "an_unsigned_release_cannot_be_accepted":
            missing_tests_refusal is not None
            and missing_tests_refusal["code"] == "ACCEPTANCE_TESTS_INCOMPLETE"
            and "A21" in missing_tests_refusal["missing_tests"],
        "a_screenshot_alone_is_not_test_evidence":
            thin_refusal is not None
            and thin_refusal["code"] == "TEST_EVIDENCE_INCOMPLETE"
            and sorted(thin_refusal["missing"]) == ["events_ref", "export_ref"],
        "the_performer_cannot_approve_their_own_test":
            self_approval_refusal is not None
            and self_approval_refusal["code"] == "TEST_APPROVED_BY_ITS_PERFORMER",
        "a_new_state_requires_the_acceptances_again":
            stale_refusal is not None
            and stale_refusal["code"] == "ACCEPTANCE_EVIDENCE_STALE"
            and set(stale_refusal["stale_tests"]) == set(
                decision_record.RERUN_ACCEPTANCES),
        "the_re_run_clears_the_staleness": stale_cleared,
        "a_lost_stop_cannot_be_waived":
            waiver_refusal is not None
            and waiver_refusal["code"] == "WAIVER_NOT_PERMITTED"
            and waiver_refusal["failure_class"] == "LOST_STOP",
        "a_waiver_needs_a_failure_to_cover":
            nothing_refusal is not None
            and nothing_refusal["code"] == "WAIVER_WITHOUT_FAILURE",
        "a_low_severity_failure_can_be_waived_with_an_owner_and_an_expiry":
            waiver["active"] and waiver["accountable_role"]
            and waiver["expires_at"] and waiver["compensating_control"],
        "a_failed_test_stays_visible_after_its_retest":
            any(row["test_record_id"] == a06["test_record_id"]
                and row["result"] == "FAIL" for row in runs["runs"])
            and any(row["retest_of"] == a06["test_record_id"]
                    and row["result"] == "PASS" for row in runs["runs"]),
        "the_waiting_waiver_does_not_rewrite_history":
            held["state"] == "HOLD"
            and first["complete"] is True
            and any(refusal["code"] in ("ACCEPTANCE_TESTS_FAILED",
                                        "ACCEPTANCE_SEVERITY_ZERO_FAILED")
                    for refusal in held["refusals"]),
        "the_summary_carries_the_nine_fields":
            all(latest.get(field) for field in ACCEPTANCE_FIELDS),
        "the_summary_names_an_approver_from_each_organisation":
            len({entry["organisation_id"] for entry in latest["approvers"]}) == 2
            and {entry["role"] for entry in latest["approvers"]} ==
            set(ACCEPTANCE_SIGNERS),
        "both_organisations_receive_the_same_summary":
            buyer_copy == contractor_copy,
        "the_summary_cites_the_gate_signatures_and_the_test_rows":
            len([ref for ref in latest["test_artefacts"]
                 if ref.startswith("GTE")]) >= 5
            and len([ref for ref in latest["test_artefacts"]
                     if ref.startswith("ATR")]) == len(
                         {row["test_record_id"] for row in runs["standing"].values()}),
        "every_waived_item_appears_as_a_known_limitation":
            any(entry["test_id"] == "A10" and entry["owner_person"] == KABIR
                for entry in latest["known_limitations"]),
        "a_limitation_without_an_owner_is_refused": _limitation_refusal(store, recorder,
                                                                       release) is not None,
        "the_record_versions_and_supersedes":
            latest["version"] == 2 and len(history) == 2
            and latest["supersedes_id"] == history[0]["acceptance_id"]
            and history[0]["superseded_by"] == latest["acceptance_id"],
        "the_traceability_matrix_covers_every_requirement_row":
            trace["complete"] and len(trace["requirements"]) == 40,
        "the_research_layers_are_not_claimed":
            all(row["required"] is False for row in trace["research"])
            and {row["test"] for row in trace["research"]} == {"A12", "A13"},
        "the_supported_jurisdiction_is_named":
            latest["jurisdiction"] == "IN-MH",
        "a_record_for_another_jurisdiction_is_refused":
            _jurisdiction_refusal(store, recorder, release) is not None,
        "an_acceptance_needs_both_organisations":
            _one_org_refusal(store, recorder, release) is not None,
    }
    return {
        "checks": checks, "passed": all(checks.values()),
        "failed": sorted(key for key, ok in checks.items() if not ok),
        "release": release, "record": latest, "first_record": first,
        "traceability": trace, "tests": runs,
        "gate_refusal": gate_refusal, "tests_refusal": missing_tests_refusal,
        "stale_refusal": stale_refusal, "waiver_refusal": waiver_refusal,
        "waiver": waiver, "second_waiver": second_waiver,
        "a06": a06, "a10": a10,
        "bay": buyer_copy["document"],
        "report": ("The release is accepted on evidence that can be checked: five "
                   "signed gates, nineteen acceptance tests whose passes cite "
                   "three agreeing artefacts, one waived performance target that "
                   "appears as a limitation with an owner and an expiry, and the "
                   "same summary in both organisations' hands."
                   if all(checks.values()) else
                   "The acceptance record does not hold; see the failed checks."),
    }


def _actor_for(store: Store, person_id: str):  # pragma: no cover
    """An actor for a seeded person, with their own organisation."""
    from . import auth as authsvc
    row = store.q1("SELECT * FROM persons WHERE id=?", (person_id,))
    memberships = store.q(("SELECT * FROM memberships WHERE person_id=? AND "
                           "status='active'"), (person_id,))
    return authsvc.Actor(
        person_id=person_id, display_name=row["display_name"], email=row["email"],
        acting_org_id=memberships[0]["organisation_id"],
        roles={m["role"] for m in memberships}, mfa_verified=True,
        session_id="replay")


def release_state_of(store: Store, actor: Actor, release_ref) -> dict:  # pragma: no cover
    return decision_record.release_state(store, actor, release_ref)


def _active_policy(store: Store) -> str:  # pragma: no cover
    row = store.q1("SELECT id FROM policy_versions WHERE status='active' "
                   "ORDER BY created_at DESC, id LIMIT 1")
    return row["id"]


def _limitation_refusal(store: Store, actor: Actor, release):  # pragma: no cover
    try:
        record_acceptance(
            store, actor, release_ref=release,
            build_identifier="batch-passport 0.47.2 (fictional)",
            policy_version_id=_active_policy(store), jurisdiction="IN-MH",
            approvers=[{"person_id": "PER-MEERA-DEMO",
                        "role": "utility_decision_officer"},
                       {"person_id": "PER-NIKHIL-DEMO",
                        "role": "contractor_signatory"}],
            known_limitations=[{"limitation": "Something nobody owns."}],
            fallback_plan="Paper route.",
            next_review_at=iso_z(now_dt() + timedelta(days=30)))
    except ApiError as error:
        return error.body("replay")["code"]
    return None


def _jurisdiction_refusal(store: Store, actor: Actor, release):  # pragma: no cover
    try:
        record_acceptance(
            store, actor, release_ref=release,
            build_identifier="batch-passport 0.47.2 (fictional)",
            policy_version_id=_active_policy(store), jurisdiction="IN-GJ",
            approvers=[{"person_id": "PER-MEERA-DEMO",
                        "role": "utility_decision_officer"},
                       {"person_id": "PER-NIKHIL-DEMO",
                        "role": "contractor_signatory"}],
            fallback_plan="Paper route.",
            next_review_at=iso_z(now_dt() + timedelta(days=30)))
    except ApiError as error:
        return error.body("replay")["code"]
    return None


def _one_org_refusal(store: Store, actor: Actor, release):  # pragma: no cover
    try:
        record_acceptance(
            store, actor, release_ref=release,
            build_identifier="batch-passport 0.47.2 (fictional)",
            policy_version_id=_active_policy(store), jurisdiction="IN-MH",
            approvers=[{"person_id": "PER-MEERA-DEMO",
                        "role": "utility_decision_officer"},
                       {"person_id": "PER-KABIR-DEMO",
                        "role": "utility_decision_officer"}],
            fallback_plan="Paper route.",
            next_review_at=iso_z(now_dt() + timedelta(days=30)))
    except ApiError as error:
        return error.body("replay")["code"]
    return None


def _print_replay(result: dict) -> None:  # pragma: no cover
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    record = result["record"]
    print(f"\nrelease {record['release_ref']} v{record['version']} — "
          f"{record['build_identifier']} — {record['jurisdiction']}")
    print("approvers: " + ", ".join(
        f"{entry['role']} ({entry['organisation_id']})"
        for entry in record["approvers"]))
    print("artefacts: " + ", ".join(record["test_artefacts"]))
    for entry in record["known_limitations"]:
        print(f"limitation: {entry['limitation']}"
              + (f" [owner {entry['owner_person'] or entry['owner_role']}, "
                 f"review {entry['review_at']}]" if entry.get("review_at") else ""))
    print(f"fallback: {record['fallback_plan']}")
    print(f"next review: {record['next_review_at']}")
    print(f"first refusal: {(result['gate_refusal'] or {}).get('code')}")
    print(f"stale refusal: {(result['stale_refusal'] or {}).get('code')} "
          f"{(result['stale_refusal'] or {}).get('stale_tests')}")
    print(f"waiver refused: {(result['waiver_refusal'] or {}).get('code')} "
          f"{(result['waiver_refusal'] or {}).get('failure_class')}")
    print("result: " + (
        "The release is accepted on evidence that can be checked, and the same "
        "summary goes to both organisations." if result["passed"] else
        "The acceptance record does not hold; see the failed checks."))


def _cli(argv=None) -> int:  # pragma: no cover
    import argparse
    parser = argparse.ArgumentParser(prog="python3 -m app.release_acceptance")
    parser.add_argument("command", nargs="?", default="pr47",
                        choices=["pr47", "state", "trace", "summary"])
    parser.add_argument("--release", default="REL-REPLAY")
    parser.add_argument("--person", default="PER-FARAH-DEMO")
    parser.add_argument("--org", default="ORG-EPC-DEMO")
    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(":memory:")
    seed_demo(store)
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=args.org, mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    if args.command == "pr47":
        out = pr47_replay(store, actor)
        _print_replay(out)
        return 0 if out["passed"] else 3
    if args.command == "state":
        out = acceptance_state(store, actor, args.release)
    elif args.command == "trace":
        out = traceability(store, actor, args.release)
    else:
        out = signed_summary(store, actor, args.release)
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(_cli())
