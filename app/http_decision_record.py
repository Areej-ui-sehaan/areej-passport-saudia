"""PR-41 HTTP surface: the decision record, the standing basis and the gates.

``GET /v1/cases/{batch_id}/decision-record`` is the minimum production decision
record — one row per required decision, with the gaps named — and
``GET /v1/cases/{batch_id}/decision-summary`` is the summary that may be shown
outside, withheld unless every mandatory row is on record.

The release gates are two calls per gate, not one: ``POST …/gates/{gate}/evidence``
records what the accountable reviewer signed, and ``GET /v1/releases/{ref}``
reports whether the release may go out and which acceptances must be run again.
"""
from __future__ import annotations

from . import decision_record as record, discovery
from .auth import Actor
from .db import Store


class DecisionRecordHandlers:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------- the record ---
    def case_decision_record(self, actor: Actor, params, query, body):
        return 200, record.minimum_record(self.store, actor, params["batch_id"],
                                          at=query.get("at") or None)

    def case_decision_summary(self, actor: Actor, params, query, body):
        return 200, record.external_summary(self.store, actor, params["batch_id"],
                                            at=query.get("at") or None)

    def record_decision_row(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, record.record_row(
            self.store, actor, batch_id=params["batch_id"],
            obligation=body.get("obligation") or "",
            legal_entity_org_id=body.get("legal_entity_org_id") or "",
            acting_role=body.get("acting_role") or "",
            decision_type=body.get("decision_type") or "",
            source_kind=body.get("source_kind") or "",
            source_id=body.get("source_id") or "",
            clause_ref=body.get("clause_ref") or "",
            reporting_basis=body.get("reporting_basis") or "",
            effective_from=body.get("effective_from") or "",
            effective_to=body.get("effective_to") or None,
            receiver_evidence_mode=body.get("receiver_evidence_mode") or "",
            parcel_ref=body.get("parcel_ref") or "",
            point_ref=body.get("point_ref") or "",
            phase=body.get("phase") or "",
            stream_category=body.get("stream_category") or "",
            conditions=body.get("conditions") or [],
            next_reviewer_role=body.get("next_reviewer_role") or None,
            revision_id=body.get("revision_id") or None,
            standing_determination_id=body.get("standing_determination_id") or None,
            at=body.get("at") or None)

    # ------------------------------------------------- the standing basis ---
    def declare_standing_determination(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, record.declare_standing_determination(
            self.store, actor, project_id=body.get("project_id") or "",
            obligation=body.get("obligation") or "",
            issuer_org_id=body.get("issuer_org_id") or "",
            reference=body.get("reference") or "",
            clause_ref=body.get("clause_ref") or "",
            decision_type=body.get("decision_type") or "",
            valid_from=body.get("valid_from") or "",
            valid_to=body.get("valid_to") or None,
            jurisdiction=body.get("jurisdiction") or "",
            holder_org_id=body.get("holder_org_id") or "",
            parcel_ref=body.get("parcel_ref") or "",
            point_ref=body.get("point_ref") or "",
            phase=body.get("phase") or "",
            stream_category=body.get("stream_category") or "",
            receiver_evidence_mode=body.get("receiver_evidence_mode") or "")

    def list_standing_determinations(self, actor: Actor, params, query, body):
        return 200, {"items": record.standing_determinations(
            self.store, actor, params["project_id"])}

    # ------------------------------------------------------------ gates ---
    def gate_definitions(self, actor: Actor, params, query, body):
        return 200, {"gates": record.gate_definitions(),
                     "order": list(record.GATE_ORDER),
                     "rerun": record.rerun_matrix()}

    def record_gate_evidence(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, record.record_gate_evidence(
            self.store, actor, release_ref=params["release_ref"],
            gate=params["gate"], items=body.get("items") or [],
            evidence_ref=body.get("evidence_ref") or "",
            # PR-42: a gate whose items are facts cites the record behind them.
            evidence_items=body.get("evidence_items"),
            signer_role=body.get("signer_role") or None,
            case_batch_id=body.get("case_batch_id") or None,
            project_id=body.get("project_id") or (query or {}).get("project_id")
            or None)

    def release_state(self, actor: Actor, params, query, body):
        return 200, record.release_state(self.store, actor, params["release_ref"])

    def record_release_trigger(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, record.record_release_trigger(
            self.store, actor, release_ref=params["release_ref"],
            trigger=body.get("trigger") or "", reason=body.get("reason") or "")

    def rerun_matrix(self, actor: Actor, params, query, body):
        return 200, record.rerun_matrix()

    # --------------------------------------------------- G1 discovery ---
    def record_discovery(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, discovery.record_discovery(
            self.store, actor, project_id=params["project_id"],
            phase=body.get("phase") or "",
            holding_entity_org_id=body.get("holding_entity_org_id") or "",
            basis_kind=body.get("basis_kind") or "",
            instrument_ids=body.get("instrument_ids") or [],
            exemption_ref=body.get("exemption_ref") or "",
            exemption_basis=body.get("exemption_basis") or "",
            receiver_mode=body.get("receiver_mode") or "",
            reporting_route=body.get("reporting_route") or "",
            reporting_route_channel_id=body.get("reporting_route_channel_id") or "",
            effective_from=body.get("effective_from") or None)

    def discovery_snapshot(self, actor: Actor, params, query, body):
        return 200, discovery.discovery_snapshot(self.store, actor,
                                                 params["project_id"])

    def discovery_g1_evidence(self, actor: Actor, params, query, body):
        return 200, discovery.g1_evidence(self.store, actor, params["project_id"])

    # -------------------------------------------------- structure reuse ---
    def structure_template(self, actor: Actor, params, query, body):
        return 200, record.structure_template(self.store, actor,
                                              params["project_id"])

    def create_from_template(self, actor: Actor, params, query, body):
        body = body or {}
        template = body.get("template")
        if not template:
            template = record.structure_template(self.store, actor,
                                                 body.get("source_project_id") or "")
        return 201, record.create_from_template(
            self.store, actor, template=template, name=body.get("name") or "",
            programme=body.get("programme") or "")
