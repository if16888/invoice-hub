"""Semantic, monochrome Qt icon provider used across visible product navigation.

Priority:
1. assets/icons/<name>.svg — project-bundled monochrome SVGs (18×18, stroke-based)
2. QStyle.SP_* — system fallback so the app never crashes on missing assets
"""

from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QStyle

from .design_tokens import DESIGN_V1_COLORS

_ASSETS_ICONS = Path(__file__).parent / "assets" / "icons"

_FALLBACK = {
    "dashboard": QStyle.SP_DesktopIcon,
    "review": QStyle.SP_FileDialogContentsView,
    "import": QStyle.SP_DialogOpenButton,
    "export": QStyle.SP_DialogSaveButton,
    "settings": QStyle.SP_ComputerIcon,
    "mail": QStyle.SP_MessageBoxInformation,
    "local_file": QStyle.SP_DirOpenIcon,
    "mobile": QStyle.SP_ArrowUp,
    "help": QStyle.SP_DialogHelpButton,
    "collapse": QStyle.SP_TitleBarShadeButton,
    "expand": QStyle.SP_TitleBarUnshadeButton,
    "more": QStyle.SP_FileDialogDetailedView,
    "copy": QStyle.SP_FileDialogNewFolder,
    "show": QStyle.SP_DialogYesButton,
    "hide": QStyle.SP_DialogNoButton,
    "filter": QStyle.SP_ArrowDown,
    "success": QStyle.SP_DialogApplyButton,
    "warning": QStyle.SP_MessageBoxWarning,
    "danger": QStyle.SP_MessageBoxCritical,
    "info": QStyle.SP_MessageBoxInformation,
    "refresh": QStyle.SP_BrowserReload,
}


class IconProvider:
    """Return a QIcon for a semantic name.

    Looks up a built-in SVG first so that all navigation icons are visually
    uniform regardless of OS theme, DPI, or Qt style. Falls back to the
    system's standard pixmap when an SVG is not available.
    """

    _cache: dict[tuple[str, bool], QIcon] = {}

    @classmethod
    def icon(cls, semantic: str) -> QIcon:
        svg_path = _ASSETS_ICONS / f"{semantic}.svg"
        if svg_path.exists():
            from .dark_mode import dark_active, dark_stylesheet

            if QApplication.instance() is None:
                return QIcon(str(svg_path))
            key = (semantic, dark_active())
            if key in cls._cache:
                return QIcon(cls._cache[key])
            from PySide6.QtCore import QByteArray, Qt
            from PySide6.QtGui import QPainter, QPixmap
            from PySide6.QtSvg import QSvgRenderer

            source = svg_path.read_bytes()
            icon = QIcon()
            for mode, state, role in (
                (QIcon.Normal, QIcon.Off, "text_secondary"),
                (QIcon.Normal, QIcon.On, "accent"),
                (QIcon.Active, QIcon.Off, "accent"),
                (QIcon.Active, QIcon.On, "accent"),
                (QIcon.Selected, QIcon.Off, "accent"),
                (QIcon.Selected, QIcon.On, "accent"),
                (QIcon.Disabled, QIcon.Off, "muted"),
                (QIcon.Disabled, QIcon.On, "muted"),
            ):
                color = DESIGN_V1_COLORS["link" if semantic == "brand" else role]
                if key[1]:
                    color = dark_stylesheet(color)
                renderer = QSvgRenderer(QByteArray(source.replace(b"currentColor", color.encode("ascii"))))
                pixmap = QPixmap(72, 72)
                pixmap.fill(Qt.transparent)
                painter = QPainter(pixmap)
                renderer.render(painter)
                painter.end()
                pixmap.setDevicePixelRatio(4)
                icon.addPixmap(pixmap, mode, state)
            cls._cache[key] = icon
            return QIcon(icon)
        app = QApplication.instance()
        style = app.style() if app is not None else None
        sp = _FALLBACK.get(semantic, QStyle.SP_FileIcon)
        return style.standardIcon(sp) if style else QIcon()

    @classmethod
    def refresh_theme_icons(cls, app=None) -> int:
        """Reapply cached semantic icons after a dark/light theme switch.

        SVGs bake their stroke color into pixmaps. Widgets that installed an
        icon once must receive the freshly themed QIcon instead of keeping the
        old palette until restart. Matching is by the generated icon identity,
        so only provider-owned icons are touched.
        """
        from PySide6.QtWidgets import QAbstractButton, QListWidget, QTableWidget, QTreeWidget

        app = app or QApplication.instance()
        if app is None:
            return 0
        from .dark_mode import dark_active

        stale_is_dark = not dark_active()
        replacements: dict[int, QIcon] = {}
        for (semantic, is_dark), cached in list(cls._cache.items()):
            if is_dark != stale_is_dark:
                continue
            fresh = cls.icon(semantic)
            for old in (cached, QIcon(cached)):
                replacements[old.cacheKey()] = fresh
        if not replacements:
            return 0

        refreshed = 0

        def refresh_item_icon(item) -> int:
            icon = item.icon()
            if not icon.isNull() and icon.cacheKey() in replacements:
                item.setIcon(QIcon(replacements[icon.cacheKey()]))
                return 1
            return 0

        for widget in app.allWidgets():
            if isinstance(widget, QAbstractButton):
                icon = widget.icon()
                if not icon.isNull() and icon.cacheKey() in replacements:
                    widget.setIcon(QIcon(replacements[icon.cacheKey()]))
                    refreshed += 1
            if isinstance(widget, QTableWidget):
                header = widget.horizontalHeader()
                for column in range(widget.columnCount()):
                    item = widget.horizontalHeaderItem(column)
                    if item is None:
                        continue
                    refreshed += refresh_item_icon(item)
                for row in range(widget.rowCount()):
                    for column in range(widget.columnCount()):
                        item = widget.item(row, column)
                        if item is not None:
                            refreshed += refresh_item_icon(item)
            elif isinstance(widget, QListWidget):
                for row in range(widget.count()):
                    item = widget.item(row)
                    if item is not None:
                        refreshed += refresh_item_icon(item)
            elif isinstance(widget, QTreeWidget):
                pending_items = [widget.topLevelItem(index) for index in range(widget.topLevelItemCount())]
                while pending_items:
                    item = pending_items.pop()
                    if item is None:
                        continue
                    refreshed += refresh_item_icon(item)
                    pending_items.extend(item.child(index) for index in range(item.childCount()))
            try:
                actions = widget.actions()
            except (AttributeError, RuntimeError):
                continue
            for action in actions:
                icon = action.icon()
                if not icon.isNull() and icon.cacheKey() in replacements:
                    action.setIcon(QIcon(replacements[icon.cacheKey()]))
                    refreshed += 1
        return refreshed
