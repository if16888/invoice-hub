from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QBoxLayout, QLabel, QWidget

from scripts.invoice_fetch.gui import startup_lifecycle, startup_probe
from scripts.invoice_fetch.gui.hci_v1 import HciTaskCard, ResponsiveTaskCardRow


class StartupLifecycleOrderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_public_launcher_uses_first_paint_lifecycle_for_normal_desktop(self):
        source = Path("scripts/invoice_fetch/gui/__init__.py").read_text(encoding="utf-8")
        self.assertIn("start_first_paint_deferred_gui_app", source)
        self.assertNotIn("from .app import start_gui_app", source)

    def test_deferred_init_is_hard_gated_by_completed_first_paint(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._deferred_init
        )
        self.assertIn("if not self._startup_first_paint_seen", source)
        self.assertIn("return super()._deferred_init()", source)

    def test_first_paint_is_handled_and_timestamped_before_post_paint_work(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp.event
        )
        handled_at = source.index("handled = super().event(event)")
        paint_at = source.index("event.type() == QEvent.Paint")
        timestamp_at = source.index(
            "self._startup_first_paint_completed_at = time.monotonic()"
        )
        schedule_at = source.index(
            "QTimer.singleShot(0, self._run_post_paint_deferred_init)"
        )
        self.assertLess(handled_at, paint_at)
        self.assertLess(paint_at, timestamp_at)
        self.assertLess(timestamp_at, schedule_at)

    def test_hidden_pages_have_stable_lazy_stack_indices(self):
        specs = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._STARTUP_LAZY_PAGE_SPECS
        self.assertEqual(
            {key: spec[0] for key, spec in specs.items()},
            {
                "overview": 0,
                "imports": 2,
                "export": 3,
                "logs": 4,
                "settings": 5,
            },
        )
        self.assertNotIn("review", specs)

    def test_idle_warmup_order_prioritizes_high_value_business_pages(self):
        self.assertEqual(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._STARTUP_WARMUP_PAGE_ORDER,
            ("overview", "imports", "export", "logs"),
        )
        self.assertNotIn("settings", startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._STARTUP_WARMUP_PAGE_ORDER)

    def test_cold_navigation_paints_feedback_then_materializes_then_switches(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._switch_main_page
        )
        feedback_at = source.index("self._show_startup_loading_placeholder(page_key)")
        materialize_at = source.index("self._materialize_startup_page(page_key)")
        switch_at = source.index("result = super()._switch_main_page(")
        reflow_at = source.index("self._reflow_after_lazy_page_switch()")
        self.assertLess(feedback_at, materialize_at)
        self.assertLess(materialize_at, switch_at)
        self.assertLess(switch_at, reflow_at)

    def test_lazy_reflow_has_immediate_and_post_baseline_metrics_passes(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._reflow_after_lazy_page_switch
        )
        immediate_at = source.index("self._apply_workbench_metrics()")
        queued_at = source.index("QTimer.singleShot(0, self._apply_workbench_metrics)")
        self.assertLess(immediate_at, queued_at)

    def test_launch_preparation_precedes_reveal_data_and_first_paint(self):
        source = inspect.getsource(startup_lifecycle.reveal_startup_window)
        prepare_at = source.index("_prepare_launch_workspace(window)")
        load_at = source.index("InvoiceReviewApp._deferred_init(window)")
        settle_at = source.index("window._settle_launch_page()")
        show_at = source.index("window.show()")
        enable_at = source.index("window.setUpdatesEnabled(previous_updates_enabled)")
        repaint_at = source.index("window.repaint()")
        close_at = source.index("splash.close()")
        self.assertLess(prepare_at, load_at)
        self.assertLess(load_at, settle_at)
        self.assertLess(settle_at, show_at)
        self.assertLess(show_at, enable_at)
        self.assertLess(enable_at, repaint_at)
        self.assertLess(repaint_at, close_at)

    def test_post_paint_hook_only_warms_pages_after_preloaded_reveal(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._run_post_paint_deferred_init
        )
        loaded_at = source.index('if getattr(self, "_deferred_init_done", False):')
        warmup_at = source.index("self._schedule_startup_page_warmup()")
        self.assertLess(loaded_at, warmup_at)
        self.assertNotIn("super()._deferred_init()", source[:loaded_at])

    def test_launch_reflow_uses_metrics_and_review_width_controller(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._settle_launch_page
        )
        self.assertIn("self._apply_workbench_metrics()", source)
        self.assertIn('getattr(self, "_review_detail_width_controller", None)', source)
        self.assertIn("controller.schedule()", source)
        self.assertIn("QTimer.singleShot(0, self._apply_workbench_metrics)", source)

    def test_hidden_refreshes_are_invalidated_instead_of_touching_placeholders(self):
        for method_name, page_key, dirty_flag in (
            ("_refresh_overview_page", "overview", "overview_dirty"),
            ("_refresh_imports_page", "imports", "imports_dirty"),
            ("_refresh_settings_page", "settings", "settings_dirty"),
        ):
            source = inspect.getsource(
                getattr(startup_lifecycle.FirstPaintDeferredInvoiceReviewApp, method_name)
            )
            self.assertIn(f'_startup_page_is_deferred("{page_key}")', source)
            self.assertIn(f"self.{dirty_flag} = True", source)

    def test_warmup_yields_after_one_materialized_page(self):
        source = inspect.getsource(
            startup_lifecycle.FirstPaintDeferredInvoiceReviewApp._warm_next_startup_page
        )
        self.assertIn("for page_key in self._STARTUP_WARMUP_PAGE_ORDER", source)
        self.assertIn("self._materialize_startup_page(page_key)", source)
        self.assertIn("break", source)
        self.assertIn(
            "self._schedule_startup_page_warmup(self._STARTUP_WARMUP_GAP_MS)",
            source,
        )

    def test_reveal_disarms_legacy_show_after_load_before_showing_window(self):
        source = inspect.getsource(startup_lifecycle.reveal_startup_window)
        disarm_at = source.index("window._show_after_deferred_init = False")
        detach_splash_at = source.index("window.splash = None")
        show_at = source.index("window.show()")
        close_at = source.index("splash.close()")
        self.assertLess(disarm_at, show_at)
        self.assertLess(detach_splash_at, show_at)
        self.assertLess(show_at, close_at)

    def test_probe_installs_observer_before_revealing_main_window(self):
        source = inspect.getsource(startup_probe.start_first_paint_startup_probe)
        session_at = source.index("session.start()")
        reveal_at = source.index("reveal_startup_window(window, splash)")
        self.assertLess(session_at, reveal_at)

    def test_normal_and_probe_startup_share_same_window_class(self):
        build_source = inspect.getsource(startup_lifecycle.build_startup_window)
        probe_source = inspect.getsource(startup_probe.start_first_paint_startup_probe)
        class_name = "FirstPaintDeferredInvoiceReviewApp"
        self.assertIn(class_name, build_source)
        self.assertIn(class_name, probe_source)

    def test_export_migration_is_not_started_by_constructor_and_runs_with_initial_load(self):
        app_source = inspect.getsource(startup_lifecycle.InvoiceReviewApp.__init__)
        self.assertNotIn("self._start_export_migration()", app_source)
        deferred_source = inspect.getsource(startup_lifecycle.InvoiceReviewApp._deferred_init)
        self.assertIn("self._start_export_migration()", deferred_source)

    def test_workbench_metrics_avoids_redundant_unpolish_on_stable_state(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-metrics-polish-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                btn = window.workbench_nav_buttons.get("review")
                self.assertIsNotNone(btn)
                with patch.object(btn.style(), "unpolish") as mock_unpolish, \
                     patch.object(btn.style(), "polish") as mock_polish:
                    window._apply_workbench_metrics()
                    mock_unpolish.assert_not_called()
                    mock_polish.assert_not_called()
            finally:
                window.close()

    def test_export_migration_result_waits_for_reveal_and_user_modals(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-migration-notice-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                window._export_migration = SimpleNamespace(
                    attempted=True, failures=[], source_remains=False,
                    copied=1, conflicts=0, processed=1, total=1,
                    source=Path(td) / "old-exports", destination=Path(td) / "new-exports",
                )
                window.setProperty("startupSurfacePrepared", True)
                with patch("scripts.invoice_fetch.gui.app.QMessageBox.information") as information, \
                     patch("scripts.invoice_fetch.gui.app.QTimer.singleShot") as timer:
                    window._show_export_migration_result()
                    information.assert_not_called()
                    self.assertEqual(timer.call_args.args[0], 100)

                    window.setProperty("startupRevealCompleted", True)
                    window.show()
                    self.qt_app.processEvents()
                    with patch("scripts.invoice_fetch.gui.app.QApplication.activeModalWidget", return_value=object()):
                        window._show_export_migration_result()
                        information.assert_not_called()
                        self.assertEqual(timer.call_args.args[0], 250)
            finally:
                window.close()


class StartupLazyPageIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_placeholder_has_visible_feedback_for_cold_navigation(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-feedback-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                label = window.overview_page.findChild(QLabel, "StartupDeferredPageLabel")
                self.assertIsNotNone(label)
                self.assertIn("准备", label.text())
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_idle_warmup_builds_one_page_without_stealing_review_focus(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-warmup-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                self.assertIs(window.center_stack.currentWidget(), window.review_page)
                self.assertIn("overview", window._startup_lazy_placeholders)
                self.assertIn("imports", window._startup_lazy_placeholders)

                with patch.object(window, "_schedule_startup_page_warmup") as schedule:
                    window._warm_next_startup_page()

                self.assertNotIn("overview", window._startup_lazy_placeholders)
                self.assertIn("imports", window._startup_lazy_placeholders)
                self.assertIs(window.center_stack.currentWidget(), window.review_page)
                schedule.assert_called_once_with(window._STARTUP_WARMUP_GAP_MS)
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_responsive_task_cards_reflow_at_width_breakpoints(self):
        host = QWidget()
        row = ResponsiveTaskCardRow(host)
        cards = [
            HciTaskCard(f"task-{index}", f"任务 {index}", parent=row)
            for index in range(4)
        ]
        for card in cards:
            row.add_card(card)

        try:
            host.show()
            for width, expected_columns in ((1000, 4), (720, 2), (640, 1)):
                host.resize(width, 560)
                row.setGeometry(0, 0, width, 560)
                for _ in range(2):
                    self.qt_app.processEvents()

                self.assertEqual(row.column_count(), expected_columns)
                for card in cards:
                    top_left = card.mapTo(row, QPoint(0, 0))
                    bottom_right = card.mapTo(row, card.rect().bottomRight())
                    self.assertGreaterEqual(top_left.x(), 0)
                    self.assertGreaterEqual(top_left.y(), 0)
                    self.assertLessEqual(bottom_right.x() + 1, row.width())
                    self.assertLessEqual(bottom_right.y() + 1, row.height())
        finally:
            host.close()
            self.qt_app.processEvents()

    def test_deferred_overview_reflows_after_startup_resize_without_clipping(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-overview-geometry-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                window.resize(1150, 850)
                startup_lifecycle.reveal_startup_window(window, splash=None)
                for _ in range(6):
                    self.qt_app.processEvents()

                window._switch_main_page("overview")
                for _ in range(6):
                    self.qt_app.processEvents()

                self.assertIs(window.center_stack.currentWidget(), window.overview_page)
                row = window.hci_dashboard_task_cards_row
                cards = tuple(window.hci_dashboard_task_cards.values())
                self.assertEqual(len(cards), 4)

                for size in ((1150, 850), (1400, 900), (1150, 850)):
                    window.resize(*size)
                    for _ in range(3):
                        self.qt_app.processEvents()

                    page = window.overview_page
                    self.assertGreater(row.width(), 0)
                    self.assertLessEqual(row.geometry().right() + 1, page.width())
                    for card in cards:
                        top_left = card.mapTo(page, QPoint(0, 0))
                        bottom_right = card.mapTo(page, card.rect().bottomRight())
                        self.assertGreaterEqual(top_left.x(), 0)
                        self.assertGreaterEqual(top_left.y(), 0)
                        self.assertLessEqual(
                            bottom_right.x() + 1,
                            page.width(),
                            f"{card.objectName()}: page_width={page.width()} "
                            f"card_geometry={card.geometry()} row_geometry={row.geometry()}",
                        )
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_settings_page_is_built_on_first_navigation_without_index_drift(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-lazy-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                self.assertEqual(window.center_stack.count(), 6)
                self.assertIs(window.center_stack.currentWidget(), window.review_page)
                self.assertEqual(
                    window.settings_page.property("startupDeferredPage"),
                    "settings",
                )
                self.assertFalse(hasattr(window, "settings_tabs"))

                window._switch_main_page("settings")
                self.qt_app.processEvents()

                self.assertEqual(window.center_stack.count(), 6)
                self.assertEqual(window.center_stack.indexOf(window.settings_page), 5)
                self.assertIs(window.center_stack.currentWidget(), window.settings_page)
                self.assertTrue(hasattr(window, "settings_tabs"))
                self.assertNotIn("settings", window._startup_lazy_placeholders)
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_imports_first_navigation_reflows_without_window_resize(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-lazy-imports-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                # Keep this contract independent of the CI runner's physical
                # 1024x768 desktop. 1276x875 is the product viewport under test;
                # no native show/WM clamp is needed to verify the lazy-page
                # lifecycle. There is deliberately no resize between first
                # navigation and the responsive assertions below.
                window.resize(1276, 875)
                window._nav_collapsed_manual = True
                window._apply_workbench_metrics(1276, 875)

                self.assertEqual(
                    window.imports_page.property("startupDeferredPage"),
                    "imports",
                )
                window._switch_main_page("imports")
                for _ in range(4):
                    self.qt_app.processEvents()

                self.assertIs(window.center_stack.currentWidget(), window.imports_page)
                self.assertNotIn("imports", window._startup_lazy_placeholders)
                self.assertTrue(window._nav_compact)
                self.assertEqual(window.imports_shell_layout.direction(), QBoxLayout.TopToBottom)
                self.assertEqual(
                    window.import_source_card.body_layout.direction(),
                    QBoxLayout.LeftToRight,
                )
                # The builder starts with the legacy horizontal shell and a
                # narrow source body. Correct TopToBottom shell/LeftToRight
                # source rules prove first-navigation reflow ran without a
                # resize, independent of the hosted runner's screen width.
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_warmed_imports_still_reflows_when_first_opened_without_resize(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-warm-imports-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                window.resize(1276, 875)
                window._nav_collapsed_manual = True
                window._apply_workbench_metrics(1276, 875)
                with patch.object(window, "_schedule_startup_page_warmup"):
                    # Warm hidden pages in production priority order.
                    for expected in ("overview", "imports", "export", "logs"):
                        window._warm_next_startup_page()
                        self.assertNotIn(expected, window._startup_lazy_placeholders)
                # Expensive Settings setup stays behind the cold-navigation
                # placeholder rather than blocking a hidden warmup turn.
                self.assertIn("settings", window._startup_lazy_placeholders)
                self.assertFalse(hasattr(window, "settings_tabs"))
                self.assertIn("imports", window._startup_warmed_pages)

                window._switch_main_page("imports")
                # No processEvents or resize: the warmed page is fully settled
                # when the navigation call returns.
                self.assertIs(window.center_stack.currentWidget(), window.imports_page)
                self.assertTrue(window.imports_page.property("importBaselineApplied"))
                self.assertTrue(window.imports_page.property("hciV1ImportClosureApplied"))
                self.assertEqual(window.imports_shell_layout.direction(), QBoxLayout.TopToBottom)
                self.assertEqual(window.import_source_card.body_layout.direction(), QBoxLayout.LeftToRight)
                self.qt_app.processEvents()
                self.assertNotIn("imports", window._startup_warmed_pages)
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_warmed_hidden_page_refreshes_are_deferred_until_first_show(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-warm-refresh-") as td:
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                Path(td) / "startup.db",
                splash=None,
            )
            try:
                with patch.object(window, "_schedule_startup_page_warmup"):
                    window._warm_next_startup_page()
                self.assertNotIn("overview", window._startup_lazy_placeholders)
                self.assertIn("overview", window._visited_page_keys)
                with patch.object(window, "_collect_overview_metrics") as collect:
                    window._refresh_overview_page()
                    collect.assert_not_called()
                self.assertTrue(window.overview_dirty)
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_launch_review_reflows_after_real_first_paint_without_resize(self):
        with tempfile.TemporaryDirectory(prefix="invoice-hub-startup-review-geometry-") as td:
            from scripts.invoice_fetch.db import InvoiceDB

            db_path = Path(td) / "startup.db"
            with InvoiceDB(db_path) as db:
                db.insert_invoice({
                    "invoice_number": "STARTUP-001",
                    "invoice_date": "2026-10-18",
                    "total_amount": "10.00",
                    "seller_name": "Synthetic Seller",
                    "buyer_name": "Synthetic Buyer",
                    "review_status": "to_review",
                })
            window = startup_lifecycle.FirstPaintDeferredInvoiceReviewApp(
                db_path,
                splash=None,
            )
            try:
                window.resize(1700, 900)
                startup_lifecycle.reveal_startup_window(window, splash=None)
                # The very first visible frame is already the canonical review
                # workbench: no legacy status colours, empty table placeholder
                # or unpolished header icons before queued timers run.
                self.assertTrue(window._startup_first_paint_seen)
                self.assertTrue(window._deferred_init_done)
                self.assertEqual(window.center_stack.currentIndex(), 1)
                self.assertEqual(window.table.rowCount(), 1)
                self.assertTrue(window.property("designBaselineV1Applied"))
                self.assertTrue(window.review_page.property("reviewBaselinePipelineApplied"))
                self.assertTrue(window.review_page.property("reviewHciPipelineApplied"))
                self.assertEqual(window.workbench_nav.property("visualLanguage"), "design-v1.1")
                header = window.table.horizontalHeader()
                for column in range(window.table.columnCount()):
                    self.assertFalse(window.table.horizontalHeaderItem(column).icon().isNull())
                self.assertEqual(window.workbench_nav_buttons["review"].isChecked(), True)
                self.assertEqual(window.statusBar().currentMessage(), "")
                first_widths = [window.table.columnWidth(column) for column in range(window.table.columnCount())]
                window._show_overlay_toolbar()
                self.assertTrue(window.overlay_toolbar.isHidden())
                for _ in range(6):
                    self.qt_app.processEvents()

                self.assertIs(window.center_stack.currentWidget(), window.review_page)
                self.assertEqual(
                    [window.table.columnWidth(column) for column in range(window.table.columnCount())],
                    first_widths,
                )
                usable = (
                    window.main_splitter.width()
                    - window.main_splitter.handleWidth() * (window.main_splitter.count() - 1)
                )
                sizes = window.main_splitter.sizes()
                self.assertEqual(len(sizes), 2)
                self.assertLessEqual(abs(sum(sizes) - usable), 2)
                self.assertGreaterEqual(sizes[0], 720)
                # P1-4: the elastic detail pane now starts at 320px.
                self.assertGreaterEqual(sizes[1], 294)
                self.assertLessEqual(sizes[1], 520)
            finally:
                window.close()
                self.qt_app.processEvents()

    def test_splash_chinese_status_uses_cjk_family_before_fallback(self):
        from scripts.invoice_fetch.gui.app import StartupSplash

        splash = StartupSplash()
        try:
            families = splash.status_label.font().families()
            self.assertEqual(families[0], "Microsoft YaHei UI")
            self.assertIn("Microsoft YaHei", families)
            self.assertNotEqual(families[0], "Segoe UI")
        finally:
            splash.close()

    def test_splash_show_message_skips_process_events_when_hidden(self):
        from scripts.invoice_fetch.gui.app import StartupSplash
        splash = StartupSplash()
        try:
            self.assertFalse(splash.isVisible())
            with patch.object(QApplication, "processEvents") as mock_pe:
                splash.show_message("test", 10)
                mock_pe.assert_not_called()
        finally:
            splash.close()


if __name__ == "__main__":
    unittest.main()
