"""Opt-in dark palette for the Qt shell.

P2-17: the product keeps one QSS source (styles.build_canonical_application_stylesheet)
and derives a dark rendering from the same literals. Opt in with
INVOICE_HUB_THEME=dark or the 外观 setting in 安全与隐私 (persisted in the
workbench settings); the light path is unchanged.
"""

from __future__ import annotations

import os
import re

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette

from .design_tokens import DESIGN_V1_COLORS, DESKTOP_DARK_COLORS

DARK_COLOR_MAP = {
    "#374151": "#CBCBD3",
    "#4B5563": "#CBCBD3",
    "#334155": "#CBCBD3",
    "#475569": "#CBCBD3",
    "#64748B": "#B0B0BA",
    "#6B7280": "#B0B0BA",
    "#94A3B8": "#A4A4AE",
    "#6E6E76": "#A4A4AE",
    "#F5F5F7": "#151518",
    "#F0F0F3": "#26262C",
    "#EAEAEF": "#202026",
    "#EFEFF2": "#202024",
    "#DCDCE1": "#414147",
    "#DDE8F7": "#253C59",
    "#EAF2FC": "#233750",
    "#E2E2E7": "#3A3A42",
    "#E8E8ED": "#32323A",
    "#C7C7CE": "#5C5C65",
    "#1D1D1F": "#F1F1F4",
    "#55555D": "#CBCBD3",
    "#63636A": "#B0B0BA",
    "#0066CC": "#80B8FF",
    "#0055AD": "#9AC7FF",
    "#B8D2EF": "#41648F",
    "#F6F8FB": "#0F1115",
    "#F1F5F9": "#0F1115",
    "#EDF2F8": "#131923",
    "#D7E5FB": "#263D60",
    "#CBD5E1": "#3A4250",
    "#E2E8F0": "#2A3038",
    "#182230": "#E6E8EB",
    "#101828": "#E6E8EB",
    "#16803C": "#53CE83",
    "#15803D": "#72DC9A",
    "#067647": "#53CE83",
    "#ABEFC6": "#245C3C",
    "#B54708": "#FFC078",
    "#D97706": "#FFD29C",
    "#FED7AA": "#71501D",
    "#B42318": "#FF9186",
    "#DC2626": "#FFA49B",
    "#B91C1C": "#FF9186",
    "#FCA5A5": "#743833",
    "#F7F8FA": "#0F1115",
    "#FFFFFF": "#161A20",
    "#F8FAFC": "#1B2027",
    "#F2F4F7": "#1F252E",
    "#EFF6FF": "#1E293B",
    "#EEF2F6": "#1B2027",
    "#E5E5EA": "#2A3038",
    "#E5EAF2": "#2A3038",
    "#E4E7EC": "#2A3038",
    "#E5E7EB": "#2A3038",
    "#D0D5DD": "#3A4250",
    "#98A2B3": "#6B7687",
    "#667085": "#98A2B3",
    "#475467": "#B4BDCB",
    "#344054": "#CBD5E1",
    "#172033": "#E6E8EB",
    "#111827": "#E6E8EB",
    "#2563EB": "#5B9BFF",
    "#1D4ED8": "#7BB0FF",
    "#BFDBFE": "#2B4C7E",
    "#FEF3F2": "#3B1D1D",
    "#FFFAEB": "#3A2E12",
    "#ECFDF3": "#123527",
    **DESKTOP_DARK_COLORS,
}


def theme_override() -> str:
    return os.environ.get("INVOICE_HUB_THEME", "").strip().lower()


def prefers_dark() -> bool:
    """Dark theme is currently opt-in; system detection is behind the same env."""
    override = theme_override()
    if override in {"dark", "light"}:
        return override == "dark"
    return False


def _stored_dark() -> bool | None:
    """User theme choice persisted from the settings UI, if any."""
    try:
        from .workbench_settings import workbench_settings

        settings = workbench_settings()
        if settings.contains("theme/dark"):
            return bool(settings.value("theme/dark", False, type=bool))
    except Exception:
        return None
    return None


def initial_dark() -> bool:
    """Startup theme: explicit UI choice wins, then the env opt-in."""
    stored = _stored_dark()
    return stored if stored is not None else prefers_dark()


# Runtime override set by set_app_theme; None means "follow env/persisted".
_DARK_ACTIVE: bool | None = None


def _dark_active() -> bool:
    if _DARK_ACTIVE is not None:
        return _DARK_ACTIVE
    return initial_dark()


def dark_active() -> bool:
    """Return the currently effective theme, including runtime/settings choices."""
    return _dark_active()


def dark_stylesheet(base: str) -> str:
    """Map the canonical light stylesheet literals onto dark surfaces."""
    # One pass also handles lowercase local QSS without remapping a replacement.
    themed = re.sub(r"#[0-9a-fA-F]{6}\b", lambda match: DARK_COLOR_MAP.get(
        match.group().upper(), match.group()), base)
    # Runtime toggles reuse the cached light stylesheet, whose QSS image URLs
    # still point at light-only chevron/check assets; swap those filenames too.
    return (
        themed.replace("chevron_down.svg", "chevron_down_dark.svg")
        .replace("chevron_up.svg", "chevron_up_dark.svg")
        .replace("checkbox_checked.svg", "checkbox_checked_dark.svg")
        .replace("checkbox_partial.svg", "checkbox_partial_dark.svg")
    )


