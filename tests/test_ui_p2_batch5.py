"""Regression tests for P2 batch 5 (dialog shell, inspector title dedupe)."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame, QLabel

from scripts.invoice_fetch.gui.design_tokens import DESIGN_V1_SPACING


def _app():
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


_QAPP = None


class P2Batch5Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_duplicate_and_seller_dialogs_share_the_shell(self):
        from scripts.invoice_fetch.gui.duplicate_review_dialog import DuplicateReviewDialog
        from scripts.invoice_fetch.gui.seller_preferences_dialog import SellerPreferencesDialog

        class StubDB:
            def list_duplicate_candidates(self, decision):
                return []

        expected_margins = (
            DESIGN_V1_SPACING["xl"],
            DESIGN_V1_SPACING["xl"],
            DESIGN_V1_SPACING["xl"],
            DESIGN_V1_SPACING["lg"],
        )
        duplicate = DuplicateReviewDialog(StubDB(), None, None, ())
        try:
            margins = duplicate.layout().contentsMargins()
            self.assertEqual(
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                expected_margins,
            )
            titles = [
                label
                for label in duplicate.findChildren(QLabel)
                if label.text() == duplicate.windowTitle()
            ]
            self.assertEqual(len(titles), 1)
        finally:
            duplicate.deleteLater()

        seller = SellerPreferencesDialog([])
        try:
            margins = seller.layout().contentsMargins()
            self.assertEqual(
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                expected_margins,
            )
            titles = [
                label
                for label in seller.findChildren(QLabel)
                if label.text() == seller.windowTitle()
            ]
            self.assertEqual(len(titles), 1)
        finally:
            seller.deleteLater()
        self.app.processEvents()

    def test_modern_dialog_rules_apply_to_shared_surfaces(self):
        from scripts.invoice_fetch.gui.pending_issues import PendingIssuesDialog
        from scripts.invoice_fetch.gui.styles import build_canonical_application_stylesheet

        stylesheet = build_canonical_application_stylesheet()
        for token in (
            'QFrame#PendingIssueGroup',
            'QFrame#DialogStatusBanner',
            'QTableWidget#DialogDataTable',
            'QFrame#MobilePrepSurface',
            'QWidget#MobilePrepSafety',
        ):
            self.assertIn(token, stylesheet)
        dialog = PendingIssuesDialog(
            None,
            [{
                "label": "下载失败", "count": 2, "retryable": True,
                "hint": "网络波动，可稍后重试。", "mailbox_keys": ["synthetic"],
                "items": [{"source": "合成邮箱", "reason": "连接超时"}],
            }],
            {"synthetic": "合成报销邮箱"},
        )
        try:
            self.assertEqual(dialog.property("dialogStyle"), "desktop")
            self.assertEqual(dialog.lbl_summary.property("class"), "DialogSummary")
            self.assertEqual(dialog.btn_retry.property("variant"), "primary")
            self.assertEqual(dialog.btn_reauth.property("variant"), "secondary")
            self.assertFalse(dialog.btn_retry.isHidden())
            self.assertTrue(dialog.btn_reauth.isHidden())
            group = dialog.findChild(QFrame, "PendingIssueGroup")
            self.assertIsNotNone(group)
            badges = [
                label for label in dialog.findChildren(QLabel)
                if label.property("class") == "StatusBadge"
            ]
            self.assertEqual(badges, [])
        finally:
            dialog.close()
            dialog.deleteLater()
        reauth_only = PendingIssuesDialog(
            None,
            [{"label": "授权失效", "count": 1, "retryable": False, "hint": "请补授权码。"}],
        )
        try:
            self.assertTrue(reauth_only.btn_retry.isHidden())
            self.assertFalse(reauth_only.btn_reauth.isHidden())
            self.assertEqual(reauth_only.btn_reauth.property("variant"), "primary")
            badges = [
                label for label in reauth_only.findChildren(QLabel)
                if label.property("class") == "StatusBadge"
            ]
            self.assertEqual([badge.text() for badge in badges], ["需要补授权码"])
        finally:
            reauth_only.close()
            reauth_only.deleteLater()
        self.app.processEvents()

    def test_inspector_has_no_duplicate_visible_basic_info_heading(self):
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            window = InvoiceReviewApp(Path(td) / "p2b5.db", splash=None)
            window.show()
            for _ in range(6):
                self.app.processEvents()
            try:
                detail = window._detail_panel
                headings = [
                    label
                    for label in detail.detail_core_section.findChildren(QLabel)
                    if label.text().strip() == "基本信息"
                ]
                self.assertEqual(headings, [])
            finally:
                window.db.close()
                window.hide()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
