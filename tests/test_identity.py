"""PR-01 Identity and PR-02 Access - acceptance A01 (service level)."""
import unittest

from app import auth
from app.errors import ApiError
from app.util import new_id, now_iso
from tests.support import (ASHA, FARAH, MEERA, ROHAN, actor, grant_id_for,
                           project_id, seeded_store, session_token)


class TestInvitations(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)

    def test_forwarded_link_gives_unverified_recipient_no_access(self):
        inv = auth.create_invitation(self.store, self.admin,
                                     email="new.preparer@epc.example",
                                     role="contractor_preparer")
        # Status probe reveals no case/org roster data to a forwarded holder.
        status = auth.invitation_status(self.store, inv["token"])
        self.assertEqual(set(status), {"status", "expires_at"})
        self.assertEqual(status["status"], "pending")
        # Someone else (forwarded link, different email) cannot activate.
        with self.assertRaises(ApiError) as ctx:
            auth.accept_invitation(self.store, token=inv["token"],
                                   email="someone.else@example.com",
                                   display_name="Forwarder")
        self.assertEqual(ctx.exception.code, "INVITE_RECIPIENT_MISMATCH")
        # No account/session was created for the forwarder; invite unconsumed.
        self.assertIsNone(self.store.q1(
            "SELECT id FROM persons WHERE email='someone.else@example.com'"))
        self.assertEqual(auth.invitation_status(self.store, inv["token"])["status"], "pending")
        # The intended recipient activates with the explicit acting org.
        ok = auth.accept_invitation(self.store, token=inv["token"],
                                    email="New.Preparer@epc.example",
                                    display_name="New Preparer")
        me = auth.actor_from_token(self.store, ok["session_token"])
        self.assertEqual(me.acting_org_id, "ORG-EPC-DEMO")
        self.assertEqual(me.roles, {"contractor_preparer"})
        self.assertEqual(auth.invitation_status(self.store, inv["token"])["status"], "accepted")
        # Single-use: replay fails.
        with self.assertRaises(ApiError) as ctx:
            auth.accept_invitation(self.store, token=inv["token"],
                                   email="new.preparer@epc.example",
                                   display_name="Again")
        self.assertEqual(ctx.exception.code, "INVITE_INVALID")

    def test_expired_and_revoked_invitations_fail(self):
        inv = auth.create_invitation(self.store, self.admin,
                                     email="late@epc.example", role="field_reporter")
        with self.store.tx() as conn:
            conn.execute("UPDATE invitations SET expires_at='2000-01-01T00:00:00Z' WHERE id=?",
                         (inv["invitation_id"],))
        with self.assertRaises(ApiError) as ctx:
            auth.accept_invitation(self.store, token=inv["token"], email="late@epc.example",
                                   display_name="Late")
        self.assertEqual(ctx.exception.code, "INVITE_EXPIRED")

        inv2 = auth.create_invitation(self.store, self.admin,
                                      email="revoked@epc.example", role="field_reporter")
        auth.revoke_invitation(self.store, self.admin, inv2["invitation_id"])
        with self.assertRaises(ApiError) as ctx:
            auth.accept_invitation(self.store, token=inv2["token"],
                                   email="revoked@epc.example", display_name="Revoked")
        self.assertEqual(ctx.exception.code, "INVITE_INVALID")

    def test_sensitive_role_requires_mfa(self):
        no_mfa_admin = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            auth.create_invitation(self.store, no_mfa_admin,
                                   email="x@epc.example", role="field_reporter")
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")

    def test_only_acting_org_admin_verifies_organisation(self):
        org = auth.create_organisation(self.store, legal_name="OutsiderCo (fictional)",
                                       display_name="OutsiderCo", org_type="contractor")
        with self.assertRaises(ApiError):
            auth.verify_organisation(self.store, self.admin, org["id"])
        # Own organisation verifies (seeded EPC org re-verify is idempotent-safe).
        verified = auth.verify_organisation(self.store, self.admin, "ORG-EPC-DEMO")
        self.assertEqual(verified["status"], "verified")


