import os
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from scripts.invoice_fetch.gui import review_layout, settings_common
from scripts.invoice_fetch.gui.settings_refresh_guard import (
    _GUARD_STATES_ATTR,
    _install_function_guard,
    _pending_property_for,
    install_settings_refresh_guard,
)


class SettingsRefreshGuardFollowupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_guarded(self, gate_property: str, body):
        module = types.ModuleType(f"settings_guard_followup_{id(body)}")
        holder = {}

        def original(window, *args, **kwargs):
            body(holder["guarded"], window, args, kwargs)

        module.refresh = original
        _install_function_guard(module, "refresh", gate_property)
        holder["guarded"] = module.refresh
        return module.refresh

    def _dispose_window(self, window):
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_direct_ungated_call_runs_synchronously_then_releases(self):
        runs = []
        guarded = self._make_guarded(
            "testDirectRefreshInFlight",
            lambda _guarded, window, args, kwargs: runs.append((window, args, kwargs)),
        )
        window = QWidget()
        try:
            guarded(window)

            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0][0], window)
            self.assertTrue(bool(window.property("testDirectRefreshInFlight")))
            self.assertFalse(bool(window.property("testDirectRefreshPending")))

            for _ in range(3):
                self.app.processEvents()

            self.assertFalse(bool(window.property("testDirectRefreshInFlight")))
            self.assertFalse(bool(window.property("testDirectRefreshPending")))
            state = window._settings_refresh_guard_states["testDirectRefreshInFlight"]
            self.assertIsNone(state.timer)
            self.assertFalse(state.pending)
            self.assertEqual(len(runs), 1)
        finally:
            self._dispose_window(window)

    def test_multiple_dropped_calls_coalesce_into_one_trailing_run(self):
        runs = []

        def body(guarded, window, args, kwargs):
            runs.append(args)
            if len(runs) == 1:
                # Synchronous re-entry while the first refresh is still running.
                guarded(window, "reentrant")

        guarded = self._make_guarded("testCoalesceRefreshInFlight", body)
        window = QWidget()
        try:
            guarded(window, "first")
            self.assertEqual(runs, [("first",)])
            self.assertTrue(bool(window.property("testCoalesceRefreshInFlight")))
            self.assertTrue(bool(window.property("testCoalesceRefreshPending")))

            # Calls queued before the release timer fires are dropped into the
            # same pending bucket; the last arguments win for the replay.
            guarded(window, "dropped-1")
            guarded(window, "dropped-2")
            self.assertEqual(runs, [("first",)])
            self.assertTrue(bool(window.property("testCoalesceRefreshInFlight")))
            self.assertTrue(bool(window.property("testCoalesceRefreshPending")))

            for _ in range(3):
                self.app.processEvents()

            self.assertEqual(runs, [("first",), ("dropped-2",)])
            self.assertFalse(bool(window.property("testCoalesceRefreshInFlight")))
            self.assertFalse(bool(window.property("testCoalesceRefreshPending")))

            # No second trailing replay or stale timer after the gate settles.
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(runs, [("first",), ("dropped-2",)])
            state = window._settings_refresh_guard_states["testCoalesceRefreshInFlight"]
            self.assertIsNone(state.timer)
            self.assertFalse(state.pending)

            # Once released, the next call is direct again.
            guarded(window, "after")
            self.assertEqual(runs, [("first",), ("dropped-2",), ("after",)])
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(runs, [("first",), ("dropped-2",), ("after",)])
        finally:
            self._dispose_window(window)

    def test_calls_made_during_trailing_run_replay_once_more(self):
        runs = []
        reentrant_calls = 0

        def body(guarded, window, args, kwargs):
            nonlocal reentrant_calls
            runs.append(args)
            if len(runs) == 1:
                guarded(window, "initial-pending")
            elif reentrant_calls == 0:
                reentrant_calls += 1
                guarded(window, "trailing-pending")

        guarded = self._make_guarded("testTrailingChainInFlight", body)
        window = QWidget()
        try:
            guarded(window)
            for _ in range(6):
                self.app.processEvents()

            self.assertEqual(
                runs,
                [(), ("initial-pending",), ("trailing-pending",)],
            )
            self.assertFalse(bool(window.property("testTrailingChainInFlight")))
            self.assertFalse(bool(window.property("testTrailingChainPending")))
            self.assertIsNone(
                window._settings_refresh_guard_states["testTrailingChainInFlight"].timer
            )
        finally:
            self._dispose_window(window)

    def test_shutdown_cancels_pending_replay_and_clears_flags(self):
        runs = []
        guarded = self._make_guarded(
            "testShutdownRefreshInFlight",
            lambda _guarded, window, args, kwargs: runs.append(args),
        )
        window = QWidget()
        try:
            window._shutdown_requested = False
            guarded(window, "initial")
            guarded(window, "pending")
            self.assertEqual(runs, [("initial",)])
            self.assertTrue(bool(window.property("testShutdownRefreshInFlight")))
            self.assertTrue(bool(window.property("testShutdownRefreshPending")))

            window._shutdown_requested = True
            for _ in range(3):
                self.app.processEvents()

            self.assertEqual(runs, [("initial",)])
            self.assertFalse(bool(window.property("testShutdownRefreshInFlight")))
            self.assertFalse(bool(window.property("testShutdownRefreshPending")))
            state = window._settings_refresh_guard_states["testShutdownRefreshInFlight"]
            self.assertIsNone(state.timer)
            self.assertFalse(state.pending)

            # Direct calls after shutdown starts remain no-ops as well.
            guarded(window, "after-shutdown")
            self.assertEqual(runs, [("initial",)])
            self.assertFalse(bool(window.property("testShutdownRefreshInFlight")))
            self.assertFalse(bool(window.property("testShutdownRefreshPending")))
        finally:
            self._dispose_window(window)

    def test_pending_release_timer_is_cleaned_up_when_window_is_destroyed(self):
        runs = []
        guarded = self._make_guarded(
            "testTeardownRefreshInFlight",
            lambda _guarded, window, args, kwargs: runs.append(args),
        )
        window = QWidget()
        guarded(window, "initial")
        guarded(window, "pending")

        states = window._settings_refresh_guard_states
        state = states["testTeardownRefreshInFlight"]
        timer = state.timer
        self.assertEqual(runs, [("initial",)])
        self.assertIsNotNone(timer)
        self.assertTrue(timer.isActive())
        self.assertTrue(state.pending)
        self.assertEqual(window.findChildren(QTimer), [timer])

        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

        self.assertFalse(isValid(window))
        self.assertFalse(isValid(timer))
        self.assertIsNone(state.timer)
        self.assertFalse(state.pending)
        self.assertEqual(states, {})
        self.assertEqual(runs, [("initial",)])

        # A stale callback against the deleted wrapper stays a no-op too.
        guarded(window)
        for _ in range(3):
            self.app.processEvents()
        self.assertEqual(runs, [("initial",)])

    def test_unrelated_runtime_error_propagates_and_releases_gate(self):
        runs = []

        def body(_guarded, window, args, kwargs):
            runs.append(args)
            if len(runs) == 1:
                raise RuntimeError("unrelated refresh failure")

        guarded = self._make_guarded("testErrorRefreshInFlight", body)
        window = QWidget()
        try:
            with self.assertRaisesRegex(RuntimeError, "unrelated refresh failure"):
                guarded(window, "first")

            self.assertEqual(runs, [("first",)])
            self.assertFalse(bool(window.property("testErrorRefreshInFlight")))
            self.assertFalse(bool(window.property("testErrorRefreshPending")))
            self.assertIsNone(
                window._settings_refresh_guard_states["testErrorRefreshInFlight"].timer
            )

            guarded(window, "second")
            self.assertEqual(runs, [("first",), ("second",)])
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(runs, [("first",), ("second",)])
        finally:
            self._dispose_window(window)

    def test_deleted_object_runtime_error_is_swallowed_and_clears_gate(self):
        runs = []

        def body(_guarded, window, args, kwargs):
            runs.append(args)
            raise RuntimeError("Internal C++ object already deleted")

        guarded = self._make_guarded("testDeletedRefreshInFlight", body)
        window = QWidget()
        try:
            guarded(window, "first")
            self.assertEqual(runs, [("first",)])
            self.assertFalse(bool(window.property("testDeletedRefreshInFlight")))
            self.assertFalse(bool(window.property("testDeletedRefreshPending")))
            state = window._settings_refresh_guard_states["testDeletedRefreshInFlight"]
            self.assertIsNone(state.timer)
            self.assertFalse(state.pending)
        finally:
            self._dispose_window(window)

    def test_install_covers_all_scheduled_settings_callbacks(self):
        page = QWidget()
        try:
            install_settings_refresh_guard(page)
            self.assertTrue(page.property("settingsRefreshGuardInstalled"))
            expected = (
                (settings_common, "_normalize_ai", "settingsAiNormalizeInFlight"),
                (
                    settings_common,
                    "_refresh_mailbox_visuals",
                    "settingsMailboxRefreshInFlight",
                ),
                (
                    review_layout,
                    "_sync_seller_tooltips",
                    "reviewSellerTooltipSyncInFlight",
                ),
                (
                    settings_common,
                    "_polish_mailbox_actions",
                    "settingsMailboxActionsPolishInFlight",
                ),
                (
                    settings_common,
                    "_refresh_company_settings_page",
                    "settingsCompanyProfileRefreshInFlight",
                ),
                (
                    settings_common,
                    "_fit_mailbox_status_wrapping",
                    "settingsMailboxStatusWrapInFlight",
                ),
            )
            for module, name, gate_property in expected:
                guarded = getattr(module, name)
                self.assertTrue(
                    bool(getattr(guarded, "_settings_lifecycle_guard", False)),
                    name,
                )
                self.assertEqual(guarded._settings_gate_property, gate_property)
                self.assertEqual(
                    guarded._settings_pending_property,
                    _pending_property_for(gate_property),
                )

            # Re-installing is idempotent and does not double-wrap callbacks.
            installed = {
                name: getattr(module, name)
                for module, name, _gate in expected
            }
            install_settings_refresh_guard(page)
            for module, name, _gate in expected:
                self.assertIs(getattr(module, name), installed[name])
        finally:
            self._dispose_window(page)


if __name__ == "__main__":
    unittest.main()
