"""Runtime theme switches must recolor already-installed semantic icons."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from scripts.invoice_fetch.gui.dark_mode import dark_active, set_app_theme
from scripts.invoice_fetch.gui.icon_provider import IconProvider


def _opaque_colors(icon: QIcon, size: int = 24) -> tuple[tuple[int, int, int, int], ...]:
    image = icon.pixmap(size, size).toImage()
    colors = set()
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha():
                colors.add(color.getRgb())
    return tuple(sorted(colors))


class ThemeIconRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_provider_icons_recolor_on_widget_action_header_and_list_items(self):
        was_dark = dark_active()
        host = QWidget()
        try:
            set_app_theme(self.app, False)
            IconProvider.refresh_theme_icons(self.app)
            light_help = IconProvider.icon("help")
            light_colors = _opaque_colors(light_help)

            button = QPushButton("帮助", host)
            button.setIcon(light_help)
            action = QAction(light_help, "帮助", host)
            host.addAction(action)
            table = QTableWidget(1, 1, host)
            header_item = QTableWidgetItem("帮助")
            header_item.setIcon(light_help)
            table.setHorizontalHeaderItem(0, header_item)
            cell_item = QTableWidgetItem("帮助")
            cell_item.setIcon(light_help)
            table.setItem(0, 0, cell_item)
            list_item = QListWidgetItem(light_help, "帮助")
            list_widget = QListWidget(host)
            list_widget.addItem(list_item)
            old_keys = {
                button.icon().cacheKey(), action.icon().cacheKey(),
                header_item.icon().cacheKey(), cell_item.icon().cacheKey(),
                list_item.icon().cacheKey(),
            }

            set_app_theme(self.app, True)
            refreshed = IconProvider.refresh_theme_icons(self.app)
            self.assertGreaterEqual(refreshed, 5)
            dark_help = IconProvider.icon("help")
            dark_colors = _opaque_colors(dark_help)
            self.assertNotEqual(light_colors, dark_colors)
            for current in (
                button.icon(), action.icon(), header_item.icon(),
                cell_item.icon(), list_item.icon(),
            ):
                self.assertNotIn(current.cacheKey(), old_keys)
                self.assertEqual(_opaque_colors(current), dark_colors)

            set_app_theme(self.app, False)
            IconProvider.refresh_theme_icons(self.app)
            for current in (
                button.icon(), action.icon(), header_item.icon(),
                cell_item.icon(), list_item.icon(),
            ):
                self.assertEqual(_opaque_colors(current), light_colors)
        finally:
            host.close()
            host.deleteLater()
            set_app_theme(self.app, was_dark)
            IconProvider.refresh_theme_icons(self.app)
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
