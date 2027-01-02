"""HTTP layer: /v1 command & query contract subset for PR-1 (PRD 17).

Auth: ``Authorization: Bearer <session-token>``.  The production identity
provider is bought, not built (Delivery Plan 10); sessions here model the
context it supplies (person, acting organisation, MFA assurance) so the
authorisation semantics can be tested end to end.  The dev session mint
exists only when BATCH_PASSPORT_DEV_MODE=1 and is refused otherwise.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import (accessibility, actuals, auth, authority, cases, closeout, custody,
               disclosure, disputes,
               evidence, escalation, exit_delivery, export_package, followups, holds,
               native_evidence, operations, policies, projects, retention, reviews,
               signing, status as statussvc, submissions, transport, ui,
               verify as verifiersvc)
from . import RELEASE
from .db import Store
from .http_iter6 import Iter6Handlers
from .http_pr05 import Pr05Handlers
from .http_pr07 import Pr07Handlers
from .http_pr08 import Pr08Handlers
from .http_pr09 import Pr09Handlers
from .http_pr10 import Pr10Handlers
from .http_pr24 import Pr24Handlers
from .http_pr25 import Pr25Handlers
from .http_pr29 import Pr29Handlers
from .http_pr30 import Pr30Handlers
from .http_pr32 import Pr32Handlers
from .http_pr39 import Pr39Handlers
from .http_pr40 import Pr40Handlers
from .http_decision_record import DecisionRecordHandlers
from .http_next_project import NextProjectHandlers
from .http_advisory_inbox import AdvisoryInboxHandlers
from .http_planning_study import PlanningStudyHandlers
from .http_pilot_signoff import PilotSignoffHandlers
from .http_register import RegisterHandlers
from .http_handover import HandoverHandlers
from .http_plan_changes import PlanChangeHandlers
from .http_evidence_levels import EvidenceLevelHandlers
from .http_leads import LeadHandlers
from .http_probe import ProbeHandlers
from .http_parties import PartyHandlers
from .http_counting import CountingHandlers
from .http_demand import DemandHandlers
from .http_interviews import InterviewHandlers
from .http_smallest_sale import SmallestSaleHandlers
from .http_offers import OfferHandlers
from .http_alternatives import AlternativeHandlers
from .http_replays import ReplayHandlers
from .http_gap_claims import GapClaimHandlers
from .http_sales_surface import SalesSurfaceHandlers
from .http_release_acceptance import ReleaseAcceptanceHandlers
from .http_shadow_observation import ShadowObservationHandlers
from .http_signed_history import SignedHistoryHandlers
from .http_workflow import WorkflowHandlers
from .errors import ApiError, concealed_not_found, validation
from .util import canonical_json, correlation_id, new_id, now_iso, sha256_hex

SENSITIVE_PATHS = ("/accept", "/dev/sessions")


def dev_mode_enabled() -> bool:
    return os.environ.get("BATCH_PASSPORT_DEV_MODE", "") in {"1", "true", "True"}


class Router(Iter6Handlers, Pr05Handlers, Pr07Handlers, Pr08Handlers,
             Pr09Handlers, Pr10Handlers, Pr24Handlers, Pr25Handlers,
             Pr29Handlers, Pr30Handlers, Pr32Handlers, Pr39Handlers,
             Pr40Handlers, DecisionRecordHandlers, WorkflowHandlers,
             SignedHistoryHandlers, ShadowObservationHandlers,
             NextProjectHandlers, ReleaseAcceptanceHandlers,
             PlanningStudyHandlers, AdvisoryInboxHandlers,
             PilotSignoffHandlers, RegisterHandlers, HandoverHandlers,
             PlanChangeHandlers, EvidenceLevelHandlers, LeadHandlers,
             ProbeHandlers, PartyHandlers, CountingHandlers, DemandHandlers, InterviewHandlers, SmallestSaleHandlers, OfferHandlers,
             AlternativeHandlers, ReplayHandlers, GapClaimHandlers,
             SalesSurfaceHandlers):
    def __init__(self, store: Store, dev_mode: bool):
        self.store = store
        self.dev_mode = dev_mode
        self.routes = []
        self._register()

    def route(self, method, pattern, handler, auth_required=True):
        regex = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern) + "$")
        self.routes.append((method, regex, handler, auth_required))

    def dispatch(self, method, raw_path, headers, body_bytes):
        parsed = urllib.parse.urlparse(raw_path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        token = None
        authz = headers.get("Authorization") or ""
        if authz.lower().startswith("bearer "):
            token = authz[7:].strip()
        token = token or headers.get("X-Session-Token")

        body = {}
        if body_bytes:
            try:
                body = json.loads(body_bytes.decode("utf-8"))
            except Exception:
                raise validation("Request body must be valid JSON.")
            if not isinstance(body, dict):
                raise validation("Request body must be a JSON object.")

        # Idempotency (PRD 17): same key + same payload replays the stored
        # response; same key + different payload conflicts.  Credential-
        # bearing endpoints are excluded from storage.
        idem_key = headers.get("Idempotency-Key")
        idem_scope = None
        if method == "POST" and idem_key and not any(s in path for s in SENSITIVE_PATHS):
            # Scope by a HASH of the credential: raw session tokens are
            # never persisted (only their hashes are, cf. sessions table).
            scope_seed = sha256_hex((token or "anon").encode())[:32]
            idem_scope = f"{scope_seed}:{method}:{path}"
            req_hash = sha256_hex(canonical_json(body))
            row = self.store.q1(
                "SELECT * FROM idempotency_keys WHERE scope=? AND idem_key=?",
                (idem_scope, idem_key))
            if row:
                if row["request_hash"] != req_hash:
                    raise ApiError(409, "IDEMPOTENCY_CONFLICT",
                                   "This idempotency key was used for a different operation.",
                                   next_actions=["COMPARE_ORIGINAL_OPERATION"])
                return row["status"], json.loads(row["body_json"])

        actor = None
        for m, regex, handler, auth_required in self.routes:
            if m != method:
                continue
            match = regex.match(path)
            if not match:
                continue
            if auth_required:
                actor = auth.actor_from_token(self.store, token)
            status, payload = handler(actor, match.groupdict(), query, body)
            if idem_scope and status < 500:
                with self.store.tx() as conn:
                    conn.execute(
                        "INSERT OR IGNORE INTO idempotency_keys(scope,idem_key,request_hash,"
                        "status,body_json) VALUES(?,?,?,?,?)",
                        (idem_scope, idem_key, req_hash, status,
                         json.dumps(payload, sort_keys=True)))
            return status, payload
        raise concealed_not_found()

    # ------------------------------------------------------------- routes --
    def _register(self):
        r = self.route
        r("GET", "/health", self.health, auth_required=False)
        # The accessible sign-in panel needs the fictional demo identities
        # before it holds a session; the handler refuses outside dev mode.
        r("GET", "/v1/dev/users", self.dev_users, auth_required=False)
        r("POST", "/v1/dev/sessions", self.dev_session, auth_required=False)
        r("POST", "/v1/organisations", self.create_org, auth_required=False)
        r("GET", "/v1/organisations/{org_id}", self.get_org)
        r("POST", "/v1/organisations/{org_id}/verify", self.verify_org)
        r("POST", "/v1/invitations", self.create_invitation)
        r("POST", "/v1/invitations/status", self.invitation_status, auth_required=False)
        r("POST", "/v1/invitations/accept", self.accept_invitation, auth_required=False)
        r("POST", "/v1/invitations/{invitation_id}/revoke", self.revoke_invitation)
        r("POST", "/v1/memberships/revoke", self.revoke_membership)
        r("POST", "/v1/grants", self.issue_grant)
        r("GET", "/v1/grants/{grant_id}", self.get_grant)
        r("POST", "/v1/grants/{grant_id}/revoke", self.revoke_grant)
        r("GET", "/v1/me", self.me)
        r("POST", "/v1/projects", self.create_project)
        r("GET", "/v1/projects", self.list_projects)
        r("GET", "/v1/projects/{project_id}",
            lambda a, p, q, b: (200, projects.get_project(self.store, a, p["project_id"])))
        r("PUT", "/v1/projects/{project_id}/parties/{party_role}", self.set_party)
        r("GET", "/v1/projects/{project_id}/readiness",
            lambda a, p, q, b: (200, projects.get_project(self.store, a, p["project_id"])["readiness"])
            if projects.accessible_project_or_404(self.store, a, p["project_id"]) else None)
        r("GET", "/v1/projects/{project_id}/export-metadata", self.export_metadata)
        r("POST", "/v1/profiles", self.create_profile)
        r("GET", "/v1/profiles/{profile_id}",
            lambda a, p, q, b: (200, authority.get_profile(self.store, a, p["profile_id"])))
        r("POST", "/v1/profiles/{profile_id}/versions", self.supersede_profile)
        r("GET", "/v1/profiles/{profile_id}/versions",
            lambda a, p, q, b: (200, {"items": authority.list_versions(self.store, a, p["profile_id"])}))
        r("POST", "/v1/instruments", self.record_instrument)
        r("GET", "/v1/instruments", self.list_instruments_route)
        r("GET", "/v1/instruments/{instrument_id}", self.get_instrument_route)
        r("GET", "/v1/instruments/{instrument_id}/chain", self.instrument_chain_route)
        r("POST", "/v1/instruments/{instrument_id}/cancel",
          self.cancel_instrument_route)
        r("POST", "/v1/findings", self.record_finding)
        r("POST", "/v1/scope-determinations", self.record_scope_determination_route)
        r("POST", "/v1/evidence-docs", self.record_evidence_doc)
        r("POST", "/v1/evidence-docs/{doc_id}/verify", self.verify_evidence_doc_route)
        r("POST", "/v1/findings/{finding_id}/verify-inapplicability",
          self.verify_inapplicability_route)
        r("POST", "/v1/assessments", self.run_assessment)
        r("GET", "/v1/assessments", self.list_assessments)
        r("GET", "/v1/search", self.search)
        r("GET", "/v1/audit/verify", self.audit_verify)
        # PR-2 (Iteration 4): cases/batches (PR-05..08)
        r("POST", "/v1/batches", self.create_batch)
        r("GET", "/v1/batches/{batch_id}",
            lambda a, p, q, b: (200, cases.get_batch(self.store, a, p["batch_id"])))
        r("POST", "/v1/batches/{batch_id}/revisions", self.add_revision)
        r("GET", "/v1/batches/{batch_id}/revisions",
            lambda a, p, q, b: (200, {"items": cases.list_revisions(self.store, a, p["batch_id"])}))
        r("GET", "/v1/revisions/{revision_id}",
            lambda a, p, q, b: (200, cases.get_revision(self.store, a, p["revision_id"])))
        r("POST", "/v1/revisions/{revision_id}/assets", self.set_assets)
        r("POST", "/v1/revisions/{revision_id}/quantity", self.set_quantity)
        r("POST", "/v1/revisions/{revision_id}/declarations", self.add_declaration)
        r("GET", "/v1/revisions/{revision_id}/declaration-completeness",
            self.declaration_completeness)
        r("POST", "/v1/revisions/{revision_id}/declaration-assertion",
            self.set_declaration_assertion)
        r("POST", "/v1/batches/{batch_id}/splits", self.split_batch)
        r("GET", "/v1/batches/{batch_id}/splits",
            lambda a, p, q, b: (200, {"items": cases.list_splits(self.store, a, p["batch_id"])}))
        r("POST", "/v1/batches/{batch_id}/merge", self.merge_batches)
        # PR-5 (PR-05 audit): verified-context resolution, related batches,
        # lineage and duplicate detection.
        r("POST", "/v1/projects/{project_id}/asset-resolution", self.resolve_asset)
        r("POST", "/v1/batches/{batch_id}/related", self.create_related_batch)
        r("GET", "/v1/batches/{batch_id}/lineage",
            lambda a, p, q, b: (200, cases.batch_lineage(self.store, a, p["batch_id"])))
        r("GET", "/v1/batches/{batch_id}/duplicates",
            lambda a, p, q, b: (200, cases.duplicate_candidates(self.store, a, batch_id=p["batch_id"])))
        r("POST", "/v1/batches/{batch_id}/distinctness", self.record_distinctness)
        r("GET", "/v1/batches/{batch_id}/distinctness",
            lambda a, p, q, b: (200, {"items": cases.list_distinctness_reviews(self.store, a, p["batch_id"])}))
        # PR-09 custody
        r("POST", "/v1/samples", self.create_sample)
        r("GET", "/v1/samples/{sample_id}",
            lambda a, p, q, b: (200, custody.get_sample(self.store, a, p["sample_id"])))
        r("POST", "/v1/samples/{sample_id}/handoffs", self.record_handoff)
        r("POST", "/v1/custody-handoffs/{handoff_id}/accept", self.accept_handoff)
        r("POST", "/v1/samples/{sample_id}/final-disposition",
            self.record_final_disposition)
        r("GET", "/v1/revisions/{revision_id}/custody-completeness",
            self.custody_completeness)
        # PR-10/PR-37 evidence + lab certificates
        r("POST", "/v1/evidence-files", self.record_evidence_file)
        r("GET", "/v1/evidence-files", self.list_evidence_files)
        r("GET", "/v1/evidence-files/{evidence_id}",
            lambda a, p, q, b: (200, evidence.get_evidence_file(self.store, a, p["evidence_id"])))
        r("POST", "/v1/evidence-files/{evidence_id}/scan-status", self.set_scan_status)
        r("POST", "/v1/evidence-files/{evidence_id}/review-status", self.set_review_status)
        r("GET", "/v1/evidence-files/{evidence_id}/diff", self.diff_evidence)
        r("POST", "/v1/laboratories", self.record_laboratory)
        r("GET", "/v1/laboratories", self.list_laboratories)
        r("GET", "/v1/laboratories/{laboratory_id}",
          lambda a, p, q, b: (200, evidence.get_laboratory(self.store, a,
                                                           p["laboratory_id"])))
        r("POST", "/v1/laboratories/{laboratory_id}/withdraw-recognition",
          self.withdraw_laboratory_recognition)
        r("POST", "/v1/official-references", self.record_official_reference)
        r("POST", "/v1/deficiencies", self.record_deficiency)
        r("GET", "/v1/deficiencies/{deficiency_id}",
          lambda a, p, q, b: (200, evidence.get_deficiency(self.store, a,
                                                           p["deficiency_id"])))
        r("POST", "/v1/deficiencies/{deficiency_id}/resolve",
          self.resolve_deficiency)
        r("POST", "/v1/lab-certificates", self.record_lab_certificate)
        r("GET", "/v1/lab-certificates/{certificate_id}",
            lambda a, p, q, b: (200, evidence.get_lab_certificate(self.store, a, p["certificate_id"])))
        r("POST", "/v1/evidence-files/{evidence_id}/attestations", self.attest_evidence)
        r("GET", "/v1/evidence-files/{evidence_id}/mandatory-test", self.mandatory_test)
        # PR-36 transport
        r("POST", "/v1/consignments", self.create_consignment)
        r("GET", "/v1/consignments/{consignment_id}",
            lambda a, p, q, b: (200, transport.get_consignment(self.store, a, p["consignment_id"])))
        r("GET", "/v1/batches/{batch_id}/consignments",
            lambda a, p, q, b: (200, {"items": transport.list_consignments(self.store, a, p["batch_id"])}))
        r("POST", "/v1/consignments/{consignment_id}/dispatch", self.dispatch_trip)
        r("POST", "/v1/consignments/{consignment_id}/receipts", self.record_receipt)
        r("POST", "/v1/consignments/{consignment_id}/destination-proofs",
          self.record_destination_proof)
        r("POST", "/v1/consignments/{consignment_id}/rejection-dispositions",
          self.record_rejection_disposition)
        r("POST", "/v1/consignments/{consignment_id}/waste-documents",
            self.record_waste_document)
        r("GET", "/v1/batches/{batch_id}/reconciliation",
            lambda a, p, q, b: (200, transport.reconcile_batch(self.store, a, p["batch_id"])))
        # PR-3 (Iteration 5): policy/checks (PR-11/12)
        r("POST", "/v1/policies", self.create_policy)
        r("GET", "/v1/policies", self.list_policies)
        r("GET", "/v1/policies/{policy_id}",
            lambda a, p, q, b: (200, policies.get_policy(self.store, a, p["policy_id"])))
        r("POST", "/v1/policies/{policy_id}/submit-approval", self.submit_policy)
        r("POST", "/v1/policies/{policy_id}/approve", self.approve_policy)
        r("POST", "/v1/revisions/{revision_id}/checks", self.run_checks)
        r("GET", "/v1/revisions/{revision_id}/checks", self.list_checks)
        r("POST", "/v1/revisions/{revision_id}/check-exceptions", self.record_exception)
        # PR-13 submission packet/seal/tracking
        r("POST", "/v1/revisions/{revision_id}/packet", self.build_packet)
        r("POST", "/v1/revisions/{revision_id}/seal", self.seal_revision)
        r("GET", "/v1/submissions/{submission_id}",
            lambda a, p, q, b: (200, submissions.get_submission(self.store, a, p["submission_id"])))
        r("POST", "/v1/submissions/{submission_id}/dispatch", self.record_dispatch)
        r("POST", "/v1/submissions/{submission_id}/reviewer-receipt", self.record_reviewer_receipt)
        r("POST", "/v1/submissions/{submission_id}/official-receipt", self.record_official_receipt)
        r("GET", "/v1/revisions/{revision_id}/compare/{other_revision_id}",
            lambda a, p, q, b: (200, submissions.compare_revisions(self.store, a, p["revision_id"], p["other_revision_id"])))
        # PR-14 review questions
        r("POST", "/v1/revisions/{revision_id}/reviews", self.assign_review)
        r("GET", "/v1/reviews/{review_id}",
            lambda a, p, q, b: (200, reviews.get_review(self.store, a, p["review_id"])))
        r("POST", "/v1/reviews/{review_id}/questions", self.add_question)
        r("POST", "/v1/review-questions/{question_id}/resolve", self.resolve_question)
        r("GET", "/v1/revisions/{revision_id}/questions",
            lambda a, p, q, b: (200, {"items": reviews.list_questions_for_revision(self.store, a, p["revision_id"])}))
        # PR-15 signing challenges
        r("POST", "/v1/signing/preview", self.signing_preview)
        r("POST", "/v1/signing/challenges", self.create_challenge)
        r("POST", "/v1/signing/complete", self.complete_signing)
        r("POST", "/v1/signing/challenges/{challenge_id}/refuse", self.refuse_signing)
        r("GET", "/v1/revisions/{revision_id}/signatures",
            lambda a, p, q, b: (200, {"items": signing.list_signatures(self.store, a, p["revision_id"])}))
        # PR-16 decisions
        r("POST", "/v1/decisions", self.record_decision)
        r("GET", "/v1/decisions/{decision_id}",
            lambda a, p, q, b: (200, signing.get_decision(self.store, a, p["decision_id"])))
        r("GET", "/v1/revisions/{revision_id}/decisions",
            lambda a, p, q, b: (200, {"items": signing.list_decisions(self.store, a, p["revision_id"])}))
        r("POST", "/v1/decisions/{decision_id}/verify", self.verify_decision)
        # PRD §01/§14: a withdrawal is its own signed record, verified like the
        # decision it withdraws.
        r("POST", "/v1/decisions/{decision_id}/withdraw",
          self.withdraw_decision_route)
        r("GET", "/v1/decisions/{decision_id}/withdrawals",
          self.list_decision_withdrawals)
        r("GET", "/v1/decision-withdrawals/{withdrawal_id}",
          lambda a, p, q, b: (200, signing.get_withdrawal(
              self.store, a, p["withdrawal_id"])))
        r("POST", "/v1/decision-withdrawals/{withdrawal_id}/verify",
          self.verify_decision_withdrawal)
        # PR-38 native signed evidence + section 63 support inventory
        r("POST", "/v1/signed-artefacts", self.register_artefact)
        r("GET", "/v1/signed-artefacts/{artefact_id}",
            lambda a, p, q, b: (200, native_evidence.get_signed_artefact(self.store, a, p["artefact_id"])))
        r("POST", "/v1/signed-artefacts/{artefact_id}/verify", self.verify_artefact)
        r("GET", "/v1/section63-inventory", self.section63_inventory)
        r("POST", "/v1/external-orders", self.import_external_order)
        r("GET", "/v1/signing-keys", self.list_signing_keys)
        r("POST", "/v1/signing-keys/rotate", self.rotate_signing_key)
        # PR-4 (Iteration 6): current status, holds, escalation (PR-17/18/19)
        r("GET", "/v1/batches/{batch_id}/status", self.batch_status)
        r("GET", "/v1/statuses", self.list_statuses)
        r("POST", "/v1/batches/{batch_id}/status-snapshots", self.create_snapshot)
        r("GET", "/v1/batches/{batch_id}/status-snapshots", self.list_snapshots)
        r("POST", "/v1/batches/{batch_id}/holds", self.record_hold)
        r("GET", "/v1/batches/{batch_id}/holds",
            lambda a, p, q, b: (200, {"items": holds.list_holds(self.store, a, p["batch_id"])}))
        r("GET", "/v1/holds/{hold_id}",
            lambda a, p, q, b: (200, holds.get_hold(self.store, a, p["hold_id"])))
        r("POST", "/v1/holds/{hold_id}/confirm", self.confirm_hold)
        r("POST", "/v1/holds/{hold_id}/acknowledge", self.acknowledge_hold)
        r("POST", "/v1/holds/{hold_id}/correct-scope", self.correct_hold_scope)
        r("POST", "/v1/holds/{hold_id}/field-confirmations", self.record_field_confirmation)
        r("POST", "/v1/holds/{hold_id}/release", self.release_hold)
        r("POST", "/v1/holds/{hold_id}/escalations", self.create_escalation)
        r("GET", "/v1/holds/{hold_id}/escalations", self.list_escalations)
        r("GET", "/v1/escalation-notices/{notice_id}",
            lambda a, p, q, b: (200, escalation.get_escalation_notice(self.store, a, p["notice_id"])))
        r("POST", "/v1/escalation-notices/{notice_id}/attempts", self.record_escalation_attempt)
        r("POST", "/v1/escalation-notices/{notice_id}/acknowledge", self.acknowledge_escalation)
        r("POST", "/v1/escalation-notices/{notice_id}/assign-backup", self.assign_backup)
        r("POST", "/v1/escalation-notices/{notice_id}/reconcile", self.reconcile_escalation)
        # PR-20 execution actuals + PR-21 closeout
        r("POST", "/v1/batches/{batch_id}/execution-reports", self.record_execution)
        r("GET", "/v1/batches/{batch_id}/execution-reports",
            lambda a, p, q, b: (200, {"items": actuals.list_execution_reports(self.store, a, p["batch_id"])}))
        r("GET", "/v1/execution-reports/{execution_id}",
            lambda a, p, q, b: (200, actuals.get_execution_report(self.store, a, p["execution_id"])))
        r("POST", "/v1/execution-reports/{execution_id}/amendments", self.amend_execution)
        r("POST", "/v1/execution-reports/{execution_id}/incident-review", self.record_incident_review)
        r("POST", "/v1/batches/{batch_id}/closeout-runs", self.create_closeout)
        r("GET", "/v1/batches/{batch_id}/closeout-runs",
            lambda a, p, q, b: (200, {"items": closeout.list_closeouts(self.store, a, p["batch_id"])}))
        r("GET", "/v1/closeout-runs/{closeout_id}",
            lambda a, p, q, b: (200, closeout.get_closeout(self.store, a, p["closeout_id"])))
        # PR-22 follow-up
        r("POST", "/v1/followup-definitions", self.create_followup_definition)
        r("GET", "/v1/followup-definitions",
            lambda a, p, q, b: (200, {"items": followups.list_definitions(self.store, a, q.get("project_id") or "")})
            if q.get("project_id") else (_ for _ in ()).throw(validation("project_id query parameter is required.")))
        r("POST", "/v1/batches/{batch_id}/followup-assignments", self.assign_followup)
        r("GET", "/v1/batches/{batch_id}/followup-assignments",
            lambda a, p, q, b: (200, {"items": followups.list_assignments(self.store, a, p["batch_id"])}))
        r("GET", "/v1/followup-assignments/{assignment_id}",
            lambda a, p, q, b: (200, followups.get_assignment(self.store, a, p["assignment_id"])))
        r("POST", "/v1/followup-assignments/{assignment_id}/outcomes", self.record_followup_outcome)
        # PR-23 disputes
        r("POST", "/v1/batches/{batch_id}/disputes", self.create_dispute)
        r("GET", "/v1/batches/{batch_id}/disputes",
            lambda a, p, q, b: (200, {"items": disputes.list_disputes(self.store, a, p["batch_id"])}))
        r("GET", "/v1/disputes/{dispute_id}",
            lambda a, p, q, b: (200, disputes.get_dispute(self.store, a, p["dispute_id"])))
        r("POST", "/v1/disputes/{dispute_id}/evidence", self.add_dispute_evidence)
        r("POST", "/v1/disputes/{dispute_id}/counterstatement", self.record_counterstatement)
        r("POST", "/v1/disputes/{dispute_id}/assign-reviewer", self.assign_dispute_reviewer)
        r("POST", "/v1/disputes/{dispute_id}/resolve", self.resolve_dispute)
        # PR-31 access (PRD 11): the structural WCAG 2.2 AA report over the
        # core paths this server serves.  It reads markup, never case data.
        r("GET", "/v1/accessibility/audit",
          lambda a, p, q, b: (200, accessibility.audit_pages()))
        # PR-39 incident clocks (PRD 11 / A20): two separated clocks, the log
        # retention that applies and the DPDP commencement record.  The clock
        # view is registered before the id route so it is not read as an id.
        r("GET", "/v1/incidents/clocks", self.incident_clocks)
        r("GET", "/v1/incidents/disclosure-matrix", self.disclosure_matrix)
        r("GET", "/v1/incidents", self.list_incidents)
        r("POST", "/v1/incidents", self.raise_incident)
        r("GET", "/v1/incidents/{incident_id}", self.get_incident)
        r("POST", "/v1/incidents/{incident_id}/notify", self.notify_incident)
        r("POST", "/v1/incidents/{incident_id}/close", self.close_incident)
        r("POST", "/v1/incidents/{incident_id}/qualify", self.qualify_incident)
        r("GET", "/v1/incidents/{incident_id}/qualifications",
          self.list_qualifications)
        r("GET", "/v1/retention/log-obligations", self.list_log_obligations)
        r("POST", "/v1/retention/log-obligations", self.declare_log_obligation)
        r("GET", "/v1/retention/log-disposals", self.list_log_disposals)
        r("POST", "/v1/retention/log-disposals", self.request_log_disposal)
        r("GET", "/v1/data-protection/provisions", self.list_provisions)
        r("POST", "/v1/data-protection/provisions", self.declare_provision)
        r("GET", "/v1/data-protection/minimisation", self.minimisation)
        # PR-40 field comprehension (PRD 11 / A21): the receipt in the reader's
        # language, the offline rendering, official channels and participation.
        r("GET", "/v1/field/locales", self.field_locales)
        r("GET", "/v1/field/catalogue", self.field_catalogue)
        r("GET", "/v1/field/receipts/{batch_id}", self.field_receipt)
        r("GET", "/v1/field/channels", self.list_field_channels)
        r("POST", "/v1/field/channels", self.declare_field_channel)
        r("GET", "/v1/projects/{project_id}/participation",
          self.project_participation)
        r("GET", "/v1/projects/{project_id}/participation/performance",
          self.project_participation_performance)
        r("POST", "/v1/field/bundles", self.issue_field_bundle)
        r("POST", "/v1/field/bundles/{bundle_id}/verify",
          self.verify_field_bundle)
        # PR-41 (§32): the minimum production decision record — one row per
        # required decision, the standing basis a row may lean on, and gate
        # evidence recorded by the owner accountable for it.
        r("GET", "/v1/cases/{batch_id}/decision-record",
          self.case_decision_record)
        r("POST", "/v1/cases/{batch_id}/decision-record/rows",
          self.record_decision_row)
        r("GET", "/v1/cases/{batch_id}/decision-summary",
          self.case_decision_summary)
        r("POST", "/v1/standing-determinations",
          self.declare_standing_determination)
        r("GET", "/v1/projects/{project_id}/standing-determinations",
          self.list_standing_determinations)
        r("GET", "/v1/release-gates", self.gate_definitions)
        r("GET", "/v1/release-gates/rerun", self.rerun_matrix)
        r("POST", "/v1/releases/{release_ref}/gates/{gate}/evidence",
          self.record_gate_evidence)
        r("GET", "/v1/releases/{release_ref}", self.release_state)
        r("POST", "/v1/releases/{release_ref}/triggers",
          self.record_release_trigger)
        # PR-47 (§30–31): the release acceptance record — the tests behind it,
        # the waivers that cover what failed, the traceability table, and the
        # summary both organisations receive.
        r("POST", "/v1/releases/{release_ref}/tests",
          self.record_acceptance_test)
        r("GET", "/v1/releases/{release_ref}/tests",
          self.list_acceptance_tests)
        r("GET", "/v1/releases/{release_ref}/acceptance/state",
          self.acceptance_state)
        r("POST", "/v1/releases/{release_ref}/acceptance",
          self.record_acceptance)
        r("GET", "/v1/releases/{release_ref}/acceptance",
          self.acceptance_record)
        r("GET", "/v1/releases/{release_ref}/acceptance/summary",
          self.acceptance_summary)
        # PR-48 (§26–27 / R2-01…R2-04): layer 2, the bounded planning-study
        # advisory.  Both layers start disabled and are enabled independently.
        r("GET", "/v1/research/layers", self.research_layers)
        r("POST", "/v1/research/layers/{layer}/promote",
          self.promote_research_layer)
        r("POST", "/v1/research/layers/{layer}/disable",
          self.disable_research_layer)
        r("POST", "/v1/planning-studies", self.register_planning_study)
        r("GET", "/v1/planning-studies", self.list_planning_studies)
        r("POST", "/v1/planning-studies/{study_id}/evaluations",
          self.record_surrogate_evaluation)
        r("GET", "/v1/planning-studies/{study_id}/evaluations",
          self.list_surrogate_evaluations)
        r("POST", "/v1/planning-studies/{study_id}/calibrations",
          self.record_calibration_set)
        r("POST", "/v1/cases/{batch_id}/planning-advisory",
          self.planning_advisory)
        r("GET", "/v1/cases/{batch_id}/planning-advisories",
          self.list_planning_advisories)
        r("POST", "/v1/planning-advisories/{advisory_id}/referral",
          self.record_advisory_referral)
        r("POST", "/v1/planning-advisories/{advisory_id}/disagreement",
          self.record_advisory_disagreement)
        r("GET", "/v1/planning-advisories/bound", self.rare_event_bound)
        # PR-49 (§28 / R3-01…R3-03): layer 3, the reviewed aggregate advisory
        # inbox.  It routes information and measures its own usefulness; it never
        # touches a status, a hold or a passport check.
        r("GET", "/v1/advisory-inbox/layers", self.inbox_layers)
        r("POST", "/v1/advisory-inbox/promote", self.promote_inbox)
        r("POST", "/v1/advisory-inbox/disable", self.disable_inbox)
        r("POST", "/v1/advisory-inbox/sources", self.register_advisory_source)
        r("GET", "/v1/advisory-inbox/sources", self.list_advisory_sources)
        r("POST", "/v1/advisory-inbox/sources/{source_id}/revoke",
          self.revoke_advisory_source)
        r("POST", "/v1/advisories", self.ingest_advisory)
        r("GET", "/v1/advisories", self.list_advisories)
        r("GET", "/v1/advisories/{notice_id}", self.get_advisory)
        r("POST", "/v1/advisories/{notice_id}/withdraw", self.withdraw_advisory)
        r("GET", "/v1/advisories/{notice_id}/delivery", self.advisory_delivery)
        r("POST", "/v1/advisories/{notice_id}/route", self.route_advisory)
        r("POST", "/v1/advisory-routes/{route_id}/deliver", self.deliver_route)
        r("POST", "/v1/advisory-routes/{route_id}/acknowledge",
          self.acknowledge_route)
        r("POST", "/v1/advisory-routes/{route_id}/resolve", self.resolve_route)
        r("POST", "/v1/advisory-routes/{route_id}/repeat", self.repeat_alert)
        r("POST", "/v1/advisories/{notice_id}/links", self.link_advisory)
        r("GET", "/v1/advisories/{notice_id}/related-cases", self.related_cases)
        r("POST", "/v1/advisory-inbox/episodes", self.record_episode)
        r("GET", "/v1/advisory-inbox/report", self.inbox_report)
        r("GET", "/v1/advisory-inbox/feed", self.feed_state)
        r("GET", "/v1/releases/{release_ref}/trace",
          self.acceptance_traceability)
        r("POST", "/v1/releases/{release_ref}/waivers",
          self.grant_acceptance_waiver)
        r("GET", "/v1/releases/{release_ref}/waivers",
          self.list_acceptance_waivers)
        r("POST", "/v1/releases/{release_ref}/waivers/{waiver_id}/withdraw",
          self.withdraw_acceptance_waiver)
        # PR-53 (§31): the pilot register — the six owners and their defaults,
        # the local decisions, the baseline versions that put an area back to
        # sign-off, and the approvals that name only what an owner has signed.
        r("GET", "/v1/projects/{project_id}/pilot", self.pilot_state)
        r("GET", "/v1/projects/{project_id}/pilot/areas/{area}",
          self.pilot_area)
        r("GET", "/v1/projects/{project_id}/pilot/capabilities",
          self.pilot_capabilities)
        r("GET", "/v1/projects/{project_id}/pilot/capabilities/{capability}",
          self.pilot_capability)
        r("GET", "/v1/projects/{project_id}/pilot/approvals",
          self.list_pilot_approvals)
        r("POST", "/v1/projects/{project_id}/pilot/approvals",
          self.record_pilot_approval)
        r("GET", "/v1/pilot/decisions", self.list_pilot_decisions)
        r("POST", "/v1/pilot/decisions", self.record_pilot_decision)
        r("POST", "/v1/pilot/decisions/{decision_id}/withdrawal",
          self.withdraw_pilot_decision)
        r("GET", "/v1/pilot/baselines", self.pilot_baselines)
        r("POST", "/v1/pilot/baselines", self.record_pilot_baseline)
        r("GET", "/v1/pilot/decision-log", self.pilot_decision_log)
        r("POST", "/v1/projects/{project_id}/discovery", self.record_discovery)
        # PR-55 (Delivery Plan §01): read the customer's own commissioning
        # register, and list a project's cases with what it does not record.
        r("POST", "/v1/projects/{project_id}/register/imports",
          self.import_register)
        r("GET", "/v1/projects/{project_id}/register/imports",
          self.list_imports)
        r("GET", "/v1/projects/{project_id}/register/imports/{import_id}",
          self.get_import)
        r("GET", "/v1/projects/{project_id}/cases", self.list_cases)
        # PR-56 (Delivery Plan §01): the returned handover file — the reviewer's
        # answer about a sealed packet, which is not a decision.
        r("POST", "/v1/submissions/{submission_id}/returns",
          self.file_handover_return)
        r("GET", "/v1/submissions/{submission_id}/returns",
          self.list_handover_returns)
        r("GET", "/v1/returns/{return_id}", self.get_handover_return)
        r("GET", "/v1/projects/{project_id}/returns", self.list_project_returns)
        # PR-57 (Delivery Plan §01): a change of plan as a first-class outcome — the
        # plan cited, what it became, who decided it, and what the record cannot prove.
        r("POST", "/v1/batches/{batch_id}/plan-changes", self.record_plan_change)
        r("GET", "/v1/batches/{batch_id}/plan-changes", self.list_plan_changes)
        r("GET", "/v1/plan-changes/{change_id}", self.get_plan_change)
        r("GET", "/v1/batches/{batch_id}/plan", self.case_plan)
        r("GET", "/v1/projects/{project_id}/plan-changes",
          self.list_project_plan_changes)
        # PR-58 (Delivery Plan §01, Gap 4): evidence levels as a machine-readable
        # scale — what has been checked about an artefact, and what has not.
        r("GET", "/v1/evidence-levels/scale", self.evidence_level_scale)
        r("GET", "/v1/evidence-files/{evidence_id}/level", self.evidence_level)
        r("GET", "/v1/batches/{batch_id}/evidence-levels", self.evidence_ladder)
        # PR-59 (Delivery Plan §02): the published record is a lead, not proof.
        r("POST", "/v1/projects/{project_id}/leads", self.record_lead)
        r("GET", "/v1/projects/{project_id}/leads", self.list_leads)
        r("GET", "/v1/projects/{project_id}/leads/summary", self.lead_summary)
        r("GET", "/v1/leads/{lead_id}", self.get_lead)
        r("POST", "/v1/leads/{lead_id}/promote", self.promote_lead)
        r("GET", "/v1/leads/{lead_id}/valid-on", self.lead_valid_on)
        r("POST", "/v1/projects/{project_id}/lead-contradictions",
          self.record_contradiction)
        r("GET", "/v1/projects/{project_id}/lead-contradictions",
          self.list_contradictions)
        r("POST", "/v1/lead-contradictions/{contradiction_id}/resolve",
          self.resolve_contradiction)
        # PR-60 (Delivery Plan §02): the field question that can disprove the thesis —
        # five links, the last three flush records, and the minutes it took.
        r("POST", "/v1/projects/{project_id}/flush-probes", self.open_probe)
        r("GET", "/v1/projects/{project_id}/flush-probes", self.list_probes)
        r("GET", "/v1/projects/{project_id}/flush-probes/report", self.project_report)
        r("GET", "/v1/flush-probes/{probe_id}", self.get_probe)
        r("POST", "/v1/flush-probes/{probe_id}/records", self.record_flush)
        r("POST", "/v1/flush-probes/{probe_id}/close", self.close_probe)
        r("GET", "/v1/flush-probes/{probe_id}/report", self.probe_report)
        # PR-61 (Delivery Plan §02, Cheyenne): an account holder, a contractor, a site
        # operator and a notice recipient are four parties, and none is inferred.
        r("GET", "/v1/projects/{project_id}/party-separation",
          self.party_separation)
        r("POST", "/v1/projects/{project_id}/notice-recipient",
          self.designate_notice_recipient)
        r("GET", "/v1/projects/{project_id}/notice-recipient/service-check",
          self.notice_service_check)
        # PR-63 (Delivery Plan §03): the case is the unit, counted once, whatever its
        # outcome — a package may hold several cases and is never the unit itself.
        r("GET", "/v1/projects/{project_id}/case-counts", self.case_count_report)
        r("POST", "/v1/projects/{project_id}/case-counts", self.count_case)
        r("GET", "/v1/case-counts/{count_id}", self.get_count)
        r("POST", "/v1/case-counts/{count_id}/withdraw", self.withdraw_count)
        # PR-64 (Delivery Plan §03): a survey is an intention, not a count — and a
        # prospect list is arithmetic that names the source of every input.
        r("GET", "/v1/demand/claims", self.demand_claims)
        r("POST", "/v1/demand/claims", self.record_demand_claim)
        r("GET", "/v1/demand/claims/{claim_id}", self.demand_claim)
        r("POST", "/v1/demand/claims/{claim_id}/convert", self.convert_demand_claim)
        r("GET", "/v1/demand/prospect-lists", self.prospect_lists)
        r("POST", "/v1/demand/prospect-lists", self.create_prospect_list)
        r("GET", "/v1/demand/prospect-lists/{list_id}", self.prospect_list)
        r("POST", "/v1/demand/prospect-lists/{list_id}/inputs", self.record_prospect_input)
        r("POST", "/v1/demand/prospect-lists/{list_id}/accounts",
          self.record_prospect_account)
        r("GET", "/v1/demand/prospect-lists/{list_id}/size", self.prospect_list_size)
        # PR-65 (Delivery Plan §03): who gets the first call, and who not yet — five
        # interviews with a purchase motive, four named exclusions, and a closed-arrangement
        # fallback that is never presented as two-party clearance.
        r("GET", "/v1/demand/interview-registers", self.interview_registers)
        r("POST", "/v1/demand/interview-registers", self.open_interview_register)
        r("GET", "/v1/demand/interview-registers/{register_id}", self.interview_register)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees",
          self.record_interviewee)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/motive", self.record_purchase_motive)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/exclude", self.exclude_interviewee)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/withdraw-exclusion", self.withdraw_interviewee_exclusion)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/closed-arrangement", self.record_closed_arrangement)
        r("GET", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/closed-arrangement", self.closed_arrangement)
        r("POST", "/v1/demand/interview-registers/{register_id}/interviewees/"
          "{interviewee_ref}/closed-arrangement/attest-two-party",
          self.attest_closed_arrangement)
        r("GET", "/v1/demand/interview-registers/{register_id}/first-cohort",
          self.first_cohort)
        # PR-66 (Delivery Plan §03): the smallest sale — one phase's trail rebuilt from the
        # client's redacted copies, criteria agreed in advance, four deliverables, and an
        # outside reviewer who reads revision, receiving party and quantity unaided.
        r("GET", "/v1/smallest-sales", self.smallest_sales)
        r("POST", "/v1/smallest-sales", self.open_smallest_sale)
        r("GET", "/v1/smallest-sales/{phase_id}", self.smallest_sale)
        r("POST", "/v1/smallest-sales/{phase_id}/criteria", self.record_sale_criterion)
        r("POST", "/v1/smallest-sales/{phase_id}/criteria/{criterion_ref}/outcome",
          self.record_criterion_outcome)
        r("POST", "/v1/smallest-sales/{phase_id}/deliverables", self.record_sale_deliverable)
        r("POST", "/v1/smallest-sales/{phase_id}/copies", self.record_client_copy)
        r("GET", "/v1/smallest-sales/{phase_id}/trail", self.smallest_sale_trail)
        r("POST", "/v1/smallest-sales/{phase_id}/conflict-closures", self.close_copy_conflict)
        r("POST", "/v1/smallest-sales/{phase_id}/reviews", self.record_outside_review)
        r("GET", "/v1/smallest-sales/{phase_id}/reviews", self.smallest_sale_reviews)
        # PR-67 (Delivery Plan §03): an offer is built from the interview register and
        # re-checked against it on every read — never on an excluded record, and never
        # calling a single-party position two-party clearance.
        r("GET", "/v1/demand/offers", self.offers)
        r("POST", "/v1/demand/offers", self.open_offer)
        r("GET", "/v1/demand/offers/{offer_id}", self.offer)
        r("POST", "/v1/demand/offers/{offer_id}/parties", self.add_offer_party)
        # PR-69 (Delivery Plan §04): an alternative is a citation with a demonstration to
        # request. Nothing here can say a tool lacks a capability — a gap stays unproven
        # until the same redacted case has been replayed. The summary route is registered
        # before the identifier route so it is not shadowed by it.
        r("POST", "/v1/alternatives", self.record_alternative)
        r("GET", "/v1/alternatives", self.list_alternatives)
        r("GET", "/v1/alternatives/summary", self.alternatives_summary)
        r("GET", "/v1/alternatives/{alternative_id}", self.get_alternative)
        r("POST", "/v1/alternatives/{alternative_id}/demonstrations",
          self.ask_for_demonstration)
        r("POST", "/v1/alternatives/{alternative_id}/demonstrations/{ask_id}/response",
          self.record_demonstration_response)
        # PR-71 (Delivery Plan §04): the replay on the same redacted case. The task rows come
        # from the register's agreed demonstrations, never from the request body; the
        # disposition is derived on every read, and nothing here writes a verdict.
        r("POST", "/v1/alternatives/{alternative_id}/replays", self.open_replay)
        r("GET", "/v1/alternatives/{alternative_id}/replays", self.list_replays)
        r("GET", "/v1/replays/{replay_id}", self.get_replay)
        r("GET", "/v1/replays/{replay_id}/report", self.replay_report)
        r("POST", "/v1/replays/{replay_id}/tasks", self.record_replay_task)
        r("POST", "/v1/replays/{replay_id}/effort", self.record_replay_effort)
        r("POST", "/v1/replays/{replay_id}/close", self.close_replay)

        # §04 (PR-72): the gap claim — a pointer at a replay that found an observed failure,
        # on one case, acknowledging the three things it does not establish.
        r("POST", "/v1/alternatives/{alternative_id}/gap-claims", self.record_gap_claim)
        r("GET", "/v1/alternatives/{alternative_id}/gap-claims", self.list_gap_claims)
        r("GET", "/v1/gap-claims/{claim_id}", self.get_gap_claim)
        r("GET", "/v1/gap-claims/{claim_id}/report", self.gap_claim_report)
        r("POST", "/v1/gap-claims/{claim_id}/withdraw", self.withdraw_gap_claim)

        # §04 (PR-73): the sales surface — the eight sections a buyer reads, issued against a
        # supported claim, stored and hashed so nothing they were shown can change afterwards.
        r("POST", "/v1/alternatives/{alternative_id}/briefings", self.issue_briefing)
        r("GET", "/v1/alternatives/{alternative_id}/briefings", self.list_briefings)
        r("GET", "/v1/briefings/{briefing_id}", self.get_briefing)
        r("GET", "/v1/briefings/{briefing_id}/report", self.briefing_report)
        r("POST", "/v1/briefings/{briefing_id}/supersede", self.supersede_briefing)
        r("POST", "/v1/demand/offers/{offer_id}/parties/{interviewee_ref}/withdraw",
          self.withdraw_offer_party)
        r("POST", "/v1/demand/offers/{offer_id}/basis", self.amend_offer_basis)
        r("POST", "/v1/demand/offers/{offer_id}/withdraw", self.withdraw_offer)
        r("GET", "/v1/projects/{project_id}/discovery", self.discovery_snapshot)
        r("GET", "/v1/projects/{project_id}/discovery/g1",
          self.discovery_g1_evidence)
        r("POST", "/v1/projects/{project_id}/field-mappings",
          self.record_field_mapping_set)
        r("GET", "/v1/projects/{project_id}/field-mappings",
          self.current_field_mapping_set)
        r("POST", "/v1/projects/{project_id}/workflow/acceptances/{acceptance}",
          self.run_acceptance)
        r("POST", "/v1/projects/{project_id}/workflow/effective-date-tests",
          self.run_effective_date_tests)
        r("POST", "/v1/projects/{project_id}/reconciliation",
          self.run_reconciliation)
        r("POST", "/v1/projects/{project_id}/workflow",
          self.record_core_workflow)
        r("GET", "/v1/projects/{project_id}/workflow", self.workflow_snapshot)
        r("GET", "/v1/projects/{project_id}/workflow/g2", self.workflow_g2_evidence)
        r("POST", "/v1/projects/{project_id}/signed-history",
          self.record_signed_history)
        r("GET", "/v1/projects/{project_id}/signed-history",
          self.signed_history_snapshot)
        r("GET", "/v1/projects/{project_id}/signed-history/g3",
          self.signed_history_g3_evidence)
        # PR-45 (§32 / G4): the shadow observation — the incident clocks, the
        # offline receipt, the contact drill, the notification clocks in force,
        # language comprehension, tested fallbacks and the unresolved register.
        r("POST", "/v1/projects/{project_id}/shadow-observation",
          self.record_shadow_observation)
        r("GET", "/v1/projects/{project_id}/shadow-observation",
          self.shadow_observation_snapshot)
        r("GET", "/v1/projects/{project_id}/shadow-observation/g4",
          self.shadow_observation_g4_evidence)
        # PR-46 (§32 / G5): the next project — exact case counts by participation
        # mode, measured burden, price realised and the next project's policy.
        r("POST", "/v1/projects/{project_id}/next-project/terms",
          self.declare_next_project_terms)
        r("POST", "/v1/projects/{project_id}/burden", self.record_burden)
        r("GET", "/v1/projects/{project_id}/burden", self.list_burden)
        r("POST", "/v1/projects/{project_id}/next-project",
          self.record_next_project)
        r("GET", "/v1/projects/{project_id}/next-project",
          self.next_project_snapshot)
        r("GET", "/v1/projects/{project_id}/next-project/g5",
          self.next_project_g5_evidence)
        r("GET", "/v1/projects/{project_id}/structure-template",
          self.structure_template)
        r("POST", "/v1/projects/from-template", self.create_from_template)
        # PR-32 operations (PRD 11 / §24): the dependency view, the staffed
        # roster, tested fallbacks and the alarm that blocks new reliance.
        r("GET", "/v1/operations/checks", self.operations_checks)
        r("GET", "/v1/operations/status", self.operations_checks)
        r("GET", "/v1/operations/dependencies", self.operations_registry)
        r("GET", "/v1/operations/incidents", self.list_operations_incidents)
        r("GET", "/v1/operations/incidents/{incident_id}",
          self.get_operations_incident)
        r("POST", "/v1/operations/dependencies/{dependency_key}/interrupt",
          self.interrupt_dependency)
        r("POST", "/v1/operations/incidents/{incident_id}/close",
          self.close_operations_incident)
        r("GET", "/v1/operations/alerts", self.list_operations_alerts)
        r("POST", "/v1/operations/alerts/{alert_id}/acknowledge",
          self.acknowledge_operations_alert)
        r("GET", "/v1/operations/contacts", self.list_operations_contacts)
        r("POST", "/v1/operations/contacts", self.register_operations_contact)
        r("POST", "/v1/operations/contacts/{contact_id}/attest",
          self.attest_operations_contact)
        r("POST", "/v1/operations/contacts/{contact_id}/retire",
          self.retire_operations_contact)
        r("GET", "/v1/operations/fallbacks", self.list_operations_fallbacks)
        r("PUT", "/v1/operations/fallbacks/{dependency_key}",
          self.set_operations_fallback)
        r("POST", "/v1/operations/fallbacks/{dependency_key}/test",
          self.test_operations_fallback)
        # PR-24..PR-28 evidence access and disclosure (PRD 10 / 16 / 23).
        r("POST", "/v1/projects/{project_id}/exports", self.build_export)
        r("GET", "/v1/projects/{project_id}/exports", self.list_exports)
        # PRD 17 export contract: 202 job, entitlement rechecked at assembly
        # and again at download.
        r("POST", "/v1/projects/{project_id}/export-jobs",
          self.request_export_job)
        r("GET", "/v1/projects/{project_id}/export-jobs", self.list_export_jobs)
        r("GET", "/v1/export-jobs/{job_id}", self.get_export_job)
        r("POST", "/v1/export-jobs/{job_id}/assemble", self.assemble_export_job)
        r("GET", "/v1/export-jobs/{job_id}/download", self.download_export_job)
        r("GET", "/v1/exports/{package_id}", self.get_export)
        r("GET", "/v1/exports/{package_id}/bundle", self.export_bundle)
        r("POST", "/v1/exports/{package_id}/verify", self.verify_export)
        r("GET", "/v1/exports/{package_id}/verifications",
          self.list_export_verifications)
        r("POST", "/v1/exports/{package_id}/disclosure-reviews",
          self.request_disclosure)
        r("GET", "/v1/exports/{package_id}/disclosure-reviews",
          self.list_disclosure_reviews)
        r("POST", "/v1/disclosure-reviews/{review_id}/decision",
          self.decide_disclosure)
        r("GET", "/v1/disclosure-reviews/{review_id}",
          self.get_disclosure_review)
        r("GET", "/v1/disclosure-reviews/{review_id}/exemptions",
          self.list_disclosure_exemptions)
        r("GET", "/v1/disclosure-reviews/{review_id}/third-parties",
          self.list_disclosure_third_parties)
        r("POST", "/v1/disclosure-reviews/{review_id}/representations",
          self.record_third_party_representation)
        r("POST", "/v1/disclosure-reviews/{review_id}/third-party-waivers",
          self.waive_third_party_notice)
        r("POST", "/v1/disclosure-reviews/{review_id}/derivative",
          self.build_derivative)
        r("GET", "/v1/projects/{project_id}/field-classifications",
          self.list_field_classifications)
        r("POST", "/v1/projects/{project_id}/field-classifications",
          self.define_field_classification)
        r("POST", "/v1/projects/{project_id}/retention-schedules",
          self.define_retention_schedule)
        r("GET", "/v1/projects/{project_id}/retention-schedules",
          self.list_retention_schedules)
        r("GET", "/v1/batches/{batch_id}/retention-obligations",
          self.retention_obligations)
        r("POST", "/v1/projects/{project_id}/preservation-holds",
          self.place_preservation_hold)
        r("GET", "/v1/projects/{project_id}/preservation-holds",
          self.list_preservation_holds)
        r("POST", "/v1/preservation-holds/{hold_id}/release",
          self.release_preservation_hold)
        r("POST", "/v1/batches/{batch_id}/disposition-requests",
          self.request_disposition)
        r("GET", "/v1/batches/{batch_id}/disposition-requests",
          self.list_dispositions)
        r("GET", "/v1/batches/{batch_id}/retrieval", self.retrieve_records)
        r("GET", "/v1/projects/{project_id}/retention-classification",
          self.retention_classification)
        r("POST", "/v1/batches/{batch_id}/retention-reviews",
          self.raise_retention_review)
        r("GET", "/v1/batches/{batch_id}/retention-reviews",
          self.list_retention_reviews)
        r("POST", "/v1/retention-reviews/{review_id}/resolve",
          self.resolve_retention_review)
        r("POST", "/v1/dispositions/{disposition_id}/approve",
          self.approve_disposition)
        r("POST", "/v1/dispositions/{disposition_id}/execute",
          self.execute_disposition)
        r("GET", "/v1/dispositions/{disposition_id}/certificate",
          self.disposition_certificate)
        r("GET", "/v1/batches/{batch_id}/retention-conflicts",
          self.list_retention_conflicts)
        r("POST", "/v1/retention-conflicts/{conflict_id}/resolve",
          self.resolve_retention_conflict)
        r("POST", "/v1/batches/{batch_id}/restore", self.restore_batch)
        r("POST", "/v1/projects/{project_id}/exit-plan", self.define_exit_plan)
        r("GET", "/v1/projects/{project_id}/exit-plan", self.get_exit_plan)
        r("GET", "/v1/projects/{project_id}/retention-horizon",
          self.project_retention_horizon)
        r("POST", "/v1/projects/{project_id}/exit-deliveries",
          self.create_exit_delivery)
        r("GET", "/v1/projects/{project_id}/exit-deliveries",
          self.list_exit_deliveries)
        r("GET", "/v1/exit-deliveries/{delivery_id}", self.get_exit_delivery)
        r("POST", "/v1/exit-deliveries/{delivery_id}/accept",
          self.accept_exit_delivery)
        r("POST", "/v1/exit-deliveries/{delivery_id}/deactivate",
          self.deactivate_exit_account)
        r("POST", "/v1/exit-deliveries/{delivery_id}/verify",
          self.verify_exit_delivery)
        # PR-29 availability and usability (PRD 11): declared measurement
        # windows, observed samples, defects and the computed report.
        r("POST", "/v1/reliability/windows", self.open_reliability_window)
        r("GET", "/v1/reliability/windows", self.list_reliability_windows)
        r("GET", "/v1/reliability/windows/{window_id}",
          self.get_reliability_window)
        r("POST", "/v1/reliability/windows/{window_id}/samples",
          self.record_reliability_samples)
        r("POST", "/v1/reliability/windows/{window_id}/defects",
          self.record_reliability_defect)
        r("POST", "/v1/reliability/windows/{window_id}/accept-profile",
          self.accept_reliability_profile)
        r("POST", "/v1/reliability/windows/{window_id}/close",
          self.close_reliability_window)
        r("GET", "/v1/reliability/status", self.reliability_status)
        r("GET", "/v1/batches/{batch_id}/live", self.live_case_detail)
        # PR-30 recovery (PRD 11): independent receipts, isolated-copy
        # reconciliation, reliance reopening.
        r("POST", "/v1/recovery/receipts", self.issue_recovery_receipt)
        r("GET", "/v1/recovery/receipts", self.list_recovery_receipts)
        r("POST", "/v1/recovery/receipts/backfill",
          self.backfill_recovery_receipts)
        r("GET", "/v1/recovery/journal", self.recovery_journal)
        r("POST", "/v1/recovery/runs", self.open_recovery_run)
        r("GET", "/v1/recovery/runs", self.list_recovery_runs)
        r("GET", "/v1/recovery/runs/{run_id}", self.get_recovery_run)
        r("POST", "/v1/recovery/runs/{run_id}/reopen", self.reopen_recovery_run)
        r("GET", "/v1/recovery/status", self.recovery_status)
        r("GET", "/v1/recovery/snapshot", self.recovery_snapshot)
        # PR-25 verifier handover (PRD 16 / A08): pinned releases, fixtures,
        # the offline kit and retirement attestation.
        r("POST", "/v1/verifier-releases", self.register_verifier_release)
        r("GET", "/v1/verifier-releases", self.list_verifier_releases)
        r("GET", "/v1/verifier-releases/{release_id}", self.get_verifier_release)
        r("POST", "/v1/verifier-releases/{release_id}/retire",
          self.retire_verifier_release)
        r("POST", "/v1/archive-fixtures", self.register_archive_fixture)
        r("GET", "/v1/archive-fixtures", self.list_archive_fixtures)
        r("GET", "/v1/verifier-compatibility", self.verifier_compatibility)
        r("GET", "/v1/projects/{project_id}/verifier-coverage",
          self.verifier_coverage)
        r("POST", "/v1/verifier-kits", self.publish_verifier_kit)
        r("GET", "/v1/verifier-kits", self.list_verifier_kits)
        r("GET", "/v1/verifier-kits/{kit_id}", self.get_verifier_kit)
        r("GET", "/v1/verifier-kits/{kit_id}/bundle", self.verifier_kit_bundle)
        r("POST", "/v1/verifier-kits/{kit_id}/self-check",
          self.verifier_kit_self_check)

    # ------------------------------------------------------------ handlers --
    def health(self, actor, params, query, body):
        return 200, {"status": "ok", "release": RELEASE, "amendment": "pr-25",
                     "dev_mode": self.dev_mode, "time": now_iso()}

    def _require_dev(self):
        if not self.dev_mode:
            raise ApiError(403, "DEV_MODE_DISABLED",
                           "Developer session minting is disabled on this deployment.",
                           next_actions=["USE_IDENTITY_PROVIDER"])

    def dev_users(self, actor, params, query, body):
        self._require_dev()
        from .seed import DEMO_PEOPLE
        people = []
        for pid, email, name, org_id, role, mfa in DEMO_PEOPLE:
            people.append({"person_id": pid, "email": email, "display_name": name,
                           "organisation_id": org_id, "role": role, "mfa_enrolled": bool(mfa)})
        return 200, {"items": people,
                     "note": "Fictional demo identities. Dev mode only."}

    def dev_session(self, actor, params, query, body):
        self._require_dev()
        result = auth.create_session(
            self.store, person_id=body.get("person_id"),
            acting_org_id=body.get("acting_org_id"),
            mfa_verified=bool(body.get("mfa_verified", False)))
        return 201, result

    def create_org(self, actor, params, query, body):
        """Bootstrap registration.  Creates the organisation in
        pending_verification plus its first administrator membership when
        admin details are supplied; production enrolment replaces this
        with verified onboarding (PR-01).  No case data exists yet."""
        org = auth.create_organisation(
            self.store, legal_name=body.get("legal_name"),
            display_name=body.get("display_name") or body.get("legal_name"),
            org_type=body.get("org_type") or "other")
        admin = None
        if body.get("admin_email"):
            person_id = new_id("PER")
            email = str(body["admin_email"]).strip().lower()
            with self.store.tx() as conn:
                existing = self.store.q1("SELECT id FROM persons WHERE email=?", (email,))
                if existing:
                    person_id = existing["id"]
                else:
                    conn.execute(
                        "INSERT INTO persons(id,email,display_name,mfa_enrolled,created_at)"
                        " VALUES(?,?,?,1,?)",
                        (person_id, email, body.get("admin_display_name") or email, now_iso()))
                conn.execute(
                    "INSERT OR IGNORE INTO memberships(id,person_id,organisation_id,role,created_at)"
                    " VALUES(?,?,?,?,?)",
                    (new_id("MEM"), person_id, org["id"], "org_admin", now_iso()))
            admin = {"person_id": person_id, "email": email, "role": "org_admin"}
        return 201, {"organisation": org, "bootstrap_admin": admin}

    def get_org(self, actor, params, query, body):
        if params["org_id"] != actor.acting_org_id:
            raise concealed_not_found()
        return 200, auth.get_organisation(self.store, params["org_id"])

    def verify_org(self, actor, params, query, body):
        return 200, auth.verify_organisation(self.store, actor, params["org_id"])

    def create_invitation(self, actor, params, query, body):
        return 201, auth.create_invitation(
            self.store, actor, email=body.get("email"), role=body.get("role"),
            expires_hours=body.get("expires_hours", 72))

    def invitation_status(self, actor, params, query, body):
        return 200, auth.invitation_status(self.store, body.get("token") or "")

    def accept_invitation(self, actor, params, query, body):
        return 201, auth.accept_invitation(
            self.store, token=body.get("token"), email=body.get("email"),
            display_name=body.get("display_name"),
            mfa_verified=bool(body.get("mfa_verified", False)))

    def revoke_invitation(self, actor, params, query, body):
        return 200, auth.revoke_invitation(self.store, actor, params["invitation_id"])

    def revoke_membership(self, actor, params, query, body):
        return 200, auth.revoke_membership(
            self.store, actor, person_id=body.get("person_id"),
            organisation_id=body.get("organisation_id"))

    def issue_grant(self, actor, params, query, body):
        return 201, auth.issue_grant(
            self.store, actor, organisation_id=body.get("organisation_id"),
            person_id=body.get("person_id"), role=body.get("role"),
            actions=body.get("actions") or [], starts_at=body.get("starts_at"),
            expires_at=body.get("expires_at"),
            delegation_ref=body.get("delegation_ref"),
            project_id=body.get("project_id") or None)

    def get_grant(self, actor, params, query, body):
        grant = auth.get_grant(self.store, params["grant_id"])
        if not grant or grant["organisation_id"] != actor.acting_org_id:
            raise concealed_not_found()
        return 200, grant

    def revoke_grant(self, actor, params, query, body):
        return 200, auth.revoke_grant(self.store, actor, params["grant_id"])

    def me(self, actor, params, query, body):
        org = auth.get_organisation(self.store, actor.acting_org_id)
        return 200, {
            "person_id": actor.person_id, "display_name": actor.display_name,
            "email": actor.email, "acting_organisation": org,
            "roles": sorted(actor.roles), "mfa_verified": actor.mfa_verified,
            "sensitive_roles_require_mfa": sorted(actor.roles & auth.SENSITIVE_ROLES),
        }

    def create_project(self, actor, params, query, body):
        return 201, projects.create_project(
            self.store, actor, name=body.get("name"),
            programme=body.get("programme") or "",
            parties=body.get("parties") or {})

    def list_projects(self, actor, params, query, body):
        items = auth.visible_projects(self.store, actor)
        return 200, {"items": items, "visible_count": len(items)}

    def set_party(self, actor, params, query, body):
        return 200, projects.set_party(self.store, actor, params["project_id"],
                                       params["party_role"], body)

    def export_metadata(self, actor, params, query, body):
        """PR-1 export surface: scoped metadata only (full evidence export
        is iteration 7).  Out-of-scope projects are concealed 404, and no
        counts of invisible records are ever returned (A01)."""
        auth.check_action(self.store, actor, "export_metadata",
                          project_id=params["project_id"])
        project = projects.get_project(self.store, actor, params["project_id"])
        events = self.store.q("SELECT COUNT(*) AS n FROM audit_events WHERE project_id=?",
                              (params["project_id"],))
        return 200, {
            "project_id": project["id"], "name": project["name"],
            "parties": project["parties"], "readiness": project["readiness"],
            "audit_events_for_project": events[0]["n"],
            "scope_note": "Metadata only in PR-1; full evidence export arrives in iteration 7.",
        }

    def create_profile(self, actor, params, query, body):
        return 201, authority.create_profile(self.store, actor, **_profile_kwargs(body))

    def supersede_profile(self, actor, params, query, body):
        return 201, authority.supersede_profile(self.store, actor, params["profile_id"], **{
            k: body.get(k) for k in
            ("receiving_point", "route", "timezone_name", "instrument_ref",
             "effective_from", "effective_to", "official_channel",
             "suspension_scope", "assets", "jurisdiction")} |
            {"change_reason": body.get("change_reason")})

    def record_instrument(self, actor, params, query, body):
        return 201, authority.record_instrument(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "issuer_ref", "instrument_type", "source_ref",
             "holder_org_id", "parcel_ref", "phase", "point_ref", "stream_category",
             "building_ref", "process_ref",
             "validity_mode", "printed_valid_from", "printed_valid_to",
             "supersedes_id", "instrument_status", "jurisdiction",
             "transition_state", "transition_ref") if body.get(k) is not None})

    def list_instruments_route(self, actor, params, query, body):
        vid = query.get("profile_version_id")
        if not vid:
            raise validation("profile_version_id query parameter is required.")
        items = authority.list_instruments(self.store, actor, vid)
        return 200, {"items": items, "visible_count": len(items)}

    def get_instrument_route(self, actor, params, query, body):
        return 200, authority.get_instrument(self.store, actor,
                                             params["instrument_id"])

    def instrument_chain_route(self, actor, params, query, body):
        return 200, authority.instrument_chain(self.store, actor,
                                               params["instrument_id"])

    def cancel_instrument_route(self, actor, params, query, body):
        return 201, authority.cancel_instrument(
            self.store, actor, params["instrument_id"],
            basis_ref=body.get("basis_ref") or "",
            reason=body.get("reason") or "",
            effective_from=body.get("effective_from"))

    def record_scope_determination_route(self, actor, params, query, body):
        return 201, authority.record_scope_determination(
            self.store, actor, **{
                k: body.get(k) for k in
                ("profile_version_id", "instrument_id", "basis_ref", "decision",
                 "obligation", "jurisdiction", "holder_org_id", "parcel_ref",
                 "phase", "point_ref", "stream_category", "transition_ref")
                if body.get(k) is not None})

    def record_finding(self, actor, params, query, body):
        return 201, authority.record_finding(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "decision", "instrument_id", "phase", "point_ref",
             "stream_category", "basis_ref", "basis_kind", "obligation",
             "jurisdiction", "holder_org_id", "parcel_ref", "transition_ref")
            if body.get(k) is not None})

    def record_evidence_doc(self, actor, params, query, body):
        return 201, authority.record_evidence_doc(self.store, actor, **{
            k: body.get(k) for k in
            ("profile_version_id", "kind", "issuer_ref", "source_ref", "phase",
             "point_ref", "stream_category", "obligation", "event_ref",
             "event_class", "event_outcome", "valid_from", "valid_to")
            if body.get(k) is not None} |
            {"verified": bool(body.get("verified", False))})

    def verify_evidence_doc_route(self, actor, params, query, body):
        return 200, authority.verify_evidence_doc(
            self.store, actor, params["doc_id"], note=body.get("note") or "")

    def verify_inapplicability_route(self, actor, params, query, body):
        return 200, authority.verify_inapplicability(
            self.store, actor, params["finding_id"], note=body.get("note") or "")

    def run_assessment(self, actor, params, query, body):
        return 201, authority.evaluate(
            self.store, actor, profile_version_id=body.get("profile_version_id"),
            stream_category=body.get("stream_category") or "",
            jurisdiction=body.get("jurisdiction") or "",
            holder_org_id=body.get("holder_org_id"),
            parcel_ref=body.get("parcel_ref") or "",
            event_ref=body.get("event_ref") or "")

    def list_assessments(self, actor, params, query, body):
        vid = query.get("profile_version_id")
        if not vid:
            raise validation("profile_version_id query parameter is required.")
        items = authority.list_assessments(self.store, actor, vid)
        return 200, {"items": items, "visible_count": len(items)}

    def search(self, actor, params, query, body):
        """Membership filtering BEFORE counts and pagination (PRD 14):
        invisible records contribute neither rows nor counts (A01)."""
        q = (query.get("q") or "").lower()
        items = []
        for p in auth.visible_projects(self.store, actor):
            if q in p["name"].lower() or q in (p["programme"] or "").lower():
                items.append({"type": "project", "id": p["id"], "name": p["name"],
                              "programme": p["programme"]})
        for profile in self.store.q("SELECT * FROM authority_profiles"):
            proj_ids = {p["id"] for p in auth.visible_projects(self.store, actor)}
            if profile["project_id"] not in proj_ids:
                continue
            if q in profile["programme"].lower() or q in profile["facility_id"].lower():
                items.append({"type": "authority_profile", "id": profile["id"],
                              "name": profile["programme"], "facility_id": profile["facility_id"]})
        return 200, {"items": items, "visible_count": len(items)}

    # --------------------------------------------------- PR-3 policy/checks (PR-11/12) --
    def create_policy(self, actor, params, query, body):
        return 201, policies.create_policy_version(
            self.store, actor, policy_key=body.get("policy_key"),
            owner_org_id=body.get("owner_org_id"),
            jurisdiction=body.get("jurisdiction") or "",
            instrument_ref=body.get("instrument_ref") or "",
            event_class=body.get("event_class") or "",
            units_basis=body.get("units_basis") or "",
            time_basis=body.get("time_basis") or "Asia/Kolkata",
            effective_from=body.get("effective_from"),
            effective_to=body.get("effective_to"),
            delegation_ref=body.get("delegation_ref") or "",
            change_reason=body.get("change_reason") or "",
            rules=body.get("rules") or [])

    def list_policies(self, actor, params, query, body):
        items = policies.list_policies(
            self.store, actor, policy_key=query.get("policy_key") or None,
            status=query.get("status") or None)
        return 200, {"items": items, "visible_count": len(items)}

    def submit_policy(self, actor, params, query, body):
        return 200, policies.submit_for_approval(self.store, actor, params["policy_id"])

    def approve_policy(self, actor, params, query, body):
        return 200, policies.approve_policy(self.store, actor, params["policy_id"])

    def run_checks(self, actor, params, query, body):
        return 201, policies.run_checks(
            self.store, actor, revision_id=params["revision_id"],
            stage=body.get("stage") or "SUBMISSION",
            checklist=body.get("checklist") or "contractor",
            event_class=body.get("event_class"),
            route=body.get("route"),
            policy_key=body.get("policy_key"))
            # PR-07 (ADR 12): no client-supplied restricted-access flag;
            # run_checks derives it from the actor's grants server-side.

    def list_checks(self, actor, params, query, body):
        items = policies.list_runs(self.store, actor, params["revision_id"],
                                   stage=query.get("stage") or None)
        return 200, {"items": items, "visible_count": len(items)}

    def record_exception(self, actor, params, query, body):
        return 201, policies.record_exception(
            self.store, actor, revision_id=params["revision_id"],
            rule_code=body.get("rule_code"),
            reason=body.get("reason") or "",
            basis_ref=body.get("basis_ref") or "",
            expires_at=body.get("expires_at"))

    # --------------------------------------------------- PR-13 submission --
    def build_packet(self, actor, params, query, body):
        return 200, submissions.build_packet(
            self.store, actor, params["revision_id"],
            destination=body.get("destination") or "",
            declared_omissions=body.get("declared_omissions") or [],
            event_class=body.get("event_class"))

    def seal_revision(self, actor, params, query, body):
        out = submissions.seal_revision(
            self.store, actor, revision_id=params["revision_id"],
            destination=body.get("destination") or "",
            declared_omissions=body.get("declared_omissions") or [],
            event_class=body.get("event_class"))
        return (200 if out.get("duplicate") else 201), out

    def record_dispatch(self, actor, params, query, body):
        out = submissions.record_dispatch(
            self.store, actor, params["submission_id"],
            dispatch_ref=body.get("dispatch_ref"),
            destination=body.get("destination") or "",
            dispatched_at=body.get("dispatched_at"))
        return (200 if out.get("duplicate") else 201), out

    def record_reviewer_receipt(self, actor, params, query, body):
        return 200, submissions.record_reviewer_receipt(
            self.store, actor, params["submission_id"],
            receipt_ref=body.get("receipt_ref"),
            received_at=body.get("received_at"))

    def record_official_receipt(self, actor, params, query, body):
        return 200, submissions.record_official_receipt(
            self.store, actor, params["submission_id"],
            official_ref=body.get("official_ref"),
            received_at=body.get("received_at"))

    # --------------------------------------------------- PR-14 reviews --
    def assign_review(self, actor, params, query, body):
        out = reviews.assign_review(
            self.store, actor, revision_id=params["revision_id"],
            assignee_person_id=body.get("assignee_person_id"),
            assignee_org_id=body.get("assignee_org_id"),
            due_at=body.get("due_at"))
        return (200 if out.get("duplicate") else 201), out

    def add_question(self, actor, params, query, body):
        out = reviews.add_question(
            self.store, actor, review_id=params["review_id"],
            category=body.get("category") or "",
            message=body.get("message") or "",
            field_ref=body.get("field_ref") or "",
            clause_ref=body.get("clause_ref") or "",
            next_owner_person_id=body.get("next_owner_person_id"),
            next_owner_org_id=body.get("next_owner_org_id"))
        return (200 if out.get("duplicate") else 201), out

    def resolve_question(self, actor, params, query, body):
        return 200, reviews.resolve_question(
            self.store, actor, question_id=params["question_id"],
            resolution_text=body.get("resolution_text") or "",
            resolution_evidence_ref=body.get("resolution_evidence_ref") or "")

    # --------------------------------------------------- PR-15 signing --
    def signing_preview(self, actor, params, query, body):
        return 200, signing.signing_preview(
            self.store, actor, body.get("revision_id"),
            body.get("intent") or "SUBMITTER_ATTESTATION")

    def create_challenge(self, actor, params, query, body):
        return 201, signing.create_challenge(
            self.store, actor, revision_id=body.get("revision_id"),
            intent=body.get("intent") or "",
            role_ref=body.get("role_ref") or "",
            destination=body.get("destination") or "",
            declared_omissions=body.get("declared_omissions") or [],
            delegation_ref=body.get("delegation_ref") or "",
            ttl_minutes=body.get("ttl_minutes") or 10)

    def complete_signing(self, actor, params, query, body):
        return 201, signing.complete_signing(
            self.store, actor, challenge_id=body.get("challenge_id"),
            challenge_token=body.get("challenge_token"),
            provider_name=body.get("provider_name") or "",
            provider_proof_ref=body.get("provider_proof_ref") or "")

    def refuse_signing(self, actor, params, query, body):
        return 201, signing.refuse_signing(
            self.store, actor, challenge_id=params["challenge_id"],
            reason=body.get("reason") or "",
            challenge_token=body.get("challenge_token"))

    # --------------------------------------------------- PR-16 decisions --
    def record_decision(self, actor, params, query, body):
        out = signing.record_decision(
            self.store, actor, revision_id=body.get("revision_id"),
            submission_id=body.get("submission_id"),
            intent=body.get("intent") or "",
            issuer_org_id=body.get("issuer_org_id"),
            issuer_person_id=body.get("issuer_person_id"),
            issuer_ref=body.get("issuer_ref") or "",
            external_ref=body.get("external_ref") or "",
            point_ref=body.get("point_ref") or "",
            quantity_basis=body.get("quantity_basis") or "",
            effective_from=body.get("effective_from"),
            effective_to=body.get("effective_to"),
            conditions=body.get("conditions") or [],
            note=body.get("note") or "",
            supersedes_decision_id=body.get("supersedes_decision_id"))
        return (200 if out.get("duplicate") else 201), out

    def withdraw_decision_route(self, actor, params, query, body):
        return 201, signing.withdraw_decision(
            self.store, actor, params["decision_id"],
            withdrawal_ref=body.get("withdrawal_ref") or "",
            issuer_org_id=body.get("issuer_org_id"),
            issuer_person_id=body.get("issuer_person_id"),
            reason=body.get("reason") or "",
            effective_from=body.get("effective_from"))

    def verify_decision_withdrawal(self, actor, params, query, body):
        return 200, signing.verify_withdrawal(
            self.store, actor, params["withdrawal_id"],
            outcome=body.get("outcome") or "verified")

    def list_decision_withdrawals(self, actor, params, query, body):
        return 200, {"items": signing.list_withdrawals(
            self.store, actor, params["decision_id"])}

    def verify_decision(self, actor, params, query, body):
        return 200, signing.verify_decision(self.store, actor, params["decision_id"], conditions=body.get("conditions"))

    # --------------------------------------------------- PR-38 native evidence --
    def register_artefact(self, actor, params, query, body):
        return 201, native_evidence.register_signed_artefact(
            self.store, actor, artefact_kind=body.get("artefact_kind") or "",
            issuer_org_id=body.get("issuer_org_id"),
            issuer_ref=body.get("issuer_ref") or "",
            raw_digest=body.get("raw_digest"),
            raw_content=body.get("raw_content"),
            media_type=body.get("media_type") or "",
            provider_ref=body.get("provider_ref") or "",
            certificate_chain_digest=body.get("certificate_chain_digest") or "",
            device_facts=body.get("device_facts"),
            device_facts_source=body.get("device_facts_source") or "",
            issuer_identity_source=body.get("issuer_identity_source") or "",
            received_via=body.get("received_via") or "",
            order_ref=body.get("order_ref") or "",
            order_issued_at=body.get("order_issued_at"),
            evidence_file_id=body.get("evidence_file_id"),
            signature_id=body.get("signature_id"),
            batch_revision_id=body.get("batch_revision_id"),
            note=body.get("note") or "")

    def import_external_order(self, actor, params, query, body):
        return 201, native_evidence.import_external_order(
            self.store, actor, issuer_org_id=body.get("issuer_org_id"),
            order_ref=body.get("order_ref") or "",
            received_via=body.get("received_via") or "",
            raw_content=body.get("raw_content"),
            raw_digest=body.get("raw_digest"),
            issuer_ref=body.get("issuer_ref") or "",
            order_issued_at=body.get("order_issued_at"),
            media_type=body.get("media_type") or "application/pdf",
            device_facts=body.get("device_facts"),
            device_facts_source=body.get("device_facts_source") or "",
            issuer_identity_source=body.get("issuer_identity_source") or "",
            batch_revision_id=body.get("batch_revision_id"),
            note=body.get("note") or "")

    # ------------------------------------------------ PR-38 signing key rotation
    def list_signing_keys(self, actor, params, query, body):
        return 200, export_package.signing_key_history(
            self.store, actor, org_id=query.get("org_id") or None,
            purpose=query.get("purpose") or None)

    def rotate_signing_key(self, actor, params, query, body):
        return 201, export_package.rotate_signing_key(
            self.store, actor, org_id=body.get("org_id") or None,
            purpose=body.get("purpose") or export_package.PACKAGE_PURPOSE,
            basis_ref=body.get("basis_ref") or "",
            effective_from=body.get("effective_from"))

    def verify_artefact(self, actor, params, query, body):
        return 200, native_evidence.verify_signed_artefact(
            self.store, actor, params["artefact_id"])

    def section63_inventory(self, actor, params, query, body):
        return 200, native_evidence.section63_inventory(
            self.store, actor,
            batch_revision_id=query.get("batch_revision_id") or None)

    def audit_verify(self, actor, params, query, body):
        rows = self.store.q("SELECT COUNT(*) AS n FROM audit_events WHERE organisation_id=?",
                            (actor.acting_org_id,))
        return 200, {"chain_valid": self.store.verify_chain(),
                     "events_in_acting_organisation": rows[0]["n"]}

    # --------------------------------------------------- PR-2 cases (PR-05..08) --
    def create_batch(self, actor, params, query, body):
        return 201, cases.create_batch(
            self.store, actor, project_id=body.get("project_id"),
            opening_litres_raw=body.get("opening_litres_raw") or body.get("opening_litres"),
            opening_state=body.get("opening_state") or "unknown",
            event_purpose=body.get("event_purpose") or "",
            responsible_person_id=body.get("responsible_person_id"),
            source=body.get("source") or "",
            physical_boundary=body.get("physical_boundary") or "")

    def add_revision(self, actor, params, query, body):
        return 201, cases.add_revision(
            self.store, actor, batch_id=params["batch_id"],
            kind=body.get("kind") or "material",
            change_reason=body.get("change_reason") or "",
            # None (absent) inherits source/boundary from the predecessor.
            source=body.get("source"),
            physical_boundary=body.get("physical_boundary"))

    def set_assets(self, actor, params, query, body):
        return 200, cases.set_assets(
            self.store, actor, revision_id=params["revision_id"],
            facility_id=body.get("facility_id"),
            assets=body.get("assets") or [])

    def set_quantity(self, actor, params, query, body):
        return 200, cases.set_quantity(
            self.store, actor, revision_id=params["revision_id"],
            raw=body.get("raw") or body.get("requested_raw"),
            unit=body.get("unit"),
            precision=body.get("precision") or "",
            basis_of_estimate=body.get("basis_of_estimate") or "",
            state=body.get("state") or "measured",
            rate_unit=body.get("rate_unit"),
            rate_value=body.get("rate_value"),
            rate_basis=body.get("rate_basis") or "",
            interval_start=body.get("proposed_interval_start") or body.get("interval_start"),
            interval_end=body.get("proposed_interval_end") or body.get("interval_end"),
            time_zone=body.get("time_zone") or "Asia/Kolkata",
            measurement_source=body.get("measurement_source") or "")

    def add_declaration(self, actor, params, query, body):
        return 201, cases.add_declaration(
            self.store, actor, revision_id=params["revision_id"],
            additive_name=body.get("additive_name"),
            product_id=body.get("product_id") or "",
            supplier=body.get("supplier") or "",
            sds_version=body.get("sds_version") or "",
            reported_amount=body.get("reported_amount"),
            unit=body.get("unit") or "L", source=body.get("source") or "",
            completeness_assertion=body.get("completeness_assertion") or "",
            restricted_ref=body.get("restricted_ref"),
            status=body.get("status"))

    def declaration_completeness(self, actor, params, query, body):
        cases.get_revision(self.store, actor, params["revision_id"])  # access gate
        # PR-07 (ADR 12): restricted access is derived server-side from the
        # actor's grants - a client-supplied flag is never honoured.
        allowed = cases.actor_can_access_restricted(
            self.store, actor, params["revision_id"])
        return 200, cases.declaration_completeness(
            self.store, params["revision_id"],
            reviewer_can_access_restricted=allowed)

    def split_batch(self, actor, params, query, body):
        return 201, cases.split_batch(
            self.store, actor, parent_batch_id=params["batch_id"],
            child_batch_id=body.get("child_batch_id"),
            allocated_litres_raw=body.get("allocated_litres_raw")
            or body.get("allocated_litres"))

    # --------------------------------------------------- PR-09 custody --
    def create_sample(self, actor, params, query, body):
        return 201, custody.create_sample(
            self.store, actor, batch_revision_id=body.get("batch_revision_id"),
            parent_sample_id=body.get("parent_sample_id"),
            collection_actor=body.get("collection_actor") or "",
            location_ref=body.get("location_ref") or "",
            source_time=body.get("source_time"),
            custodian=body.get("custodian") or "",
            seal_ref=body.get("seal_ref"),
            storage_ref=body.get("storage_ref") or "",
            final_disposition=body.get("final_disposition") or "")

    def record_handoff(self, actor, params, query, body):
        return 201, custody.record_handoff(
            self.store, actor, sample_id=params["sample_id"],
            sender_assertion=body.get("sender_assertion") or "",
            sender_org=body.get("sender_org"),
            intended_recipient=body.get("intended_recipient") or "",
            recipient_org=body.get("recipient_org"))

    def accept_handoff(self, actor, params, query, body):
        return 200, custody.accept_handoff(
            self.store, actor, handoff_id=params["handoff_id"],
            acceptance_ref=body.get("acceptance_ref"),
            receipt_status=body.get("receipt_status") or "accepted",
            receipt_reason=body.get("receipt_reason") or "")

    def custody_completeness(self, actor, params, query, body):
        cases.get_revision(self.store, actor, params["revision_id"])  # access gate
        return 200, custody.custody_completeness(self.store, params["revision_id"])

    # --------------------------------------------------- PR-10/PR-37 evidence --
    def record_evidence_file(self, actor, params, query, body):
        out = evidence.record_evidence_file(
            self.store, actor, issuer=body.get("issuer"),
            report_id=body.get("report_id"),
            issue_time=body.get("issue_time"),
            amendment_link=body.get("amendment_link") or "",
            method=body.get("method") or "",
            result_text=body.get("result_text") or "",
            qualifier=body.get("qualifier") or "",
            unit=body.get("unit") or "",
            reporting_limit=body.get("reporting_limit") or "",
            analyst_or_org=body.get("analyst_or_org") or "",
            provenance=body.get("provenance") or "",
            raw_digest=body.get("raw_digest"),
            raw_content=body.get("raw_content"),
            media_type=body.get("media_type") or "",
            file_length=body.get("file_length"),
            batch_revision_id=body.get("batch_revision_id"),
            supersedes_id=body.get("supersedes_id"),
            immutable_version=body.get("immutable_version"),
            sampled_at=body.get("sampled_at"),
            tested_at=body.get("tested_at"))
        return (200 if out.get("duplicate") else 201), out

    def list_evidence_files(self, actor, params, query, body):
        items = evidence.list_evidence_files(
            self.store, actor, batch_revision_id=query.get("batch_revision_id") or None)
        return 200, {"items": items, "visible_count": len(items)}

    def set_scan_status(self, actor, params, query, body):
        return 200, evidence.set_scan_status(
            self.store, actor, params["evidence_id"], body.get("scan_status"))

    def diff_evidence(self, actor, params, query, body):
        return 200, evidence.diff_evidence_files(
            self.store, actor, params["evidence_id"],
            against_id=query.get("against_id") or None)

    def record_lab_certificate(self, actor, params, query, body):
        return 201, evidence.record_lab_certificate(
            self.store, actor, certificate_number=body.get("certificate_number"),
            scopes=body.get("scopes") or [],
            valid_from=body.get("valid_from"), valid_to=body.get("valid_to"),
            scope_attachment_digest=body.get("scope_attachment_digest") or "",
            source_checked=body.get("source_checked") or "",
            reviewer=body.get("reviewer") or "",
            discrepancy=body.get("discrepancy") or "",
            follow_up=body.get("follow_up") or "",
            laboratory_id=body.get("laboratory_id"),
            accreditation_ref=body.get("accreditation_ref") or "")

    def record_laboratory(self, actor, params, query, body):
        return 201, evidence.record_laboratory(
            self.store, actor, name=body.get("name"),
            accreditation_ref=body.get("accreditation_ref"),
            scopes=body.get("scopes") or [],
            recognised_from=body.get("recognised_from"),
            recognised_to=body.get("recognised_to"),
            organisation_id=body.get("organisation_id"))

    def list_laboratories(self, actor, params, query, body):
        return 200, {"items": evidence.list_laboratories(self.store, actor)}

    def withdraw_laboratory_recognition(self, actor, params, query, body):
        return 200, evidence.withdraw_laboratory_recognition(
            self.store, actor, params["laboratory_id"],
            basis_ref=body.get("basis_ref") or "")

    def record_official_reference(self, actor, params, query, body):
        return 201, evidence.record_official_reference(
            self.store, actor,
            requirement_kind=body.get("requirement_kind") or "statutory",
            reference=body.get("reference"),
            statutory_basis=body.get("statutory_basis") or "",
            issuer_ref=body.get("issuer_ref") or "",
            issued_at=body.get("issued_at"),
            exceptions_text=body.get("exceptions") or body.get("exceptions_text") or "",
            document_digest=body.get("document_digest") or "",
            evidence_id=body.get("evidence_id"),
            batch_id=body.get("batch_id"))

    def record_deficiency(self, actor, params, query, body):
        return 201, evidence.record_deficiency(
            self.store, actor, subject_type=body.get("subject_type") or "evidence",
            subject_id=body.get("subject_id"), code=body.get("code"),
            reason=body.get("reason") or "", detail=body.get("detail") or "",
            source_ref=body.get("source_ref") or "")

    def resolve_deficiency(self, actor, params, query, body):
        return 200, evidence.resolve_deficiency(
            self.store, actor, params["deficiency_id"],
            resolved_by_reference=body.get("resolved_by_reference") or "")

    def attest_evidence(self, actor, params, query, body):
        return 201, evidence.attest_evidence(
            self.store, actor, evidence_id=params["evidence_id"],
            certificate_id=body.get("certificate_id"),
            matrix_reported=body.get("matrix_reported") or "",
            parameter=body.get("parameter") or "",
            method=body.get("method") or "",
            sampled_at=body.get("sampled_at") or body.get("as_of"),
            require_recognition=bool(body.get("require_recognition")))

    def mandatory_test(self, actor, params, query, body):
        matrix = query.get("required_matrix") or ""
        if not matrix:
            raise validation("required_matrix query parameter is required.")
        return 200, evidence.mandatory_evidence_test(
            self.store, actor, params["evidence_id"], required_matrix=matrix,
            parameter=query.get("parameter") or "",
            method=query.get("method") or "",
            requirement_kind=query.get("requirement_kind") or "laboratory_scope",
            sampled_at=query.get("sampled_at") or None,
            minimum_level=query.get("minimum_level") or None)

    # --------------------------------------------------- PR-36 transport --
    def create_consignment(self, actor, params, query, body):
        return 201, transport.create_consignment(
            self.store, actor, batch_id=body.get("batch_id"),
            dispatch_ref=body.get("dispatch_ref"),
            carrier=body.get("carrier") or "",
            vehicle_ref=body.get("vehicle_ref") or "",
            receiving_ref=body.get("receiving_ref") or "",
            declared_litres_raw=body.get("declared_litres_raw")
            or body.get("declared_litres"),
            movement_basis=body.get("movement_basis") or "",
            dispatched_at=body.get("dispatched_at"),
            trip_state=body.get("trip_state") or "dispatched",
            destination_ref=body.get("destination_ref") or "",
            challan_ref=body.get("challan_ref") or "",
            custodian_person_id=body.get("custodian_person_id"),
            custodian_org_id=body.get("custodian_org_id"))

    def dispatch_trip(self, actor, params, query, body):
        return 200, transport.dispatch_trip(
            self.store, actor, params["consignment_id"],
            dispatch_ref=body.get("dispatch_ref"),
            challan_ref=body.get("challan_ref"),
            vehicle_ref=body.get("vehicle_ref"),
            custodian_person_id=body.get("custodian_person_id"),
            custodian_org_id=body.get("custodian_org_id"),
            dispatched_at=body.get("dispatched_at"),
            declared_litres_raw=body.get("declared_litres_raw")
            or body.get("declared_litres"))

    def record_destination_proof(self, actor, params, query, body):
        return 201, transport.record_destination_proof(
            self.store, actor, params["consignment_id"],
            reference=body.get("reference") or body.get("proof_ref"),
            proof_type=body.get("proof_type") or "RECEIVER_RECORD",
            receipt_ref=body.get("receipt_ref") or "",
            issuer_ref=body.get("issuer_ref") or "",
            proven_litres_raw=body.get("proven_litres_raw"),
            observed_at=body.get("observed_at"))

    def record_rejection_disposition(self, actor, params, query, body):
        return 201, transport.record_rejection_disposition(
            self.store, actor, params["consignment_id"],
            receipt_ref=body.get("receipt_ref"),
            disposition=body.get("disposition"),
            reference=body.get("reference"),
            custody_holder_ref=body.get("custody_holder_ref") or "")

    def record_receipt(self, actor, params, query, body):
        out = transport.record_receipt(
            self.store, actor, consignment_id=params["consignment_id"],
            receipt_ref=body.get("receipt_ref"),
            accepted_litres_raw=body.get("accepted_litres_raw"),
            returned_litres_raw=body.get("returned_litres_raw"),
            rejected_litres_raw=body.get("rejected_litres_raw"),
            accepted_litres=body.get("accepted_litres"),
            returned_litres=body.get("returned_litres"),
            rejected_litres=body.get("rejected_litres"),
            source=body.get("source") or "",
            observed_at=body.get("observed_at"),
            exceptions_text=body.get("exceptions") or body.get("exceptions_text") or "",
            received_by_org=body.get("received_by_org"),
            received_by_person=body.get("received_by_person"),
            rejected_custody=body.get("rejected_custody") or "")
        return (200 if out.get("duplicate") else 201), out

    def record_waste_document(self, actor, params, query, body):
        return 201, transport.record_waste_document(
            self.store, actor, consignment_id=params["consignment_id"],
            doc_type=body.get("doc_type") or "",
            reference=body.get("reference") or "",
            regime=body.get("regime") or "",
            determination_ref=body.get("determination_ref") or "",
            issued_by=body.get("issued_by") or "",
            counted_litres_raw=body.get("counted_litres_raw"))


def _profile_kwargs(body):
    keys = ("project_id", "programme", "facility_id", "parcel_ref", "phase",
            "building_ref", "process_ref",
            "receiving_point", "route", "timezone_name", "instrument_ref",
            "effective_from", "effective_to", "official_channel",
            "suspension_scope", "assets", "change_reason", "jurisdiction")
    out = {k: body.get(k) for k in keys if body.get(k) is not None}
    return out


def make_handler(store: Store, dev_mode: bool):
    router = Router(store, dev_mode)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "BatchPassport/1.0"

        def log_message(self, fmt, *args):  # keep logs free of tokens/bodies
            pass

        def _send(self, status, payload_bytes, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload_bytes)))
            self.send_header("X-Correlation-Id", self._corr)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload_bytes)

        def _handle(self, method):
            self._corr = correlation_id()
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10_000_000:  # PR-1 JSON surface cap; evidence uploads arrive in iteration 5
                err = ApiError(413, "PAYLOAD_TOO_LARGE", "Request body exceeds the size limit.",
                               next_actions=["REDUCE_REQUEST"])
                self._send(413, json.dumps(err.body(self._corr)).encode("utf-8"))
                return
            body = self.rfile.read(length) if length else b""
            path = urllib.parse.urlparse(self.path).path
            # The UI is the only non-API surface; it exposes no data itself,
            # all data flows through authenticated /v1 calls.  The pages are
            # rendered by app.ui so their accessible structure is checked by
            # the same code the tests and /v1/accessibility/audit read.
            if method == "GET" and path in ("/", "/index.html"):
                self._send(200, ui.render_index().encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            if method == "GET" and path in ("/app", "/app/"):
                self._send(200, ui.render_index().encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            if method == "GET" and path == "/app/operations":
                self._send(200, ui.render_operations_page().encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            if method == "GET" and path == "/app/audit":
                self._send(200, accessibility.report_page().encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            if method == "GET" and path in ui.PAGES:
                self._send(200, ui.PAGES[path]().encode("utf-8"),
                           "text/html; charset=utf-8")
                return
            try:
                status, payload = router.dispatch(method, self.path, self.headers, body)
                self._send(status, json.dumps(payload).encode("utf-8"))
            except ApiError as e:
                self._send(e.status, json.dumps(e.body(self._corr)).encode("utf-8"))
            except BrokenPipeError:
                pass
            except Exception as e:  # never leak internals/trace data (PRD 17)
                err = ApiError(500, "INTERNAL_ERROR", "The request could not be completed.",
                               next_actions=["RETRY_OR_CONTACT_SUPPORT"])
                self._send(500, json.dumps(err.body(self._corr)).encode("utf-8"))

        def do_GET(self): self._handle("GET")
        def do_POST(self): self._handle("POST")
        def do_PUT(self): self._handle("PUT")
        def do_DELETE(self): self._handle("DELETE")

    return Handler


def serve(port: int, db_path: str, dev_mode: bool):
    store = Store(db_path)
    if os.environ.get("BATCH_PASSPORT_SEED_DEMO", "1") != "0":
        from .seed import seed_demo
        seed_demo(store)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(store, dev_mode))
    print(f"Batch Passport PR-23 listening on 0.0.0.0:{port} dev_mode={dev_mode}", flush=True)
    server.serve_forever()
