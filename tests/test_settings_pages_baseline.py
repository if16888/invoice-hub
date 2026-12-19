import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton

from scripts.invoice_fetch.gui.app import InvoiceReviewApp
from scripts.invoice_fetch.gui.settings_common import StructuredSettingsSurface, _normalize_ai
from scripts.invoice_fetch.gui.ui_components import ReadOnlyDetailPanel


class SettingsPagesBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self, td):
        window = InvoiceReviewApp(Path(td) / "settings-pages.db")
        window.resize(1366, 768)
        window.show()
        for _ in range(4):
            self.app.processEvents()
        window._switch_main_page("settings")
        for _ in range(3):
            self.app.processEvents()
        return window

    def test_all_remaining_settings_pages_are_migrated(self):
        with tempfile.TemporaryDirectory() as td:
            window = self.make_window(td)
            try:
                for index in range(1, 6):
                    page = window.settings_tabs.widget(index)
                    self.assertTrue(page.property("settingsBaselineMigrated"), index)
            finally:
                window.close()

    def test_runtime_privacy_data_and_about_use_one_bounded_surface(self):
        with tempfile.TemporaryDirectory() as td:
            window = self.make_window(td)
            try:
                for index, attr in (
                    (2, "lbl_settings_runtime"),
                    (3, "lbl_settings_privacy"),
                    (4, "lbl_settings_data"),
                    (5, "lbl_settings_about"),
                ):
                    page = window.settings_tabs.widget(index)
                    surfaces = page.findChildren(QFrame, "SettingsDetailSurface")
                    self.assertEqual(len(surfaces), 1, index)
                    surface = getattr(window, attr)
                    self.assertIsInstance(surface, StructuredSettingsSurface)
                    self.assertEqual(surface.minimumWidth(), 0)
                    self.assertEqual(surface.maximumWidth(), 760)
                    self.assertEqual(page.findChildren(ReadOnlyDetailPanel), [])
            finally:
                window.close()


    def test_privacy_page_keeps_explicit_local_first_contract(self):
        with tempfile.TemporaryDirectory() as td:
            window = self.make_window(td)
            try:
                privacy = window.lbl_settings_privacy
                self.assertEqual(privacy.values["处理方式"].text(), "本地处理")
                self.assertEqual(privacy.values["凭据存储"].text(), "Windows 凭据管理器")
                self.assertIn("脱敏", privacy.values["配置与日志"].text())
                buttons = {button.text(): button for button in privacy.findChildren(QPushButton)}
                self.assertIn("导出脱敏诊断包", buttons)
                # The theme selector is a field, not a footer action next to
                # the diagnostics button.
                footer_widgets = [
                    privacy.footer_layout.itemAt(index).widget()
                    for index in range(privacy.footer_layout.count())
                    if privacy.footer_layout.itemAt(index).widget() is not None
                ]
                self.assertIs(window.combo_settings_theme.parent(), privacy)
                self.assertLessEqual(window.combo_settings_theme.width(), 160)
                self.assertNotIn(window.combo_settings_theme, footer_widgets)
                self.assertIn(buttons["导出脱敏诊断包"], footer_widgets)
            finally:
                window.close()

    def test_runtime_page_hides_full_paths_in_visible_text(self):
        with tempfile.TemporaryDirectory() as td:
            window = self.make_window(td)
            try:
                runtime = window.lbl_settings_runtime
                self.assertNotIn(str(Path(td)), runtime.values["数据库"].text())
                self.assertNotIn("runtime", runtime.values["日志目录"].text())
                self.assertEqual(
                    runtime.values["数据库"].toolTip(),
                    str(Path(td) / "settings-pages.db"),
                )
                self.assertTrue(runtime.values["日志目录"].toolTip().endswith("logs"))
            finally:
                window.close()

    def test_ai_uses_one_integration_surface_and_product_copy(self):
        with tempfile.TemporaryDirectory() as td:
            window = self.make_window(td)
            try:
                page = window.settings_tabs.widget(1)
                self.assertEqual(len(page.findChildren(QFrame, "AISettingsDetailSurface")), 1)
                self.assertEqual(page.findChildren(ReadOnlyDetailPanel), [])
                label_texts = [label.text() for label in page.findChildren(QLabel)]
                self.assertIn("AI 服务", label_texts)
                self.assertNotIn("Provider", label_texts)
                window.settings_ai_profile_list.addItem("Synthetic")
                window._settings_ai_state = {"enabled": True, "key_source": "profile", "paused": False}
                _normalize_ai(window)
                self.assertEqual(window.lbl_settings_ai_key_status.text(), "已保存（当前配置专属）")
                self.assertEqual(window.lbl_settings_ai_status_badge.text(), "已启用")
                window._settings_ai_state["key_source"] = "missing"
                _normalize_ai(window)
                self.assertEqual(window.lbl_settings_ai_status_badge.text(), "待补 Key")
                self.assertEqual(window.lbl_settings_ai_enabled.text(), "待补 Key")
                self.assertEqual(window.lbl_settings_ai_credential_store.text(), "Windows 凭据管理器")
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()
