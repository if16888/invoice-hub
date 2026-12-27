import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QMessageBox
from PySide6.QtCore import QAbstractAnimation

from scripts.invoice_fetch.gui.app import (
    DATA_STATUS_BADGES,
    REVIEW_STATUS_BADGES,
    InvoiceReviewApp,
)


class ReviewFeedbackPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_review_and_data_badges_use_semantic_color_without_text_prefixes(self):
        for badge_map in (REVIEW_STATUS_BADGES, DATA_STATUS_BADGES):
            for badge in badge_map.values():
                self.assertNotIn("icon", badge)
                self.assertTrue(badge["fill"].startswith("#"))
                self.assertTrue(badge["stroke"].startswith("#"))
                self.assertTrue(badge["text"].startswith("#"))

    def test_detail_status_badges_use_plain_text(self):
        with tempfile.TemporaryDirectory() as td:
            window = InvoiceReviewApp(Path(td) / "status-badges.db")
            try:
                expected = {
                    "to_review": "待审核",
                    "approved": "已通过",
                    "ignored": "已忽略",
                    "error": "异常",
                }
                for status, label in expected.items():
                    with self.subTest(status=status):
                        window._detail_panel._update_status_badge(status)
                        self.assertEqual(window.lbl_sum_status.text(), label)
            finally:
                window.close()
                self.app.processEvents()

    def test_approval_status_has_plain_text_and_short_feedback_pulse(self):
        with tempfile.TemporaryDirectory() as td:
            window = InvoiceReviewApp(Path(td) / "feedback.db")
            try:
                window._detail_panel._update_status_badge("approved")
                self.assertEqual(window.lbl_sum_status.text(), "已通过")

                # Force normal motion regardless of the Windows runner's
                # accessibility preferences. The product pulse contract is 150ms.
                with patch("scripts.invoice_fetch.gui.motion.animations_enabled", return_value=True):
                    window._animate_approval_feedback()
                self.assertIsInstance(window._detail_panel.btn_app.graphicsEffect(), QGraphicsOpacityEffect)
                animation = window._approval_feedback_animation
                self.assertEqual(animation.duration(), 150)
                self.app.processEvents()
                self.assertEqual(animation.state(), QAbstractAnimation.State.Running)
                animation.stop()
                self.app.processEvents()
            finally:
                window.close()
                self.app.processEvents()

    def test_approval_feedback_respects_reduced_motion(self):
        with tempfile.TemporaryDirectory() as td:
            window = InvoiceReviewApp(Path(td) / "reduced-motion.db")
            try:
                button = window._detail_panel.btn_app
                self.assertIsNone(button.graphicsEffect())
                with patch("scripts.invoice_fetch.gui.motion.animations_enabled", return_value=False):
                    window._animate_approval_feedback()
                self.assertIsNone(button.graphicsEffect())
                self.assertIsNone(getattr(window, "_approval_feedback_animation", None))
            finally:
                window.close()
                self.app.processEvents()

    def test_successful_batch_approval_triggers_the_same_feedback_pulse(self):
        with tempfile.TemporaryDirectory() as td:
            window = InvoiceReviewApp(Path(td) / "batch-feedback.db")
            try:
                window.center_stack.setCurrentWidget(window.review_page)
                window._selected_batch_invoice_ids = lambda: (7,)
                window._persist_invoice_note = Mock(return_value=True)
                window._capture_live_selection_invoice_id = Mock(return_value=7)
                window._load_invoices = Mock()
                window._refresh_overview_page = Mock()
                window._animate_approval_feedback = Mock()
                plan = SimpleNamespace(eligible_ids=(7,), skipped=(), requested_ids=(7,))
                outcome = SimpleNamespace(changed_ids=(7,), skipped=())
                with patch("scripts.invoice_fetch.batch_review.prepare_batch_approval", return_value=plan), \
                     patch("scripts.invoice_fetch.batch_review.apply_batch_approval", return_value=outcome), \
                     patch("scripts.invoice_fetch.gui.app.QMessageBox.question", return_value=QMessageBox.Yes):
                    result = window._run_batch_approval(all_matching=False)

                self.assertEqual(result["success"], 1)
                window._animate_approval_feedback.assert_called_once()
            finally:
                window.close()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
