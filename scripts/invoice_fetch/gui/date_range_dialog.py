"""Native date-range dialog used by the bounded history re-check flow."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDate, QLocale, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap, QTextCharFormat, QTransform
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
)

from .dark_mode import DARK_COLOR_MAP, dark_active
from .design_tokens import DESIGN_V1_COLORS
from .ui_components import make_button
from .dialog_shell import apply_dialog_shell, add_dialog_footer


class DateRangeDialog(QDialog):
    """Collect a validated ISO date range without raw text entry."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("重新检查指定时间范围")
        self.setModal(True)

        today = QDate.currentDate()
        self._today = today

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        title = QLabel("时间范围", self)
        title.setProperty("class", "DialogTitle")
        layout.addWidget(title)
        apply_dialog_shell(self, layout, '')
        self.resize(480, 360)

        presets = QHBoxLayout()
        presets.setSpacing(8)
        self.preset_buttons: dict[str, object] = {}
        for text, mode in (
            ("最近 7 天", "7d"),
            ("最近 30 天", "30d"),
            ("最近 3 个月", "3m"),
        ):
            button = make_button(text, variant="secondary")
            button.setCheckable(True)
            button.setAutoExclusive(False)
            button.clicked.connect(lambda _checked=False, value=mode: self._apply_preset(value))
            presets.addWidget(button)
            self.preset_buttons[mode] = button
        presets.addStretch(1)
        layout.addLayout(presets)

        self.start_date_edit = self._make_date_edit(today.addDays(-29))
        self.end_date_edit = self._make_date_edit(today)
        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow("开始日期", self.start_date_edit)
        form.addRow("结束日期", self.end_date_edit)
        layout.addLayout(form)

        help_text = QLabel(
            "重新检查已知邮件；不会清空扫描历史。\n"
            "已通过或已加入报销组的记录默认跳过；本次最多处理 200 封",
            self,
        )
        help_text.setWordWrap(True)
        help_text.setProperty("class", "SectionHint")
        layout.addWidget(help_text)

        self.error_label = QLabel("", self)
        self.error_label.setWordWrap(True)
        self.error_label.setProperty("class", "DialogError")
        self.error_label.setAccessibleName("日期范围错误")
        self.error_label.hide()
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Cancel | QDialogButtonBox.Ok,
            parent=self,
        )
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.button(QDialogButtonBox.Ok).setText("开始重新检查")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        add_dialog_footer(self, layout, buttons)

        self._applying_preset = False
        self.start_date_edit.dateChanged.connect(self._date_edited)
        self.end_date_edit.dateChanged.connect(self._date_edited)
        self._mark_preset("30d")
        self.start_date_edit.setFocus()

    def _make_date_edit(self, value: QDate) -> QDateEdit:
        edit = QDateEdit(value, self)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        edit.setMinimumDate(QDate(2000, 1, 1))
        edit.setMaximumDate(self._today)
        chinese_locale = QLocale(QLocale.Chinese, QLocale.China)
        edit.setLocale(chinese_locale)
        calendar = edit.calendarWidget()
        if calendar is not None:
            calendar.setLocale(chinese_locale)
            calendar.setFirstDayOfWeek(Qt.Monday)
            muted_token = DESIGN_V1_COLORS["text_secondary"]
            if dark_active():
                muted_token = DARK_COLOR_MAP.get(muted_token, muted_token)
            weekend_format = QTextCharFormat()
            weekend_format.setForeground(QColor(muted_token))
            calendar.setWeekdayTextFormat(Qt.Saturday, weekend_format)
            calendar.setWeekdayTextFormat(Qt.Sunday, weekend_format)
            self._style_calendar_navigation(calendar)
        return edit

    @staticmethod
    def _style_calendar_navigation(calendar) -> None:
        icon_dir = Path(__file__).resolve().parent / "assets" / "icons"
        suffix = "_dark" if dark_active() else ""
        source = QPixmap(str(icon_dir / f"chevron_down{suffix}.svg"))
        if source.isNull():
            return
        for name, angle in (("qt_calendar_prevmonth", 90), ("qt_calendar_nextmonth", -90)):
            button = calendar.findChild(QToolButton, name)
            if button is None:
                continue
            rotated = source.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
            button.setIcon(QIcon(rotated))
            button.setIconSize(QSize(12, 12))

    def _clear_error(self, *_args) -> None:
        self.error_label.clear()
        self.error_label.hide()

    def _date_edited(self, *_args) -> None:
        self._clear_error()
        if not self._applying_preset:
            self._mark_preset("")

    def _mark_preset(self, selected_mode: str) -> None:
        for mode, button in self.preset_buttons.items():
            button.setChecked(mode == selected_mode)
            button.setProperty("presetSelected", mode == selected_mode)
            button.style().unpolish(button)
            button.style().polish(button)

    def _apply_preset(self, mode: str) -> None:
        if mode == "7d":
            start = self._today.addDays(-6)
        elif mode == "30d":
            start = self._today.addDays(-29)
        else:
            start = self._today.addMonths(-3)
        self._applying_preset = True
        self.start_date_edit.setDate(start)
        self.end_date_edit.setDate(self._today)
        self._applying_preset = False
        self._clear_error()
        self._mark_preset(mode)

    def accept(self) -> None:
        if self.start_date_edit.date() > self.end_date_edit.date():
            self.error_label.setText("起始日期不能晚于结束日期")
            self.error_label.show()
            return
        super().accept()

    def date_range(self) -> tuple[str, str]:
        return (
            self.start_date_edit.date().toString("yyyy-MM-dd"),
            self.end_date_edit.date().toString("yyyy-MM-dd"),
        )


__all__ = ["DateRangeDialog"]
