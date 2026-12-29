"""PR-49 HTTP surface: layer 3, the reviewed aggregate advisory inbox.

Layer 3 is served under ``/v1/advisory-inbox`` and ``/v1/advisories``.  Every write
needs the layer to be enabled, and every read answers with what the record says —
including the three flags that make an advisory information rather than permission:
``can_remove_holds``, ``can_satisfy_passport_check`` and ``affects_current_status``.
"""
from __future__ import annotations

from . import advisory_inbox
from .auth import Actor
from .db import Store


class AdvisoryInboxHandlers:
    def __init__(self, store: Store):
        self.store = store

    # -- the layer ---------------------------------------------------------
    def inbox_layers(self, actor: Actor, params, query, body):
        return 200, advisory_inbox.inbox_state(self.store, actor)

    def promote_inbox(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.promote_inbox(
            self.store, actor, site_ref=body.get("site_ref"),
            operational_owner_person=body.get("operational_owner_person"),
            backups=body.get("backups"), duplicate_policy=body.get("duplicate_policy"),
            duty_hours=body.get("duty_hours"),
            direct_fallback=body.get("direct_fallback"),
            comparison_window_days=body.get("comparison_window_days"),
            max_review_burden_minutes=body.get("max_review_burden_minutes"),
            reviewer_person=body.get("reviewer_person"),
            withdrawal_procedure=body.get("withdrawal_procedure"),
            withdrawal_within_hours=body.get("withdrawal_within_hours"),
            state=body.get("state") or "SHADOW")

    def disable_inbox(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, advisory_inbox.disable_inbox(self.store, actor,
                                                 reason=body.get("reason"))

    # -- R3-01: sources ----------------------------------------------------
    def register_advisory_source(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.register_source(
            self.store, actor, source_org=body.get("source_org"),
            source_name=body.get("source_name"),
            issuer_person=body.get("issuer_person"),
            site_ref=body.get("site_ref"),
            advisory_classes=body.get("advisory_classes"),
            agreement_ref=body.get("agreement_ref"),
            approved_reference=body.get("approved_reference"))

    def list_advisory_sources(self, actor: Actor, params, query, body):
        return 200, {"sources": advisory_inbox.sources(
            self.store, actor, site_ref=(query or {}).get("site"))}

    def revoke_advisory_source(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, advisory_inbox.revoke_source(
            self.store, actor, source_id=params["source_id"],
            reason=body.get("reason"))

    # -- R3-01: notices ----------------------------------------------------
    def ingest_advisory(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.ingest_notice(
            self.store, actor, source_id=body.get("source_id"),
            advisory_ref=body.get("advisory_ref"), version=body.get("version"),
            advisory_class=body.get("advisory_class"),
            site_scope=body.get("site_scope"),
            issued_at=body.get("issued_at"), available_at=body.get("available_at"),
            received_at=body.get("received_at"),
            review_status=body.get("review_status"),
            issuer_person=body.get("issuer_person"),
            limitations=body.get("limitations"), summary=body.get("summary"),
            approved_reference=body.get("approved_reference"),
            correction_of_id=body.get("correction_of_id"))

    def list_advisories(self, actor: Actor, params, query, body):
        query = query or {}
        return 200, {"advisories": advisory_inbox.notices(
            self.store, actor, site_ref=query.get("site"),
            status=query.get("status"))}

    def get_advisory(self, actor: Actor, params, query, body):
        return 200, advisory_inbox.notice_view(self.store, params["notice_id"])

    def withdraw_advisory(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, advisory_inbox.withdraw_notice(
            self.store, actor, notice_id=params["notice_id"],
            reason=body.get("reason"))

    def advisory_delivery(self, actor: Actor, params, query, body):
        notice_id = params["notice_id"]
        view = advisory_inbox.notice_view(self.store, notice_id)
        active = advisory_inbox.active_version(
            self.store, view["source"]["source_id"], view["advisory_ref"])
        return 200, {"notice_id": notice_id,
                     "active_count": active["active_count"],
                     "statuses": active["statuses"],
                     "routes": advisory_inbox.routes(self.store, actor,
                                                     notice_id=notice_id)}

    # -- R3-02: routes and links ------------------------------------------
    def route_advisory(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.route_notice(
            self.store, actor, notice_id=params["notice_id"],
            duty_contact_id=body.get("duty_contact_id"))

    def deliver_route(self, actor: Actor, params, query, body):
        return 200, advisory_inbox.deliver_route(self.store, actor,
                                                 route_id=params["route_id"])

    def acknowledge_route(self, actor: Actor, params, query, body):
        return 200, advisory_inbox.acknowledge_route(self.store, actor,
                                                     route_id=params["route_id"])

    def resolve_route(self, actor: Actor, params, query, body):
        body = body or {}
        return 200, advisory_inbox.resolve_route(
            self.store, actor, route_id=params["route_id"],
            resolution=body.get("resolution"))

    def repeat_alert(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.repeat_alert(
            self.store, actor, route_id=params["route_id"],
            reason=body.get("reason", ""))

    def link_advisory(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.link_advisory(
            self.store, actor, notice_id=params["notice_id"],
            batch_id=body.get("batch_id"), basis=body.get("basis"),
            contractor_visible=bool(body.get("contractor_visible")),
            sharing_ref=body.get("sharing_ref"))

    def related_cases(self, actor: Actor, params, query, body):
        window = (query or {}).get("window_hours") or 48
        try:
            window = int(window)
        except (TypeError, ValueError):
            window = 48
        return 200, advisory_inbox.related_cases(
            self.store, actor, notice_id=params["notice_id"], window_hours=window)

    # -- R3-03: the comparison and the feed --------------------------------
    def record_episode(self, actor: Actor, params, query, body):
        body = body or {}
        return 201, advisory_inbox.record_episode(
            self.store, actor, staffed_period=body.get("staffed_period"),
            existing_channel_at=body.get("existing_channel_at"),
            new_channel_at=body.get("new_channel_at"),
            notice_id=body.get("notice_id"), batch_id=body.get("batch_id"),
            review_state=body.get("review_state") or "COMPLETED",
            action_required=body.get("action_required"),
            acknowledged_at=body.get("acknowledged_at"),
            first_response_at=body.get("first_response_at"),
            review_minutes=body.get("review_minutes") or 0,
            duplicate_minutes=body.get("duplicate_minutes") or 0,
            correction_minutes=body.get("correction_minutes") or 0,
            on_call_minutes=body.get("on_call_minutes") or 0,
            reassignment_minutes=body.get("reassignment_minutes") or 0)

    def inbox_report(self, actor: Actor, params, query, body):
        return 200, advisory_inbox.evaluate_inbox(
            self.store, actor, site_ref=(query or {}).get("site"))

    def feed_state(self, actor: Actor, params, query, body):
        query = query or {}
        age = query.get("max_age_hours") or 24
        try:
            age = int(age)
        except (TypeError, ValueError):
            age = 24
        return 200, advisory_inbox.feed_state(
            self.store, site_ref=query.get("site"),
            at=query.get("at"), max_age_hours=age)
