"""Regression tests for runtime light/dark theme switching snapshots.

The dark theme is derived from the canonical light QSS.  These tests cover the
snapshot history that lets a dark-startup window switch back to light without
losing the canonical stylesheet or QSS rules appended while dark was active.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from scripts.invoice_fetch.db import InvoiceDB
from scripts.invoice_fetch.gui import dark_mode, styles, workbench_settings
from scripts.invoice_fetch.gui.app import InvoiceReviewApp
from scripts.invoice_fetch.gui.settings_theme import (
    _settings_token_qss,
    apply_settings_token_contract,
)


def _settle(app, rounds=6):
    for _ in range(rounds):
        app.processEvents()


def _delete_widget(app, widget):
    if widget is None:
        return
    widget.close()
    widget.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    _settle(app)


class _ThemeStateGuard:
    """Restore application-level theme state after each test."""

    def __init__(self, app):
        self.app = app

    def __enter__(self):
        app = self.app
        self._qss = app.styleSheet()
        self._palette = QPalette(app.palette())
        self._filter = getattr(app, "_invoice_hub_dark_style_filter", None)
        self._attrs = {
            name: getattr(app, name)
            for name in ("_dark_applied_qss", "_ih_light_qss")
            if hasattr(app, name)
        }
        self._props = {
            name: app.property(name)
            for name in ("_ih_base_stylesheet", "_ih_base_palette", "_ih_dark")
            if app.property(name) is not None
        }
        self._override = dark_mode._DARK_ACTIVE
        return self

    def __exit__(self, *_exc):
        app = self.app
        current_filter = getattr(app, "_invoice_hub_dark_style_filter", None)
        if current_filter is not self._filter:
            if current_filter is not None:
                app.removeEventFilter(current_filter)
                current_filter.deleteLater()
            if self._filter is None:
                if hasattr(app, "_invoice_hub_dark_style_filter"):
                    del app._invoice_hub_dark_style_filter
            else:
                app._invoice_hub_dark_style_filter = self._filter
        for name in ("_dark_applied_qss", "_ih_light_qss"):
            if name in self._attrs:
                setattr(app, name, self._attrs[name])
            elif hasattr(app, name):
                delattr(app, name)
        for name in ("_ih_base_stylesheet", "_ih_base_palette", "_ih_dark"):
            app.setProperty(name, self._props.get(name))
        app.setStyleSheet(self._qss)
        app.setPalette(self._palette)
        dark_mode._DARK_ACTIVE = self._override
        _settle(app)
        return False


class ThemeSwitchingRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_canonical_replacement_and_appends_survive_repeated_cycles(self):
        app = self.app
        with _ThemeStateGuard(app):
            window = QWidget()
            settings = None
            try:
                window.setStyleSheet(
                    "QWidget { color: #111827; background-color: #FFFFFF; }"
                )
                window.show()
                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertIn("#E6E8EB", window.styleSheet())

                canonical_v1 = (
                    'QMainWindow { background-color: #FFFFFF; color: #111827; }\n'
                    'QDialog[dialogStyle="desktop"] { background: #FFFFFF; }\n'
                    'QFrame#SecondaryNavStack { background: #F5F5F7; }'
                )
                window.setStyleSheet(canonical_v1)
                _settle(app)
                self.assertEqual(window._ih_light_qss, canonical_v1)
                self.assertEqual(
                    window.styleSheet(), dark_mode.dark_stylesheet(canonical_v1)
                )

                # A widget receiving QSS while dark must keep appended rules in
                # its saved light copy as well as its live dark copy.
                settings = QWidget(window)
                settings.setStyleSheet("QLabel { color: #667085; }")
                _settle(app)
                appended = (
                    'QLabel#AISettingsStatusBadge { color: #146247; '
                    "background: #E9F5ED; }"
                )
                settings.setStyleSheet(settings.styleSheet() + "\n" + appended)
                _settle(app)
                self.assertIn(appended, settings._ih_light_qss)
                self.assertIn(
                    dark_mode.dark_stylesheet(appended), settings.styleSheet()
                )

                self.assertFalse(dark_mode.set_app_theme(app, False))
                _settle(app)
                self.assertEqual(window.styleSheet(), canonical_v1)
                self.assertIn('QDialog[dialogStyle="desktop"]', window.styleSheet())
                self.assertIn(appended, settings.styleSheet())
                self.assertEqual(settings.styleSheet(), settings._ih_light_qss)

                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertEqual(
                    window.styleSheet(), dark_mode.dark_stylesheet(canonical_v1)
                )
                self.assertIn(
                    dark_mode.dark_stylesheet(appended), settings.styleSheet()
                )
                self.assertFalse(dark_mode.set_app_theme(app, False))
                _settle(app)
                self.assertEqual(window.styleSheet(), canonical_v1)
                self.assertIn(appended, settings.styleSheet())

                # A later canonical replacement made while light survives the
                # next dark -> light cycle too.
                canonical_v2 = (
                    canonical_v1
                    + '\nQLabel#NewSelector { color: #FFFFFF; background: #F5F5F7; }'
                )
                window.setStyleSheet(canonical_v2)
                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertEqual(
                    window.styleSheet(), dark_mode.dark_stylesheet(canonical_v2)
                )
                self.assertFalse(dark_mode.set_app_theme(app, False))
                _settle(app)
                self.assertEqual(window.styleSheet(), canonical_v2)
                self.assertIn(appended, settings.styleSheet())
            finally:
                if settings is not None:
                    _delete_widget(app, settings)
                _delete_widget(app, window)

    def test_pending_dark_append_and_replacement_are_reconciled_on_light_switch(self):
        app = self.app
        with _ThemeStateGuard(app):
            window = QWidget()
            try:
                window.setStyleSheet(
                    "QLabel { color: #667085; background-color: #FFFFFF; }"
                )
                window.show()
                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)

                appended = (
                    "QLabel#PendingRule { color: #FFFFFF; "
                    "background-color: #F5F5F7; }"
                )
                window.setStyleSheet(window.styleSheet() + "\n" + appended)
                # No processEvents(): the light switch must reconcile the
                # pending append before restoring snapshots.
                self.assertFalse(dark_mode.set_app_theme(app, False))
                self.assertEqual(window.styleSheet(), window._ih_light_qss)
                self.assertIn(appended, window.styleSheet())

                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertIn(
                    dark_mode.dark_stylesheet(appended), window.styleSheet()
                )

                replacement = (
                    'QDialog[dialogStyle="desktop"] { background-color: #FFFFFF; }'
                )
                window.setStyleSheet(replacement)
                # No processEvents(): a pending full replacement is also the
                # latest light snapshot.
                self.assertFalse(dark_mode.set_app_theme(app, False))
                self.assertEqual(window.styleSheet(), replacement)
            finally:
                _delete_widget(app, window)

    def test_cleared_widget_stylesheet_is_not_restored_from_stale_snapshot(self):
        app = self.app
        with _ThemeStateGuard(app):
            window = QWidget()
            try:
                window.setStyleSheet("QLabel { color: #667085; }")
                window.show()
                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                window.setStyleSheet("")
                _settle(app)
                self.assertFalse(dark_mode.set_app_theme(app, False))
                _settle(app)
                self.assertEqual(window.styleSheet(), "")
            finally:
                _delete_widget(app, window)

    def test_settings_token_contract_append_is_tracked_during_dark(self):
        app = self.app
        with _ThemeStateGuard(app):
            window = QWidget()
            try:
                tabs = QWidget(window)
                stack = QStackedWidget(tabs)
                stack.addWidget(QWidget(stack))
                stack.addWidget(QWidget(stack))
                tabs.stack = stack
                tabs.count = lambda: stack.count()
                tabs.widget = stack.widget
                window.settings_tabs = tabs
                page = QWidget(window)

                initial = "QFrame#SecondaryNavStack { background-color: #F5F5F7; }"
                tabs.setStyleSheet(initial)
                window.show()
                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertEqual(
                    tabs.styleSheet(), dark_mode.dark_stylesheet(initial)
                )

                token_qss = _settings_token_qss()
                apply_settings_token_contract(page)
                self.assertTrue(page.property("settingsTokenContractApplied"))
                self.assertEqual(stack.widget(0).property("surfaceRole"), "page")
                self.assertEqual(stack.widget(1).property("surfaceRole"), "page")

                # The append helper updates snapshots synchronously, so a light
                # switch before the event loop runs still keeps the token rules.
                self.assertFalse(dark_mode.set_app_theme(app, False))
                self.assertEqual(tabs.styleSheet(), initial + "\n" + token_qss)
                self.assertIn(
                    'QLabel[semanticStatus="true"][status="success"]',
                    tabs.styleSheet(),
                )
                self.assertIn("#146247", tabs.styleSheet())

                self.assertTrue(dark_mode.set_app_theme(app, True))
                _settle(app)
                self.assertEqual(
                    tabs.styleSheet(),
                    dark_mode.dark_stylesheet(initial + "\n" + token_qss),
                )
                self.assertIn(
                    'QLabel[semanticStatus="true"][status="success"]',
                    tabs.styleSheet(),
                )
            finally:
                _delete_widget(app, window)

    def test_application_stylesheet_snapshot_tracks_appends(self):
        app = self.app
        with _ThemeStateGuard(app):
            original_light = (
                "QWidget { color: #111827; background-color: #FFFFFF; }"
            )
            app.setStyleSheet(original_light)
            self.assertTrue(dark_mode.set_app_theme(app, True))
            self.assertEqual(
                app.styleSheet(), dark_mode.dark_stylesheet(original_light)
            )
            appended = "QToolTip { color: #FFFFFF; background-color: #111827; }"
            app.setStyleSheet(app.styleSheet() + appended)
            self.assertFalse(dark_mode.set_app_theme(app, False))
            self.assertEqual(app.styleSheet(), original_light + appended)


class InvoiceReviewAppThemeSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dark_startup_settings_light_switch_restores_canonical_and_tokens(self):
        app = self.app
        expected_light = styles.build_canonical_application_stylesheet()
        startup_palette = QPalette(app.palette())
        config = {
            "email_accounts": [{
                "address": "fixtures@example.invalid",
                "name": "Synthetic mailbox",
                "provider": "custom",
                "enabled": True,
                "is_default": True,
                "imap": {"server": "localhost", "port": 993, "ssl": True},
                "search": {"folder": "INBOX", "months_back": 3},
            }],
        }
        with _ThemeStateGuard(app):
            with tempfile.TemporaryDirectory() as td, \
                    patch.dict(os.environ, {"INVOICE_HUB_THEME": "dark"}), \
                    patch.object(workbench_settings, "RUNTIME_DIR", Path(td)), \
                    patch(
                        "scripts.invoice_fetch.gui.app.load_config_safe",
                        return_value=config,
                    ), \
                    patch(
                        "scripts.invoice_fetch.credentials.has_auth_code",
                        return_value=False,
                    ), \
                    patch(
                        "scripts.invoice_fetch.gui.settings_common.has_auth_code",
                        return_value=False,
                    ):
                path = Path(td) / "theme.db"
                settings = workbench_settings.workbench_settings()
                settings.setValue("migration/legacy_qsettings_v1", True)
                settings.sync()
                with InvoiceDB(path):
                    pass
                window = None
                try:
                    window = InvoiceReviewApp(path)
                    window._deferred_init()
                    window.resize(1440, 900)
                    window.show()
                    _settle(app, 10)
                    token_qss = _settings_token_qss()
                    self.assertTrue(dark_mode.dark_active())
                    self.assertTrue(window.property("designBaselineV1Applied"))
                    self.assertIn("chevron_down_dark.svg", window.styleSheet())
                    self.assertIn("QDialog[dialogStyle=\"desktop\"]", window.styleSheet())

                    window._switch_main_page("settings")
                    _settle(app, 10)
                    tabs = window.settings_tabs
                    self.assertIn(
                        'QLabel[semanticStatus="true"][status="success"]',
                        tabs.styleSheet(),
                    )
                    self.assertIn(token_qss.strip(), tabs._ih_light_qss)

                    # Real settings handler: dark -> light.
                    window._set_app_theme_from_settings(False)
                    _settle(app, 10)
                    self.assertFalse(dark_mode.dark_active())
                    self.assertEqual(window.styleSheet(), expected_light)
                    self.assertEqual(window._ih_light_qss, expected_light)
                    self.assertIn('QDialog[dialogStyle="desktop"]', window.styleSheet())
                    self.assertIn("chevron_down.svg", window.styleSheet())
                    self.assertNotIn("chevron_down_dark.svg", window.styleSheet())
                    self.assertIn(token_qss.strip(), tabs.styleSheet())
                    self.assertEqual(tabs.styleSheet(), tabs._ih_light_qss)
                    self.assertEqual(
                        app.palette().color(QPalette.Window),
                        startup_palette.color(QPalette.Window),
                    )

                    # Repeated cycle: light -> dark -> light keeps canonical and
                    # appended Settings token rules.
                    window._set_app_theme_from_settings(True)
                    _settle(app, 10)
                    self.assertTrue(dark_mode.dark_active())
                    self.assertEqual(
                        window.styleSheet(),
                        dark_mode.dark_stylesheet(expected_light),
                    )
                    self.assertEqual(window._ih_light_qss, expected_light)
                    self.assertIn("chevron_down_dark.svg", window.styleSheet())
                    self.assertIn(
                        'QLabel[semanticStatus="true"][status="success"]',
                        tabs.styleSheet(),
                    )
                    self.assertEqual(
                        tabs.styleSheet(),
                        dark_mode.dark_stylesheet(tabs._ih_light_qss),
                    )

                    window._set_app_theme_from_settings(False)
                    _settle(app, 10)
                    self.assertFalse(dark_mode.dark_active())
                    self.assertEqual(window.styleSheet(), expected_light)
                    self.assertEqual(window._ih_light_qss, expected_light)
                    self.assertIn(token_qss.strip(), tabs.styleSheet())
                    self.assertEqual(tabs.styleSheet(), tabs._ih_light_qss)
                finally:
                    if window is not None:
                        _delete_widget(app, window)


if __name__ == "__main__":
    unittest.main()
