"""Explicit review of weak matches; resolving a candidate never deletes an invoice."""
from PySide6.QtCore import Qt
from .dialog_shell import apply_dialog_shell
from .ui_components import make_button
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)


class DuplicateReviewDialog(QDialog):
    def __init__(self, db, parent, open_invoice, allowed):
        super().__init__(parent)
        self.db, self.open_invoice, self.allowed = db, open_invoice, allowed
        self.setWindowTitle('疑似重复复核')
        self.resize(780, 440)
        layout = QVBoxLayout(self)
        hint = ('销售方、费用日期、金额及币种相同，仅表示疑似重复。请查看两张原件后确认。'
                '确认重复仅作标记；可回到审核页将该票忽略，或在此重置复核结论')
        apply_dialog_shell(self, layout, self.windowTitle(), hint)
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(10)
        filter_label = QLabel("复核分类", self)
        filter_label.setProperty("class", "DialogFieldLabel")
        self.filter = QComboBox()
        self.filter.setAccessibleName("复核分类")
        self.filter.setMinimumWidth(200)
        self.filter.setMaximumWidth(240)
        for label, decision in [('待复核', 'pending'), ('已确认不同票据', 'distinct'), ('已确认重复', 'duplicate')]:
            self.filter.addItem(label, decision)
        self.filter.currentIndexChanged.connect(self._on_filter_changed)
        filter_row.addWidget(filter_label)
        filter_row.addWidget(self.filter)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("DialogDataTable")
        self.table.style().unpolish(self.table)
        self.table.style().polish(self.table)
        self.table.setHorizontalHeaderLabels(['当前记录', '对照记录', '销售方', '费用日期', '金额'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(False)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        header = self.table.horizontalHeader()
        header.setFixedHeight(36)
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)

        self.result_panel = QFrame(self)
        self.result_panel.setObjectName("DialogStatusBanner")
        self.result_panel.setMinimumHeight(128)
        result_layout = QHBoxLayout(self.result_panel)
        result_layout.setContentsMargins(16, 14, 16, 14)
        self.result_label = QLabel("", self.result_panel)
        self.result_label.setWordWrap(True)
        self.result_label.setProperty("class", "DialogStatusText")
        self.result_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        result_layout.addWidget(self.result_label, 1)
        layout.addWidget(self.result_panel, 1)
        self.result_panel.hide()

        actions = QGridLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setHorizontalSpacing(8)
        actions.setVerticalSpacing(8)
        self.resolve_buttons = []
        self.reset_button = None
        for index, (label, callback) in enumerate([('查看当前原件', lambda: self._open('invoice_id')),
                                ('查看对照原件', lambda: self._open('reference_id')),
                                ('确认不同票据', lambda: self._resolve('distinct')),
                                ('确认重复', lambda: self._resolve('duplicate')),
                                ('重置复核结论', self._reset)]):
            variant = ('ghost' if index < 2 else
                       'primary' if label == '确认不同票据' else
                       'danger' if label == '确认重复' else 'secondary')
            button = make_button(label, variant=variant)
            button.clicked.connect(callback)
            if label in {'确认不同票据', '确认重复'}:
                self.resolve_buttons.append(button)
            if label == '重置复核结论':
                self.reset_button = button
            actions.addWidget(button, 0 if index < 2 else 1, index if index < 2 else index - 2)
        layout.addLayout(actions)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("关闭")
        close.rejected.connect(self.reject)
        from .dialog_shell import add_dialog_footer
        add_dialog_footer(self, layout, close)
        self._reload()

    def _on_filter_changed(self, *_args):
        self._set_result_text("")
        self._reload()

    def _set_result_text(self, text: str):
        self.result_label.setText(str(text or ""))
        self.result_panel.setVisible(bool(text))
        self.result_panel.setMinimumHeight(128 if self.table.isHidden() else 48)

    def _reload(self):
        self.candidates = self.db.list_duplicate_candidates(self.filter.currentData())
        self.table.setVisible(bool(self.candidates))
        self.table.setRowCount(len(self.candidates))
        for index, row in enumerate(self.candidates):
            values = [row['invoice_id'], row['reference_id'], row.get('seller_name') or '',
                      row.get('expense_date') or row.get('invoice_date') or '',
                      str(row.get('total_amount') or '') + ' ' + str(row.get('currency') or '')]
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        for button in self.resolve_buttons:
            button.setEnabled(bool(self.candidates) and self.filter.currentData() == 'pending')
        self.reset_button.setEnabled(bool(self.candidates) and self.filter.currentData() != 'pending')
        if self.candidates:
            self.table.selectRow(0)
        else:
            self._set_result_text('当前分类没有无票号疑似重复记录')

    def _selected(self):
        row = self.table.currentRow()
        return self.candidates[row] if 0 <= row < len(self.candidates) else None

    def _open(self, key):
        candidate = self._selected()
        if candidate:
            self.open_invoice(candidate[key])

    def _resolve(self, decision):
        candidate = self._selected()
        if not candidate or not self.allowed():
            return
        if not self.db.resolve_duplicate_candidate(candidate['id'], decision):
            self._set_result_text('票据已变更，已刷新复核队列，请重新核对')
            self._reload()
            return
        self._reload()
        self._set_result_text('已确认不同票据，保留两张记录' if decision == 'distinct'
                              else '已标记重复；记录和审核状态未改变，导出前请将重复票据忽略。')

    def _reset(self):
        candidate = self._selected()
        if candidate and self.allowed():
            if self.db.reset_duplicate_candidate(candidate['id']):
                self._reload()
                self._set_result_text('已重置为待复核，记录与审核状态保持不变')