class TestGrants(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.epc_admin = actor(self.store, FARAH)
        self.util_admin = actor(self.store, MEERA)  # decision officer + org_admin

    def test_grant_requires_delegation_evidence(self):
        with self.assertRaises(ApiError) as ctx:
            auth.issue_grant(self.store, self.epc_admin,
                             organisation_id="ORG-EPC-DEMO", person_id=ASHA,
                             role="contractor_preparer", actions=["search"],
                             starts_at="2026-01-01T00:00:00Z",
                             expires_at="2027-01-01T00:00:00Z", delegation_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_revoked_delegate_loses_access_without_erasing_history(self):
        rohan = actor(self.store, ROHAN)
        pid = project_id(self.store)
        self.assertTrue(auth.visible_projects(self.store, rohan))
        events_before = self.store.q1("SELECT COUNT(*) n FROM audit_events")["n"]

        auth.revoke_grant(self.store, self.util_admin, grant_id_for(self.store, ROHAN))

        # Access gone immediately (recheck at commit), search shows nothing.
        self.assertEqual(auth.visible_projects(self.store, rohan), [])
        with self.assertRaises(ApiError) as ctx:
            auth.accessible_project_or_404(self.store, rohan, pid)
        self.assertEqual(ctx.exception.status, 404)
        # History preserved: chain still verifies and events only grew.
        self.assertTrue(self.store.verify_chain())
        self.assertGreater(self.store.q1("SELECT COUNT(*) n FROM audit_events")["n"],
                           events_before)
        # EPC side still sees the project (revocation is scoped, not destructive).
        self.assertEqual(auth.visible_projects(self.store, self.epc_admin)[0]["id"], pid)

    def test_expired_grant_never_authorises(self):
        from app import projects
        proj = projects.create_project(self.store, actor(self.store, ASHA),
                                       name="Second fictional project")
        grant = auth.issue_grant(
            self.store, self.util_admin, organisation_id="ORG-UTIL-DEMO", person_id=ROHAN,
            role="utility_reviewer", actions=["search"],
            starts_at="2020-01-01T00:00:00Z", expires_at="2020-01-02T00:00:00Z",
            delegation_ref="Roster (fictional)", project_id=proj["id"])
        self.assertIsNone(auth.active_grant(
            self.store, person_id=ROHAN, organisation_id="ORG-UTIL-DEMO",
            project_id=proj["id"], action="search"))
        self.assertEqual(grant["person_id"], ROHAN)

    def test_membership_revocation_mid_session_blocks_future_actions(self):
        token = session_token(self.store, ROHAN)
        before = auth.actor_from_token(self.store, token)
        self.assertEqual(before.acting_org_id, "ORG-UTIL-DEMO")
        auth.revoke_membership(self.store, self.util_admin, person_id=ROHAN,
                               organisation_id="ORG-UTIL-DEMO")
        with self.assertRaises(ApiError) as ctx:
            auth.actor_from_token(self.store, token)
        self.assertIn(ctx.exception.code, {"SESSION_EXPIRED", "MEMBERSHIP_REVOKED"})
        # Historical authority evidence survives revocation.
        self.assertTrue(self.store.verify_chain())
        rows = self.store.q("SELECT * FROM audit_events WHERE actor_person_id=?", (ROHAN,))
        self.assertGreater(len(rows), 0)

    def test_outsider_organisation_sees_no_projects_or_counts(self):
        org = auth.create_organisation(self.store, legal_name="UnrelatedCo (fictional)",
                                       display_name="UnrelatedCo", org_type="other")
        person_id = new_id("PER")
        with self.store.tx() as conn:
            conn.execute("INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                         " VALUES(?,?,?,?,?)",
                         (person_id, "outsider@unrelated.example", "Outsider", 1, now_iso()))
            conn.execute("INSERT INTO memberships(id,person_id,organisation_id,role,created_at)"
                         " VALUES(?,?,?,?,?)",
                         (new_id("MEM"), person_id, org["id"], "org_admin", now_iso()))
        outsider = actor(self.store, person_id)
        self.assertEqual(auth.visible_projects(self.store, outsider), [])


if __name__ == "__main__":
    unittest.main()
