"""PR-24..PR-28 HTTP handlers: export/verify, disclosure, retention, exit.

Extracted from the router so ``http_api.py`` stays thin; ``Router`` inherits
these methods.  The verifier endpoint deliberately accepts the trust policy
in the request body: trust is provisioned through an independent
administrative channel, never read from the archive or from this service's
own tables (PRD 16, PR-25).
"""
from __future__ import annotations

from . import (disclosure, exit_delivery, export_jobs, export_package, retention,
               verify)


class Pr24Handlers:
    # ------------------------------------------------------------- exports --
    def build_export(self, actor, params, query, body):
        # The one-call pilot export: requests a job, assembles it and returns
        # the package with its job id.  The recorded job is what makes the
        # entitlement rechecks at assembly (and later at download) visible.
        return 201, export_jobs.synchronous_export(
            self.store, actor, project_id=params["project_id"],
            purpose=body.get("purpose") or None,
            batch_id=body.get("batch_id") or None,
            as_of_seq=body.get("as_of_seq"),
            audience=body.get("audience"),
            profile=body.get("profile") or "FULL",
            derivative_of_package_id=body.get("derivative_of_package_id"),
            authority_ref=body.get("authority_ref") or "",
            redaction_categories=body.get("redaction_categories"),
            disclosure_review_id=body.get("disclosure_review_id"))

    # --------------------------------------------------------- export jobs --
    def request_export_job(self, actor, params, query, body):
        return 202, export_jobs.request_export_job(
            self.store, actor, project_id=params["project_id"],
            purpose=body.get("purpose"),
            as_of_seq=body.get("as_of_seq"),
            audience=body.get("audience"),
            batch_id=body.get("batch_id") or None,
            profile=body.get("profile") or "FULL",
            note=body.get("note") or "")

    def list_export_jobs(self, actor, params, query, body):
        return 200, {"items": export_jobs.list_export_jobs(
            self.store, actor, params["project_id"])}

    def get_export_job(self, actor, params, query, body):
        return 200, export_jobs.get_export_job(self.store, actor, params["job_id"])

    def assemble_export_job(self, actor, params, query, body):
        return 200, export_jobs.assemble_export_job(
            self.store, actor, params["job_id"])

    def download_export_job(self, actor, params, query, body):
        return 200, export_jobs.download_export_job(
            self.store, actor, params["job_id"])

    def list_exports(self, actor, params, query, body):
        return 200, {"items": export_package.list_packages(
            self.store, actor, params["project_id"])}

    def get_export(self, actor, params, query, body):
        package = export_package.get_package(self.store, actor, params["package_id"])
        package.pop("files", None)
        return 200, package

    def export_bundle(self, actor, params, query, body):
        package = export_package.get_package(self.store, actor, params["package_id"])
        return 200, {
            "package_id": package["id"],
            "content_digest": package["content_digest"],
            "completeness": package["completeness"],
            "claims_original_completeness":
                package["claims_original_completeness"],
            "verifier_version": verify.VERIFIER_VERSION,
            "files": export_package.bundle_b64(package["files"]),
        }

    def verify_export(self, actor, params, query, body):
        package = export_package.get_package(self.store, actor, params["package_id"])
        files = package["files"]
        result = verify.verify_files(
            files, trust_policy=body.get("trust_policy"),
            witnessed_checkpoint=body.get("witnessed_checkpoint"),
            current_seq=body.get("current_seq"))
        export_package.record_verification(self.store, actor, package["id"], result)
        return 200, result

    def list_export_verifications(self, actor, params, query, body):
        return 200, {"items": exit_delivery.latest_verifications(
            self.store, actor, params["package_id"])}

    # ---------------------------------------------------------- disclosure --
    def request_disclosure(self, actor, params, query, body):
        return 201, disclosure.request_disclosure(
            self.store, actor, params["package_id"],
            purpose=body.get("purpose"),
            authority_ref=body.get("authority_ref") or "",
            categories=body.get("categories"),
            designated_reviewer_person=body.get("designated_reviewer_person"),
            designated_reviewer_org=body.get("designated_reviewer_org") or None,
            exemptions=body.get("exemptions"),
            third_parties=body.get("third_parties"))

    def list_disclosure_reviews(self, actor, params, query, body):
        return 200, {"items": disclosure.list_reviews(
            self.store, actor, package_id=params["package_id"])}

    def get_disclosure_review(self, actor, params, query, body):
        return 200, disclosure.get_review(self.store, actor, params["review_id"])

    def decide_disclosure(self, actor, params, query, body):
        return 200, disclosure.decide_disclosure(
            self.store, actor, params["review_id"],
            decision=body.get("decision"),
            decision_ref=body.get("decision_ref") or "",
            second_check_person=body.get("second_check_person"),
            severability=body.get("severability"),
            severability_refusal=body.get("severability_refusal") or "",
            override_clause=body.get("override_clause") or "",
            override_basis=body.get("override_basis") or "",
            mark_treatment=body.get("mark_treatment"))

    def list_disclosure_exemptions(self, actor, params, query, body):
        return 200, {"items": disclosure.list_exemptions(
            self.store, actor, params["review_id"])}

    def list_disclosure_third_parties(self, actor, params, query, body):
        return 200, {"items": disclosure.list_third_parties(
            self.store, actor, params["review_id"])}

    def record_third_party_representation(self, actor, params, query, body):
        return 200, disclosure.record_third_party_representation(
            self.store, actor, params["review_id"],
            body.get("organisation_id"),
            representation_ref=body.get("representation_ref") or "",
            outcome=body.get("outcome"),
            basis=body.get("basis") or "",
            confidentiality_mark=bool(body.get("confidentiality_mark")))

    def waive_third_party_notice(self, actor, params, query, body):
        return 200, disclosure.waive_third_party_notice(
            self.store, actor, params["review_id"],
            body.get("organisation_id"), reason=body.get("reason") or "")

    def build_derivative(self, actor, params, query, body):
        package = disclosure.build_derivative(
            self.store, actor, params["review_id"],
            as_of_seq=body.get("as_of_seq"))
        package.pop("files", None)
        return 201, package

    def list_field_classifications(self, actor, params, query, body):
        return 200, {"items": disclosure.list_field_classifications(
            self.store, actor, params["project_id"])}

    def define_field_classification(self, actor, params, query, body):
        return 201, disclosure.define_field_classification(
            self.store, actor, params["project_id"],
            field_ref=body.get("field_ref"),
            classification=body.get("classification"),
            reason=body.get("reason") or "",
            authority_ref=body.get("authority_ref") or "")

    # ----------------------------------------------------------- retention --
    def define_retention_schedule(self, actor, params, query, body):
        return 201, retention.define_schedule(
            self.store, actor, project_id=params["project_id"],
            record_class=body.get("record_class"),
            party_org_id=body.get("party_org_id") or "*",
            trigger_kind=body.get("trigger_kind") or "CASE_CLOSED",
            minimum_days=body.get("minimum_days"),
            extension_days=body.get("extension_days") or 0,
            disclosure_status=body.get("disclosure_status") or "shared",
            jurisdiction=body.get("jurisdiction") or "IN-MH",
            instrument=body.get("instrument") or "",
            trigger_date=body.get("trigger_date"),
            basis_ref=body.get("basis_ref") or "")

    def list_retention_schedules(self, actor, params, query, body):
        return 200, {"items": retention.list_schedules(
            self.store, actor, params["project_id"])}

    def retention_obligations(self, actor, params, query, body):
        return 200, retention.obligations(self.store, actor,
                                          batch_id=params["batch_id"])

    def place_preservation_hold(self, actor, params, query, body):
        return 201, retention.place_preservation_hold(
            self.store, actor, project_id=params["project_id"],
            scope_ref=body.get("scope_ref"),
            record_class=body.get("record_class"),
            reason=body.get("reason") or "",
            basis_ref=body.get("basis_ref") or "")

    def list_preservation_holds(self, actor, params, query, body):
        return 200, {"items": retention.list_preservation_holds(
            self.store, actor, params["project_id"])}

    def release_preservation_hold(self, actor, params, query, body):
        return 200, retention.release_preservation_hold(
            self.store, actor, params["hold_id"], reason=body.get("reason") or "")

    def request_disposition(self, actor, params, query, body):
        return 201, retention.request_disposition(
            self.store, actor, batch_id=params["batch_id"],
            request_kind=body.get("request_kind") or "CONTRACT_CANCELLATION",
            reason=body.get("reason") or "",
            requested_effective_at=body.get("requested_effective_at"))

    def list_dispositions(self, actor, params, query, body):
        return 200, {"items": retention.list_dispositions(
            self.store, actor, batch_id=params["batch_id"])}

    def approve_disposition(self, actor, params, query, body):
        return 200, retention.approve_disposition(
            self.store, actor, params["disposition_id"],
            note=body.get("note") or "")

    def execute_disposition(self, actor, params, query, body):
        return 200, retention.execute_disposition(
            self.store, actor, params["disposition_id"])

    def disposition_certificate(self, actor, params, query, body):
        return 200, retention.get_certificate(
            self.store, actor, params["disposition_id"])

    def retention_classification(self, actor, params, query, body):
        return 200, retention.classification_queue(
            self.store, actor, params["project_id"])

    def raise_retention_review(self, actor, params, query, body):
        return 201, retention.raise_review(
            self.store, actor, batch_id=params["batch_id"],
            record_class=body.get("record_class"),
            reason=body.get("reason") or "",
            accountable_person=body.get("accountable_person"),
            accountable_org=body.get("accountable_org"),
            review_due_at=body.get("review_due_at"))

    def list_retention_reviews(self, actor, params, query, body):
        return 200, {"items": retention.list_reviews(
            self.store, actor, batch_id=params["batch_id"])}

    def resolve_retention_review(self, actor, params, query, body):
        return 200, retention.resolve_review(
            self.store, actor, params["review_id"],
            resolution=body.get("resolution") or "")

    def list_retention_conflicts(self, actor, params, query, body):
        return 200, {"items": retention.list_conflicts(
            self.store, actor, batch_id=params["batch_id"])}

    def resolve_retention_conflict(self, actor, params, query, body):
        return 200, retention.resolve_conflict(
            self.store, actor, params["conflict_id"],
            resolution=body.get("resolution") or "")

    def restore_batch(self, actor, params, query, body):
        return 200, retention.restore_batch(
            self.store, actor, batch_id=params["batch_id"])

    def retrieve_records(self, actor, params, query, body):
        return 200, retention.retrieve_records(self.store, actor,
                                               batch_id=params["batch_id"])

    # ---------------------------------------------------------------- exit --
    def define_exit_plan(self, actor, params, query, body):
        return 201, exit_delivery.define_exit_plan(
            self.store, actor, project_id=params["project_id"],
            successor_org_id=body.get("successor_org_id") or None,
            transfer_responsibility=body.get("transfer_responsibility") or "",
            cost_responsibility=body.get("cost_responsibility") or "",
            funding_ref=body.get("funding_ref") or "",
            retrieval_ref=body.get("retrieval_ref") or "")

    def get_exit_plan(self, actor, params, query, body):
        return 200, exit_delivery.get_exit_plan(
            self.store, actor, params["project_id"])

    def project_retention_horizon(self, actor, params, query, body):
        return 200, exit_delivery.retention_horizon(
            self.store, actor, params["project_id"])

    def create_exit_delivery(self, actor, params, query, body):
        return 201, exit_delivery.create_exit_delivery(
            self.store, actor, project_id=params["project_id"],
            destinations=body.get("destinations"),
            verifier_ref=body.get("verifier_ref") or "",
            successor_org_id=body.get("successor_org_id") or None,
            as_of_seq=body.get("as_of_seq"),
            verifier_support_until=body.get("verifier_support_until"),
            verifier_release_id=body.get("verifier_release_id") or None)

    def list_exit_deliveries(self, actor, params, query, body):
        return 200, {"items": exit_delivery.list_exit_deliveries(
            self.store, actor, params["project_id"])}

    def get_exit_delivery(self, actor, params, query, body):
        return 200, exit_delivery.get_exit_delivery(
            self.store, actor, params["delivery_id"])

    def accept_exit_delivery(self, actor, params, query, body):
        return 200, exit_delivery.record_acceptance(
            self.store, actor, params["delivery_id"],
            acceptance_ref=body.get("acceptance_ref") or "",
            destination_role=body.get("destination_role") or None)

    def deactivate_exit_account(self, actor, params, query, body):
        return 200, exit_delivery.deactivate_account(
            self.store, actor, params["delivery_id"],
            deactivation_ref=body.get("deactivation_ref") or "")

    def verify_exit_delivery(self, actor, params, query, body):
        return 200, exit_delivery.verify_retained(
            self.store, actor, params["delivery_id"],
            trust_policy=body.get("trust_policy"),
            witnessed_checkpoint=body.get("witnessed_checkpoint"),
            current_seq=body.get("current_seq"))
