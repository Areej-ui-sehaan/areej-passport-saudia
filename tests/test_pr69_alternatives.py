"""PR-69: an alternative is a citation with a demonstration to request (Delivery Plan §04).

§04 is the section that tells the product what it may not say:

> The hardest competitor may be a permit specialist using an existing portal, a shared folder
> and a well-run checklist. Ask the incumbent team to perform the same disputed-case replay
> before claiming a capability gap. […] Until directly tested, leave feature absence, category
> uniqueness, exclusive datasets and willingness to pay unresolved. A vendor funding round
> cannot establish buyer budget for this product.

So these tests push on the refusals rather than the happy path: a feature list, a marketing
claim, a funding round, a ranking and a result are each refused by name, and no payload — at
record time or at read time — can say that a tool lacks anything. The register starts empty
(§04's rows are discovery hypotheses, and this PR deliberately seeds none), so every alternative
here is one the fixture records with a citation and the sentence saying what it does not prove.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import RELEASE, alternatives
from app.errors import ApiError
from app.seed import FARAH, MEERA, NIKHIL
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture

CITATION = dict(
    publisher="State pollution board (fictional)",
    title="Consent application workflow page (fictional)",
    item_ref="item 4",
    source_ref="https://example.invalid/consent-workflow",
    retrieved_at="2026-12-20",
    page_ref="p.2",
    establishes=("An application can be filed, amended and returned through the portal, and "
                 "the returned copy carries a reference."),
    does_not_establish=("That the returned copy is the operative revision after an "
                        "amendment, or that any consignment was accepted under it."),
    demonstration=("Retrieve the operative instrument and show its scope after an amendment, "
                   "against the same redacted case."),
    kind="STATUTORY_PORTAL",
)


class AlternativeFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)       # alternative_register
        self.outsider = actor(self.store, MEERA)    # another organisation
        self.officer = actor(self.store, NIKHIL)

    def record(self, **kw):
        body = dict(alternative_ref="PORTAL-1", label="State portal (fictional)", **CITATION)
        body.update(kw)
        return alternatives.record_alternative(self.store, self.admin, **body)

    def ask(self, alternative, task="OPERATIVE_INSTRUMENT_AFTER_AMENDMENT", **kw):
        return alternatives.ask_for_demonstration(
            self.store, self.admin, alternative["id"], task=task,
            asked_of=kw.pop("asked_of", "Portal vendor (fictional)"), **kw)


class TestRecordingACitation(AlternativeFixture):
    def test_an_alternative_is_cited_with_what_it_does_not_establish(self):
        out = self.record()
        self.assertEqual(out["alternative_ref"], "PORTAL-1")
        self.assertEqual(out["kind"], "STATUTORY_PORTAL")
        self.assertEqual(out["citation"]["publisher"], CITATION["publisher"])
        self.assertEqual(out["citation"]["retrieved_at"], "2026-12-20")
        self.assertTrue(out["does_not_establish"])
        self.assertEqual(out["kind_means"], alternatives.KIND_MEANS["STATUTORY_PORTAL"])

    def test_the_register_starts_empty(self):
        self.assertEqual(alternatives.list_alternatives(self.store, self.admin)["count"], 0)

    def test_a_citation_without_a_source_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.record(source_ref="", publisher="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("publisher", caught.exception.extra["missing_field"])

    def test_an_alternative_without_what_it_fails_to_prove_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.record(does_not_establish="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("does_not_establish", caught.exception.extra["missing_field"])

    def test_an_alternative_without_a_demonstration_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.record(demonstration="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        self.assertIn("demonstration", caught.exception.extra["missing_field"])

    def test_a_retrieval_date_must_be_a_date(self):
        with self.assertRaises(ApiError) as caught:
            self.record(retrieved_at="last Tuesday")
        self.assertEqual(caught.exception.code, "VALIDATION_FAILED")

    def test_an_unknown_kind_is_refused_with_the_vocabulary(self):
        with self.assertRaises(ApiError) as caught:
            self.record(kind="COMPETITOR")
        self.assertEqual(caught.exception.code, "KIND_NOT_RECOGNISED")
        self.assertEqual(set(caught.exception.extra["allowed"]), set(alternatives.KINDS))

    def test_the_same_reference_cannot_be_recorded_twice(self):
        self.record()
        with self.assertRaises(ApiError) as caught:
            self.record(label="State portal again (fictional)")
        self.assertEqual(caught.exception.code, "ALTERNATIVE_ALREADY_RECORDED")

    def test_a_role_without_the_action_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            alternatives.record_alternative(
                self.store, self.officer, alternative_ref="PORTAL-9",
                label="State portal (fictional)", **CITATION)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_another_organisations_register_is_concealed(self):
        out = self.record()
        with self.assertRaises(ApiError) as caught:
            alternatives.get_alternative(self.store, self.outsider, out["id"])
        self.assertEqual(caught.exception.code, "NOT_FOUND")
        self.assertEqual(alternatives.list_alternatives(self.store, self.outsider)["count"], 0)

    def test_recorded_alternatives_are_audited(self):
        out = self.record()
        row = self.store.q1("SELECT * FROM audit_events WHERE entity_id=? AND "
                            "action='ALTERNATIVE_RECORDED'", (out["id"],))
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(row["payload_json"])["alternative_ref"], "PORTAL-1")


class TestWhatTheRegisterCannotSay(AlternativeFixture):
    """Each of these is a sentence §04 forbids.  The register refuses the field, not the
    sentiment — so there is no clever way to smuggle the claim in."""

    def refused(self, body):
        with self.assertRaises(ApiError) as caught:
            self.record(extra=body)
        return caught.exception

    def test_a_feature_list_is_not_a_citation(self):
        error = self.refused({"features": ["amendment history", "gate receipts"]})
        self.assertEqual(error.code, "PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET")
        self.assertEqual(error.extra["fields"], ["features"])

    def test_a_missing_capability_is_not_recordable_either(self):
        error = self.refused({"missing_features": ["post-contract retrieval"]})
        self.assertEqual(error.code, "PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET")

    def test_marketing_is_not_evidence(self):
        error = self.refused({"claims": "the leading platform for pretreatment"})
        self.assertEqual(error.code, "MARKETING_IS_NOT_EVIDENCE")

    def test_an_acquisition_is_activity_not_capability(self):
        error = self.refused({"acquisitions": "stormwater vendor, June 2025"})
        self.assertEqual(error.code, "MARKETING_IS_NOT_EVIDENCE")

    def test_a_funding_round_is_not_a_capability(self):
        error = self.refused({"funding": "growth investment, 2025"})
        self.assertEqual(error.code, "FUNDING_ROUND_IS_NOT_A_CAPABILITY")

    def test_a_ranking_is_refused(self):
        error = self.refused({"better_than": "the shared drive"})
        self.assertEqual(error.code, "ALTERNATIVE_CANNOT_BE_RANKED")

    def test_a_score_is_refused(self):
        error = self.refused({"score": 8})
        self.assertEqual(error.code, "ALTERNATIVE_CANNOT_BE_RANKED")

    def test_naming_a_party_as_a_customer_or_violator_is_refused(self):
        error = self.refused({"customer": "a named estate (fictional)"})
        self.assertEqual(error.code, "NO_FINDING_AGAINST_A_NAMED_PARTY")

    def test_a_result_cannot_be_recorded_as_a_citation(self):
        error = self.refused({"outcome": "not reproduced"})
        self.assertEqual(error.code, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY")

    def test_the_service_refusal_carries_the_next_action(self):
        error = self.refused({"features": ["x"]})
        self.assertEqual(error.next_actions, ["REQUEST_THE_DEMONSTRATION"])


class TestTheDemonstrationAsked(AlternativeFixture):
    def test_a_citation_only_alternative_says_so(self):
        out = self.record()
        self.assertEqual(out["state"], "PUBLIC_MATERIAL_ONLY")
        self.assertEqual(out["next_action"], "REQUEST_A_DEMONSTRATION")
        self.assertEqual(out["demonstrations"], [])

    def test_asking_moves_it_to_requested(self):
        out = self.ask(self.record())
        self.assertEqual(out["state"], "DEMONSTRATION_REQUESTED")
        self.assertEqual(len(out["demonstrations"]), 1)
        asked = out["demonstrations"][0]
        self.assertEqual(asked["task"], "OPERATIVE_INSTRUMENT_AFTER_AMENDMENT")
        self.assertEqual(asked["task_means"],
                         alternatives.TASK_MEANS["OPERATIVE_INSTRUMENT_AFTER_AMENDMENT"])
        self.assertEqual(asked["response"], "UNANSWERED")

    def test_an_unknown_task_is_refused_with_the_nine(self):
        with self.assertRaises(ApiError) as caught:
            self.ask(self.record(), task="COMPARE_PRICES")
        self.assertEqual(caught.exception.code, "TASK_NOT_RECOGNISED")
        self.assertEqual(set(caught.exception.extra["allowed"]), set(alternatives.TASKS))
        self.assertEqual(len(alternatives.TASKS), 9)

    def test_a_request_cannot_carry_a_result(self):
        with self.assertRaises(ApiError) as caught:
            self.ask(self.record(), extra={"reproduced": True})
        self.assertEqual(caught.exception.code, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY")

    def test_an_offer_moves_it_to_offered(self):
        alternative = self.ask(self.record())
        out = alternatives.record_response(
            self.store, self.admin, alternative["id"],
            alternative["demonstrations"][0]["id"], response="OFFERED")
        self.assertEqual(out["state"], "DEMONSTRATION_OFFERED")
        self.assertEqual(out["next_action"], "RECORD_THE_REPLAY_AGAINST_THE_CASE")

    def test_a_refusal_needs_its_reason(self):
        alternative = self.ask(self.record())
        with self.assertRaises(ApiError) as caught:
            alternatives.record_response(
                self.store, self.admin, alternative["id"],
                alternative["demonstrations"][0]["id"], response="REFUSED")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_refusal_with_a_reason_is_recorded_and_not_scored(self):
        alternative = self.ask(self.record())
        out = alternatives.record_response(
            self.store, self.admin, alternative["id"],
            alternative["demonstrations"][0]["id"], response="REFUSED",
            basis_ref="Portal does not expose amendments (fictional)")
        self.assertEqual(out["state"], "DEMONSTRATION_REFUSED")
        self.assertEqual(out["demonstrations"][0]["basis_ref"],
                         "Portal does not expose amendments (fictional)")
        self.assertNotIn("score", out["demonstrations"][0])

    def test_an_answer_cannot_be_overwritten(self):
        alternative = self.ask(self.record())
        ask_id = alternative["demonstrations"][0]["id"]
        alternatives.record_response(self.store, self.admin, alternative["id"], ask_id,
                                     response="OFFERED")
        with self.assertRaises(ApiError) as caught:
            alternatives.record_response(self.store, self.admin, alternative["id"], ask_id,
                                         response="REFUSED", basis_ref="changed (fictional)")
        self.assertEqual(caught.exception.code, "DEMONSTRATION_ALREADY_ANSWERED")

    def test_an_answer_cannot_be_a_result(self):
        alternative = self.ask(self.record())
        with self.assertRaises(ApiError) as caught:
            alternatives.record_response(
                self.store, self.admin, alternative["id"],
                alternative["demonstrations"][0]["id"], response="OFFERED",
                extra={"passed": True})
        self.assertEqual(caught.exception.code, "DEMONSTRATION_RESULT_NEEDS_A_REPLAY")

    def test_a_partly_answered_alternative_says_so(self):
        alternative = self.ask(self.record(), task="INDEPENDENT_EXPORT")
        ask_id = alternative["demonstrations"][0]["id"]
        alternatives.record_response(self.store, self.admin, alternative["id"], ask_id,
                                     response="OFFERED")
        # a second ask that is still unanswered: one offered, one open
        out = self.ask(alternative, task="SIGNATORY_HISTORY", asked_of="Regulator (fictional)")
        self.assertEqual(out["state"], "DEMONSTRATION_PARTLY_ANSWERED")
        self.assertEqual(len(out["demonstrations"]), 2)
        self.assertEqual([ask["response"] for ask in out["demonstrations"]],
                         ["OFFERED", "UNANSWERED"])

    def test_an_ask_from_another_alternative_is_concealed(self):
        first = self.ask(self.record())
        second = self.record(alternative_ref="PORTAL-2", label="Portal two (fictional)")
        with self.assertRaises(ApiError) as caught:
            alternatives.record_response(
                self.store, self.admin, second["id"],
                first["demonstrations"][0]["id"], response="OFFERED")
        self.assertEqual(caught.exception.code, "NOT_FOUND")


class TestNoGapIsEstablished(AlternativeFixture):
    def test_every_response_says_no_gap_and_leaves_four_things_unresolved(self):
        out = self.ask(self.record())
        self.assertFalse(out["gap_established"])
        self.assertFalse(out["capability_inferred"])
        self.assertIsNone(out["replay"])
        for field in ("feature_absence", "category_uniqueness", "exclusive_dataset",
                      "willingness_to_pay"):
            self.assertEqual(out[field], "UNRESOLVED", field)
        self.assertIn("unproven", out["gap_basis"])

    def test_an_offered_demonstration_still_establishes_no_gap(self):
        alternative = self.ask(self.record())
        out = alternatives.record_response(
            self.store, self.admin, alternative["id"],
            alternative["demonstrations"][0]["id"], response="OFFERED")
        self.assertEqual(out["state"], "DEMONSTRATION_OFFERED")
        self.assertFalse(out["gap_established"])

    def test_the_summary_counts_the_unasked_and_the_unresolved(self):
        self.record()
        asked = self.record(alternative_ref="DRIVE-1", label="Shared drive (fictional)",
                            kind="SHARED_PORTAL")
        self.ask(asked, task="TIME_TO_FIND_OPERATIVE_REVISION")
        out = alternatives.summary(self.store, self.admin)
        self.assertEqual(out["alternatives"], 2)
        self.assertEqual(out["by_state"]["PUBLIC_MATERIAL_ONLY"], 1)
        self.assertEqual(out["by_state"]["DEMONSTRATION_REQUESTED"], 1)
        self.assertEqual(out["public_material_only"], ["PORTAL-1"])
        self.assertEqual(out["gap_established"], 0)
        self.assertEqual(out["replays_recorded"], 0)
        self.assertEqual(set(out["unresolved"].values()), {"UNRESOLVED"})
        self.assertIn("INDEPENDENT_EXPORT", out["tasks_never_asked"])
        self.assertNotIn("TIME_TO_FIND_OPERATIVE_REVISION", out["tasks_never_asked"])

    def test_the_summary_is_litres_of_nothing_promised(self):
        # the register can be empty and still be honest about it
        out = alternatives.summary(self.store, self.admin)
        self.assertEqual(out["alternatives"], 0)
        self.assertEqual(out["replays_recorded"], 0)
        self.assertEqual(len(out["tasks_never_asked"]), len(alternatives.TASKS))
        self.assertIn("unproven", out["rule"])

    def test_listing_by_kind_and_state_filters(self):
        self.record()
        self.ask(self.record(alternative_ref="DRIVE-1", label="Shared drive (fictional)",
                             kind="SHARED_PORTAL"), task="INDEPENDENT_EXPORT")
        by_kind = alternatives.list_alternatives(self.store, self.admin, kind="SHARED_PORTAL")
        self.assertEqual([item["alternative_ref"] for item in by_kind["alternatives"]],
                         ["DRIVE-1"])
        by_state = alternatives.list_alternatives(self.store, self.admin,
                                                  state="DEMONSTRATION_REQUESTED")
        self.assertEqual([item["alternative_ref"] for item in by_state["alternatives"]],
                         ["DRIVE-1"])

    def test_an_unknown_state_filter_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            alternatives.list_alternatives(self.store, self.admin, state="ASSESSED")
        self.assertEqual(caught.exception.code, "STATE_NOT_RECOGNISED")


class TestTheRegisterOverHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.token = self.dev_token(FARAH, "ORG-EPC-DEMO")

    def body(self, **kw):
        out = {"alternative_ref": "PORTAL-1", "label": "State portal (fictional)",
               **CITATION}
        out.update(kw)
        return out

    def test_the_register_round_trips(self):
        status, created = self.call("POST", "/v1/alternatives", self.body(), token=self.token)
        self.assertEqual(status, 201, created)
        self.assertFalse(created["gap_established"])
        status, listing = self.call("GET", "/v1/alternatives", token=self.token)
        self.assertEqual((status, listing["count"]), (200, 1))
        status, one = self.call("GET", f"/v1/alternatives/{created['id']}", token=self.token)
        self.assertEqual((status, one["state"]), (200, "PUBLIC_MATERIAL_ONLY"))

    def test_the_summary_route_is_not_shadowed_by_the_identifier_route(self):
        self.call("POST", "/v1/alternatives", self.body(), token=self.token)
        status, out = self.call("GET", "/v1/alternatives/summary", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(out["alternatives"], 1)
        self.assertIn("unresolved", out)

    def test_a_feature_list_over_the_wire_is_refused_by_name(self):
        status, body = self.call("POST", "/v1/alternatives",
                                 self.body(features=["amendment history"]),
                                 token=self.token)
        self.assertEqual((status, body["code"]),
                         (422, "PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET"))

    def test_the_demonstration_flow_over_the_wire(self):
        _, created = self.call("POST", "/v1/alternatives", self.body(), token=self.token)
        status, asked = self.call(
            "POST", f"/v1/alternatives/{created['id']}/demonstrations",
            {"task": "INDEPENDENT_EXPORT", "asked_of": "Vendor (fictional)"},
            token=self.token)
        self.assertEqual((status, asked["state"]), (201, "DEMONSTRATION_REQUESTED"))
        ask_id = asked["demonstrations"][0]["id"]
        status, answered = self.call(
            "POST", f"/v1/alternatives/{created['id']}/demonstrations/{ask_id}/response",
            {"response": "REFUSED", "basis_ref": "Export is manual (fictional)"},
            token=self.token)
        self.assertEqual((status, answered["state"]), (200, "DEMONSTRATION_REFUSED"))

    def test_the_register_needs_a_session(self):
        status, body = self.call("GET", "/v1/alternatives")
        self.assertEqual((status, body["code"]), (401, "SESSION_EXPIRED"))

    def test_another_organisations_alternative_is_concealed(self):
        _, created = self.call("POST", "/v1/alternatives", self.body(), token=self.token)
        outsider = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        status, body = self.call("GET", f"/v1/alternatives/{created['id']}", token=outsider)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_health_reports_this_release(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, RELEASE))


class TestTheCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "alternatives.db")

    def run_cli(self, *argv):
        # --db belongs to the subcommand's parent parser, so it follows the command
        args = [argv[0], "--db", self.db, *argv[1:]]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = alternatives._cli(args)
        return code, out.getvalue()

    def record(self, *extra):
        return self.run_cli(
            "record", "--ref", "DRIVE-1", "--label", "Shared drive (fictional)",
            "--kind", "SHARED_PORTAL", "--publisher", "Site team (fictional)",
            "--title", "Returned application (fictional)", "--retrieved-at", "2026-12-20",
            "--establishes", "An application can be filed and returned.",
            "--does-not-establish", "That the returned copy is the operative revision.",
            "--demonstration", "Time retrieval by a staff member outside the project team.",
            *extra)

    def test_the_cli_records_and_reports_no_gap(self):
        code, text = self.record()
        self.assertEqual(code, 0)
        self.assertIn("PUBLIC_MATERIAL_ONLY", text)
        self.assertIn("gap established: False", text)
        self.assertIn("does not establish: That the returned copy", text)
        code, text = self.run_cli("summary")
        self.assertEqual(code, 0)
        self.assertIn("gap established: 0", text)
        self.assertIn("TIME_TO_FIND_OPERATIVE_REVISION", text)   # still never asked

    def test_the_cli_refuses_what_the_register_cannot_hold(self):
        code, text = self.run_cli(
            "record", "--ref", "PORTAL-2", "--label", "State portal (fictional)",
            "--kind", "COMPETITOR", "--publisher", "Board (fictional)",
            "--title", "Workflow page (fictional)", "--retrieved-at", "2026-12-20",
            "--establishes", "An application can be filed.",
            "--does-not-establish", "That the copy is operative.",
            "--demonstration", "Retrieve the operative instrument after an amendment.")
        self.assertEqual(code, 2)
        self.assertIn("REFUSED KIND_NOT_RECOGNISED", text)


if __name__ == "__main__":
    unittest.main()
