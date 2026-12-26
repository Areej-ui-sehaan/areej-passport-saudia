"""PR-15 signature audit tests (ADR 20): sealed-only challenges, bounded
TTL, server-derived delegation, superseded-create refusal, single-use /
refusal terminality, signer+MFA binding, expiry, insertion-ordered
history, stale-tab completion."""
import unittest
from datetime import timedelta

from app import cases, projects, signing, submissions
from app.seed import ASHA, EPC_ORG, FARAH, NIKHIL, ROHAN
from app.errors import ApiError
from app.util import now_dt, parse_instant
from tests.support import actor, project_id, seeded_store

DEST = "Utility review desk (fictional)"
INTENT = "SUBMITTER_ATTESTATION"


class Pr15Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.signatory = actor(self.store, NIKHIL)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        self.sub = submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev, destination=DEST)

    def _challenge(self, **kw):
        kw.setdefault("intent", INTENT)
        return signing.create_challenge(
            self.store, self.signatory, revision_id=self.rev, **kw)

    def _complete(self, chal, actor_obj=None, **kw):
        return signing.complete_signing(
            self.store, actor_obj or self.signatory,
            challenge_id=chal["challenge_id"],
            challenge_token=chal["challenge_token"], **kw)


class TestChallengeBinding(Pr15Fixture):
    def test_challenge_requires_sealed_revision(self):
        batch2 = cases.create_batch(self.store, self.preparer,
                                    project_id=self.pid,
                                    opening_litres_raw="1 kL",
                                    opening_state="measured")
        rev2 = batch2["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev2,
                           raw="1 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=rev2, assertion="none")
        with self.assertRaises(ApiError) as ctx:
            signing.create_challenge(self.store, self.signatory,
                                     revision_id=rev2, intent=INTENT)
        self.assertEqual(ctx.exception.code, "REVISION_NOT_SEALED")
        self.assertEqual(ctx.exception.status, 422)

    def test_ttl_bounded_and_validated(self):
        for bad in ("abc", 0, -5, 31, 999999, 10.5, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ApiError) as ctx:
                    self._challenge(ttl_minutes=bad)
                self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        ok = self._challenge(ttl_minutes=30)
        expiry = parse_instant(ok["expires_at"], "expires_at")
        self.assertGreater(expiry, now_dt() + timedelta(minutes=29))
        self.assertLessEqual(expiry, now_dt() + timedelta(minutes=30))
        ok15 = self._challenge(ttl_minutes="15")
        self.assertEqual(ok15["intent"], INTENT)

    def test_delegation_derived_never_client_supplied(self):
        expected = signing._delegation_ref(
            self.store, self.signatory, self.pid, "contractor_signatory")
        chal = self._challenge(
            delegation_ref="Delegation roster FAKE (fictional)")
        self.assertEqual(chal["delegation_ref"], expected)
        self.assertNotIn("FAKE", chal["delegation_ref"])
        sig = self._complete(chal)
        self.assertEqual(sig["delegation_ref"], expected)

    def test_create_on_superseded_refused(self):
        cases.add_revision(self.store, self.preparer,
                           batch_id=self.batch["id"], kind="material",
                           change_reason="second tab (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self._challenge()
        self.assertEqual(ctx.exception.code, "REVISION_SUPERSEDED")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.extra["current_revision"], 2)

    def test_scope_presented_and_bound_to_sealed_bytes(self):
        for intent, text in signing.STATEMENTS.items():
            preview = signing.signing_preview(
                self.store, self.signatory, self.rev, intent)
            self.assertEqual(preview["statement"], text)
            self.assertEqual(preview["manifest_digest"],
                             self.sub["manifest_digest"])
        chal = self._challenge()
        self.assertEqual(chal["manifest_digest"], self.sub["manifest_digest"])
        self.assertEqual(chal["role_ref"], "contractor_signatory")
        self.assertEqual(chal["statement"],
                         "I attest to the submission identified below.")
        with self.assertRaises(ApiError) as ctx:
            self._challenge(role_ref="utility_reviewer")  # not held by NIKHIL
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        sig = self._complete(chal)
        self.assertEqual(sig["manifest_digest"], self.sub["manifest_digest"])


class TestChallengeLifecycle(Pr15Fixture):
    def test_second_tab_successor_completion_stale(self):
        chal = self._challenge()
        rev2 = cases.add_revision(
            self.store, self.preparer, batch_id=self.batch["id"],
            kind="material", change_reason="edit in second tab (fictional)")
        cases.set_quantity(self.store, self.preparer, revision_id=rev2["id"],
                           raw="11 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal)
        self.assertEqual(ctx.exception.status, 412)
        self.assertEqual(ctx.exception.code, "REVISION_SUPERSEDED")
        self.assertEqual(ctx.exception.extra["current_revision"], 2)
        row = self.store.q1("SELECT status FROM signing_challenges WHERE id=?",
                            (chal["challenge_id"],))
        self.assertEqual(row["status"], "stale")

    def test_single_use_and_refusal_terminal(self):
        chal = self._challenge()
        self._complete(chal)
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal)
        self.assertEqual(ctx.exception.code, "CHALLENGE_ALREADY_USED")
        chal2 = self._challenge()
        signing.refuse_signing(self.store, self.signatory,
                               challenge_id=chal2["challenge_id"],
                               challenge_token=chal2["challenge_token"],
                               reason="Scope unclear (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal2)
        self.assertEqual(ctx.exception.code, "CHALLENGE_ALREADY_USED")
        with self.assertRaises(ApiError) as ctx:
            signing.refuse_signing(self.store, self.signatory,
                                   challenge_id=chal2["challenge_id"],
                                   challenge_token=chal2["challenge_token"],
                                   reason="Again (fictional)")
        self.assertEqual(ctx.exception.code, "CHALLENGE_ALREADY_USED")

    def test_signer_and_mfa_binding(self):
        chal = self._challenge()
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal, actor_obj=self.preparer)
        self.assertEqual(ctx.exception.code, "SIGNER_MISMATCH")
        no_mfa = actor(self.store, NIKHIL, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            signing.create_challenge(self.store, no_mfa, revision_id=self.rev,
                                     intent=INTENT)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal, actor_obj=no_mfa)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        sig = self._complete(chal)  # untouched by failed attempts
        self.assertEqual(sig["outcome"], "signed")

    def test_expiry_enforced_and_marked(self):
        chal = self._challenge()
        self.store.conn.execute(
            "UPDATE signing_challenges SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00Z", chal["challenge_id"]))
        self.store.conn.commit()
        with self.assertRaises(ApiError) as ctx:
            self._complete(chal)
        self.assertEqual(ctx.exception.code, "CHALLENGE_EXPIRED")
        row = self.store.q1("SELECT status FROM signing_challenges WHERE id=?",
                            (chal["challenge_id"],))
        self.assertEqual(row["status"], "expired")

    def test_refusal_retained_beside_signature_in_insertion_order(self):
        c1 = self._challenge()
        self._complete(c1, provider_name="PilotProvider (fictional)")
        c2 = self._challenge()
        signing.refuse_signing(self.store, self.signatory,
                               challenge_id=c2["challenge_id"],
                               challenge_token=c2["challenge_token"],
                               reason="Scope unclear (fictional)")
        sigs = signing.list_signatures(self.store, self.preparer, self.rev)
        self.assertEqual([s["outcome"] for s in sigs], ["signed", "refused"])
        self.assertEqual(sigs[1]["refusal_reason"], "Scope unclear (fictional)")
        self.assertEqual(sigs[1]["signer_person_id"], NIKHIL)
        with self.assertRaises(ApiError) as ctx:
            signing.refuse_signing(self.store, self.signatory,
                                   challenge_id=self._challenge()["challenge_id"],
                                   challenge_token="x", reason="")
        self.assertEqual(ctx.exception.code, "CHALLENGE_INVALID")

    def test_wrong_token_and_unknown_challenge(self):
        chal = self._challenge()
        with self.assertRaises(ApiError) as ctx:
            signing.complete_signing(
                self.store, self.signatory,
                challenge_id=chal["challenge_id"], challenge_token="bogus")
        self.assertEqual(ctx.exception.code, "CHALLENGE_INVALID")
        with self.assertRaises(ApiError) as ctx:
            signing.complete_signing(
                self.store, self.signatory, challenge_id="CHAL-GHOST",
                challenge_token=chal["challenge_token"])
        self.assertEqual(ctx.exception.code, "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
