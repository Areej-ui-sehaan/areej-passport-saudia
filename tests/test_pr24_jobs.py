"""PRD §17 export contract (PR-24 surface, PR-25 amendment): a request returns
a job with a frozen cutoff and a recorded audience; entitlement is rechecked
at assembly and again at download.

Acceptance: a revoked requester can ask, cannot assemble after the lapse, and
a downloader outside the recorded audience is refused — with the moment of
the check stated, never a generic denial.
"""
from app import auth, export_jobs, export_package
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, UTIL_ORG
from tests.support import actor
from tests.test_pr24_export import ExportFixture


class JobFixture(ExportFixture):
    def setUp(self):
        super().setUp()
        self.package = self.build()

    def request(self, **kw):
        kw.setdefault("project_id", self.pid)
        kw.setdefault("purpose", "DISPUTE")
        return export_jobs.request_export_job(self.store, self.records, **kw)

    def revoke_records_grants(self):
        """Revoke KABIR's project grants as the utility administrator."""
        admin = actor(self.store, MEERA)
        ids = [r["id"] for r in self.store.q(
            "SELECT id FROM grants WHERE person_id=? AND revoked_at IS NULL",
            (KABIR,))]
        self.assertTrue(ids)
        for grant_id in ids:
            auth.revoke_grant(self.store, admin, grant_id)
        return ids


