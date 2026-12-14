"""Compact, wrapping batch actions for the existing review table panel."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from .button import AppButton


class BatchReviewBar(QFrame):
    approve_requested = Signal()
    link_requested = Signal()
    ignore_requested = Signal()
    clear_requested = Signal()
    evidence_requested = Signal()
    visibility_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BatchReviewBar")
        self.setProperty("class", "SubtleSection")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        summary_row = QHBoxLayout()
        summary_row.setSpacing(6)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "status")
        summary_row.addWidget(self.summary, 1)
        # Sharing lives on the summary row: a lone button on its own row
        # read as an orphaned action and cost table height on small windows.
        self.evidence = AppButton("共享证明材料", parent=self)
        self.evidence.setMinimumWidth(0)
        self.evidence.clicked.connect(self.evidence_requested.emit)
        summary_row.addWidget(self.evidence, 0)
        layout.addLayout(summary_row)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.approve = AppButton("通过所选", variant="primary", parent=self)
        self.link = AppButton("加入报销组", parent=self)
        self.ignore = AppButton("忽略所选", parent=self)
        self.clear = AppButton("清空选择", parent=self)
        for button, signal in ((self.approve, self.approve_requested), (self.link, self.link_requested),
                               (self.ignore, self.ignore_requested), (self.clear, self.clear_requested)):
            button.setMinimumWidth(0)
            button.clicked.connect(lambda checked=False, target=signal: target.emit())
            actions.addWidget(button)
        layout.addLayout(actions)
        self.hide()

    def set_selection(self, count: int, amounts: str) -> None:
        # The footer status line already reports "已选中 N 张｜合计 …";
        # repeat only what is unique to this bar: the scope (loaded rows)
        # and the amount, while the buttons carry the count.
        self.summary.setText(f"已加载记录 · 所选金额 {amounts}")
        self.summary.setToolTip("只作用于当前已加载的列表行；下拉选择可按筛选结果处理")
        self.approve.setText(f"通过所选 ({count})")
        visible = count > 1
        if visible == self.isHidden():
            self.setVisible(visible)
            self.visibility_changed.emit()
