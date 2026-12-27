import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.invoice_fetch import claim_export as claim_export_module
from scripts.invoice_fetch import review_status
from scripts.invoice_fetch.claim_export import (
    export_claim_package,
    inspect_extra_material,
)
from scripts.invoice_fetch.db import InvoiceDB


class ExportMaterialPreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication

            cls.qt_app = QApplication.instance() or QApplication([])
        except (ImportError, RuntimeError) as exc:
            raise unittest.SkipTest(f"PySide6 is not available: {exc}")

    def _create_claim(self, root: Path, rows: list[dict]) -> tuple[Path, Path, int]:
        project_root = root / "project"
        runtime_dir = project_root / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        db_path = runtime_dir / "invoices.db"

        with InvoiceDB(db_path) as db:
            claim_id = db.create_claim_group("Synthetic Material Preflight")
            for index, row in enumerate(rows, start=1):
                attachment_path = row.get("attachment_path", f"attachments/invoice-{index}.xml")
                extra_paths = row.get("extra_paths", [])
                payload = {
                    "invoice_number": row.get("invoice_number", f"SYN-{index}"),
                    "total_amount": row.get("total_amount", "100.00"),
                    "seller_name": row.get("seller_name", "Synthetic Seller"),
                    "invoice_date": row.get("invoice_date", "2026-08-05"),
                    "category": "交通",
                    "review_status": row.get("review_status", review_status.APPROVED),
                    "attachment_path": attachment_path,
                    "has_extra": row.get("has_extra", False),
                    "extra_type": row.get("extra_type", ""),
                    "missing_extra": row.get("missing_extra", False),
                    "extra_paths": json.dumps(extra_paths, ensure_ascii=False),
                }
                invoice_id = db.insert_invoice(payload)
                db.add_invoice_to_claim(claim_id, invoice_id)

        for index, row in enumerate(rows, start=1):
            attachment_path = row.get("attachment_path", f"attachments/invoice-{index}.xml")
            files_to_create = list(row.get("files", []))
            if row.get("create_attachment", True) and attachment_path:
                files_to_create.insert(0, attachment_path)
            for relative_path in files_to_create:
                if not relative_path:
                    continue
                path = runtime_dir / relative_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"synthetic evidence")

        return project_root, runtime_dir, claim_id

    def _assert_no_partial_package(self, export_root: Path) -> None:
        if export_root.exists():
            self.assertEqual(list(export_root.iterdir()), [])

    def test_missing_extra_is_reported_by_shared_integrity_judgement(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            project_root, runtime_dir, _ = self._create_claim(
                root,
                [{"missing_extra": True}],
            )
            result = inspect_extra_material(
                {"missing_extra": True, "extra_paths": [], "has_extra": False, "extra_type": ""},
                runtime_dir,
            )
            self.assertTrue(result["missing_extra"])
            self.assertFalse(result["unavailable_extra"])
            self.assertEqual(project_root.name, "project")

    def test_gui_preflight_blocks_missing_extra_and_shows_specific_row(self):
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{"missing_extra": True}],
            )
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window._deferred_init()
                    self.qt_app.processEvents()
                    stats = window._claim_export_preflight_stats(claim_id)
                    self.assertEqual(stats["missing_extra"], 1)
                    self.assertEqual(stats["unavailable_extra"], 0)
                    self.assertEqual(stats["missing_attachment"], 0)
                    self.assertIn("缺补充材料：1 张", window._format_claim_export_preflight_text(stats))

                    window._refresh_export_page()
                    window.export_group_list.setCurrentRow(0)
                    window._sync_export_claim_selection()
                    self.assertFalse(window.btn_run_export_page.isEnabled())
                    self.assertEqual(window.export_check_missing_extra.lbl_value.text(), "1 张")
                    self.assertIn("缺补充材料 1 张", window.lbl_export_action_hint.text())
                finally:
                    if getattr(window, "db", None) is not None:
                        window.db.close()
                    window.close()
                    window.deleteLater()
                    self.qt_app.processEvents()

    def test_gui_preflight_blocks_configured_but_unavailable_original(self):
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "invoice_number": "MISSING-ORIGINAL",
                    "attachment_path": "attachments/missing-original.xml",
                    "create_attachment": False,
                }],
            )
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window._deferred_init()
                    self.qt_app.processEvents()
                    stats = window._claim_export_preflight_stats(claim_id)
                    self.assertEqual(stats["missing_attachment"], 1)
                    self.assertIn("缺原件：1 张", window._format_claim_export_preflight_text(stats))

                    window._refresh_export_page()
                    window.export_group_list.setCurrentRow(0)
                    window._sync_export_claim_selection()
                    self.assertFalse(window.btn_run_export_page.isEnabled())
                    self.assertEqual(window.export_check_missing_attach.lbl_value.text(), "1 张")
                    self.assertIn("缺原件 1 张", window.lbl_export_action_hint.text())

                    window.combo_claims.clear()
                    window.combo_claims.addItem("Synthetic Material Preflight", claim_id)
                    window.combo_claims.setCurrentIndex(0)
                    approved_button = Mock()
                    include_button = Mock()
                    cancel_button = Mock()
                    with patch("scripts.invoice_fetch.gui.app.QMessageBox") as message_box, patch(
                        "scripts.invoice_fetch.gui.app.ClaimExportWorker"
                    ) as worker_cls:
                        message_box.return_value.addButton.side_effect = [
                            approved_button,
                            include_button,
                            cancel_button,
                        ]
                        message_box.return_value.clickedButton.return_value = approved_button
                        window._export_claim_package()
                        worker_cls.assert_not_called()
                        message_box.warning.assert_called_once()
                        self.assertIn("缺原件 1 张", message_box.warning.call_args.args[2])
                finally:
                    if getattr(window, "db", None) is not None:
                        window.db.close()
                    window.close()
                    window.deleteLater()
                    self.qt_app.processEvents()

    def test_gui_preflight_rejects_non_finite_amount_before_worker_start(self):
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "invoice_number": "BAD-AMOUNT",
                    "total_amount": "NaN",
                    "invoice_date": datetime.now().strftime("%Y-%m-%d"),
                }],
            )
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window._deferred_init()
                    self.qt_app.processEvents()
                    stats = window._claim_export_preflight_stats(claim_id)
                    self.assertEqual(stats["missing_amount"], 0)
                    self.assertEqual(stats["invalid_amount"], 1)
                    self.assertIn(
                        "金额无效：1 张",
                        window._format_claim_export_preflight_text(stats),
                    )

                    window._refresh_export_page()
                    window.export_group_list.setCurrentRow(0)
                    window._sync_export_claim_selection()
                    self.assertFalse(window.btn_run_export_page.isEnabled())
                    self.assertEqual(
                        window.export_check_invalid_amount.lbl_value.text(),
                        "1 张",
                    )
                    self.assertIn("金额无效 1 张", window.lbl_export_action_hint.text())
                    current_item = window.export_group_list.currentItem()
                    self.assertIsNotNone(current_item)
                    row_widget = window.export_group_list.itemWidget(current_item)
                    self.assertIsNotNone(row_widget)
                    from PySide6.QtWidgets import QLabel
                    row_text = "\n".join(
                        label.text() for label in row_widget.findChildren(QLabel)
                    )
                    self.assertIn("待补齐", row_text)
                    self.assertIn("金额待修复", row_text)
                    self.assertNotIn("¥NaN", row_text)
                    metrics = window._collect_overview_metrics()
                    self.assertEqual(metrics["export_ready"], 0)
                    self.assertTrue(metrics["month_total"].is_finite())

                    window.combo_claims.clear()
                    window.combo_claims.addItem("Synthetic Material Preflight", claim_id)
                    window.combo_claims.setCurrentIndex(0)
                    approved_button = Mock()
                    include_button = Mock()
                    cancel_button = Mock()
                    with patch("scripts.invoice_fetch.gui.app.QMessageBox") as message_box, patch(
                        "scripts.invoice_fetch.gui.app.ClaimExportWorker"
                    ) as worker_cls:
                        message_box.return_value.addButton.side_effect = [
                            approved_button,
                            include_button,
                            cancel_button,
                        ]
                        message_box.return_value.clickedButton.return_value = approved_button
                        window._export_claim_package()
                        worker_cls.assert_not_called()
                        message_box.warning.assert_called_once()
                        self.assertIn("金额无效 1 张", message_box.warning.call_args.args[2])
                finally:
                    if getattr(window, "db", None) is not None:
                        window.db.close()
                    window.close()
                    window.deleteLater()
                    self.qt_app.processEvents()

    def test_gui_export_action_rechecks_material_before_export(self):
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{"missing_extra": True}],
            )
            export_root = project_root / "exports"
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window._deferred_init()
                    window.combo_claims.clear()
                    window.combo_claims.addItem("Synthetic Material Preflight", claim_id)
                    window.combo_claims.setCurrentIndex(0)

                    approved_button = Mock()
                    include_button = Mock()
                    cancel_button = Mock()
                    with patch("scripts.invoice_fetch.gui.app.QMessageBox") as message_box:
                        message_box.return_value.addButton.side_effect = [
                            approved_button,
                            include_button,
                            cancel_button,
                        ]
                        message_box.return_value.clickedButton.return_value = approved_button
                        window._export_claim_package()

                        message_box.warning.assert_called_once()
                        warning_args = message_box.warning.call_args.args
                        self.assertEqual(warning_args[1], "导出已阻断")
                        self.assertIn("缺补充材料 1 张", warning_args[2])
                    self.assertFalse(export_root.exists())
                    self.assertEqual(window.db.list_export_runs(claim_id), [])
                finally:
                    if getattr(window, "db", None) is not None:
                        window.db.close()
                    window.close()
                    window.deleteLater()
                    self.qt_app.processEvents()

    def test_gui_mixed_status_keeps_approved_only_entry_and_blocks_pending_scope(self):
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [
                    {
                        "invoice_number": "APPROVED-COMPLETE",
                        "review_status": review_status.APPROVED,
                        "missing_extra": False,
                    },
                    {
                        "invoice_number": "PENDING-MISSING",
                        "review_status": review_status.TO_REVIEW,
                        "missing_extra": True,
                    },
                ],
            )
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window._deferred_init()
                    self.qt_app.processEvents()
                    window._refresh_export_page()
                    window.export_group_list.setCurrentRow(0)
                    window._sync_export_claim_selection()

                    self.assertTrue(window.btn_run_export_page.isEnabled())
                    self.assertEqual(window.export_check_missing_extra.lbl_value.text(), "无")
                    window.export_scope.setCurrentIndex(1)
                    self.assertEqual(window.export_check_missing_extra.lbl_value.text(), "1 张")
                    self.assertFalse(window.btn_run_export_page.isEnabled())
                    window.export_scope.setCurrentIndex(0)
                    self.assertTrue(window.btn_run_export_page.isEnabled())
                    self.assertIn("已通过发票可导出", window.lbl_export_action_hint.text())

                    window.combo_claims.clear()
                    window.combo_claims.addItem("Synthetic Material Preflight", claim_id)
                    window.combo_claims.setCurrentIndex(0)

                    approved_button = Mock()
                    include_button = Mock()
                    cancel_button = Mock()
                    with patch("scripts.invoice_fetch.gui.app.QMessageBox") as message_box, patch(
                        "scripts.invoice_fetch.gui.app.ClaimExportWorker",
                    ) as worker_cls:
                        message_box.return_value.addButton.side_effect = [
                            approved_button,
                            include_button,
                            cancel_button,
                        ]
                        message_box.return_value.clickedButton.return_value = approved_button
                        window._export_claim_package()

                        worker_cls.assert_called_once()
                        self.assertFalse(worker_cls.call_args.kwargs["include_to_review"])
                        worker_cls.return_value.start.assert_called_once()
                        message_box.warning.assert_not_called()
                        window._claim_export_thread_finished()

                    approved_button = Mock()
                    include_button = Mock()
                    cancel_button = Mock()
                    with patch("scripts.invoice_fetch.gui.app.QMessageBox") as message_box, patch(
                        "scripts.invoice_fetch.gui.app.ClaimExportWorker",
                    ) as worker_cls:
                        message_box.return_value.addButton.side_effect = [
                            approved_button,
                            include_button,
                            cancel_button,
                        ]
                        message_box.return_value.clickedButton.return_value = include_button
                        window._export_claim_package()

                        worker_cls.assert_not_called()
                        message_box.warning.assert_called_once()
                        warning_args = message_box.warning.call_args.args
                        self.assertEqual(warning_args[1], "导出已阻断")
                        self.assertIn("缺补充材料 1 张", warning_args[2])
                finally:
                    if getattr(window, "db", None) is not None:
                        window.db.close()
                    window.close()
                    window.deleteLater()
                    self.qt_app.processEvents()

    def test_direct_export_rejects_missing_extra_before_side_effects(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{"missing_extra": True}],
            )
            export_root = project_root / "exports"
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                with self.assertRaisesRegex(ValueError, "缺补充材料 1 张") as ctx:
                    export_claim_package(
                        db,
                        claim_id,
                        project_root,
                        runtime_dir,
                        export_root=export_root,
                    )
                self.assertNotIn(str(runtime_dir), str(ctx.exception))
                self.assertFalse(export_root.exists())
                self.assertEqual(db.list_export_runs(claim_id), [])

    def test_ordinary_invoice_with_empty_extra_paths_exports(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{"missing_extra": False, "has_extra": False, "extra_type": "", "extra_paths": []}],
            )
            export_root = project_root / "exports"
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                export_dir = export_claim_package(
                    db,
                    claim_id,
                    project_root,
                    runtime_dir,
                    export_root=export_root,
                )
                manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["item_count"], 1)
                self.assertEqual(manifest["items"][0]["extra_paths"], [])
                self.assertEqual(len(db.list_export_runs(claim_id)), 1)

    def test_valid_extra_path_exports_and_is_in_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "missing_extra": False,
                    "has_extra": True,
                    "extra_type": "水单",
                    "extra_paths": [
                        "attachments/evidence.pdf",
                        "attachments/evidence-2.pdf",
                    ],
                    "files": [
                        "attachments/evidence.pdf",
                        "attachments/evidence-2.pdf",
                    ],
                }],
            )
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                export_dir = export_claim_package(
                    db,
                    claim_id,
                    project_root,
                    runtime_dir,
                    export_root=project_root / "exports",
                )
                manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
                item = manifest["items"][0]
                self.assertEqual(len(item["copied_extra_paths"]), 2)
                self.assertTrue(
                    all((export_dir / copied_path).is_file() for copied_path in item["copied_extra_paths"])
                )
                self.assertEqual(len(db.list_export_runs(claim_id)), 1)

    def test_declared_missing_extra_path_blocks_export_without_run(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "missing_extra": False,
                    "has_extra": True,
                    "extra_type": "水单",
                    "extra_paths": ["attachments/not-found.pdf"],
                }],
            )
            export_root = project_root / "exports"
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                with self.assertRaisesRegex(ValueError, "补充材料不可用 1 张"):
                    export_claim_package(
                        db,
                        claim_id,
                        project_root,
                        runtime_dir,
                        export_root=export_root,
                    )
                self.assertFalse(export_root.exists())
                self.assertEqual(db.list_export_runs(claim_id), [])

    def test_extra_file_disappearing_after_preflight_cleans_partial_package(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "missing_extra": False,
                    "has_extra": True,
                    "extra_type": "水单",
                    "extra_paths": ["attachments/evidence.pdf"],
                    "files": ["attachments/evidence.pdf"],
                }],
            )
            evidence_path = runtime_dir / "attachments/evidence.pdf"
            export_root = project_root / "exports"
            original_summary = claim_export_module.summarize_extra_material_issues

            def inspect_then_remove(invoices, inspected_runtime_dir):
                result = original_summary(invoices, inspected_runtime_dir)
                evidence_path.unlink()
                return result

            with InvoiceDB(runtime_dir / "invoices.db") as db:
                with patch.object(
                    claim_export_module,
                    "summarize_extra_material_issues",
                    side_effect=inspect_then_remove,
                ), patch.object(
                    claim_export_module,
                    "export_excel",
                ) as export_excel_mock, patch.object(
                    claim_export_module.json,
                    "dump",
                ) as manifest_dump_mock:
                    with self.assertRaisesRegex(ValueError, "补充材料复制失败或已不可用") as ctx:
                        export_claim_package(
                            db,
                            claim_id,
                            project_root,
                            runtime_dir,
                            export_root=export_root,
                        )
                export_excel_mock.assert_not_called()
                manifest_dump_mock.assert_not_called()
                self.assertNotIn(str(runtime_dir), str(ctx.exception))
                self.assertEqual(db.list_export_runs(claim_id), [])
                self._assert_no_partial_package(export_root)

    def test_extra_copy_oserror_is_sanitized_and_preserves_historical_exports(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "missing_extra": False,
                    "has_extra": True,
                    "extra_type": "水单",
                    "extra_paths": ["attachments/evidence.pdf"],
                    "files": ["attachments/evidence.pdf"],
                }],
            )
            evidence_path = runtime_dir / "attachments/evidence.pdf"
            export_root = project_root / "exports"
            historical_dir = export_root / "historical-success"
            historical_dir.mkdir(parents=True)
            historical_marker = historical_dir / "manifest.json"
            historical_marker.write_text("synthetic history", encoding="utf-8")
            original_copy2 = claim_export_module.shutil.copy2

            def copy_with_evidence_failure(src, dst, *args, **kwargs):
                if Path(src) == evidence_path:
                    raise OSError(f"copy failed: {evidence_path}")
                return original_copy2(src, dst, *args, **kwargs)

            with InvoiceDB(runtime_dir / "invoices.db") as db:
                with patch.object(
                    claim_export_module.shutil,
                    "copy2",
                    side_effect=copy_with_evidence_failure,
                ), patch.object(
                    claim_export_module,
                    "export_excel",
                ) as export_excel_mock, patch.object(
                    claim_export_module.json,
                    "dump",
                ) as manifest_dump_mock:
                    with self.assertRaisesRegex(ValueError, "补充材料复制失败或已不可用") as ctx:
                        export_claim_package(
                            db,
                            claim_id,
                            project_root,
                            runtime_dir,
                            export_root=export_root,
                        )
                export_excel_mock.assert_not_called()
                manifest_dump_mock.assert_not_called()
                self.assertNotIn(str(runtime_dir), str(ctx.exception))
                self.assertEqual(db.list_export_runs(claim_id), [])
                self.assertTrue(historical_marker.is_file())
                self.assertEqual(list(export_root.iterdir()), [historical_dir])

    def test_excel_quality_and_manifest_failures_clean_current_export_only(self):
        failure_cases = (
            ("excel", "export_excel"),
            ("quality", "_generate_quality_report"),
            ("manifest", "json.dump"),
        )
        for label, target in failure_cases:
            with self.subTest(stage=label), tempfile.TemporaryDirectory() as td:
                project_root, runtime_dir, claim_id = self._create_claim(
                    Path(td),
                    [{"missing_extra": False, "has_extra": False, "extra_paths": []}],
                )
                export_root = project_root / "exports"
                with InvoiceDB(runtime_dir / "invoices.db") as db:
                    if target == "json.dump":
                        failure_patch = patch.object(
                            claim_export_module.json,
                            "dump",
                            side_effect=OSError("synthetic manifest failure"),
                        )
                    else:
                        failure_patch = patch.object(
                            claim_export_module,
                            target,
                            side_effect=OSError(f"synthetic {label} failure"),
                        )
                    with failure_patch, self.assertRaises(OSError):
                        export_claim_package(
                            db,
                            claim_id,
                            project_root,
                            runtime_dir,
                            export_root=export_root,
                        )
                    self.assertEqual(db.list_export_runs(claim_id), [])
                    self._assert_no_partial_package(export_root)

    def test_mixed_claim_is_blocked_when_one_invoice_lacks_extra(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [
                    {"invoice_number": "VALID-1"},
                    {"invoice_number": "VALID-2"},
                    {"invoice_number": "MISSING-1", "missing_extra": True},
                ],
            )
            export_root = project_root / "exports"
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                with self.assertRaisesRegex(ValueError, "缺补充材料 1 张"):
                    export_claim_package(
                        db,
                        claim_id,
                        project_root,
                        runtime_dir,
                        export_root=export_root,
                    )
                self.assertFalse(export_root.exists())
                self.assertEqual(db.list_export_runs(claim_id), [])

    def test_include_to_review_material_check_preserves_status_range(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [
                    {"invoice_number": "APPROVED"},
                    {
                        "invoice_number": "PENDING-MISSING",
                        "review_status": review_status.TO_REVIEW,
                        "missing_extra": True,
                    },
                ],
            )
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                approved_only_dir = export_claim_package(
                    db,
                    claim_id,
                    project_root,
                    runtime_dir,
                    include_to_review=False,
                    export_root=project_root / "approved-only",
                )
                approved_manifest = json.loads(
                    (approved_only_dir / "manifest.json").read_text(encoding="utf-8")
                )
                self.assertEqual(approved_manifest["item_count"], 1)

                with self.assertRaisesRegex(ValueError, "缺补充材料 1 张"):
                    export_claim_package(
                        db,
                        claim_id,
                        project_root,
                        runtime_dir,
                        include_to_review=True,
                        export_root=project_root / "include-pending",
                    )
                self.assertEqual(len(db.list_export_runs(claim_id)), 1)



    def test_zero_byte_extra_is_unavailable_and_blocks_export(self):
        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, claim_id = self._create_claim(
                Path(td),
                [{
                    "invoice_number": "EMPTY-EVIDENCE",
                    "has_extra": True,
                    "extra_type": "行程单",
                    "extra_paths": ["attachments/empty-trip.pdf"],
                }],
            )
            empty_path = runtime_dir / "attachments" / "empty-trip.pdf"
            empty_path.write_bytes(b"")

            with InvoiceDB(runtime_dir / "invoices.db") as db:
                invoice = db.get_claim_invoices(claim_id)[0]
                inspection = inspect_extra_material(invoice, runtime_dir)
                self.assertTrue(inspection["unavailable_extra"])

                export_root = project_root / "exports"
                with self.assertRaises(ValueError):
                    export_claim_package(
                        db,
                        claim_id,
                        project_root,
                        runtime_dir,
                        reimbursement_config={},
                        export_root=export_root,
                    )
                self._assert_no_partial_package(export_root)
                self.assertEqual(db.list_export_runs(claim_id), [])


    def test_claim_export_rejects_non_finite_amount_before_package_creation(self):
        for bad_amount in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(amount=bad_amount), tempfile.TemporaryDirectory() as td:
                project_root, runtime_dir, claim_id = self._create_claim(
                    Path(td),
                    [{
                        "invoice_number": "BAD-AMOUNT",
                        "total_amount": bad_amount,
                    }],
                )
                export_root = project_root / "exports"
                with InvoiceDB(runtime_dir / "invoices.db") as db:
                    with self.assertRaises(ValueError):
                        export_claim_package(
                            db,
                            claim_id,
                            project_root,
                            runtime_dir,
                            reimbursement_config={},
                            export_root=export_root,
                        )
                    self.assertEqual(db.list_export_runs(claim_id), [])
                self.assertFalse(export_root.exists())

    def test_pending_export_preflight_clears_previous_group_surface(self):
        from PySide6.QtCore import Qt
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            project_root, runtime_dir, first_claim = self._create_claim(
                Path(td), [{"invoice_number": "FIRST-GROUP"}],
            )
            with InvoiceDB(runtime_dir / "invoices.db") as db:
                second_claim = db.create_claim_group("Second Group")
                invoice_id = db.insert_invoice({
                    "invoice_number": "SECOND-GROUP", "total_amount": "50.00",
                    "seller_name": "Synthetic Seller", "invoice_date": "2026-08-05",
                    "attachment_path": "attachments/second.xml",
                    "review_status": review_status.APPROVED,
                })
                db.add_invoice_to_claim(second_claim, invoice_id)
            with patch.object(app_module, "PROJECT_ROOT", project_root), patch.object(
                app_module, "RUNTIME_DIR", runtime_dir
            ):
                window = InvoiceReviewApp(runtime_dir / "invoices.db", splash=None)
                try:
                    window.show()
                    self.qt_app.processEvents()
                    window._switch_main_page("export")
                    self.qt_app.processEvents()
                    for row in range(window.export_group_list.count()):
                        item = window.export_group_list.item(row)
                        if item.data(Qt.UserRole) == second_claim:
                            window.export_group_list.setCurrentRow(row)
                            break
                    self.qt_app.processEvents()
                    self.assertTrue(window.export_invoice_list.count() >= 1)
                    self.assertIn("SECOND-GROUP", window.export_invoice_list.item(0).text())

                    # Large-group material inspection resumes asynchronously;
                    # until it returns, no first-group rows may remain active.
                    with patch.object(window, "_page_materials", return_value=None):
                        window._sync_export_claim_selection()
                    self.assertEqual(window.export_invoice_list.count(), 0)
                    self.assertIn("正在检查", window.lbl_export_invoice_meta.text())
                    self.assertIn("检查中", window.export_check_approved.lbl_value.text())
                    self.assertIn("检查中", window.export_check_pending.lbl_value.text())
                    self.assertEqual(window.export_group_list.currentItem().data(Qt.UserRole), second_claim)
                finally:
                    window.close()
                    self.qt_app.processEvents()

if __name__ == "__main__":
    unittest.main()
