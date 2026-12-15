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
        if not source or source == getattr(widget, "_dark_applied_qss", None):
            return
        # Remember the pre-theme original so a later runtime switch back to
        # light can restore it exactly (the color map is many-to-one).
        if not hasattr(widget, "_ih_light_qss"):
            widget._ih_light_qss = source
        previous = getattr(widget, "_dark_applied_qss", "")
        if previous and source.startswith(previous):
            themed = previous + dark_stylesheet(source[len(previous):])
        else:
            themed = dark_stylesheet(source)
        widget._dark_applied_qss = themed
        if themed != source:
            widget._dark_style_busy = True
            try:
                widget.setStyleSheet(themed)
            finally:
                widget._dark_style_busy = False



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


def set_app_theme(app, dark: bool) -> bool:
    """Apply light/dark at runtime; returns True when dark is active.

    Darkening installs the per-widget style filter (which then themes
    lazily constructed QSS on polish) and sweeps existing widgets.
    Lightening restores each widget's stored pre-theme stylesheet and the
    original application stylesheet/palette cached on first use.
    """
    global _DARK_ACTIVE
    _DARK_ACTIVE = bool(dark)
    if app is None:
        return bool(dark)
    from PySide6.QtWidgets import QWidget

    base = app.property("_ih_base_stylesheet")
    if base is None:
        base = app.styleSheet()
        app.setProperty("_ih_base_stylesheet", base)
        app.setProperty("_ih_base_palette", QPalette(app.palette()))
    app.setProperty("_ih_dark", bool(dark))

    if not dark:
        app.setStyleSheet(base)
        saved_palette = app.property("_ih_base_palette")
        if saved_palette is not None:
            app.setPalette(saved_palette)
        for window in app.topLevelWidgets():
            for widget in (window, *window.findChildren(QWidget)):
                original = getattr(widget, "_ih_light_qss", None)
                if original is not None and widget.styleSheet() != original:
                    widget.setStyleSheet(original)
        return False

    style_filter = getattr(app, "_invoice_hub_dark_style_filter", None)
    if style_filter is None:
        style_filter = _DarkStyleFilter(app)
        app._invoice_hub_dark_style_filter = style_filter
        app.installEventFilter(style_filter)
    if base and base != getattr(app, "_dark_applied_qss", None):
        themed = dark_stylesheet(base)
        app._dark_applied_qss = themed
        app._ih_light_qss = base
        app.setStyleSheet(themed)
    app.setPalette(dark_palette())
    for window in app.topLevelWidgets():
        style_filter.apply(window)
        for child in window.findChildren(QWidget):
            style_filter.apply(child)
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
    "dark_active",
    "set_app_theme",
    "is_dark",
    "initial_dark",
    "dark_palette",
    "dark_stylesheet",
    "prefers_dark",
    "theme_override",
]
