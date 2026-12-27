"""PR-21 closeout integrity (ADR 26): tolerance validated, revision bound
to the batch, retained override needs its source, documented changes are
single-channel with a stored basis, consignment classification by prefix,
exception close requires blockers and a resolved acceptor, retained
latest is insertion-latest. Pins: negative tolerance refused,
cross-check mismatch blocks (legacy B-047 identity covers the rest)."""
from app import actuals, closeout, transport
from app.errors import ApiError
from tests.test_iteration6_status_holds import StatusFixture

GHOST_PERSON = "PER-GHOST-DEMO"


class TestPr21Closeout(StatusFixture):
    def _close(self, **kw):
        kw.setdefault("tolerance_litres_raw", "100 L")
        kw.setdefault("tolerance_basis_ref", "Demo tolerance basis (fictional)")
        return closeout.create_closeout(self.store, self.officer,
                                        self.batch["id"], **kw)

    def _retained(self, qty="12 kL", source="RET-21"):
        return self.execution(bucket="RETAINED_OBSERVED", qty=qty, source=source)

    # -------------------------------------------------------------- tolerance
    def test_malformed_tolerance_percent_refused_not_crash(self):
        self._retained()
        for bad in ("5%", True):
            with self.assertRaises(ApiError) as ctx:
                self._close(tolerance_litres_raw=None, tolerance_percent=bad)
            self.assertEqual(ctx.exception.status, 422)

    def test_numeric_percent_tolerance_accepted(self):
        self._retained()
        run = self._close(tolerance_litres_raw=None, tolerance_percent="2.5")
        self.assertEqual(run["tolerance_litres"], "300")
        self.assertEqual(run["outcome"], "COMPLETE")

    def test_negative_tolerance_refused(self):
        self._retained()
        with self.assertRaises(ApiError) as ctx:
            self._close(tolerance_litres_raw="-100 L")
        self.assertEqual(ctx.exception.status, 422)

    # --------------------------------------------------------------- revision
    def test_revision_must_belong_to_batch(self):
        self._retained()
        with self.assertRaises(ApiError) as ctx:
            self._close(revision_id="REV-GHOST-DEMO")
        self.assertEqual(ctx.exception.status, 404)
        other = self.store.q1(
            "SELECT id FROM batch_revisions WHERE batch_id<>? LIMIT 1",
            (self.batch["id"],))
        if other:
            with self.assertRaises(ApiError) as ctx:
                self._close(revision_id=other["id"])
            self.assertEqual(ctx.exception.status, 404)

    # --------------------------------------------------------------- retained
    def test_retained_override_requires_source_ref(self):
        with self.assertRaises(ApiError) as ctx:
            self._close(retained_observed_litres_raw="12 kL")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        run = self._close(retained_observed_litres_raw="12 kL",
                          retained_source_ref="Tank dip 21 (fictional)")
        self.assertEqual(run["outcome"], "COMPLETE")
        self.assertEqual(run["buckets"]["retained_source_ref"],
                         "Tank dip 21 (fictional)")

    def test_retained_latest_is_insertion_latest(self):
        self._retained(qty="12 kL", source="RET-A21")
        self._retained(qty="11 kL", source="RET-B21")
        run = self._close()
        self.assertEqual(run["retained_litres"], "11000")
        self.assertEqual(run["buckets"]["retained_source_ref"], "RET-B21")

    # ------------------------------------------------------- documented change
    def test_documented_change_dual_channel_refused(self):
        self.execution(bucket="DOCUMENTED_CHANGE", qty="500 L", source="DOC-21")
        self._retained(qty="11.5 kL")
        with self.assertRaises(ApiError) as ctx:
            self._close(documented_change_litres_raw="500 L",
                        documented_change_basis_ref="Adj note (fictional)")
        self.assertEqual(ctx.exception.code, "DOCUMENTED_CHANGE_AMBIGUOUS")

    def test_documented_change_input_requires_and_stores_basis(self):
        self._retained(qty="11.5 kL")
        with self.assertRaises(ApiError) as ctx:
            self._close(documented_change_litres_raw="500 L")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        run = self._close(documented_change_litres_raw="500 L",
                          documented_change_basis_ref="Adjustment note ADJ-21 (fictional)")
        self.assertEqual(run["documented_changes_litres"], "500")
        self.assertEqual(run["documented_change_basis_ref"],
                         "Adjustment note ADJ-21 (fictional)")
        self.assertEqual(run["outcome"], "COMPLETE")

    # ---------------------------------------------------------- classification
    def test_offsite_consignment_mentioning_network_stays_offsite(self):
        transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref="D-88 (fictional)", declared_litres_raw="7 kL",
            movement_basis="Off-site via NETWORK partner yard (fictional)")
        self._retained(qty="5 kL")
        run = self._close()
        self.assertEqual(run["network_litres"], "0")
        codes = [b["code"] for b in run["blockers"]]
        self.assertIn("OFFSITE_DESTINATION_EVIDENCE_MISSING", codes)
        self.assertIn("IN_TRANSIT_UNRESOLVED", codes)

    def test_network_crosscheck_mismatch_blocks(self):
        cons = transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref="D-NET-21 (fictional)", declared_litres_raw="4.5 kL",
            movement_basis="Industrial network P-2 (fictional)")
        transport.record_receipt(self.store, self.officer,
                                 consignment_id=cons["id"],
                                 receipt_ref="RCPT-NET-21",
                                 accepted_litres_raw="4.5 kL")
        self.execution(bucket="NETWORK_MOVEMENT", qty="4 kL",
                       source="D-NET-21 (fictional)")
        self._retained(qty="8 kL")
        run = self._close()
        self.assertIn("NETWORK_CROSSCHECK_MISMATCH",
                      [b["code"] for b in run["blockers"]])
        self.assertEqual(run["network_litres"], "4500")

    # ------------------------------------------------------------- exception
    def test_exception_close_on_clean_balance_refused(self):
        self._retained()
        with self.assertRaises(ApiError) as ctx:
            self._close(exception_close=True,
                        exception_procedure_ref="Approved procedure (fictional)",
                        exception_reason="Precaution (fictional)")
        self.assertEqual(ctx.exception.code, "EXCEPTION_CLOSE_UNNECESSARY")

    def test_ghost_exception_acceptor_refused(self):
        self._retained(qty="1 kL")
        with self.assertRaises(ApiError) as ctx:
            self._close(exception_close=True,
                        exception_procedure_ref="Approved procedure (fictional)",
                        exception_reason="Insufficient evidence (fictional)",
                        exception_accepted_by_person=GHOST_PERSON)
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
