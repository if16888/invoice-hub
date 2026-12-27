"""Lightweight invoice table column filtering helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Callable

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..review_query import recent_three_months_start
from .selection_surfaces import install_selection_surface_contracts


ValueGetter = Callable[[dict], str]


COLUMN_DEFINITIONS = (
    ("status", "完整性", "values"),
    ("expense_date", "费用日期", "date"),
    ("total_amount", "金额", "amount"),
    ("invoice_number", "发票号码", "values"),
    ("seller_name", "销售方", "values"),
    ("category", "消费类型", "values"),
    ("source", "来源", "values"),
    ("claim_name", "报销组", "values"),
)

VISIBLE_COLUMN_DEFINITIONS = (
    ("review_status", "状态"),
    ("status", "资料"),
    ("expense_date", "日期"),
    ("total_amount", "金额"),
    ("seller_name", "销售方"),
    ("invoice_number", "发票号"),
    ("claim_name", "报销组"),
)

COLUMN_KEYS = tuple(item[0] for item in COLUMN_DEFINITIONS)
COLUMN_LABELS = {key: label for key, label, _kind in COLUMN_DEFINITIONS}
COLUMN_LABELS["review_status"] = "状态"
COLUMN_LABELS["missing_extra"] = "证明材料"
COLUMN_LABELS["buyer_warning"] = "购买方"
COLUMN_KINDS = {key: kind for key, _label, kind in COLUMN_DEFINITIONS}
COLUMN_KINDS["review_status"] = "values"
COLUMN_KINDS["missing_extra"] = "values"
COLUMN_KINDS["buyer_warning"] = "values"
CLAIM_GROUP_FIELD_KEYS = ("claim_name", "claim_group_name", "claim_group")


def column_value(row: dict, key: str, value_getters: dict[str, ValueGetter] | None = None) -> str:
    getter = (value_getters or {}).get(key)
    if getter is not None:
        getter_value = str(getter(row) or "").strip()
        if getter_value or key != "claim_name":
            return getter_value
    if key == "claim_name":
        for claim_key in CLAIM_GROUP_FIELD_KEYS:
            value = str(row.get(claim_key) or "").strip()
            if value:
                return value
        return ""
    if key == "expense_date":
        return _row_date(row)
    if key == "missing_extra":
        return "缺证明" if bool(row.get("missing_extra")) else "正常"
    if key == "buyer_warning":
        return "异常" if bool(row.get("buyer_warning")) else "正常"
    return str(row.get(key) or "").strip()


def _row_date(row: dict) -> str:
    """Mirror SQLite TRIM (ASCII spaces) and the invoice-date fallback."""
    expense_date = str(row.get("expense_date") or "").strip(" ")
    return expense_date or str(row.get("invoice_date") or "").strip(" ")


def is_filter_active(spec: dict | None) -> bool:
    spec = spec or {}
    return bool("values" in spec or spec.get("quick") or spec.get("min") or spec.get("max"))


def has_active_filters(filters: dict[str, dict] | None) -> bool:
    return any(is_filter_active(spec) for spec in (filters or {}).values())


def unique_column_values(
    rows: list[dict],
    key: str,
    value_getters: dict[str, ValueGetter] | None = None,
) -> list[str]:
    values = {column_value(row, key, value_getters) or "(空白)" for row in rows}
    return sorted(values, key=lambda value: value.casefold())


def _parse_date(value: str) -> date | None:
    text = str(value or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _matches_quick_date(value: str, quick: str, today: date) -> bool:
    current = _parse_date(value)
    if current is None:
        return False
    if quick == "today":
        return current == today
    if quick == "week":
        start = today - timedelta(days=today.weekday())
        return start <= current <= today
    if quick == "month":
        return current.year == today.year and current.month == today.month
    if quick == "last_30_days":
        return today - timedelta(days=29) <= current <= today
    if quick == "last_3_months":
        return recent_three_months_start(today) <= current <= today
    return False


def _parse_decimal(value: object) -> Decimal | None:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def apply_column_filters(
    rows: list[dict],
    filters: dict[str, dict] | None,
    value_getters: dict[str, ValueGetter] | None = None,
    today: date | None = None,
) -> list[dict]:
    active = {key: spec for key, spec in (filters or {}).items() if is_filter_active(spec)}
    if not active:
        return list(rows)

    today = today or date.today()
    matched: list[dict] = []
    for row in rows:
        keep = True
        for key, spec in active.items():
            quick = str(spec.get("quick") or "")
            value = column_value(row, key, value_getters)
            selected = set(spec.get("values") or ())
            if "values" in spec and (value or "(空白)") not in selected:
                keep = False
                break
            if quick and not _matches_quick_date(value, quick, today):
                keep = False
                break
            if key == "expense_date" and (spec.get("min") or spec.get("max")):
                current_date = _parse_date(value)
                minimum = _parse_date(str(spec.get("min") or ""))
                maximum = _parse_date(str(spec.get("max") or ""))
                if current_date is None:
                    keep = False
                    break
                if minimum is not None and current_date < minimum:
                    keep = False
                    break
                if maximum is not None and current_date > maximum:
                    keep = False
                    break
            if key == "total_amount":
                amount = _parse_decimal(value)
                minimum = _parse_decimal(spec.get("min"))
                maximum = _parse_decimal(spec.get("max"))
                if amount is None:
                    keep = False
                    break
                if minimum is not None and amount < minimum:
                    keep = False
                    break
                if maximum is not None and amount > maximum:
                    keep = False
                    break
        if keep:
            matched.append(row)
    return matched


class ColumnFilterPopup(QDialog):
    """Compact popup editor for one invoice table column filter."""

    def __init__(
        self,
        key: str,
        values: list[str],
        current: dict | None,
        apply_callback: Callable[[str, dict], None],
        parent: QWidget | None = None,
    ):
        super().__init__(parent, Qt.Popup)
        self.key = key
        self.values = list(values)
        self.current = dict(current or {})
        self.apply_callback = apply_callback
        self.setObjectName("columnFilterPopup")
        self.setWindowTitle(f"筛选：{COLUMN_LABELS[key]}")
        self.setAccessibleName(self.windowTitle())
        self.setMinimumWidth(250)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        title = QLabel(f"筛选：{COLUMN_LABELS[key]}")
        title.setStyleSheet("font-weight: 600;")
        layout.addWidget(title)

        self.value_list = None
        self.search_edit = None
        self.select_all = None
        self.quick_combo = None
        self.min_edit = None
        self.max_edit = None
        self.date_range_widget = None
        self.date_from_edit = None
        self.date_to_edit = None
        self._preserved_date_values = set()
        self.error_label = QLabel("", self)
        self.error_label.setProperty("class", "DialogError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        kind = COLUMN_KINDS[key]
        if kind == "amount":
            range_row = QHBoxLayout()
            min_label = QLabel("最低金额")
            min_label.setProperty("class", "DialogFieldLabel")
            range_row.addWidget(min_label)
            self.min_edit = QLineEdit(str(self.current.get("min") or ""))
            self.min_edit.setPlaceholderText("不限")
            self.min_edit.setAccessibleName("最低金额")
            min_label.setBuddy(self.min_edit)
            range_row.addWidget(self.min_edit)
            max_label = QLabel("最高金额")
            max_label.setProperty("class", "DialogFieldLabel")
            range_row.addWidget(max_label)
            self.max_edit = QLineEdit(str(self.current.get("max") or ""))
            self.max_edit.setPlaceholderText("不限")
            self.max_edit.setAccessibleName("最高金额")
            max_label.setBuddy(self.max_edit)
            range_row.addWidget(self.max_edit)
            layout.addLayout(range_row)
            self.min_edit.textChanged.connect(self._clear_error)
            self.max_edit.textChanged.connect(self._clear_error)
        elif kind == "date":
            self.quick_combo = QComboBox()
            self.quick_combo.setAccessibleName("日期范围")
            self.quick_combo.addItem("自定义日期区间", "")
            self.quick_combo.addItem("今天", "today")
            self.quick_combo.addItem("本周（周一起）", "week")
            self.quick_combo.addItem("本月", "month")
            self.quick_combo.addItem("最近 30 天", "last_30_days")
            self.quick_combo.addItem("最近 3 个月", "last_3_months")
            self.quick_combo.setItemData(self.quick_combo.count() - 1,
                                         "向前推 3 个日历月至今天，包含首尾；无对应日时取当月末日。", Qt.ToolTipRole)
            quick_index = self.quick_combo.findData(str(self.current.get("quick") or ""))
            self.quick_combo.setCurrentIndex(max(0, quick_index))
            layout.addWidget(self.quick_combo)

            self.date_range_widget = QWidget(self)
            date_range_layout = QFormLayout(self.date_range_widget)
            date_range_layout.setContentsMargins(0, 0, 0, 0)
            date_range_layout.setHorizontalSpacing(10)
            date_range_layout.setVerticalSpacing(8)
            today = QDate.currentDate()
            preserved_values = sorted(str(value) for value in self.current.get("values") or ())
            self._preserved_date_values = set(preserved_values)
            default_start = today.addDays(-29)
            default_end = today
            if len(preserved_values) == 1:
                parsed = QDate.fromString(preserved_values[0], "yyyy-MM-dd")
                if parsed.isValid():
                    default_start = default_end = parsed
            elif self.current.get("min") or self.current.get("max"):
                parsed_start = QDate.fromString(str(self.current.get("min") or ""), "yyyy-MM-dd")
                parsed_end = QDate.fromString(str(self.current.get("max") or ""), "yyyy-MM-dd")
                if parsed_start.isValid():
                    default_start = parsed_start
                if parsed_end.isValid():
                    default_end = parsed_end
            self.date_from_edit = self._make_date_edit(default_start)
            self.date_from_edit.setAccessibleName("起始日期")
            self.date_to_edit = self._make_date_edit(default_end)
            self.date_to_edit.setAccessibleName("结束日期")
            date_range_layout.addRow("起始日期", self.date_from_edit)
            date_range_layout.addRow("结束日期", self.date_to_edit)
            layout.addWidget(self.date_range_widget)
            self.quick_combo.currentIndexChanged.connect(self._sync_date_mode)
            self.date_from_edit.dateChanged.connect(self._date_bounds_changed)
            self.date_to_edit.dateChanged.connect(self._date_bounds_changed)
            self._sync_date_mode()
        else:
            self.search_edit = QLineEdit()
            self.search_edit.setPlaceholderText("搜索值")
            self.search_edit.setAccessibleName("搜索筛选值")
            layout.addWidget(self.search_edit)
            self.select_all = QCheckBox("全选")
            self.select_all.setAccessibleName("全选当前可见的值")
            layout.addWidget(self.select_all)
            self.value_list = QListWidget()
            self.value_list.setObjectName("FilterValueList")
            self.value_list.setMaximumHeight(220)
            selected = set(self.current.get("values") or ())
            has_value_filter = "values" in self.current
            for value in self.values:
                item = QListWidgetItem(value)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if not has_value_filter or value in selected else Qt.Unchecked)
                self.value_list.addItem(item)
            self.search_edit.textChanged.connect(self._filter_visible_values)
            self.select_all.clicked.connect(self._toggle_all_values)
            self.value_list.itemChanged.connect(self._sync_select_all_state)
            install_selection_surface_contracts(self.value_list)
            layout.addWidget(self.value_list)
            self.select_all.setTristate(True)
            self._sync_select_all_state()

        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        clear_button = QPushButton("清除此列")
        clear_button.clicked.connect(self._clear)
        apply_button = QPushButton("应用")
        apply_button.setProperty('variant', 'primary')
        clear_button.setProperty('variant', 'secondary')
        apply_button.setDefault(True)
        apply_button.clicked.connect(self._apply)
        buttons.addWidget(clear_button)
        buttons.addStretch()
        buttons.addWidget(apply_button)
        layout.addLayout(buttons)

    def _make_date_edit(self, value: QDate) -> QDateEdit:
        edit = QDateEdit(value, self)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("yyyy-MM-dd")
        edit.setMinimumDate(QDate(2000, 1, 1))
        edit.setMaximumDate(QDate(2099, 12, 31))
        return edit

    def _clear_error(self, *_args) -> None:
        self.error_label.clear()
        self.error_label.hide()

    def _sync_date_mode(self, *_args) -> None:
        quick = str(self.quick_combo.currentData() or "")
        self.date_range_widget.setVisible(not quick)
        self._clear_error()

    def _date_bounds_changed(self, *_args) -> None:
        self._preserved_date_values.clear()
        self._clear_error()

    def _filter_visible_values(self, text: str):
        needle = str(text or "").strip().casefold()
        for index in range(self.value_list.count()):
            item = self.value_list.item(index)
            item.setHidden(bool(needle and needle not in item.text().casefold()))
        self._sync_select_all_state()

    def _visible_values(self) -> list[QListWidgetItem]:
        return [
            self.value_list.item(index)
            for index in range(self.value_list.count())
            if not self.value_list.item(index).isHidden()
        ]

    def _sync_select_all_state(self, *_args) -> None:
        visible = self._visible_values()
        self.select_all.blockSignals(True)
        try:
            if not visible:
                self.select_all.setCheckState(Qt.Unchecked)
            elif all(item.checkState() == Qt.Checked for item in visible):
                self.select_all.setCheckState(Qt.Checked)
            elif all(item.checkState() == Qt.Unchecked for item in visible):
                self.select_all.setCheckState(Qt.Unchecked)
            else:
                self.select_all.setCheckState(Qt.PartiallyChecked)
        finally:
            self.select_all.blockSignals(False)
        self.select_all.setEnabled(bool(visible))

    def _toggle_all_values(self, _checked: bool = False):
        visible = self._visible_values()
        target = Qt.Unchecked if all(item.checkState() == Qt.Checked for item in visible) else Qt.Checked
        self.value_list.blockSignals(True)
        try:
            for item in visible:
                item.setCheckState(target)
        finally:
            self.value_list.blockSignals(False)
        self._sync_select_all_state()

    def _clear(self):
        self.apply_callback(self.key, {})
        self.close()

    def _apply(self):
        kind = COLUMN_KINDS[self.key]
        if kind == "amount":
            spec = {
                "min": self.min_edit.text().strip(),
                "max": self.max_edit.text().strip(),
            }
            minimum = _parse_decimal(spec["min"])
            maximum = _parse_decimal(spec["max"])
            if spec["min"] and minimum is None:
                self._show_error("最低金额不是有效数字，请输入如 20 或 20.50。")
                return
            if spec["max"] and maximum is None:
                self._show_error("最高金额不是有效数字，请输入如 100 或 100.50。")
                return
            if minimum is not None and maximum is not None and minimum > maximum:
                self._show_error("最低金额不能高于最高金额。")
                return
        elif kind == "date":
            quick = str(self.quick_combo.currentData() or "")
            if quick:
                spec = {"quick": quick}
            else:
                start = self.date_from_edit.date()
                end = self.date_to_edit.date()
                if start > end:
                    self._show_error("起始日期不能晚于结束日期。")
                    return
                if self._preserved_date_values:
                    spec = {"values": set(self._preserved_date_values)}
                else:
                    spec = {
                        "min": start.toString("yyyy-MM-dd"),
                        "max": end.toString("yyyy-MM-dd"),
                    }
        else:
            selected = {
                self.value_list.item(index).text()
                for index in range(self.value_list.count())
                if self.value_list.item(index).checkState() == Qt.Checked
            }
            spec = {}
            if selected != set(self.values):
                spec["values"] = selected
        self.apply_callback(self.key, spec)
        self.close()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()
