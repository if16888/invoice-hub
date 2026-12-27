# -*- coding: utf-8 -*-
"""Desktop startup lifecycle boundary.

Reveal the review workbench only after its visible styling, review/HCI layout
passes, initial data and the first row selection have settled. The splash stays
up during that preparation, so users never see the legacy pre-migration widgets
or an empty-state frame for a populated database.

Non-visible business pages remain lazy: they are materialized one at a time
during idle turns after the first paint, or synchronously on first navigation
if the user gets there first.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from .app import InvoiceReviewApp, StartupSplash
from .high_dpi import configure_high_dpi_platform


class FirstPaintDeferredInvoiceReviewApp(InvoiceReviewApp):
    """Keep only the launch-visible review workbench on the first-paint path."""

    _STARTUP_LAZY_PAGE_SPECS = {
        "overview": (0, "_build_overview_page_view", ("overview_page", "dashboard_page")),
        "imports": (2, "_build_imports_page_view", ("imports_page", "import_center_page")),
        "export": (3, "_build_export_page_view", ("export_page",)),
        "logs": (4, "_build_logs_page_view", ("logs_page", "audit_log_page")),
        "settings": (5, "_build_settings_page_view", ("settings_page",)),
    }
    _STARTUP_WARMUP_PAGE_ORDER = (
        "overview",
        "imports",
        "export",
        "logs",
    )
    _STARTUP_WARMUP_INITIAL_DELAY_MS = 650
    _STARTUP_WARMUP_GAP_MS = 450
    _STARTUP_WARMUP_NAVIGATION_QUIET_MS = 500

    def __init__(self, *args, **kwargs):
        self._startup_first_paint_seen = False
        self._startup_first_paint_completed_at: float | None = None
        self._startup_post_paint_load_scheduled = False
        self._startup_defer_hidden_pages = True
        self._startup_lazy_placeholders: dict[str, QWidget] = {}
        self._startup_page_materializing: set[str] = set()
        self._startup_warmed_pages: set[str] = set()
        self._startup_warmup_scheduled = False
        self._startup_last_navigation_at = 0.0
        super().__init__(*args, **kwargs)
        # Scan presentation is window-level and must exist before the lazy
        # Imports page is materialized: a sync started or completed from the
        # review/dashboard controls must not lose its active or terminal state
        # when Imports is built for the first time.
        from .hci_v1 import install_scan_presentation

        install_scan_presentation(self)

    def _startup_placeholder(self, page_key: str) -> QWidget:
        """Return a cheap, user-visible placeholder with a stable stack index."""
        placeholder = QWidget()
        placeholder.setObjectName(f"StartupDeferredPage_{page_key}")
        placeholder.setProperty("startupDeferredPage", page_key)

        layout = QVBoxLayout(placeholder)
        layout.setContentsMargins(24, 24, 24, 24)
        label = QLabel("正在准备页面…", placeholder)
        label.setObjectName("StartupDeferredPageLabel")
        label.setAlignment(Qt.AlignCenter)
        layout.addWidget(label)

        self._startup_lazy_placeholders[page_key] = placeholder
        return placeholder

    def _build_overview_page_view(self):
        if self._startup_defer_hidden_pages:
            return self._startup_placeholder("overview")
        return super()._build_overview_page_view()

    def _build_imports_page_view(self):
        if self._startup_defer_hidden_pages:
            return self._startup_placeholder("imports")
        return super()._build_imports_page_view()

    def _build_export_page_view(self):
        if self._startup_defer_hidden_pages:
            return self._startup_placeholder("export")
        return super()._build_export_page_view()

    def _build_logs_page_view(self):
        if self._startup_defer_hidden_pages:
            return self._startup_placeholder("logs")
        return super()._build_logs_page_view()

    def _build_settings_page_view(self):
        if self._startup_defer_hidden_pages:
            return self._startup_placeholder("settings")
        return super()._build_settings_page_view()

    def _startup_page_is_deferred(self, page_key: str) -> bool:
        return page_key in self._startup_lazy_placeholders

    def _materialize_startup_page(self, page_key: str) -> None:
        """Build one deferred business page without changing the visible page."""
        spec = self._STARTUP_LAZY_PAGE_SPECS.get(page_key)
        placeholder = self._startup_lazy_placeholders.get(page_key)
        if spec is None or placeholder is None or page_key in self._startup_page_materializing:
            return
        if not hasattr(self, "center_stack") or self.center_stack is None:
            return

        index, builder_name, aliases = spec
        self._startup_page_materializing.add(page_key)
        try:
            # Call the base builder directly so the startup override does not
            # hand back another placeholder during first-use materialization.
            builder = getattr(super(), builder_name)
            page = builder()

            current_widget = self.center_stack.currentWidget()
            self.center_stack.removeWidget(placeholder)
            self.center_stack.insertWidget(index, page)
            for alias in aliases:
                setattr(self, alias, page)
            self._startup_lazy_placeholders.pop(page_key, None)
            self._startup_warmed_pages.add(page_key)
            # A warmed page is materialized but not necessarily visited. Treat
            # it as visited for hidden-refresh deferral so review actions do not
            # rebuild invisible pages before their first real navigation.
            self._visited_page_keys.add(page_key)
            placeholder.deleteLater()
            _settle_materialized_page(self, page_key, page)

            # Idle warmup must never steal focus from the page the user is
            # currently viewing. First-navigation materialization is followed
            # immediately by the normal switch below.
            if current_widget is not None and current_widget is not placeholder:
                self.center_stack.setCurrentWidget(current_widget)

            observer = getattr(self, "_performance_paint_observer", None)
            if observer is not None and page_key in {"overview", "imports"}:
                observer.observe(page_key, page)
        finally:
            self._startup_page_materializing.discard(page_key)

    def _schedule_startup_page_warmup(self, delay_ms: int | None = None) -> None:
        """Queue one hidden-page warmup turn after startup or user navigation."""
        if getattr(self, "_shutdown_requested", False):
            return
        if not self._startup_lazy_placeholders or self._startup_warmup_scheduled:
            return
        delay = (
            self._STARTUP_WARMUP_INITIAL_DELAY_MS
            if delay_ms is None
            else max(0, int(delay_ms))
        )
        self._startup_warmup_scheduled = True
        QTimer.singleShot(delay, self._warm_next_startup_page)

    def _warm_next_startup_page(self) -> None:
        """Materialize at most one hidden page, then yield to the event loop."""
        self._startup_warmup_scheduled = False
        if getattr(self, "_shutdown_requested", False):
            return
        if not self._startup_lazy_placeholders:
            return

        # Do not start a hidden-page build while a dialog/popup owns the UI or
        # immediately after the user navigated. Requeue instead of competing
        # with visible interaction.
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            self._schedule_startup_page_warmup(self._STARTUP_WARMUP_GAP_MS)
            return
        if self._startup_last_navigation_at:
            quiet_ms = (time.monotonic() - self._startup_last_navigation_at) * 1000.0
            if quiet_ms < self._STARTUP_WARMUP_NAVIGATION_QUIET_MS:
                self._schedule_startup_page_warmup(
                    max(
                        self._STARTUP_WARMUP_GAP_MS,
                        int(self._STARTUP_WARMUP_NAVIGATION_QUIET_MS - quiet_ms),
                    )
                )
                return

        for page_key in self._STARTUP_WARMUP_PAGE_ORDER:
            if self._startup_page_is_deferred(page_key):
                self._materialize_startup_page(page_key)
                break

        if self._startup_lazy_placeholders:
            self._schedule_startup_page_warmup(self._STARTUP_WARMUP_GAP_MS)

    def _show_startup_loading_placeholder(self, page_key: str) -> None:
        """Paint immediate feedback before an unavoidable cold-page build."""
        placeholder = self._startup_lazy_placeholders.get(page_key)
        if placeholder is None or not hasattr(self, "center_stack"):
            return
        self.center_stack.setCurrentWidget(placeholder)
        # repaint() is synchronous, so the user sees feedback before the Qt
        # widget tree is constructed on the GUI thread.
        placeholder.repaint()

    def _reflow_after_lazy_page_switch(self) -> None:
        """Apply responsive geometry after a materialized page becomes current."""
        self._apply_workbench_metrics()
        # Page builders intentionally queue baseline/HCI normalization with
        # zero-delay timers. Run one final metrics pass after those callbacks so
        # first navigation has the same geometry as a later native resize.
        QTimer.singleShot(0, self._apply_workbench_metrics)

    def _settle_launch_page(self) -> None:
        """Settle launch geometry and selection before the first visible paint."""
        self._apply_workbench_metrics()
        controller = getattr(self, "_review_detail_width_controller", None)
        if controller is not None:
            controller.schedule()
        # Some review baseline callbacks are also zero-delay. A final queued
        # metrics pass makes the launch state converge to the same geometry as
        # a later native resize without moving any work back before first paint.
        QTimer.singleShot(0, self._apply_workbench_metrics)

    def _switch_main_page(
        self,
        page_key: str,
        sub_tab: int = 0,
        *,
        preserve_review_scope: bool = False,
    ) -> None:
        self._startup_last_navigation_at = time.monotonic()
        was_deferred = self._startup_page_is_deferred(page_key)
        needs_first_show_settle = was_deferred or page_key in self._startup_warmed_pages
        if was_deferred:
            self._show_startup_loading_placeholder(page_key)
            self._materialize_startup_page(page_key)
        result = super()._switch_main_page(
            page_key,
            sub_tab=sub_tab,
            preserve_review_scope=preserve_review_scope,
        )
        if needs_first_show_settle:
            self._reflow_after_lazy_page_switch()
            # Drain zero-delay layout/HCI callbacks while the navigation
            # placeholder still owns the screen. sendPostedEvents does not
            # deliver new OS input, so a user click cannot re-enter navigation.
            for _ in range(4):
                QCoreApplication.sendPostedEvents()
                self._apply_workbench_metrics()
        self._startup_warmed_pages.discard(page_key)
        self._schedule_startup_page_warmup(self._STARTUP_WARMUP_GAP_MS)
        return result

    def _refresh_overview_page(self) -> None:
        if self._startup_page_is_deferred("overview"):
            self.overview_dirty = True
            return
        return super()._refresh_overview_page()

    def _refresh_imports_page(self) -> None:
        if self._startup_page_is_deferred("imports") or (
            "imports" in self._startup_warmed_pages
            and getattr(self, "center_stack", None) is not None
            and self.center_stack.currentIndex() != 2
        ):
            self.imports_dirty = True
            return
        return super()._refresh_imports_page()

    def _refresh_settings_page(self) -> None:
        if self._startup_page_is_deferred("settings"):
            self.settings_dirty = True
            return
        return super()._refresh_settings_page()

    def _deferred_init(self):
        """Preserve the original data load verbatim, but never before first paint."""
        if not self._startup_first_paint_seen:
            return
        return super()._deferred_init()

    def event(self, event):
        """Capture the completed first Paint before scheduling post-paint work."""
        handled = super().event(event)
        if (
            event.type() == QEvent.Paint
            and self.isVisible()
            and not self._startup_first_paint_seen
        ):
            self._startup_first_paint_seen = True
            # This timestamp is captured synchronously after QWidget has
            # handled the Paint event. The release probe reads this exact
            # boundary instead of timing a later event-loop callback.
            self._startup_first_paint_completed_at = time.monotonic()
            if not self._startup_post_paint_load_scheduled:
                self._startup_post_paint_load_scheduled = True
                QTimer.singleShot(0, self._run_post_paint_deferred_init)
        return handled

    def _run_post_paint_deferred_init(self) -> None:
        self._startup_post_paint_load_scheduled = False
        if getattr(self, "_shutdown_requested", False):
            return
        if getattr(self, "_deferred_init_done", False):
            # Normal startup loaded the first page while the splash was still
            # covering the hidden window. Only hidden-page warmup remains.
            self._schedule_startup_page_warmup()
            return
        self._settle_launch_page()
        super()._deferred_init()
        self._schedule_startup_page_warmup()


def build_startup_window(db_path: Path, splash: StartupSplash | None):
    """Construct the launch-visible workbench and defer hidden business pages."""
    return FirstPaintDeferredInvoiceReviewApp(
        db_path,
        splash=splash,
        startup_probe=False,
    )


def _prepare_launch_workspace(window: FirstPaintDeferredInvoiceReviewApp) -> None:
    """Apply every visible review transformation while the window is hidden."""
    if window.property("startupSurfacePrepared"):
        return
    from .hci_v1 import install_scan_presentation
    from .page_layouts import apply_sidebar_visual_language
    from .review_layout import apply_review_baseline_pipeline, apply_review_hci_pipeline
    from .styles import apply_global_design_baseline

    page = window.review_page
    install_scan_presentation(window)
    apply_global_design_baseline(page)
    apply_sidebar_visual_language(window)
    apply_review_baseline_pipeline(page)
    apply_review_hci_pipeline(page)
    window.setProperty("startupSurfacePrepared", True)


def _settle_materialized_page(window, page_key: str, page: QWidget) -> None:
    """Apply a lazy page's queued normalization now, before it can be shown.

    The page builders schedule baseline/HCI closure with zero-delay timers.
    Waiting for those after switching exposes the same raw legacy layout that
    the launch path used to show. Run the owning stages synchronously while the
    page is still covered by the navigation placeholder or a hidden warmup.
    """
    from .hci_v1 import (
        apply_dashboard_hci_closure,
        apply_dashboard_hci_v1,
        apply_task_flow_hci_closure,
        apply_task_flow_hci_v1,
    )
    from .page_layouts import (
        apply_dashboard_baseline,
        apply_settings_baseline_pipeline,
        apply_task_flow_baseline,
    )
    from .review_queue_semantics import apply_import_review_scope_semantics

    if page_key == "overview":
        apply_dashboard_baseline(page)
        apply_dashboard_hci_v1(page)
        apply_dashboard_hci_closure(page)
    elif page_key in {"imports", "export"}:
        apply_task_flow_baseline(page)
        apply_task_flow_hci_v1(page)
        apply_task_flow_hci_closure(page)
        if page_key == "imports":
            apply_import_review_scope_semantics(page)
    elif page_key == "settings":
        apply_settings_baseline_pipeline(page)
    elif page_key == "logs":
        # The shared log editor is mounted lazily. Reparent and polish it now
        # so the logs page cannot paint its header with a blank body first.
        window._mount_log_widget("page")
        log_widget = getattr(window, "txt_log", None)
        if log_widget is not None:
            log_widget.ensurePolished()
            log_widget.show()

    page.ensurePolished()
    layout = page.layout()
    if layout is not None:
        layout.activate()


def reveal_startup_window(
    window: FirstPaintDeferredInvoiceReviewApp,
    splash: StartupSplash | None,
) -> None:
    """Paint one settled launch page; never expose legacy or empty pre-init UI."""
    # InvoiceReviewApp historically kept the window hidden until
    # ``_deferred_init`` finished. This startup boundary owns visibility now.
    window._show_after_deferred_init = False
    window.splash = None
    previous_updates_enabled = window.updatesEnabled()
    try:
        if not window.property("startupSurfacePrepared"):
            window.setUpdatesEnabled(False)
            _prepare_launch_workspace(window)
            if splash is not None:
                splash.show_message("正在准备审核工作台...", 75)
            if not getattr(window, "_deferred_init_done", False):
                # Load the first page synchronously while hidden. The legacy
                # override above continues to block implicit loading, so this
                # explicit call owns the reveal boundary.
                InvoiceReviewApp._deferred_init(window)
            window._settle_launch_page()
            for _ in range(3):
                QApplication.processEvents()
            # Show with painting suppressed so native geometry can settle.
            window.show()
            for _ in range(3):
                QApplication.processEvents()
            window._settle_launch_page()
            for _ in range(3):
                QApplication.processEvents()
        elif not window.isVisible():
            window.show()
    except Exception:
        window.setUpdatesEnabled(previous_updates_enabled)
        raise

    # Re-enable painting only after layout/selection have converged, then force
    # that final frame before dismissing the splash.
    window.setUpdatesEnabled(previous_updates_enabled)
    QApplication.processEvents()
    window.repaint()
    QApplication.processEvents()
    window.setProperty("startupRevealCompleted", True)
    if splash is not None:
        splash.close()


def start_first_paint_deferred_gui_app(
    db_path: Path,
    *,
    app_init_ms: int = 0,
) -> None:
    """Run normal desktop startup with non-visible work outside first paint."""
    # Kept in the public launcher signature because import time is measured by
    # the release probe path. Normal interactive startup does not emit it.
    _ = app_init_ms
    configure_high_dpi_platform()
    app = QApplication(sys.argv)
    from .i18n import install_chinese_translations
    install_chinese_translations(app)
    splash = StartupSplash()
    splash.show()
    splash.show_message("正在启动 Invoice Hub...", 15)

    window = build_startup_window(db_path, splash)
    reveal_startup_window(window, splash)
    sys.exit(app.exec())
