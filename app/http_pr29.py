"""PR-29 availability HTTP handlers (PRD 11).

The measured surface is deliberately narrow: an operator declares a window,
records observed samples and defects, closes it, and reads the computed
report.  Latency is observed wherever the load is generated; this process
records what was observed and refuses samples it cannot check (a read without
its sequence watermarks, an operation excluded from the targets).
"""
from __future__ import annotations

from . import reliability


class Pr29Handlers:
    # ------------------------------------------------------------ windows --
    def open_reliability_window(self, actor, params, query, body):
        return 201, reliability.open_window(
            self.store, actor,
            project_id=body.get("project_id") or None,
            purpose=body.get("purpose") or "MIXED_TEST",
            target_concurrency=body.get("target_concurrency", 50),
            target_case_revisions=body.get("target_case_revisions", 100000),
            write_ratio=body.get("write_ratio", 0.10),
            file_workers=body.get("file_workers") or 0,
            planned_minutes=body.get("planned_minutes", 30),
            min_samples=body.get("min_samples"),
            sample_cap=body.get("sample_cap"),
            corpus_ref=body.get("corpus_ref") or "")

    def list_reliability_windows(self, actor, params, query, body):
        return 200, {"items": reliability.list_windows(
            self.store, actor, project_id=query.get("project_id") or None)}

    def get_reliability_window(self, actor, params, query, body):
        return 200, reliability.get_window(self.store, actor,
                                           params["window_id"])

    def accept_reliability_profile(self, actor, params, query, body):
        return 201, reliability.accept_profile(
            self.store, actor, params["window_id"],
            basis=body.get("basis") or "",
            confirmed_with=body.get("confirmed_with") or "")

    def close_reliability_window(self, actor, params, query, body):
        return 200, reliability.close_window(
            self.store, actor, params["window_id"],
            actual_minutes=body.get("actual_minutes"))

    # ------------------------------------------------------------ samples --
    def record_reliability_samples(self, actor, params, query, body):
        return 201, reliability.record_samples(
            self.store, actor, params["window_id"], body.get("samples"))

    def record_reliability_defect(self, actor, params, query, body):
        return 201, reliability.record_defect(
            self.store, actor, params["window_id"],
            severity=body.get("severity"),
            summary=body.get("summary") or "",
            reference=body.get("reference") or "")

    # ------------------------------------------------------------- status --
    def reliability_status(self, actor, params, query, body):
        return 200, reliability.status(self.store, actor,
                                       project_id=query.get("project_id")
                                       or None)

    def live_case_detail(self, actor, params, query, body):
        return 200, reliability.read_case_detail(self.store, actor,
                                                 params["batch_id"])
