"""Regression coverage for scans that outrun the lazily built Imports page.

The Imports page is built lazily after startup.  A mailbox sync can be started
or completed from review/dashboard controls while that page is still a
placeholder, so scan presentation must be owned by the window and recover from
the recorded scan state instead of resetting the recent card to idle defaults.
"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from scripts.invoice_fetch.gui import startup_lifecycle
from scripts.invoice_fetch.gui.app import InvoiceReviewApp
from scripts.invoice_fetch.gui.workers import EmailScanWorker


class ScanBeforeImportsBuildRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._config_dir.cleanup)
        config_root = patch(
            "scripts.invoice_fetch.config.PROJECT_ROOT",
            Path(self._config_dir.name),
        )
        config_root.start()
        self.addCleanup(config_root.stop)

    @staticmethod
    def _account():
        return {
            "enabled": True,
            "name": "合成报销邮箱",
            "address": "synthetic@example.invalid",
            "mailbox_key": "synthetic",
            "provider": "qq",
            "imap": {"server": "imap.example.invalid", "port": 993, "ssl": True},
            "search": {"folder": "INBOX", "months_back": 3},
        }

    def _config(self):
        return {"email_accounts": [self._account()]}

    def _pump(self, count=10):
        for _ in range(count):
            self.app.processEvents()

    def _close_window(self, window):
        try:
            window._end_data_operation("邮箱扫描")
        except Exception:
            pass
        db = getattr(window, "db", None)
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _make_deferred_window(self, td):
        return startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
            Path(td) / "scan-before-imports.db",
            splash=None,
        )

    def test_completed_scan_before_first_imports_build_restores_terminal_presentation(self):
        with tempfile.TemporaryDirectory() as td:
            window = self._make_deferred_window(td)
            try:
                self.assertIn("imports", window._startup_lazy_placeholders)
                self.assertTrue(
                    getattr(window, "_hci_scan_status_presentation_installed", False)
                )
                self.assertTrue(
                    getattr(window, "_hci_scan_finish_closure_installed", False)
                )

                class FinishedWorker:
                    _trigger_btn = None
                    summary_logs = []

                window.scan_worker = FinishedWorker()
                window._scan_started_at = time.monotonic() - 125.4
                window._scan_email_finished(
                    {
                        "cancelled": False,
                        "scanned": 120,
                        "classified_invoice": 7,
                    }
                )
                self._pump(10)

                # The scan finished while the Imports page was still deferred.
                self.assertIn("imports", window._startup_lazy_placeholders)
                self.assertEqual(window._hci_scan_presentation_state, "complete")
                terminal_text = window._hci_scan_terminal_text
                self.assertTrue(terminal_text.startswith("同步完成\n"))
                self.assertIn("检查邮件 120 封", terminal_text)
                self.assertIn("识别发票候选 7", terminal_text)
                self.assertIn("失败 0 项", terminal_text)
                self.assertIn("2分05秒", terminal_text)

                window._switch_main_page("imports")
                self._pump(14)

                self.assertNotIn("imports", window._startup_lazy_placeholders)
                self.assertEqual(
                    window.import_mail_recent_card.lbl_title.text(),
                    "同步完成",
                )
                self.assertIn(
                    "同步结果按行展示",
                    window.import_mail_recent_card.lbl_hint.text(),
                )
                status = window.lbl_import_scan_status.text()
                self.assertEqual(status, terminal_text)
                self.assertNotIn("未开始", status)
                self.assertNotIn("正在同步", status)
                recent_labels = [
                    label.text()
                    for label in window.import_recent_timeline.findChildren(QLabel)
                ]
                self.assertIn("邮箱扫描", recent_labels)
                self.assertIn("检查邮件/文件", recent_labels)
                self.assertIn("120", recent_labels)
                self.assertIn("识别发票候选", recent_labels)
                self.assertIn("7", recent_labels)

                # Subsequent page refreshes must keep the same terminal state.
                window._refresh_imports_page()
                self._pump(14)
                self.assertEqual(
                    window.import_mail_recent_card.lbl_title.text(),
                    "同步完成",
                )
                self.assertEqual(window.lbl_import_scan_status.text(), terminal_text)
            finally:
                self._close_window(window)

    def test_active_scan_before_first_imports_build_keeps_latest_stage(self):
        with tempfile.TemporaryDirectory() as td, patch(
            "scripts.invoice_fetch.config.load_config_safe",
            return_value=self._config(),
        ), patch(
            "scripts.invoice_fetch.credentials.has_auth_code",
            return_value=True,
        ), patch.object(EmailScanWorker, "start", lambda self: None):
            window = self._make_deferred_window(td)
            try:
                self.assertIn("imports", window._startup_lazy_placeholders)
                window._scan_email_clicked(
                    selected_keys=["synthetic"],
                    trigger_btn=window.btn_scan_email,
                )
                self.assertEqual(window._hci_scan_presentation_state, "active")
                self.assertIn("imports", window._startup_lazy_placeholders)

                window._scan_started_at = time.monotonic() - 4.4
                window._scan_stage_updated(
                    {
                        "stage": "query",
                        "elapsed_ms": 4300,
                        "counts": {"processed": 2, "total": 5},
                    }
                )
                window._scan_stage_updated(
                    {
                        "stage": "download",
                        "elapsed_ms": 4500,
                        "counts": {"processed": 2, "total": 5},
                    }
                )
                self.assertEqual(window._hci_scan_stage_key, "download")

                window._switch_main_page("imports")
                self._pump(14)

                status = window.lbl_import_scan_status.text()
                self.assertTrue(status.startswith("正在同步\n"))
                self.assertIn("当前阶段：下载附件", status)
                self.assertIn("已运行", status)
                self.assertNotIn("未开始", status)
                self.assertNotIn("连接邮箱", status)
                self.assertNotEqual(
                    window.import_mail_recent_card.lbl_title.text(),
                    "同步完成",
                )

                # Refreshing the page while the worker is active must not reset
                # the stage to idle/connect.
                window._refresh_imports_page()
                self._pump(14)
                self.assertEqual(window._hci_scan_presentation_state, "active")
                self.assertEqual(window._hci_scan_stage_key, "download")
                refreshed = window.lbl_import_scan_status.text()
                self.assertIn("当前阶段：下载附件", refreshed)
                self.assertNotIn("连接邮箱", refreshed)

                window._scan_stage_updated(
                    {
                        "stage": "save",
                        "elapsed_ms": 5200,
                        "counts": {"processed": 5, "total": 5},
                    }
                )
                self.assertIn(
                    "当前阶段：保存扫描结果",
                    window.lbl_import_scan_status.text(),
                )
            finally:
                self._close_window(window)

    def test_review_menu_scan_before_imports_build_presents_active_state(self):
        with tempfile.TemporaryDirectory() as td, patch(
            "scripts.invoice_fetch.config.load_config_safe",
            return_value=self._config(),
        ), patch(
            "scripts.invoice_fetch.credentials.has_auth_code",
            return_value=True,
        ), patch.object(EmailScanWorker, "start", lambda self: None):
            window = self._make_deferred_window(td)
            try:
                # The More menu action was bound to the original handler before
                # HCI could wrap it.  Starting through that real review control
                # must still present an active scan on the first Imports open.
                window.action_scan_email.trigger()
                self.assertIn("imports", window._startup_lazy_placeholders)
                self.assertEqual(window._data_operation_gate.owner, "邮箱扫描")

                window._switch_main_page("imports")
                self._pump(14)

                status = window.lbl_import_scan_status.text()
                self.assertTrue(status.startswith("正在同步\n"))
                self.assertNotIn("未开始", status)
                self.assertEqual(window._hci_scan_presentation_state, "active")
                self.assertIn(
                    window._hci_scan_stage_key,
                    {"connect", "tls", "authenticate", "query", "download", "parse", "save"},
                )

                window._scan_stage_updated(
                    {"stage": "query", "elapsed_ms": 1200}
                )
                self.assertIn(
                    "当前阶段：查询新邮件",
                    window.lbl_import_scan_status.text(),
                )
            finally:
                self._close_window(window)

    def test_closure_hydrates_completed_scan_without_early_presentation_install(self):
        with tempfile.TemporaryDirectory() as td:
            # The base window builds Imports eagerly and only installs HCI via
            # zero-delay timers.  Finish a scan with the raw application handler
            # before those timers run: the closure must hydrate from the
            # recorded summary/activity instead of resetting to idle defaults.
            window = InvoiceReviewApp(Path(td) / "legacy-scan.db", splash=None)
            try:
                self.assertFalse(
                    getattr(window, "_hci_scan_status_presentation_installed", False)
                )

                class FinishedWorker:
                    _trigger_btn = None
                    summary_logs = []

                window.scan_worker = FinishedWorker()
                window._scan_started_at = time.monotonic() - 42.0
                InvoiceReviewApp._scan_email_finished(
                    window,
                    {
                        "cancelled": False,
                        "scanned": 55,
                        "classified_invoice": 4,
                    },
                )
                self._pump(14)

                self.assertTrue(
                    getattr(window, "_hci_scan_status_presentation_installed", False)
                )
                self.assertEqual(window._hci_scan_presentation_state, "complete")
                self.assertEqual(
                    window.import_mail_recent_card.lbl_title.text(),
                    "同步完成",
                )
                status = window.lbl_import_scan_status.text()
                self.assertTrue(status.startswith("同步完成\n"))
                self.assertIn("检查邮件 55 封", status)
                self.assertIn("识别发票候选 4", status)
                self.assertIn("已运行", status)
                self.assertNotIn("未开始", status)

                window._refresh_imports_page()
                self._pump(14)
                self.assertEqual(window.lbl_import_scan_status.text(), status)
                self.assertEqual(
                    window.import_mail_recent_card.lbl_title.text(),
                    "同步完成",
                )
            finally:
                self._close_window(window)


if __name__ == "__main__":
    unittest.main()
