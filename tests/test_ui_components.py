# -*- coding: utf-8 -*-
"""
Tests for reusable compact workbench UI components.

Covers CompactStatCard and ShortcutDisclosure contracts as specified
in the 0.1.4 desktop workbench plan.  A QApplication is required for
widget construction; tests are skipped gracefully when PySide6 is not
installed.
"""

from __future__ import annotations

import sys
import unittest

try:
    from PySide6.QtWidgets import QApplication

    _HAS_PYSIDE6 = True
except ImportError:
    _HAS_PYSIDE6 = False

_QAPP = None


def _get_app() -> "QApplication | None":
    global _QAPP
    if not _HAS_PYSIDE6:
        return None
    _QAPP = QApplication.instance() or QApplication(sys.argv)
    return _QAPP


class TestSummaryStrip(unittest.TestCase):
    def setUp(self):
        if not _HAS_PYSIDE6:
            self.skipTest("PySide6 not available")
        _get_app()

    def test_summary_strip_tracks_metrics_by_key(self):
        from scripts.invoice_fetch.gui.ui_components import SummaryStrip

        strip = SummaryStrip()
        strip.add_metric("all", "全部", "12", state="info")
        strip.add_metric("error", "异常", "3", state="danger")

        self.assertEqual(strip.card_for("all").text(), "全部 12")
        strip.set_metric("error", "4", title="异常票据")
        self.assertEqual(strip.card_for("error").text(), "异常票据 4")
        self.assertEqual(set(strip.metrics().keys()), {"all", "error"})


class TestIHDSReferenceComponents(unittest.TestCase):
    """Shared components introduced by the reference-led desktop surface."""

    def setUp(self):
        if not _HAS_PYSIDE6:
            self.skipTest("PySide6 not available")
        _get_app()


    def test_danger_zone_is_a_separate_surface(self):
        from scripts.invoice_fetch.gui.ui_components import DangerZone

        zone = DangerZone()
        self.assertEqual(zone.objectName(), "DangerZone")
        self.assertIn("危险", zone.lbl_title.text())

    def test_reference_tokens_feed_generated_stylesheet(self):
        from scripts.invoice_fetch.gui.styles import COLOR_TOKENS, build_app_stylesheet

        stylesheet = build_app_stylesheet()
        self.assertIn(COLOR_TOKENS["app_background"], stylesheet)
        self.assertIn(COLOR_TOKENS["accent"], stylesheet)

    def test_header_and_hint_drop_terminal_period(self):
        from scripts.invoice_fetch.gui.ui_components import PageHeader, SectionCard

        header = PageHeader("系统设置", "按分类管理邮箱。")
        self.assertEqual(header.lbl_subtitle.text(), "按分类管理邮箱")
        header.set_subtitle("新的说明。")
        self.assertEqual(header.lbl_subtitle.text(), "新的说明")

        card = SectionCard("报销组", hint="选择本次报销。")
        self.assertEqual(card.lbl_hint.text(), "选择本次报销")
        card.set_hint("新的提示。")
        self.assertEqual(card.lbl_hint.text(), "新的提示")

    def test_empty_state_icon_is_hidden_without_an_explicit_icon(self):
        from scripts.invoice_fetch.gui.ui_components import EmptyStateCard

        card = EmptyStateCard("还没有内容", "先添加一条记录")
        self.assertTrue(card.lbl_icon.isHidden())
        self.assertEqual(card.lbl_icon.text(), "")

        card.set_content("还没有内容", "先添加一条记录", icon="!")
        self.assertFalse(card.lbl_icon.isHidden())
        self.assertEqual(card.lbl_icon.text(), "!")


if __name__ == "__main__":
    unittest.main()
