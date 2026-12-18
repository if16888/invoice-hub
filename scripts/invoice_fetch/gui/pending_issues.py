"""Lightweight grouped pending-issue dialog and row helpers."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..followup_state import format_failure_item
from .ui_components import make_button


class PendingIssuesDialog(QDialog):
    """Show grouped actionable failures without exposing logs or raw paths."""

    def __init__(
        self,
        parent,
        groups: list[dict],
        account_names: dict[str, str] | None = None,
        retry_callback=None,
        reauth_callback=None,
    ) -> None:
        super().__init__(parent)
        self._groups = list(groups or ())
        self._account_names = dict(account_names or {})
        self._retry_callback = retry_callback
        self._reauth_callback = reauth_callback
        self._retry_mailboxes: list[str] = []
        self._needs_reauth = False

        self.setWindowTitle("待处理事项")
        self.setModal(True)
        self.resize(640, 460)
        self.setMaximumSize(820, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        total = sum(int(group.get("count", 0) or 0) for group in self._groups)
        self.lbl_summary = QLabel(
            f"共 {total} 项待处理，按原因分组；重试不会清空已有发票记录。"
            if total
            else "当前没有待处理失败项。"
        )
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setProperty("class", "SectionHint")
        root.addWidget(self.lbl_summary)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll = scroll
        content = QWidget(scroll)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        if not self._groups:
            empty = QLabel("邮箱同步和发票下载都正常。")
            empty.setWordWrap(True)
            empty.setProperty("class", "SectionHint")
            content_layout.addWidget(empty)
        else:
            for group in self._groups:
                content_layout.addWidget(self._build_group(group))
        content_layout.addStretch(1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.btn_reauth = make_button("补授权码", variant="secondary")
        self.btn_reauth.clicked.connect(self._run_reauth)
        self.btn_retry = make_button("一键重试失败项", variant="primary")
        self.btn_retry.clicked.connect(self._run_retry)
        self.btn_close = make_button("关闭", variant="secondary")
        self.btn_close.clicked.connect(self.reject)
        actions.addWidget(self.btn_reauth)
        actions.addWidget(self.btn_retry)
        actions.addWidget(self.btn_close)
        root.addLayout(actions)

        self._refresh_actions()

    def _build_group(self, group: dict) -> QFrame:
        frame = QFrame(self)
        frame.setObjectName("PendingIssueGroup")
        frame.setProperty("class", "WorkbenchCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel(f"{group.get('label', '待处理')}（{int(group.get('count', 0) or 0)}）", frame)
        title.setProperty("class", "SectionTitle")
        header.addWidget(title)
        header.addStretch(1)
        if not group.get("retryable"):
            badge = QLabel("需要补授权码", frame)
            badge.setProperty("class", "SectionHint")
            header.addWidget(badge)
        layout.addLayout(header)

        hint = QLabel(str(group.get("hint") or ""), frame)
        hint.setWordWrap(True)
        hint.setProperty("class", "SectionHint")
        layout.addWidget(hint)

        items = list(group.get("items") or ())
        for item in items[:6]:
            line = QLabel(format_failure_item(item, account_names=self._account_names), frame)
            line.setWordWrap(True)
            line.setProperty("class", "DetailValue")
            layout.addWidget(line)
        if len(items) > 6:
            more = QLabel(f"另有 {len(items) - 6} 项同原因待处理", frame)
            more.setProperty("class", "SectionHint")
            layout.addWidget(more)
        return frame

    def _refresh_actions(self) -> None:
        self._retry_mailboxes = sorted({
            str(key)
            for group in self._groups if group.get("retryable")
            for key in (group.get("mailbox_keys") or ())
            if str(key).strip()
        })
        self._needs_reauth = any(not group.get("retryable") for group in self._groups)
        self.btn_retry.setVisible(bool(self._retry_mailboxes))
        self.btn_retry.setEnabled(bool(self._retry_mailboxes))
        self.btn_reauth.setVisible(self._needs_reauth)

    def _run_retry(self) -> None:
        keys = list(self._retry_mailboxes)
        self.accept()
        if callable(self._retry_callback):
            self._retry_callback(keys)

    def _run_reauth(self) -> None:
        self.accept()
        if callable(self._reauth_callback):
            self._reauth_callback()


__all__ = ["PendingIssuesDialog"]
