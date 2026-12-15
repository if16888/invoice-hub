"""Regression tests for the opt-in dark palette (P2-17)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class DarkModeTests(unittest.TestCase):
    def test_dark_stylesheet_maps_light_surfaces(self):
        from scripts.invoice_fetch.gui.dark_mode import dark_stylesheet

        light = "background-color: #FFFFFF; color: #111827; border: 1px solid #E4E7EC;"
        dark = dark_stylesheet(light)
        self.assertIn("#272D36", dark)
        self.assertIn("#E6E8EB", dark)
        self.assertIn("#2A3038", dark)
        self.assertNotIn("#FFFFFF", dark)

    def test_dark_stylesheet_swaps_light_icon_assets_once(self):
        from scripts.invoice_fetch.gui.dark_mode import dark_stylesheet

        light = 'image: url("/icons/chevron_down.svg"); image: url("/icons/checkbox_checked.svg");'
        dark = dark_stylesheet(light)
        self.assertIn("chevron_down_dark.svg", dark)
        self.assertIn("checkbox_checked_dark.svg", dark)
        self.assertNotIn("chevron_down_dark_dark.svg", dark)
        # Already-dark asset names stay untouched.
        self.assertEqual(dark_stylesheet(dark), dark)

    def test_dark_active_follows_runtime_override(self):
        from scripts.invoice_fetch.gui import dark_mode

        try:
            dark_mode.set_app_theme(None, True)
            self.assertTrue(dark_mode.dark_active())
            dark_mode.set_app_theme(None, False)
            self.assertFalse(dark_mode.dark_active())
        finally:
            dark_mode.set_app_theme(None, False)

    def test_theme_is_opt_in_via_environment(self):
        from scripts.invoice_fetch.gui import dark_mode

        original = os.environ.get("INVOICE_HUB_THEME")
        try:
            os.environ["INVOICE_HUB_THEME"] = "dark"
            self.assertTrue(dark_mode.prefers_dark())
            os.environ["INVOICE_HUB_THEME"] = "light"
            self.assertFalse(dark_mode.prefers_dark())
            os.environ.pop("INVOICE_HUB_THEME", None)
            self.assertFalse(dark_mode.prefers_dark())
        finally:
            if original is None:
                os.environ.pop("INVOICE_HUB_THEME", None)
            else:
                os.environ["INVOICE_HUB_THEME"] = original

    def test_dark_palette_is_complete(self):
        from PySide6.QtGui import QPalette

        from scripts.invoice_fetch.gui.dark_mode import dark_palette

        palette = dark_palette()
        self.assertEqual(palette.color(QPalette.Window).name(), "#1c2027")
        self.assertEqual(palette.color(QPalette.Text).name(), "#f3f5f9")


if __name__ == "__main__":
    unittest.main()