class TestRequest(JobFixture):
    def test_request_records_purpose_audience_and_a_frozen_cutoff(self):
        job = self.request(as_of_seq=self.package["as_of_seq"])
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["purpose"], "DISPUTE")
        self.assertEqual(job["as_of_seq"], self.package["as_of_seq"])
        self.assertEqual(job["audience"], [UTIL_ORG])
        self.assertEqual(job["requested_by_person"], self.records.person_id)
        self.assertEqual(job["download_count"], 0)
        self.assertEqual(job["profile"], "FULL")

    def test_cutoff_is_frozen_at_request_time(self):
        early = self.package["as_of_seq"]
        job = self.request(as_of_seq=early)
        from app import holds
        holds.record_hold(self.store, self.preparer, batch_id=self.batch["id"],
                          revision_id=self.rev, scope_type="BATCH",
                          kind="reported_direction", source="call",
                          concern_text="After the request (fictional)",
                          occurred_at="2026-12-21T09:00:00+00:00")
        assembled = export_jobs.assemble_export_job(self.store, self.records,
                                                    job["id"])
        self.assertEqual(assembled["as_of_seq"], early)
        direct = export_package.build_package(
            self.store, self.records, project_id=self.pid, as_of_seq=early)
        self.assertEqual(assembled["content_digest"], direct["content_digest"])

    def test_purpose_is_required_and_closed(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(purpose="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.request(purpose="BECAUSE_I_ASKED")
        self.assertEqual(ctx.exception.code, "INVALID_EXPORT_PURPOSE")
        self.assertIn("DISPUTE", ctx.exception.extra["purposes"])
        self.assertNotIn("BECAUSE_I_ASKED", ctx.exception.extra["purposes"])

    def test_audience_is_drawn_from_approved_parties(self):
        job = self.request(audience=[UTIL_ORG, "ORG-EPC-DEMO", UTIL_ORG])
        self.assertEqual(job["audience"], [UTIL_ORG, "ORG-EPC-DEMO"])
        with self.assertRaises(ApiError) as ctx:
            self.request(audience=["ORG-GHOST"])
        self.assertEqual(ctx.exception.code, "AUDIENCE_NOT_APPROVED")
        self.assertEqual(ctx.exception.extra["organisation_id"], "ORG-GHOST")
        with self.assertRaises(ApiError) as ctx:
            self.request(audience=[])
        self.assertEqual(ctx.exception.code, "AUDIENCE_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            self.request(audience="ORG-UTIL-DEMO")
        self.assertEqual(ctx.exception.code, "AUDIENCE_REQUIRED")

    def test_derivative_jobs_are_refused_because_a_review_authorises_them(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(profile="REDACTED")
        self.assertEqual(ctx.exception.code, "JOB_PROFILE_UNSUPPORTED")

    def test_ghosts_and_unentitled_requesters_are_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(project_id="PRJ-GHOST")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError) as ctx:
            self.request(batch_id="BAT-GHOST")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError) as ctx:
            export_jobs.request_export_job(self.store, actor(self.store, ASHA),
                                           project_id=self.pid, purpose="AUDIT")
        self.assertIn(ctx.exception.code, {"OUT_OF_SCOPE", "MFA_REQUIRED"})

    def test_cutoff_must_be_committed_when_requested(self):
        with self.assertRaises(ApiError) as ctx:
            self.request(as_of_seq=10 ** 9)
        self.assertEqual(ctx.exception.code, "CUTOFF_NOT_COMMITTED")


class TestAssemblyAndDownload(JobFixture):
    def test_assemble_then_download_is_counted_and_journalled(self):
        job = self.request()
        assembled = export_jobs.assemble_export_job(self.store, self.records,
                                                    job["id"])
        self.assertEqual(assembled["status"], "assembled")
        self.assertTrue(assembled["assembled_at"])
        self.assertEqual(assembled["package"]["content_digest"],
                         export_jobs.get_export_job(self.store, self.records,
                                                    job["id"])["package"]
                         ["content_digest"])
        bundle = export_jobs.download_export_job(self.store, self.records, job["id"])
        self.assertEqual(bundle["verifier_version"], "bp-verify/1.0")
        self.assertIn("index.json", bundle["files"])
        downloaded = export_jobs.get_export_job(self.store, self.records, job["id"])
        self.assertEqual(downloaded["status"], "downloaded")
        self.assertEqual(downloaded["download_count"], 1)
        self.assertTrue(downloaded["last_downloaded_at"])
        actions = {r["action"] for r in self.store.q(
            "SELECT action FROM audit_events WHERE entity_id=?", (job["id"],))}
        self.assertEqual(actions, {"EXPORT_JOB_REQUESTED", "EXPORT_JOB_ASSEMBLED",
                                  "EXPORT_JOB_DOWNLOADED"})

    def test_assembly_is_idempotent(self):
        job = self.request()
        first = export_jobs.assemble_export_job(self.store, self.records, job["id"])
        again = export_jobs.assemble_export_job(self.store, self.records, job["id"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["package_id"], first["package_id"])

    def test_download_before_assembly_is_refused(self):
        job = self.request()
        with self.assertRaises(ApiError) as ctx:
            export_jobs.download_export_job(self.store, self.records, job["id"])
        self.assertEqual(ctx.exception.code, "JOB_NOT_ASSEMBLED")
        self.assertEqual(ctx.exception.extra["job_status"], "queued")

    def test_repeated_downloads_are_visible(self):
        job = self.request()
        export_jobs.assemble_export_job(self.store, self.records, job["id"])
        export_jobs.download_export_job(self.store, self.records, job["id"])
        export_jobs.download_export_job(self.store, self.records, job["id"])
        self.assertEqual(export_jobs.get_export_job(self.store, self.records,
                                                    job["id"])["download_count"], 2)

    def test_entitlement_is_rechecked_at_download(self):
        job = self.request()
        export_jobs.assemble_export_job(self.store, self.records, job["id"])
        self.revoke_records_grants()
        with self.assertRaises(ApiError) as ctx:
            export_jobs.download_export_job(self.store, actor(self.store, KABIR),
                                            job["id"])
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "ENTITLEMENT_LAPSED")
        self.assertEqual(ctx.exception.extra["checked_at"], "download")
        self.assertEqual(ctx.exception.next_actions,
                         ["REQUEST_NEW_GRANT"])

    def test_entitlement_is_rechecked_at_assembly_and_the_job_survives(self):
        job = self.request()
        self.revoke_records_grants()
        with self.assertRaises(ApiError) as ctx:
            export_jobs.assemble_export_job(self.store, actor(self.store, KABIR),
                                            job["id"])
        self.assertEqual(ctx.exception.extra["checked_at"], "assembly")
        # A records officer who is still entitled can read and assemble it later.
        officer = actor(self.store, MEERA)
        self.assertEqual(export_jobs.get_export_job(self.store, officer,
                                                    job["id"])["status"], "queued")
        assembled = export_jobs.assemble_export_job(self.store, officer, job["id"])
        self.assertEqual(assembled["status"], "assembled")

    def test_a_downloader_outside_the_audience_is_refused(self):
        job = self.request(audience=[UTIL_ORG])
        export_jobs.assemble_export_job(self.store, self.records, job["id"])
        contractor = actor(self.store, FARAH)
        with self.assertRaises(ApiError) as ctx:
            export_jobs.download_export_job(self.store, contractor, job["id"])
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "AUDIENCE_EXCLUDED")
        self.assertEqual(ctx.exception.extra["audience"], [UTIL_ORG])
        # The same actor may assemble nothing and read nothing either.
        with self.assertRaises(ApiError) as ctx:
            export_jobs.get_export_job(self.store, contractor, job["id"])
        self.assertEqual(ctx.exception.code, "AUDIENCE_EXCLUDED")

    def test_jobs_are_listed_per_project_and_ghosts_are_concealed(self):
        first = self.request(purpose="AUDIT")
        second = self.request(purpose="EXIT")
        listed = export_jobs.list_export_jobs(self.store, self.records, self.pid)
        self.assertEqual([j["id"] for j in listed], [first["id"], second["id"]])
        with self.assertRaises(ApiError) as ctx:
            export_jobs.get_export_job(self.store, self.records, "EXJ-GHOST")
        self.assertEqual(ctx.exception.status, 404)


class TestSynchronousAlias(JobFixture):
    def test_one_call_export_still_returns_the_package_and_records_a_job(self):
        package = export_jobs.synchronous_export(
            self.store, self.records, project_id=self.pid,
            batch_id=self.batch["id"], purpose="AUDIT")
        self.assertEqual(package["profile"], "FULL")
        self.assertEqual(package["purpose"], "AUDIT")
        self.assertIn("job_id", package)
        job = export_jobs.get_export_job(self.store, self.records,
                                         package["job_id"])
        self.assertEqual(job["status"], "assembled")
        self.assertEqual(job["package_id"], package["package_id"])

    def test_default_purpose_is_the_internal_review(self):
        package = export_jobs.synchronous_export(
            self.store, self.records, project_id=self.pid,
            batch_id=self.batch["id"])
        self.assertEqual(package["purpose"], "INTERNAL_REVIEW")
        jobs = export_jobs.list_export_jobs(self.store, self.records, self.pid)
        self.assertEqual(jobs[0]["purpose"], "INTERNAL_REVIEW")

    def test_a_derivative_does_not_create_a_job(self):
        derivative = export_package.build_package(
            self.store, self.records, project_id=self.pid,
            batch_id=self.batch["id"], profile="REDACTED",
            derivative_of_package_id=self.package["package_id"],
            authority_ref="RTI order (fictional)")
        package = export_jobs.synchronous_export(
            self.store, self.records, project_id=self.pid,
            batch_id=self.batch["id"], profile="REDACTED",
            derivative_of_package_id=self.package["package_id"],
            authority_ref="RTI order (fictional)")
        self.assertEqual(package["profile"], "REDACTED")
        self.assertNotIn("job_id", package)
        self.assertFalse(self.store.q("SELECT id FROM export_jobs"))
        self.assertEqual(derivative["claims_original_completeness"], False)