_DARK_ASSET_TO_LIGHT = (
    ("chevron_down_dark.svg", "chevron_down.svg"),
    ("chevron_up_dark.svg", "chevron_up.svg"),
    ("checkbox_checked_dark.svg", "checkbox_checked.svg"),
    ("checkbox_partial_dark.svg", "checkbox_partial.svg"),
)


def _light_stylesheet_snapshot(source: str) -> str:
    """Return the light-theme equivalent of QSS captured while dark is active.

    The canonical builder consults ``dark_active()`` for QSS image asset names,
    so a canonical stylesheet assembled during dark startup embeds dark-only
    icon URLs.  Reversing those names keeps the saved light snapshot equal to
    what a light startup would build; ``dark_stylesheet`` reapplies them.
    """
    light = source
    for dark_name, light_name in _DARK_ASSET_TO_LIGHT:
        light = light.replace(dark_name, light_name)
    return light


def _set_widget_stylesheet(widget, stylesheet: str) -> None:
    """Assign widget QSS without letting our own StyleChange recurse."""
    if widget.styleSheet() == stylesheet:
        return
    widget._dark_style_busy = True
    try:
        widget.setStyleSheet(stylesheet)
    finally:
        widget._dark_style_busy = False


def _reconcile_widget_stylesheet(widget, source: str) -> tuple[str | None, str | None, str]:
    """Update a widget's light/dark snapshots for ``source`` while dark is active.

    Returns ``(light_snapshot, dark_snapshot, themed_qss)``.  A source that
    extends the previous dark QSS is an append made while dark (for example the
    Settings token rules or entity-list rules): its suffix advances the saved
    light copy and is darkified for the live copy.  Any other non-empty source
    is a full replacement, so it becomes the new light snapshot.  An empty
    source clears tracked snapshots when the widget previously had a dark
    stylesheet.
    """
    previous_light = getattr(widget, "_ih_light_qss", None)
    previous_dark = getattr(widget, "_dark_applied_qss", None)
    if not source:
        if previous_dark:
            widget._ih_light_qss = ""
            widget._dark_applied_qss = ""
            return "", "", ""
        return previous_light, previous_dark, ""
    if previous_dark and source == previous_dark:
        return previous_light, previous_dark, previous_dark
    if previous_dark and source.startswith(previous_dark):
        appended = _light_stylesheet_snapshot(source[len(previous_dark):])
        light = (previous_light or "") + appended
        themed = previous_dark + dark_stylesheet(appended)
    else:
        light = _light_stylesheet_snapshot(source)
        themed = dark_stylesheet(light)
    widget._ih_light_qss = light
    widget._dark_applied_qss = themed
    return light, themed, themed


class _DarkStyleFilter(QObject):
    """Theme local and lazily constructed QSS, including baseline reapplications."""

    def eventFilter(self, widget, event):
        if event.type() in (QEvent.Polish, QEvent.StyleChange) and _dark_active():
            self.apply(widget)
        return False

    def apply(self, widget):
        from PySide6.QtWidgets import QWidget

        if not isinstance(widget, QWidget) or getattr(widget, "_dark_style_busy", False):
            return
        source = widget.styleSheet()
        if source == getattr(widget, "_dark_applied_qss", None):
            return
        _light, _dark, themed = _reconcile_widget_stylesheet(widget, source)
        if themed != source:
            _set_widget_stylesheet(widget, themed)


def append_widget_stylesheet(widget, fragment: str) -> None:
    """Append a light QSS fragment while keeping dark snapshots synchronized.

    ``setStyleSheet(widget.styleSheet() + fragment)`` is unsafe during dark:
    the live stylesheet is the dark-applied copy, so a later switch to light
    would replay only the pre-append snapshot.  Theme hooks that append rules
    (the Settings token contract) call this helper instead, so both snapshots
    advance immediately even before Qt delivers a StyleChange event.
    """
    if widget is None or not fragment:
        return
    if not _dark_active():
        widget.setStyleSheet(widget.styleSheet() + fragment)
        return
    source = widget.styleSheet()
    light, dark, themed = _reconcile_widget_stylesheet(widget, source)
    if themed != source:
        _set_widget_stylesheet(widget, themed)
    appended = _light_stylesheet_snapshot(fragment)
    if not light:
        light = appended
        dark = dark_stylesheet(appended)
    else:
        light = light + appended
        dark = (dark or "") + dark_stylesheet(appended)
    widget._ih_light_qss = light
    widget._dark_applied_qss = dark
    _set_widget_stylesheet(widget, dark)



def dark_palette() -> QPalette:
    palette = QPalette()
    roles = {
        QPalette.Window: "page",
        QPalette.WindowText: "text",
        QPalette.Base: "surface",
        QPalette.AlternateBase: "surface_secondary",
        QPalette.Text: "text",
        QPalette.Button: "surface_secondary",
        QPalette.ButtonText: "text",
        QPalette.Highlight: "selected",
        QPalette.HighlightedText: "selected_text",
        QPalette.ToolTipBase: "surface_secondary",
        QPalette.ToolTipText: "text",
        QPalette.PlaceholderText: "placeholder",
    }
    for role, token in roles.items():
        palette.setColor(role, QColor(DESKTOP_DARK_COLORS[DESIGN_V1_COLORS[token]]))
    return palette


def _reconcile_app_stylesheet(app) -> tuple[str, str]:
    """Track the application-level stylesheet across dark/light switches.

    The application QSS is usually empty (the canonical sheet lives on the
    main window), but tests and host integrations may install one.  Keep the
    same latest-light plus appended-rules semantics as widgets.
    """
    base = app.property("_ih_base_stylesheet")
    current = app.styleSheet()
    dark_snapshot = getattr(app, "_dark_applied_qss", None)
    if base is None:
        base = _light_stylesheet_snapshot(current)
    elif dark_snapshot is not None and current == dark_snapshot:
        pass
    elif dark_snapshot and current.startswith(dark_snapshot):
        appended = _light_stylesheet_snapshot(current[len(dark_snapshot):])
        base = base + appended
    elif current != base:
        base = _light_stylesheet_snapshot(current)
    themed = dark_stylesheet(base) if base else ""
    app.setProperty("_ih_base_stylesheet", base)
    app._ih_light_qss = base
    if themed or hasattr(app, "_dark_applied_qss"):
        app._dark_applied_qss = themed
    return base, themed


def set_app_theme(app, dark: bool) -> bool:
    """Apply light/dark at runtime; returns True when dark is active.

    Darkening installs the per-widget style filter (which then themes
    lazily constructed QSS on polish) and sweeps existing widgets.
    Lightening reconciles any pending dark-time stylesheet updates, restores
    each widget's latest light snapshot and the original application
    stylesheet/palette.
    """
    global _DARK_ACTIVE
    was_dark = _DARK_ACTIVE is True
    if app is not None and app.property("_ih_dark") is not None:
        was_dark = bool(app.property("_ih_dark"))
    _DARK_ACTIVE = bool(dark)
    if app is None:
        return bool(dark)
    from PySide6.QtWidgets import QWidget

    base, themed_app = _reconcile_app_stylesheet(app)
    base_palette = app.property("_ih_base_palette")
    if base_palette is None:
        base_palette = QPalette(app.palette())
        app.setProperty("_ih_base_palette", base_palette)
    elif dark and not was_dark:
        # Returning from light: remember the palette the UI is leaving.
        base_palette = QPalette(app.palette())
        app.setProperty("_ih_base_palette", base_palette)
    app.setProperty("_ih_dark", bool(dark))

    windows = [
        (window, (window, *window.findChildren(QWidget)))
        for window in app.topLevelWidgets()
    ]
    if not dark:
        # Capture stylesheet changes made while dark that have not reached the
        # event filter yet (for example a synchronous settings pipeline
        # followed immediately by a theme switch) before restoring light.
        if was_dark:
            for _window, widgets in windows:
                for widget in widgets:
                    if getattr(widget, "_dark_style_busy", False):
                        continue
                    source = widget.styleSheet()
                    if source != getattr(widget, "_dark_applied_qss", None):
                        _reconcile_widget_stylesheet(widget, source)
        if app.styleSheet() != base:
            app.setStyleSheet(base)
        if base_palette is not None:
            app.setPalette(base_palette)
        if was_dark:
            for _window, widgets in windows:
                for widget in widgets:
                    original = getattr(widget, "_ih_light_qss", None)
                    if original is not None and widget.styleSheet() != original:
                        _set_widget_stylesheet(widget, original)
        return False

    style_filter = getattr(app, "_invoice_hub_dark_style_filter", None)
    if style_filter is None:
        style_filter = _DarkStyleFilter(app)
        app._invoice_hub_dark_style_filter = style_filter
        app.installEventFilter(style_filter)
    if app.styleSheet() != themed_app:
        app.setStyleSheet(themed_app)
    app.setPalette(dark_palette())
    for _window, widgets in windows:
        for widget in widgets:
            style_filter.apply(widget)
    return True


def is_dark(app) -> bool:
    if app is None:
        return initial_dark()
    return bool(app.property("_ih_dark"))


def apply_app_theme(app) -> bool:
    """Apply the startup theme; returns True when dark is active."""
    if app is None:
        return False
    return set_app_theme(app, initial_dark())


__all__ = [
    "DARK_COLOR_MAP",
    "apply_app_theme",
    "append_widget_stylesheet",
    "dark_active",
    "set_app_theme",
    "is_dark",
    "initial_dark",
    "dark_palette",
    "dark_stylesheet",
    "prefers_dark",
    "theme_override",
]
