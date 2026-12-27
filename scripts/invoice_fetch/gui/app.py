# -*- coding: utf-8 -*-
"""
Invoice Hub PySide6 App Window
"""

import json
import os
import sqlite3
import sys
import logging
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from datetime import date, datetime

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QSplitter, QTableWidget, QTableWidgetItem, QLineEdit,
    QTextEdit, QPlainTextEdit, QPushButton, QLabel, QMessageBox, QCheckBox,
    QScrollArea, QAbstractItemView, QHeaderView, QFileDialog,
    QStackedWidget, QProgressBar, QFrame, QTabWidget, QMenu, QWidgetAction, QSizePolicy,
    QButtonGroup, QStyle, QLayout, QBoxLayout, QToolButton,
    QStyledItemDelegate, QStyleOptionViewItem, QListWidget, QListWidgetItem,
    QComboBox, QSpinBox, QFormLayout, QGroupBox, QInputDialog, QDialog,
    QDialogButtonBox, QGraphicsOpacityEffect, QStatusBar, QAbstractButton, QTabBar,
)
from PySide6.QtCore import (
    QEasingCurve, QItemSelectionModel, QPoint, QPropertyAnimation, QTimer, QUrl, QEvent, Qt,
)
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtGui import QFont, QColor, QDesktopServices, QAction, QPainter, QPen

from ..db import InvoiceDB, is_pending_evidence_invoice
from ..db_backup import (
    create_verified_database_backup,
    restore_verified_database_backup,
    validate_sqlite_database,
)
from ..data_operation_gate import DataOperationGate
from ..date_input import canonical_iso_date
from .. import APP_VERSION
from ..config import PROJECT_ROOT, RUNTIME_DIR, load_config_safe, save_config
from ..export_paths import resolve_export_directory
from ..diagnostics import collect_app_info, export_diagnostics_zip
from ..reimbursement import amount_total, currency_total, currency_amounts, financial_rows, buyer_warning, format_amount_total, get_date_warning, format_currency_amount
from ..followup_state import (
    format_currency_totals,
    format_failure_item,
    group_pending_failures,
    pending_reimbursement_headline,
    pending_reimbursement_month_lines,
    reimbursement_history_entry_text,
    sync_history_entry_text,
    sync_reminder_state,
)
from ..review_status import TO_REVIEW, APPROVED, IGNORED, ERROR
from ..redownload import (
    REDOWNLOAD_MODE_BATCH,
    REDOWNLOAD_MODE_DETAIL_LINK_RETRY,
    RedownloadInvoiceSnapshot,
)
from ..review_query import ReviewColumnFilter, ReviewQuery
from ..log_privacy import PrivacyLogFilter, mask_email, sanitize_log_message
from .styles import (
    APP_STYLESHEET,
    PAGE_MARGIN,
    SECTION_GAP,
    SIDEBAR_COLLAPSED_WIDTH,
    SIDEBAR_EXPANDED_WIDTH,
)
from .motion import motion_duration
from .high_dpi import configure_high_dpi_platform
from .ui_components import (
    AdaptiveStackedWidget,
    CommandBar,
    ActivityTimeline,
    ChecklistRow,
    InlineErrorCard,
    LoadingCard,
    CompactFieldRow,
    CompactStatCard,
    DangerZone,
    ElidedTextLabel,
    MiddleElidedTextLabel,
    EntityList,
    EmptyStateCard,
    LogDrawer,
    PageStateStack,
    MoreMenuButton,
    ReadOnlyDetailPanel,
    SelectableSourceCard,
    SecondaryNavStack,
    SectionCard,
    ShortcutDisclosure,
    SummaryStrip,
    WrappedTextLabel,
    make_badge,
    make_button,
    make_filter_chip,
)
from .helpers import _mask_url, _read_manifest_summary, resolve_stored_path
from .invoice_detail_panel import InvoiceDetailCallbacks, InvoiceDetailPanel
from .log_diagnostics_mixin import LogDiagnosticsMixin, LOG_DRAWER_EXPANDED_HEIGHT
from .mobile_upload_session import MobileUploadSessionController, MobileUploadSessionPanel
from .design_tokens import DESIGN_V1_COLORS, DESIGN_V1_METRICS
from .api_key_dialog import ApiKeyDialog
from .dialog_form import style_dialog_form, complete_mailbox_address, MAILBOX_DOMAINS
from .icon_provider import IconProvider
from .page_layouts import DashboardPageLayout, SettingsPageLayout, TaskFlowPageLayout, WorkspacePageLayout
from .settings_common import CommonSettingsPage, ai_key_source_text, ai_status, render_ai_state, apply_settings_responsive_metrics
from .company_tax_profile import (
    CompanyTaxProfileDialog,
    refresh_company_tax_profile_status,
    save_company_tax_profile,
)
from .mailbox_feedback import connection_feedback, forget_connection_result, test_mailbox_connection
from .ui.components import SegmentControl, PageHeader
from .ui.components.elided_checkbox import ElidedCheckBox
from .preview_mixin import PreviewMixin, check_has_qt_pdf, get_qt_pdf_classes
from .performance_probe import (
    GuiStallDetector,
    PerformancePaintObserver,
    PerformanceProbe,
    performance_stage,
)
from .workers import (
    MaterialPreflightWorker,
    ClaimExportWorker,
    EmailScanWorker,
    ExportMigrationWorker,
    InvoiceRedownloadRequest,
    InvoiceRedownloadWorker,
    LocalImportWorker,
)
from .local_file_drop import LocalFileDropFilter
from .reparse_worker import (
    InvoiceReparseRequest,
    InvoiceReparseWorker,
    ReparseInvoiceSnapshot,
)
from .workbench_layout import clamp_vertical_split, metrics_for_size
from .workbench_settings import (
    migrate_legacy_workbench_settings,
    sync_workbench_settings,
    workbench_settings,
)
from .workbench_state import is_keyboard_input_target
from .column_filters import (
    COLUMN_DEFINITIONS,
    COLUMN_KEYS,
    COLUMN_LABELS,
    VISIBLE_COLUMN_DEFINITIONS,
    ColumnFilterPopup,
    has_active_filters,
    is_filter_active,
)

_log = logging.getLogger("invoice_fetch.gui.app")
_log.addFilter(PrivacyLogFilter())

# Center-stack order; shared by page switching and the deferred-refresh gate.
_MAIN_PAGE_INDEX = {
    "overview": 0,
    "review": 1,
    "imports": 2,
    "export": 3,
    "logs": 4,
    "settings": 5,
}

GITHUB_ISSUES_URL = "https://github.com/if16888/invoice-hub/issues/new/choose"
FEEDBACK_PRIVACY_NOTICE = (
    "请不要上传真实发票、receipt、水单、行程单、邮箱授权码、API Key、SQLite 数据库、"
    "Excel 报销包或完整下载链接。建议只上传应用生成的脱敏诊断包。"
)

DEFAULT_CATEGORY_OPTIONS = ["餐饮", "交通", "住宿", "办公", "通讯", "其他"]
CONFIG_CATEGORY_LABELS = {
    "hotel": "住宿",
    "taxi": "交通",
    "meal": "餐饮",
    "telecom": "通讯",
    "transport": "交通",
}


REDOWNLOAD_BUCKETS = (
    "file_restored",
    "metadata_refreshed",
    "duplicate_only",
    "download_failed",
    "no_candidate_link",
)

TABLE_BADGE_ROLE = int(Qt.UserRole) + 101
_SELECTION_ID_UNSET = object()
SORT_KEY_ROLE = int(Qt.UserRole) + 102
SORT_ID_ROLE = int(Qt.UserRole) + 103


class _SortableTableWidgetItem(QTableWidgetItem):
    """QTableWidgetItem whose ordering follows the column's semantic value."""

    def __lt__(self, other):
        mine = self.data(SORT_KEY_ROLE)
        theirs = other.data(SORT_KEY_ROLE) if isinstance(other, QTableWidgetItem) else None
        if mine is not None and theirs is not None:
            try:
                return mine < theirs
            except TypeError:
                return str(mine) < str(theirs)
        return super().__lt__(other)

# Actionable, non-blocking-first messages for claim reimbursement refusals.
# ``db.mark_claim_reimbursed`` must not leave a locked claim with unstamped
# members, so both refusals tell the user to rebuild the package first.
_CLAIM_REIMBURSEMENT_FAILURE_MESSAGES = {
    "claim_members_not_exported": (
        "该报销组还有发票不在最新一次导出的报销包中（例如待审核发票）。"
        "请重新导出，并在导出时包含这些发票（选择“导出已通过 + 待审核发票”）；"
        "确认新报销包完整后再标记已报销。"
    ),
    "confirmed_duplicate": (
        "本次导出包含已确认重复的票据，不能核销。请先核对原件与重复复核结论；"
        "若确认为重复，请不要使用该报销包申请报销。"
    ),
    "stale_export_run": (
        "当前核销引用的导出包不是最新一次导出，无法安全核销。"
        "请按最新导出的报销包重新导出后再标记已报销。"
    ),
}
_CLAIM_REIMBURSEMENT_DEFAULT_FAILURE_MESSAGE = "状态已变化或导出内容不匹配，请刷新后重试。"


def _claim_reimbursement_failure_message(last_error: str | None) -> str:
    """Map ``InvoiceDB.last_error`` from marking reimbursed to an actionable message."""
    return _CLAIM_REIMBURSEMENT_FAILURE_MESSAGES.get(
        str(last_error or ""), _CLAIM_REIMBURSEMENT_DEFAULT_FAILURE_MESSAGE
    )


@dataclass(frozen=True)
class ReviewViewState:
    """Single source of truth for review counts and selection state."""

    query_total: int
    loaded_count: int
    visible_count: int
    selected_count: int
    has_current_invoice: bool
    is_empty_result: bool
    active_filter: str
    search_text: str


class ReviewScopeResolutionError(RuntimeError):
    """Raised when the live review scope cannot be resolved safely."""

@dataclass
class ImportActivity:
    """Business-facing import outcome kept separate from diagnostic logs."""

    occurred_at: datetime
    source: str
    batch_id: str = ""
    scanned: int = 0
    classified: int = 0
    added: int = 0
    restored: int = 0
    duplicates: int = 0
    failed: int = 0
    status: str = "complete"
    new_invoice_ids: tuple[int, ...] = ()
    review_invoice_ids: tuple[int, ...] = ()
    duplicate_outcomes: tuple[dict, ...] = ()
    # Raw source paths are desktop-session-only and belong to the latest batch.
    local_failure_details: tuple[dict, ...] = field(default=(), repr=False)

def _v1_badge(kind: str) -> dict[str, str]:
    c = DESIGN_V1_COLORS
    colors = {
        "warning": {"fill": c["warning_surface"], "stroke": c["warning_border"], "text": c["warning_text"]},
        "success": {"fill": c["success_surface"], "stroke": c["success_border"], "text": c["success_text"]},
        "muted": {"fill": c["muted_surface"], "stroke": c["muted_border"], "text": c["muted_text"]},
        "danger": {"fill": c["danger_surface"], "stroke": c["danger_border"], "text": c["danger_text"]},
    }[kind]
    return colors


REVIEW_STATUS_BADGES = {
    "to_review": _v1_badge("warning"),
    "approved": _v1_badge("success"),
    "ignored": _v1_badge("muted"),
    "error": _v1_badge("danger"),
}

DATA_STATUS_BADGES = {
    "正常": _v1_badge("success"),
    "待补全": _v1_badge("warning"),
    "缺原件": _v1_badge("warning"),
    "缺证明": _v1_badge("danger"),
    "未识别": _v1_badge("danger"),
}


class QueueBadgeDelegate(QStyledItemDelegate):
    """Paint compact centered badges for queue-status cells."""

    def paint(self, painter, option, index):
        style = option.widget.style() if option.widget is not None else QApplication.style()
        base_option = QStyleOptionViewItem(option)
        self.initStyleOption(base_option, index)
        badge = index.data(TABLE_BADGE_ROLE)
        text = base_option.text
        base_option.text = ""
        style.drawControl(QStyle.CE_ItemViewItem, base_option, painter, option.widget)
        if not badge:
            text_option = QStyleOptionViewItem(option)
            self.initStyleOption(text_option, index)
            style.drawControl(QStyle.CE_ItemViewItem, text_option, painter, option.widget)
            return

        from .dark_mode import DARK_COLOR_MAP, dark_active

        colors = DARK_COLOR_MAP if dark_active() else {}
        fill = QColor(colors.get(badge["fill"].upper(), badge["fill"]))
        stroke = QColor(colors.get(badge["stroke"].upper(), badge["stroke"]))
        text_color = QColor(colors.get(badge["text"].upper(), badge["text"]))
        badge_rect = option.rect.adjusted(7, 4, -7, -4)
        if badge_rect.width() <= 8 or badge_rect.height() <= 4:
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(stroke, 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(badge_rect, 8, 8)
        painter.setPen(text_color)
        font = painter.font()
        font.setBold(True)
        base_point_size = font.pointSize()
        font.setPointSize(max(8, base_point_size - 1) if base_point_size > 0 else 8)
        painter.setFont(font)
        painter.drawText(
            badge_rect.adjusted(6, 0, -6, 0),
            Qt.AlignCenter,
            text,
        )
        painter.restore()


def _bucket_redownload_status(status: str) -> str:
    status = str(status or "")
    if status == "file_restored":
        return "file_restored"
    if status in {"metadata_refreshed", "manual_required", "recorded"}:
        return "metadata_refreshed"
    if status == "duplicate":
        return "duplicate_only"
    if status == "no_candidate_link":
        return "no_candidate_link"
    return "download_failed"


def _is_file_valid_and_openable(path) -> bool:
    if not path:
        return False
    try:
        if not os.path.exists(path):
            return False
        with open(path, "rb") as f:
            f.read(10)
        return True
    except Exception:
        return False


def _format_redownload_bucket_summary(count: int, buckets: dict, failure_details: list[str] | None = None) -> str:
    failure_details = failure_details or []
    msg = (
        f"已完成 {count} 张发票的重新下载流程！\n\n"
        f"原文件修复成功: {int(buckets.get('file_restored', 0) or 0)} 张\n"
        f"仅刷新元数据/待手动下载: {int(buckets.get('metadata_refreshed', 0) or 0)} 张\n"
        f"仅命中已有重复记录: {int(buckets.get('duplicate_only', 0) or 0)} 张\n"
        f"下载失败: {int(buckets.get('download_failed', 0) or 0)} 张\n"
        f"无候选链接: {int(buckets.get('no_candidate_link', 0) or 0)} 张"
    )
    if int(buckets.get("duplicate_only", 0) or 0) > 0 and int(buckets.get("file_restored", 0) or 0) == 0:
        msg += "\n\n已确认是已有发票，但未恢复原件文件。可能需要手动补充原件或稍后重试。"

    if failure_details:
        msg += "\n\n以下发票仍然失败:\n" + "\n".join(failure_details[:10])
        if len(failure_details) > 10:
            msg += f"\n... 以及其他 {len(failure_details) - 10} 个文件"
    return msg


class SingleTaskMailboxDialog(QDialog):
    def __init__(self, parent=None, account: dict | None = None, preset_id: str | None = None):
        super().__init__(parent)
        self._source_account = dict(account or {})
        self._preset_id = str(preset_id or self._source_account.get("provider") or "qq").strip()
        self._result_account: dict | None = None
        self._result_auth_code = ""

        self.setWindowTitle("邮箱账户配置")
        self.resize(540, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        form = QFormLayout()
        self.mailbox_form = form
        form.setSpacing(10)
        self.txt_name = QLineEdit()
        self.txt_email = QLineEdit()
        self.combo_provider = QComboBox()
        for label, key in [("QQ 邮箱", "qq"), ("网易 163", "netease_163"),
                           ("网易 126", "netease_126"), ("Gmail", "gmail"),
                           ("Outlook", "outlook"), ("其他 / 企业邮箱", "custom")]:
            self.combo_provider.addItem(label, key)
        self.txt_name.setPlaceholderText("选填，例如：工作邮箱")
        self.txt_email.setClearButtonEnabled(True)
        self.email_suffix = QLabel()
        self.email_suffix.setProperty("class", "EmailSuffix")
        email_row = QHBoxLayout()
        email_row.setSpacing(8)
        email_row.addWidget(self.txt_email, 1)
        email_row.addWidget(self.email_suffix)
        self.email_preview = QLabel()
        self.email_preview.setWordWrap(True)
        self.email_preview.setProperty("class", "DialogHint")
        self.btn_server_options = make_button("服务器设置", variant="secondary")
        self.btn_server_options.setIcon(IconProvider.icon("chevron_down"))
        self.btn_server_options.setToolTip("展开或收起 IMAP 服务器设置")
        self.btn_server_options.setCheckable(True)
        self.txt_server = QLineEdit()
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1, 65535)
        self.spin_port.setValue(993)
        self.chk_enabled = QCheckBox("启用此账号")
        self.chk_enabled.setChecked(True)
        self.chk_default = QCheckBox("设为默认扫描账号")
        self.combo_months = QComboBox()
        for months in (1, 3, 6, 12):
            self.combo_months.addItem(f"最近 {months} 个月", months)
        self.txt_auth_code = QLineEdit()
        self.txt_auth_code.setEchoMode(QLineEdit.Password)
        self.txt_auth_code.setPlaceholderText("仅在新增或补录授权码时填写")
        form.addRow("邮箱类型", self.combo_provider)
        form.addRow("邮箱账号", email_row)
        form.addRow("", self.email_preview)
        form.addRow("备注名称", self.txt_name)
        form.addRow("授权码", self.txt_auth_code)
        form.addRow("扫描范围", self.combo_months)
        form.addRow("", self.chk_enabled)
        form.addRow("", self.chk_default)
        form.addRow("", self.btn_server_options)
        form.addRow("IMAP 服务器", self.txt_server)
        form.addRow("端口", self.spin_port)
        layout.addLayout(form)
        style_dialog_form(self, layout, form, "添加邮箱" if not account else "编辑邮箱",
                          "选择邮箱类型后，只需填写账号；也支持粘贴完整邮箱地址。")
        self.lbl_form_error = QLabel()
        self.lbl_form_error.setWordWrap(True)
        self.lbl_form_error.setProperty("class", "DialogError")
        self.lbl_form_error.hide()
        layout.addWidget(self.lbl_form_error)

        footer = QHBoxLayout()
        footer.addStretch(1)
        btn_cancel = make_button("取消", variant="secondary")
        btn_cancel.clicked.connect(self.reject)
        btn_save = make_button("保存", variant="primary")
        btn_save.clicked.connect(self._accept_form)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_save)
        from .dialog_shell import add_dialog_footer
        add_dialog_footer(self, layout, footer)

        self.combo_provider.currentIndexChanged.connect(
            self._on_mailbox_provider_changed)
        self.txt_email.textChanged.connect(self._update_email_preview)
        self.btn_server_options.toggled.connect(self._show_server_options)
        self._load_initial_values()

    def _on_mailbox_provider_changed(self):
        self.txt_server.setProperty("auto_fill", True)
        self._apply_provider_defaults(self.combo_provider.currentData())

    def _update_email_preview(self):
        provider = self.combo_provider.currentData()
        value = self.txt_email.text().strip()
        if "@" in value and value != str(self._source_account.get("address") or ""):
            pasted_domain = value.rsplit("@", 1)[-1].lower()
            domain_providers = {domain: key for key, domain in MAILBOX_DOMAINS.items()}
            domain_providers.update({"foxmail.com": "qq", "googlemail.com": "gmail",
                                     "hotmail.com": "outlook", "live.com": "outlook"})
            detected = domain_providers.get(pasted_domain)
            if detected and detected != provider:
                self.combo_provider.setCurrentIndex(self.combo_provider.findData(detected))
                provider = detected
        domain = MAILBOX_DOMAINS.get(provider, "")
        self.email_suffix.setText(f"@{domain}" if domain else "")
        self.email_suffix.setVisible(bool(domain) and "@" not in value)
        self.txt_email.setPlaceholderText("输入账号或粘贴完整地址" if domain else "例如：name@company.com")
        address = complete_mailbox_address(value, provider)
        self.email_preview.setText(f"邮箱地址：{address}" if address else
                                   ("后缀会自动补全" if domain else "企业邮箱请填写完整地址"))
        self.lbl_form_error.hide()

    def _show_server_options(self, expanded):
        self.mailbox_form.setRowVisible(self.txt_server, expanded)
        self.mailbox_form.setRowVisible(self.spin_port, expanded)
        # Chevron makes the disclosure affordance explicit; the full-width
        # button otherwise reads like a disabled text field.
        self.btn_server_options.setIcon(
            IconProvider.icon("chevron_up" if expanded else "chevron_down")
        )

    def _provider_defaults(self, provider: str) -> tuple[str, int]:
        defaults = {
            "qq": ("imap.qq.com", 993),
            "netease_163": ("imap.163.com", 993),
            "netease_126": ("imap.126.com", 993),
            "gmail": ("imap.gmail.com", 993),
            "outlook": ("outlook.office365.com", 993),
            "custom": ("", 993),
        }
        return defaults.get(provider, ("", 993))

    def _apply_provider_defaults(self, provider: str) -> None:
        provider = str(provider or "").strip()
        server, port = self._provider_defaults(provider)
        if not self.txt_server.text().strip() or self.txt_server.property("auto_fill") is True:
            self.txt_server.setText(server)
            self.txt_server.setProperty("auto_fill", True)
        if self.spin_port.value() in {0, 993}:
            self.spin_port.setValue(port)
        self._update_email_preview()
        self.btn_server_options.setChecked(provider == "custom")
        self._show_server_options(provider == "custom")

    def _load_initial_values(self) -> None:
        account = self._source_account
        provider = str(account.get("provider") or self._preset_id or "qq").strip()
        self.combo_provider.setCurrentIndex(max(0, self.combo_provider.findData(provider)))
        self.txt_name.setText(str(account.get("name") or "").strip())
        self.txt_email.setText(str(account.get("address") or "").strip())
        imap_cfg = account.get("imap", {}) if isinstance(account.get("imap"), dict) else {}
        self.txt_server.setText(str(imap_cfg.get("server") or "").strip())
        self.txt_server.setProperty("auto_fill", not bool(self.txt_server.text().strip()))
        try:
            self.spin_port.setValue(int(imap_cfg.get("port") or 993))
        except (TypeError, ValueError):
            self.spin_port.setValue(993)
        self.chk_enabled.setChecked(bool(account.get("enabled", True)))
        self.chk_default.setChecked(bool(account.get("is_default", False)))
        months = int((account.get("search") or {}).get("months_back") or 3)
        if self.combo_months.findData(months) == -1:
            self.combo_months.addItem(f"最近 {months} 个月", months)
        self.combo_months.setCurrentIndex(self.combo_months.findData(months))
        self._apply_provider_defaults(provider)

    def _accept_form(self) -> None:
        provider = self.combo_provider.currentData()
        email = complete_mailbox_address(self.txt_email.text(), provider)
        if not email or email.count("@") != 1 or any(c.isspace() for c in email) or not all(email.split("@")) or "." not in email.split("@")[-1]:
            self.lbl_form_error.setText("请填写有效的邮箱账号或完整邮箱地址")
            self.lbl_form_error.show()
            self.txt_email.setFocus()
            return
        server = self.txt_server.text().strip()
        if not server:
            self.btn_server_options.setChecked(True)
            self.lbl_form_error.setText("请填写企业邮箱的 IMAP 服务器")
            self.lbl_form_error.show()
            self.txt_server.setFocus()
            return
        name = self.txt_name.text().strip() or email
        account = dict(self._source_account)
        account.update(
            {
                "mailbox_key": str(account.get("mailbox_key") or email).strip().lower(),
                "name": name,
                "address": email,
                "username": email,
                "provider": provider,
                "enabled": self.chk_enabled.isChecked(),
                "is_default": self.chk_default.isChecked(),
                "imap": {"server": server, "port": int(self.spin_port.value()), "ssl": True},
                "search": {"folder": "INBOX", "months_back": self.combo_months.currentData()},
            }
        )
        self._result_account = account
        self._result_auth_code = self.txt_auth_code.text().strip()
        self.accept()

    def get_result_account(self) -> tuple[dict, str]:
        return dict(self._result_account or {}), str(self._result_auth_code or "")


class _ImportOutcomeDetailsDialog(QDialog):
    """Scrollable, screen-bounded, plain-text import result detail."""

    def __init__(self, parent, detail_text, *, title, summary_text, object_name, details_name):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName(object_name)
        self.setModal(True)
        self.setSizeGripEnabled(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(10)

        summary = QLabel(summary_text, self)
        summary.setWordWrap(True)
        summary.setProperty("class", "DialogSummary")
        layout.addWidget(summary)

        self.details = QPlainTextEdit(self)
        self.details.setObjectName(details_name)
        self.details.setReadOnly(True)
        self.details.setPlainText(str(detail_text or ""))
        self.details.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.details.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.details.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        detail_font = QFont("Microsoft YaHei UI")
        detail_font.setPixelSize(12)
        self.details.setFont(detail_font)
        layout.addWidget(self.details, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        from .dialog_shell import apply_dialog_shell
        apply_dialog_shell(self, layout, self.windowTitle(), buttons=buttons)

        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.resize(720, 520)
        else:
            available = screen.availableGeometry()
            width = min(760, max(320, int(available.width() * 0.70)), max(320, available.width() - 32))
            height = min(560, max(240, int(available.height() * 0.74)), max(240, available.height() - 32))
            self.resize(width, height)


class DuplicateOutcomesDialog(_ImportOutcomeDetailsDialog):
    def __init__(self, parent=None, detail_text: str = "", duplicate_count: int = 0):
        super().__init__(parent, detail_text, title="重复项详情",
                         summary_text=f"本次发现 {max(0, int(duplicate_count or 0))} 个重复文件。可滚动查看完整判定依据。",
                         object_name="DuplicateOutcomesDialog", details_name="DuplicateOutcomesDetails")


class LocalImportFailuresDialog(_ImportOutcomeDetailsDialog):
    def __init__(self, parent=None, detail_text: str = "", failed_count: int = 0):
        super().__init__(parent, detail_text, title="本地导入失败明细",
                         summary_text=f"本次有 {failed_count} 个文件导入失败。请按原因处理；已入库的待补录材料不在此列。"
                                      "文件夹导入显示相对路径，拖放文件显示本地路径。",
                         object_name="LocalImportFailuresDialog", details_name="LocalImportFailureDetails")


class SingleTaskAiProfileDialog(QDialog):
    def __init__(self, parent=None, profile: dict | None = None):
        super().__init__(parent)
        self._source_profile = dict(profile or {})
        self._result_profile: dict | None = None

        self.setWindowTitle("AI 配置")
        self.resize(480, 280)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(10)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.combo_provider = QComboBox()
        self.combo_provider.addItems(["deepseek", "gemini", "openai"])
        self.txt_model = QLineEdit()
        self.chk_enabled = QCheckBox("启用 AI 提取与分类")
        form.addRow("AI 服务", self.combo_provider)
        form.addRow("模型", self.txt_model)
        form.addRow("", self.chk_enabled)
        layout.addLayout(form)
        style_dialog_form(self, layout, form, 'AI 配置', '选择服务并填写模型，保存后用于发票提取与分类。')

        footer = QHBoxLayout()
        footer.addStretch(1)
        btn_cancel = make_button("取消", variant="secondary")
        btn_cancel.clicked.connect(self.reject)
        btn_save = make_button("保存", variant="primary")
        btn_save.clicked.connect(self._accept_form)
        footer.addWidget(btn_cancel)
        footer.addWidget(btn_save)
        from .dialog_shell import add_dialog_footer
        add_dialog_footer(self, layout, footer)

        provider = str(self._source_profile.get("provider") or "deepseek").strip()
        model = str(self._source_profile.get("model") or "").strip()
        enabled = bool(self._source_profile.get("enabled", False))
        self.combo_provider.setCurrentText(provider)
        self.txt_model.setText(model)
        self.chk_enabled.setChecked(enabled)

    def _accept_form(self) -> None:
        provider = self.combo_provider.currentText().strip()
        model = self.txt_model.text().strip()
        if not provider or not model:
            QMessageBox.warning(self, "AI 配置不完整", "请先选择 AI 服务并填写模型。")
            return
        profile = dict(self._source_profile)
        profile.update(
            {
                "profile_id": str(profile.get("profile_id") or f"desktop-{provider}").strip(),
                "name": str(profile.get("name") or f"{provider} · {model}").strip(),
                "provider": provider,
                "model": model,
                "enabled": self.chk_enabled.isChecked(),
            }
        )
        self._result_profile = profile
        self.accept()

    def get_result_profile(self) -> dict:
        return dict(self._result_profile or {})


class InvoiceReviewApp(PreviewMixin, LogDiagnosticsMixin, QMainWindow):
    _NEW_CLAIM_VALUE = InvoiceDetailPanel.NEW_CLAIM_VALUE
    def __init__(self, db_path: Path, splash=None, startup_probe: bool = False):
        # Guard against invalid QFont point size warning (point size <= 0)
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFont
        app = QApplication.instance()
        if app:
            f = app.font()
            if f.pointSize() <= 0:
                f.setPointSize(9)
                app.setFont(f)

        super().__init__()
        # Create the native bar explicitly so PySide keeps the QStatusBar wrapper
        # (the lazy QMainWindow statusBar() can surface as a plain QWidget in an
        # isolated/offscreen process, which lacks the message API used below).
        self.setStatusBar(QStatusBar())
        self.setAcceptDrops(True)
        # Guard main window font as well
        f = self.font()
        if f.pointSize() <= 0:
            f.setPointSize(9)
            self.setFont(f)

        self.splash = splash
        self.startup_probe = startup_probe
        import time as _time_mod
        start_time = _time_mod.time()

        self._performance_probe = PerformanceProbe()
        self._performance_probe.set_sink(self._emit_performance_log)
        self._performance_paint_observer = None
        self._performance_stall_detector = None
        self._performance_list_trace = None
        self._performance_pending_completion = None
        self._performance_active_completion_trace = None
        self._performance_preview_trace = None
        self._performance_shutdown_trace = None

        self.db_path = db_path
        if self.splash:
            self.splash.show_message("正在打开本地数据库...", 40)
        self.config = load_config_safe()
        self._open_database(db_path)
        self._data_operation_gate = DataOperationGate()
        self._export_dir = resolve_export_directory(self.config)
        self._legacy_exports = (
            PROJECT_ROOT / "exports"
            if getattr(sys, "frozen", False)
            else PROJECT_ROOT / ".invoice-hub-no-legacy-exports"
        )
        self._export_migration = None
        self._export_migration_worker = None
        self._redownload_worker = None
        self._redownload_request_id = 0
        self._reparse_worker = None
        self._reparse_request_id = 0
        self._redownload_shutdown_pending = False
        self._shutdown_requested = False
        db_time = _time_mod.time()
        self.db_open_ms = int((db_time - start_time) * 1000)

        self.current_filter_status = None  # None means "All"
        self.invoices_list = []
        self.current_invoice = None
        self.supporting_doc_items = []
        self._invoice_snapshot = None
        self._suspend_dirty_tracking = False
        self._is_first_load = True
        self.column_filters: dict[str, dict] = {}
        self._column_filters_load_all = False
        self._column_filter_popup = None
        self._column_filter_header_press_pos: QPoint | None = None
        self._deferred_init_done = False
        self._first_load_notice = None
        self._last_scan_summary = {}
        self._sync_reminder_dismissed: set[str] = set()
        self._sync_reminder_keys: list[str] = []
        self._pending_issue_groups: list[dict] = []
        self._import_activities: list[ImportActivity] = []
        self._mobile_upload_processing = False
        self._review_scope_ids: tuple[int, ...] = ()
        self._review_scope_total = 0
        self._review_scope_has_restored = False
        self._review_scope_duplicate_outcomes: tuple[dict, ...] = ()
        # Completion handlers update the visible page and defer other summary
        # surfaces until they are opened. These are small invalidation flags,
        # not a second refresh coordinator.
        self.overview_dirty = False
        self.imports_dirty = False
        self.settings_dirty = False
        self.export_dirty = False
        # Pages that have been opened at least once.  Their first build is
        # eager; later refreshes are deferred while the page is hidden.
        self._visited_page_keys: set[str] = set()
        self._limited_first_load_active = False
        self._limited_first_load_total = 0
        self._select_row_hint = -1  # hint for post-delete row selection
        self._left_splitter_sizes_initialized = False
        self._review_detail_collapsed = False
        self._review_detail_restore_width = None
        self._nav_collapsed_manual: bool | None = None
        self._show_after_deferred_init = bool(self.splash)

        self.setWindowTitle(f"Invoice Hub {APP_VERSION} - 发票审核与报销整理")

        if self.startup_probe:
            self._init_ui_probe()
            init_time = _time_mod.time()
            self.gui_init_ms = int((init_time - db_time) * 1000)
            return

        # Set premium business window icon
        logo_path = Path(__file__).resolve().parent / "assets" / "logo_icon.png"
        if logo_path.exists():
            from PySide6.QtGui import QIcon
            self.setWindowIcon(QIcon(str(logo_path)))
        self.resize(1150, 850)
        self.setStyleSheet(APP_STYLESHEET)
        from .dark_mode import apply_app_theme as _apply_app_theme
        _apply_app_theme(QApplication.instance())
        from .dialog_shell import install_dialog_presentation
        try:
            if self.splash:
                self.splash.show_message("正在初始化界面布局...", 70)
            self._init_ui()
        finally:
            # Avoid filtering every widget-construction event. Install before
            # reveal/deferred work, or before propagating a construction error.
            install_dialog_presentation(QApplication.instance())
        self._local_file_drop_filter = LocalFileDropFilter(self)
        self._init_performance_observation()
        self._scan_stage_display = "准备连接"
        self._scan_stage_counts = {}
        self._scan_elapsed_timer = QTimer(self)
        self._scan_elapsed_timer.timeout.connect(self._refresh_scan_elapsed)
        self._restore_splitter_prefs()
        init_time = _time_mod.time()
        self.gui_init_ms = int((init_time - db_time) * 1000)

        # Startup responsiveness logs
        self.write_log(f" [系统启动] GUI Import/Load Start: 正在初始化界面主框架...")
        self.write_log(f" [系统启动] DB Open Complete: 成功打开本地 SQLite 数据库 (耗时: {db_time - start_time:.4f}秒)")
        self.write_log(f" [系统启动] GUI Init Complete: UI 工作流外壳与部件构建完成 (耗时: {init_time - db_time:.4f}秒)")

        # Register deferred load
        QTimer.singleShot(50, self._deferred_init)

    def _emit_performance_log(self, message: str) -> None:
        """Mirror opt-in performance lines into the normal redacted log sink."""

        if hasattr(self, "txt_log"):
            self.write_log(message)
        else:
            _log.info(message)

    def _init_performance_observation(self) -> None:
        if not self._performance_probe.enabled:
            return
        observer = PerformancePaintObserver(self._performance_probe, self)
        observer.observe("overview", self.overview_page)
        observer.observe("review", self.review_page)
        observer.observe("imports", self.imports_page)
        observer.observe("preview", self.preview_stack)
        self._performance_paint_observer = observer
        self._performance_stall_detector = GuiStallDetector(
            self._performance_probe,
            self,
        )
        self._performance_stall_detector.start()

    def _performance_current_surface(self) -> str:
        index = self.center_stack.currentIndex() if hasattr(self, "center_stack") else 1
        return {
            0: "overview",
            1: "review",
            2: "imports",
            5: "settings",
        }.get(index, "review")

    def _performance_arm_paint(
        self,
        surface: str,
        trace,
        *,
        first_paint_stage: str = "first_paint",
        interactive_stage: str = "interactive",
    ) -> None:
        if trace is None:
            return
        observer = self._performance_paint_observer
        if observer is None:
            trace.finish("paint_unobserved", surface=surface)
            return
        observer.arm(
            surface,
            trace,
            first_paint_stage=first_paint_stage,
            interactive_stage=interactive_stage,
        )

    def _performance_request_completion_paint(self, trace, surface: str | None = None) -> None:
        if trace is None:
            return
        trace.mark("T4_page_switch_requested")
        self._performance_pending_completion = (
            surface or self._performance_current_surface(),
            trace,
        )

    def _performance_consume_completion_paint(self, surface: str) -> None:
        pending = self._performance_pending_completion
        self._performance_pending_completion = None
        if pending is None:
            return
        pending_surface, trace = pending
        if pending_surface != surface:
            trace.finish("paint_surface_changed", surface=surface)
            return
        self._performance_arm_paint(
            surface,
            trace,
            first_paint_stage="T5_first_paint",
            interactive_stage="T6_interactive",
        )

    def _performance_mark_list(self, stage: str) -> None:
        trace = self._performance_list_trace
        if trace is not None:
            trace.mark(stage)

    def _performance_completion_call(
        self,
        trace,
        name: str,
        callback,
        *args,
        surface: str | None = None,
        **kwargs,
    ):
        """Measure one existing completion-path call without changing it.

        The helper is deliberately opt-in through the already opt-in
        ``PerformanceProbe``.  It records ordinal calls (for example,
        ``load_invoices_1`` and ``load_invoices_2``), elapsed time, and whether
        the target surface was visible before the call.  No callback is
        skipped, reordered, or made asynchronous by this observer.
        """

        if trace is None:
            return callback(*args, **kwargs)

        call_count_key = f"{name}_count"
        ordinal = int(trace.fields.get(call_count_key, 0) or 0) + 1
        trace.fields[call_count_key] = ordinal
        target_surface = surface or self._performance_current_surface()
        current_surface = self._performance_current_surface()
        visible = current_surface == target_surface
        stage_name = f"{name}_{ordinal}"
        started_at = trace.probe.clock()
        trace.probe.mark_event(
            trace.event,
            "begin",
            stage_name=stage_name,
            call=name,
            ordinal=ordinal,
            surface=target_surface,
            visible=visible,
        )
        try:
            return callback(*args, **kwargs)
        finally:
            elapsed_ms = max(0.0, (trace.probe.clock() - started_at) * 1000.0)
            trace.fields[f"{name}_{ordinal}_ms"] = elapsed_ms
            trace.fields[f"{name}_{ordinal}_visible"] = visible
            total_key = f"{name}_total_ms"
            trace.fields[total_key] = float(trace.fields.get(total_key, 0.0) or 0.0) + elapsed_ms
            trace.probe.mark_event(
                trace.event,
                "end",
                stage_name=stage_name,
                call=name,
                ordinal=ordinal,
                surface=target_surface,
                visible=visible,
                elapsed_ms=elapsed_ms,
            )

    def _start_export_migration(self):
        """Start legacy export migration after the main window is constructed."""
        if getattr(self, "_shutdown_requested", False):
            return
        if not self._legacy_exports.is_dir():
            return
        if not self._data_operation_gate.try_acquire("旧导出目录迁移"):
            return
        worker = ExportMigrationWorker(
            self._legacy_exports,
            self._export_dir,
            parent=self,
        )
        self._export_migration_worker = worker
        worker.progress.connect(self._export_migration_progress)
        worker.finished.connect(self._export_migration_finished)
        worker.error.connect(self._export_migration_error)
        self.statusBar().showMessage("正在迁移旧导出文件…", 4000)
        try:
            worker.start()
        except Exception:
            self._end_data_operation("旧导出目录迁移")
            raise

    def _data_operation_busy_reason(self) -> str:
        gate_reason = self._data_operation_gate.busy_reason()
        if gate_reason:
            return gate_reason
        for _attr, label, worker in self._active_background_workers():
            is_running = getattr(worker, "isRunning", None)
            if callable(is_running) and is_running():
                return label
        controller = getattr(self, "mobile_upload_controller", None)
        if controller is not None and (
            bool(getattr(controller, "is_starting", False))
            or getattr(controller, "server", None) is not None
        ):
            return "手机上传"
        return ""

    def _worker_callback_allowed(self) -> bool:
        """Reject queued worker callbacks after shutdown has started."""
        return not getattr(self, "_shutdown_requested", False)

    def _active_background_workers(self):
        """Return every worker owned by this window and its operation label."""
        for attr, label in (
            ("scan_worker", "邮箱扫描"),
            ("import_worker", "本地导入"),
            ("_export_migration_worker", "旧导出目录迁移"),
            ("claim_export_worker", "报销组导出"),
            ("_overview_preflight_worker", "工作台材料检查"),
            ("_export_preflight_worker", "导出材料检查"),
            ("_hci_history_worker", "历史记录重检"),
            ("_redownload_worker", "重新下载发票"),
            ("_reparse_worker", "重新解析发票"),
            ("_complete_backup_worker", "完整备份操作"),
        ):
            worker = getattr(self, attr, None)
            if worker is not None:
                yield attr, label, worker
        for request_id, worker in getattr(self, "_settings_mailbox_test_workers", {}).items():
            if worker is not None:
                yield f"settings_mailbox_test_{request_id}", "邮箱连接测试", worker

    @staticmethod
    def _disconnect_worker_signals(worker) -> None:
        """Stop queued worker callbacks from targeting a closing window."""
        for signal_name in (
            "progress", "log", "stage", "result", "success", "finished", "error", "cancelled",
            "finished_result", "failed",
        ):
            signal = getattr(worker, signal_name, None)
            disconnect = getattr(signal, "disconnect", None)
            if callable(disconnect):
                try:
                    disconnect()
                except (RuntimeError, TypeError):
                    pass

    def _shutdown_background_workers(self, wait_ms: int = 50) -> bool:
        """Request cooperative worker shutdown without blocking the GUI indefinitely."""
        running = []
        for attr, label, worker in self._active_background_workers():
            is_running = getattr(worker, "isRunning", None)
            if not callable(is_running) or not is_running():
                self._disconnect_worker_signals(worker)
                self._end_data_operation(label)
                continue
            self._disconnect_worker_signals(worker)
            block_signals = getattr(worker, "blockSignals", None)
            if callable(block_signals):
                block_signals(True)
            request_cancel = getattr(worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            running.append((attr, label, worker))

        all_stopped = True
        bounded_wait_ms = max(0, int(wait_ms))
        for attr, label, worker in running:
            wait = getattr(worker, "wait", None)
            if callable(wait) and bounded_wait_ms:
                try:
                    wait(bounded_wait_ms)
                except TypeError:
                    # Never fall back to wait() without a timeout.  Non-QThread
                    # test doubles or foreign workers are handled by polling.
                    pass
            is_running = getattr(worker, "isRunning", None)
            if callable(is_running) and is_running():
                all_stopped = False
                continue
            if attr == "_export_migration_worker" and getattr(worker, "result", None) is not None:
                self._export_migration = worker.result
            self._end_data_operation(label)

        return all_stopped

    def _try_begin_data_operation(self, operation: str, *, notify: bool = True) -> bool:
        if getattr(self, "_shutdown_requested", False):
            return False
        busy = self._data_operation_busy_reason()
        if busy:
            if notify:
                QMessageBox.warning(
                    self,
                    "暂时无法执行",
                    f"{busy}正在运行，请完成或取消后再试。",
                )
            return False
        if self._data_operation_gate.try_acquire(operation):
            return True
        if notify:
            current = self._data_operation_gate.busy_reason() or "其他数据操作"
            QMessageBox.warning(self, "暂时无法执行", f"{current}正在运行，请完成后再试。")
        return False

    def _end_data_operation(self, operation: str) -> None:
        if self._data_operation_gate.owner != operation:
            return
        try:
            self._data_operation_gate.release(operation)
        except RuntimeError:
            _log.warning("data operation gate release mismatch: %s", operation)

    def _export_migration_progress(self, progress: dict):
        if not self._worker_callback_allowed():
            return
        processed = int(progress.get("processed", 0) or 0)
        total = int(progress.get("total", 0) or 0)
        copied = int(progress.get("copied", 0) or 0)
        conflicts = int(progress.get("conflicts", 0) or 0)
        failed = int(progress.get("failed", 0) or 0)
        self.statusBar().showMessage(
            f"正在迁移旧导出文件：{processed}/{total}，已复制 {copied}，"
            f"冲突 {conflicts}，失败 {failed}",
            4000,
        )

    def _export_migration_finished(self, result):
        if not self._worker_callback_allowed():
            return
        self._end_data_operation("旧导出目录迁移")
        self._export_migration = result
        if result.failures or result.source_remains:
            message = "旧导出目录迁移未完成，源文件已保留。"
        else:
            message = (
                f"旧导出目录迁移完成：处理 {result.processed}/{result.total}，"
                f"复制 {result.copied}，冲突 {result.conflicts}。"
            )
        self.statusBar().showMessage(message, 8000)
        if result.attempted:
            QTimer.singleShot(0, self._show_export_migration_result)

    def _export_migration_error(self, message: str):
        if not self._worker_callback_allowed():
            return
        self._end_data_operation("旧导出目录迁移")
        self.statusBar().showMessage(f"旧导出目录迁移失败：{message}", 8000)

    def _show_export_migration_result(self):
        if not self._worker_callback_allowed():
            return
        if (
            (self.property("startupSurfacePrepared") and not self.property("startupRevealCompleted"))
            or not self.isVisible()
        ):
            # The migration may finish while startup is still settling behind
            # the splash. Never raise its modal result before the main window.
            QTimer.singleShot(100, self._show_export_migration_result)
            return
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            # Keep background migration feedback from interrupting a dialog
            # the user opened after launch; report it at the next quiet turn.
            QTimer.singleShot(250, self._show_export_migration_result)
            return
        result = self._export_migration
        if result is None:
            return
        if result.failures or result.source_remains:
            QMessageBox.warning(
                self,
                "旧导出目录迁移未完成",
                "部分旧导出文件未能迁移，源文件已保留。\n"
                f"旧目录: {result.source}\n新目录: {result.destination}\n"
                "请确认目录权限或磁盘空间后重启应用重试。",
            )
        elif result.copied or result.conflicts:
            QMessageBox.information(
                self,
                "导出目录已迁移",
                f"已将 {result.copied + result.conflicts} 个旧导出文件安全迁移到用户文档目录。\n"
                f"新目录: {result.destination}",
            )

    def _deferred_init(self):
        # If the window has already been closed or DB closed (e.g. during rapid unit tests), bypass!
        if not hasattr(self, "db") or self.db is None or not self.db.is_open:
            return
        if getattr(self, "_deferred_init_done", False):
            return
        self._deferred_init_done = True

        import time as _time_mod
        start_time = _time_mod.time()
        if self.splash:
            self.splash.show_message("正在加载发票列表...", 90)

        try:
            self._load_invoices()
            self._load_claims()
        except Exception as e:
            # Show a user-visible warning or status bar message instead of silently swallowing the error!
            err_msg = f"发票列表加载失败: {e}"
            _log.error(err_msg)
            self.statusBar().showMessage(err_msg, 6000)
            self.write_log(f"注意 [加载失败] {err_msg}")
            # Ensure splash screen closes even if load fails so GUI doesn't get blocked
            if self.splash:
                self.splash.close()
            if self._show_after_deferred_init:
                self._show_after_deferred_init = False
                self.show()
            return

        load_time = _time_mod.time()
        self.first_load_ms = int((load_time - start_time) * 1000)

        # Close splash screen
        if self.splash:
            self.splash.show_message("加载完成！", 100)
            self.splash.close()
        if self._show_after_deferred_init:
            self._show_after_deferred_init = False
            self.show()

        self.write_log(f" [系统启动] First Invoice List Loaded: 成功检索并渲染首批数据 (耗时: {load_time - start_time:.4f}秒)")
        # Paging is explained by the record count and its tooltip. Keep startup
        # guidance out of the shared status bar when moving to another task.
        self._start_export_migration()

    def closeEvent(self, event):
        if not self._persist_invoice_note():
            event.ignore()
            return
        self._shutdown_requested = True
        shutdown_trace = self._performance_shutdown_trace
        if shutdown_trace is None:
            shutdown_trace = self._performance_probe.begin("shutdown")
            self._performance_shutdown_trace = shutdown_trace
            if shutdown_trace is not None:
                shutdown_trace.mark("close_requested")

        controller = getattr(self, "mobile_upload_controller", None)
        if controller is not None:
            if shutdown_trace is not None:
                self._performance_probe.active_stage = "mobile_shutdown"
            with performance_stage(
                "shutdown",
                "mobile_controller_shutdown",
                session_exists=controller.server is not None or controller.session is not None,
                server_active=controller.server is not None,
                starting=controller.is_starting,
                timeout_ms=5000,
            ):
                mobile_stopped = controller.shutdown()
            if shutdown_trace is not None:
                shutdown_trace.mark("mobile_shutdown")
            if not mobile_stopped:
                self._close_pending = True
                self.statusBar().showMessage("正在停止手机上传服务，请稍候…")
                event.ignore()
                return
        self._close_pending = False

        # A redownload may be inside a Playwright/HTTP operation which has no
        # immediate cancellation boundary.  Keep the window alive and let the
        # worker finish cooperatively; its callbacks are guarded by
        # ``_shutdown_requested`` and cannot touch the closing UI.
        redownload_worker = getattr(self, "_redownload_worker", None)
        if (
            redownload_worker is not None
            and callable(getattr(redownload_worker, "isRunning", None))
            and redownload_worker.isRunning()
        ):
            self._redownload_shutdown_pending = True
            request_cancel = getattr(redownload_worker, "request_cancel", None)
            if callable(request_cancel):
                request_cancel()
            self.statusBar().showMessage("正在安全停止重新下载，请稍候…")
            event.ignore()
            return

        running_workers = [
            (label, worker)
            for _attr, label, worker in self._active_background_workers()
            if callable(getattr(worker, "isRunning", None)) and worker.isRunning()
        ]
        if running_workers:
            labels = "、".join(label for label, _worker in running_workers)
            self.statusBar().showMessage(f"正在安全停止后台操作：{labels}，请稍候…")
        if shutdown_trace is not None and running_workers:
            self._performance_probe.active_stage = "worker_shutdown"
        with performance_stage(
            "shutdown",
            "background_worker_shutdown",
            active=bool(running_workers),
            worker_count=len(running_workers),
            timeout_requested=50,
        ):
            workers_stopped = self._shutdown_background_workers(wait_ms=50)
        if not workers_stopped:
            self._close_pending = True
            self.statusBar().showMessage("正在安全停止后台操作，窗口仍可响应，请稍候…")
            event.ignore()
            if not getattr(self, "_worker_shutdown_retry_scheduled", False):
                self._worker_shutdown_retry_scheduled = True
                QTimer.singleShot(100, self._retry_close_after_worker_shutdown)
            return
        if shutdown_trace is not None and running_workers:
            shutdown_trace.mark("worker_shutdown")
        if shutdown_trace is not None:
            self._performance_probe.active_stage = "settings_flush"
        with performance_stage(
            "shutdown",
            "settings_flush",
            active=True,
            timeout_requested="none",
        ):
            self._save_splitter_prefs()
        if shutdown_trace is not None:
            self._performance_probe.active_stage = "db_close"
        with performance_stage(
            "shutdown",
            "sqlite_close_call",
            active=self.db.is_open,
            timeout_requested="none",
        ):
            self.db.close()
        if shutdown_trace is not None:
            self._performance_probe.active_stage = "close_event_accept"
            shutdown_trace.mark("close_event_accepted")
        self._close_pending = False
        self._worker_shutdown_retry_scheduled = False
        drop_filter = getattr(self, "_local_file_drop_filter", None)
        app = QApplication.instance()
        if app is not None and drop_filter is not None:
            app.removeEventFilter(drop_filter)
        event.accept()
        if shutdown_trace is not None:
            self._performance_probe.active_stage = "window_hide"
            QTimer.singleShot(0, self._finish_shutdown_performance)

    def _finish_shutdown_performance(self) -> None:
        trace = self._performance_shutdown_trace
        if trace is None:
            return
        if self._performance_stall_detector is not None:
            self._performance_stall_detector.stop()
        trace.finish("window_hidden", visible=self.isVisible())
        self._performance_shutdown_trace = None

    def _retry_close_after_mobile_shutdown(self):
        if getattr(self, "_close_pending", False):
            QTimer.singleShot(0, self.close)

    def _retry_close_after_worker_shutdown(self):
        """Poll worker completion without blocking the Qt GUI thread."""
        self._worker_shutdown_retry_scheduled = False
        if not getattr(self, "_close_pending", False):
            return
        running = [
            worker
            for _attr, _label, worker in self._active_background_workers()
            if callable(getattr(worker, "isRunning", None)) and worker.isRunning()
        ]
        if running:
            self._worker_shutdown_retry_scheduled = True
            QTimer.singleShot(100, self._retry_close_after_worker_shutdown)
            return
        QTimer.singleShot(0, self.close)

    def _init_ui_probe(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

    def _apply_workbench_metrics(self, width: int | None = None, height: int | None = None):
        w = width if (width is not None and width > 0) else (self.width() if self.width() > 0 else 1440)
        h = height if (height is not None and height > 0) else (self.height() if self.height() > 0 else 900)
        metrics = metrics_for_size(w, h)
        # Preserve the automatic compact default, while honouring an explicit
        # user choice even in a medium-width desktop window.  Imports needs
        # both states to remain usable: collapsing reclaims space, but an
        # expanded navigation rail must not make the mobile task fall back to
        # its narrow embedded layout.
        if self._nav_collapsed_manual is None:
            nav_collapsed = metrics.nav_collapsed
        else:
            nav_collapsed = bool(self._nav_collapsed_manual)
        self._nav_compact = nav_collapsed
        self.txt_search.setPlaceholderText("搜索票号、销售方或金额  Ctrl+F")
        self.txt_search.setToolTip("搜索票号、销售方、购买方、金额或邮件主题（Ctrl+F）")
        nav_width = (
            SIDEBAR_COLLAPSED_WIDTH
            if nav_collapsed
            else max(metrics.nav_width, SIDEBAR_EXPANDED_WIDTH)
        )
        self.workbench_nav.setMaximumWidth(16777215)
        self.workbench_nav.setMinimumWidth(nav_width)
        self.workbench_nav.setMaximumWidth(nav_width)
        from .review_layout import REVIEW_ROW_HEIGHT
        row_h = REVIEW_ROW_HEIGHT
        self.table.verticalHeader().setDefaultSectionSize(row_h)
        self.table.verticalHeader().setMinimumSectionSize(row_h)
        self.table.verticalHeader().setMaximumSectionSize(row_h + 4)
        from .review_layout import DETAIL_MAX_WIDTH, DETAIL_MIN_WIDTH
        if self._review_detail_collapsed:
            self._detail_panel.setMinimumWidth(0)
            self._detail_panel.setMaximumWidth(0)
        else:
            self._detail_panel.setMinimumWidth(DETAIL_MIN_WIDTH)
            self._detail_panel.setMaximumWidth(DETAIL_MAX_WIDTH)
        min_window_width = 1040 if metrics.compact else 1280
        self.setMinimumSize(min_window_width, 530)
        if hasattr(self, "thumbnail_rail"):
            self.thumbnail_rail.setFixedWidth(metrics.thumbnail_width)

        self.btn_toolbar_user.setMinimumWidth(96 if not metrics.compact else 84)
        self.status_segment_control.refresh_geometry()
        self.workbench_nav_title.setVisible(not nav_collapsed)
        self.workbench_nav_subtitle.setVisible(not nav_collapsed)
        self.workbench_nav_spacer.setVisible(not nav_collapsed)
        for key, button in self.workbench_nav_buttons.items():
            full_text = self._workbench_nav_button_texts.get(key, "")
            target_text = "" if nav_collapsed else full_text
            if button.text() != target_text:
                button.setText(target_text)
            target_tip = full_text if nav_collapsed else ""
            if button.toolTip() != target_tip:
                button.setToolTip(target_tip)
            # Collapsed buttons have no visible text; the accessible name is
            # the only label a screen reader (or UI automation) can announce.
            if button.accessibleName() != full_text:
                button.setAccessibleName(full_text)
            # Collapsing the rail must not remove primary navigation from
            # the keyboard focus chain.  Checked state remains the page
            # indicator; focus styling is an independent accessibility state.
            button.setFocusPolicy(Qt.TabFocus)
            if button.property("collapsed") != nav_collapsed:
                button.setProperty("collapsed", nav_collapsed)
                button.setMinimumHeight(36 if not nav_collapsed else 44)
                button.style().unpolish(button)
                button.style().polish(button)
        if self.btn_collapse_nav.property("collapsed") != nav_collapsed:
            self.btn_collapse_nav.setText("" if nav_collapsed else "收起侧边栏")
            self.btn_collapse_nav.setToolTip("展开侧边栏" if nav_collapsed else "收起侧边栏")
            self.btn_collapse_nav.setIcon(IconProvider.icon("expand" if nav_collapsed else "collapse"))
            self.btn_collapse_nav.setProperty("collapsed", nav_collapsed)
            self.btn_collapse_nav.style().unpolish(self.btn_collapse_nav)
            self.btn_collapse_nav.style().polish(self.btn_collapse_nav)
        self.btn_collapse_nav.setVisible(True)
        if self.btn_shortcut_help.property("unifiedHelpEntry"):
            help_text = self.btn_shortcut_help.toolTip() or "查看审核快捷键"
        else:
            help_text = self.btn_shortcut_help.accessibleName() or self.btn_shortcut_help.text()
        collapse_tip = self.btn_collapse_nav.toolTip()
        self.btn_shortcut_help.setAccessibleName(help_text)
        self.btn_shortcut_help.setToolTip(help_text)
        target_help = "" if nav_collapsed else help_text
        if self.btn_shortcut_help.text() != target_help:
            self.btn_shortcut_help.setText(target_help)
        self.btn_collapse_nav.setAccessibleName(collapse_tip)
        if nav_collapsed:
            self.btn_shortcut_help.setFixedSize(40, 40)
            self.btn_collapse_nav.setFixedSize(40, 40)
        else:
            self.btn_shortcut_help.setMinimumSize(0, 32)
            self.btn_shortcut_help.setMaximumSize(16777215, 16777215)
            self.btn_collapse_nav.setMinimumSize(0, 32)
            self.btn_collapse_nav.setMaximumSize(16777215, 16777215)
        self.main_splitter.setStretchFactor(0, 1)
        self.main_splitter.setStretchFactor(1, 0)
        if hasattr(self, "imports_shell_layout"):
            self._apply_import_workspace_layout(w)
        if hasattr(self, "settings_tabs"):
            apply_settings_responsive_metrics(self, w)
        if not self._left_splitter_sizes_initialized:
            self._left_splitter_sizes_initialized = True

    def _toggle_workbench_nav_collapsed(self):
        w = self.width() or 1150
        metrics = metrics_for_size(w, self.height() or 850)
        if self._nav_collapsed_manual is None:
            nav_collapsed = metrics.nav_collapsed
        else:
            nav_collapsed = bool(self._nav_collapsed_manual)
        self._nav_collapsed_manual = not nav_collapsed
        settings = workbench_settings()
        settings.setValue("nav_collapsed_manual", self._nav_collapsed_manual)
        sync_workbench_settings(settings)
        self._apply_workbench_metrics()

    def _toggle_review_detail_panel(self):
        if (
            getattr(self, "center_stack", None) is None
            or self.center_stack.currentWidget() is not self.review_page
        ):
            return
        splitter = getattr(self, "main_splitter", None)
        detail = getattr(self, "_detail_panel", None)
        if splitter is None or detail is None or splitter.count() < 2:
            return

        sizes = splitter.sizes()
        available = max(0, int(splitter.width()) - splitter.handleWidth())
        if not self._review_detail_collapsed:
            current_detail_width = sizes[1] if len(sizes) > 1 else detail.width()
            if current_detail_width > 0:
                self._review_detail_restore_width = current_detail_width
            self._review_detail_collapsed = True
            detail.setMinimumWidth(0)
            detail.setMaximumWidth(0)
            splitter.setSizes([available, 0])
        else:
            from .review_layout import DETAIL_MAX_WIDTH, DETAIL_MIN_WIDTH, MIN_WORKSPACE_WIDTH
            self._review_detail_collapsed = False
            detail.setMinimumWidth(DETAIL_MIN_WIDTH)
            detail.setMaximumWidth(DETAIL_MAX_WIDTH)
            requested = self._review_detail_restore_width or DETAIL_MIN_WIDTH
            detail_width = max(DETAIL_MIN_WIDTH, min(DETAIL_MAX_WIDTH, int(requested)))
            if available > 0:
                detail_width = min(detail_width, max(DETAIL_MIN_WIDTH, available - MIN_WORKSPACE_WIDTH))
                splitter.setSizes([max(MIN_WORKSPACE_WIDTH, available - detail_width), detail_width])

        self._update_review_detail_toggle_button()
        settings = workbench_settings()
        settings.setValue("review_detail_collapsed", self._review_detail_collapsed)
        sync_workbench_settings(settings)
        if hasattr(self, "_splitter_save_timer"):
            self._splitter_save_timer.start()

    def _update_review_detail_toggle_button(self):
        button = getattr(self, "btn_toggle_review_detail", None)
        if button is None:
            return
        label = "展开详情" if self._review_detail_collapsed else "收起详情"
        button.setText(label)
        button.setToolTip(
            "显示发票详情面板"
            if self._review_detail_collapsed
            else "隐藏发票详情面板，为列表和票面预览留出空间"
        )
        button.setAccessibleName(button.toolTip())

    def resize(self, *args):
        super().resize(*args)
        if hasattr(self, "main_splitter") and hasattr(self, "_detail_panel"):
            if len(args) == 2:
                self._apply_workbench_metrics(args[0], args[1])
            elif len(args) == 1 and hasattr(args[0], "width"):
                self._apply_workbench_metrics(args[0].width(), args[0].height())

    def _position_batch_review_bar(self) -> None:
        # The footer participates in layout so it cannot cover selectable rows.
        bar = getattr(self, "batch_review_bar", None)
        if bar is not None:
            bar.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "main_splitter") and hasattr(self, "_detail_panel"):
            self._apply_workbench_metrics(event.size().width(), event.size().height())

    def _save_splitter_prefs(self):
        settings = workbench_settings()
        if hasattr(self, "main_splitter"):
            settings.setValue("splitter/main", self.main_splitter.sizes())
            main_sizes = self.main_splitter.sizes()
            if not self._review_detail_collapsed and len(main_sizes) > 1 and main_sizes[1] > 0:
                self._review_detail_restore_width = main_sizes[1]
                settings.setValue("splitter/review_detail_restore_width", main_sizes[1])
        if hasattr(self, "left_splitter"):
            settings.setValue("splitter/left", self.left_splitter.sizes())
        if hasattr(self, "shortcut_disclosure"):
            settings.setValue("shortcut_help_expanded", self.shortcut_disclosure.is_expanded())
        settings.setValue("review_detail_collapsed", self._review_detail_collapsed)
        if self._nav_collapsed_manual is None:
            settings.remove("nav_collapsed_manual")
        else:
            settings.setValue("nav_collapsed_manual", self._nav_collapsed_manual)
        sync_workbench_settings(settings)

    def _on_main_splitter_moved(self, _position: int, _index: int) -> None:
        if (
            not self._review_detail_collapsed
            and getattr(self, "center_stack", None) is not None
            and self.center_stack.currentWidget() is self.review_page
        ):
            sizes = self.main_splitter.sizes()
            if len(sizes) > 1 and sizes[1] > 0:
                # Keep the live user choice in memory immediately so a queued
                # responsive reflow cannot replace it with the default width.
                self._review_detail_restore_width = sizes[1]
        if hasattr(self, "_splitter_save_timer"):
            self._splitter_save_timer.start()

    def _restore_splitter_prefs(self):
        settings = workbench_settings()
        migrate_legacy_workbench_settings(settings)
        self._review_detail_collapsed = settings.value("review_detail_collapsed", False, type=bool)
        try:
            saved_detail_width = int(settings.value("splitter/review_detail_restore_width", 0) or 0)
            if saved_detail_width > 0:
                self._review_detail_restore_width = saved_detail_width
        except (TypeError, ValueError):
            self._review_detail_restore_width = None
        main_sizes = settings.value("splitter/main", None)
        if main_sizes is not None:
            try:
                sizes = [int(x) for x in main_sizes]
                if len(sizes) == 2 and all(s >= 0 for s in sizes) and sum(sizes) > 0:
                    self.main_splitter.setSizes(sizes)
                    if sizes[1] > 0 and self._review_detail_restore_width is None:
                        self._review_detail_restore_width = sizes[1]
            except (TypeError, ValueError):
                pass

        left_sizes = settings.value("splitter/left", None)
        if left_sizes is not None:
            try:
                self._restore_left_splitter_sizes([int(x) for x in left_sizes])
            except (TypeError, ValueError):
                pass

        if hasattr(self, "shortcut_disclosure"):
            expanded = settings.value("shortcut_help_expanded", False, type=bool) if settings.contains("shortcut_help_expanded") else False
            self.shortcut_disclosure.set_expanded(bool(expanded))
        if settings.contains("nav_collapsed_manual"):
            self._nav_collapsed_manual = settings.value("nav_collapsed_manual", False, type=bool)
        else:
            self._nav_collapsed_manual = None
        if (
            hasattr(self, "workbench_nav")
            and hasattr(self, "_detail_panel")
            and hasattr(self, "filter_buttons")
        ):
            self._apply_workbench_metrics()
            self._update_review_detail_toggle_button()
            if self._review_detail_collapsed and self.main_splitter.count() >= 2:
                available = max(0, int(self.main_splitter.width()) - self.main_splitter.handleWidth())
                self.main_splitter.setSizes([available, 0])

    def _restore_left_splitter_sizes(self, sizes):
        if len(sizes) != 2:
            return
        total = sum(sizes)
        if total <= 0:
            return
        from .review_layout import RECORD_MIN_HEIGHT, PREVIEW_MIN_HEIGHT
        record, preview = clamp_vertical_split(total, sizes[0], record_min=RECORD_MIN_HEIGHT, preview_min=PREVIEW_MIN_HEIGHT)
        self._restored_left_splitter_sizes = [record, preview]
        self.left_splitter.setSizes([record, preview])
        self._left_splitter_sizes_initialized = True

    def _ensure_log_text_edit(self) -> QTextEdit:
        if not hasattr(self, "txt_log") or self.txt_log is None:
            self.txt_log = QTextEdit()
            self.txt_log.setReadOnly(True)
            self.txt_log.setFont(QFont("Consolas", 9))
            self.txt_log.setObjectName("LogView")
        return self.txt_log

    def _mount_log_widget(self, host: str) -> None:
        log_widget = self._ensure_log_text_edit()
        target_layout = (
            getattr(self, "logs_page_log_layout", None)
            if host == "page"
            else getattr(self, "log_drawer_layout", None)
        )
        if target_layout is None:
            return
        if log_widget.parentWidget() is target_layout.parentWidget():
            return
        target_layout.addWidget(log_widget)

    def _make_menu_action(self, text: str, icon_name: str, handler, tooltip: str = "") -> QAction:
        action = QAction(IconProvider.icon(icon_name), text, self)
        action.setObjectName("action_" + text.lower().replace(" ", "_"))
        action.setToolTip(tooltip or text)
        action.triggered.connect(handler)
        return action

    def _show_export_page(self):
        self._switch_main_page("export")

    def _is_single_module_nav(self) -> bool:
        visible_selectable = [
            button for button in self.workbench_nav_buttons.values()
            if not button.isHidden() and button.isEnabled() and button.isCheckable()
        ]
        return len(visible_selectable) <= 1

    def _init_ui(self):
        # Pre-initialize logging text edit widget so page builders and mixins can safely reference it
        self._ensure_log_text_edit()

        # Main Layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        root_layout = QHBoxLayout(central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.workbench_nav = QFrame()
        self.workbench_nav.setObjectName("WorkbenchNav")
        self.workbench_nav.setMinimumWidth(SIDEBAR_EXPANDED_WIDTH)
        self.workbench_nav.setMaximumWidth(SIDEBAR_EXPANDED_WIDTH)
        nav_layout = QVBoxLayout(self.workbench_nav)
        nav_layout.setContentsMargins(12, 14, 12, 14)
        nav_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        brand_icon = QLabel()
        brand_icon.setObjectName("WorkbenchBrandIcon")
        brand_icon.setFixedSize(34, 34)
        brand_icon.setAlignment(Qt.AlignCenter)
        brand_icon.setPixmap(IconProvider.icon("brand").pixmap(18, 18))
        brand_row.addWidget(brand_icon, 0, Qt.AlignVCenter)
        brand_copy = QVBoxLayout()
        brand_copy.setSpacing(2)
        nav_title = QLabel("Invoice Hub")
        nav_title.setObjectName("WorkbenchNavTitle")
        brand_copy.addWidget(nav_title)
        self.workbench_nav_title = nav_title

        nav_subtitle = QLabel("个人报销工作台")
        nav_subtitle.setObjectName("WorkbenchNavSubtitle")
        brand_copy.addWidget(nav_subtitle)
        self.workbench_nav_subtitle = nav_subtitle
        brand_row.addLayout(brand_copy, 1)
        nav_layout.addLayout(brand_row)
        self.workbench_nav_spacer = QWidget()
        self.workbench_nav_spacer.setFixedHeight(12)
        nav_layout.addWidget(self.workbench_nav_spacer)

        self.workbench_nav_buttons = {}
        self._workbench_nav_button_texts = {}
        self.workbench_nav_group = QButtonGroup(self)
        self.workbench_nav_group.setExclusive(True)
        nav_icons = {
            "overview": "dashboard", "review": "review", "imports": "import",
            "logs": "info", "mobile_upload": "mobile", "export": "export",
            "mail": "mail", "rules": "settings", "settings": "settings",
            "data": "local_file", "about": "help",
        }
        self._toolbar_icon_tooltips = {
            "help": "帮助",
            "notify": "通知",
        }


        def add_nav_button(
            key: str,
            text: str,
            handler=None,
            checked: bool = False,
            *,
            selectable: bool = True,
            enabled: bool = True,
        ):
            button = QPushButton(text)
            button.setObjectName(f"workbench_nav_{key}")
            button.setProperty("class", "WorkbenchNavButton")
            # Keep mouse navigation visually single-state.  With StrongFocus a
            # previously clicked item retained Qt's focus ring while the newly
            # selected page showed its checked state, which looked like two
            # active sidebar entries.  TabFocus preserves keyboard navigation
            # without assigning focus on a mouse click.
            button.setFocusPolicy(Qt.TabFocus)
            button.setCheckable(selectable)
            button.setChecked(checked if selectable else False)
            button.setMinimumHeight(40)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.setIcon(IconProvider.icon(nav_icons[key]))
            button.setEnabled(enabled)
            if handler is not None:
                button.clicked.connect(handler)
            if selectable:
                self.workbench_nav_group.addButton(button)
            nav_layout.addWidget(button)
            self._workbench_nav_button_texts[key] = text
            self.workbench_nav_buttons[key] = button
            return button

        add_nav_button("overview", "今日工作台", lambda *_a: self._switch_main_page("overview"))
        add_nav_button("review", "发票审核", lambda *_a: self._switch_main_page("review"))
        add_nav_button("imports", "导入中心", lambda *_a: self._switch_main_page("imports"))
        add_nav_button("export", "报销组与导出", lambda *_a: self._switch_main_page("export"))
        add_nav_button("settings", "系统设置", lambda *_a: self._switch_main_page("settings"))
        add_nav_button("logs", "操作日志", lambda *_a: self._switch_main_page("logs"), selectable=False, enabled=False)
        self.workbench_nav_buttons["logs"].hide()

        # Map legacy sub-keys for backward compatibility & direct action proxies
        self.workbench_nav_buttons["mobile_upload"] = add_nav_button("mobile_upload", "扫码上传", lambda *_a: self._switch_main_page("imports", sub_tab=1), selectable=False, enabled=True)
        self.workbench_nav_buttons["mobile_upload"].hide()
        self.workbench_nav_buttons["mail"] = add_nav_button("mail", "邮箱导入", lambda *_a: self._switch_main_page("imports", sub_tab=2), selectable=False, enabled=True)
        self.workbench_nav_buttons["mail"].hide()
        self.workbench_nav_buttons["rules"] = add_nav_button("rules", "规则管理", lambda *_a: self._switch_main_page("settings", sub_tab=2), selectable=False, enabled=True)
        self.workbench_nav_buttons["rules"].hide()
        self.workbench_nav_buttons["data"] = add_nav_button("data", "数据与备份", lambda *_a: self._switch_main_page("settings", sub_tab=5), selectable=False, enabled=True)
        self.workbench_nav_buttons["data"].hide()
        self.workbench_nav_buttons["about"] = add_nav_button("about", "关于我们", lambda *_a: self._switch_main_page("settings", sub_tab=6), selectable=False, enabled=True)
        self.workbench_nav_buttons["about"].hide()

        root_layout.addWidget(self.workbench_nav)

        # Central QStackedWidget for 6 V2 IA business pages
        self.center_stack = QStackedWidget(central_widget)
        root_layout.addWidget(self.center_stack, 1)

        # Page 0: Overview Dashboard ("总览")
        self.overview_page = self._build_overview_page_view()
        self.dashboard_page = self.overview_page
        self.center_stack.addWidget(self.overview_page)

        # Page 1: Review Workbench ("发票审核")
        self.workbench_content = QWidget()
        self.review_page = self.workbench_content
        self.main_layout = QVBoxLayout(self.workbench_content)
        main_layout = self.main_layout
        WorkspacePageLayout.apply(self.workbench_content, main_layout)
        main_layout.setContentsMargins(12, 8, 12, 6)
        main_layout.setSpacing(8)

        self.review_header = PageHeader(
            "发票审核",
            "逐张确认原件、状态和报销组，处理完成后再进入导出。",
        )
        self.review_page_bar = QFrame()
        self.review_page_bar.setObjectName("ReviewPageBar")
        review_bar_layout = QHBoxLayout(self.review_page_bar)
        review_bar_layout.setContentsMargins(12, 0, 12, 0)
        review_bar_layout.setSpacing(12)
        review_bar_layout.addWidget(self.review_header, 1)
        main_layout.addWidget(self.review_page_bar)
        self.lbl_review_scope = QLabel()
        self.lbl_review_scope.setObjectName("ReviewScopeChip")
        self.lbl_review_scope.setStyleSheet(
            "color: #175CD3; background: #EFF8FF; border: 1px solid #B2DDFF; "
            "border-radius: 8px; padding: 5px 8px; font-size: 12px;"
        )
        self.lbl_review_scope.hide()
        main_layout.addWidget(self.lbl_review_scope, 0, Qt.AlignLeft)
        self.btn_review_scope_duplicates = make_button("查看重复项", variant="secondary")
        self.btn_review_scope_duplicates.clicked.connect(self._show_duplicate_outcomes)
        self.btn_review_scope_duplicates.hide()
        main_layout.addWidget(self.btn_review_scope_duplicates, 0, Qt.AlignLeft)
        self.btn_soft_duplicate_review = make_button(
            "疑似重复复核",
            variant="secondary",
            tooltip="找出销售方、费用日期、金额和币种都相同但没有发票号码的疑似重复记录，逐对核对原件后确认",
        )
        self.btn_soft_duplicate_review.clicked.connect(self._open_soft_duplicate_review)
        main_layout.addWidget(self.btn_soft_duplicate_review, 0, Qt.AlignLeft)
        # Hidden in the dense review header; the More menu exposes the action.
        self.btn_soft_duplicate_review.hide()
        self.review_scope_completion = QWidget()
        completion_layout = QHBoxLayout(self.review_scope_completion)
        completion_layout.setContentsMargins(0, 0, 0, 0)
        completion_layout.setSpacing(8)
        completion_layout.addWidget(QLabel("本次新增已处理完成"))
        btn_scope_dashboard = make_button("返回工作台", variant="secondary")
        btn_scope_dashboard.clicked.connect(self._return_from_review_scope)
        btn_scope_history = make_button("处理历史待办", variant="primary")
        btn_scope_history.clicked.connect(self._continue_historical_review)
        completion_layout.addWidget(btn_scope_dashboard)
        completion_layout.addWidget(btn_scope_history)
        completion_layout.addStretch(1)
        self.review_scope_completion.hide()
        main_layout.addWidget(self.review_scope_completion)

        self.search_reload_timer = QTimer(self)
        self.search_reload_timer.setSingleShot(True)
        self.search_reload_timer.setInterval(250)

        nav_layout.addStretch(1)
        self.btn_collapse_nav = QPushButton("收起侧边栏")
        self.btn_collapse_nav.setObjectName("workbench_nav_collapse")
        self.btn_collapse_nav.setProperty("class", "WorkbenchNavButton")
        self.btn_collapse_nav.setIcon(IconProvider.icon("collapse"))
        self.btn_collapse_nav.setToolTip("收起或展开侧边栏")
        self.btn_collapse_nav.setMinimumHeight(32)
        self.btn_collapse_nav.clicked.connect(self._toggle_workbench_nav_collapsed)
        nav_layout.addWidget(self.btn_collapse_nav)

        # Keep help progressive; shortcut details no longer occupy the rail.
        self.btn_shortcut_help = QPushButton("帮助")
        self.btn_shortcut_help.setObjectName("WorkbenchShortcutEntry")
        self.btn_shortcut_help.setProperty("class", "WorkbenchNavButton")
        self.btn_shortcut_help.setIcon(IconProvider.icon("help"))
        self.btn_shortcut_help.setMinimumHeight(32)
        self.btn_shortcut_help.setFlat(True)
        self.btn_shortcut_help.setStyleSheet("text-align: left; padding-left: 6px; font-size: 11px; color: #667085;")
        self.btn_shortcut_help.clicked.connect(self._toggle_shortcut_disclosure)
        nav_layout.addWidget(self.btn_shortcut_help)

        self.shortcut_disclosure = ShortcutDisclosure(self)
        self.shortcut_disclosure.setWindowFlags(Qt.Popup)
        self.shortcut_disclosure.hide()

        self.search_reload_timer.timeout.connect(self._load_invoices)

        # 0. Top Action Bar
        self.workbench_top_toolbar = QFrame()
        self.workbench_top_toolbar.setObjectName("WorkbenchTopToolbar")
        action_layout = QHBoxLayout(self.workbench_top_toolbar)
        action_layout.setContentsMargins(0, 4, 0, 4)
        action_layout.setSpacing(8)

        self.txt_search = QLineEdit(self.workbench_top_toolbar)
        self.txt_search.setPlaceholderText("搜索发票号 / 销售方 / 购买方 / 金额 / 邮件主题  Ctrl+F")
        self.txt_search.setClearButtonEnabled(True)
        self.txt_search.addAction(IconProvider.icon("search"), QLineEdit.LeadingPosition)
        self.txt_search.textChanged.connect(self._schedule_invoice_reload)
        self.txt_search.setMinimumWidth(280)
        self.txt_search.setMaximumWidth(320)
        action_layout.addWidget(self.txt_search)

        self.btn_import_local = make_button("导入", variant="toolbar")
        self.import_menu = QMenu(self)
        self.action_import_local = self._make_menu_action(
            "本地文件导入", "local_file", self._import_local_clicked,
            "选择文件夹，或将 PDF、OFD、XML、图片和 ZIP 文件拖入窗口导入"
        )
        self.action_import_mobile = self._make_menu_action(
            "扫码上传", "mobile", self._mobile_upload_clicked, "进入导入中心并选择手机扫码"
        )
        self.action_import_mail = self._make_menu_action(
            "邮箱导入", "mail", lambda: self._switch_main_page("imports", sub_tab=2), "进入邮箱导入页并查看账号与最近扫描结果"
        )
        self.import_menu.addAction(self.action_import_local)
        self.import_menu.addAction(self.action_import_mobile)
        self.import_menu.addAction(self.action_import_mail)
        self.btn_import_local.setMenu(self.import_menu)
        action_layout.addWidget(self.btn_import_local)
        # P1-1: import lives in the More menu; sync/export stay visible.
        self.btn_import_local.hide()

        self.btn_mobile_upload = make_button("扫码", variant="toolbar")
        self.btn_mobile_upload.clicked.connect(self._mobile_upload_clicked)
        self.btn_mobile_upload.hide()

        self.btn_scan_email = make_button("同步", variant="toolbar")
        self.btn_scan_email.clicked.connect(self._scan_email_clicked)
        action_layout.addWidget(self.btn_scan_email)

        action_layout.addStretch()
        self.btn_toolbar_export = make_button(
            "导出报销组",
            variant="toolbar",
            tooltip="导出详情面板报销信息中所选报销组的报销包；范围确认见导出弹窗",
        )
        self.btn_toolbar_export.clicked.connect(self._export_claim_package)
        action_layout.addWidget(self.btn_toolbar_export)

        self.btn_more = make_button("更多", variant="toolbar")
        self.btn_toolbar_help = QToolButton(self.workbench_top_toolbar)
        self.btn_toolbar_help.setObjectName("WorkbenchTopIconButton")
        self.btn_toolbar_help.setIcon(IconProvider.icon("help"))
        self.btn_toolbar_help.setToolTip(self._toolbar_icon_tooltips["help"])
        self.btn_toolbar_help.clicked.connect(self._show_about_dialog)
        self.btn_toolbar_help.hide()

        self.btn_toolbar_notify = QToolButton(self.workbench_top_toolbar)
        self.btn_toolbar_notify.setObjectName("WorkbenchTopIconButton")
        self.btn_toolbar_notify.setIcon(IconProvider.icon("info"))
        self.btn_toolbar_notify.setToolTip(self._toolbar_icon_tooltips["notify"])
        self.btn_toolbar_notify.clicked.connect(self._toggle_log)
        self.btn_toolbar_notify.hide()

        self.btn_toolbar_user = QPushButton("本地模式 ▾")
        self.btn_toolbar_user.setObjectName("WorkbenchUserButton")
        self.btn_toolbar_user.setProperty("variant", "toolbar")
        self.btn_toolbar_user.setMinimumHeight(34)

        self.more_menu = QMenu(self)
        self.more_menu.setToolTipsVisible(True)

        self.action_soft_duplicate_review = self._make_menu_action(
            "疑似重复复核",
            "warning",
            self._open_soft_duplicate_review,
            "复核无票号但疑似重复的记录",
        )
        self.action_refresh = self._make_menu_action(
            "刷新数据", "refresh", self._manual_refresh, "刷新当前发票列表"
        )
        self.action_mobile_upload = self._make_menu_action(
            "扫码上传", "mobile", self._mobile_upload_clicked, "进入导入中心并选择手机扫码"
        )
        self.action_scan_email = self._make_menu_action(
            "邮箱同步", "mail", self._scan_email_clicked, "同步配置邮箱中的发票"
        )
        self.action_toolbar_export = self._make_menu_action(
            "导出当前视图", "export", self._show_export_page, "进入批量导出页并选择导出范围"
        )
        self.action_runtime = self._make_menu_action(
            "打开数据目录", "local_file", self._open_runtime_dir, "打开本地运行数据目录"
        )
        self.action_exports = self._make_menu_action(
            "打开导出目录", "export", self._open_exports_directory, "打开本地导出目录"
        )
        self.action_logs = self._make_menu_action(
            "打开日志目录", "info", self._open_logs_directory, "打开本地日志目录"
        )
        self.action_copy_diag = self._make_menu_action(
            "复制诊断信息", "copy", self._copy_diagnostic_info, "复制脱敏诊断信息"
        )
        self.action_export_diag = self._make_menu_action(
            "导出脱敏诊断包", "download", self._export_diagnostics_package, "导出可用于反馈的脱敏诊断包"
        )
        self.action_github_issues = self._make_menu_action(
            "问题反馈", "help", self._open_github_issues, "打开公开 Issue 反馈入口"
        )
        self.more_menu.addAction(self.action_refresh)
        self.more_menu.addAction(self.action_soft_duplicate_review)
        self.more_menu.addAction(self.action_mobile_upload)
        self.more_menu.addAction(self.action_import_local)
        self.more_menu.addAction(self.action_scan_email)
        self.more_menu.addAction(self.action_toolbar_export)
        self.more_menu.addSeparator()
        self.more_menu.addAction(self.action_runtime)
        self.more_menu.addAction(self.action_exports)
        self.more_menu.addAction(self.action_logs)
        self.more_menu.addSeparator()
        self.more_menu.addAction(self.action_copy_diag)
        self.more_menu.addAction(self.action_export_diag)
        self.more_menu.addAction(self.action_github_issues)

        self.btn_more.setMenu(self.more_menu)
        action_layout.addWidget(self.btn_more)
        self.btn_toolbar_user.hide()

        review_bar_layout.addWidget(self.workbench_top_toolbar)

        # 1. Top Filter Bar (36px Compact Segmented Filter Bar)
        self.filter_bar_widget = SummaryStrip()
        self.filter_bar_widget.setObjectName("StatusFilterCardGroup")
        self.filter_bar_widget.setFixedHeight(56)
        filter_layout = self.filter_bar_widget.layout()
        filter_layout.setContentsMargins(12, 8, 12, 8)
        filter_layout.setSpacing(8)

        self.filter_buttons = {}
        self.filter_base_labels = {
            "all": "全部",
            TO_REVIEW: "待审核",
            APPROVED: "已通过",
            IGNORED: "已忽略",
            ERROR: "异常",
        }

        self.status_segment_control = SegmentControl(self.filter_base_labels, "all")
        self.status_segment_control.changed.connect(self._change_filter)
        filter_layout.addWidget(self.status_segment_control, 1)
        self.filter_buttons = self.status_segment_control.buttons

        filter_layout.addStretch()

        # Advanced Filter Menu Popup for Secondary Filters
        self.btn_advanced_filter = make_button("筛选", variant="secondary", min_width=72)
        self.btn_advanced_filter.setIcon(IconProvider.icon("filter"))
        self.advanced_filter_menu = QMenu(self)

        self.chk_unlinked = QCheckBox("未关联报销组", self)
        self.chk_unlinked.stateChanged.connect(self._on_chk_unlinked_changed)
        action_unlinked = QWidgetAction(self)
        action_unlinked.setDefaultWidget(self.chk_unlinked)
        self.advanced_filter_menu.addAction(action_unlinked)

        self.chk_needs_fix = QCheckBox("待补全", self)
        self.chk_needs_fix.stateChanged.connect(self._on_chk_needs_fix_changed)
        action_needs_fix = QWidgetAction(self)
        action_needs_fix.setDefaultWidget(self.chk_needs_fix)
        self.advanced_filter_menu.addAction(action_needs_fix)

        self.chk_missing_evidence = QCheckBox("缺证明材料", self)
        self.chk_missing_evidence.stateChanged.connect(self._on_chk_missing_evidence_changed)
        action_missing = QWidgetAction(self)
        action_missing.setDefaultWidget(self.chk_missing_evidence)
        self.advanced_filter_menu.addAction(action_missing)

        self.chk_buyer_mismatch = QCheckBox("购买方异常", self)
        self.chk_buyer_mismatch.stateChanged.connect(self._on_chk_buyer_mismatch_changed)
        action_buyer = QWidgetAction(self)
        action_buyer.setDefaultWidget(self.chk_buyer_mismatch)
        self.advanced_filter_menu.addAction(action_buyer)

        self.chk_show_deleted = QCheckBox("显示已删除", self)
        self.chk_show_deleted.stateChanged.connect(self._schedule_invoice_reload)
        action_show_deleted = QWidgetAction(self)
        action_show_deleted.setDefaultWidget(self.chk_show_deleted)
        self.advanced_filter_menu.addAction(action_show_deleted)

        self.btn_advanced_filter.setMenu(self.advanced_filter_menu)
        action_layout.insertWidget(1, self.btn_advanced_filter)

        self.btn_reset_filters = make_button("重置", variant="secondary", min_width=60)
        self.btn_reset_filters.clicked.connect(self._reset_invoice_filters)
        filter_layout.addWidget(self.btn_reset_filters)

        # 1c. Active Filter Chips Summary
        self.filter_chips_widget = QWidget()
        self.filter_chips_layout = QHBoxLayout(self.filter_chips_widget)
        self.filter_chips_layout.setContentsMargins(5, 2, 5, 2)
        self.filter_chips_layout.setSpacing(6)

        self.lbl_chips_title = QLabel("已启用:")
        self.lbl_chips_title.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.lbl_chips_title.setProperty("role", "status")
        self.filter_chips_layout.addWidget(self.lbl_chips_title)

        self.chips_container_layout = QHBoxLayout()
        self.chips_container_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_container_layout.setSpacing(6)
        self.filter_chips_layout.addLayout(self.chips_container_layout)

        self.filter_chips_layout.addStretch()

        main_layout.addWidget(self.filter_chips_widget)
        self.filter_chips_widget.setVisible(False)

        # 2. Main Content Splitter
        splitter = QSplitter(Qt.Horizontal)
        splitter.setObjectName("WorkbenchMainSplitter")
        splitter.setHandleWidth(DESIGN_V1_METRICS["workspace_gap"])
        splitter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        splitter.setChildrenCollapsible(True)
        self.main_splitter = splitter
        main_layout.addWidget(splitter, 1)

        # Left Column - Invoice Table Panel
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        # Use QStackedWidget for Table vs Empty State
        self.left_stack = AdaptiveStackedWidget()
        self.record_header = QFrame()
        self.record_header.setObjectName("InvoiceRecordHeader")
        self.record_header.setFixedHeight(28)
        record_header_layout = QHBoxLayout(self.record_header)
        record_header_layout.setContentsMargins(2, 0, 2, 0)
        record_header_layout.setSpacing(8)
        self.lbl_record_section_title = QLabel("发票记录")
        self.lbl_record_section_title.setObjectName("InvoiceRecordTitle")
        record_header_layout.addWidget(self.lbl_record_section_title)
        self.lbl_record_count = QLabel("当前 0 / 0")
        self.lbl_record_count.setObjectName("InvoiceRecordMeta")

        def on_record_count_clicked(event):
            if event.button() == Qt.LeftButton:
                shown = len(getattr(self, "invoices_list", []) or [])
                total = int(getattr(self, "_record_total_matching", shown) or shown)
                if shown < total:
                    self._load_all_invoices_clicked()
                    event.accept()
                    return
            QLabel.mousePressEvent(self.lbl_record_count, event)

        self.lbl_record_count.mousePressEvent = on_record_count_clicked
        record_header_layout.addWidget(self.lbl_record_count)
        self.btn_review_previous_page = QToolButton(self.record_header)
        self.btn_review_next_page = QToolButton(self.record_header)
        for button, text, caption, delta in (
            (self.btn_review_previous_page, "‹", "上一页", -1),
            (self.btn_review_next_page, "›", "下一页", 1),
        ):
            button.setText(text)
            button.setFixedSize(32, 24)
            button.setToolTip(caption)
            button.setAccessibleName(caption)
            button.clicked.connect(lambda checked=False, step=delta: self._change_review_page(step))
            record_header_layout.addWidget(button)
        record_header_layout.addStretch(1)
        self.lbl_record_sort = QLabel("按费用日期倒序")
        self.lbl_record_sort.setObjectName("InvoiceRecordSort")
        # P2-10: the permanent hint moved into tooltips/empty state.
        self.lbl_record_sort.hide()
        record_header_layout.addWidget(self.lbl_record_sort)
        self.lbl_record_section_title.setToolTip(
            "发票记录：点击列标题排序，标题左侧箭头筛选，拖动列边界调整宽度"
        )
        self.btn_return_claim = make_button("返回报销组", variant="secondary")
        self.btn_return_claim.hide()
        self.btn_return_claim.clicked.connect(self._return_to_export_group)
        record_header_layout.addWidget(self.btn_return_claim)
        self.lbl_record_selection = QLabel("已选 0 张")
        self.lbl_record_selection.setObjectName("InvoiceRecordSelection")
        record_header_layout.addWidget(self.lbl_record_selection)
        self.btn_review_batch_menu = QToolButton(self.record_header)
        self.btn_review_batch_menu.setText("批量操作")
        self.btn_review_batch_menu.setFixedHeight(28)
        self.btn_review_batch_menu.setToolTip("区分已加载记录和全部筛选结果；批量通过会跳过异常记录")
        self.btn_review_batch_menu.setPopupMode(QToolButton.InstantPopup)
        self.review_batch_menu = QMenu(self.btn_review_batch_menu)
        # One batch entry: continuous review lives here instead of a second
        # competing primary button on the page.
        self.action_continuous_review = self.review_batch_menu.addAction(
            "连续审核（逐张）", self._start_continuous_review
        )
        self.review_batch_menu.addSeparator()
        self.action_select_loaded = self.review_batch_menu.addAction("全选已加载记录", lambda: self.table.selectAll())
        self.action_clear_loaded = self.review_batch_menu.addAction("清空选择", lambda: self.table.clearSelection())
        self.review_batch_menu.addSeparator()
        self.action_approve_selected = self.review_batch_menu.addAction("通过所选…", self._batch_approve_selected)
        self.action_approve_filtered = self.review_batch_menu.addAction("通过全部筛选结果…", self._batch_approve_filtered)
        self.btn_review_batch_menu.setMenu(self.review_batch_menu)
        record_header_layout.addWidget(self.btn_review_batch_menu)
        # Continuous review was only reachable from inside the batch menu
        # (and from the dashboard), so reviewers working in the list view
        # never discovered the progress/shortcut mode. Keep a visible
        # entry next to the batch menu; the menu item stays. It shares the
        # record-header's quiet 28px text-button style so the row reads as
        # one consistent action group.
        self.btn_continuous_review = QToolButton(self.record_header)
        self.btn_continuous_review.setText("连续审核")
        self.btn_continuous_review.setFixedHeight(28)
        self.btn_continuous_review.setToolTip("逐张审核：暂时隐藏列表队列，显示进度与快捷键")
        self.btn_continuous_review.setAccessibleName("连续审核")
        self.btn_continuous_review.clicked.connect(self._start_continuous_review)
        record_header_layout.addWidget(self.btn_continuous_review)
        self.btn_toggle_review_detail = QToolButton(self.record_header)
        self.btn_toggle_review_detail.setObjectName("ToggleReviewDetailButton")
        self.btn_toggle_review_detail.setFixedHeight(28)
        self.btn_toggle_review_detail.setToolTip("隐藏发票详情面板，为列表和票面预览留出空间")
        self.btn_toggle_review_detail.setAccessibleName("收起详情")
        self.btn_toggle_review_detail.setAutoRaise(True)
        self.btn_toggle_review_detail.clicked.connect(self._toggle_review_detail_panel)
        record_header_layout.addWidget(self.btn_toggle_review_detail)
        self._update_review_detail_toggle_button()

        from PySide6.QtGui import QFontDatabase

        self._ledger_font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self._ledger_font.setPixelSize(12)
        self._ledger_secondary_color = self._ledger_secondary_qcolor()
        self.table = QTableWidget()
        self.table.setColumnCount(len(VISIBLE_COLUMN_DEFINITIONS))
        self.table.setHorizontalHeaderLabels([label for _key, label in VISIBLE_COLUMN_DEFINITIONS])
        header = self.table.horizontalHeader()
        for visual_index, logical_index in enumerate((4, 2, 3, 5, 0, 1, 6)):
            header.moveSection(header.visualIndex(logical_index), visual_index)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalScrollBar().valueChanged.connect(self._maybe_load_more_invoices)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.verticalHeader().setMinimumSectionSize(28)
        self.table.verticalHeader().setMaximumSectionSize(32)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_section_clicked)
        self.table.horizontalHeader().viewport().installEventFilter(self)
        self.table.installEventFilter(self)
        self.table.viewport().installEventFilter(self)
        self._badge_delegate = QueueBadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(0, self._badge_delegate)
        self.table.setItemDelegateForColumn(1, self._badge_delegate)
        self._refresh_column_filter_headers()

        # Final 0.1.4 review workbench default columns:
        # review status, material status, expense date, amount, seller, invoice number, claim.
        self._min_column_widths = {0: 68, 1: 80, 2: 86, 3: 70, 4: 120, 5: 130, 6: 100}
        for _column, _width in self._min_column_widths.items():
            self.table.setColumnWidth(_column, _width)

        # Enforce minimum column widths on interactive resize
        self.table.horizontalHeader().sectionResized.connect(self._on_header_section_resized)

        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)

        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)

        self.left_stack.addWidget(self.table)

        # Empty State Widget
        self.empty_widget = QWidget()
        self.empty_widget.setObjectName("ReviewEmptyState")
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setContentsMargins(24, 16, 24, 16)
        empty_layout.setSpacing(12)
        empty_layout.addStretch(1)

        empty_icon = QLabel()
        empty_icon.setObjectName("WorkbenchBrandIcon")
        empty_icon.setFixedSize(48, 48)
        empty_icon.setAlignment(Qt.AlignCenter)
        empty_icon.setPixmap(IconProvider.icon("brand").pixmap(18, 18))
        empty_layout.addWidget(empty_icon, 0, Qt.AlignHCenter)
        self.lbl_empty_title = QLabel("还没有发票")
        self.lbl_empty_title.setProperty("class", "EmptyPageTitle")
        self.lbl_empty_title.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.lbl_empty_title)

        self.lbl_guide = QLabel("导入后即可核对票面、补充材料，并生成报销包")
        self.lbl_guide.setProperty("role", "guidePlain")
        self.lbl_guide.setAlignment(Qt.AlignCenter)
        self.lbl_guide.setWordWrap(True)
        empty_layout.addWidget(self.lbl_guide)

        self.empty_onboarding_widget = QWidget()
        onboarding = QVBoxLayout(self.empty_onboarding_widget)
        onboarding.setContentsMargins(0, 0, 0, 0)
        onboarding.setSpacing(8)
        self.empty_btn_import = make_button("本地导入", variant="primary")
        self.empty_btn_import.clicked.connect(self._import_local_clicked)
        onboarding.addWidget(self.empty_btn_import, 0, Qt.AlignHCenter)

        other_sources = QHBoxLayout()
        other_sources.setAlignment(Qt.AlignCenter)
        self.empty_btn_settings = make_button("邮箱导入", variant="ghost")
        self.empty_btn_settings.clicked.connect(lambda: self._switch_main_page("imports", sub_tab=2))
        self.empty_btn_mobile_upload = make_button("手机扫码", variant="ghost")
        self.empty_btn_mobile_upload.clicked.connect(self._mobile_upload_clicked)
        other_sources.addWidget(self.empty_btn_settings)
        other_sources.addWidget(self.empty_btn_mobile_upload)
        onboarding.addLayout(other_sources)
        empty_layout.addWidget(self.empty_onboarding_widget)

        # Search / filter fail actions
        self.empty_filter_actions = QWidget(self.empty_widget)
        filter_action_layout = QHBoxLayout(self.empty_filter_actions)
        filter_action_layout.setContentsMargins(0, 0, 0, 0)
        filter_action_layout.setSpacing(8)
        filter_action_layout.setAlignment(Qt.AlignCenter)
        self.empty_btn_clear_search = make_button("清空搜索", variant="primary", min_width=76)
        self.empty_btn_clear_search.clicked.connect(self._clear_search_clicked)

        self.empty_btn_reset_filters = make_button("清除筛选", variant="secondary", min_width=76)
        self.empty_btn_reset_filters.clicked.connect(self._reset_invoice_filters)
        filter_action_layout.addWidget(self.empty_btn_clear_search)
        filter_action_layout.addWidget(self.empty_btn_reset_filters)
        empty_layout.addWidget(self.empty_filter_actions)
        self.empty_filter_actions.hide()
        empty_layout.addStretch(1)

        self.left_stack.addWidget(self.empty_widget)

        # P1-8: in-page loading and retryable error states (no modal on a
        # transient DB read failure).
        self.review_loading_page = LoadingCard("正在加载发票…")
        self.left_stack.addWidget(self.review_loading_page)
        self.review_btn_retry = make_button("重试", variant="primary", min_width=72)
        self.review_btn_retry.clicked.connect(self._load_invoices)
        self.review_error_card = InlineErrorCard("暂时无法加载发票", retry=self.review_btn_retry)
        self.left_stack.addWidget(self.review_error_card)

        # Upper container to group left_stack and preview controls
        self.left_upper_widget = QFrame()
        self.left_upper_widget.setObjectName("InvoiceTableCard")
        self.left_upper_widget.setProperty("class", "WorkbenchCard")
        self.left_upper_widget.setFixedHeight(276)
        left_upper_layout = QVBoxLayout(self.left_upper_widget)
        left_upper_layout.setContentsMargins(6, 6, 6, 6)
        left_upper_layout.setSpacing(4)
        left_upper_layout.addWidget(self.record_header)
        left_upper_layout.addWidget(self.left_stack)
        from .ui.components.batch_review_bar import BatchReviewBar
        self.batch_review_bar = BatchReviewBar(self.left_upper_widget)
        self.batch_review_bar.approve_requested.connect(self._batch_approve_selected)
        self.batch_review_bar.link_requested.connect(self._batch_link_selected)
        self.batch_review_bar.ignore_requested.connect(self._batch_ignore_selected)
        self.batch_review_bar.clear_requested.connect(self.table.clearSelection)
        self.batch_review_bar.evidence_requested.connect(self._manage_selected_evidence)
        # Reserve footer space while batch actions are shown; rows stay reachable.
        left_upper_layout.addWidget(self.batch_review_bar)
        self.batch_review_bar.hide()
        self.batch_review_bar.visibility_changed.connect(self._position_batch_review_bar)
        self.table.itemSelectionChanged.connect(self._sync_batch_review_controls)

        # Initialize the New Preview Panel
        self._init_preview_panel()
        if hasattr(self, "preview_panel") and self.preview_panel is not None:
            self.preview_panel.setObjectName("PreviewPanel")
        self.preview_panel.setProperty("class", "WorkbenchCard")
        self.preview_panel.setMinimumHeight(380)
        self.preview_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Build Middle Workspace via pure QVBoxLayout (NO vertical QSplitter)
        self.middle_workspace = QWidget()
        self.middle_workspace.setObjectName("MiddleWorkspace")
        workspace_layout = QVBoxLayout(self.middle_workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(8)

        self.filter_bar_widget.setFixedHeight(48)
        workspace_layout.setSpacing(6)
        workspace_layout.addWidget(self.filter_bar_widget, 0)
        workspace_layout.addWidget(self.left_upper_widget, 0)
        workspace_layout.addWidget(self.preview_panel, 1)

        # Dummy left_splitter shim for backward compatibility with tests & QSettings
        class DummyLeftSplitter(QSplitter):
            def __init__(self, upper, lower, parent=None):
                super().__init__(Qt.Vertical, parent)
                self._upper = upper
                self._lower = lower
                self._sizes = [310, 440]
            def widget(self, index: int):
                if index == 0:
                    return self._upper
                if index == 1:
                    return self._lower
                return super().widget(index)
            def sizes(self):
                return list(self._sizes)
            def setSizes(self, list_of_sizes):
                if len(list_of_sizes) >= 2:
                    self._sizes = [int(list_of_sizes[0]), int(list_of_sizes[1])]

        self.left_splitter = DummyLeftSplitter(self.left_upper_widget, self.preview_panel, self)

        splitter.addWidget(self.middle_workspace)

        # Right Column - InvoiceDetailPanel
        self._setup_detail_panel()
        splitter.addWidget(self._detail_panel)
        self._proxy_detail_panel_attrs()
        self._init_review_assignment_controls()
        # Populate category dropdown after proxies are set up
        self._refresh_category_options()

        # Set default proportions: Table takes 60%, Form takes 40%
        splitter.setSizes([650, 450])

        # Add Page 1 (发票审核) to center_stack
        self.center_stack.addWidget(self.workbench_content)

        # Page 2: Import Center ("导入中心")
        self.imports_page = self._build_imports_page_view()
        self.import_center_page = self.imports_page
        self.center_stack.addWidget(self.imports_page)

        # Page 3: Batch Export ("批量导出")
        self.export_page = self._build_export_page_view()
        self.center_stack.addWidget(self.export_page)

        # Page 4: Audit Logs ("操作日志")
        self.logs_page = self._build_logs_page_view()
        self.audit_log_page = self.logs_page
        self.center_stack.addWidget(self.logs_page)

        # Page 5: System Settings ("系统设置")
        self.settings_page = self._build_settings_page_view()
        self.center_stack.addWidget(self.settings_page)

        # Set default active page to Page 1 (发票审核)
        self.center_stack.setCurrentIndex(1)
        if "review" in self.workbench_nav_buttons:
            self.workbench_nav_buttons["review"].setChecked(True)

        self._apply_workbench_metrics()
        self._setup_workbench_shortcuts()

        self._splitter_save_timer = QTimer(self)
        self._splitter_save_timer.setSingleShot(True)
        self._splitter_save_timer.setInterval(500)
        self._splitter_save_timer.timeout.connect(self._save_splitter_prefs)
        self.left_splitter.splitterMoved.connect(
            lambda _pos, _idx: self._splitter_save_timer.start()
        )
        self.main_splitter.splitterMoved.connect(
            self._on_main_splitter_moved
        )

        # 3. Bottom Status Bar & Collapsible Log Panel
        status_bar = QWidget()
        self.status_bar = status_bar
        status_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        status_bar.setFixedHeight(36)
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(6, 3, 6, 3)

        self.lbl_status_left = QLabel("当前筛选 0 张")
        self.lbl_status_left.setFont(QFont("Segoe UI", 9))
        self.lbl_status_left.setProperty("role", "status")
        self.lbl_status_left.setToolTip("当前发票筛选状态")
        self.lbl_status_left.setMinimumWidth(120)
        self.lbl_status_left.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_layout.addWidget(self.lbl_status_left)
        status_layout.addStretch(1)

        self.lbl_status_middle = QLabel("未选择发票")
        self.lbl_status_middle.setFont(QFont("Segoe UI", 9))
        self.lbl_status_middle.setProperty("role", "status")
        self.lbl_status_middle.setToolTip("选中发票及金额合计")
        self.lbl_status_middle.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_status_middle.setMinimumWidth(180)
        status_layout.addWidget(self.lbl_status_middle)

        # Right container
        self.status_actions_container = QWidget(status_bar)
        right_container = self.status_actions_container
        right_container.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        right_layout = QHBoxLayout(right_container)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        right_layout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        right_layout.setSizeConstraint(QLayout.SetFixedSize)

        self.lbl_version = QLabel(APP_VERSION)
        self.lbl_version.setFont(QFont("Segoe UI", 8))
        self.lbl_version.setProperty("role", "caption")
        self.lbl_version.setToolTip("当前 Invoice Hub 版本")
        right_layout.addWidget(self.lbl_version)

        self.btn_load_all = make_button("加载全部", variant="secondary", min_width=56)
        self.btn_load_all.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.btn_load_all.ensurePolished()
        self.btn_load_all.setMinimumWidth(
            max(
                self.btn_load_all.fontMetrics().horizontalAdvance(self.btn_load_all.text()) + 24,
                self.btn_load_all.sizeHint().width(),
                56,
            )
        )
        self.btn_load_all.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.btn_load_all.setToolTip("首屏仅加载部分记录，点击加载完整列表")
        self.btn_load_all.clicked.connect(self._load_all_invoices_clicked)
        self.btn_load_all.setVisible(False)
        right_layout.addWidget(self.btn_load_all)

        self.btn_toggle_log = make_button("展开日志", variant="secondary", min_width=76)
        self.btn_toggle_log.setVisible(False)
        self.btn_toggle_log.clicked.connect(self._toggle_log)
        right_layout.addWidget(self.btn_toggle_log)

        status_layout.addWidget(right_container, 0)
        right_container.show()

        # Collapsible log drawer (hidden by default)
        self.log_container = QWidget()
        self.log_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        log_container_layout = QVBoxLayout(self.log_container)
        log_container_layout.setContentsMargins(0, 0, 0, 0)
        log_container_layout.setSpacing(4)

        log_header = QWidget()
        log_header_layout = QHBoxLayout(log_header)
        log_header_layout.setContentsMargins(6, 0, 6, 0)

        lbl_log_title = QLabel("系统运行日志")
        lbl_log_title.setFont(QFont("Segoe UI", 9, QFont.Bold))
        lbl_log_title.setProperty("role", "strong")

        self.btn_clear_log = QPushButton("清空")
        self.btn_clear_log.setProperty("class", "SecondaryBtn")
        self.btn_clear_log.setMinimumWidth(68)
        self.btn_clear_log.setMaximumWidth(80)
        self.btn_clear_log.setToolTip("清空当前运行日志")
        self.btn_clear_log.clicked.connect(self.txt_log.clear)

        self.btn_copy_log = QPushButton("复制")
        self.btn_copy_log.setProperty("class", "SecondaryBtn")
        self.btn_copy_log.setMinimumWidth(68)
        self.btn_copy_log.setMaximumWidth(80)
        self.btn_copy_log.setToolTip("复制当前运行日志")
        self.btn_copy_log.clicked.connect(self._copy_log_to_clipboard)

        log_header_layout.addWidget(lbl_log_title, 1)
        log_header_layout.addWidget(self.btn_clear_log)
        log_header_layout.addWidget(self.btn_copy_log)

        log_container_layout.addWidget(log_header)
        self.log_drawer_host = QWidget()
        self.log_drawer_layout = QVBoxLayout(self.log_drawer_host)
        self.log_drawer_layout.setContentsMargins(0, 0, 0, 0)
        self.log_drawer_layout.setSpacing(0)
        log_container_layout.addWidget(self.log_drawer_host)
        self._mount_log_widget("drawer")

        # Bottom dock area keeps the status bar pinned while the log drawer expands separately.
        self.bottom_panel = QWidget()
        self.bottom_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        bottom_layout = QVBoxLayout(self.bottom_panel)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(0)
        bottom_layout.addWidget(status_bar)
        self.bottom_panel.setMaximumHeight(36)
        main_layout.addWidget(self.bottom_panel)
        self.bottom_panel.show()
        self.log_drawer = QWidget()
        self.log_drawer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.log_drawer_layout = QVBoxLayout(self.log_drawer)
        self.log_drawer_layout.setContentsMargins(0, 0, 0, 0)
        self.log_drawer_layout.setSpacing(0)
        self.log_container.hide()
        self.log_drawer_layout.addWidget(self.log_container)
        self.log_drawer.hide()
        self.log_drawer.setFixedHeight(0)
        main_layout.addWidget(self.log_drawer)
        self._log_panel_visible = False

        self._install_keyboard_tab_order()

    def _install_keyboard_tab_order(self) -> None:
        """Walk keyboard focus through search, filters, table and detail actions."""
        widgets = [getattr(self, "txt_search", None)]
        segment = getattr(self, "status_segment_control", None)
        buttons = getattr(segment, "buttons", None) if segment is not None else None
        if isinstance(buttons, dict):
            widgets.extend(buttons.values())
        widgets.append(getattr(self, "table", None))
        detail = getattr(self, "_detail_panel", None)
        for attr in ("btn_approve", "btn_ignore", "btn_error", "btn_open_file"):
            candidate = getattr(detail, attr, None) if detail is not None else None
            if candidate is not None:
                widgets.append(candidate)
                break
        widgets.append(getattr(self, "btn_more", None))
        widgets = [widget for widget in widgets if widget is not None]
        for current, following in zip(widgets, widgets[1:]):
            self.setTabOrder(current, following)
        toolbar = getattr(self, "workbench_top_toolbar", None)
        if toolbar is not None:
            for button in toolbar.findChildren(QToolButton):
                button.setFocusPolicy(Qt.TabFocus)

    def _setup_detail_panel(self):
        cbs = InvoiceDetailCallbacks(
            on_approve_next=lambda: self._set_selected_status(APPROVED),
            on_ignore=lambda: self._set_selected_status(IGNORED),
            on_mark_error=lambda: self._set_selected_status(ERROR),
            on_reset_review=lambda: self._set_selected_status(TO_REVIEW),
            on_delete_or_restore=self._handle_detail_delete_clicked,
            on_open_file=self._open_attachment,
            on_add_attachment=self._add_attachment_manually,
            on_add_evidence=self._add_evidence_manually,
            on_manage_evidence=self._manage_invoice_evidence,
            on_retry_download=self._retry_download_link,
            on_open_evidence=self._open_extra_docs,
            on_copy_number=self._copy_invoice_number,
            on_locate_file=self._locate_attachment_file,
            on_open_dir=self._locate_attachment,
            on_create_claim=self._create_claim,
            on_delete_claim=self._delete_empty_claim,
            on_link_to_claim=self._link_invoices_to_claim,
            on_refresh_claims=self._load_claims,
            on_export_claim=self._export_claim_package,
            on_save_fields=self._save_invoice_fields,
            on_manage_seller_categories=self._manage_seller_preferences,
            on_save_note=self._persist_invoice_note,
            on_discard_note=self._discard_invoice_note,
            on_form_dirty=self._mark_invoice_form_dirty,
            on_supporting_doc_changed=self._on_supporting_docs_combo_changed,
            on_claim_combo_changed=self._update_claim_total,
        )
        self._detail_panel = InvoiceDetailPanel(callbacks=cbs)
        self._detail_panel.setObjectName("InvoiceInspector")
        self._detail_panel.setAttribute(Qt.WA_StyledBackground, True)
        inspector_title = QLabel("发票详情", self._detail_panel)
        inspector_title.setObjectName("InvoiceInspectorTitle")
        inspector_title.setContentsMargins(8, 4, 8, 4)
        self._detail_panel.layout().insertWidget(0, inspector_title)
        self._detail_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def _proxy_detail_panel_attrs(self):
        """Proxy commonly-accessed panel attributes for backward compatibility."""
        dp = self._detail_panel
        # Summary card
        self.summary_card = dp.summary_card
        self.lbl_sum_amount = dp.lbl_sum_amount
        self.lbl_sum_status = dp.lbl_sum_status
        self.lbl_sum_date = dp.lbl_sum_date
        self.lbl_sum_number = dp.lbl_sum_number
        self.lbl_sum_seller = dp.lbl_sum_seller
        self.lbl_sum_category = dp.lbl_sum_category
        self.lbl_date_warning = dp.lbl_date_warning
        # Review actions
        self.inline_review_layout = dp.inline_review_layout
        self.btn_app = dp.btn_app
        self.btn_ign = dp.btn_ign
        self.btn_err = dp.btn_err
        self.btn_inline_more = dp.btn_inline_more
        self.inline_more_menu = dp.inline_more_menu
        self.action_inline_reset = dp.action_inline_reset
        self.action_inline_delete = dp.action_inline_delete
        self.action_copy_number = dp.action_copy_number
        self.action_locate_file = dp.action_locate_file
        self.action_open_dir = dp.action_open_dir
        # Compat deprecated
        self.review_actions_section = dp.review_actions_section
        self.lbl_batch_hint = dp.lbl_batch_hint
        self.btn_rev = dp.btn_rev
        self.btn_delete_invoice = dp.btn_delete_invoice
        # Core info
        self.detail_core_section = dp.detail_core_section
        self.invoice_core_grid = dp.invoice_core_grid
        self.txt_number = dp.txt_number
        self.txt_date = dp.txt_date
        self.txt_amount = dp.txt_amount
        self.combo_category = dp.combo_category
        self.btn_seller_preferences = dp.btn_seller_preferences
        self.txt_seller = dp.txt_seller
        self.txt_buyer = dp.txt_buyer
        # Files
        self.detail_files_section = dp.detail_files_section
        self.txt_path = dp.txt_path
        self.btn_open_file = dp.btn_open_file
        self.btn_add_attachment = dp.btn_add_attachment
        self.btn_retry_download = dp.btn_retry_download
        self.combo_supporting_docs = dp.combo_supporting_docs
        self.btn_open_extra_files = dp.btn_open_extra_files
        self.supporting_doc_items = dp.supporting_doc_items
        # Claim group
        self.claim_setup_section = dp.claim_setup_section
        self.txt_invoice_reason_inline = QLineEdit()
        self.txt_invoice_reason_inline.setObjectName("InvoiceReasonInlineEditor")
        self.txt_invoice_reason_inline.setMaxLength(1000)
        self.txt_invoice_reason_inline.setClearButtonEnabled(True)
        self.txt_invoice_reason_inline.setPlaceholderText("单票事由；按回车保存")
        self.txt_invoice_reason_inline.setToolTip("显示当前生效事由；修改后按回车保存为单票事由。")
        self.txt_invoice_reason_inline.setEnabled(False)
        self.txt_invoice_reason_inline.returnPressed.connect(self._save_invoice_reason_inline)
        self.txt_invoice_reason_inline.installEventFilter(self)
        self.claim_setup_section.layout().addWidget(self.txt_invoice_reason_inline)
        self.btn_edit_invoice_reason = make_button("当前发票事由", variant="secondary")
        self.btn_edit_invoice_reason.clicked.connect(self._edit_invoice_reason)
        self.claim_setup_section.layout().addWidget(self.btn_edit_invoice_reason)
        self.btn_edit_financial_fields = make_button("财税字段", variant="secondary")
        self.btn_edit_financial_fields.clicked.connect(self._edit_financial_fields)
        self.claim_setup_section.layout().addWidget(self.btn_edit_financial_fields)
        self.combo_claims = dp.combo_claims
        self.btn_refresh_claims = dp.btn_refresh_claims
        self.btn_add_to_claim = dp.btn_add_to_claim
        self.txt_new_claim = dp.txt_new_claim
        self.btn_create_claim = dp.btn_create_claim
        self.lbl_claim_total = dp.lbl_claim_total
        self.btn_export = dp.btn_export
        self.btn_delete_claim = dp.btn_delete_claim
        self.lbl_export_summary = dp.lbl_export_summary
        # Notes
        self.review_note_section = dp.review_note_section
        self.btn_toggle_note = dp.btn_toggle_note
        self.txt_note = dp.txt_note
        self.lbl_note_summary = dp.lbl_note_summary
        self.btn_new_claim_toggle = dp.btn_new_claim_toggle
        self.new_claim_widget = dp.new_claim_widget
        # More source
        self.btn_more_source = dp.btn_more_source
        self.more_source_widget = dp.more_source_widget
        self.txt_id = dp.txt_id
        self.txt_invoice_date = dp.txt_invoice_date
        self.txt_date_source = dp.txt_date_source
        self.txt_subject = dp.txt_subject
        self.txt_url = dp.txt_url
        self.txt_item_name = dp.txt_item_name
        self.txt_full_path = dp.txt_full_path
        # Bottom
        self.closing_card = dp.closing_card
        self.lbl_closing_desc = dp.lbl_closing_desc
        self.lbl_dirty_hint = dp.lbl_dirty_hint
        self.btn_save_draft = dp.btn_save_draft
        # Stack / scroll
        self.right_stack = dp.right_stack
        self.right_content_widget = dp.right_content_widget
        self.right_empty_widget = dp.right_empty_widget
        self.right_layout = dp.right_layout
        self.right_detail_content = dp.right_detail_content
        self.lbl_right_empty_title = dp.lbl_right_empty_title
        self.lbl_right_empty_desc = dp.lbl_right_empty_desc
        # Delegate methods
        self._update_status_badge = dp._update_status_badge
        self._set_summary_placeholder = dp._set_summary_placeholder
        self._refresh_widget_style = dp._refresh_widget_style
        self._toggle_note_visibility = dp._toggle_note_visibility
        self._toggle_more_source_info = dp._toggle_more_source_info
        # Evidence row (row-style with missing badge)
        self.lbl_evidence_name = dp.lbl_evidence_name
        self.lbl_evidence_missing = dp.lbl_evidence_missing
        self.btn_add_evidence = dp.btn_add_evidence
        self.update_evidence_row = dp.update_evidence_row

    def _init_review_assignment_controls(self):
        """Build the visible assignment target and reversible result feedback."""
        self.review_claim_target = QComboBox(self.workbench_top_toolbar)
        self.review_claim_target.setModel(self.combo_claims.model())
        self.review_claim_target.setAccessibleName("加入目标报销组，Ctrl+G 加入当前发票")
        self.review_claim_target.setPlaceholderText("请选择加入目标")
        self.review_claim_target.setMinimumContentsLength(12)
        self.review_claim_target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.review_claim_target.setMinimumWidth(140)
        self.review_claim_target.setMaximumWidth(260)
        self.review_claim_target.activated.connect(self._choose_review_claim_target)
        self.combo_claims.activated.connect(self._choose_review_claim_target)
        target_label = QLabel("加入目标", self.workbench_top_toolbar)
        target_label.setBuddy(self.review_claim_target)
        toolbar_layout = self.workbench_top_toolbar.layout()
        toolbar_layout.insertWidget(toolbar_layout.indexOf(self.btn_more), target_label)
        toolbar_layout.insertWidget(toolbar_layout.indexOf(self.btn_more), self.review_claim_target)
        self.claim_assignment_feedback = QWidget(self)
        feedback_layout = QHBoxLayout(self.claim_assignment_feedback)
        feedback_layout.setContentsMargins(0, 0, 0, 0)
        self.lbl_claim_assignment_feedback = ElidedTextLabel("", self.claim_assignment_feedback)
        # Bound the message and keep the undo action next to it: stretching
        # the label pushed 撤销归组 to the far-right corner of the window,
        # far away from the "已加入：…" text it relates to.
        self.lbl_claim_assignment_feedback.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.lbl_claim_assignment_feedback.setMaximumWidth(360)
        self.btn_undo_claim_assignment = make_button("撤销归组", variant="ghost")
        self.btn_undo_claim_assignment.clicked.connect(self._undo_claim_assignment)
        feedback_layout.addWidget(self.lbl_claim_assignment_feedback)
        feedback_layout.addWidget(self.btn_undo_claim_assignment)
        feedback_layout.addStretch(1)
        self.statusBar().addWidget(self.claim_assignment_feedback, 1)
        self.claim_assignment_feedback.hide()

    def _set_right_panel_state(self, has_records: bool):
        if not hasattr(self, "right_stack") or self.right_stack is None:
            return
        target = self.right_content_widget if has_records else self.right_empty_widget
        widgets_in_stack = [self.right_stack.widget(i) for i in range(self.right_stack.count())]
        if target in widgets_in_stack and self.right_stack.currentWidget() != target:
            self.right_stack.setCurrentWidget(target)

    def _review_view_state(self, total_matching: int | None = None, selected_count: int | None = None) -> ReviewViewState:
        loaded = len(getattr(self, "invoices_list", []) or [])
        visible = self.table.rowCount() if hasattr(self, "table") else loaded
        query_total = max(visible, int(total_matching if total_matching is not None else getattr(self, "_record_total_matching", loaded) or loaded))
        if selected_count is None:
            selected_count = len(self.table.selectionModel().selectedRows()) if hasattr(self, "table") and self.table.selectionModel() else 0
        search_text = self.txt_search.text().strip() if hasattr(self, "txt_search") else ""
        active_filter = str(getattr(self, "current_filter_status", None) or "all")
        return ReviewViewState(query_total, loaded, visible, int(selected_count), bool(getattr(self, "current_invoice", None)), visible == 0, active_filter, search_text)

    def _schedule_invoice_reload(self, *_args):
        # Debounce invoice reloads when search/filter controls change.
        self._column_filters_load_all = False
        if hasattr(self, "search_reload_timer"):
            self.search_reload_timer.start()

    def _reset_invoice_filters(self):
        # Reset search and quick filters to the default view.
        self.txt_search.setText("")

        # Block signals to prevent redundant loads during reset
        self.chk_unlinked.blockSignals(True)
        self.chk_needs_fix.blockSignals(True)
        if hasattr(self, "chk_missing_evidence"):
            self.chk_missing_evidence.blockSignals(True)
            self.chk_missing_evidence.setChecked(False)
            self.chk_missing_evidence.blockSignals(False)
        if hasattr(self, "chk_buyer_mismatch"):
            self.chk_buyer_mismatch.blockSignals(True)
            self.chk_buyer_mismatch.setChecked(False)
            self.chk_buyer_mismatch.blockSignals(False)
        self.chk_unlinked.setChecked(False)
        self.chk_needs_fix.setChecked(False)
        self.chk_unlinked.blockSignals(False)
        self.chk_needs_fix.blockSignals(False)

        if hasattr(self, "chk_show_deleted"):
            self.chk_show_deleted.setChecked(False)
        if hasattr(self, "search_reload_timer"):
            self.search_reload_timer.stop()

        self.column_filters.clear()
        self._column_filters_load_all = False
        self._limited_first_load_active = False
        self._limited_first_load_total = 0
        self._is_first_load = True
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()

        self.current_filter_status = None
        for s, btn in self.filter_buttons.items():
            if hasattr(btn, "set_selected"):
                btn.set_selected(s == "all")
            else:
                btn.setChecked(s == "all")
        self._load_invoices()

    def _column_filter_value_getters(self) -> dict:
        return {
            "status": self._get_invoice_data_status,
            "source": self._get_invoice_source,
            "review_status": self._get_invoice_review_status_chinese,
            "missing_extra": lambda inv: "缺证明" if bool(inv.get("missing_extra")) else "正常",
            "buyer_warning": lambda inv: "异常" if bool(self._buyer_warning(inv)) else "正常",
        }

    def _refresh_column_filter_headers(self):
        if not hasattr(self, "table"):
            return
        for index, (key, label) in enumerate(VISIBLE_COLUMN_DEFINITIONS):
            active = is_filter_active(self.column_filters.get(key))
            item = self.table.horizontalHeaderItem(index)
            if item is None:
                item = QTableWidgetItem()
                self.table.setHorizontalHeaderItem(index, item)
            item.setText(f"{label} · 已筛选" if active else label)
            item.setToolTip(self._column_filter_header_tooltip(label, active))

    def _column_filter_header_tooltip(self, label: str, active: bool) -> str:
        if active:
            return f"{label}：已启用列筛选，点击左侧箭头修改"
        return f"{label}：点击列标题排序，点击左侧箭头筛选"

    def _set_column_filter(self, key: str, spec: dict):
        if key not in COLUMN_KEYS and key != "review_status":
            return
        if is_filter_active(spec):
            self.column_filters[key] = dict(spec)
        else:
            self.column_filters.pop(key, None)
        self._sync_column_filters_to_checkboxes()
        self._update_filter_summary_chips()
        self._column_filters_load_all = False
        self._refresh_column_filter_headers()
        self._load_invoices()

    def _sort_key_for_column(self, column: int, inv: dict, display_text: str):
        key = VISIBLE_COLUMN_DEFINITIONS[column][0]
        if key == "total_amount":
            try:
                return float(str(inv.get("total_amount") or "").replace(",", ""))
            except (TypeError, ValueError):
                return float("-inf")
        if key in {"expense_date", "date"}:
            return (display_text or "").replace("/", "-").replace("—", "")
        if key == "review_status":
            return {
                "待审核": 0,
                "已通过": 1,
                "已忽略": 2,
                "异常": 3,
            }.get(display_text, 9)
        return display_text or ""

    def _table_row_for_invoice_id(self, invoice_id) -> int:
        if invoice_id is None or not hasattr(self, "table"):
            return -1
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(SORT_ID_ROLE) == invoice_id:
                return row
        return -1

    def _reapply_review_sort(self) -> None:
        state = getattr(self, "_column_sort_state", None)
        if state is not None:
            header = self.table.horizontalHeader()
            header.setSortIndicator(state[0], state[1])
            header.setSortIndicatorShown(True)

    def _sort_review_table_by(self, section: int) -> None:
        if not 0 <= section < len(VISIBLE_COLUMN_DEFINITIONS):
            return
        if not self._persist_invoice_note():
            return
        state = getattr(self, "_column_sort_state", None)
        order = (
            Qt.DescendingOrder
            if state and state[0] == section and state[1] == Qt.AscendingOrder
            else Qt.AscendingOrder
        )
        selected_ids = self._selected_batch_invoice_ids()
        current_row = self.table.currentRow()
        focused_id = (self.invoices_list[current_row]["id"]
                      if 0 <= current_row < len(self.invoices_list) else None)
        anchor_id = focused_id if focused_id in selected_ids else next(iter(selected_ids), None)
        self._column_sort_state = (section, order)
        query = self._build_review_query(status=self.current_filter_status)
        try:
            ranks = self.db.review_invoice_positions(query, selected_ids)
        except sqlite3.Error:
            self._column_sort_state = state
            self.statusBar().showMessage("暂时无法排序，请重试。", 5000)
            return
        # Sorting never grows the render window to a selection's absolute rank.
        limit = max(50, min(200, len(self.invoices_list)))
        spans_pages = bool(ranks and max(ranks) - min(ranks) >= limit)
        start = (min(ranks) // 50) * 50 if ranks else 0
        if ranks and not spans_pages:
            start = max(start, max(ranks) - limit + 1)
        self._column_filters_load_all = False
        self._review_window_requested_offset = start
        self._review_sort_reload_limit = limit
        try:
            self._load_invoices(preserve_invoice_id=anchor_id)
        finally:
            self._review_sort_reload_limit = None
            self._review_window_requested_offset = None
        if selected_ids:
            selected = set() if spans_pages else set(selected_ids)
            self.table.blockSignals(True)
            try:
                model = self.table.selectionModel()
                anchor_row = self._table_row_for_invoice_id(anchor_id)
                if anchor_row >= 0 and not spans_pages:
                    # The view API updates both currentIndex and the Shift anchor.
                    self.table.setCurrentIndex(self.table.model().index(anchor_row, 0))
                self.table.clearSelection()
                for row, invoice in enumerate(self.invoices_list):
                    if invoice["id"] in selected:
                        model.select(self.table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
            finally:
                self.table.blockSignals(False)
            self._on_table_selection_changed()
        if spans_pages:
            self.statusBar().showMessage("所选发票排序后分布于多个页面，已清空选择；请在当前页重新选择后操作。", 10000)
        self._reapply_review_sort()

    def _on_header_section_clicked(self, section: int) -> None:
        """Header body sorts; the left-edge arrow zone opens the filter popup."""
        if self._should_open_column_filter_popup(section):
            self._show_column_filter_popup(section)
        else:
            self._column_filter_header_press_pos = None
            self._sort_review_table_by(section)

    def _should_open_column_filter_popup(self, section: int) -> bool:
        if not hasattr(self, "table") or section < 0:
            return False
        header = self.table.horizontalHeader()
        press_pos = getattr(self, "_column_filter_header_press_pos", None)
        if press_pos is None:
            return False
        left = header.sectionViewportPosition(section)
        width = header.sectionSize(section)
        local_x = press_pos.x() - left
        if local_x < 0 or local_x > width:
            return False
        # The filter arrow icon is painted at the header's left edge (and
        # Qt draws the native sort indicator at the right), so the filter
        # hit zone follows the visible icon instead of an invisible
        # right-edge strip where no affordance was ever drawn.
        return local_x <= min(31, width)

    def _show_column_filter_popup(self, section: int):
        if section < 0 or section >= len(VISIBLE_COLUMN_DEFINITIONS):
            return
        if not self._should_open_column_filter_popup(section):
            self._column_filter_header_press_pos = None
            return
        key, _label = VISIBLE_COLUMN_DEFINITIONS[section]
        try:
            include_deleted = self.chk_show_deleted.isChecked()
            values = self.db.list_review_filter_values(key, include_deleted=include_deleted)
        except Exception as exc:
            _log.warning("Unable to load column filter values: %s", exc)
            values = []
        popup = ColumnFilterPopup(
            key,
            values,
            self.column_filters.get(key),
            self._set_column_filter,
            self,
        )
        header = self.table.horizontalHeader()
        popup.move(header.viewport().mapToGlobal(QPoint(
            header.sectionViewportPosition(section),
            header.height(),
        )))
        def forget_popup(_destroyed=None, candidate=popup):
            if getattr(self, "_column_filter_popup", None) is candidate:
                self._column_filter_popup = None
        popup.destroyed.connect(forget_popup)
        previous_popup = getattr(self, "_column_filter_popup", None)
        if previous_popup is not None and previous_popup is not popup:
            previous_popup.hide()
            previous_popup.deleteLater()
        self._column_filter_popup = popup
        popup.show()
        self._column_filter_header_press_pos = None

    def _on_header_section_resized(self, index, old_size, new_size):
        if getattr(self, "_adjusting_review_columns", False):
            return
        if getattr(self, "_ignore_min_widths", False):
            return
        min_w = getattr(self, "_min_column_widths", {}).get(index)
        if min_w is not None and new_size < min_w:
            header = self.table.horizontalHeader()
            header.blockSignals(True)
            self.table.setColumnWidth(index, min_w)
            header.blockSignals(False)
        self._adjust_column_4_width()

    def _adjust_column_4_width(self):
        if getattr(self, "_adjusting_review_columns", False):
            return
        self._adjusting_review_columns = True
        try:
            self._adjust_review_columns_for_viewport()
        finally:
            self._adjusting_review_columns = False

    def _adjust_review_columns_for_viewport(self):
        if getattr(self, "_ignore_min_widths", False):
            return
        if not hasattr(self, "table") or self.table is None:
            return
        viewport_w = self.table.viewport().width()
        if viewport_w <= 0:
            return
        # Native fonts, DPI and expanded navigation can leave far less table
        # space than the outer window width suggests. Mirrors the review
        # layout contract: keep date visible for ticket verification, hide
        # only the completeness column below 640px, floor the amount column.
        self.table.setColumnHidden(1, viewport_w < 640)
        self.table.setColumnHidden(2, False)
        self.table.setColumnWidth(3, max(120, self.table.columnWidth(3)))
        other_w = 0
        for i in range(self.table.columnCount()):
            if i != 4 and not self.table.isColumnHidden(i):
                other_w += self.table.columnWidth(i)
        target_w = max(120, viewport_w - other_w)
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        self.table.setColumnWidth(4, target_w)
        header.blockSignals(False)

    def eventFilter(self, obj, event):
        if (
            isinstance(obj, (QAbstractButton, QTabBar))
            and obj.property("reviewKeyControl")
            and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and event.modifiers() == Qt.NoModifier
        ):
            # Focused controls own activation, even when moved into focus preview.
            # A review-wide Enter shortcut must never approve instead of clicking.
            event.accept()
            if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                if isinstance(obj, QAbstractButton) and obj.isEnabled():
                    menu = getattr(obj, "menu", lambda: None)()
                    if menu is not None:
                        menu.popup(obj.mapToGlobal(QPoint(0, obj.height())))
                    else:
                        obj.click()
            return True
        reason_editor = getattr(self, "txt_invoice_reason_inline", None)
        if (
            obj is reason_editor
            and event.type() == QEvent.ShortcutOverride
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and event.modifiers() == Qt.NoModifier
        ):
            # The review-wide Enter shortcut approves the selected invoice.
            # Let the focused reason editor own Return so it can save instead.
            event.accept()
            return True
        header = self.table.horizontalHeader() if hasattr(self, "table") else None
        table = getattr(self, "table", None)
        if table is not None and obj in (table, table.viewport()):
            if event.type() == QEvent.MouseButtonPress:
                table.setFocus(Qt.MouseFocusReason)
            if event.type() == QEvent.Wheel and event.angleDelta().y() < 0:
                scrollbar = table.verticalScrollBar()
                if scrollbar is not None and scrollbar.maximum() > 0:
                    threshold = (
                        max(150, scrollbar.pageStep() // 2)
                        if table.verticalScrollMode() == QAbstractItemView.ScrollPerPixel
                        else 5
                    )
                    if scrollbar.value() >= scrollbar.maximum() - threshold:
                        self._maybe_load_more_invoices(scrollbar.value())
            if event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress):
                if event.key() in (Qt.Key_Up, Qt.Key_Down) and event.modifiers() == Qt.NoModifier:
                    # The invoice table owns arrow navigation, including paging.
                    # Do not rely on a window shortcut and its editor-focus guard.
                    event.accept()
                    if event.type() == QEvent.KeyPress:
                        self._move_invoice_selection(1 if event.key() == Qt.Key_Down else -1)
                    return True
        preview_focus_dialog = getattr(self, "preview_focus_dialog", None)
        preview_workbench = getattr(self, "preview_workbench", None)
        if event.type() == QEvent.KeyPress and preview_focus_dialog is not None and hasattr(self, "_handle_preview_focus_keypress"):
            in_preview_focus = obj is preview_focus_dialog
            if not in_preview_focus and preview_workbench is not None and isinstance(obj, QWidget):
                in_preview_focus = obj is preview_workbench or preview_workbench.isAncestorOf(obj)
            if in_preview_focus and self._handle_preview_focus_keypress(event):
                return True
        if header is not None and obj is header.viewport():
            if event.type() == QEvent.MouseButtonPress:
                self._column_filter_header_press_pos = event.position().toPoint()
        elif hasattr(self, "table") and obj in (self.table, self.table.viewport()):
            if event.type() == QEvent.Resize:
                self._adjust_column_4_width()
                # Native table frames can resize before their viewport does.
                # Reconcile once Qt has delivered the viewport/layout events.
                if not getattr(self, "_review_columns_resize_pending", False):
                    self._review_columns_resize_pending = True
                    QTimer.singleShot(0, self._finish_review_columns_resize)
        return super().eventFilter(obj, event)

    def _finish_review_columns_resize(self):
        self._review_columns_resize_pending = False
        if not getattr(self, "_shutdown_requested", False):
            self._adjust_column_4_width()

    def _invoke_workbench_action(self, action, *, sequence: str = "") -> bool:
        if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            return False
        focused = QApplication.focusWidget()
        choosing_target = sequence == "Ctrl+G" and focused is getattr(self, "review_claim_target", None)
        if is_keyboard_input_target(focused) and not choosing_target:
            return False
        if sequence in {"Return", "Enter"} and isinstance(focused, (QAbstractButton, QTabBar)):
            return False
        action()
        return True

    def _invoice_by_id(self, invoice_id):
        for invoice in getattr(self, "invoices_list", []):
            if invoice.get("id") == invoice_id:
                return invoice
        return None

    def _row_for_invoice_id(self, invoice_id) -> int:
        for row, invoice in enumerate(getattr(self, "invoices_list", [])):
            if invoice.get("id") == invoice_id:
                return row
        return -1

    def _apply_single_row_selection(self, row: int) -> bool:
        if row < 0 or row >= self.table.rowCount():
            return False
        model = self.table.selectionModel()
        if model is None:
            return False
        index = self.table.model().index(row, 0)
        model.select(index, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        model.setCurrentIndex(index, QItemSelectionModel.Current | QItemSelectionModel.Rows)
        self.table.setCurrentCell(row, 0)
        self.table.selectRow(row)
        return len(model.selectedRows()) == 1

    def _ensure_single_row_selection(self, row: int) -> None:
        if row < 0:
            return
        if not self._apply_single_row_selection(row):
            QTimer.singleShot(0, lambda checked_row=row: self._apply_single_row_selection(checked_row))

    def _select_invoice_by_id(self, invoice_id, *, fallback_first=True):
        invoice = self._invoice_by_id(invoice_id)
        if invoice is None and fallback_first and self.invoices_list:
            invoice = self.invoices_list[0]
        target_id = invoice.get("id") if invoice is not None else None
        target_row = self._row_for_invoice_id(target_id) if target_id is not None else -1
        self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            self.table.setCurrentItem(None)
            if self.table.selectionModel() is not None:
                self.table.selectionModel().clearCurrentIndex()
            if target_row >= 0:
                self._apply_single_row_selection(target_row)
        finally:
            self.table.blockSignals(False)
        if target_row >= 0:
            self._ensure_single_row_selection(target_row)
        self._on_table_selection_changed()
        return target_row >= 0

    def _move_invoice_selection(self, delta: int) -> None:
        if not self.invoices_list:
            return
        row = self.table.currentRow()
        paging = getattr(self, "review_paging", None)
        if delta > 0 and row == len(self.invoices_list) - 1 and paging is not None and paging.has_more() and not paging.loading:
            paging.pending_row = row + 1
            paging.load_next_page()
            if row + 1 < len(self.invoices_list):
                self._select_invoice_by_id(self.invoices_list[row + 1].get("id"))
            paging.pending_row = -1
            return
        if row < 0:
            row = 0 if delta >= 0 else len(self.invoices_list) - 1
        else:
            row = max(0, min(len(self.invoices_list) - 1, row + delta))
        invoice_id = self.invoices_list[row].get("id")
        self._select_invoice_by_id(invoice_id)

    def _handle_workbench_escape(self) -> None:
        modal = QApplication.activeModalWidget()
        if modal is not None:
            modal.close()
            return
        if getattr(self, "preview_focus_dialog", None) is not None:
            self._exit_preview_focus_mode()
            return
        popup = getattr(self, "_column_filter_popup", None)
        if popup is not None:
            if popup.isVisible():
                popup.close()
                return
            self._column_filter_popup = None
        if getattr(self, "_review_scope_ids", ()) or getattr(self, "_review_scope_total", 0):
            if getattr(self, "_review_scope_origin", "") == "export":
                self._return_to_export_group()
            else:
                self._return_from_review_scope()

    def _register_shortcut(self, target_widget, store: dict[str, QShortcut], sequence: str, action, *, guarded: bool = True) -> None:
        review_only = guarded and target_widget is self
        owner = self.workbench_content if review_only else target_widget
        shortcut = QShortcut(QKeySequence(sequence), owner)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut if review_only else Qt.WindowShortcut)
        if guarded:
            shortcut.activated.connect(lambda callback=action, key=sequence: self._invoke_workbench_action(callback, sequence=key))
        else:
            shortcut.activated.connect(action)
        store[sequence] = shortcut

    def _bind_review_shortcuts(self, target_widget, store: dict[str, QShortcut] | None = None) -> dict[str, QShortcut]:
        shortcuts = {} if store is None else store
        self._register_shortcut(target_widget, shortcuts, "Return", lambda: self._set_selected_status(APPROVED))
        self._register_shortcut(target_widget, shortcuts, "Enter", lambda: self._set_selected_status(APPROVED))
        self._register_shortcut(target_widget, shortcuts, "Delete", lambda: self._set_selected_status(IGNORED))
        self._register_shortcut(target_widget, shortcuts, "Ctrl+E", lambda: self._set_selected_status(ERROR))
        self._register_shortcut(target_widget, shortcuts, "Ctrl+G", self._add_current_invoice_to_claim)
        self._register_shortcut(target_widget, shortcuts, "Esc", self._handle_workbench_escape, guarded=False)
        return shortcuts


    # ── V2 Six Page IA Views ───────────────────────────────────

    def _current_page_key(self) -> str:
        """Return the key of the visible main page (``""`` before the stack exists)."""
        stack = getattr(self, "center_stack", None)
        if stack is None:
            return ""
        index = stack.currentIndex()
        for key, page_index in _MAIN_PAGE_INDEX.items():
            if page_index == index:
                return key
        return ""

    def _defer_page_refresh(self, page_key: str) -> bool:
        """Return True when a hidden page should be refreshed on its next show.

        The workbench and the export page each scan the invoice table and open
        attachment files.  Recomputing them after every review action while a
        different page is visible blocks the UI thread for no visible result,
        so the refresh is remembered instead.  The first build always runs
        eagerly and a visible page is always refreshed immediately.
        """
        if page_key not in self._visited_page_keys:
            return False
        return self._current_page_key() != page_key

    def _page_materials(self, invoices, page_key: str, *, defer: bool, refresh: str = "page"):
        """Reuse a one-shot result, or defer large file reads off the event loop."""
        from ..claim_export import inspect_materials_for_invoices, material_inspection_signature
        if not defer or len(invoices) < 500:
            return inspect_materials_for_invoices(invoices, RUNTIME_DIR)
        signature = material_inspection_signature(invoices)
        setattr(self, f"_{page_key}_material_refresh", refresh)
        result_attr = f"_{page_key}_material_result"
        cached = getattr(self, result_attr, None)
        setattr(self, result_attr, None)
        if cached is not None and cached[0] == signature:
            return cached[1]
        worker_attr = f"_{page_key}_preflight_worker"
        worker = getattr(self, worker_attr, None)
        if worker is not None and worker.isRunning():
            if worker.signature != signature:
                worker.request_cancel()
            return None
        if getattr(self, "_shutdown_requested", False):
            return None
        worker = MaterialPreflightWorker(invoices, RUNTIME_DIR, signature, parent=self)
        setattr(self, worker_attr, worker)
        worker.result.connect(lambda result: self._material_preflight_result(page_key, worker, result))
        worker.error.connect(lambda error: self._material_preflight_error(page_key, worker, error))
        worker.finished.connect(lambda: self._material_preflight_finished(page_key, worker))
        worker.start()
        return None

    def _material_preflight_result(self, page_key, worker, result):
        if self._worker_callback_allowed() and getattr(self, f"_{page_key}_preflight_worker", None) is worker:
            setattr(self, f"_{page_key}_material_result", result)

    def _material_preflight_error(self, page_key, worker, error):
        _log.warning("Material preflight failed: %s", error)
        unavailable = {"attachment_available": False, "attachment_reason": "inspection_failed",
                       "missing_extra": False, "unavailable_extra": True}
        self._material_preflight_result(page_key, worker, (worker.signature, [unavailable] * len(worker.invoices)))
        if self._worker_callback_allowed():
            self.statusBar().showMessage("文件检查失败，请刷新后重试。", 5000)

    def _material_preflight_finished(self, page_key, worker):
        attr = f"_{page_key}_preflight_worker"
        if getattr(self, attr, None) is not worker:
            return
        setattr(self, attr, None)
        if not self._worker_callback_allowed():
            return
        worker.deleteLater()
        restoring = (getattr(self, "_complete_backup_mode", "") == "restore"
                     and self._data_operation_gate.owner == "完整备份操作")
        if self._current_page_key() == page_key and not restoring:
            if page_key == "export" and getattr(self, "_export_material_refresh", "page") == "selection":
                self._sync_export_claim_selection()
            else:
                getattr(self, f"_refresh_{page_key}_page")()
        else:
            # Hidden pages inspect again when visited; never retain old file results.
            setattr(self, f"_{page_key}_material_result", None)
            setattr(self, f"{page_key}_dirty", True)

    def _collect_overview_metrics(self) -> dict | None:
        if not hasattr(self, "db") or self.db is None:
            return None
        month_prefix = datetime.now().strftime("%Y-%m")
        try:
            counts = self.db.review_overview_counts(month_prefix)
        except Exception:
            return None

        month_rows = counts.get("month_invoices", [
            {"total_amount": value, "currency": "CNY"} for value in counts.get("month_amounts", ())
        ])
        month_total = currency_amounts(month_rows).get("CNY", Decimal("0"))
        month_total_text = currency_total(month_rows)
        export_ready = 0
        materials_pending = False

        try:
            from ..claim_export import export_preflight_blockers

            claims = [claim for claim in self.db.list_claim_groups() if claim.get("status") != "reimbursed"]
            duplicate_ids = self.db.duplicate_review_snapshot()["duplicate"]
            claim_invoices: dict[int, list[dict]] = {}
            material_invoices: list[dict] = []
            for claim in claims:
                claim_id = int(claim.get("id"))
                rows = self.db.get_claim_invoices(claim_id)
                claim_invoices[claim_id] = rows
                for inv in rows:
                    if is_pending_evidence_invoice(inv):
                        continue
                    if (inv.get("review_status") or TO_REVIEW) == APPROVED:
                        material_invoices.append(inv)
            # One inspection pass for the whole page: the per-claim calls used
            # to wait for their own small batch, which left the pool idle.
            inspected = self._page_materials(material_invoices, "overview",
                defer=getattr(self, "_overview_defer_materials", False))
            materials_pending = inspected is None
            materials_by_id = {
                int(inv.get("id")): result
                for inv, result in zip(material_invoices, inspected or [])
            }
            for claim in ([] if materials_pending else claims):
                claim_id = int(claim.get("id"))
                stats = self._claim_export_preflight_stats_for_range(
                    claim_id,
                    include_to_review=False,
                    invoices=claim_invoices.get(claim_id, []),
                    materials_by_id=materials_by_id,
                    duplicate_ids=duplicate_ids,
                )
                if int(stats.get(APPROVED, 0) or 0) and not export_preflight_blockers(stats):
                    export_ready += 1
        except Exception:
            export_ready = 0

        return {
            "today_imported": 0,
            "to_review": int(counts.get("to_review", 0)),
            "error": int(counts.get("error", 0)),
            "needs_fix": int(counts.get("needs_fix", 0)),
            "month_total": month_total,
            "month_total_text": month_total_text,
            "materials_pending": materials_pending,
            "export_ready": export_ready,
            "total": int(counts.get("total", 0)),
        }

    def _read_recent_runtime_logs(self, max_lines: int = 80) -> list[str]:
        log_dir = RUNTIME_DIR / "logs"
        if not log_dir.exists():
            return []
        log_files = sorted(log_dir.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
        if not log_files:
            return []
        try:
            lines = log_files[0].read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            return []
        return [line for line in lines[-max_lines:] if line.strip()]

    def _configured_email_accounts(self) -> list[dict]:
        from ..config import get_email_accounts, load_config_safe
        cfg = getattr(self, "config", None) or load_config_safe()
        try:
            return [dict(account) for account in get_email_accounts(cfg)]
        except Exception:
            return []

    @staticmethod
    def _sync_account_key(account: dict) -> str:
        return str(account.get("mailbox_key") or account.get("address") or "legacy").strip() or "legacy"

    def _sync_status_entries(self) -> list[dict]:
        from ..config import is_outlook_like_account
        from ..log_privacy import mask_email as _mask_email

        accounts = self._configured_email_accounts()
        latest_by_account: dict[str, dict] = {}
        db = getattr(self, "db", None)
        if db is not None and getattr(db, "is_open", False):
            try:
                latest_rows = db.get_latest_mailbox_sync_history() or {}
                if isinstance(latest_rows, dict):
                    latest_by_account = {
                        str(key).strip().casefold(): row
                        for key, row in latest_rows.items()
                        if isinstance(row, dict)
                    }
            except Exception:
                latest_by_account = {}
        entries: list[dict] = []
        for account in accounts:
            key = self._sync_account_key(account)
            address = str(account.get("address") or "").strip()
            name = str(account.get("name") or "").strip()
            if not name or name.casefold() == address.casefold():
                name = _mask_email(address) or key
            provider = str(account.get("provider") or "")
            server = ""
            imap = account.get("imap")
            if isinstance(imap, dict):
                server = str(imap.get("server") or "")
            outlook = bool(is_outlook_like_account(provider, address, server))
            latest = latest_by_account.get(key.casefold())
            if outlook and not latest:
                text = f"{name}：暂不支持 OAuth2（Outlook/Microsoft），未同步"
            else:
                text = sync_history_entry_text(name, latest)
            reminder = sync_reminder_state(latest, account_outlook=outlook)
            entries.append({
                "key": key,
                "name": name,
                "address": address,
                "outlook": outlook,
                "latest": latest,
                "text": text,
                "reminder": reminder,
            })
        return entries

    def _refresh_sync_status_ui(self) -> None:
        label = getattr(self, "lbl_hci_sync_history", None)
        entries = self._sync_status_entries()
        if label is not None:
            label.setText("\n".join(entry["text"] for entry in entries) or "尚未配置启用的邮箱账户")
        banner = getattr(self, "overview_sync_reminder", None)
        if banner is None:
            return
        dismissed = getattr(self, "_sync_reminder_dismissed", set())
        active = [
            entry for entry in entries
            if entry["reminder"].get("show") and entry["key"] not in dismissed
        ]
        self._sync_reminder_keys = [entry["key"] for entry in active]
        reminder_label = getattr(self, "lbl_hci_sync_reminder", None)
        now_btn = getattr(self, "btn_hci_sync_reminder_now", None)
        if not active:
            banner.hide()
            return
        first = active[0]
        if len(active) == 1:
            text = f"{first['name']}：{first['reminder']['message']}"
        else:
            text = (
                f"{first['name']} 等 {len(active)} 个账号："
                f"{first['reminder']['message']}"
            )
        if reminder_label is not None:
            reminder_label.setText(text)
            reminder_label.setToolTip("\n".join(
                f"{entry['name']}：{entry['reminder']['message']}" for entry in active
            ))
        if now_btn is not None:
            now_btn.setText("立即同步")
            now_btn.setEnabled(True)
            now_btn.setToolTip("立即同步超期未同步的邮箱账号")
        banner.show()

    def _sync_reminder_now_clicked(self) -> None:
        keys = list(getattr(self, "_sync_reminder_keys", []) or [])
        if not keys:
            self._switch_main_page("imports")
            return
        self._scan_email_clicked(
            selected_keys=keys,
            trigger_btn=getattr(self, "btn_hci_sync_reminder_now", None),
        )

    def _dismiss_sync_reminder(self) -> None:
        dismissed = getattr(self, "_sync_reminder_dismissed", None)
        if not isinstance(dismissed, set):
            dismissed = set()
            self._sync_reminder_dismissed = dismissed
        dismissed.update(getattr(self, "_sync_reminder_keys", []) or [])
        banner = getattr(self, "overview_sync_reminder", None)
        if banner is not None:
            banner.hide()

    def _toggle_pending_months(self, checked: bool) -> None:
        label = getattr(self, "lbl_overview_pending_months", None)
        button = getattr(self, "btn_overview_pending_months", None)
        if label is None or button is None:
            return
        summary = getattr(self, "_pending_reimbursement_summary", {}) or {}
        has_months = bool(summary.get("months"))
        label.setVisible(bool(checked) and has_months)
        button.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
        button.setAccessibleName(
            ("收起" if checked else "展开") + "待报销月份分布"
        )

    def _refresh_pending_reimbursement_ui(self) -> None:
        headline_label = getattr(self, "lbl_overview_pending_reimbursement", None)
        if headline_label is None:
            return
        db = getattr(self, "db", None)
        summary: dict = {"count": 0, "totals": {}, "months": []}
        history: list[dict] = []
        if db is not None and getattr(db, "is_open", False):
            try:
                summary = db.get_pending_reimbursement_summary() or summary
            except Exception:
                summary = {"count": 0, "totals": {}, "months": []}
            try:
                history = db.list_reimbursed_claim_history(limit=3) or []
            except Exception:
                history = []
        self._pending_reimbursement_summary = summary
        headline = pending_reimbursement_headline(summary)
        headline_label.setText(headline)
        headline_label.setToolTip(f"{headline}（按币种分别汇总）")
        months = list(summary.get("months") or ())
        month_button = getattr(self, "btn_overview_pending_months", None)
        if month_button is not None:
            month_button.setText("月份分布")
            month_button.setToolTip(
                f"查看 {len(months)} 个月的待报销分布" if months else "暂无待报销月份"
            )
            month_button.setEnabled(bool(months))
            if not months and month_button.isChecked():
                month_button.blockSignals(True)
                month_button.setChecked(False)
                month_button.blockSignals(False)
        month_label = getattr(self, "lbl_overview_pending_months", None)
        if month_label is not None:
            month_label.setText("\n".join(pending_reimbursement_month_lines(summary)))
            month_label.setVisible(bool(month_button is not None and month_button.isChecked() and months))
        create_button = getattr(self, "btn_hci_create_period_claim", None)
        if create_button is not None:
            count = int(summary.get("count", 0) or 0)
            create_button.setText("新建本期报销")
            create_button.setEnabled(count > 0)
            create_button.setToolTip(
                f"新建报销组并自动带入 {count} 张待报销发票"
                if count
                else "当前没有待报销发票"
            )
        history_label = getattr(self, "lbl_overview_reimbursed_history", None)
        if history_label is not None:
            if history:
                history_label.setText("\n".join(
                    reimbursement_history_entry_text(item) for item in history[:3]
                ))
            else:
                history_label.setText("暂无已报销记录")

    def _create_period_reimbursement_claim(self, claim_name: str | None = None):
        if isinstance(claim_name, bool):
            claim_name = None
        db = getattr(self, "db", None)
        if db is None or not getattr(db, "is_open", False):
            return None
        try:
            pending = db.list_pending_reimbursement_invoices()
        except Exception as exc:
            _log.warning("Unable to list pending reimbursement invoices: %s", type(exc).__name__)
            QMessageBox.warning(self, "无法新建本期报销", "暂时无法读取待报销发票，请稍后重试。")
            return None
        if not pending:
            self.statusBar().showMessage("当前没有待报销发票。", 4000)
            self._refresh_overview_page()
            return None
        if claim_name is None:
            default_name = f"{datetime.now().strftime('%Y-%m')} 本期报销"
            entered, accepted = QInputDialog.getText(
                self,
                "新建本期报销",
                f"将自动带入 {len(pending)} 张待报销发票，报销组名称：",
                text=default_name,
            )
            if not accepted:
                return None
            claim_name = str(entered or "").strip()
        name = str(claim_name or "").strip() or f"{datetime.now().strftime('%Y-%m')} 本期报销"
        if not self._try_begin_data_operation("新建本期报销"):
            return None
        try:
            claim_id = db.create_claim_group(name)
            added = 0
            for invoice in pending:
                if db.add_invoice_to_claim(claim_id, int(invoice["id"])):
                    added += 1
            if added == 0:
                try:
                    db.delete_claim_group_if_empty(claim_id)
                except Exception:
                    pass
                QMessageBox.warning(
                    self,
                    "未加入发票",
                    "待报销发票状态已变化，未能加入新报销组，请刷新后重试。",
                )
                self._refresh_overview_page()
                return None
            self.statusBar().showMessage(
                f"已新建“{name}”并带入 {added} 张待报销发票。",
                6000,
            )
            self._load_claims(selected_claim_id=claim_id)
            self._load_invoices()
            self._refresh_overview_page()
            self._refresh_export_page()
            self._switch_main_page("export")
            group_list = getattr(self, "export_group_list", None)
            if group_list is not None:
                for row in range(group_list.count()):
                    item = group_list.item(row)
                    if item is not None and item.data(Qt.UserRole) == claim_id:
                        group_list.setCurrentRow(row)
                        break
            return claim_id
        except Exception as exc:
            _log.error("Failed to create period reimbursement claim: %s", type(exc).__name__)
            QMessageBox.critical(
                self,
                "新建本期报销失败",
                "报销组未能创建或带入发票，请检查本地数据后重试。",
            )
            return None
        finally:
            self._end_data_operation("新建本期报销")

    def _pending_failure_groups(self) -> list[dict]:
        db = getattr(self, "db", None)
        if db is None or not getattr(db, "is_open", False):
            return []
        try:
            items = db.list_pending_failures() or []
        except Exception:
            return []
        return group_pending_failures(items)

    def _pending_failure_account_names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        for account in self._configured_email_accounts():
            key = self._sync_account_key(account)
            address = str(account.get("address") or "").strip()
            name = str(account.get("name") or "").strip()
            if not name or name.casefold() == address.casefold():
                name = mask_email(address) or key
            names[key] = name
        return names

    def _refresh_pending_issues_ui(self) -> None:
        groups = self._pending_failure_groups()
        self._pending_issue_groups = groups
        panel = getattr(self, "import_pending_issues_panel", None)
        if panel is None:
            return
        total = sum(int(group.get("count", 0) or 0) for group in groups)
        panel.setVisible(bool(groups))
        if not groups:
            return
        title = getattr(self, "lbl_import_pending_title", None)
        if title is not None:
            title.setText(f"待处理 {total} 项")
        summary = getattr(self, "lbl_import_pending_summary", None)
        if summary is not None:
            summary.setText(" · ".join(
                f"{group['label']} {int(group.get('count', 0) or 0)}"
                for group in groups
            ))
        names = self._pending_failure_account_names()
        layout = getattr(self, "import_pending_groups_layout", None)
        if layout is not None:
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
            for group in groups:
                row = QWidget(panel)
                row_layout = QVBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(2)
                heading = QLabel(
                    f"{group['label']}（{int(group.get('count', 0) or 0)}）"
                    + ("" if group.get("retryable") else " · 需要补授权码"),
                    row,
                )
                heading.setProperty("class", "DetailFieldKey")
                heading.setWordWrap(True)
                row_layout.addWidget(heading)
                for entry in list(group.get("items") or ())[:3]:
                    detail = QLabel(format_failure_item(entry, account_names=names), row)
                    detail.setWordWrap(True)
                    detail.setProperty("class", "SectionHint")
                    row_layout.addWidget(detail)
                extra = len(group.get("items") or ()) - 3
                if extra > 0:
                    more = QLabel(f"另有 {extra} 项同原因待处理", row)
                    more.setProperty("class", "SectionHint")
                    row_layout.addWidget(more)
                layout.addWidget(row)
        retry_btn = getattr(self, "btn_import_retry_pending", None)
        if retry_btn is not None:
            retry_keys = sorted({
                str(key)
                for group in groups if group.get("retryable")
                for key in (group.get("mailbox_keys") or ())
                if str(key).strip()
            })
            retry_count = sum(int(group.get("retryable_count", 0) or 0) for group in groups)
            retry_btn.setText("一键重试失败项")
            retry_btn.setToolTip(
                f"重试 {retry_count} 项可自动处理的失败"
                if retry_count
                else "当前没有可自动重试的失败项"
            )
            retry_btn.setVisible(bool(retry_keys))
            retry_btn.setEnabled(bool(retry_keys))
        reauth_btn = getattr(self, "btn_import_reauth_pending", None)
        if reauth_btn is not None:
            needs_reauth = any(not group.get("retryable") for group in groups)
            reauth_btn.setVisible(needs_reauth)
            reauth_btn.setEnabled(needs_reauth)

    def _retry_pending_failures(self, mailbox_keys: list[str] | None = None) -> None:
        if mailbox_keys is None:
            groups = self._pending_failure_groups()
            keys = sorted({
                str(key)
                for group in groups if group.get("retryable")
                for key in (group.get("mailbox_keys") or ())
                if str(key).strip()
            })
        else:
            keys = sorted({str(key) for key in mailbox_keys if str(key).strip()})
        if not keys:
            QMessageBox.information(self, "暂无重试项", "当前没有可自动重试的失败项；授权问题请先补授权码。")
            return
        self.write_log(f" [待处理] 准备重试 {len(keys)} 个账号的失败项。")
        self._scan_email_clicked(
            selected_keys=keys,
            trigger_btn=getattr(self, "btn_import_scan_selected", None),
            retry_failed=True,
        )

    def _open_reauth_from_pending(self) -> None:
        self.statusBar().showMessage("请在邮箱账户中补充授权码后重新同步。", 5000)
        self._switch_main_page("settings", sub_tab=1)

    def _refresh_overview_page(self) -> None:
        if self._defer_page_refresh("overview"):
            self.overview_dirty = True
            return
        self.overview_dirty = False
        self._refresh_pending_reimbursement_ui()
        self._refresh_sync_status_ui()
        performance_trace = self._performance_probe.begin("list_refresh", surface="overview")
        self._overview_defer_materials = True
        try:
            metrics = self._collect_overview_metrics()
        finally:
            self._overview_defer_materials = False
        self._overview_metric_snapshot = metrics
        if performance_trace is not None:
            performance_trace.mark("metrics_query")
        integer_keys = ("today_imported", "to_review", "error", "needs_fix", "export_ready", "total")
        if (
            metrics is None
            or any(not isinstance(metrics.get(key), int) for key in integer_keys)
            or not isinstance(metrics.get("month_total"), Decimal)
        ):
            retry = make_button("重试", variant="secondary")
            retry.clicked.connect(self._refresh_overview_page)
            self.overview_state_stack.show_error("无法读取工作台数据", retry=retry)
            for label in self.overview_value_labels.values():
                label.set_value("—")
            self.lbl_overview_month_total.setText(f"{datetime.now().month}月 —")
            if performance_trace is not None:
                performance_trace.finish("error_state", surface="overview")
            return

        # Name the actual calendar month: the total only counts invoices
        # whose expense date falls in the current month, which otherwise
        # reads as a broken zero after importing older months' invoices.
        current_month = datetime.now().month
        self.lbl_overview_month_total.setText(f"{current_month}月 {metrics['month_total_text']}")
        self.lbl_overview_month_total.setToolTip(
            f"按费用日期统计的 {current_month} 月发票含税总额"
        )

        if metrics["total"] == 0:
            action = make_button("开始导入", variant="primary")
            action.clicked.connect(lambda: self._switch_main_page("imports"))
            self.overview_state_stack.show_empty(
                "还没有发票", "先从本地、邮箱或手机导入第一张发票。", action=action
            )
            if hasattr(self, "overview_activity_card"):
                self.overview_activity_card.setVisible(False)
            if performance_trace is not None:
                performance_trace.finish("empty_state", surface="overview")
            return

        self.overview_state_stack.show_content()
        if hasattr(self, "overview_activity_card"):
            self.overview_activity_card.setVisible(True)
        if performance_trace is not None:
            performance_trace.mark("widget_update")

        self.overview_value_labels["to_review"].set_value(f"{metrics['to_review']} 张")
        self.overview_value_labels["error"].set_value(f"{metrics['error']} 张")
        self.overview_value_labels["needs_fix"].set_value(f"{metrics['needs_fix']} 张")
        self.overview_value_labels["export_ready"].set_value(
            "检查中…" if metrics.get("materials_pending") else f"{metrics['export_ready']} 组")
        activity, new_pending = self._latest_new_invoice_activity()
        self._set_import_review_result_scope(
            activity,
            new_pending,
            getattr(self, "_last_review_scope_error", None),
        )
        if self._mobile_upload_processing:
            self.lbl_overview_recent_imports.setText("正在处理本批手机上传，完成后可进入审核")
            self.btn_overview_new_review.setText("正在处理本批上传…")
            self.btn_overview_new_review.setEnabled(False)
            self.btn_overview_new_review.setVisible(True)
            self.btn_overview_history_review.setText("继续历史待办")
        elif activity is not None and new_pending:
            has_restored = bool(activity.restored or (set(activity.review_invoice_ids) - set(activity.new_invoice_ids)))
            total_review = len(activity.review_invoice_ids)
            if activity.source == "mobile":
                self.lbl_overview_recent_imports.setText(
                    f"本批手机上传共 {total_review} 张待审核记录。"
                )
                self.btn_overview_new_review.setText(f"审核本批 {len(new_pending)} 张")
            elif has_restored:
                self.lbl_overview_recent_imports.setText(
                    f"本次导入/恢复共 {total_review} 张，其中 {len(new_pending)} 张待确认。"
                )
                self.btn_overview_new_review.setText(f"处理本次 {len(new_pending)} 张")
            else:
                self.lbl_overview_recent_imports.setText(
                    f"本次新增 {activity.added} 张，其中 {len(new_pending)} 张待确认。"
                )
                self.btn_overview_new_review.setText(f"处理新增 {len(new_pending)} 张")
            self.btn_overview_new_review.setVisible(True)
            self.btn_overview_new_review.setEnabled(True)
            self.btn_overview_history_review.setText("继续历史待办")
        else:
            self.lbl_overview_recent_imports.setText("默认仅同步新邮件，已有记录保持原样")
            self.btn_overview_new_review.setEnabled(True)
            self.btn_overview_new_review.setVisible(False)
            self.btn_overview_history_review.setText("开始审核")
        self.lbl_overview_health.setText(
            f"待审核 {metrics['to_review']} 张 / 异常 {metrics['error']} 张 / 待补全 {metrics['needs_fix']} 张。"
        )
        if hasattr(self, "lbl_overview_next_actions"):
            if metrics["to_review"] > 0:
                self.lbl_overview_next_actions.setText("建议顺序：优先清待审核，再回头处理异常和待补全")
            elif metrics["needs_fix"] > 0 or metrics["error"] > 0:
                self.lbl_overview_next_actions.setText("审核队列已经清空，下一步优先补材料或处理异常")
            else:
                self.lbl_overview_next_actions.setText("当前队列较干净，可以直接检查报销组并准备导出")
        if hasattr(self, "lbl_overview_export_hint"):
            self.lbl_overview_export_hint.setText(
                "正在检查报销组原件和材料…" if metrics.get("materials_pending") else
                ("可直接进入报销组，确认范围后导出。" if metrics['export_ready'] else "进入报销组查看待处理项，补齐后再导出。")
            )
        if hasattr(self, "overview_timeline"):
            self.overview_timeline.clear()
            last_scan = getattr(self, "_last_scan_summary", {}) or {}
            if activity is not None:
                when, source, description = self._format_import_activity(activity)
                self.overview_timeline.add_entry(when, source, description)
            elif last_scan:
                self.overview_timeline.add_entry("最近", "邮箱扫描", self._format_scan_result_for_people(last_scan).replace("最近扫描：", ""))
            if hasattr(self, "overview_activity_card"):
                self.overview_activity_card.setVisible(activity is not None or bool(last_scan))
        if performance_trace is not None:
            performance_trace.finish("layout_schedule", surface="overview")

    def _remaining_review_ids(
        self,
        activity: ImportActivity,
        *,
        strict: bool = False,
    ) -> tuple[int, ...]:
        """Return live IDs from an activity, optionally failing closed."""
        review_ids = activity.review_invoice_ids
        if not review_ids:
            return ()
        try:
            rows = self.db.list_invoices_by_ids(review_ids, include_deleted=False)
            return tuple(
                int(row["id"])
                for row in rows
                if (row.get("review_status") or TO_REVIEW) == TO_REVIEW
            )
        except Exception as exc:
            if strict:
                raise ReviewScopeResolutionError(
                    "unable to resolve live review IDs for import activity"
                ) from exc
            self._last_review_scope_error = exc
            return ()

    def _latest_new_invoice_activity(
        self,
        *,
        strict: bool = False,
    ) -> tuple[ImportActivity | None, tuple[int, ...]]:
        """Return the newest import activity and its live review work.

        An activity without review IDs is a deliberate barrier: it represents
        the newest import outcome and must not cause the UI to resurrect an
        older batch.
        """
        self._last_review_scope_error = None
        for activity in getattr(self, "_import_activities", []):
            if not activity.review_invoice_ids:
                return activity, ()
            pending = self._remaining_review_ids(activity, strict=strict)
            return activity, pending
        return None, ()

    def _set_import_review_result_scope(
        self,
        activity: ImportActivity | None,
        pending_ids: tuple[int, ...] | list[int] = (),
        error: Exception | None = None,
    ) -> None:
        self._import_review_result_scope_initialized = True
        self._import_review_result_activity = activity
        self._import_review_result_pending_ids = tuple(
            int(invoice_id) for invoice_id in (pending_ids or ())
        )
        self._import_review_result_scope_error = error

    def _refresh_import_review_result_scope(
        self,
    ) -> tuple[ImportActivity | None, tuple[int, ...]]:
        try:
            activity, pending_ids = self._latest_new_invoice_activity(strict=True)
        except Exception as exc:
            self._set_import_review_result_scope(None, (), exc)
            return None, ()
        pending_ids = tuple(pending_ids or ())
        self._set_import_review_result_scope(activity, pending_ids)
        return activity, pending_ids

    def _report_import_review_scope_failure(self, error: Exception) -> None:
        message = "无法确定本次导入的审核范围，未打开审核队列。"
        try:
            self.write_log(f" [审核范围] {message}: {error}")
        except Exception:
            pass
        try:
            self.statusBar().showMessage(message, 5000)
        except Exception:
            pass

    def _open_new_invoice_review(
        self,
        activity: ImportActivity | None = None,
        pending_ids: tuple[int, ...] | list[int] | None = None,
    ) -> None:
        # Qt's clicked signal may pass its checked boolean to this legacy slot.
        if isinstance(activity, bool) and pending_ids is None:
            activity = None
        explicit_scope = activity is not None or pending_ids is not None
        if not explicit_scope:
            try:
                activity, pending_ids = self._latest_new_invoice_activity(
                    strict=True
                )
            except Exception as exc:
                self._report_import_review_scope_failure(exc)
                return

        if activity is None or not pending_ids:
            self._refresh_overview_page()
            return

        prepared_ids = self._prepare_import_activity_review(
            activity,
            pending_ids=tuple(pending_ids),
        )
        if not prepared_ids:
            self._refresh_overview_page()
            return
        # The caller owns the authoritative list refresh. The handoff helper
        # below only changes page/selection state and never reloads the list.
        self._load_invoices()
        self._open_import_activity_review(
            activity,
            pending_ids=prepared_ids,
            scope_prepared=True,
        )

    def _prepare_import_activity_review(
        self,
        activity: ImportActivity,
        *,
        pending_ids: tuple[int, ...] | None = None,
    ) -> tuple[int, ...]:
        """Install the authoritative scope/filter before the single list load."""
        if pending_ids is None:
            pending_ids = self._remaining_review_ids(activity)
        pending_ids = tuple(int(invoice_id) for invoice_id in pending_ids)
        if not pending_ids:
            self._clear_review_scope(reload=False)
            return ()
        self._review_scope_ids = pending_ids
        self._review_scope_total = len(activity.review_invoice_ids)
        self._review_scope_has_restored = bool(
            activity.restored > 0
            or any(
                invoice_id not in activity.new_invoice_ids
                for invoice_id in activity.review_invoice_ids
            )
        )
        self._review_scope_duplicate_outcomes = tuple(activity.duplicate_outcomes)
        # A batch handoff owns its filter scope. Historical searches must not
        # hide the records behind the explicit "处理新增" action.
        self.txt_search.blockSignals(True)
        self.txt_search.clear()
        self.txt_search.blockSignals(False)
        if hasattr(self, "search_reload_timer"):
            self.search_reload_timer.stop()
        self.column_filters.clear()
        self._column_filters_load_all = False
        self._sync_column_filters_to_checkboxes()
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self.current_filter_status = TO_REVIEW
        self._sync_review_filter_control()
        return pending_ids

    def _open_import_activity_review(
        self,
        activity: ImportActivity,
        *,
        pending_ids: tuple[int, ...] | None = None,
        scope_prepared: bool = False,
    ) -> None:
        if not scope_prepared:
            pending_ids = self._prepare_import_activity_review(
                activity,
                pending_ids=pending_ids,
            )
        elif pending_ids is None:
            pending_ids = tuple(getattr(self, "_review_scope_ids", ()))
        if not pending_ids:
            self._clear_review_scope(reload=False)
            return

        # Scope installation and the authoritative list load happen before
        # this handoff helper is called by completion paths. Keeping this
        # function handoff-only prevents a hidden second _load_invoices().
        active_trace = getattr(self, "_performance_active_completion_trace", None)
        self._performance_completion_call(
            active_trace,
            "page_handoff",
            self._switch_main_page,
            "review",
            preserve_review_scope=True,
            surface="review",
        )

    def _mark_completion_page_dirty(self, page_key: str) -> None:
        if page_key in {"overview", "imports", "settings"}:
            setattr(self, f"{page_key}_dirty", True)

    def _mark_hidden_completion_pages(self, target_surface: str) -> None:
        """Invalidate non-target summary pages without blocking handoff."""
        for page_key in ("overview", "imports", "settings"):
            if page_key != target_surface:
                self._mark_completion_page_dirty(page_key)

    def _refresh_visible_completion_page(self, trace) -> None:
        """Refresh the visible summary page before local completion UI."""
        surface = self._performance_current_surface()
        callbacks = {
            "overview": self._refresh_overview_page,
            "imports": self._refresh_imports_page,
            "settings": self._refresh_settings_page,
        }
        callback = callbacks.get(surface)
        if callback is not None:
            self._performance_completion_call(
                trace,
                f"refresh_{surface}",
                callback,
                surface=surface,
            )
        for page_key in callbacks:
            if page_key != surface:
                self._mark_completion_page_dirty(page_key)

    def _clear_review_scope(self, *, reload: bool = True) -> None:
        self._review_scope_origin = ""
        if not getattr(self, "_review_scope_ids", ()) and not getattr(self, "_review_scope_total", 0):
            return
        self._review_scope_ids = ()
        self._review_scope_total = 0
        self._review_scope_has_restored = False
        self._review_scope_duplicate_outcomes = ()
        if reload and getattr(self, "db", None) and self.db.is_open:
            self._load_invoices()

    def _update_review_scope_ui(self) -> None:
        label = getattr(self, "lbl_review_scope", None)
        completion = getattr(self, "review_scope_completion", None)
        if label is None or completion is None:
            return
        self.btn_return_claim.setVisible(getattr(self, "_review_scope_origin", "") == "export")
        scope_ids = tuple(getattr(self, "_review_scope_ids", ()))
        total = int(getattr(self, "_review_scope_total", 0) or 0)
        if not scope_ids and not total:
            label.hide()
            completion.hide()
            if hasattr(self, "btn_review_scope_duplicates"):
                self.btn_review_scope_duplicates.hide()
            return
        pending = self.db.count_review_invoices(ReviewQuery(
            status=TO_REVIEW,
            invoice_ids=scope_ids,
        )) if scope_ids else 0
        has_restored = bool(getattr(self, "_review_scope_has_restored", False))
        if getattr(self, "_review_scope_origin", "") == "export":
            label.setText(f"来自报销组 · {total} 张记录 · {pending} 张待审核")
            label.show()
            completion.hide()
            self.btn_review_scope_duplicates.hide()
            return
        if pending:
            prefix = "本次导入" if has_restored else "本次新增"
            duplicate_count = len(getattr(self, "_review_scope_duplicate_outcomes", ()))
            if duplicate_count:
                label.setText(
                    f"{prefix} {total} 张 · {pending} 张待确认 · 重复跳过 {duplicate_count} 张"
                )
            else:
                label.setText(f"{prefix} · {pending} 张待确认")
            label.show()
            completion.hide()
        else:
            label.setText("本次已处理完成")
            label.show()
            completion.show()
        if hasattr(self, "btn_review_scope_duplicates"):
            self.btn_review_scope_duplicates.setVisible(
                bool(getattr(self, "_review_scope_duplicate_outcomes", ()))
            )

    def _return_from_review_scope(self) -> None:
        self._clear_review_scope(reload=False)
        self._switch_main_page("overview")

    def _continue_historical_review(self) -> None:
        self._clear_review_scope(reload=False)
        self._switch_main_page("review")
        self._load_invoices()

    def _select_import_source(self, source: str) -> None:
        """Select an import task; business actions stay inside that task."""
        self._set_import_source_selected(source)

    def _set_import_source_selected(self, source: str) -> None:
        self._selected_import_source = source
        for key, card in getattr(self, "import_source_cards", {}).items():
            card.set_selected(key == source)
        source_card = getattr(self, "import_source_card", None)
        if source_card is not None:
            source_card.lbl_hint.setText({
                "mail": "同步已配置邮箱中的新邮件；查找历史材料可使用重新检查。",
                "local": "选择 PDF、OFD、图片或 ZIP；原文件保留，材料复制到本机。",
                "mobile": "手机与电脑连接同一可信局域网，启动临时会话后扫码上传。",
            }.get(source, "选择这次导入的来源。"))
        if hasattr(self, "import_task_stack"):
            task_page = getattr(self, "_import_task_pages", {}).get(source)
            if task_page is not None:
                self.import_task_stack.setCurrentWidget(task_page)
        self._apply_import_workspace_layout()

    def _apply_import_workspace_layout(self, width: int | None = None) -> None:
        """Apply responsive stacked or side-by-side layout for import workspace."""
        if getattr(self, "_shutdown_requested", False):
            return
        required = (
            "imports_shell_layout",
            "import_source_card",
            "import_task_stack",
            "import_mail_recent_card",
            "imports_workspace_host",
        )
        if not all(hasattr(self, name) for name in required):
            return
        w = width if width is not None and width > 0 else (self.width() or 1440)
        has_main_row = hasattr(self, "import_main_row_layout")

        self.imports_workspace_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        nav_collapsed = getattr(self, "_nav_compact", False)
        sidebar_w = 56 if nav_collapsed else 180
        fallback_page_width = max(0, w - sidebar_w - 48)

        workspace_scroll = getattr(self, "imports_workspace_scroll", None)
        if width is None and workspace_scroll is not None and workspace_scroll.viewport() is not None and workspace_scroll.viewport().width() > 0:
            page_width = workspace_scroll.viewport().width()
        else:
            page_width = fallback_page_width
        workspace_width = max(0, page_width - 24)

        current_source = getattr(self, "_selected_import_source", "mail")
        panel = getattr(self, "mobile_upload_panel", None)
        controller = getattr(self, "mobile_upload_controller", None)
        active_widgets = set()
        if panel is not None:
            active_widgets = {
                getattr(panel, "active_page", None),
                getattr(panel, "starting_page", None),
            }
        mobile_active = (
            current_source == "mobile"
            and (
                panel.stack.currentWidget() in active_widgets
                if panel is not None and hasattr(panel, "stack")
                else False
            )
        ) or bool(getattr(controller, "is_starting", False))
        compact_task = current_source == 'local' or (current_source == 'mobile' and not mobile_active)

        # Rule A: Source selection card always stays at the top full row.
        self.imports_shell_layout.setDirection(QBoxLayout.TopToBottom)
        self.imports_shell_layout.setStretch(0, 0)
        self.imports_shell_layout.setStretch(1, 0)

        self.import_source_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.import_source_card.setMinimumWidth(0)
        self.import_source_card.setMaximumWidth(16777215)
        self.import_source_card.body_layout.setDirection(
            QBoxLayout.LeftToRight if w >= 600 else QBoxLayout.TopToBottom
        )

        # Min-content rules for side-by-side placement of Task Card and Recent Run Card:
        # - When mobile is active, mobile card needs comfortable width >= 900
        # - For other tasks (mail, local, idle mobile), task card min width >= 780
        # - Recent run card min width >= 300
        # - Gap between cards >= 20
        recent_min = 300
        gap = 20
        if current_source == "mobile" and mobile_active:
            task_min = 900
        else:
            task_min = 780

        min_side_by_side_workspace_width = task_min + recent_min + gap

        # Pure min-content based decision:
        # If workspace_width < min_side_by_side_workspace_width, vertically stack.
        # Otherwise, when ample space is available, allow Task + Recent side-by-side.
        force_vertical_stack = workspace_width < min_side_by_side_workspace_width

        if not force_vertical_stack and has_main_row:
            # Wide desktop (ample width for side-by-side):
            self.import_main_row_layout.setDirection(QBoxLayout.LeftToRight)
            self.import_main_row_layout.setStretch(0, 1)
            self.import_main_row_layout.setStretch(1, 0)
            self.import_main_row_layout.setAlignment(Qt.AlignTop)

            if compact_task:
                self.import_task_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
            else:
                self.import_task_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.import_task_stack.setMinimumWidth(task_min)
            self.import_task_stack.setMaximumWidth(16777215 if current_source == "mobile" else 900)

            recent_width = 320 if workspace_width <= 1250 else 340
            self.import_mail_recent_card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
            self.import_mail_recent_card.setMinimumWidth(recent_width)
            self.import_mail_recent_card.setMaximumWidth(recent_width)
            self.import_mail_recent_card.setFixedWidth(recent_width)
        else:
            # Vertical stack: Task card full row, Recent run card full row below it
            if has_main_row:
                self.import_main_row_layout.setDirection(QBoxLayout.TopToBottom)
                self.import_main_row_layout.setStretch(0, 0)
                self.import_main_row_layout.setStretch(1, 0)
                self.import_main_row_layout.setAlignment(Qt.AlignTop)

            if compact_task:
                self.import_task_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
            else:
                self.import_task_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.import_task_stack.setMinimumWidth(0)
            self.import_task_stack.setMaximumWidth(16777215)

            self.import_mail_recent_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
            self.import_mail_recent_card.setMinimumWidth(0)
            self.import_mail_recent_card.setMaximumWidth(16777215)

        self.import_local_task_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.import_mobile_task_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred if mobile_active else QSizePolicy.Maximum)
        self.import_mail_accounts_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

        self.imports_workspace_host.setMinimumWidth(0)
        self.imports_workspace_host.updateGeometry()
        self.import_task_stack.updateGeometry()
        if has_main_row:
            self.import_main_row.updateGeometry()

    def _toggle_import_rules(self, checked: bool) -> None:
        """Progressive disclosure for the scan-rule reference block."""
        self.import_rules_detail.setVisible(bool(checked))
        self.btn_import_rules_toggle.setArrowType(
            Qt.DownArrow if checked else Qt.RightArrow
        )
        self.btn_import_rules_toggle.setAccessibleName(
            "收起扫描规则" if checked else "展开扫描规则"
        )

    def _run_import_primary_action(self) -> None:
        """Keep the import page primary action truthful for the chosen account."""
        if self.btn_import_scan_selected.text() == "补授权码":
            self._switch_main_page("settings", sub_tab=1)
            return
        self._scan_selected_email_accounts()

    def _clear_local_failure_details(self) -> None:
        for activity in self._import_activities:
            activity.local_failure_details = ()
        button = getattr(self, "btn_import_recent_failures", None)
        if button is not None:
            button.hide()

    def _record_import_activity(
        self,
        source: str,
        *,
        scanned: int = 0,
        classified: int = 0,
        added: int = 0,
        restored: int = 0,
        duplicates: int = 0,
        failed: int = 0,
        batch_id: str = "",
        status: str = "complete",
        new_invoice_ids: tuple[int, ...] | list[int] = (),
        review_invoice_ids: tuple[int, ...] | list[int] | None = None,
        duplicate_outcomes: tuple[dict, ...] | list[dict] = (),
        local_failure_details: tuple[dict, ...] | list[dict] = (),
    ) -> ImportActivity:
        """Record a structured import outcome for the in-session result surface."""
        self._clear_local_failure_details()
        normalized_batch = str(batch_id or "").strip()
        normalized_new_ids = tuple(dict.fromkeys(int(invoice_id) for invoice_id in new_invoice_ids if int(invoice_id) > 0))
        normalized_added = max(0, int(added or 0))
        normalized_duplicate_outcomes = tuple(
            dict(outcome) for outcome in duplicate_outcomes if isinstance(outcome, dict)
        )
        normalized_failure_details = tuple(
            {"source": str(detail.get("source") or "未命名文件"),
             "reason": str(detail.get("reason") or "文件处理失败。请确认原件可用后重试。")}
            for detail in (local_failure_details or ()) if isinstance(detail, dict)
        ) if source == "local" else ()
        # review_invoice_ids defaults to new_invoice_ids when not provided.
        if review_invoice_ids is None:
            normalized_review_ids = normalized_new_ids
        else:
            normalized_review_ids = tuple(dict.fromkeys(int(invoice_id) for invoice_id in review_invoice_ids if int(invoice_id) > 0))
        if normalized_batch:
            existing = next(
                (activity for activity in self._import_activities if activity.batch_id == normalized_batch),
                None,
            )
            if existing is not None:
                existing.occurred_at = datetime.now()
                existing.scanned = max(0, int(scanned or 0))
                existing.classified = max(0, int(classified or 0))
                existing.added = normalized_added
                existing.restored = max(0, int(restored or 0))
                existing.duplicates = max(0, int(duplicates or 0))
                existing.failed = max(0, int(failed or 0))
                existing.status = str(status or "complete")
                existing.new_invoice_ids = normalized_new_ids
                existing.review_invoice_ids = normalized_review_ids
                existing.duplicate_outcomes = normalized_duplicate_outcomes
                existing.local_failure_details = normalized_failure_details
                self._import_activities.remove(existing)
                self._import_activities.insert(0, existing)
                return existing
        activity = ImportActivity(
            occurred_at=datetime.now(),
            source=source,
            batch_id=normalized_batch,
            scanned=max(0, int(scanned or 0)),
            classified=max(0, int(classified or 0)),
            added=normalized_added,
            restored=max(0, int(restored or 0)),
            duplicates=max(0, int(duplicates or 0)),
            failed=max(0, int(failed or 0)),
            status=str(status or "complete"),
            new_invoice_ids=normalized_new_ids,
            review_invoice_ids=normalized_review_ids,
            duplicate_outcomes=normalized_duplicate_outcomes,
            local_failure_details=normalized_failure_details,
        )
        self._import_activities.insert(0, activity)
        del self._import_activities[10:]
        return activity

    @staticmethod
    def _format_import_activity(activity: ImportActivity) -> tuple[str, str, str]:
        source_labels = {
            "mail": "邮箱扫描",
            "local": "本地导入",
            "mobile": "手机扫码",
        }
        summary_parts = []
        if activity.scanned:
            unit = "接收" if activity.source == "mobile" else "扫描"
            summary_parts.append(f"{unit} {activity.scanned} {'个' if activity.source == 'mobile' else '封'}")
        summary_parts.append(f"新增 {activity.added} 条")
        summary_parts.append(f"重复 {activity.duplicates} 条")
        summary_parts.append(f"失败 {activity.failed} 条")
        state = "danger" if activity.failed or activity.status == "failed" else "success"
        return (
            activity.occurred_at.strftime("%H:%M"),
            source_labels.get(activity.source, "导入"),
            " · ".join(summary_parts),
        )

    @staticmethod
    def _structured_import_fields(activity: ImportActivity) -> list[tuple[str, str]]:
        """Return bounded, real-count rows for the import result card."""
        fields: list[tuple[str, str]] = []
        if activity.scanned:
            fields.append(("检查邮件/文件", str(activity.scanned)))
        if activity.classified:
            fields.append(("识别发票候选", str(activity.classified)))
        fields.append(("新增", str(activity.added)))
        if activity.restored:
            fields.append(("恢复", str(activity.restored)))
        fields.append(("重复", str(activity.duplicates)))
        fields.append(("失败", str(activity.failed)))
        status_labels = {
            "complete": "已完成",
            "cancelled": "已取消",
            "failed": "失败",
        }
        if activity.status != "complete":
            fields.append(("状态", status_labels.get(activity.status, activity.status)))
        return fields

    def _refresh_imports_page(self) -> None:
        performance_trace = self._performance_probe.begin("list_refresh", surface="imports")
        from ..config import get_email_accounts

        if hasattr(self, "import_recent_state_stack"):
            activities = list(getattr(self, "_import_activities", []))
            if activities:
                self.import_recent_state_stack.show_content()
            else:
                self.import_recent_state_stack.show_empty(
                    "本次运行还没有导入记录",
                    "完成一次本地导入、邮箱扫描或手机上传后，结果会显示在这里。",
                )
            if hasattr(self, "import_recent_timeline"):
                self.import_recent_timeline.clear()
                for activity in activities[:3]:
                    when, title, summary = self._format_import_activity(activity)
                    timeline_state = "danger" if activity.failed or activity.status == "failed" else "success"
                    self.import_recent_timeline.add_structured_entry(
                        when,
                        title,
                        self._structured_import_fields(activity),
                        state=timeline_state,
                    )
            latest_act, pending_ids = self._latest_new_invoice_activity()
            self._set_import_review_result_scope(
                latest_act,
                pending_ids,
                getattr(self, "_last_review_scope_error", None),
            )
            if hasattr(self, "btn_import_recent_review"):
                if self._mobile_upload_processing:
                    self.btn_import_recent_review.setText("正在处理本批上传…")
                    self.btn_import_recent_review.setEnabled(False)
                    self.btn_import_recent_review.show()
                elif latest_act is not None and pending_ids:
                    has_restored = bool(latest_act.restored or (set(latest_act.review_invoice_ids) - set(latest_act.new_invoice_ids)))
                    if latest_act.source == "mobile":
                        btn_text = f"审核本批 {len(pending_ids)} 张"
                    elif has_restored:
                        btn_text = f"处理本次 {len(pending_ids)} 张"
                    else:
                        btn_text = f"处理新增 {len(pending_ids)} 张"
                    self.btn_import_recent_review.setText(btn_text)
                    self.btn_import_recent_review.setEnabled(True)
                    self.btn_import_recent_review.show()
                else:
                    self.btn_import_recent_review.setEnabled(True)
                    self.btn_import_recent_review.hide()
            if hasattr(self, "btn_import_recent_duplicates"):
                latest = activities[0] if activities else None
                duplicate_count = len(latest.duplicate_outcomes) if latest is not None else 0
                self.btn_import_recent_duplicates.setText(
                    f"查看重复项（{duplicate_count}）" if duplicate_count else "查看重复项"
                )
                self.btn_import_recent_duplicates.setVisible(duplicate_count > 0)
            if hasattr(self, "btn_import_recent_failures"):
                latest = activities[0] if activities else None
                failure_count = len(latest.local_failure_details) if latest is not None and latest.source == "local" else 0
                self.btn_import_recent_failures.setText(
                    f"查看失败明细（{failure_count}）" if failure_count else "查看失败明细"
                )
                self.btn_import_recent_failures.setVisible(failure_count > 0)

        if performance_trace is not None:
            performance_trace.mark("activity_state")

        if hasattr(self, "mail_checklist_layout"):
            while self.mail_checklist_layout.count():
                child = self.mail_checklist_layout.takeAt(0)
                widget = child.widget()
                if widget is not None:
                    # Hide and detach synchronously: deleteLater alone lets
                    # the old row keep painting at its previous geometry
                    # under the rebuilt list (same fix as ActivityTimeline).
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()

            cfg = getattr(self, "config", None) or load_config_safe()
            accounts = get_email_accounts(cfg)
            self.mail_account_checkboxes = []
            sync_entries = {
                entry["key"].casefold(): entry
                for entry in self._sync_status_entries()
            }
            from ..config import is_outlook_like_account

            if not accounts:
                empty_row = QWidget()
                empty_layout = QHBoxLayout(empty_row)
                empty_layout.setContentsMargins(8, 4, 8, 4)
                lbl_empty = QLabel("暂无已启用的邮箱账户")
                lbl_empty.setProperty("role", "caption")
                lbl_empty.setWordWrap(True)
                empty_layout.addWidget(lbl_empty, 1)
                configure_mail = make_button("添加邮箱", variant="secondary")
                configure_mail.clicked.connect(lambda: self._switch_main_page("settings", sub_tab=1))
                empty_layout.addWidget(configure_mail)
                self.mail_checklist_layout.addWidget(empty_row)
            else:
                for acc in accounts:
                    row_widget = QWidget()
                    row_outer = QVBoxLayout(row_widget)
                    row_outer.setContentsMargins(6, 4, 6, 4)
                    row_outer.setSpacing(2)
                    row_layout = QHBoxLayout()
                    row_layout.setContentsMargins(0, 0, 0, 0)
                    row_layout.setSpacing(8)

                    display_name = str(acc.get("name") or acc.get("address") or "未命名").strip()
                    masked_addr = mask_email(acc.get("address") or "")
                    provider = str(acc.get("provider") or "imap").strip()
                    months = int((acc.get("search") or {}).get("months_back", 3))
                    is_default = bool(acc.get("is_default") or acc.get("default"))
                    settings_key = str(
                        acc.get("mailbox_key") or acc.get("address") or ""
                    ).strip()

                    chk = ElidedCheckBox(f"{display_name} ({masked_addr})")
                    chk.setChecked(is_default)
                    chk.setProperty("account_key", acc.get("mailbox_key") or acc.get("address"))
                    chk.setProperty("is_default", is_default)
                    row_layout.addWidget(chk, 1)

                    if is_default:
                        row_layout.addWidget(make_badge("默认扫描账号", variant="primary"))

                    # Provider is read-only metadata. Keep it visually quiet:
                    # the adjacent scan-range chip is the only blue, actionable
                    # chip in this row.
                    row_layout.addWidget(make_badge(provider.upper(), variant="muted"))
                    scan_range_button = make_button(
                        f"最近 {months} 个月",
                        variant="chip",
                        tooltip=f"修改扫描范围（当前：最近 {months} 个月）",
                    )
                    scan_range_button.setObjectName("btn_import_account_scan_range")
                    scan_range_button.setAccessibleName(f"修改扫描范围：最近 {months} 个月")
                    scan_range_button.clicked.connect(
                        lambda _checked=False, key=settings_key: self._open_mailbox_scan_range_editor(key)
                    )
                    row_layout.addWidget(scan_range_button)
                    row_layout.addStretch()
                    row_outer.addLayout(row_layout)

                    account_key = self._sync_account_key({
                        "mailbox_key": acc.get("mailbox_key") or acc.get("address"),
                        "address": acc.get("address"),
                    })
                    entry = sync_entries.get(account_key.casefold())
                    sync_text = entry["text"] if entry is not None else "尚未同步"
                    if entry is None:
                        outlook = is_outlook_like_account(
                            provider,
                            str(acc.get("address") or ""),
                            str((acc.get("imap") or {}).get("server") or "") if isinstance(acc.get("imap"), dict) else "",
                        )
                        if outlook:
                            sync_text = f"{display_name}：暂不支持 OAuth2（Outlook/Microsoft），未同步"
                    sync_label = QLabel(sync_text)
                    sync_label.setProperty("class", "SectionHint")
                    sync_label.setWordWrap(True)
                    row_outer.addWidget(sync_label)

                    self.mail_checklist_layout.addWidget(row_widget)
                    self.mail_account_checkboxes.append(chk)

            # A scroll area has no useful minimum height before rows exist.
            # Bound the viewport to its real content instead of letting the
            # surrounding Maximum-sized task card collapse it to 16 px.
            self.mail_checklist_layout.activate()
            content_height = self.mail_checklist_layout.sizeHint().height()
            self.import_mail_accounts_scroll.setFixedHeight(max(56, min(140, content_height)))

        if hasattr(self, "lbl_mail_scan_summary"):
            last_scan_summary = getattr(self, "_last_scan_summary", {}) if hasattr(self, "_last_scan_summary") else {}
            if isinstance(last_scan_summary, dict) and last_scan_summary:
                scanned = int(last_scan_summary.get("scanned") or last_scan_summary.get("scanned_headers") or 0)
                new_items = int(last_scan_summary.get("new", 0) or 0)
                restored = int(last_scan_summary.get("restored", 0) or 0)
                duplicates = int(last_scan_summary.get("duplicates", 0) or 0)
                failed_total = (
                    int(last_scan_summary.get("download_failed", 0) or 0)
                    + int(last_scan_summary.get("parse_failed", 0) or 0)
                    + int(last_scan_summary.get("link_failed", 0) or 0)
                )
                self.lbl_mail_scan_summary.setText(
                    f"扫描 {scanned} 封 · 新增 {new_items} 条 · 重复 {duplicates} 条 · 失败 {failed_total} 条"
                )
                if hasattr(self, "lbl_import_recent_status"):
                    if failed_total > 0:
                        self.lbl_import_recent_status.setText("当前有失败项，建议先查看失败明细，再决定是否补授权或重试")
                    else:
                        self.lbl_import_recent_status.setText("最近一次扫描没有明显阻塞，可以继续拉取或切到审核页处理新增记录")
            else:
                self.lbl_mail_scan_summary.setText("最近扫描结果：暂无记录。点击“开始扫描”开始拉取")
                if hasattr(self, "lbl_import_recent_status"):
                    self.lbl_import_recent_status.setText("当前没有失败项，也没有待补授权提醒")

        if hasattr(self, "btn_import_scan_selected"):
            cfg = getattr(self, "config", None) or load_config_safe()
            accounts = get_email_accounts(cfg)
            from ..credentials import has_auth_code

            default_acc = next((acc for acc in accounts if acc.get("is_default")), None)
            default_requires_auth = bool(default_acc and not has_auth_code(default_acc.get("address", "")))
            if hasattr(self, "btn_import_scan_selected"):
                self.btn_import_scan_selected.setText("补授权码" if default_requires_auth else "开始扫描")
                if default_requires_auth:
                    scan_tip = "先补充默认邮箱授权码"
                elif not accounts:
                    scan_tip = "先添加并启用邮箱账户"
                else:
                    scan_tip = "扫描选中的邮箱账号"
                self.btn_import_scan_selected.setToolTip(scan_tip)
                # With no enabled account the primary action cannot succeed;
                # keep it visible but disabled instead of offering a dead end.
                if str(self.btn_import_scan_selected.property("busy") or "").lower() != "true":
                    self.btn_import_scan_selected.setEnabled(bool(accounts))
            if hasattr(self, "import_mail_accounts_card") and default_acc:
                default_label = str(default_acc.get("name") or default_acc.get("address") or "邮箱扫描").strip()
                self.import_mail_accounts_card.set_title(default_label)
                self.import_mail_accounts_card.set_hint(
                    "默认账号需要授权码" if default_requires_auth else "默认账号已就绪，可直接开始扫描。"
                )

        if performance_trace is not None:
            performance_trace.mark("widget_rebuild")

        self._refresh_pending_issues_ui()

        if performance_trace is not None:
            performance_trace.finish("layout_schedule", surface="imports")

    def _show_duplicate_outcomes(self, _checked: bool = False) -> None:
        sender = self.sender()
        review_button = getattr(self, "btn_review_scope_duplicates", None)
        import_button = getattr(self, "btn_import_recent_duplicates", None)
        if sender is review_button:
            outcomes = tuple(getattr(self, "_review_scope_duplicate_outcomes", ()))
        elif sender is import_button:
            activities = list(getattr(self, "_import_activities", ()))
            outcomes = tuple(activities[0].duplicate_outcomes) if activities else ()
        elif (
            getattr(self, "center_stack", None) is not None
            and self.center_stack.currentWidget() is getattr(self, "review_page", None)
        ):
            outcomes = tuple(getattr(self, "_review_scope_duplicate_outcomes", ()))
        else:
            activities = list(getattr(self, "_import_activities", ()))
            outcomes = tuple(activities[0].duplicate_outcomes) if activities else ()
        if not outcomes:
            QMessageBox.information(self, "重复项", "本次运行没有重复项。")
            return

        kind_labels = {
            "exact_file": "文件内容完全相同",
            "invoice_identity": "发票业务身份一致",
            "receipt_version": "同一收据的不同版本",
            "evidence_duplicate": "证明材料已关联",
        }
        flag_labels = {
            "invoice_number_match": "发票号码一致",
            "total_amount_match": "价税合计一致",
            "seller_name_match": "销售方一致",
            "invoice_date_match": "开票日期一致",
        }
        sections = []
        for index, outcome in enumerate(outcomes, start=1):
            flags = dict(outcome.get("reason_flags") or {})
            duplicate_kind = str(outcome.get("duplicate_kind") or "")
            existing_invoice_id = int(outcome.get("existing_invoice_id") or 0)
            lines = [
                f"重复文件 {index}",
                str(outcome.get("source_name") or "未命名文件"),
            ]
            if existing_invoice_id > 0:
                lines.append(f"匹配已有记录：发票 #{existing_invoice_id}")
            elif duplicate_kind == "exact_file":
                lines.append("匹配结果：与此前已上传文件内容完全相同")
            lines.extend((
                f"重复类型：{kind_labels.get(duplicate_kind, '重复记录')}",
                "判定依据：",
            ))
            if duplicate_kind == "exact_file" and flags.get("file_hash_match"):
                lines.append(" 文件内容完全相同")
                lines.append("业务字段：未重新解析（文件内容已完全一致）")
            else:
                for key, label_text in flag_labels.items():
                    lines.append((" " if flags.get(key) else "△ ") + label_text)
                if flags.get("file_hash_match"):
                    lines.append(" 文件内容完全相同")
                else:
                    lines.append("△ 文件内容不同，但发票业务身份一致；可能为同一发票的不同下载版本")
            sections.append("\n".join(lines))
        detail_text = "\n\n".join(sections)
        DuplicateOutcomesDialog(self, detail_text, len(outcomes)).exec()

    def _show_local_import_failures(self, _checked: bool = False) -> None:
        latest = self._import_activities[0] if self._import_activities else None
        details = latest.local_failure_details if latest is not None and latest.source == "local" else ()
        if not details:
            return
        sections = []
        for index, detail in enumerate(details, start=1):
            # Preserve literal file names, including visible escapes for line breaks.
            source = detail["source"].replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
            sections.append(f"失败文件 {index}\n来源：{source}\n{detail['reason']}")
        dialog = LocalImportFailuresDialog(self, "\n\n".join(sections), len(details))
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    @staticmethod
    def _format_scan_result_for_people(summary: dict) -> str:
        """Turn internal scan counters into one product-facing summary line."""
        scanned = int(summary.get("scanned") or summary.get("scanned_headers") or 0)
        new_items = int(summary.get("new", 0) or 0)
        duplicates = int(summary.get("duplicates", 0) or 0)
        failed = sum(
            int(summary.get(key, 0) or 0)
            for key in ("download_failed", "parse_failed", "link_failed")
        )
        return f"最近扫描：扫描 {scanned} 封 · 新增 {new_items} 条 · 重复 {duplicates} 条 · 失败 {failed} 条"

    @staticmethod
    def _set_button_variant(button, variant: str) -> None:
        """Switch a standard button between the design-system variants."""
        button.setProperty("variant", variant)
        button.style().unpolish(button)
        button.style().polish(button)

    def _refresh_export_page(self) -> None:
        self._export_material_snapshot = {}
        self._export_duplicate_snapshot = None
        try:
            self._refresh_export_page_snapshot()
        finally:
            self._export_material_snapshot = None
            self._export_duplicate_snapshot = None

    def _refresh_export_page_snapshot(self) -> None:
        if not hasattr(self, "export_group_list") or not getattr(self.db, "is_open", False):
            return
        if self._defer_page_refresh("export"):
            self.export_dirty = True
            return
        self.export_dirty = False
        claims = []
        try:
            claims = self.db.list_claim_groups()
        except Exception as exc:
            _log.debug("Failed to refresh export page: %s", exc)
        from ..claim_export import export_preflight_blockers
        self._export_duplicate_snapshot = self.db.duplicate_review_snapshot()
        page_rows = {claim["id"]: self.db.get_claim_invoices(claim["id"]) for claim in claims}
        all_rows = [row for rows in page_rows.values() for row in rows]
        inspected = self._page_materials(all_rows, "export", defer=True)
        if inspected is None:
            self._set_export_preflight_pending()
            return
        materials = {int(row["id"]): value for row, value in zip(all_rows, inspected)}
        for claim_id, rows in page_rows.items():
            self._export_material_snapshot[claim_id] = (rows, materials)
        current_claim_id = self.export_group_list.currentItem().data(Qt.UserRole) if self.export_group_list.currentItem() else None
        self.export_group_list.blockSignals(True)
        self.export_group_list.clear()

        total_approved = 0
        total_pending = 0
        total_missing = 0
        for claim in claims:
            stats = self._claim_export_preflight_stats(claim.get("id"))
            approved_stats = self._claim_export_preflight_stats(
                claim.get("id"),
                include_to_review=False,
            )
            total_approved += int(stats.get(APPROVED, 0) or 0)
            total_pending += int(stats.get(TO_REVIEW, 0) or 0)
            total_missing += (
                int(stats.get("missing_attachment", 0) or 0)
                + int(stats.get("missing_amount", 0) or 0)
                + int(stats.get("invalid_amount", 0) or 0)
                + int(stats.get("missing_extra", 0) or 0)
                + int(stats.get("unavailable_extra", 0) or 0)
                + int(stats.get("business_blocker_count", len(stats.get("business_blockers", ()))))
            )
            invoices = page_rows[claim["id"]]
            count, total, _has_missing = amount_total(invoices)
            displayed_missing = (
                int(stats.get("missing_attachment", 0) or 0)
                + int(stats.get("missing_amount", 0) or 0)
                + int(stats.get("invalid_amount", 0) or 0)
                + int(stats.get("missing_extra", 0) or 0)
                + int(stats.get("unavailable_extra", 0) or 0)
                + int(stats.get("business_blocker_count", len(stats.get("business_blockers", ()))))
            )
            ready = int(approved_stats.get(APPROVED, 0) or 0) > 0 and not export_preflight_blockers(approved_stats)
            if int(stats.get("invalid_amount", 0) or 0):
                subtitle = f"{count} 张发票 · 金额待修复"
            else:
                subtitle = f"{count} 张发票 · {currency_total(financial_rows(invoices))}"
            meta = f"完整性缺口 {displayed_missing}"
            claim_status = str(claim.get("status") or "draft")
            badge = {
                "exported": "已导出 · 锁定",
                "reimbursed": "已报销",
            }.get(claim_status, "可导出" if ready else "待补齐")
            self.export_group_list.add_entity_row(
                title=str(claim.get("name") or "未命名报销组").strip(),
                subtitle=subtitle,
                status_badge=badge,
                meta=meta,
                user_data=claim.get("id"),
            )
        self.export_group_list.blockSignals(False)
        self.export_summary_strip.set_metric("groups", str(len(claims)))
        self.export_summary_strip.set_metric("approved", str(total_approved))
        self.export_summary_strip.set_metric("pending", str(total_pending))
        self.export_summary_strip.set_metric("missing", str(total_missing))

        if not claims:
            self.export_empty_state.setVisible(True)
            # Keep the three-column workflow skeleton: hiding the two
            # claim-dependent cards left two thirds of the page blank on
            # first run. They stay visible as compact placeholders that
            # explain what will appear here.
            self.export_invoices_card.setVisible(True)
            self.export_integrity_card.setVisible(True)
            self.export_invoices_card.set_hint("新建或选择报销组后，这里显示组内发票。")
            self.export_integrity_card.set_hint("选择报销组后，这里显示导出前的完整性检查。")
            self.export_summary_strip.set_metric("ready", "无报销组")
            if hasattr(self, "export_group_list"):
                self.export_group_list.setVisible(False)
            if hasattr(self, "export_invoice_list"):
                self.export_invoice_list.setVisible(False)
            # A worker's first step is creating a claim, not picking invoices:
            # hide claim-dependent actions and promote the only valid action.
            for attr in (
                "btn_export_choose_invoices",
                "btn_mark_claim_reimbursed",
            ):
                button = getattr(self, attr, None)
                if button is not None:
                    button.setVisible(False)
            self._set_button_variant(self.btn_export_create_group, "primary")
            # The export action stays visible (disabled) as part of the
            # workflow skeleton; demote it so the page keeps a single
            # visual primary action.
            self._set_button_variant(self.btn_run_export_page, "secondary")
            if hasattr(self, "export_empty_state"):
                self.export_empty_state.lbl_description.setText(
                    "先新建报销组，再从审核页把发票加入组内，即可检查并导出。"
                )
            if hasattr(self, "export_check_approved"):
                for row in (
                    self.export_check_approved,
                    self.export_check_pending,
                    self.export_check_missing_attach,
                    self.export_check_missing_amount,
                    self.export_check_invalid_amount,
                    self.export_check_missing_extra,
                    self.export_check_unavailable_extra,
                    self.export_check_dir,
                ):
                    row.set_value("—", None)
            if hasattr(self, "lbl_export_action_hint"):
                self.lbl_export_action_hint.setText("先在审核页关联报销组，完整性检查才会生效")
            if hasattr(self, "export_invoice_list"):
                self.export_invoice_list.clear()
                self.lbl_export_invoice_meta.setText("新建或选择报销组后，这里显示组内发票")
            self.btn_run_export_page.setEnabled(False)
            return
        if hasattr(self, "export_group_list"):
            self.export_group_list.setVisible(True)
        self.export_empty_state.setVisible(False)
        self.export_invoices_card.setVisible(True)
        self.export_integrity_card.setVisible(True)
        self.export_invoices_card.set_hint("双击记录可回到审核页核对原件，悬停查看完整内容。")
        self.export_integrity_card.set_hint("确认导出范围，处理检查项后即可生成报销包。")
        self._set_button_variant(self.btn_run_export_page, "primary")
        if hasattr(self, "export_invoice_list"):
            self.export_invoice_list.setVisible(True)
        for attr in (
            "btn_export_choose_invoices",
            "btn_mark_claim_reimbursed",
        ):
            button = getattr(self, attr, None)
            if button is not None:
                button.setVisible(True)
        self._set_button_variant(self.btn_export_create_group, "secondary")
        target_row = 0
        if current_claim_id is not None:
            for row in range(self.export_group_list.count()):
                if self.export_group_list.item(row).data(Qt.UserRole) == current_claim_id:
                    target_row = row
                    break
        self.export_group_list.blockSignals(True)
        self.export_group_list.setCurrentRow(target_row)
        self.export_group_list.blockSignals(False)
        self._sync_export_claim_selection()

    def _refresh_settings_page(self) -> None:
        performance_trace = self._performance_probe.begin("list_refresh", surface="settings")
        self._desktop_settings_cfg = deepcopy(load_config_safe())
        self.config = deepcopy(self._desktop_settings_cfg)
        db_file = Path(self.db_path)
        db_size = db_file.stat().st_size if db_file.exists() else 0
        backup_dir = db_file.parent / "backups"
        last_scan = "暂无记录"
        if getattr(self, "_last_scan_summary", None):
            last_scan = self._format_scan_result_for_people(self._last_scan_summary).replace("最近扫描：", "")
        if hasattr(self, "lbl_settings_runtime"):
            self.lbl_settings_runtime.setText(
                "数据库：本机应用数据库（点下方“打开数据目录”）\n"
                "日志目录：本机日志目录（点下方“打开日志目录”）\n"
                f"最近扫描：{last_scan}\n最近错误：{getattr(self.db, 'last_error', '') or '无'}"
            )
            # Keep full paths one hover away, matching the data page below;
            # screenshots/feedback of this page should not expose them.
            runtime_values = getattr(self.lbl_settings_runtime, "values", None)
            if isinstance(runtime_values, dict):
                if "数据库" in runtime_values:
                    runtime_values["数据库"].setToolTip(str(db_file))
                if "日志目录" in runtime_values:
                    runtime_values["日志目录"].setToolTip(str(RUNTIME_DIR / "logs"))
            else:
                self.lbl_settings_runtime.setToolTip(
                    f"数据库：{db_file}\n日志目录：{RUNTIME_DIR / 'logs'}"
                )
        if hasattr(self, "lbl_settings_privacy"):
            self.lbl_settings_privacy.setText("敏感信息仍由系统凭据管理器保存；配置文件与日志只保留脱敏内容")
        if hasattr(self, "lbl_settings_data"):
            self.lbl_settings_data.setText(
                f"数据库大小：{db_size / 1024 / 1024:.1f} MB\n"
                "数据目录：本机应用数据目录\n"
                "备份目录：本机备份目录\n"
                "导出目录：本机导出目录（点下方“打开导出目录”）"
            )
            # Full paths stay out of the visible text (screenshots/feedback
            # share this page) but remain one hover away.
            self.lbl_settings_data.setToolTip(
                f"数据目录：{db_file.parent}\n"
                f"备份目录：{backup_dir}\n"
                f"导出目录：{getattr(self, '_export_dir', '')}"
            )
        if hasattr(self, "lbl_settings_about"):
            self.lbl_settings_about.setText(self._about_text())
        self._refresh_settings_mailbox_page()
        self._refresh_settings_ai_page()
        self._refresh_common_settings_page()
        if performance_trace is not None:
            performance_trace.finish("layout_schedule", surface="settings")

    def _open_database(self, db_path: str | Path | None = None) -> InvoiceDB:
        """Open or reopen the invoice database and attach required runtime callbacks."""
        target_path = Path(db_path) if db_path is not None else Path(self.db_path)
        db = InvoiceDB(target_path)
        db.set_buyer_warning_checker(lambda inv: bool(self._buyer_warning(inv)))
        self.db = db
        # Relation IDs can be reused by a restored backup. Undo belongs to
        # this connection's assignment, never to a later restored database.
        self._claim_assignment_undo = None
        self._quick_claim_target_id = None
        if hasattr(self, "claim_assignment_feedback"):
            self.claim_assignment_feedback.hide()
        return db

    @staticmethod
    def _validate_database_reopen(path: Path) -> None:
        candidate = None
        try:
            candidate = InvoiceDB(path)
        finally:
            if candidate is not None:
                candidate.close()

    def _start_complete_backup(self, mode="create"):
        if not self._persist_invoice_note():
            return
        archive = None
        if mode == "restore":
            if self._data_operation_busy_reason():
                QMessageBox.warning(self, "暂时无法恢复", "请先完成当前数据操作。")
                return
            archive, _ = QFileDialog.getOpenFileName(self, "选择完整备份", str(Path(self.db_path).parent / "backups"), "完整备份 (*.zip)")
            if not archive:
                return
            if not self._confirm_restore_backup():
                return
        if not self._try_begin_data_operation("完整备份操作"):
            return
        from .workers import CompleteBackupWorker
        self._complete_backup_mode = mode
        self._complete_backup_result_path = None
        if mode == "restore":
            self.current_invoice = None
            self.db.close()
            self.center_stack.setEnabled(False)
        worker = CompleteBackupWorker(mode, self.db_path, RUNTIME_DIR, archive, self)
        self._complete_backup_worker = worker
        worker.result.connect(self._complete_backup_result)
        worker.error.connect(self._complete_backup_error)
        worker.finished.connect(self._complete_backup_finished)
        self.btn_create_complete_backup.setEnabled(False)
        self.btn_restore_complete_backup.setEnabled(False)
        self.statusBar().showMessage("正在后台校验并恢复完整备份…" if mode == "restore" else "正在后台打包数据库与全部关联材料…")
        try:
            worker.start()
        except Exception:
            self._complete_backup_error("备份任务未能启动，原数据保留。")
            self._complete_backup_finished()

    def _confirm_restore_backup(self) -> bool:
        """Destructive restore confirmation with verb buttons, default cancel."""
        box = QMessageBox(self)
        box.setWindowTitle("恢复完整备份")
        box.setIcon(QMessageBox.Warning)
        box.setText(
            "恢复会覆盖当前数据库中的发票记录、审核状态、报销组和材料关联。\n"
            "当前数据库会先自动保留安全副本，现有原件不会被覆盖；邮箱和 AI 凭据不会恢复。"
        )
        restore_button = box.addButton("恢复备份", QMessageBox.DestructiveRole)
        cancel_button = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is restore_button

    def _complete_backup_result(self, path):
        if not self._worker_callback_allowed():
            return
        # Restoring into a database that does not exist yet has no old file to
        # retain, so the service reports no safety-backup path instead of one.
        self._complete_backup_result_path = Path(path) if path else None

    def _complete_backup_error(self, message):
        if not self._worker_callback_allowed():
            return
        summary, separator, details = message.partition("\n")
        if separator:
            dialog = QMessageBox(QMessageBox.Warning, "备份操作未完成", summary, QMessageBox.Ok, self)
            dialog.setDetailedText(details)
            dialog.exec()
        else:
            QMessageBox.warning(self, "备份操作未完成", message)

    def _complete_backup_finished(self):
        if not self._worker_callback_allowed():
            return
        mode = self._complete_backup_mode
        result = self._complete_backup_result_path
        if mode == "restore":
            try:
                self._open_database()
                self._load_invoices()
                self._load_claims()
                self._refresh_overview_page()
            except Exception:
                result = None
                QMessageBox.critical(self, "数据未能重新打开", "请重启后核对数据；恢复前的安全副本和原件仍保留。")
            else:
                self.center_stack.setEnabled(True)
        self._end_data_operation("完整备份操作")
        self.btn_create_complete_backup.setEnabled(True)
        self.btn_restore_complete_backup.setEnabled(True)
        self._refresh_settings_page()
        if result is not None:
            text = f"完整备份已创建：{result.name}" if mode == "create" else "完整备份已恢复，原件和证明材料关联已校验。"
            self.statusBar().showMessage(text, 8000)
            QMessageBox.information(self, "备份完成" if mode == "create" else "恢复完成", text)

    def _create_database_backup_from_settings(self) -> None:
        if not self._try_begin_data_operation("数据库备份"):
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        backup = None
        try:
            backup = create_verified_database_backup(
                self.db_path,
                backup_dir=Path(self.db_path).parent / "backups",
                reason="manual",
            )
        except Exception as exc:
            _log.warning("database backup failed: %s", type(exc).__name__)
            QMessageBox.critical(
                self,
                "备份失败",
                "未能创建并验证数据库备份，请检查磁盘空间和目录权限后重试。",
            )
        finally:
            QApplication.restoreOverrideCursor()
            self._end_data_operation("数据库备份")
        if backup is None:
            return
        self._refresh_settings_page()
        self.statusBar().showMessage(f"数据库备份已创建：{backup.name}", 6000)
        QMessageBox.information(
            self,
            "备份完成",
            (
                f"数据库备份已创建并通过完整性检查。\n\n文件：{backup.name}\n\n"
                "注意：该备份不包含发票原件和证明材料。若要完整迁移或灾难恢复，"
                "还需要同时备份“数据目录”中的附件文件。"
            ),
        )

    def _restore_database_backup_from_settings(self) -> None:
        busy = self._data_operation_busy_reason()
        if busy:
            QMessageBox.warning(self, "暂时无法恢复", f"{busy}正在运行，请完成或取消后再试。")
            return

        backup_dir = Path(self.db_path).parent / "backups"
        selected, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "选择数据库备份",
            str(backup_dir),
            "SQLite 数据库 (*.db);;所有文件 (*)",
        )
        if not selected:
            return
        selected_path = Path(selected)
        try:
            validate_sqlite_database(selected_path)
        except ValueError as exc:
            QMessageBox.critical(self, "备份不可用", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "确认恢复数据库",
            "恢复后，当前发票、审核状态、材料关联和报销组将替换为所选备份中的内容。\n"
            "数据库备份不包含发票原件和证明材料；完整恢复还需要对应的数据目录附件。\n"
            "系统会先为当前数据库创建安全备份。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if not self._try_begin_data_operation("数据库恢复"):
            return

        self.current_invoice = None
        QApplication.setOverrideCursor(Qt.WaitCursor)
        safety_backup = None
        restored_db = False
        try:
            self.db.close()
            safety_backup = restore_verified_database_backup(
                selected_path,
                self.db_path,
                backup_dir=backup_dir,
                reopen_validator=self._validate_database_reopen,
            )
            self._open_database()
            restored_db = True
        except Exception as exc:
            _log.warning("database restore failed: %s", type(exc).__name__)
            # If the final application reopen itself fails after the helper has
            # committed, use the retained safety copy as a second transaction.
            if safety_backup is not None:
                try:
                    self.db = None
                    restore_verified_database_backup(
                        safety_backup,
                        self.db_path,
                        backup_dir=backup_dir,
                        reopen_validator=self._validate_database_reopen,
                    )
                except Exception:
                    _log.warning("database restore rollback retry failed", exc_info=True)
            try:
                self._open_database()
                restored_db = True
            except Exception:
                _log.error("database could not be reopened after restore failure", exc_info=True)
            QMessageBox.critical(
                self,
                "恢复失败",
                "数据库未能恢复，应用已尝试保留并重新打开原数据。请重启应用后再核对数据。",
            )
        finally:
            QApplication.restoreOverrideCursor()
            self._end_data_operation("数据库恢复")
        if not restored_db or safety_backup is None:
            return
        self._load_invoices()
        self._load_claims()
        self._refresh_overview_page()
        self._refresh_imports_page()
        self._refresh_settings_page()
        self.statusBar().showMessage("数据库恢复完成", 6000)
        QMessageBox.information(
            self,
            "恢复完成",
            "数据库已恢复并重新加载。建议重启应用后再次核对关键数据。\n\n"
            f"恢复前安全备份：{safety_backup.name}",
        )

    def _settings_tab_index(self, tab_key: str) -> int:
        order = {
            "mailboxes": 0,
            "ai": 1,
            "runtime": 2,
            "privacy": 3,
            "data": 4,
            "about": 5,
        }
        return order.get(tab_key, 0)

    def _infer_mail_provider(self, email: str, server: str = "") -> str:
        email = str(email or "").strip().lower()
        server = str(server or "").strip().lower()
        if server.startswith("imap.qq.com") or email.endswith("@qq.com"):
            return "qq"
        if server.startswith("imap.163.com") or email.endswith("@163.com"):
            return "netease_163"
        if server.startswith("imap.126.com") or email.endswith("@126.com"):
            return "netease_126"
        if server.startswith("imap.gmail.com") or email.endswith("@gmail.com"):
            return "gmail"
        if "outlook" in server or email.endswith("@outlook.com") or email.endswith("@hotmail.com") or email.endswith("@live.com"):
            return "outlook"
        return "custom"


    def _open_add_mailbox_dialog(self, preset_id: str | None = None):
        dialog = SingleTaskMailboxDialog(self, preset_id=preset_id)
        if dialog.exec() == QDialog.Accepted:
            acc, auth_code = dialog.get_result_account()
            self._save_mailbox_account_entry(acc, auth_code)

    def _open_edit_mailbox_dialog(self):
        accounts = self._mailbox_accounts_for_settings()
        row = self.settings_mailbox_list.currentRow() if hasattr(self, "settings_mailbox_list") else -1
        if row < 0 or row >= len(accounts):
            return
        self._edit_mailbox_account(accounts[row])

    def _edit_mailbox_account(self, account: dict, *, focus_scan_range: bool = False):
        dialog = SingleTaskMailboxDialog(self, account=account)
        if focus_scan_range:
            dialog.combo_months.setFocus()
        if dialog.exec() == QDialog.Accepted:
            acc, auth_code = dialog.get_result_account()
            self._save_mailbox_account_entry(acc, auth_code)

    def _open_mailbox_scan_range_editor(self, account_key: str) -> None:
        """Open the owning account's editor directly from its scan-range chip."""
        wanted = str(account_key or "").strip().casefold()
        account = next(
            (
                candidate for candidate in self._mailbox_accounts_for_settings()
                if str(
                    candidate.get("mailbox_key") or candidate.get("address") or ""
                ).strip().casefold() == wanted
            ),
            None,
        )
        if account is None:
            self.statusBar().showMessage("该邮箱账户已变更，请刷新后重试。", 5000)
            self._refresh_imports_page()
            return
        self._edit_mailbox_account(account, focus_scan_range=True)

    def _add_mailbox_credential_dialog(self):
        accounts = self._mailbox_accounts_for_settings()
        row = self.settings_mailbox_list.currentRow() if hasattr(self, "settings_mailbox_list") else -1
        if row < 0 or row >= len(accounts):
            return
        account = accounts[row]
        email = account.get("address", "")
        if not email:
            return
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        code, ok = QInputDialog.getText(self, "补充授权码", f"请输入 [{email}] 的授权码 / 应用密码：", QLineEdit.Password)
        if ok and code.strip():
            from ..credentials import set_auth_code
            set_auth_code(email, code.strip())
            forget_connection_result(self, account)
            QMessageBox.information(self, "凭据保存", f"[{email}] 的授权码已成功存入系统安全凭据库。")
            self._refresh_settings_page()

    def _save_mailbox_account_entry(self, account: dict, auth_code: str = "") -> None:
        cfg = deepcopy(getattr(self, "_desktop_settings_cfg", load_config_safe()))
        from ..config import get_all_email_accounts, _normalize_default_email_account, _apply_primary_email_account, save_config

        accounts = [dict(a) for a in get_all_email_accounts(cfg)]
        key = account.get("mailbox_key") or account.get("address", "").lower()
        replaced = False

        for idx, existing in enumerate(accounts):
            existing_key = str(existing.get("mailbox_key") or existing.get("address") or "").strip().lower()
            if existing_key == key.lower():
                accounts[idx] = account
                replaced = True
                break

        if not replaced:
            accounts.append(account)

        pref_key = key if account.get("is_default") else None
        accounts = _normalize_default_email_account(accounts, preferred_key=pref_key)
        _apply_primary_email_account(cfg, accounts)

        save_config(cfg)
        self._desktop_settings_cfg = deepcopy(cfg)
        self.config = deepcopy(cfg)
        self._settings_mailbox_current_key = key
        forget_connection_result(self, account)

        if auth_code:
            from ..credentials import set_auth_code
            set_auth_code(account.get("address", ""), auth_code)

        self._refresh_settings_page()
        self._refresh_imports_page()
        QMessageBox.information(self, "保存成功", f"邮箱账户 [{account.get('address')}] 设置已保存。")

    def _mailbox_accounts_for_settings(self) -> list[dict]:
        from ..config import get_all_email_accounts
        cfg = getattr(self, "_desktop_settings_cfg", None)
        if not isinstance(cfg, dict):
            cfg = deepcopy(load_config_safe())
            self._desktop_settings_cfg = cfg
        return [dict(account) for account in get_all_email_accounts(cfg)]

    def _ai_profiles_for_settings(self) -> list[dict]:
        from ..ai_profiles import get_ai_profiles

        cfg = getattr(self, "_desktop_settings_cfg", None)
        if not isinstance(cfg, dict):
            cfg = deepcopy(load_config_safe())
            self._desktop_settings_cfg = cfg
        return [dict(profile) for profile in get_ai_profiles(cfg)]

    def _refresh_settings_mailbox_page(self) -> None:
        if not hasattr(self, "settings_mailbox_list"):
            return

        accounts = self._mailbox_accounts_for_settings()

        # Update Stat Cards Overview
        total_cnt = len(accounts)
        enabled_cnt = sum(1 for a in accounts if a.get("enabled", True))
        from ..credentials import has_auth_code
        missing_cnt = sum(1 for a in accounts if a.get("enabled", True) and not has_auth_code(a.get("address", "")))

        if hasattr(self, "stat_box_overview"):
            self.stat_box_overview.set_metric("total", str(total_cnt))
            self.stat_box_overview.set_metric("enabled", str(enabled_cnt))
            self.stat_box_overview.set_metric("missing", str(missing_cnt))

        current_key = getattr(self, "_settings_mailbox_current_key", "")
        self.settings_mailbox_list.blockSignals(True)
        for index in range(self.settings_mailbox_list.count()):
            widget = self.settings_mailbox_list.itemWidget(self.settings_mailbox_list.item(index))
            if widget is not None:
                widget.hide()
        self.settings_mailbox_list.clear()
        for account in accounts:
            label = str(account.get("name") or account.get("address") or "未命名邮箱").strip()
            addr = str(account.get("address") or "").strip()
            has_credential = bool(account.get("enabled", True) and has_auth_code(addr))
            state, _, _ = connection_feedback(self, account, has_credential)
            item = self.settings_mailbox_list.add_entity_row(
                title=label,
                subtitle=mask_email(addr),
                status_badge=state,
                meta="默认" if account.get("is_default") else "",
                user_data=str(account.get("mailbox_key") or addr).strip(),
            )
        self.settings_mailbox_list.blockSignals(False)

        if hasattr(self, "lbl_settings_mailbox_empty"):
            self.lbl_settings_mailbox_empty.setVisible(False)
        has_accounts = self.settings_mailbox_list.count() > 0
        if hasattr(self, "mailbox_detail_surface"):
            self.mailbox_detail_surface.setVisible(has_accounts)
        if hasattr(self, "settings_mailbox_empty_state"):
            self.settings_mailbox_empty_state.setVisible(not has_accounts)

        if not has_accounts:
            self._settings_mailbox_current_key = ""
            self._clear_settings_mailbox_form()
            return

        target_row = 0
        if current_key:
            for row in range(self.settings_mailbox_list.count()):
                if self.settings_mailbox_list.item(row).data(Qt.UserRole) == current_key:
                    target_row = row
                    break
        self.settings_mailbox_list.blockSignals(True)
        self.settings_mailbox_list.setCurrentRow(target_row)
        self.settings_mailbox_list.blockSignals(False)
        self._load_settings_mailbox_form(target_row)

        summary = getattr(self, "_last_scan_summary", {}) if hasattr(self, "_last_scan_summary") else {}
        if isinstance(summary, dict) and summary:
            self.lbl_settings_mailbox_scan_result.setText(self._format_scan_result_for_people(summary))
        else:
            self.lbl_settings_mailbox_scan_result.setText("最近扫描结果：暂无记录")

    def _on_settings_mailbox_selection_changed(self) -> None:
        if not hasattr(self, "settings_mailbox_list") or self.settings_mailbox_list.currentRow() < 0:
            return
        self._load_settings_mailbox_form(self.settings_mailbox_list.currentRow())

    def _sync_settings_mailbox_visibility(self, accounts: list[dict], row: int) -> None:
        """Keep the mailbox detail, empty state and list aligned with *row*."""
        has_selection = 0 <= int(row) < len(accounts)
        surface = getattr(self, "mailbox_detail_surface", None)
        empty_state = getattr(self, "settings_mailbox_empty_state", None)
        account_list = getattr(self, "settings_mailbox_list", None)
        if surface is not None:
            surface.setVisible(has_selection)
        if empty_state is not None:
            empty_state.setVisible(not has_selection)
        if account_list is not None:
            account_list.setVisible(bool(accounts))

    def _load_settings_mailbox_form(self, row: int) -> None:
        accounts = self._mailbox_accounts_for_settings()
        self._sync_settings_mailbox_visibility(accounts, row)
        if row < 0 or row >= len(accounts):
            self._clear_settings_mailbox_form()
            return
        account = accounts[row]
        self._settings_mailbox_current_key = str(account.get("mailbox_key") or account.get("address") or "").strip()
        addr = str(account.get("address") or "").strip()
        name = str(account.get("name") or addr or "").strip()

        imap_cfg = account.get("imap", {}) if isinstance(account.get("imap"), dict) else {}
        server = str(imap_cfg.get("server") or "").strip()
        try:
            port = int(imap_cfg.get("port") or 993)
        except (TypeError, ValueError):
            port = 993
        ssl = "SSL" if imap_cfg.get("ssl", True) else "非加密"

        search_cfg = account.get("search", {}) if isinstance(account.get("search"), dict) else {}
        months = search_cfg.get("months_back") or 3

        from ..credentials import has_auth_code
        cred_ok = bool(account.get("enabled", True) and has_auth_code(addr))
        connection_state, _, connection_message = connection_feedback(self, account, cred_ok)
        visible_connection_message = connection_message
        if len(visible_connection_message) > 240:
            visible_connection_message = visible_connection_message[:237].rstrip() + "…（悬停查看）"
        self.lbl_settings_mailbox_test_status.setText(visible_connection_message)
        self.lbl_settings_mailbox_test_status.setToolTip(connection_message)

        if hasattr(self, "lbl_detail_name"):
            self.lbl_detail_name.setText(name)
            self.lbl_detail_email.setText(addr)
            self.lbl_detail_name.setToolTip(name)
            self.lbl_detail_email.setToolTip(addr)
            self.lbl_detail_server.setText(server or "—")
            self.lbl_detail_port_security.setText(f"{port} · {ssl}")
            self.lbl_detail_is_default.setText("是 (默认扫描账号)" if account.get("is_default") else "否")
            self.lbl_detail_credential_status.setText("已安全保存" if cred_ok else "需要授权")
            self.lbl_detail_credential_status.setStyleSheet("color: #059669; font-weight: 600;" if cred_ok else "color: #DC2626; font-weight: 600;")
            self.lbl_detail_scan_folder.setText(str(search_cfg.get("folder") or "INBOX"))
            self.lbl_detail_scan_range.setText(f"最近 {months} 个月")
            self.lbl_detail_attachment_types.setText("PDF / OFD / XML / 图片 / ZIP")
            self.lbl_detail_header_name.setText(name)
            self.lbl_detail_header_email.setText(mask_email(addr))
            self.lbl_detail_header_name.setToolTip(name)
            self.lbl_detail_header_email.setToolTip(addr)
            self.lbl_detail_header_status.setText(connection_state)

        enabled = bool(account.get("enabled", True))
        self.btn_settings_mailbox_add_credential.setVisible(enabled and not cred_ok)
        self.btn_settings_mailbox_test.setVisible(enabled and cred_ok)
        self.btn_settings_mailbox_scan.setVisible(enabled and cred_ok)
        self.btn_settings_mailbox_edit_config.setVisible(True)
        self.btn_settings_mailbox_toggle.setVisible(not enabled)
        self.settings_mailbox_more.setVisible(True)
        self.settings_mailbox_more_update_credential.setVisible(enabled)
        self.settings_mailbox_more_toggle.setVisible(enabled or not enabled)
        self.settings_mailbox_more_delete.setVisible(True)

        for attr in (
            "btn_settings_mailbox_edit_config",
            "btn_settings_mailbox_add_credential",
            "btn_settings_mailbox_test",
            "btn_settings_mailbox_scan",
            "btn_settings_mailbox_toggle",
            "btn_settings_mailbox_delete",
        ):
            if hasattr(self, attr):
                getattr(self, attr).setEnabled(True)

        if hasattr(self, "btn_settings_mailbox_toggle"):
            self.btn_settings_mailbox_toggle.setText("停用" if account.get("enabled", True) else "启用")
            self.btn_settings_mailbox_delete.setEnabled(True)
            self.settings_mailbox_more_toggle.setText(self.btn_settings_mailbox_toggle.text())

        # There is one contextual primary action: repair credentials first,
        # otherwise scan the selected account.
        for button in (self.btn_settings_mailbox_add_credential, self.btn_settings_mailbox_scan):
            button.setProperty("variant", "secondary")
            button.style().unpolish(button)
            button.style().polish(button)
        primary = self.btn_settings_mailbox_toggle if not enabled else (self.btn_settings_mailbox_add_credential if not cred_ok else self.btn_settings_mailbox_scan)
        primary.setProperty("variant", "primary")
        primary.style().unpolish(primary)
        primary.style().polish(primary)

    def _clear_settings_mailbox_form(self) -> None:
        self._settings_mailbox_current_key = ""
        if hasattr(self, "lbl_detail_name"):
            self.lbl_detail_name.setText("未选择邮箱账号")
            self.lbl_detail_email.setText("—")
            self.lbl_detail_server.setText("—")
            self.lbl_detail_is_default.setText("—")
            self.lbl_detail_credential_status.setText("未配置")
            self.lbl_detail_credential_status.setStyleSheet("color: #64748B; font-weight: 600;")
            self.lbl_detail_scan_rule.setText("—")
            self.lbl_detail_port_security.setText("—")
            self.lbl_detail_scan_folder.setText("—")
            self.lbl_detail_scan_range.setText("—")
            self.lbl_detail_attachment_types.setText("—")
            self.lbl_detail_header_name.setText("未选择邮箱账号")
            self.lbl_detail_header_email.setText("—")
            self.lbl_detail_header_status.setText("未配置")
        if hasattr(self, "mailbox_detail_surface"):
            self.mailbox_detail_surface.setVisible(False)
        if hasattr(self, "settings_mailbox_empty_state"):
            self.settings_mailbox_empty_state.setVisible(True)
        if hasattr(self, "btn_settings_mailbox_toggle"):
            self.btn_settings_mailbox_toggle.setText("停用")
        for attr in (
            "btn_settings_mailbox_edit_config",
            "btn_settings_mailbox_add_credential",
            "btn_settings_mailbox_test",
            "btn_settings_mailbox_scan",
            "btn_settings_mailbox_toggle",
            "btn_settings_mailbox_delete",
        ):
            if hasattr(self, attr):
                getattr(self, attr).setEnabled(False)
        for button in (self.btn_settings_mailbox_add_credential, self.btn_settings_mailbox_test, self.btn_settings_mailbox_scan, self.btn_settings_mailbox_edit_config, self.btn_settings_mailbox_toggle):
            button.setVisible(False)
        self.settings_mailbox_more.setVisible(False)

    def _add_settings_mailbox(self) -> None:
        self._open_add_mailbox_dialog()

    def _toggle_settings_mailbox_enabled(self) -> None:
        accounts = self._mailbox_accounts_for_settings()
        current_key = getattr(self, "_settings_mailbox_current_key", "")
        if not current_key:
            return
        for account in accounts:
            account_key = str(account.get("mailbox_key") or account.get("address") or "").strip()
            if account_key == current_key:
                if account.get("enabled", True) and sum(1 for acc in accounts if acc.get("enabled", True)) <= 1:
                    QMessageBox.warning(self, "操作被拒绝", "至少需要保留一个启用的邮箱账号。")
                    return
                updated = dict(account)
                updated["enabled"] = not bool(account.get("enabled", True))
                self._save_mailbox_account_entry(updated)
                return

    def _delete_settings_mailbox(self) -> None:
        current_key = getattr(self, "_settings_mailbox_current_key", "")
        if not current_key:
            return
        reply = QMessageBox.question(
            self,
            "确认删除",
            "删除邮箱配置不会删除已导入的发票和附件，是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        cfg = deepcopy(getattr(self, "_desktop_settings_cfg", load_config_safe()))
        accounts = [acc for acc in self._mailbox_accounts_for_settings() if str(acc.get("mailbox_key") or acc.get("address") or "").strip() != current_key]
        cfg["email_accounts"] = accounts
        if accounts:
            first_enabled = next((acc for acc in accounts if acc.get("enabled", True)), accounts[0])
            cfg["email"] = {
                "provider": first_enabled.get("provider", "qq"),
                "address": first_enabled.get("address", ""),
                "username": first_enabled.get("username", first_enabled.get("address", "")),
            }
            cfg["imap"] = dict(first_enabled.get("imap", {}))
            cfg["search"] = dict(first_enabled.get("search", {}))
        else:
            cfg["email"] = {"provider": "qq", "address": "", "username": ""}
            cfg["imap"] = {"server": "", "port": 993, "ssl": True}
            cfg["search"] = {"folder": "INBOX", "months_back": 3}
        save_config(cfg)
        self._desktop_settings_cfg = deepcopy(cfg)
        self.config = deepcopy(cfg)
        self._settings_mailbox_current_key = ""
        self._refresh_settings_page()
        self._refresh_imports_page()

    def _test_settings_mailbox_connection(self) -> None:
        accounts = self._mailbox_accounts_for_settings()
        current_key = getattr(self, "_settings_mailbox_current_key", "")
        account = next(
            (item for item in accounts if str(item.get("mailbox_key") or item.get("address") or "").strip() == current_key),
            None,
        )
        if not account:
            return
        test_mailbox_connection(self, account)

    def _settings_mailbox_connection_succeeded(self, request_id: int) -> None:
        context = getattr(self, "_settings_mailbox_test_contexts", {}).get(request_id)
        if context is None or not self._worker_callback_allowed():
            return
        identity, _address = context
        self._mailbox_connection_results[identity] = (
            True,
            "测试连接成功：本次已完成 IMAP 登录验证。",
        )
        self._refresh_settings_mailbox_page()

    def _settings_mailbox_connection_failed(self, error_text: str) -> None:
        worker = self.sender()
        request_id = getattr(worker, "_settings_request_id", -1)
        context = getattr(self, "_settings_mailbox_test_contexts", {}).get(request_id)
        if context is None or not self._worker_callback_allowed():
            return
        identity, _address = context
        safe_error = sanitize_log_message(str(error_text or "测试连接失败"))
        self._mailbox_connection_results[identity] = (False, f"测试连接失败：{safe_error}")
        self._refresh_settings_mailbox_page()

    def _settings_mailbox_connection_cancelled(self) -> None:
        worker = self.sender()
        request_id = getattr(worker, "_settings_request_id", -1)
        context = getattr(self, "_settings_mailbox_test_contexts", {}).get(request_id)
        if context is None or not self._worker_callback_allowed():
            return
        identity, _address = context
        self._mailbox_connection_results[identity] = (None, "连接测试已取消。")
        self._refresh_settings_mailbox_page()

    def _settings_mailbox_connection_thread_done(self) -> None:
        worker = self.sender()
        request_id = getattr(worker, "_settings_request_id", -1)
        workers = getattr(self, "_settings_mailbox_test_workers", {})
        workers.pop(request_id, None)
        context = getattr(self, "_settings_mailbox_test_contexts", {}).pop(request_id, None)
        if context is not None and self._worker_callback_allowed():
            identity, _address = context
            if identity not in self._mailbox_connection_results:
                self._mailbox_connection_results[identity] = (None, "连接测试已结束，请重新测试。")
                self._refresh_settings_mailbox_page()
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def _scan_settings_mailbox_now(self) -> None:
        current_key = getattr(self, "_settings_mailbox_current_key", "")
        if current_key:
            self._scan_email_clicked(selected_keys=[current_key], trigger_btn=self.btn_settings_mailbox_scan)

    def _refresh_settings_ai_page(self) -> None:
        if not hasattr(self, "settings_ai_profile_list"):
            return
        from ..credentials import get_ai_api_key_source
        from ..ai_classifier import is_provider_session_paused

        profiles = self._ai_profiles_for_settings()
        current_profile_id = getattr(self, "_settings_ai_current_profile_id", "")
        self.settings_ai_profile_list.blockSignals(True)
        self.settings_ai_profile_list.clear()
        for profile in profiles:
            provider = str(profile.get("provider") or "—").strip()
            model = str(profile.get("model") or "—").strip()
            key_source = get_ai_api_key_source(provider, profile.get("profile_id", ""))
            self.settings_ai_profile_list.add_entity_row(
                title=str(profile.get("name") or f"{provider} · {model}").strip(),
                subtitle=f"{provider} · {model}",
                status_badge=ai_status(bool(profile.get("enabled")), key_source, is_provider_session_paused(provider))[0],
                meta=ai_key_source_text(key_source),
                user_data=profile.get("profile_id", ""),
            )
        self.settings_ai_profile_list.blockSignals(False)

        # Dynamic visibility: show the list only when there are multiple profiles
        # so the user can switch between them.  Single-profile and no-profile
        # views stay clean without the list widget.
        multi_profile = self.settings_ai_profile_list.count() > 1
        self.settings_ai_profile_list.setVisible(multi_profile)

        if hasattr(self, "settings_ai_empty_state"):
            self.settings_ai_empty_state.setVisible(self.settings_ai_profile_list.count() == 0)
        if self.settings_ai_profile_list.count() == 0:
            self._settings_ai_state = {}
            self.settings_ai_detail_panel.setVisible(False)
            self.btn_settings_ai_edit.setVisible(True)
            self.btn_settings_ai_edit.setProperty("variant", "primary")
            self.btn_settings_ai_configure_key.setVisible(False)
            # No profile to validate yet: hide the action instead of showing
            # a disabled button that reads as part of the empty-state card.
            # It reappears (enabled) as soon as a profile exists below.
            self.btn_settings_ai_test.setVisible(False)
            self.btn_settings_ai_test.setEnabled(False)
            self.btn_settings_ai_test.setToolTip("请先配置 AI 服务和模型，再校验本地配置。")
            self.settings_ai_more.setVisible(False)
            self._settings_ai_current_profile_id = ""
            self.lbl_settings_ai_provider.setText("—")
            self.lbl_settings_ai_model.setText("—")
            self.lbl_settings_ai_enabled.setText("未启用")
            self.lbl_settings_ai_session_state.setText("无可用会话")
            self.lbl_settings_ai_key_status.setText("API Key 状态：未配置")
            self.lbl_settings_ai_validation_status.setText("尚未校验本地配置")
            self.lbl_settings_ai_failure_status.setText("失败状态：暂无 AI 配置")
            return

        self.settings_ai_detail_panel.setVisible(True)
        self.btn_settings_ai_edit.setVisible(True)
        self.btn_settings_ai_edit.setProperty("variant", "secondary")
        self.btn_settings_ai_configure_key.setVisible(True)
        self.btn_settings_ai_test.setVisible(True)
        self.btn_settings_ai_test.setEnabled(True)
        self.btn_settings_ai_test.setToolTip(
            "仅校验本地 AI 服务、模型和 API Key 配置；远端连接将在首次使用时确认。"
        )
        self.btn_settings_ai_test.setProperty("variant", "primary")
        self.settings_ai_more.setVisible(True)

        target_row = 0
        if current_profile_id:
            for row in range(self.settings_ai_profile_list.count()):
                if self.settings_ai_profile_list.item(row).data(Qt.UserRole) == current_profile_id:
                    target_row = row
                    break
        self.settings_ai_profile_list.blockSignals(True)
        self.settings_ai_profile_list.setCurrentRow(target_row)
        self.settings_ai_profile_list.blockSignals(False)
        self._on_settings_ai_profile_selection_changed()

    def _on_settings_ai_profile_selection_changed(self) -> None:
        if not hasattr(self, "settings_ai_profile_list") or self.settings_ai_profile_list.currentRow() < 0:
            return
        profiles = self._ai_profiles_for_settings()
        row = self.settings_ai_profile_list.currentRow()
        if row < 0 or row >= len(profiles):
            return
        profile = profiles[row]
        self._settings_ai_current_profile_id = profile.get("profile_id", "")
        from ..credentials import get_ai_api_key_source
        from ..ai_classifier import is_provider_session_paused, provider_session_pause_reason

        provider = str(profile.get("provider") or "—")
        model = str(profile.get("model") or "—")
        key_source = get_ai_api_key_source(profile.get("provider", ""), profile.get("profile_id", ""))
        self.lbl_settings_ai_key_status.setText(ai_key_source_text(key_source))
        self.lbl_settings_ai_validation_status.setText("尚未校验本地配置" if key_source == "missing" else "已保存配置，尚未校验")
        paused = is_provider_session_paused(profile.get("provider", ""))
        pause_reason = provider_session_pause_reason(provider)
        self._settings_ai_state = {
            "enabled": bool(profile.get("enabled", False)),
            "key_source": key_source,
            "paused": paused,
            "pause_reason": pause_reason,
        }
        self.lbl_settings_ai_provider.setText(provider)
        self.lbl_settings_ai_model.setText(model)
        self.lbl_settings_ai_enabled.setText("已启用" if profile.get("enabled", False) else "未启用")
        self.lbl_settings_ai_session_state.setText("已暂停" if paused else "未暂停")
        self.lbl_settings_ai_failure_status.setText(
            "认证失败（401 / 403），本会话已暂停；请更新 Key 后恢复。" if paused and pause_reason == "auth"
            else "当前会话已手动暂停。" if paused else ""
        )
        render_ai_state(self)

    def _current_settings_ai_profile(self) -> dict | None:
        profile_id = getattr(self, "_settings_ai_current_profile_id", "")
        for profile in self._ai_profiles_for_settings():
            if profile.get("profile_id", "") == profile_id:
                return dict(profile)
        return None

    def _open_edit_ai_profile_dialog(self) -> None:
        profile = self._current_settings_ai_profile()
        if profile is None:
            profile = {
                "profile_id": "desktop-deepseek",
                "name": "deepseek · deepseek-chat",
                "provider": "deepseek",
                "model": "deepseek-chat",
                "enabled": False,
            }
        dialog = SingleTaskAiProfileDialog(self, profile=profile)
        if dialog.exec() != QDialog.Accepted:
            return
        edited = dialog.get_result_profile()
        if not edited:
            return
        from ..ai_profiles import apply_active_ai_profile, get_ai_profiles

        cfg = deepcopy(getattr(self, "_desktop_settings_cfg", load_config_safe()))
        profiles = [dict(item) for item in get_ai_profiles(cfg)]
        profile_id = str(edited.get("profile_id") or "").strip()
        replaced = False
        for idx, existing in enumerate(profiles):
            if existing.get("profile_id") == profile_id:
                profiles[idx] = edited
                replaced = True
                break
        if not replaced:
            profiles.append(edited)
        if edited.get("enabled"):
            from ..credentials import has_ai_api_key

            provider = str(edited.get("provider") or "").strip()
            profile_key = str(edited.get("profile_id") or "").strip()
            if not has_ai_api_key(provider, profile_id=profile_key):
                edited["enabled"] = False
                QMessageBox.information(
                    self,
                    "AI 保持未启用",
                    "未检测到该 AI 服务的 API Key（环境变量或 Windows 凭据管理器）。"
                    "请先配置 API Key，再启用 AI。",
                )
            else:
                for entry in profiles:
                    entry["enabled"] = entry.get("profile_id") == profile_id
        apply_active_ai_profile(cfg, profiles)
        save_config(cfg)
        self._desktop_settings_cfg = deepcopy(cfg)
        self.config = deepcopy(cfg)
        self._settings_ai_current_profile_id = profile_id
        self._refresh_settings_page()

    def _save_settings_ai_profile(self) -> bool:
        self._open_edit_ai_profile_dialog()
        return True

    def _configure_settings_ai_key(self) -> None:
        from ..credentials import has_ai_api_key, set_ai_api_key

        current = self._current_settings_ai_profile() or {}
        provider = str(current.get("provider") or "").strip()
        if not provider:
            QMessageBox.warning(self, "未选择 AI 服务", "请先选择 AI 服务。")
            return
        profile_id = str(current.get("profile_id") or getattr(self, "_settings_ai_current_profile_id", "") or f"desktop-{provider}")
        dialog = ApiKeyDialog(provider, self, has_existing_key=has_ai_api_key(provider, profile_id=profile_id))
        if dialog.exec() != QDialog.Accepted:
            return
        set_ai_api_key(provider, dialog.key_text(), profile_id=profile_id)
        self._settings_ai_current_profile_id = profile_id
        self._refresh_settings_ai_page()
        if dialog.save_and_test:
            self._test_settings_ai_connection()

    def _clear_settings_ai_key(self) -> None:
        from ..credentials import delete_ai_api_key

        current = self._current_settings_ai_profile() or {}
        provider = str(current.get("provider") or "").strip()
        if not provider:
            return
        profile_id = str(current.get("profile_id") or getattr(self, "_settings_ai_current_profile_id", "") or f"desktop-{provider}")
        delete_ai_api_key(provider, profile_id=profile_id)
        self._refresh_settings_ai_page()

    def _validate_settings_ai_configuration(self) -> None:
        from ..credentials import has_ai_api_key

        current = self._current_settings_ai_profile() or {}
        provider = str(current.get("provider") or "").strip()
        model = str(current.get("model") or "").strip()
        profile_id = str(current.get("profile_id") or getattr(self, "_settings_ai_current_profile_id", "") or f"desktop-{provider}")
        if not provider or not model:
            QMessageBox.warning(self, "AI 配置不完整", "请先通过“编辑配置”补全 AI 服务和模型。")
            return
        if not has_ai_api_key(provider, profile_id=profile_id):
            self.lbl_settings_ai_failure_status.setText("失败状态：未检测到可用 API Key，无法进行本地连通性预检")
            return
        self.lbl_settings_ai_validation_status.setText("已验证本地配置；远端连接将在首次使用时确认")
        self.lbl_settings_ai_failure_status.setText(
            f"已验证本地配置：{provider}/{model} 的 Key 已安全保存。远端连接将在首次使用时确认。"
        )

    def _test_settings_ai_connection(self) -> None:
        """Backward-compatible alias for local-only AI configuration validation."""
        self._validate_settings_ai_configuration()

    def _restore_settings_ai_session(self) -> None:
        from ..ai_classifier import clear_provider_session_paused

        current = self._current_settings_ai_profile() or {}
        provider = str(current.get("provider") or "").strip()
        if not provider:
            return
        clear_provider_session_paused(provider)
        self._refresh_settings_ai_page()

    def _pause_settings_ai_session(self) -> None:
        from ..ai_classifier import pause_provider_session
        current = self._current_settings_ai_profile() or {}
        provider = str(current.get("provider") or "").strip()
        if provider:
            pause_provider_session(provider)
            self._refresh_settings_ai_page()

    def _disable_settings_ai(self) -> None:
        from ..ai_profiles import apply_active_ai_profile, get_ai_profiles
        current = self._current_settings_ai_profile() or {}
        profile_id = str(current.get("profile_id") or "")
        if not profile_id:
            return
        cfg = deepcopy(getattr(self, "_desktop_settings_cfg", load_config_safe()))
        profiles = [dict(item) for item in get_ai_profiles(cfg)]
        for profile in profiles:
            if profile.get("profile_id") == profile_id:
                profile["enabled"] = False
        apply_active_ai_profile(cfg, profiles)
        save_config(cfg)
        self._desktop_settings_cfg = deepcopy(cfg)
        self.config = deepcopy(cfg)
        self._refresh_settings_ai_page()

    def _build_overview_page_view(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        overview_scroll = QScrollArea(page)
        overview_scroll.setWidgetResizable(True)
        overview_scroll.setFrameShape(QFrame.NoFrame)
        overview_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        overview_body = QWidget(page)
        outer_layout = QVBoxLayout(overview_body)
        outer_layout.setSizeConstraint(QLayout.SetMinimumSize)
        DashboardPageLayout.apply(page, outer_layout)
        overview_scroll.setWidget(overview_body)
        page_layout.addWidget(overview_scroll)
        self.overview_scroll = overview_scroll
        self.overview_content_host = QWidget(page)
        self.overview_content_host.setMaximumWidth(1360)
        self.overview_content_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        layout = QVBoxLayout(self.overview_content_host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SECTION_GAP)
        # Keep the preferred dashboard width when there is room, but let the
        # centered row shrink to the real client area on small/DPI-scaled windows.
        content_row = QHBoxLayout()
        content_row.setContentsMargins(0, 0, 0, 0)
        content_row.setSpacing(0)
        # Fill the page gutters; center only after the host reaches its cap.
        content_row.addStretch(0)
        content_row.addWidget(self.overview_content_host, 1)
        content_row.addStretch(0)
        outer_layout.addLayout(content_row, 0)
        outer_layout.addStretch(1)

        self.overview_header = PageHeader(
            "今日工作台",
            "先看今天的导入、待审和异常，再决定是去审核、补材料还是导出。",
        )
        layout.addWidget(self.overview_header)

        self.overview_summary_strip = SummaryStrip()
        self.overview_value_labels = {}
        for stat_key, title, state in [
            ("to_review", "待审核", "muted"),
            ("needs_fix", "缺材料", "warning"),
            ("error", "异常", "danger"),
            ("export_ready", "可导出组", "success"),
        ]:
            card = self.overview_summary_strip.add_metric(stat_key, title, "—", state=state)
            self.overview_value_labels[stat_key] = card
        layout.addWidget(self.overview_summary_strip)

        # Preserve the per-currency monthly total outside the compact KPI strip.
        # Excludes proof materials and never combines different currencies.
        self.lbl_overview_month_total = QLabel("本月 —")
        self.lbl_overview_month_total.setAccessibleName("本月发票金额")
        self.lbl_overview_month_total.setProperty("role", "caption")
        self.lbl_overview_month_total.setWordWrap(True)
        layout.addWidget(self.lbl_overview_month_total)

        body_frame = QFrame()
        body_layout = QHBoxLayout(body_frame)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        left_card = SectionCard("下一步", hint="优先处理新导入和待审核发票。")
        lc_layout = left_card.body_layout
        self.lbl_overview_recent_imports = QLabel("继续审核待处理发票")
        self.lbl_overview_recent_imports.setStyleSheet("color: #667085; font-size: 12px;")
        self.lbl_overview_recent_imports.setWordWrap(True)
        lc_layout.addWidget(self.lbl_overview_recent_imports)
        self.lbl_overview_next_actions = QLabel("系统会保留当前进度，并在处理完成后自动进入下一张")
        self.lbl_overview_next_actions.setStyleSheet("color: #475467; font-size: 12px; line-height: 1.5;")
        self.lbl_overview_next_actions.setWordWrap(True)
        lc_layout.addWidget(self.lbl_overview_next_actions)
        self.btn_overview_new_review = make_button("处理新增", variant="primary")
        self.btn_overview_new_review.clicked.connect(self._open_new_invoice_review)
        self.btn_overview_new_review.hide()
        lc_layout.addWidget(self.btn_overview_new_review, 0, Qt.AlignLeft)
        self.btn_overview_history_review = make_button("开始审核", variant="secondary")
        self.btn_overview_history_review.clicked.connect(lambda: self._switch_main_page("review"))
        lc_layout.addWidget(self.btn_overview_history_review, 0, Qt.AlignLeft)

        right_card = SectionCard("关注项", hint="只显示会阻塞审核或导出的事项。")
        rc_layout = right_card.body_layout
        self.lbl_overview_health = QLabel("当前无法读取审核队列统计，导入后会自动刷新")
        self.lbl_overview_health.setStyleSheet("color: #4B5563; font-size: 12px; line-height: 1.5;")
        self.lbl_overview_health.setWordWrap(True)
        rc_layout.addWidget(self.lbl_overview_health)
        self.lbl_overview_export_hint = QLabel("若今天已有报销组且检查通过，可直接去“报销组与导出”打包")
        self.lbl_overview_export_hint.setStyleSheet("color: #667085; font-size: 12px;")
        self.lbl_overview_export_hint.setWordWrap(True)
        rc_layout.addWidget(self.lbl_overview_export_hint)

        body_layout.addWidget(left_card, 3)
        body_layout.addWidget(right_card, 2)

        self.overview_reimbursement_card = SectionCard(
            "待报销",
            hint="已通过、未归入有效报销组且尚未核销的发票；导出或核销后会移出并保留历史。",
        )
        pending_top = QHBoxLayout()
        pending_top.setContentsMargins(0, 0, 0, 0)
        pending_top.setSpacing(8)
        self.lbl_overview_pending_reimbursement = QLabel("待报销 0 张 · ¥0.00")
        self.lbl_overview_pending_reimbursement.setProperty("class", "SectionTitle")
        self.lbl_overview_pending_reimbursement.setAccessibleName("待报销发票汇总")
        self.lbl_overview_pending_reimbursement.setWordWrap(True)
        pending_top.addWidget(self.lbl_overview_pending_reimbursement)
        pending_top.addStretch(1)
        self.btn_overview_pending_months = QToolButton()
        self.btn_overview_pending_months.setText("月份分布")
        self.btn_overview_pending_months.setCheckable(True)
        self.btn_overview_pending_months.setArrowType(Qt.RightArrow)
        self.btn_overview_pending_months.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_overview_pending_months.setProperty("class", "Disclosure")
        self.btn_overview_pending_months.setAccessibleName("展开待报销月份分布")
        self.btn_overview_pending_months.toggled.connect(self._toggle_pending_months)
        pending_top.addWidget(self.btn_overview_pending_months)
        self.btn_hci_create_period_claim = make_button("新建本期报销", variant="primary")
        self.btn_hci_create_period_claim.setToolTip("新建报销组并自动带入全部待报销发票")
        self.btn_hci_create_period_claim.clicked.connect(
            lambda _checked=False: self._create_period_reimbursement_claim()
        )
        pending_top.addWidget(self.btn_hci_create_period_claim)
        self.overview_reimbursement_card.body_layout.addLayout(pending_top)

        self.lbl_overview_pending_months = QLabel("")
        self.lbl_overview_pending_months.setWordWrap(True)
        self.lbl_overview_pending_months.setStyleSheet("color: #667085; font-size: 12px;")
        self.lbl_overview_pending_months.setVisible(False)
        self.overview_reimbursement_card.body_layout.addWidget(self.lbl_overview_pending_months)

        self.lbl_overview_reimbursed_title = QLabel("已报销历史")
        self.lbl_overview_reimbursed_title.setProperty("class", "SectionHint")
        self.overview_reimbursement_card.body_layout.addWidget(self.lbl_overview_reimbursed_title)
        self.lbl_overview_reimbursed_history = QLabel("暂无已报销记录")
        self.lbl_overview_reimbursed_history.setWordWrap(True)
        self.lbl_overview_reimbursed_history.setStyleSheet("color: #667085; font-size: 12px;")
        self.overview_reimbursement_card.body_layout.addWidget(self.lbl_overview_reimbursed_history)

        self.overview_body_content = QWidget()
        overview_body_layout = QVBoxLayout(self.overview_body_content)
        overview_body_layout.setContentsMargins(0, 0, 0, 0)
        overview_body_layout.setSpacing(SECTION_GAP)
        overview_body_layout.addWidget(body_frame)
        overview_body_layout.addWidget(self.overview_reimbursement_card)
        self.overview_state_stack = PageStateStack()
        self.overview_state_stack.set_content(self.overview_body_content)
        layout.addWidget(self.overview_state_stack, 0)
        self.overview_activity_card = SectionCard("今日动态", hint="保留最近导入、审核和导出活动，方便确认刚刚发生了什么。")
        self.overview_timeline = ActivityTimeline()
        self.overview_activity_card.body_layout.addWidget(self.overview_timeline)
        layout.addWidget(self.overview_activity_card, 0)
        layout.addStretch(1)
        self._refresh_overview_page()
        return page

    def _build_imports_page_view(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        TaskFlowPageLayout.apply(page, layout)

        self.imports_header = PageHeader(
            "导入中心",
            "按“来源选择 → 执行任务 → 查看本次结果”完成一次导入，账号配置统一去系统设置处理。",
        )
        layout.addWidget(self.imports_header)

        shell = QHBoxLayout()
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(12)
        shell.setAlignment(Qt.AlignTop)
        shell.setAlignment(Qt.AlignLeft | Qt.AlignTop)

        self.import_source_card = SectionCard("", hint="选择这次导入的来源。")
        self.import_source_card.setObjectName("ImportSourceSelector")
        self.import_source_card.setAccessibleName("导入来源")
        self.import_source_card._layout.setContentsMargins(0, 0, 0, 0)
        self.import_source_card._layout.setSpacing(8)
        self.import_source_card.body.setObjectName("ImportSourceSegment")
        self.import_source_card.body.setMaximumWidth(480)
        self.import_source_card._layout.removeWidget(self.import_source_card.body)
        self.import_source_card._layout.insertWidget(0, self.import_source_card.body)
        self.import_source_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        source_layout = self.import_source_card.body_layout
        source_layout.setContentsMargins(3, 3, 3, 3)
        source_layout.setSpacing(4)
        self.import_source_cards = {
            "mail": SelectableSourceCard("mail", "邮箱", "扫描已配置的发票邮箱。"),
            "local": SelectableSourceCard("local", "本地文件", "导入 PDF、OFD、图片或压缩包。"),
            "mobile": SelectableSourceCard("mobile", "手机扫码", "从手机上传原件或材料。"),
        }
        for source_card in self.import_source_cards.values():
            source_card.lbl_description.hide()
            source_card.setFixedHeight(32)
            source_card.layout().setContentsMargins(10, 3, 10, 3)
            source_card.clicked.connect(self._select_import_source)
            source_layout.addWidget(source_card)
        self._selected_import_source = "mail"
        self._set_import_source_selected("mail")
        shell.addWidget(self.import_source_card, 0)
        shell.setAlignment(self.import_source_card, Qt.AlignTop)

        self.import_mail_accounts_card = SectionCard("邮箱扫描", hint="选择来源、查看当前规则并执行扫描。")
        self.import_mail_accounts_card.lbl_title.setText("邮箱扫描")
        self.import_mail_accounts_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.mail_accounts_checklist = QWidget()
        self.mail_accounts_checklist.setProperty("surfaceRole", "content")
        self.mail_accounts_checklist.setAttribute(Qt.WA_StyledBackground, True)
        self.mail_checklist_layout = QVBoxLayout(self.mail_accounts_checklist)
        self.mail_checklist_layout.setContentsMargins(4, 4, 4, 4)
        self.mail_checklist_layout.setSpacing(6)

        scroll_accounts = QScrollArea()
        scroll_accounts.setObjectName("ImportAccountsScroll")
        scroll_accounts.viewport().setProperty("surfaceRole", "content")
        scroll_accounts.viewport().setAttribute(Qt.WA_StyledBackground, True)
        scroll_accounts.setWidgetResizable(True)
        scroll_accounts.setFrameShape(QFrame.NoFrame)
        scroll_accounts.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_accounts.setMaximumHeight(140)
        # The scroll area's sizeHint chain collapses to scrollbar height
        # (16px) in the section card, squeezing the checklist contents.
        # _refresh_imports_page then fixes the height to the actual content
        # height (56..140px) after every rebuild; this minimum only guards
        # the first paint before that first refresh.
        scroll_accounts.setMinimumHeight(88)
        self.import_mail_accounts_scroll = scroll_accounts
        scroll_accounts.setWidget(self.mail_accounts_checklist)
        self.import_mail_accounts_card.body_layout.addWidget(scroll_accounts)

        self.import_rules_detail = ReadOnlyDetailPanel("当前规则", "当前生效的扫描范围和去重策略。")
        self.lbl_import_rule_time_range = self.import_rules_detail.add_row("时间范围", "最近 3 个月增量抓取")
        self.lbl_import_rule_attachment_types = self.import_rules_detail.add_row("附件类型", "PDF / OFD / XML / 常用图片 / ZIP")
        self.lbl_import_rule_subject_filter = self.import_rules_detail.add_row("主题过滤", "发票 / 行程单 / 电子发票 / 账单")
        self.lbl_import_rule_duplicate = self.import_rules_detail.add_row("重复处理", "按发票代码与号码自动去重")
        self.lbl_import_rule_failure = self.import_rules_detail.add_row("失败处理", "失败记录汇总到最近结果，可直接查看失败明细")
        # Scan rules are reference material; keep them one click away instead of
        # permanently occupying the action area.
        self.btn_import_rules_toggle = QToolButton()
        self.btn_import_rules_toggle.setText("扫描规则")
        self.btn_import_rules_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_import_rules_toggle.setArrowType(Qt.RightArrow)
        self.btn_import_rules_toggle.setProperty("class", "Disclosure")
        self.btn_import_rules_toggle.setAccessibleName("展开扫描规则")
        self.btn_import_rules_toggle.setCheckable(True)
        self.btn_import_rules_toggle.toggled.connect(self._toggle_import_rules)
        self.import_mail_accounts_card.body_layout.addWidget(
            self.btn_import_rules_toggle, 0, Qt.AlignLeft
        )
        self.import_rules_detail.setVisible(False)
        self.import_mail_accounts_card.body_layout.addWidget(self.import_rules_detail)

        mail_action_row = QHBoxLayout()
        mail_action_row.setContentsMargins(0, 0, 0, 0)
        mail_action_row.setSpacing(8)

        self.btn_import_scan_selected = make_button("开始扫描", variant="primary")
        self.btn_import_scan_selected.clicked.connect(self._run_import_primary_action)

        self.btn_import_mail_settings = make_button("配置邮箱", variant="secondary")
        self.btn_import_mail_settings.clicked.connect(
            lambda: self._switch_main_page("settings", sub_tab=1)
        )

        self.btn_import_scan_default = make_button("扫默认", variant="secondary")
        self.btn_import_scan_default.clicked.connect(self._scan_default_email_clicked)

        self.btn_import_scan_cancel = make_button("取消扫描", variant="secondary")
        self.btn_import_scan_cancel.setVisible(False)
        self.btn_import_scan_cancel.clicked.connect(self._cancel_email_scan_clicked)
        self.lbl_import_scan_status = QLabel("扫描状态：未开始")
        self.lbl_import_scan_status.setObjectName("importScanStatus")

        self.import_mail_more = MoreMenuButton(parent=self)
        self.import_mail_more.setText("更多")
        self.import_mail_more.setFixedWidth(56)
        self.import_mail_more.setToolTip("更多操作")
        self.import_mail_more_menu = QMenu(self.import_mail_more)
        self.import_mail_more_menu.addAction("管理邮箱", lambda: self._switch_main_page("settings", sub_tab=1))
        self.import_mail_more_menu.addAction("失败明细", self._v5_show_failed_details_dialog)
        self.import_mail_more.setMenu(self.import_mail_more_menu)

        self.import_mail_command_bar = CommandBar()
        self.import_mail_command_bar.set_actions(
            primary_action=self.btn_import_scan_selected,
            secondary_actions=[
                self.btn_import_mail_settings,
                self.btn_import_scan_default,
                self.btn_import_scan_cancel,
            ],
            more_menu=self.import_mail_more,
        )
        self.import_mail_accounts_card.body_layout.addWidget(self.import_mail_command_bar)
        self.import_mail_accounts_card.body_layout.addWidget(self.lbl_import_scan_status)

        self.import_pending_issues_panel = QFrame()
        self.import_pending_issues_panel.setObjectName("ImportPendingIssuesPanel")
        self.import_pending_issues_panel.setProperty("surfaceRole", "content")
        pending_panel_layout = QVBoxLayout(self.import_pending_issues_panel)
        pending_panel_layout.setContentsMargins(8, 6, 8, 6)
        pending_panel_layout.setSpacing(4)
        self.lbl_import_pending_title = QLabel("待处理 0 项")
        self.lbl_import_pending_title.setProperty("class", "SectionTitle")
        self.lbl_import_pending_title.setWordWrap(True)
        pending_panel_layout.addWidget(self.lbl_import_pending_title)
        self.lbl_import_pending_summary = QLabel("")
        self.lbl_import_pending_summary.setProperty("class", "SectionHint")
        self.lbl_import_pending_summary.setWordWrap(True)
        pending_panel_layout.addWidget(self.lbl_import_pending_summary)
        self.import_pending_groups_host = QWidget(self.import_pending_issues_panel)
        self.import_pending_groups_layout = QVBoxLayout(self.import_pending_groups_host)
        self.import_pending_groups_layout.setContentsMargins(0, 0, 0, 0)
        self.import_pending_groups_layout.setSpacing(6)
        pending_panel_layout.addWidget(self.import_pending_groups_host)
        pending_action_row = QHBoxLayout()
        pending_action_row.setContentsMargins(0, 0, 0, 0)
        pending_action_row.setSpacing(8)
        self.btn_import_retry_pending = make_button("一键重试失败项", variant="secondary")
        self.btn_import_retry_pending.clicked.connect(
            lambda _checked=False: self._retry_pending_failures()
        )
        self.btn_import_reauth_pending = make_button("补授权码", variant="secondary")
        self.btn_import_reauth_pending.clicked.connect(
            lambda _checked=False: self._open_reauth_from_pending()
        )
        pending_action_row.addWidget(self.btn_import_retry_pending)
        pending_action_row.addWidget(self.btn_import_reauth_pending)
        pending_action_row.addStretch(1)
        pending_panel_layout.addLayout(pending_action_row)
        self.import_pending_issues_panel.setVisible(False)
        self.import_mail_accounts_card.body_layout.addWidget(self.import_pending_issues_panel)

        self.import_local_task_card = SectionCard("本地导入")
        self.import_local_task_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.import_local_task_card._layout.setAlignment(Qt.AlignTop)
        self.import_local_task_card.body_layout.setAlignment(Qt.AlignTop)
        self.import_local_task_card.body_layout.setSpacing(8)
        self.import_local_types = CompactFieldRow(
            "支持类型", "PDF / OFD / XML / PNG / JPG / HEIC / ZIP"
        )
        self.import_local_processing = CompactFieldRow("处理", "自动识别、自动去重，冲突项进入待审核")
        self.import_local_task_card.body_layout.addWidget(self.import_local_types)
        self.import_local_task_card.body_layout.addWidget(self.import_local_processing)
        self.import_local_drop_hint = QLabel("将票据拖到这里")
        self.import_local_drop_hint.setObjectName("LocalImportDropHint")
        self.import_local_drop_hint.setProperty("class", "PageTitle")
        self.import_local_drop_hint.setAlignment(Qt.AlignCenter)
        drop_zone = QFrame()
        drop_zone.setObjectName("LocalImportDropZone")
        drop_zone.setMinimumHeight(132)
        drop_layout = QVBoxLayout(drop_zone)
        drop_layout.setContentsMargins(12, 8, 12, 8)
        drop_layout.addStretch(1)
        drop_icon = QLabel()
        drop_icon.setPixmap(IconProvider.icon("brand").pixmap(18, 18))
        drop_layout.addWidget(drop_icon, 0, Qt.AlignHCenter)
        drop_layout.addWidget(self.import_local_drop_hint)
        self.btn_import_local_task = make_button("选择文件夹", variant="primary")
        self.btn_import_local_task.clicked.connect(self._import_local_clicked)
        # Single-file picking is the common case (one PDF in Downloads);
        # previously it required drag-and-drop because the only button
        # opened a folder. Both actions share the drop-zone button row.
        self.btn_import_local_files = make_button("选择文件", variant="secondary")
        self.btn_import_local_files.clicked.connect(self._import_local_files_clicked)
        drop_button_row = QHBoxLayout()
        drop_button_row.setContentsMargins(0, 0, 0, 0)
        drop_button_row.setSpacing(8)
        drop_button_row.addStretch(1)
        drop_button_row.addWidget(self.btn_import_local_task)
        drop_button_row.addWidget(self.btn_import_local_files)
        drop_button_row.addStretch(1)
        drop_layout.addLayout(drop_button_row)
        drop_layout.addStretch(1)
        self.import_local_task_card.body_layout.insertWidget(0, drop_zone)

        self.import_mobile_task_card = SectionCard(
            "手机扫码",
            hint="启动上传服务后，可从手机提交原件或证明材料。",
        )
        self.import_mobile_task_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.mobile_upload_controller = MobileUploadSessionController(
            self.db_path,
            self,
            operation_gate=self._data_operation_gate,
        )
        self.mobile_upload_panel = MobileUploadSessionPanel(self.mobile_upload_controller)
        self.mobile_upload_controller.upload_batch_started.connect(self._mobile_upload_started)
        self.mobile_upload_controller.upload_batch_completed.connect(self._mobile_upload_finished)
        self.mobile_upload_controller.stopped.connect(self._retry_close_after_mobile_shutdown)
        self.import_mobile_task_card.body_layout.addWidget(self.mobile_upload_panel)

        self.import_task_stack = AdaptiveStackedWidget()
        self.import_task_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.import_task_stack.setMaximumWidth(900)
        self._import_task_pages = {
            "mail": self.import_mail_accounts_card,
            "local": self.import_local_task_card,
            "mobile": self.import_mobile_task_card,
        }
        for task_page in self._import_task_pages.values():
            self.import_task_stack.addWidget(task_page)
        self.import_task_stack.setCurrentWidget(self.import_mail_accounts_card)

        self.import_mail_recent_card = SectionCard("本次运行", hint="显示本次启动应用后的最近 3 个导入批次。")
        self.import_mail_recent_card.setMinimumWidth(300)
        self.import_mail_recent_card.setMaximumWidth(360)
        self.import_mail_recent_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.import_recent_content = QWidget()
        self.import_recent_content_layout = QVBoxLayout(self.import_recent_content)
        self.import_recent_content_layout.setContentsMargins(0, 0, 0, 0)
        self.import_recent_content_layout.setSpacing(8)
        self.import_recent_state_stack = PageStateStack()
        self.import_recent_state_stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.import_recent_state_stack.set_empty_object_name("ImportRecentEmptyState")
        self.import_recent_timeline = ActivityTimeline()
        self.import_recent_content_layout.addWidget(self.import_recent_timeline)
        self.btn_import_recent_review = make_button("处理新增", variant="primary")
        self.btn_import_recent_review.setObjectName("btn_import_recent_review")
        self.btn_import_recent_review.clicked.connect(self._open_new_invoice_review)
        self.btn_import_recent_review.hide()
        self.import_recent_content_layout.addWidget(self.btn_import_recent_review)
        self.btn_import_recent_duplicates = make_button("查看重复项", variant="secondary")
        self.btn_import_recent_duplicates.setObjectName("btn_import_recent_duplicates")
        self.btn_import_recent_duplicates.clicked.connect(self._show_duplicate_outcomes)
        self.btn_import_recent_duplicates.hide()
        self.import_recent_content_layout.addWidget(self.btn_import_recent_duplicates)
        self.btn_import_recent_failures = make_button("查看失败明细", variant="secondary")
        self.btn_import_recent_failures.setObjectName("btn_import_recent_failures")
        self.btn_import_recent_failures.clicked.connect(self._show_local_import_failures)
        self.btn_import_recent_failures.hide()
        self.import_recent_content_layout.addWidget(self.btn_import_recent_failures)
        self.import_recent_state_stack.set_content(self.import_recent_content)
        self.import_mail_recent_card.body_layout.addWidget(self.import_recent_state_stack)

        self.import_main_row = QWidget()
        self.import_main_row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.import_main_row_layout = QHBoxLayout(self.import_main_row)
        self.import_main_row_layout.setContentsMargins(0, 0, 0, 0)
        self.import_main_row_layout.setSpacing(12)
        self.import_main_row_layout.setAlignment(Qt.AlignTop)
        self.import_main_row_layout.addWidget(self.import_task_stack, 1)
        self.import_main_row_layout.addWidget(self.import_mail_recent_card, 0)
        self.import_main_row_layout.setAlignment(self.import_task_stack, Qt.AlignTop)
        self.import_main_row_layout.setAlignment(self.import_mail_recent_card, Qt.AlignTop)

        shell.addWidget(self.import_main_row, 1)
        shell.setAlignment(self.import_main_row, Qt.AlignTop)

        self.imports_workspace_host = QWidget()
        self.imports_workspace_host.setProperty("surfaceRole", "page")
        self.imports_workspace_host.setAttribute(Qt.WA_StyledBackground, True)
        self.imports_workspace_host.setMaximumWidth(1440)
        self.imports_workspace_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.imports_workspace_host.setLayout(shell)
        workspace_scroll = QScrollArea(page)
        workspace_scroll.setObjectName("ImportsWorkspaceScroll")
        workspace_scroll.viewport().setProperty("surfaceRole", "page")
        workspace_scroll.viewport().setAttribute(Qt.WA_StyledBackground, True)
        workspace_scroll.setFrameShape(QFrame.NoFrame)
        workspace_scroll.setWidgetResizable(True)
        workspace_scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        workspace_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        workspace_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        workspace_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        workspace_scroll.setWidget(self.imports_workspace_host)
        layout.addWidget(workspace_scroll, 1)
        self.imports_workspace_content = self.imports_workspace_host
        self.imports_workspace_scroll = workspace_scroll
        self.imports_shell_layout = shell
        self._refresh_imports_page()
        return page

    def _build_export_page_view(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        export_scroll = QScrollArea(page)
        export_scroll.setWidgetResizable(True)
        export_scroll.setFrameShape(QFrame.NoFrame)
        export_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        export_body = QWidget(page)
        layout = QVBoxLayout(export_body)
        layout.setSizeConstraint(QLayout.SetMinimumSize)
        TaskFlowPageLayout.apply(page, layout)
        export_scroll.setWidget(export_body)
        page_layout.addWidget(export_scroll)
        self.export_scroll = export_scroll

        self.export_header = PageHeader(
            "报销组与导出",
            "先选报销组，再看完整性检查；检查不过时先回到审核页或补材料。",
        )
        layout.addWidget(self.export_header)

        self.export_summary_strip = SummaryStrip()
        self.export_summary_strip.add_metric("groups", "报销组", "0", state="info")
        self.export_summary_strip.add_metric("approved", "已通过", "0", state="success")
        self.export_summary_strip.add_metric("pending", "待处理", "0", state="warning")
        self.export_summary_strip.add_metric("missing", "全组问题项", "0", state="danger")
        self.export_summary_strip.add_metric("ready", "导出状态", "待检查", state="muted")
        layout.addWidget(self.export_summary_strip)

        shell = QHBoxLayout()
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(12)
        shell.setAlignment(Qt.AlignTop)

        self.export_group_card = SectionCard("报销组", hint="选择本次报销，查看组内发票和待处理项。")
        self.export_group_card.setFixedWidth(300)
        self.export_group_card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)
        self.btn_export_create_group = make_button("新建报销组", variant="primary")
        self.btn_export_create_group.clicked.connect(self._create_export_claim)
        # Compatibility references only; the visible commands belong to the
        # More menu. Keep them owned and explicitly hidden, not top-level.
        self.btn_edit_claim_reason = make_button("编辑报销信息", variant="secondary")
        self.btn_edit_claim_reason.setParent(self.export_group_card)
        self.btn_edit_claim_reason.hide()
        self.btn_edit_claim_reason.clicked.connect(self._edit_claim_reason)
        self.btn_export_filename = make_button("导出文件名模板", variant="secondary")
        self.btn_export_filename.setParent(self.export_group_card)
        self.btn_export_filename.hide()
        self.btn_export_filename.clicked.connect(self._configure_export_filename)
        self.export_group_more = MoreMenuButton(parent=self.export_group_card)
        self.export_group_more.setToolTip("更多报销组操作")
        self.export_group_more_menu = QMenu(self.export_group_more)
        self.export_group_more_menu.addAction("编辑报销信息", self._edit_claim_reason)
        self.export_group_more_menu.addAction("导出文件名模板", self._configure_export_filename)
        self.export_group_more.setMenu(self.export_group_more_menu)
        self.export_group_actions = CommandBar()
        self.export_group_actions.set_actions(
            primary_action=self.btn_export_create_group,
            more_menu=self.export_group_more,
        )
        self.export_group_card.body_layout.addWidget(self.export_group_actions)
        self.export_empty_state = EmptyStateCard(
            "还没有报销组",
            "在审核页将发票关联到报销组后，即可检查并导出。",
        )
        self.export_empty_state.setVisible(False)
        self.export_group_card.body_layout.addWidget(self.export_empty_state)
        self.btn_export_choose_invoices = make_button(
            "选择发票",
            variant="secondary",
            tooltip="在审核页选择要加入本报销组的发票",
        )
        self.btn_export_choose_invoices.clicked.connect(self._choose_claim_invoices)
        self.export_group_card.body_layout.addWidget(self.btn_export_choose_invoices)
        self.btn_mark_claim_reimbursed = make_button(
            "标记已报销",
            variant="secondary",
            tooltip="收到报销款后，将本次导出标记为已报销",
        )
        self.btn_mark_claim_reimbursed.setEnabled(False)
        self.btn_mark_claim_reimbursed.clicked.connect(self._mark_selected_claim_reimbursed)
        self.export_group_card.body_layout.addWidget(self.btn_mark_claim_reimbursed)
        self.export_group_list = EntityList()
        self.export_group_list.currentRowChanged.connect(self._sync_export_claim_selection)
        self.export_group_card.body_layout.addWidget(self.export_group_list, 1)
        self.lbl_export_scope_hint = QLabel("默认导出已通过发票；待审核发票可在导出时按提示决定是否一并打包")
        self.lbl_export_scope_hint.setWordWrap(True)
        self.lbl_export_scope_hint.setStyleSheet("color: #667085; font-size: 12px;")
        self.export_group_card.body_layout.addWidget(self.lbl_export_scope_hint)
        shell.addWidget(self.export_group_card, 0)

        self.export_invoices_card = SectionCard("组内发票", hint="双击记录可回到审核页核对原件，悬停查看完整内容。")
        self.export_invoices_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.export_invoice_list = EntityList()
        self.export_invoice_list.setProperty("listRole", "invoices")
        self.export_invoice_list.itemActivated.connect(self._open_export_invoice)
        self.export_invoices_card.body_layout.addWidget(self.export_invoice_list, 1)
        self.lbl_export_invoice_meta = QLabel("当前未选择报销组")
        self.lbl_export_invoice_meta.setWordWrap(True)
        self.lbl_export_invoice_meta.setStyleSheet("color: #667085; font-size: 12px;")
        self.export_invoices_card.body_layout.addWidget(self.lbl_export_invoice_meta)
        shell.addWidget(self.export_invoices_card, 1)

        self.export_integrity_card = SectionCard("完整性检查与导出", hint="确认导出范围，处理检查项后即可生成报销包。")
        self.export_integrity_card.setMinimumWidth(360)
        self.export_integrity_card.setMaximumWidth(400)
        self.export_integrity_card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)

        self.export_scope = QComboBox()
        self.export_scope.setAccessibleName("导出发票范围")
        self.export_scope.addItem("仅已通过发票", False)
        self.export_scope.addItem("已通过和待审核发票", True)
        self.export_scope.currentIndexChanged.connect(self._sync_export_claim_selection)
        self.export_integrity_card.body_layout.addWidget(self.export_scope)

        # Structured ChecklistRow preflight items (replaces long text labels)
        self.export_check_approved = ChecklistRow("已通过发票", "—")
        self.export_check_pending = ChecklistRow("待处理", "—")
        self.export_check_missing_attach = ChecklistRow("缺原件（所选范围）", "—")
        self.export_check_missing_amount = ChecklistRow("缺金额（所选范围）", "—")
        self.export_check_invalid_amount = ChecklistRow("金额无效（所选范围）", "—")
        self.export_check_missing_extra = ChecklistRow("缺补充材料（所选范围）", "—")
        self.export_check_unavailable_extra = ChecklistRow("材料不可用（所选范围）", "—")
        self.export_check_dir = ChecklistRow("导出目录", "未设置")
        self.export_fix_buttons = {}
        for key, row in (
            ("pending", self.export_check_pending), ("missing_attachment", self.export_check_missing_attach),
            ("missing_amount", self.export_check_missing_amount), ("invalid_amount", self.export_check_invalid_amount),
            ("missing_extra", self.export_check_missing_extra), ("unavailable_extra", self.export_check_unavailable_extra),
        ):
            button = make_button("处理 0 张", variant="ghost", min_width=60)
            button.setParent(row)
            button.clicked.connect(lambda _checked=False, issue=key: self._open_export_issue(issue))
            button.hide()
            row.layout().addWidget(button)
            self.export_fix_buttons[key] = button
        self.export_integrity_card.body_layout.addWidget(self.export_check_approved)
        self.export_integrity_card.body_layout.addWidget(self.export_check_pending)
        self._export_check_results = {}
        self.btn_export_passed_checks = QToolButton()
        self.btn_export_passed_checks.setObjectName("ExportPassedChecks")
        self.btn_export_passed_checks.setCheckable(True)
        self.btn_export_passed_checks.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_export_passed_checks.setArrowType(Qt.RightArrow)
        self.btn_export_passed_checks.setAccessibleName("展开已通过的完整性检查")
        self.btn_export_passed_checks.toggled.connect(self._sync_export_check_visibility)
        self.export_integrity_card.body_layout.addWidget(self.btn_export_passed_checks)
        self.export_integrity_card.body_layout.addWidget(self.export_check_missing_attach)
        self.export_integrity_card.body_layout.addWidget(self.export_check_missing_amount)
        self.export_integrity_card.body_layout.addWidget(self.export_check_invalid_amount)
        self.export_integrity_card.body_layout.addWidget(self.export_check_missing_extra)
        self.export_integrity_card.body_layout.addWidget(self.export_check_unavailable_extra)
        self.export_integrity_card.body_layout.addWidget(self.export_check_dir)

        # Keep legacy label references for backward compatibility with tests
        # that rely on lbl_export_integrity / lbl_export_blockers attributes.
        self.lbl_export_integrity = self.export_check_approved  # compat alias
        self.lbl_export_blockers = QLabel("")  # hidden; updates via _sync_export_claim_selection
        self.lbl_export_blockers.setVisible(False)

        self.lbl_export_action_hint = QLabel("未选报销组或检查未通过时，导出会保持禁用")
        self.lbl_export_action_hint.setWordWrap(True)
        self.lbl_export_action_hint.setObjectName("ExportScopeFeedback")
        self.export_integrity_card.body_layout.addWidget(self.lbl_export_action_hint)
        self.btn_export_business_issues = make_button(
            "处理问题",
            variant="secondary",
            tooltip="在审核页查看财税或重复问题记录",
        )
        self.btn_export_business_issues.clicked.connect(lambda: self._open_export_issue("business"))
        self.btn_export_business_issues.hide()
        self.export_integrity_card.body_layout.addWidget(self.btn_export_business_issues)
        self.btn_run_export_page = make_button("导出已通过发票", variant="primary", min_width=120)
        self.btn_run_export_page.clicked.connect(self._export_claim_package)
        self.export_integrity_card.body_layout.addWidget(self.btn_run_export_page)
        self.export_progress_bar = QProgressBar()
        self.export_progress_bar.setRange(0, 0)
        self.export_progress_bar.setTextVisible(False)
        self.export_progress_bar.setAccessibleName("报销包导出进度")
        self.export_progress_bar.hide()
        self.export_integrity_card.body_layout.addWidget(self.export_progress_bar)
        # Keep checklist rows compact at the top when this card shares the row
        # height of the taller group/invoice cards.
        self.export_integrity_card.body_layout.addStretch(1)
        shell.addWidget(self.export_integrity_card, 0)

        layout.addLayout(shell, 0)
        layout.addStretch(1)
        self._refresh_export_page()
        return page

    def _build_logs_page_view(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        hdr_layout = QHBoxLayout()
        hdr = QLabel("操作日志审计中心")
        hdr.setFont(QFont("Segoe UI", 14, QFont.Bold))
        hdr_layout.addWidget(hdr)
        hdr_layout.addStretch(1)

        self.btn_logs_copy = make_button("复制日志", variant="secondary")
        self.btn_logs_copy.clicked.connect(self._copy_log_to_clipboard)
        hdr_layout.addWidget(self.btn_logs_copy)

        self.btn_logs_clear = make_button("清空日志", variant="secondary")
        self.btn_logs_clear.clicked.connect(self._clear_log_text)
        hdr_layout.addWidget(self.btn_logs_clear)

        layout.addLayout(hdr_layout)
        self.logs_page_log_host = QWidget()
        self.logs_page_log_layout = QVBoxLayout(self.logs_page_log_host)
        self.logs_page_log_layout.setContentsMargins(0, 0, 0, 0)
        self.logs_page_log_layout.setSpacing(0)
        layout.addWidget(self.logs_page_log_host, 1)
        return page

    def _build_settings_page_view(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        SettingsPageLayout.apply(page, layout)

        self.settings_header = PageHeader(
            "系统设置",
            "按分类管理邮箱、开票资料与高级选项。",
        )
        layout.addWidget(self.settings_header)

        self.settings_tabs = SecondaryNavStack()

        def build_info_page(title: str, hint: str, attr_name: str) -> QWidget:
            """Create a compact, actionable read-only settings page."""
            widget = QWidget()
            page_layout = QVBoxLayout(widget)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(12)
            panel = ReadOnlyDetailPanel(title, hint)
            detail = QLabel("—")
            detail.setWordWrap(True)
            detail.setProperty("class", "DetailValue")
            setattr(self, attr_name, detail)
            panel.add_row("当前状态", detail)
            page_layout.addWidget(panel)
            return widget

        runtime_tab = build_info_page("运行状态", "查看本地运行状态和诊断入口。", "lbl_settings_runtime")
        runtime_actions = CommandBar()
        runtime_actions.set_actions(
            secondary_actions=[
                make_button("打开数据目录", variant="secondary"),
                make_button("打开日志目录", variant="secondary"),
                make_button("复制诊断信息", variant="secondary"),
            ]
        )
        runtime_actions.secondary_actions[0].clicked.connect(lambda: self._open_local_path(RUNTIME_DIR))
        runtime_actions.secondary_actions[1].clicked.connect(self._open_logs_directory)
        runtime_actions.secondary_actions[2].clicked.connect(self._copy_diagnostic_info)
        runtime_tab.layout().addWidget(runtime_actions)

        privacy_tab = build_info_page("安全与隐私", "默认本地处理；凭据由系统凭据管理器保存。", "lbl_settings_privacy")
        from .dark_mode import initial_dark as _initial_dark

        # Container widget (not a bare layout): the settings baseline
        # migration rebuilds this page into a StructuredSettingsSurface and
        # extracts this combo into the field grid (not the action footer).
        theme_widget = QWidget(privacy_tab)
        theme_widget.setObjectName("SettingsThemeRow")
        theme_row = QHBoxLayout(theme_widget)
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(8)
        theme_label = QLabel("外观", theme_widget)
        theme_label.setProperty("class", "DetailFieldKey")
        self.combo_settings_theme = QComboBox(theme_widget)
        # Two short options only: keep the picker compact instead of letting
        # the settings form stretch it across the full field width.
        self.combo_settings_theme.setFixedWidth(140)
        self.combo_settings_theme.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.combo_settings_theme.setAccessibleName("外观主题")
        self.combo_settings_theme.addItem("浅色", False)
        self.combo_settings_theme.addItem("深色", True)
        self.combo_settings_theme.setCurrentIndex(1 if _initial_dark() else 0)
        self.combo_settings_theme.currentIndexChanged.connect(
            lambda _idx: self._set_app_theme_from_settings(bool(self.combo_settings_theme.currentData()))
        )
        theme_row.addWidget(theme_label)
        theme_row.addWidget(self.combo_settings_theme)
        privacy_tab.layout().addWidget(theme_widget)
        privacy_actions = CommandBar()
        privacy_actions.set_actions(secondary_actions=[make_button("导出脱敏诊断包", variant="secondary")])
        privacy_actions.secondary_actions[0].clicked.connect(self._export_diagnostics_package)
        privacy_tab.layout().addWidget(privacy_actions)

        data_tab = build_info_page("数据与备份", "创建或恢复数据库备份，并查看本地数据位置。", "lbl_settings_data")
        self.btn_create_complete_backup = make_button("完整备份", variant="primary")
        self.btn_restore_complete_backup = make_button("恢复完整备份", variant="secondary")
        self.btn_restore_complete_backup.setProperty("tone", "danger")
        self.btn_restore_complete_backup.setToolTip("恢复备份会覆盖当前数据；操作前会自动保留安全副本")
        self.btn_create_complete_backup.clicked.connect(lambda: self._start_complete_backup("create"))
        self.btn_restore_complete_backup.clicked.connect(lambda: self._start_complete_backup("restore"))
        complete_actions = CommandBar()
        complete_actions.set_actions(primary_action=self.btn_create_complete_backup, secondary_actions=[self.btn_restore_complete_backup])
        complete_hint = QLabel("完整备份包含数据库、全部关联原件和证明材料，可用于换机恢复；不包含邮箱或AI凭据")
        complete_hint.setWordWrap(True)
        data_tab.layout().addWidget(complete_hint)
        data_tab.layout().addWidget(complete_actions)
        self.btn_create_database_backup = make_button("创建数据库备份", variant="secondary")
        self.btn_restore_database_backup = make_button("恢复数据库备份", variant="secondary")
        self.btn_open_database_backups = make_button("打开备份目录", variant="secondary")
        self.btn_open_exports_directory = make_button("打开导出目录", variant="secondary")
        self.btn_create_database_backup.clicked.connect(self._create_database_backup_from_settings)
        self.btn_restore_database_backup.clicked.connect(self._restore_database_backup_from_settings)
        self.btn_open_database_backups.clicked.connect(
            lambda: self._open_local_path(Path(self.db_path).parent / "backups")
        )
        self.btn_open_exports_directory.clicked.connect(self._open_exports_directory)
        self.data_more = MoreMenuButton(parent=data_tab)
        self.data_more.setToolTip("更多数据操作")
        self.data_more_menu = QMenu(self.data_more)
        self.data_more_menu.addAction("打开数据目录", lambda: self._open_local_path(Path(self.db_path).parent))
        self.data_more_menu.addAction("打开导出目录", self._open_exports_directory)
        self.data_more_menu.addSeparator()
        self.data_more_menu.addAction("导出脱敏诊断包", self._export_diagnostics_package)
        self.data_more.setMenu(self.data_more_menu)
        data_actions = CommandBar()
        data_actions.set_actions(
            primary_action=self.btn_create_database_backup,
            secondary_actions=[
                self.btn_restore_database_backup,
                self.btn_open_database_backups,
                self.btn_open_exports_directory,
            ],
            more_menu=self.data_more,
        )
        data_tab.layout().addWidget(data_actions)
        self.lbl_database_backup_scope = QLabel(
            "数据库备份只包含结构化记录（发票信息、审核状态、材料关联、报销组），"
            "不包含发票原件或证明材料文件。完整迁移/恢复请同时备份整个数据目录。"
        )
        self.lbl_database_backup_scope.setWordWrap(True)
        self.lbl_database_backup_scope.setProperty("class", "SectionHint")
        data_tab.layout().addWidget(self.lbl_database_backup_scope)

        about_tab = build_info_page("关于", "本地优先的个人报销工作台。", "lbl_settings_about")
        about_actions = CommandBar()
        about_actions.set_actions(
            secondary_actions=[make_button("复制诊断信息", variant="secondary")]
        )
        about_actions.secondary_actions[0].clicked.connect(self._copy_diagnostic_info)
        about_tab.layout().addWidget(about_actions)

        mailbox_tab = QWidget()
        mailbox_layout = QVBoxLayout(mailbox_tab)
        mailbox_layout.setContentsMargins(0, 0, 0, 0)
        mailbox_layout.setSpacing(10)

        mailbox_title_row = QHBoxLayout()
        mailbox_title_row.setContentsMargins(0, 0, 0, 0)
        mailbox_title_row.setSpacing(8)
        mailbox_title_row.addWidget(QLabel("邮箱账户"))
        mailbox_title_row.addStretch(1)
        self.btn_settings_mailbox_add = QToolButton(mailbox_tab)
        self.btn_settings_mailbox_add.setText("新增账号")
        self.btn_settings_mailbox_add.setProperty("variant", "secondary")
        self.btn_settings_mailbox_add.setPopupMode(QToolButton.InstantPopup)
        add_menu = QMenu(self.btn_settings_mailbox_add)
        for preset_id, provider_name in (
            ("qq", "QQ 邮箱"),
            ("netease_163", "163 邮箱"),
            ("gmail", "Gmail"),
            ("outlook", "Outlook"),
            ("custom", "自定义 IMAP"),
        ):
            add_menu.addAction(provider_name, lambda _checked=False, p=preset_id: self._open_add_mailbox_dialog(preset_id=p))
        self.btn_settings_mailbox_add.setMenu(add_menu)
        mailbox_title_row.addWidget(self.btn_settings_mailbox_add)
        mailbox_layout.addLayout(mailbox_title_row)

        mailbox_shell = QHBoxLayout()
        mailbox_shell.setContentsMargins(0, 0, 0, 0)
        mailbox_shell.setSpacing(16)
        self.settings_mailbox_shell = mailbox_shell

        # Saved Accounts List ONLY (Requirement 4)
        self.settings_mailbox_list = EntityList()
        self.settings_mailbox_list.setFixedWidth(280)
        self.settings_mailbox_list.setMinimumHeight(280)
        self.settings_mailbox_list.currentRowChanged.connect(lambda _row: self._on_settings_mailbox_selection_changed())
        mailbox_shell.addWidget(self.settings_mailbox_list, 0)

        # Read-Only Details Panel (Requirement 5 & 6)
        mailbox_editor = QWidget()
        self.settings_mailbox_editor = mailbox_editor
        mailbox_editor.setMinimumWidth(560)
        mailbox_editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        mailbox_editor_layout = QVBoxLayout(mailbox_editor)
        mailbox_editor_layout.setContentsMargins(0, 0, 0, 0)
        mailbox_editor_layout.setSpacing(8)

        # ── Action buttons (defined early, added to layout at the bottom) ──
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        self.mailbox_action_footer_layout = action_row
        self.btn_settings_mailbox_edit_config = make_button("编辑", variant="secondary")
        self.btn_settings_mailbox_edit_config.clicked.connect(self._open_edit_mailbox_dialog)

        self.btn_settings_mailbox_add_credential = make_button("补授权码", variant="secondary")
        self.btn_settings_mailbox_add_credential.clicked.connect(self._add_mailbox_credential_dialog)

        self.btn_settings_mailbox_test = make_button("测试连接", variant="secondary")
        self.btn_settings_mailbox_test.clicked.connect(self._test_settings_mailbox_connection)
        self.btn_settings_mailbox_scan = make_button("立即扫描", variant="secondary")
        self.btn_settings_mailbox_scan.clicked.connect(self._scan_settings_mailbox_now)
        self.btn_settings_mailbox_toggle = make_button("停用", variant="secondary")
        self.btn_settings_mailbox_toggle.setParent(mailbox_editor)
        self.btn_settings_mailbox_toggle.setVisible(False)
        self.btn_settings_mailbox_toggle.clicked.connect(self._toggle_settings_mailbox_enabled)

        self.btn_settings_mailbox_delete = make_button("删除", variant="danger")
        self.btn_settings_mailbox_delete.setParent(mailbox_editor)
        self.btn_settings_mailbox_delete.setVisible(False)
        self.btn_settings_mailbox_delete.clicked.connect(self._delete_settings_mailbox)

        action_row.addWidget(self.btn_settings_mailbox_add_credential)
        action_row.addWidget(self.btn_settings_mailbox_test)
        action_row.addWidget(self.btn_settings_mailbox_scan)
        action_row.addWidget(self.btn_settings_mailbox_edit_config)
        action_row.addWidget(self.btn_settings_mailbox_toggle)
        self.settings_mailbox_more = MoreMenuButton(parent=mailbox_editor)
        self.settings_mailbox_more.setToolTip("更多账号操作")
        self.settings_mailbox_more_menu = QMenu(self.settings_mailbox_more)
        self.settings_mailbox_more_update_credential = self.settings_mailbox_more_menu.addAction("更新授权码", self._add_mailbox_credential_dialog)
        self.settings_mailbox_more_menu.addSeparator()
        self.settings_mailbox_more_toggle = self.settings_mailbox_more_menu.addAction(self.btn_settings_mailbox_toggle.text(), self._toggle_settings_mailbox_enabled)
        self.settings_mailbox_more_menu.addSeparator()
        self.settings_mailbox_more_delete = self.settings_mailbox_more_menu.addAction("删除", self._delete_settings_mailbox)
        self.settings_mailbox_more.setMenu(self.settings_mailbox_more_menu)
        action_row.addWidget(self.settings_mailbox_more)
        action_row.addStretch(1)

        # ── Single detail surface: sections are headings + field rows, not nested cards ──
        self.mailbox_detail_surface = QFrame(mailbox_editor)
        self.mailbox_detail_surface.setObjectName("MailboxDetailSurface")
        self.mailbox_detail_surface.setProperty("class", "MailboxDetailSurface")
        surface_layout = QVBoxLayout(self.mailbox_detail_surface)
        surface_layout.setContentsMargins(16, 14, 16, 14)
        surface_layout.setSpacing(10)

        def add_detail_section(title: str, rows: list[tuple[str, QWidget]]):
            if surface_layout.count():
                divider = QFrame(self.mailbox_detail_surface)
                divider.setFrameShape(QFrame.HLine)
                divider.setProperty("class", "SectionDivider")
                surface_layout.addWidget(divider)
            heading = QLabel(title, self.mailbox_detail_surface)
            heading.setProperty("class", "SectionTitle")
            surface_layout.addWidget(heading)
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            form.setSpacing(8)
            form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for key, value in rows:
                form.addRow(key, value)
                label = form.labelForField(value)
                if label is not None:
                    label.setMinimumWidth(104)
                    label.setProperty("class", "DetailFieldKey")
            surface_layout.addLayout(form)

        self.mailbox_detail_surface_layout = surface_layout

        # Account header
        self.lbl_detail_header_name = ElidedTextLabel("未选择邮箱账号", self.mailbox_detail_surface)
        self.lbl_detail_header_email = ElidedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_header_status = QLabel("未配置", self.mailbox_detail_surface)
        for label in (self.lbl_detail_header_name, self.lbl_detail_header_email):
            label.setToolTip(label.text())
        header_layout = QVBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(2)
        header_layout.addWidget(self.lbl_detail_header_name)
        header_layout.addWidget(self.lbl_detail_header_email)
        header_layout.addWidget(self.lbl_detail_header_status)
        surface_layout.addLayout(header_layout)

        self.lbl_detail_name = ElidedTextLabel("未选择邮箱账号", self.mailbox_detail_surface)
        # ElidedTextLabel for long names/addresses/server strings that must not wrap
        self.lbl_detail_email = ElidedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_server = ElidedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_port_security = ElidedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_is_default = QLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_credential_status = QLabel("未配置", self.mailbox_detail_surface)
        self.lbl_detail_scan_folder = MiddleElidedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_scan_range = WrappedTextLabel("—", self.mailbox_detail_surface)
        self.lbl_detail_attachment_types = ElidedTextLabel(
            "PDF / OFD / XML / 图片 / ZIP", self.mailbox_detail_surface
        )
        self.lbl_detail_scan_rule = self.lbl_detail_scan_range  # compatibility alias
        for label in (
            self.lbl_detail_is_default,
            self.lbl_detail_credential_status,
            self.lbl_detail_scan_rule,
        ):
            label.setWordWrap(True)
            label.setObjectName("MailboxDetailValue")
        for label in (self.lbl_detail_name, self.lbl_detail_email, self.lbl_detail_server):
            label.setObjectName("MailboxDetailValue")
        add_detail_section("基本信息", [("邮箱名称", self.lbl_detail_name), ("邮箱地址", self.lbl_detail_email), ("默认账号", self.lbl_detail_is_default)])
        add_detail_section("连接与授权", [("IMAP", self.lbl_detail_server), ("端口与安全", self.lbl_detail_port_security), ("授权状态", self.lbl_detail_credential_status)])
        add_detail_section("扫描规则", [("文件夹", self.lbl_detail_scan_folder), ("时间范围", self.lbl_detail_scan_range), ("附件类型", self.lbl_detail_attachment_types)])
        # Status labels: value-only, no repeated field-name prefix
        self.lbl_settings_mailbox_test_status = QLabel("尚未执行")
        self.lbl_settings_mailbox_test_status.setTextFormat(Qt.PlainText)
        self.lbl_settings_mailbox_test_status.setWordWrap(True)
        self.lbl_settings_mailbox_test_status.setStyleSheet("color: #667085; font-size: 12px;")
        self.lbl_settings_mailbox_scan_result = QLabel("暂无记录")
        self.lbl_settings_mailbox_scan_result.setWordWrap(True)
        self.lbl_settings_mailbox_scan_result.setStyleSheet("color: #667085; font-size: 12px;")
        self.lbl_settings_mailbox_empty = QLabel("尚未配置任何邮箱账号")
        self.lbl_settings_mailbox_empty.setStyleSheet("color: #667085; font-size: 12px;")
        self.settings_mailbox_empty_state = EmptyStateCard(
            "还没有邮箱账号",
            "添加一个邮箱账号后即可扫描发票。",
        )
        self.settings_mailbox_empty_state.setVisible(False)
        self.lbl_settings_mailbox_empty.setVisible(False)
        add_detail_section("最近运行", [("连接测试", self.lbl_settings_mailbox_test_status), ("最近扫描", self.lbl_settings_mailbox_scan_result)])
        mailbox_editor_layout.addWidget(self.lbl_settings_mailbox_empty)
        mailbox_editor_layout.addWidget(self.settings_mailbox_empty_state)
        mailbox_editor_layout.addWidget(self.mailbox_detail_surface, 1)
        # ── Action footer: placed after all detail sections ──
        mailbox_editor_layout.addLayout(action_row)
        mailbox_shell.addWidget(mailbox_editor, 1)
        mailbox_layout.addLayout(mailbox_shell, 1)

        ai_tab = QWidget()
        ai_layout = QVBoxLayout(ai_tab)
        ai_layout.setContentsMargins(0, 0, 0, 0)
        ai_layout.setSpacing(10)
        # One active profile is supported today. Keep the list only as a hidden
        # compatibility data source, never as a second visible surface.
        self.settings_ai_profile_list = EntityList(ai_tab)
        self.settings_ai_profile_list.setVisible(False)
        self.settings_ai_profile_list.currentRowChanged.connect(lambda _row: self._on_settings_ai_profile_selection_changed())
        ai_editor = QWidget()
        ai_editor_layout = QVBoxLayout(ai_editor)
        ai_editor_layout.setContentsMargins(0, 0, 0, 0)
        ai_editor_layout.setSpacing(8)
        self.settings_ai_detail_panel = ReadOnlyDetailPanel(
            "AI 配置详情",
            hint="默认只读展示 AI 服务、模型、Key 健康和会话状态；编辑配置统一进入单任务弹窗。",
        )
        self.lbl_settings_ai_provider = self.settings_ai_detail_panel.add_row("AI 服务", "—")
        self.lbl_settings_ai_model = self.settings_ai_detail_panel.add_row("模型", "—")
        self.lbl_settings_ai_enabled = self.settings_ai_detail_panel.add_row("启用状态", "未启用")
        self.lbl_settings_ai_session_state = self.settings_ai_detail_panel.add_row("会话状态", "无可用会话")
        self.lbl_settings_ai_key_status = self.settings_ai_detail_panel.add_row("Key 来源", "API Key 状态：未配置")
        self.lbl_settings_ai_validation_status = self.settings_ai_detail_panel.add_row("最近校验", "尚未校验本地配置")
        self.lbl_settings_ai_send_boundary = self.settings_ai_detail_panel.add_row(
            "隐私边界",
            "仅发送 UID、固定分类关键词和发件类型，不发送原始主题、地址、正文或附件。",
        )
        self.lbl_settings_ai_log_redaction = self.settings_ai_detail_panel.add_row(
            "日志脱敏",
            "Key 与授权码不会写入 config.json，也不会原样出现在日志。",
        )
        ai_editor_layout.addWidget(self.settings_ai_detail_panel)
        ai_btn_row = QHBoxLayout()
        ai_btn_row.setContentsMargins(0, 0, 0, 0)
        ai_btn_row.setSpacing(8)
        self.btn_settings_ai_edit = make_button("编辑配置", variant="secondary")
        self.btn_settings_ai_edit.clicked.connect(self._open_edit_ai_profile_dialog)
        self.btn_settings_ai_configure_key = make_button("更新 Key", variant="secondary")
        self.btn_settings_ai_configure_key.clicked.connect(self._configure_settings_ai_key)
        self.btn_settings_ai_test = make_button("校验配置", variant="secondary")
        self.btn_settings_ai_test.setToolTip("仅校验本地 AI 服务、模型和 API Key 配置；远端连接将在首次使用时确认。")
        self.btn_settings_ai_test.clicked.connect(self._validate_settings_ai_configuration)
        self.btn_settings_ai_clear_key = make_button("清除 Key", variant="secondary")
        self.btn_settings_ai_clear_key.setParent(ai_editor)
        self.btn_settings_ai_clear_key.setVisible(False)
        self.btn_settings_ai_clear_key.clicked.connect(self._clear_settings_ai_key)
        self.btn_settings_ai_restore_session = make_button("恢复会话", variant="secondary")
        self.btn_settings_ai_restore_session.setParent(ai_editor)
        self.btn_settings_ai_restore_session.setVisible(False)
        self.btn_settings_ai_restore_session.clicked.connect(self._restore_settings_ai_session)
        ai_btn_row.addWidget(self.btn_settings_ai_edit)
        ai_btn_row.addWidget(self.btn_settings_ai_configure_key)
        ai_btn_row.addWidget(self.btn_settings_ai_test)
        self.settings_ai_more = MoreMenuButton(parent=ai_editor)
        self.settings_ai_more.setToolTip("更多 AI 操作")
        self.settings_ai_more_menu = QMenu(self.settings_ai_more)
        self.settings_ai_more_menu.addAction("恢复会话", self._restore_settings_ai_session)
        self.settings_ai_more_menu.addAction("暂停当前会话", self._pause_settings_ai_session)
        self.settings_ai_more_menu.addAction("禁用 AI", self._disable_settings_ai)
        self.settings_ai_more_menu.addSeparator()
        self.settings_ai_more_menu.addAction("清除 Key", self._clear_settings_ai_key)
        self.settings_ai_more.setMenu(self.settings_ai_more_menu)
        ai_btn_row.addWidget(self.settings_ai_more)
        ai_btn_row.addStretch(1)
        ai_editor_layout.addLayout(ai_btn_row)
        self.lbl_settings_ai_failure_status = QLabel("失败状态：暂无异常")
        self.lbl_settings_ai_failure_status.setWordWrap(True)
        self.lbl_settings_ai_failure_status.setStyleSheet("color: #667085; font-size: 12px;")
        self.settings_ai_empty_state = EmptyStateCard(
            "尚未配置 AI 服务",
            "添加 AI 服务后，可查看提取与分类状态。",
        )
        self.settings_ai_empty_state.setVisible(False)
        ai_editor_layout.addWidget(self.lbl_settings_ai_failure_status)
        ai_editor_layout.addWidget(self.settings_ai_empty_state)
        ai_layout.addWidget(ai_editor)
        ai_layout.addStretch(1)

        self.settings_tabs.addTab(mailbox_tab, "邮箱账户")
        self.settings_tabs.addTab(ai_tab, "AI 配置")
        self.settings_tabs.addTab(runtime_tab, "运行状态")
        self.settings_tabs.addTab(privacy_tab, "安全与隐私")
        self.settings_tabs.addTab(data_tab, "数据与备份")
        self.settings_tabs.addTab(about_tab, "关于")

        self.settings_mode_bar = QHBoxLayout()
        self.settings_mode_bar.setContentsMargins(0, 0, 0, 0)
        self.settings_mode_bar.setSpacing(8)
        self.btn_settings_common_mode = make_button("常用设置", variant="primary")
        self.btn_settings_advanced_mode = make_button("高级设置", variant="secondary")
        for button in (self.btn_settings_common_mode, self.btn_settings_advanced_mode):
            button.setCheckable(True)
            button.setAutoExclusive(True)
        self.settings_mode_group = QButtonGroup(page)
        self.settings_mode_group.setExclusive(True)
        self.settings_mode_group.addButton(self.btn_settings_common_mode, 0)
        self.settings_mode_group.addButton(self.btn_settings_advanced_mode, 1)
        self.btn_settings_common_mode.setChecked(True)
        self.btn_settings_common_mode.clicked.connect(lambda: self._set_settings_mode("common"))
        self.btn_settings_advanced_mode.clicked.connect(lambda: self._set_settings_mode("advanced"))
        self.settings_mode_segment = QWidget(page)
        self.settings_mode_segment.setObjectName("SettingsModeSegment")
        segment_layout = QHBoxLayout(self.settings_mode_segment)
        segment_layout.setContentsMargins(2, 2, 2, 2)
        segment_layout.setSpacing(2)
        for button in (self.btn_settings_common_mode, self.btn_settings_advanced_mode):
            button.setProperty("variant", None)
            button.setProperty("class", "SegmentItem")
            button.setFixedHeight(30)
            button.setMinimumWidth(96)
            segment_layout.addWidget(button)
        self.settings_mode_bar.addWidget(self.settings_mode_segment)
        self.settings_mode_bar.addStretch(1)
        self.settings_mode_hint = QLabel(
            "抬头税号、导出目录和邮箱状态可在常用设置中快速查看。",
            page,
        )
        self.settings_mode_hint.setProperty("class", "SectionHint")
        self.settings_mode_hint.setWordWrap(True)
        # The explanation belongs to the page header, not a floating sentence
        # next to the mode switch (review P1-6).
        self.settings_mode_hint.hide()
        layout.addLayout(self.settings_mode_bar)

        self.settings_mode_stack = QStackedWidget(page)
        self.settings_mode_stack.setObjectName("SettingsModeStack")

        common_scroll = QScrollArea(self.settings_mode_stack)
        common_scroll.setObjectName("SettingsScroll")
        common_scroll.setWidgetResizable(True)
        common_scroll.setFrameShape(QFrame.NoFrame)
        common_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.settings_common_widget = CommonSettingsPage()
        self.settings_common_widget.edit_profile_requested.connect(self._edit_common_company_profile)
        self.settings_common_widget.choose_export_directory_requested.connect(
            self._choose_common_export_directory
        )
        self.settings_common_widget.open_export_directory_requested.connect(self._open_exports_directory)
        self.settings_common_widget.manage_mailbox_requested.connect(self._open_advanced_mailbox_settings)
        self.lbl_common_profile_name = self.settings_common_widget.lbl_profile_name
        self.lbl_common_profile_tax_id = self.settings_common_widget.lbl_profile_tax_id
        self.lbl_common_export_path = self.settings_common_widget.lbl_export_path
        self.lbl_common_mailbox_status = self.settings_common_widget.lbl_mailbox_status
        self.btn_common_profile_edit = self.settings_common_widget.btn_profile_edit
        self.btn_common_export_choose = self.settings_common_widget.btn_export_choose
        self.btn_common_export_open = self.settings_common_widget.btn_export_open
        self.btn_common_mailbox_manage = self.settings_common_widget.btn_mailbox_manage
        # Keep the common-settings column readable on wide monitors: a single
        # 760px column centered inside the scroll area (review P1-6).
        self.settings_common_widget.setMaximumWidth(760)
        common_host = QWidget(common_scroll)
        common_host_layout = QHBoxLayout(common_host)
        common_host_layout.setContentsMargins(0, 0, 0, 0)
        common_host_layout.addStretch(1)
        common_host_layout.addWidget(self.settings_common_widget, 8)
        common_host_layout.addStretch(1)
        common_scroll.setWidget(common_host)
        self.settings_common_page = common_scroll
        self.settings_mode_stack.addWidget(common_scroll)

        advanced_page = QWidget(self.settings_mode_stack)
        advanced_layout = QHBoxLayout(advanced_page)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.addStretch(0)
        advanced_layout.addWidget(self.settings_tabs, 1)
        advanced_layout.addStretch(0)
        self.settings_advanced_page = advanced_page
        self.settings_mode_stack.addWidget(advanced_page)
        layout.addWidget(self.settings_mode_stack, 1)

        # Preserve the original six-tab navigation API for legacy routes and tests.
        self.settings_tabs.setMaximumWidth(1120)
        # P1-5: remove the visible 常用/高级 mode layer. The settings surface is
        # one panel whose left nav already exposes seven sections (six tabs +
        # 开票信息). The legacy mode page stays hidden for old numeric routes.
        self.settings_mode_stack.setCurrentIndex(1)
        self.settings_mode_segment.hide()
        self.settings_mode_hint.hide()
        self.settings_tabs.setCurrentIndex(0)
        self._refresh_settings_page()
        return page

    def _ledger_secondary_qcolor(self) -> QColor:
        """Resolve the invoice-number foreground for the currently active theme."""
        from .dark_mode import dark_active, dark_stylesheet

        secondary = DESIGN_V1_COLORS["muted"]
        return QColor(dark_stylesheet(secondary) if dark_active() else secondary)

    def _set_app_theme_from_settings(self, dark: bool) -> None:
        """Apply the 外观 setting immediately and persist it for next launch."""
        from .dark_mode import set_app_theme
        from .workbench_settings import sync_workbench_settings, workbench_settings

        set_app_theme(QApplication.instance(), bool(dark))
        # Semantic SVG icons bake their stroke color; swap every provider-owned
        # widget/action/header icon to the newly active palette immediately.
        IconProvider.refresh_theme_icons(QApplication.instance())
        settings = workbench_settings()
        settings.setValue("theme/dark", bool(dark))
        sync_workbench_settings(settings)
        # Invoice numbers carry an explicit foreground brush; refresh those
        # brushes so the visible table follows the runtime theme switch.
        self._ledger_secondary_color = self._ledger_secondary_qcolor()
        table = getattr(self, "table", None)
        if table is not None:
            for row in range(table.rowCount()):
                item = table.item(row, 5)
                if item is not None and item.text():
                    item.setForeground(self._ledger_secondary_color)
            table.viewport().update()

    def _set_settings_mode(self, mode: str) -> None:
        if not hasattr(self, "settings_mode_stack"):
            return
        advanced = mode == "advanced"
        self.settings_mode_stack.setCurrentIndex(1 if advanced else 0)
        self.btn_settings_advanced_mode.setChecked(advanced)
        self.btn_settings_common_mode.setChecked(not advanced)
        for button in (self.btn_settings_advanced_mode, self.btn_settings_common_mode):
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()
        self.settings_mode_hint.setText(
            "技术参数与维护操作集中在高级设置中。"
            if advanced
            else "抬头税号、导出目录和邮箱状态可在常用设置中快速查看。"
        )

    def _edit_common_company_profile(self) -> None:
        dialog = CompanyTaxProfileDialog(
            (getattr(self, "config", {}) or {}).get("reimbursement", {}),
            self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            save_company_tax_profile(self, dialog.values())
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"无法保存公司开票信息：{exc}")
            return
        refresh_company_tax_profile_status(self)
        self._refresh_settings_page()
        self.statusBar().showMessage("报销抬头与税号已保存到本机。", 5000)

    def _choose_common_export_directory(self) -> None:
        current = getattr(self, "_export_dir", None) or resolve_export_directory(self.config)
        selected = QFileDialog.getExistingDirectory(
            self,
            "选择报销单导出目录",
            str(current),
        )
        if not selected:
            return
        target = Path(selected).expanduser()
        if not target.is_dir():
            QMessageBox.warning(self, "目录不可用", "请选择一个已存在的文件夹。")
            return
        cfg = deepcopy(getattr(self, "config", {}) or {})
        export_cfg = dict(cfg.get("export") or {})
        export_cfg["output_dir"] = str(target)
        cfg["export"] = export_cfg
        try:
            save_config(cfg)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"无法保存导出目录：{exc}")
            return
        self.config = deepcopy(cfg)
        self._desktop_settings_cfg = deepcopy(cfg)
        self._export_dir = target
        self._refresh_settings_page()
        if hasattr(self, "export_group_list"):
            self._refresh_export_page()
        self.statusBar().showMessage("报销单导出目录已更新。", 5000)

    def _open_advanced_mailbox_settings(self) -> None:
        self._set_settings_mode("advanced")
        self.settings_tabs.setCurrentIndex(0)

    def _refresh_common_settings_page(self) -> None:
        if not hasattr(self, "lbl_common_profile_name"):
            return
        reimbursement = (getattr(self, "config", {}) or {}).get("reimbursement", {})
        self.settings_common_widget.set_company_profile(
            reimbursement.get("buyer_name") or "未设置",
            reimbursement.get("buyer_tax_id") or "未设置",
        )
        export_dir = getattr(self, "_export_dir", None) or resolve_export_directory(self.config)
        self.settings_common_widget.set_export_directory(str(export_dir))
        accounts = self._mailbox_accounts_for_settings()
        enabled = [account for account in accounts if account.get("enabled", True)]
        from ..credentials import has_auth_code
        missing_auth = sum(
            1 for account in enabled
            if not has_auth_code(str(account.get("address") or ""))
        )
        if not enabled:
            message = "尚未配置启用的邮箱账户"
        else:
            message = f"{len(enabled)} 个启用账号"
            if missing_auth:
                message += f"，{missing_auth} 个待补授权码"
        self.settings_common_widget.set_mailbox_status(message)

    def _clear_log_text(self):
        if hasattr(self, "txt_log") and self.txt_log is not None:
            self.txt_log.clear()

    def _set_export_preflight_pending(self, claim_id=None) -> None:
        if claim_id is not None and hasattr(self, "combo_claims") and self._current_page_key() == "export":
            idx = self.combo_claims.findData(claim_id)
            if idx >= 0 and self.combo_claims.currentIndex() != idx:
                self.combo_claims.setCurrentIndex(idx)
        if claim_id is not None and hasattr(self, "export_invoice_list"):
            # The previous group's rows must not remain clickable while the
            # newly selected group is still being inspected in the background.
            self.export_invoice_list.clear()
            self.lbl_export_invoice_meta.setText("正在检查所选报销组的原件与材料…")
        self._export_issue_ids = {}
        self._sync_export_issue_buttons()
        self._export_check_results = {}
        self._sync_export_check_visibility()
        for row in (getattr(self, "export_check_approved", None), getattr(self, "export_check_pending", None)):
            if row is not None:
                row.set_value("检查中…", None)
        for row in (self.export_check_missing_attach, self.export_check_missing_amount,
                    self.export_check_invalid_amount, self.export_check_missing_extra,
                    self.export_check_unavailable_extra):
            row.set_value("检查中…", None)
        self.export_summary_strip.set_metric("ready", "检查中…")
        self.lbl_export_action_hint.setText("正在后台检查报销组原件和材料…")
        self.btn_run_export_page.setEnabled(False)
        self.btn_mark_claim_reimbursed.setEnabled(False)

    def _sync_export_check_visibility(self, _checked=False) -> None:
        """Collapse only confirmed successes; blockers and unknowns stay visible."""
        button = getattr(self, "btn_export_passed_checks", None)
        if button is None:
            return
        results = getattr(self, "_export_check_results", {})
        passed_count = sum(results.values())
        expanded = button.isChecked()
        button.setVisible(passed_count > 0)
        button.setText(f"已通过的检查（{passed_count} 项）")
        button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        button.setAccessibleName(
            f"{'收起' if expanded else '展开'}已通过的检查（{passed_count} 项）"
        )
        for row in (self.export_check_missing_attach, self.export_check_missing_amount,
                    self.export_check_invalid_amount, self.export_check_missing_extra,
                    self.export_check_unavailable_extra):
            row.setVisible(expanded or not results.get(row, False))

    def _sync_export_claim_selection(self) -> None:
        self._export_check_results = {}
        self._sync_export_check_visibility()
        if getattr(self, "_export_material_snapshot", None) is not None:
            self._sync_export_claim_selection_snapshot()
            return
        self._export_material_snapshot = {}
        self._export_duplicate_snapshot = None
        try:
            current = self.export_group_list.currentItem() if hasattr(self, "export_group_list") else None
            claim_id = current.data(Qt.UserRole) if current is not None else None
            if claim_id is not None and getattr(self.db, "is_open", False):
                rows = self.db.get_claim_invoices(claim_id)
                inspected = self._page_materials(rows, "export", defer=True, refresh="selection")
                if inspected is None:
                    self._set_export_preflight_pending(claim_id)
                    return
                self._export_material_snapshot[claim_id] = (rows, {int(row["id"]): value for row, value in zip(rows, inspected)})
            self._sync_export_claim_selection_snapshot()
        finally:
            self._export_material_snapshot = None
            self._export_duplicate_snapshot = None

    def _sync_export_claim_selection_snapshot(self) -> None:
        if not hasattr(self, "export_group_list"):
            return
        if not getattr(self, "db", None) or not getattr(self.db, "is_open", False):
            return
        current_item = self.export_group_list.currentItem()
        claim_id = current_item.data(Qt.UserRole) if current_item is not None else None
        if claim_id is None:
            self._export_issue_ids = {}
            self._sync_export_issue_buttons()
            self.export_summary_strip.set_metric("ready", "待检查")
            # Reset ChecklistRows to neutral
            if hasattr(self, "export_check_approved"):
                self.export_check_approved.set_value("—", None)
                self.export_check_pending.set_value("—", None)
                self.export_check_missing_attach.set_value("—", None)
                self.export_check_missing_amount.set_value("—", None)
                self.export_check_invalid_amount.set_value("—", None)
                self.export_check_missing_extra.set_value("—", None)
                self.export_check_unavailable_extra.set_value("—", None)
                self.export_check_dir.set_value("—", None)
            if hasattr(self, "lbl_export_action_hint"):
                self.lbl_export_action_hint.setText("先选左侧报销组，再确认组内发票和完整性检查")
            if hasattr(self, "export_invoice_list"):
                self.export_invoice_list.clear()
                self.lbl_export_invoice_meta.setText("当前未选择报销组")
            self.btn_run_export_page.setEnabled(False)
            if hasattr(self, "btn_mark_claim_reimbursed"):
                self.btn_mark_claim_reimbursed.setEnabled(False)
            if hasattr(self, "btn_edit_claim_reason"):
                self.btn_edit_claim_reason.setEnabled(False)
            if hasattr(self, "btn_export_choose_invoices"):
                self.btn_export_choose_invoices.setEnabled(False)
            return
        if hasattr(self, "combo_claims") and self._current_page_key() == "export":
            idx = self.combo_claims.findData(claim_id)
            if idx >= 0 and self.combo_claims.currentIndex() != idx:
                self.combo_claims.setCurrentIndex(idx)
        stats = self._claim_export_preflight_stats(claim_id)
        include_pending = bool(self.export_scope.currentData())
        approved_stats = self._claim_export_preflight_stats(
            claim_id, include_to_review=include_pending,
        )
        selected_stats = approved_stats
        snapshot = getattr(self, "_export_material_snapshot", None)
        invoices = snapshot[claim_id][0] if snapshot is not None and claim_id in snapshot else self.db.get_claim_invoices(claim_id)
        claim = self.db.get_claim_group(claim_id) or {}
        claim_status = str(claim.get("status") or "draft")
        selection_trace = self._performance_probe.begin("export_selection", item_count=len(invoices))
        if hasattr(self, "export_invoice_list"):
            from ..claim_export import inspect_extra_material, inspect_original_attachment, invoice_export_issues
            from ..financial_validation import check_tax_balance
            from ..tax_id_validation import check_tax_id
            from ..reimbursement import normalize_tax_id, _norm_text, get_date_warning
            from .selection_surfaces import INVOICE_ROW_ROLE

            old_ids = [self.export_invoice_list.item(i).data(Qt.UserRole) for i in range(self.export_invoice_list.count())]
            if old_ids != [inv["id"] for inv in invoices]:
                self.export_invoice_list.clear()
            self._export_issue_ids = {key: [] for key in (*self.export_fix_buttons, "business")}
            decisions = getattr(self, "_export_duplicate_snapshot", None) or self.db.duplicate_review_snapshot()
            for row_index, inv in enumerate(invoices):
                status = self._get_invoice_review_status_chinese(inv)
                number = str(inv.get("invoice_number") or "无票号").strip()
                seller = str(inv.get("seller_name") or "未知销售方").strip()
                amount = format_currency_amount(inv.get("total_amount"), inv.get("currency"))
                # Surface the per-invoice blocker next to the row so the worker
                # can tell which record to fix instead of only seeing a count.
                # Uses the same inspection helpers as the completeness checklist.
                row_blockers = []
                row_warnings = []
                invoice_status = inv.get("review_status") or TO_REVIEW
                in_scope = (invoice_status in ({APPROVED, TO_REVIEW} if include_pending else {APPROVED})) and not is_pending_evidence_invoice(inv)

                snapshot = getattr(self, "_export_material_snapshot", None)
                cached = snapshot.get(claim_id, ([], {}))[1].get(int(inv["id"])) if snapshot is not None else None
                attachment_available = cached["attachment_available"] if cached is not None else inspect_original_attachment(inv, RUNTIME_DIR)["available"]
                material = cached if cached is not None else inspect_extra_material(inv, RUNTIME_DIR)
                issues = invoice_export_issues(inv, self.config, confirmed_duplicate=inv["id"] in decisions["duplicate"])

                if in_scope:
                    if not attachment_available:
                        row_blockers.append("缺原件")
                    for key, message in issues.items():
                        if key == "tax_balance":
                            balance = check_tax_balance(inv)
                            row_blockers.append(balance.message if balance.message else "价税不平")
                        elif key == "buyer_tax":
                            actual_tax = normalize_tax_id(inv.get("buyer_tax_id"))
                            if not actual_tax:
                                row_blockers.append("购方税号待核对")
                            else:
                                row_blockers.append("税号与默认主体不符")
                        elif key == "missing_amount":
                            row_blockers.append("缺金额")
                        elif key == "invalid_amount":
                            row_blockers.append("金额无效")
                        elif key == "confirmed_duplicate":
                            row_blockers.append("已确认重复")
                        elif key == "tax_id":
                            id_check = check_tax_id(inv.get("buyer_tax_id"), inv.get("buyer_tax_id_type", "unknown"))
                            row_blockers.append(id_check.message if id_check.message else "税号无效")
                        else:
                            row_blockers.append(message.removeprefix("导出已阻断："))
                    if material["missing_extra"]:
                        row_blockers.append("缺补充材料")
                    elif material["unavailable_extra"]:
                        row_blockers.append("材料不可用")

                    reimb_cfg = (self.config or {}).get("reimbursement", self.config or {})
                    if reimb_cfg.get("strict_buyer_check", False):
                        expected_buyer = str(reimb_cfg.get("buyer_name") or "").strip()
                        actual_buyer = str(inv.get("buyer_name") or "").strip()
                        if not actual_buyer:
                            row_warnings.append("购买方抬头缺失")
                        elif expected_buyer and _norm_text(actual_buyer) != _norm_text(expected_buyer):
                            row_warnings.append("购买方抬头不符")
                    d_warn = get_date_warning(inv)
                    if d_warn:
                        row_warnings.append(d_warn)

                if not is_pending_evidence_invoice(inv):
                    if invoice_status == TO_REVIEW:
                        self._export_issue_ids["pending"].append(inv["id"])
                    if in_scope:
                        flags = {"missing_attachment": not attachment_available,
                                 "missing_extra": material["missing_extra"],
                                 "unavailable_extra": material["unavailable_extra"],
                                 "missing_amount": "missing_amount" in issues,
                                 "invalid_amount": "invalid_amount" in issues,
                                 "business": bool(set(issues) - {"missing_amount", "invalid_amount"})}
                        for key, problem in flags.items():
                            if problem:
                                self._export_issue_ids[key].append(inv["id"])

                row_issues = row_blockers + row_warnings
                suffix = f"  注意 {'、'.join(row_issues)}" if row_issues else ""
                subtitle = f"需处理：{'、'.join(row_issues)} · {number}" if row_issues else number
                text = f"{status} · {seller} · {amount} · {number}{suffix}"
                if row_index >= self.export_invoice_list.count():
                    self.export_invoice_list.addItem("")
                item = self.export_invoice_list.item(row_index)
                payload = {
                    "title": seller, "subtitle": f"{status} · {subtitle}",
                    "amount": amount, "attention": bool(row_issues),
                }
                if item.text() != text or item.data(INVOICE_ROW_ROLE) != payload:
                    item.setText(text)
                    item.setData(Qt.UserRole, inv["id"])
                    item.setData(INVOICE_ROW_ROLE, payload)
                    item.setToolTip(text)
            self.lbl_export_invoice_meta.setText(
                f"当前报销组共 {len(invoices)} 张记录，其中已通过 {stats.get(APPROVED, 0)} 张，待处理 {stats.get(TO_REVIEW, 0)} 张。"
            )
            self._sync_export_issue_buttons()
            if selection_trace is not None:
                selection_trace.mark("invoice_rows")

        approved_cnt = int(stats.get(APPROVED, 0) or 0)
        pending_cnt = int(stats.get(TO_REVIEW, 0) or 0)
        missing_attach = int(selected_stats.get("missing_attachment", 0) or 0)
        missing_amount = int(selected_stats.get("missing_amount", 0) or 0)
        invalid_amount = int(selected_stats.get("invalid_amount", 0) or 0)
        missing_extra = int(selected_stats.get("missing_extra", 0) or 0)
        unavailable_extra = int(selected_stats.get("unavailable_extra", 0) or 0)

        # Export directory check
        export_dir = getattr(self, "_export_dir", None) or resolve_export_directory(self.config)
        dir_ok = True

        from ..claim_export import export_preflight_blockers
        blockers = export_preflight_blockers(selected_stats)
        if int(selected_stats.get(APPROVED, 0) or 0) + (int(selected_stats.get(TO_REVIEW, 0) or 0) if include_pending else 0) <= 0:
            blockers.append("所选范围没有发票")

        is_ready = not blockers and dir_ok

        # Update ChecklistRows
        if hasattr(self, "export_check_approved"):
            # Red ✗ when the selected scope is empty (the actual blocker),
            # not a neutral dot that reads as informational.
            scope_count = approved_cnt + (pending_cnt if include_pending else 0)
            self.export_check_approved.set_value(
            f"{approved_cnt} 张", ok=scope_count > 0
        )
            self.export_check_pending.set_value(f"{pending_cnt} 张（{'包含' if include_pending else '不导出'}）", ok=None)
            self.export_check_missing_attach.set_value(
                "无" if missing_attach == 0 else f"{missing_attach} 张",
                ok=missing_attach == 0,
            )
            self.export_check_missing_amount.set_value(
                "无" if missing_amount == 0 else f"{missing_amount} 张",
                ok=missing_amount == 0,
            )
            self.export_check_invalid_amount.set_value(
                "无" if invalid_amount == 0 else f"{invalid_amount} 张",
                ok=invalid_amount == 0,
            )
            self.export_check_missing_extra.set_value(
                "无" if missing_extra == 0 else f"{missing_extra} 张",
                ok=missing_extra == 0,
            )
            self.export_check_unavailable_extra.set_value(
                "无" if unavailable_extra == 0 else f"{unavailable_extra} 张",
                ok=unavailable_extra == 0,
            )
            if dir_ok:
                self.export_check_dir.set_value("已设置（导出时验证）", state="muted")
                self.export_check_dir.lbl_value.setToolTip(str(export_dir))
            else:
                self.export_check_dir.set_value("未设置", state="warning")
                self.export_check_dir.lbl_value.setToolTip("")
            self._export_check_results = {
                self.export_check_missing_attach: missing_attach == 0,
                self.export_check_missing_amount: missing_amount == 0,
                self.export_check_invalid_amount: invalid_amount == 0,
                self.export_check_missing_extra: missing_extra == 0,
                self.export_check_unavailable_extra: unavailable_extra == 0,
            }
            self._sync_export_check_visibility()

        status_labels = {"draft": "待导出", "exported": "已导出 · 已锁定", "reimbursed": "已报销"}
        self.export_summary_strip.set_metric(
            "ready", status_labels.get(claim_status, "状态异常") if claim_status != "draft"
            else "可导出" if is_ready else "需处理"
        )
        if hasattr(self, "lbl_export_action_hint"):
            if is_ready:
                pending_scope_issues = bool(export_preflight_blockers(stats)) and not include_pending
                if pending_scope_issues > 0:
                    self.lbl_export_action_hint.setText(
                        "已通过发票可导出；若包含待处理发票，将按所选范围再次检查材料。"
                    )
                else:
                    self.lbl_export_action_hint.setText("已通过发票可导出；仅打包当前选择范围内的发票")
            else:
                self.lbl_export_action_hint.setText(
                    "阻塞：" + "；".join(blockers) if blockers else "请先设置导出目录。"
                )
        self.btn_run_export_page.setText("导出已通过和待审核发票" if include_pending else "导出已通过发票")
        exporting = self._data_operation_gate.owner == "报销组导出"
        self.btn_run_export_page.setEnabled(is_ready and claim_status != "reimbursed" and not exporting)
        feedback = self.lbl_export_action_hint
        feedback.setProperty("exportBlocked", claim_status == "draft" and not is_ready)
        feedback.style().unpolish(feedback)
        feedback.style().polish(feedback)
        duplicate_in_export = False
        if claim_status == "exported" and decisions["duplicate"]:
            runs = self.db.get_export_runs(int(claim_id))
            if runs:
                duplicate_in_export = bool(set(self.db.get_export_run_items(runs[0]["id"])) & decisions["duplicate"])
        self.btn_mark_claim_reimbursed.setEnabled(claim_status == "exported" and not duplicate_in_export and not exporting)
        self.btn_edit_claim_reason.setEnabled(claim_status == "draft")
        self.btn_export_choose_invoices.setEnabled(claim_status == "draft")
        if claim_status == "reimbursed":
            self.lbl_export_action_hint.setText("该报销组已完成核销，组内记录保持锁定")
        elif claim_status == "exported":
            self.lbl_export_action_hint.setText(
                "最新导出包含已确认重复票据，已暂停核销；请先核对原件与复核结论。" if duplicate_in_export else
                "报销组已导出并锁定；收到报销款后，可标记本次导出已报销。")
        if selection_trace is not None:
            selection_trace.finish("checklist", item_count=len(invoices))

    def _mark_selected_claim_reimbursed(self) -> None:
        current_item = getattr(self, "export_group_list", None)
        current_item = current_item.currentItem() if current_item is not None else None
        claim_id = current_item.data(Qt.UserRole) if current_item is not None else None
        claim = self.db.get_claim_group(claim_id) if claim_id is not None else None
        if not claim or claim.get("status") != "exported":
            return
        export_runs = self.db.get_export_runs(int(claim_id))
        latest_run = export_runs[0] if export_runs else None
        invoice_ids = (
            self.db.get_export_run_items(int(latest_run["id"])) if latest_run else []
        )
        if not invoice_ids:
            QMessageBox.warning(
                self,
                "需要重新导出",
                "历史导出没有保存发票明细，无法安全核销。请先重新导出一次，再标记已报销。",
            )
            return
        answer = QMessageBox.question(
            self,
            "确认报销核销",
            f"确认将报销组“{claim.get('name', '')}”最近一次导出的 {len(invoice_ids)} 张发票标记为已报销吗？\n\n"
            "确认后，报销组和对应发票将保持锁定，避免重复报销或修改。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if not self.db.mark_claim_reimbursed(int(claim_id), int(latest_run["id"])):
            message = _claim_reimbursement_failure_message(getattr(self.db, "last_error", ""))
            self.statusBar().showMessage(message, 8000)
            QMessageBox.warning(self, "核销未完成", message)
            self._refresh_export_page()
            return
        self.statusBar().showMessage("报销组已标记为已报销。", 5000)
        self._load_claims()
        self._load_invoices()
        self._refresh_overview_page()
        self._refresh_export_page()

    def _switch_main_page(self, page_key: str, sub_tab: int = 0, *, preserve_review_scope: bool = False) -> None:
        if (getattr(self, "_complete_backup_mode", "") == "restore"
                and self._data_operation_gate.owner == "完整备份操作"):
            self.statusBar().showMessage("完整恢复正在进行，请等待校验完成。")
            return
        if not self._persist_invoice_note():
            return
        page_trace = self._performance_probe.begin("page_switch", page=page_key)
        if not hasattr(self, "center_stack") or self.center_stack is None:
            if page_trace is not None:
                page_trace.finish("no_center_stack", page=page_key)
            return
        page_index_map = _MAIN_PAGE_INDEX
        idx = page_index_map.get(page_key, 1)
        if hasattr(self, "center_stack") and 0 <= idx < self.center_stack.count():
            self.center_stack.setCurrentIndex(idx)
        if hasattr(self, "bottom_panel"):
            self.bottom_panel.setVisible(page_key == "review")
        self._visited_page_keys.add(page_key)
        if page_trace is not None:
            page_trace.mark("page_state_update")
        self._mount_log_widget("page" if page_key == "logs" else "drawer")

        if hasattr(self, "workbench_nav_buttons") and page_key in self.workbench_nav_buttons:
            btn = self.workbench_nav_buttons[page_key]
            if btn and hasattr(btn, "isCheckable") and btn.isCheckable():
                # Do not rely solely on QButtonGroup's auto-exclusive timing:
                # page switches can be triggered programmatically while a
                # mouse click is still being delivered. Explicitly clear the
                # other selectable entries so the sidebar always has exactly
                # one active page.
                for key, candidate in self.workbench_nav_buttons.items():
                    if key != page_key and candidate.isCheckable():
                        candidate.setChecked(False)
                btn.setChecked(True)
                # A mouse click can leave focus on the button even when the
                # navigation rail is collapsed. The checked state is the page
                # indicator there, so clear the transient focus ring.
                btn.clearFocus()

        if page_key == "overview":
            self._clear_review_scope(reload=False)
            self.overview_dirty = False
            self._performance_completion_call(
                getattr(self, "_performance_active_completion_trace", None),
                "refresh_overview",
                self._refresh_overview_page,
                surface="overview",
            )
        elif page_key == "review" and not preserve_review_scope:
            self._clear_review_scope()
        elif page_key == "imports":
            self.imports_dirty = False
            self._performance_completion_call(
                getattr(self, "_performance_active_completion_trace", None),
                "refresh_imports",
                self._refresh_imports_page,
                surface="imports",
            )
        elif page_key == "export":
            self.export_dirty = False
            self._refresh_export_page()
        elif page_key == "settings":
            self.settings_dirty = False
            self._performance_completion_call(
                getattr(self, "_performance_active_completion_trace", None),
                "refresh_settings",
                self._refresh_settings_page,
                surface="settings",
            )

        if page_trace is not None:
            page_trace.mark("page_refresh")

        if page_key == "settings" and hasattr(self, "settings_tabs") and self.settings_tabs is not None:
            # Legacy numeric targets came from the old settings dialog. Preserve
            # their intent while exposing only real in-window setting pages.
            legacy_targets = {0: 0, 1: 0, 2: 1, 5: 4, 6: 5}
            if sub_tab > 0:
                self._set_settings_mode("advanced")
                self.settings_tabs.setCurrentIndex(legacy_targets.get(sub_tab, 0))
            else:
                self._set_settings_mode("advanced")
                self.settings_tabs.setCurrentIndex(0)

        if page_trace is not None:
            page_trace.mark("paint_scheduled")
            self._performance_arm_paint(page_key, page_trace)
        self._performance_consume_completion_paint(page_key)



    def _focus_invoice_search(self) -> None:
        if self._current_page_key() != "review":
            return
        search = getattr(self, "txt_search", None)
        if search is None or not search.isVisible():
            return
        self.txt_search.setFocus()
        self.txt_search.selectAll()

    def _setup_workbench_shortcuts(self) -> None:
        self.workbench_shortcuts = {}
        self._register_shortcut(self, self.workbench_shortcuts, "Up", lambda: self._move_invoice_selection(-1))
        self._register_shortcut(self, self.workbench_shortcuts, "Down", lambda: self._move_invoice_selection(1))
        self._bind_review_shortcuts(self, self.workbench_shortcuts)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+F", self._focus_invoice_search, guarded=False)
        self._register_shortcut(self, self.workbench_shortcuts, "F11", self._toggle_preview_focus_mode, guarded=False)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+B", self._toggle_review_detail_panel)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+I", self._import_local_clicked, guarded=False)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+U", self._mobile_upload_clicked, guarded=False)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+M", self._scan_email_clicked, guarded=False)
        self._register_shortcut(self, self.workbench_shortcuts, "Ctrl+R", self._load_invoices, guarded=False)
        for control in (
            self.review_page.findChildren(QAbstractButton)
            + self.review_page.findChildren(QTabBar)
        ):
            control.setProperty("reviewKeyControl", True)
            control.installEventFilter(self)


    def _base_filter_label(self, status) -> str:
        if status == "all":
            needle = self.txt_search.text().strip() if hasattr(self, "txt_search") else ""
            column_filters_active = has_active_filters(self.column_filters) if hasattr(self, "column_filters") else False
            if needle or column_filters_active:
                return "当前范围全部"
            return "全部"
        return self.filter_base_labels.get(status, str(status))

    def _update_filter_counts(self, invoices_or_counts):
        if not hasattr(self, "filter_buttons"):
            return
        if isinstance(invoices_or_counts, dict):
            counts = invoices_or_counts
        else:
            counts = {
                "all": len(invoices_or_counts),
                TO_REVIEW: 0,
                APPROVED: 0,
                IGNORED: 0,
                ERROR: 0,
            }
            for inv in invoices_or_counts:
                status = inv.get("review_status") or TO_REVIEW
                if status in counts:
                    counts[status] += 1
        for status, btn in self.filter_buttons.items():
            if hasattr(btn, "set_title") and hasattr(btn, "set_value"):
                btn.set_title(self._base_filter_label(status))
                btn.set_value(str(counts.get(status, 0)))
            else:
                btn.setText(f"{self._base_filter_label(status)} {counts.get(status, 0)}")

    def _toggle_shortcut_disclosure(self) -> None:
        panel = self.shortcut_disclosure
        panel.set_expanded(not panel.is_expanded())
        panel.adjustSize()
        pos = self.btn_shortcut_help.mapToGlobal(self.btn_shortcut_help.rect().topLeft())
        panel.move(pos.x(), max(0, pos.y() - panel.height() - 4))
        panel.show()
        self._save_splitter_prefs()

    def _open_logs_view(self):
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QLabel
        dialog = QDialog(self)
        dialog.setWindowTitle("操作日志 - Invoice Hub")
        dialog.resize(650, 450)
        layout = QVBoxLayout(dialog)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setFont(QFont("Consolas", 9))
        txt.setText(getattr(self.txt_log, "toPlainText", lambda: "日志就绪")() if hasattr(self, "txt_log") else "运行日志加载就绪")
        layout.addWidget(txt)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=dialog)
        buttons.rejected.connect(dialog.reject)
        from .dialog_shell import apply_dialog_shell
        apply_dialog_shell(dialog, layout, '运行与操作日志', '可滚动查看最近的运行记录。', buttons)
        dialog.exec()

    def _clear_search_clicked(self):
        if hasattr(self, "txt_search"):
            self.txt_search.setText("")
            if hasattr(self, "search_reload_timer"):
                self.search_reload_timer.stop()
            self._load_invoices()

    def _get_invoice_source(self, inv: dict) -> str:
        attachment_path = str(inv.get("attachment_path") or "")
        mail_uid = inv.get("mail_uid")
        download_url = str(inv.get("download_url") or "")
        mail_sender = str(inv.get("mail_sender") or "")
        if mail_sender == "mobile_qr":
            return "手机"
        if attachment_path and mail_uid is not None:
            return "邮箱+本地"
        if attachment_path:
            return "本地"
        if download_url:
            return "链接"
        if mail_uid is not None:
            return "邮箱"
        return "未知"

    def _get_invoice_review_status_chinese(self, inv: dict) -> str:
        status_mapping = {
            "to_review": "待审核",
            "approved": "已通过",
            "ignored": "已忽略",
            "error": "异常",
        }
        return status_mapping.get(inv.get("review_status") or TO_REVIEW, "待审核")

    def _get_invoice_claim_group(self, inv: dict) -> str:
        for key in ("claim_name", "claim_group_name", "claim_group"):
            value = str(inv.get(key) or "").strip()
            if value:
                return value
        return ""

    def _get_invoice_quality(self, inv: dict) -> str:
        status = self._get_invoice_data_status(inv)
        if status == "正常":
            return ""
        return status

    def _get_invoice_data_status(self, inv: dict) -> str:
        inv_num = str(inv.get("invoice_number") or "").strip()
        total_amt = str(inv.get("total_amount") or "").strip()
        inv_date = str(inv.get("expense_date") or "").strip() or str(inv.get("invoice_date") or "").strip()
        seller = str(inv.get("seller_name") or "").strip()
        attachment_path = str(inv.get("attachment_path") or "").strip()
        missing_extra = bool(inv.get("missing_extra"))

        if not inv_num and not total_amt and not seller:
            return "未识别"
        if not inv_num or not total_amt or not inv_date or not seller:
            return "待补全"
        if not attachment_path:
            return "缺原件"
        if missing_extra:
            return "缺证明"
        return "正常"

    def _badge_spec_for_review_status(self, status: str) -> dict | None:
        return REVIEW_STATUS_BADGES.get(status) if status == ERROR else None

    def _badge_spec_for_data_status(self, status: str) -> dict | None:
        if status == "正常":
            return None
        return DATA_STATUS_BADGES.get(status)

    def _format_table_amount(self, amount_text: str) -> str:
        text = str(amount_text or "").strip()
        if not text:
            return "—"
        try:
            return f"{Decimal(text):.2f}"
        except (InvalidOperation, ValueError, TypeError):
            return text

    def _maybe_load_more_invoices(self, value: int):
        if getattr(self, "_review_window_loading", False):
            return
        if not hasattr(self, "table") or self.table is None:
            return
        scrollbar = self.table.verticalScrollBar()
        if scrollbar is None or scrollbar.maximum() <= 0:
            return
        if self.table.verticalScrollMode() == QAbstractItemView.ScrollPerPixel:
            threshold = max(150, scrollbar.pageStep() // 2)
        else:
            threshold = 5
        if value < scrollbar.maximum() - threshold:
            return
        if getattr(self, "_is_loading_more_invoices", False):
            return
        shown = len(getattr(self, "invoices_list", []) or [])
        total = int(getattr(self, "_record_total_matching", shown) or shown)
        if getattr(self, "_review_window_start", 0) + shown >= total:
            return
        self._load_next_invoice_page()

    def _change_review_page(self, delta):
        if not self._persist_invoice_note():
            return
        start = getattr(self, "_review_window_start", 0)
        size = int(getattr(getattr(self, "review_paging", None), "page_size", 50) or 50)
        target = max(0, start - size) if delta < 0 else start + len(self.invoices_list)
        if target >= getattr(self, "_record_total_matching", 0):
            return
        self._column_filters_load_all = False
        self._review_window_requested_offset = target
        self._select_row_hint = size - 1 if delta < 0 else 0
        try:
            self._load_invoices(preserve_invoice_id=None)
        finally:
            self._review_window_requested_offset = None

    def _load_next_invoice_page(self):
        if getattr(self, "_is_loading_more_invoices", False):
            return
        self._is_loading_more_invoices = True
        shown = len(getattr(self, "invoices_list", []) or [])
        total = int(getattr(self, "_record_total_matching", shown) or shown)
        if hasattr(self, "lbl_record_count"):
            self.lbl_record_count.setText(f"已加载 {shown} / {total} 张，正在加载更多…")
        generation = getattr(self, "_review_load_generation", 0)
        QTimer.singleShot(100, lambda: self._append_review_page_if_current(generation))

    def _append_review_page_if_current(self, generation):
        if generation == getattr(self, "_review_load_generation", 0):
            self._append_next_invoice_batch()

    def _append_next_invoice_batch(self):
        try:
            paging = getattr(self, "review_paging", None)
            if paging is not None and not getattr(self, "_paging_append_in_progress", False):
                self._paging_append_in_progress = True
                try:
                    return paging.append_next_batch()
                finally:
                    self._paging_append_in_progress = False
            return self._append_next_invoice_batch_impl()
        finally:
            self._is_loading_more_invoices = False

    def _append_next_invoice_batch_impl(self):
        selected_id = None
        selected_row = self.table.currentRow() if hasattr(self, "table") else -1
        advance_to_next_row = selected_row == len(getattr(self, "invoices_list", []) or []) - 1
        if 0 <= selected_row < len(getattr(self, "invoices_list", []) or []):
            selected_id = self.invoices_list[selected_row].get("id")
        saved_scroll_value = (
            self.table.verticalScrollBar().value()
            if hasattr(self, "table") and self.table and self.table.verticalScrollBar()
            else 0
        )
        try:
            if not hasattr(self, "db") or self.db is None:
                return
            self._limited_first_load_active = False
            self._is_first_load = False
            self._load_invoices(append=True)
            if advance_to_next_row:
                target_row = selected_row + 1
                if 0 <= target_row < len(self.invoices_list):
                    self._ensure_single_row_selection(target_row)
            else:
                if hasattr(self, "table") and self.table and self.table.verticalScrollBar():
                    self.table.verticalScrollBar().setValue(saved_scroll_value)
        finally:
            self._is_loading_more_invoices = False
            self._update_record_header_summary()

    def _update_record_header_summary(self, total_matching: int | None = None, selected_count: int | None = None):
        if total_matching is not None:
            self._record_total_matching = max(0, int(total_matching))
        state = self._review_view_state(total_matching=total_matching, selected_count=selected_count)
        start = getattr(self, "_review_window_start", 0)
        for attr, enabled in (
            ("btn_review_previous_page", start > 0),
            ("btn_review_next_page", start + state.loaded_count < state.query_total),
        ):
            button = getattr(self, attr, None)
            if button is not None:
                button.setVisible(start > 0 or state.loaded_count < state.query_total)
                button.setEnabled(enabled)
        if hasattr(self, "lbl_record_count"):
            if state.visible_count == 0 and (state.search_text or state.active_filter != "all"):
                count_text = "当前筛选 0 张"
            elif start and state.loaded_count:
                count_text = f"第 {start + 1}–{start + state.loaded_count} / 共 {state.query_total} 张"
            elif state.loaded_count < state.query_total:
                count_text = f"已加载 {state.loaded_count} / 共 {state.query_total} 张"
            else:
                count_text = f"当前筛选 {state.visible_count} 张"
            self.lbl_record_count.setText(count_text)
            if state.loaded_count < state.query_total:
                self.lbl_record_count.setToolTip("点击可直接加载全部发票，也可向下滚动自动加载")
                self.lbl_record_count.setCursor(Qt.PointingHandCursor)
            else:
                self.lbl_record_count.setToolTip("")
                self.lbl_record_count.setCursor(Qt.ArrowCursor)
        if selected_count is not None and hasattr(self, "lbl_record_selection"):
            self.lbl_record_selection.setText("未选" if state.selected_count <= 0 else f"已选 {state.selected_count} 张")
        self._sync_batch_review_controls()

    def _on_chk_needs_fix_changed(self, state):
        if state == Qt.Checked or state == 2:
            self.column_filters["status"] = {"values": {"未识别", "待补全", "缺原件", "缺证明"}}
        else:
            self.column_filters.pop("status", None)
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self._load_invoices()

    def _on_chk_unlinked_changed(self, state):
        if state == Qt.Checked or state == 2:
            self.column_filters["claim_name"] = {"values": {"(空白)"}}
        else:
            self.column_filters.pop("claim_name", None)
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self._load_invoices()

    def _on_chk_missing_evidence_changed(self, state):
        if state == Qt.Checked or state == 2:
            self.column_filters["missing_extra"] = {"values": {"缺证明"}}
        else:
            self.column_filters.pop("missing_extra", None)
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self._load_invoices()

    def _on_chk_buyer_mismatch_changed(self, state):
        if state == Qt.Checked or state == 2:
            self.column_filters["buyer_warning"] = {"values": {"异常"}}
        else:
            self.column_filters.pop("buyer_warning", None)
        self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self._load_invoices()

    def _sync_column_filters_to_checkboxes(self):
        if hasattr(self, "chk_needs_fix"):
            self.chk_needs_fix.blockSignals(True)
            status_filter = self.column_filters.get("status")
            if status_filter and "values" in status_filter:
                vals = set(status_filter["values"])
                self.chk_needs_fix.setChecked(vals == {"未识别", "待补全", "缺原件", "缺证明"})
            else:
                self.chk_needs_fix.setChecked(False)
            self.chk_needs_fix.blockSignals(False)

        if hasattr(self, "chk_missing_evidence"):
            self.chk_missing_evidence.blockSignals(True)
            missing_filter = self.column_filters.get("missing_extra")
            if missing_filter and "values" in missing_filter:
                self.chk_missing_evidence.setChecked(set(missing_filter["values"]) == {"缺证明"})
            else:
                self.chk_missing_evidence.setChecked(False)
            self.chk_missing_evidence.blockSignals(False)

        if hasattr(self, "chk_buyer_mismatch"):
            self.chk_buyer_mismatch.blockSignals(True)
            buyer_filter = self.column_filters.get("buyer_warning")
            if buyer_filter and "values" in buyer_filter:
                self.chk_buyer_mismatch.setChecked(set(buyer_filter["values"]) == {"异常"})
            else:
                self.chk_buyer_mismatch.setChecked(False)
            self.chk_buyer_mismatch.blockSignals(False)

        if hasattr(self, "chk_unlinked"):
            self.chk_unlinked.blockSignals(True)
            claim_filter = self.column_filters.get("claim_name")
            if claim_filter and "values" in claim_filter:
                vals = set(claim_filter["values"])
                self.chk_unlinked.setChecked(vals == {"(空白)"})
            else:
                self.chk_unlinked.setChecked(False)
            self.chk_unlinked.blockSignals(False)

    def _update_filter_summary_chips(self):
        while self.chips_container_layout.count():
            item = self.chips_container_layout.takeAt(0)
            stale = item.widget()
            if stale:
                # Same deferred-delete ghosting guard as the mailbox list:
                # detach synchronously so stale chips cannot paint under
                # the rebuilt row.
                stale.hide()
                stale.setParent(None)
                stale.deleteLater()

        chips_to_add = []
        for key, spec in self.column_filters.items():
            if not is_filter_active(spec):
                continue
            label = COLUMN_LABELS.get(key, key)
            if key == "status":
                vals = set(spec.get("values") or ())
                if vals == {"未识别", "待补全", "缺原件", "缺证明"}:
                    chips_to_add.append(("待补全", key))
                else:
                    summary = ",".join(sorted(vals))
                    if len(summary) > 15:
                        summary = summary[:12] + "..."
                    chips_to_add.append((f"{label}: {summary}", key))
            elif key == "claim_name":
                vals = set(spec.get("values") or ())
                if vals == {"(空白)"}:
                    chips_to_add.append(("未关联报销组", key))
                else:
                    summary = ",".join(sorted(vals))
                    if len(summary) > 15:
                        summary = summary[:12] + "..."
                    chips_to_add.append((f"{label}: {summary}", key))
            elif key == "missing_extra":
                vals = set(spec.get("values") or ())
                if vals == {"缺证明"}:
                    chips_to_add.append(("缺证明材料", key))
                else:
                    summary = ",".join(sorted(vals))
                    chips_to_add.append((f"证明材料: {summary}", key))
            elif key == "buyer_warning":
                vals = set(spec.get("values") or ())
                if vals == {"异常"}:
                    chips_to_add.append(("购买方异常", key))
                else:
                    summary = ",".join(sorted(vals))
                    chips_to_add.append((f"购买方: {summary}", key))
            elif "values" in spec:
                vals = set(spec["values"] or ())
                summary = ",".join(sorted(vals))
                if len(summary) > 15:
                    summary = summary[:12] + "..."
                chips_to_add.append((f"{label}: {summary}", key))
            elif key == "total_amount":
                min_v = spec.get("min", "")
                max_v = spec.get("max", "")
                if min_v and max_v:
                    chips_to_add.append((f"金额: {min_v}~{max_v}", key))
                elif min_v:
                    chips_to_add.append((f"金额 >= {min_v}", key))
                elif max_v:
                    chips_to_add.append((f"金额 <= {max_v}", key))
            elif "quick" in spec:
                quick_disp = {
                    "today": "今天",
                    "week": "本周",
                    "month": "本月",
                    "last_30_days": "最近 30 天",
                    "last_3_months": "最近 3 个月",
                }.get(spec["quick"], spec["quick"])
                chips_to_add.append((f"费用日期: {quick_disp}", key))
            elif key == "expense_date" and (spec.get("min") or spec.get("max")):
                start = str(spec.get("min") or "最早")
                end = str(spec.get("max") or "今天")
                if start == end:
                    chips_to_add.append((f"费用日期: {start}", key))
                else:
                    chips_to_add.append((f"费用日期: {start} ~ {end}", key))

        needle = self.txt_search.text().strip()
        if needle:
            chips_to_add.append((f"搜索: {needle}", "search"))

        if chips_to_add:
            self.filter_chips_widget.setVisible(True)
            for text, key in chips_to_add:
                btn = make_filter_chip(text, tooltip=text)
                btn.clicked.connect(lambda checked=False, k=key: self._clear_single_filter(k))
                self.chips_container_layout.addWidget(btn)
        else:
            self.filter_chips_widget.setVisible(False)

    def _clear_single_filter(self, key):
        if key == "search":
            self.txt_search.setText("")
            if hasattr(self, "search_reload_timer"):
                self.search_reload_timer.stop()
        else:
            self.column_filters.pop(key, None)
            self._sync_column_filters_to_checkboxes()
            self._refresh_column_filter_headers()
        self._update_filter_summary_chips()
        self._load_invoices()

    def _get_invoice_snapshot(self, inv: dict) -> dict:
        return {
            "invoice_number": str(inv.get("invoice_number") or "").strip(),
            "invoice_date": str(inv.get("expense_date") or inv.get("invoice_date") or "").strip(),
            "seller_name": str(inv.get("seller_name") or "").strip(),
            "buyer_name": str(inv.get("buyer_name") or "").strip(),
            "total_amount": str(inv.get("total_amount") or "").strip(),
            "category": str(inv.get("category") or "").strip(),
            "confirmed_note": str(inv.get("confirmed_note") or "").strip(),
        }

    def _get_invoice_form_snapshot(self) -> dict:
        return {
            "invoice_number": self.txt_number.text().strip(),
            "invoice_date": self.txt_date.text().strip(),
            "seller_name": self.txt_seller.text().strip(),
            "buyer_name": self.txt_buyer.text().strip(),
            "total_amount": self.txt_amount.text().strip(),
            "category": self.combo_category.currentText().strip(),
            "confirmed_note": self.txt_note.toPlainText().strip(),
        }

    def _refresh_category_options(self, selected: str | None = None):
        """Merge built-in, config, and existing DB categories into the editable dropdown."""
        current = selected if selected is not None else self.combo_category.currentText().strip()
        options: list[str] = []

        def add_option(value):
            value = str(value or "").strip()
            if value and value not in options:
                options.append(value)

        for value in DEFAULT_CATEGORY_OPTIONS:
            add_option(value)

        cfg = getattr(self, "config", None)
        if cfg is None:
            cfg = load_config_safe()
        cfg_categories = cfg.get("categories", {})
        if isinstance(cfg_categories, dict):
            for key, value in cfg_categories.items():
                if isinstance(value, dict):
                    if value.get("disabled"):
                        continue
                    add_option(value.get("name") or value.get("label") or CONFIG_CATEGORY_LABELS.get(str(key), key))
                else:
                    add_option(CONFIG_CATEGORY_LABELS.get(str(key), key))

        try:
            for value in self.db.list_categories():
                add_option(value)
        except Exception as exc:
            _log.debug("Failed to load category options: %s", exc)

        if current:
            add_option(current)

        self.combo_category.blockSignals(True)
        self.combo_category.clear()
        self.combo_category.addItems(options)
        if current:
            self.combo_category.setCurrentText(current)
        self.combo_category.blockSignals(False)

    def _buyer_warning(self, inv: dict) -> str:
        # Every review surface must evaluate against the same in-memory
        # profile. Reloading from disk here made the table and detail warning
        # disagree until an unrelated selection event refreshed the panel.
        cfg = getattr(self, "config", None) or load_config_safe()
        return buyer_warning(inv, cfg)

    def _manage_seller_preferences(self):
        from .seller_preferences_dialog import SellerPreferencesDialog
        operation = "分类记忆管理"
        if not self._try_begin_data_operation(operation):
            return
        try:
            dialog = SellerPreferencesDialog(self.db.list_seller_category_preferences(), self)
            if dialog.exec() != QDialog.Accepted:
                return
            selected = dialog.selected_sellers()
            if not selected:
                return
            count = self.db.forget_seller_categories(selected)
            self._refresh_category_options()
            self.statusBar().showMessage(f"已删除 {count} 条分类记忆，已有发票分类保持不变。", 5000)
        except Exception as exc:
            _log.error("Seller category memory update failed: %s", type(exc).__name__)
            QMessageBox.warning(self, "分类记忆", "未能更新分类记忆，请重试。")
        finally:
            self._end_data_operation(operation)

    def _manage_invoice_evidence(self):
        ids = (self.current_invoice["id"],) if self.current_invoice else ()
        return self._run_evidence_manager(ids)

    def _manage_selected_evidence(self):
        return self._run_evidence_manager(self._selected_batch_invoice_ids())

    def _evidence_edit_ready(self) -> bool:
        if self.center_stack.currentWidget() is not self.review_page:
            return False
        if (self.current_invoice and self._invoice_snapshot is not None
                and self._get_invoice_form_snapshot() != self._invoice_snapshot):
            self.statusBar().showMessage("当前发票有未保存字段，请先保存或放弃修改后再管理材料。", 6000)
            return False
        return self._persist_invoice_note()

    def _refresh_after_evidence_change(self, invoice_ids):
        invoice_id = self.current_invoice.get("id") if self.current_invoice else None
        try:
            self._load_invoices(preserve_invoice_id=invoice_id)
            if len(invoice_ids) > 1:
                selected = set(invoice_ids)
                model = self.table.selectionModel()
                self.table.blockSignals(True)
                try:
                    model.clearSelection()
                    for row, record in enumerate(self.invoices_list):
                        if record["id"] in selected:
                            model.select(self.table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
                finally:
                    self.table.blockSignals(False)
                self._sync_batch_review_controls()
        except Exception as exc:
            _log.error("Evidence committed; view refresh failed: %s", type(exc).__name__)
            self.statusBar().showMessage("材料关联已保存，界面刷新失败；重新进入审核页可查看。", 6000)
            return False
        return True

    def _run_evidence_manager(self, invoice_ids):
        from .evidence_dialog import EvidenceDialog
        from ..evidence import is_evidence_record
        ids = tuple(dict.fromkeys(int(value) for value in invoice_ids))
        operation = "证明材料共享"
        if not ids or not self._try_begin_data_operation(operation):
            return
        try:
            if not self._evidence_edit_ready():
                return
            records = [self.db.get_invoice(value) for value in ids]
            if any(not record or is_evidence_record(record) for record in records):
                self.statusBar().showMessage("请选择有效发票；证明材料本身不能作为关联目标。", 5000)
                return
            sources = self.db.list_evidence_sources(include_deleted=True)
            associations = {source["id"]: self.db.evidence_consumers(source["id"]) for source in sources}
            dialog = EvidenceDialog(ids, sources, associations, RUNTIME_DIR, self)
            if dialog.exec() != QDialog.Accepted:
                return
            additions, removals = dialog.association_changes()
            if not additions and not removals:
                return
            added, removed = self.db.apply_evidence_changes(ids, additions, removals, expected_sources=dialog.source_snapshots())
            if self._refresh_after_evidence_change(ids):
                self.statusBar().showMessage(f"已新增 {added} 条材料关联，解除 {removed} 条；材料文件保留。", 6000)
        except (ValueError, sqlite3.Error) as exc:
            _log.error("Evidence association update failed: %s", type(exc).__name__)
            QMessageBox.warning(self, "材料关联未保存", str(exc) if isinstance(exc, ValueError) else "数据库暂不可写，请重试。")
        finally:
            self._end_data_operation(operation)

    def _link_preview_evidence(self, invoice_id, evidence_id, evidence_name):
        operation = "证明材料共享"
        if not self._try_begin_data_operation(operation):
            return
        try:
            if not self._evidence_edit_ready():
                return
            reply = QMessageBox.question(
                self, "确认关联", f"将 {evidence_name} 关联到当前发票？材料仍可供其他发票使用。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            added, _ = self.db.apply_evidence_changes((invoice_id,), ((invoice_id, evidence_id),), ())
            if self._refresh_after_evidence_change((invoice_id,)):
                self.statusBar().showMessage(f"已保存材料关联（新增 {added} 条），材料可继续复用。", 4000)
        except (ValueError, sqlite3.Error) as exc:
            _log.error("Preview evidence association failed: %s", type(exc).__name__)
            QMessageBox.warning(self, "关联失败", str(exc) if isinstance(exc, ValueError) else "数据库暂不可写，请重试。")
        finally:
            self._end_data_operation(operation)

    def _update_save_button_state(self):
        if not self.current_invoice or self._invoice_snapshot is None:
            self._detail_panel.set_dirty_state(False)
            return
        changed = self._get_invoice_form_snapshot() != self._invoice_snapshot
        self._detail_panel.set_dirty_state(changed)

    def _mark_invoice_form_dirty(self):
        if self._suspend_dirty_tracking:
            return
        self._persist_invoice_note()
        self._update_save_button_state()

    def _persist_invoice_note(self) -> bool:
        """Save each note edit before any action can replace the detail form."""
        invoice = getattr(self, "current_invoice", None)
        editor = getattr(self, "txt_note", None)
        if not invoice or editor is None or getattr(self, "_suspend_dirty_tracking", False):
            return True
        note = editor.toPlainText().strip()
        if note == str(invoice.get("confirmed_note") or "").strip():
            return True
        try:
            saved = self.db.update_invoice_note(invoice["id"], note)
        except Exception:
            saved = False
        hint = getattr(self._detail_panel, "lbl_note_save_status", None)
        if not saved:
            if hint is not None:
                hint.setText("保存失败，请重试")
            self._detail_panel.note_save_actions.show()
            self.statusBar().showMessage("备注未能保存，请检查磁盘空间；当前内容已保留。", 8000)
            return False
        invoice["confirmed_note"] = note
        snapshot = getattr(self, "_invoice_snapshot", None)
        if snapshot is not None:
            snapshot["confirmed_note"] = note
        if hint is not None:
            hint.setText("已自动保存")
        self._detail_panel.note_save_actions.hide()
        return True

    def _discard_invoice_note(self):
        if not self.current_invoice:
            return
        answer = QMessageBox.question(
            self, "放弃备注修改", "当前备注未保存，是否放弃本次修改？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._suspend_dirty_tracking = True
        try:
            self.txt_note.setPlainText(str(self.current_invoice.get("confirmed_note") or ""))
        finally:
            self._suspend_dirty_tracking = False
        self._detail_panel.lbl_note_save_status.setText("自动保存")
        self._detail_panel.note_save_actions.hide()
        self._update_save_button_state()






    def _copy_invoice_number(self):
        inv_number = self.txt_number.text().strip()
        if inv_number:
            QApplication.clipboard().setText(inv_number)
            self.statusBar().showMessage(f"已复制发票号码: {inv_number}", 2000)

    # Controller & Data loading

    def _sync_review_filter_control(self) -> None:
        """Keep the status segment aligned with the query used by the table.

        Completion and review-scope transitions can change
        ``current_filter_status`` without coming from a segment click.  The
        control must still reflect that programmatic state change; otherwise
        the table can show a filtered subset while ``全部`` looks selected.
        """
        selected = self.current_filter_status or "all"
        segment = getattr(self, "status_segment_control", None)
        if segment is not None and hasattr(segment, "set_selected"):
            segment.set_selected(selected)
            return
        for status, button in getattr(self, "filter_buttons", {}).items():
            if hasattr(button, "set_selected"):
                button.set_selected(status == selected)
            elif hasattr(button, "setChecked"):
                button.setChecked(status == selected)

    def _apply_review_empty_chrome(self, *, empty_db: bool, no_matches: bool = False) -> None:
        """Keep import or filter recovery visible while hiding vacant review panes."""
        state = (empty_db, no_matches)
        if getattr(self, "_review_empty_chrome_active", None) == state:
            return
        self._review_empty_chrome_active = state
        show_records = not (empty_db or no_matches)
        self.workbench_top_toolbar.setVisible(not empty_db)
        self.left_upper_widget.setProperty("empty", not show_records)
        self.left_upper_widget.style().unpolish(self.left_upper_widget)
        self.left_upper_widget.style().polish(self.left_upper_widget)
        for attr in ("record_header",):
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setVisible(show_records)
        for attr in ("btn_hci_enter_review", "lbl_status_middle"):
            widget = getattr(self, attr, None)
            if widget is not None:
                widget.setVisible(show_records)
        preview = getattr(self, "preview_panel", None)
        if preview is not None:
            preview.setVisible(show_records)
        detail = getattr(self, "_detail_panel", None)
        if detail is not None:
            detail.setVisible(show_records)
        filter_bar = getattr(self, "filter_bar_widget", None)
        if filter_bar is not None:
            filter_bar.setVisible(not empty_db)
        upper = getattr(self, "left_upper_widget", None)
        if upper is not None:
            if not show_records:
                upper.setMinimumHeight(0)
                upper.setMaximumHeight(16777215)
                upper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            else:
                from .review_layout import RECORD_MIN_HEIGHT, RECORD_MAX_HEIGHT, PREVIEW_MIN_HEIGHT
                upper.setMinimumHeight(RECORD_MIN_HEIGHT)
                upper.setMaximumHeight(RECORD_MAX_HEIGHT)
                upper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                vertical = getattr(self, "review_vertical_splitter", None)
                if vertical is not None and self.height() <= 720 and not getattr(self, "_restored_left_splitter_sizes", None):
                    vertical.setSizes([RECORD_MIN_HEIGHT, max(PREVIEW_MIN_HEIGHT, vertical.height() - RECORD_MIN_HEIGHT)])
        splitter = getattr(self, "main_splitter", None)
        if splitter is not None:
            if not show_records:
                handles = splitter.handleWidth() * max(0, splitter.count() - 1)
                usable = max(1, splitter.width() - handles)
                splitter.setSizes([usable, 0])
            else:
                splitter.setSizes([650, DESIGN_V1_METRICS["review_detail_width"]])

    def _start_continuous_review(self) -> None:
        """Single batch entry: delegate to the continuous-review mode when ready."""
        enter = getattr(self, "_enter_hci_continuous_review", None)
        if callable(enter):
            enter()
        else:
            self._change_filter(TO_REVIEW)

    def _change_filter(self, status):
        # Handle top-bar filter button clicks and update UI checked state.
        self._column_filters_load_all = False
        self.current_filter_status = None if status == "all" else status
        self._sync_review_filter_control()
        self._load_invoices()
        from .review_layout import _sync_review_filter_state
        _sync_review_filter_state(self)
        self.statusBar().showMessage(f"已切换筛选条件: {self.filter_buttons[status].text()}", 2000)

    def _manual_refresh(self):
        # Refresh invoice list and claims dropdown manually, notify status bar.
        self._load_invoices()
        self._load_claims()
        self.statusBar().showMessage("数据已成功刷新！", 3000)

    def _load_all_invoices_clicked(self):
        """User clicked 'Load All' to bypass the first-load limit."""
        self._is_first_load = False
        self._column_filters_load_all = True
        self._limited_first_load_active = False
        self._limited_first_load_total = 0
        self._load_invoices()

    def _build_review_query(self, *, status=None, limit=50, offset=0) -> ReviewQuery:
        filters = []
        for key, spec in sorted(self.column_filters.items()):
            if not is_filter_active(spec):
                continue
            values = tuple(sorted(str(value) for value in spec.get("values", ()))) if "values" in spec else None
            filters.append(ReviewColumnFilter(
                key=key,
                values=values,
                quick=str(spec.get("quick") or ""),
                minimum=str(spec.get("min") or ""),
                maximum=str(spec.get("max") or ""),
            ))
        sort_state = getattr(self, "_column_sort_state", None)
        return ReviewQuery(
            status=status,
            include_deleted=self.chk_show_deleted.isChecked() if hasattr(self, "chk_show_deleted") else False,
            search_text=self.txt_search.text().strip() if hasattr(self, "txt_search") else "",
            column_filters=tuple(filters),
            invoice_ids=tuple(getattr(self, "_review_scope_ids", ())),
            limit=limit,
            offset=offset,
            sort_key=VISIBLE_COLUMN_DEFINITIONS[sort_state[0]][0] if sort_state else "",
            sort_descending=bool(sort_state and sort_state[1] == Qt.DescendingOrder),
            today=date.today(),
        )

    def _load_invoices(self, *, append=False, preserve_invoice_id=_SELECTION_ID_UNSET):
        if not self._persist_invoice_note():
            return
        was_loading = getattr(self, "_review_window_loading", False)
        self._review_window_loading = True
        if not append:
            self._review_load_generation = getattr(self, "_review_load_generation", 0) + 1
        try:
            return self._load_invoices_impl(append=append, preserve_invoice_id=preserve_invoice_id)
        finally:
            self._review_window_loading = was_loading

    def _load_invoices_impl(self, *, append=False, preserve_invoice_id=_SELECTION_ID_UNSET):
        if not append:
            self._is_loading_more_invoices = False
        # SQLite owns review filtering, counting, ordering, and page boundaries.
        self._sync_review_filter_control()
        performance_trace = self._performance_probe.begin("list_refresh")
        self._performance_list_trace = performance_trace
        db_elapsed_ms = 0
        filter_elapsed_ms = 0
        render_elapsed_ms = 0
        if not getattr(self, "db", None) or not self.db.is_open:
            _log.warning("Skipping invoice load because database is closed or unavailable.")
            self.invoices_list = []
            self.table.setRowCount(0)
            self._clear_detail_form()
            if performance_trace is not None:
                performance_trace.finish("db_unavailable", rows=0)
                self._performance_list_trace = None
            return

        if preserve_invoice_id is _SELECTION_ID_UNSET:
            prev_id = self.current_invoice.get("id") if getattr(self, "current_invoice", None) else None
        else:
            prev_id = preserve_invoice_id
        prev_row = self.table.currentRow() if hasattr(self, "table") else -1

        existing_rows = list(self.invoices_list) if append else []
        if not append:
            self.left_stack.setCurrentWidget(self.review_loading_page)
        page_size = int(getattr(getattr(self, "review_paging", None), "page_size", 50) or 50)
        offset = len(existing_rows)
        try:
            db_start = time.perf_counter()
            base_query = self._build_review_query(status=None, limit=page_size, offset=0)
            counts = {
                "all": self.db.count_review_invoices(base_query),
                TO_REVIEW: self.db.count_review_invoices(replace(base_query, status=TO_REVIEW)),
                APPROVED: self.db.count_review_invoices(replace(base_query, status=APPROVED)),
                IGNORED: self.db.count_review_invoices(replace(base_query, status=IGNORED)),
                ERROR: self.db.count_review_invoices(replace(base_query, status=ERROR)),
            }
            signature = replace(base_query, status=self.current_filter_status, limit=50, offset=0)
            if signature != getattr(self, "_review_window_signature", None):
                self._review_window_start = 0
                self._review_window_signature = signature
            requested_offset = getattr(self, "_review_window_requested_offset", None)
            if requested_offset is not None:
                self._review_window_start = requested_offset
                self._review_window_requested_offset = None
            if self._column_filters_load_all and not append:
                self._review_window_start = 0
            offset += getattr(self, "_review_window_start", 0)
            page_query = replace(base_query, status=self.current_filter_status, offset=offset)
            if not append and getattr(self, "_review_sort_reload_limit", None):
                page_query = replace(page_query, limit=self._review_sort_reload_limit)
            total_matching = counts["all"] if self.current_filter_status is None else counts[self.current_filter_status]
            if not append and getattr(self, "_review_window_start", 0) >= total_matching:
                self._review_window_start = max(0, ((total_matching - 1) // page_size) * page_size)
                offset = self._review_window_start
                page_query = replace(page_query, offset=offset)
            if (not append and requested_offset is None
                    and preserve_invoice_id is not _SELECTION_ID_UNSET and prev_id is not None
                    and not self._column_filters_load_all):
                positions = self.db.review_invoice_positions(page_query, (prev_id,))
                if positions and not offset <= positions[0] < offset + page_query.limit:
                    offset = (positions[0] // page_size) * page_size
                    self._review_window_start = offset
                    page_query = replace(page_query, offset=offset)
            if getattr(self, "_column_filters_load_all", False) and not append:
                page_query = replace(page_query, limit=max(1, total_matching))
            page_rows = self.db.list_review_invoices(page_query) if total_matching > offset else []
            db_elapsed_ms = int((time.perf_counter() - db_start) * 1000)
            if performance_trace is not None:
                performance_trace.mark("db_query")
            if self._is_first_load:
                self._is_first_load = False
        except Exception as e:
            _log.error("Failed to load invoices from DB: %s", e)
            self.review_error_card.set_error(f"暂时无法加载发票：{e}")
            self.left_stack.setCurrentWidget(self.review_error_card)
            if performance_trace is not None:
                performance_trace.finish("error_state", surface="review")
                self._performance_list_trace = None
            return

        filter_start = time.perf_counter()
        self._update_filter_counts(counts)
        self._update_review_scope_ui()
        displayed_invoices = existing_rows + page_rows
        first_load_limited = len(displayed_invoices) < total_matching

        filter_elapsed_ms = int((time.perf_counter() - filter_start) * 1000)
        self.invoices_list = displayed_invoices
        if performance_trace is not None:
            performance_trace.mark("scope_filter")

        # Track limited first-load state for UI hints
        if first_load_limited:
            self._limited_first_load_active = True
            self._limited_first_load_total = total_matching
            shown = len(displayed_invoices)
            notice = (
                f"当前范围全部 {total_matching} 张 (首屏已加载最近 {shown} 张)。"
                f"滚动到底部或在最后一行按 ↓ 自动加载下一批，也可使用搜索/筛选缩小范围。"
            )
            self._first_load_notice = notice
            self.write_log(f" [首屏提示] {notice}")
        else:
            self._limited_first_load_active = False
            self._limited_first_load_total = 0
            self._first_load_notice = None

        self._update_record_header_summary(total_matching=total_matching)
        if performance_trace is not None:
            performance_trace.mark("model_transform")

        # Show/hide the load-all button
        if getattr(self, "btn_load_all", None) is not None:
            if self._limited_first_load_active:
                shown = len(self.invoices_list) if self.invoices_list else 50
                self.btn_load_all.setText("加载全部")
                self.btn_load_all.setToolTip(
                    f"首屏仅加载 {shown} / {self._limited_first_load_total} 张，点击加载完整列表"
                )
                self.btn_load_all.setVisible(True)
            else:
                self.btn_load_all.setVisible(False)

        render_start = time.perf_counter()
        if performance_trace is not None:
            performance_trace.mark("table_clear")
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            if not append:
                self.table.clearSelection()
                self.table.setCurrentItem(None)
                if self.table.selectionModel() is not None:
                    self.table.selectionModel().clearCurrentIndex()
            if performance_trace is not None:
                performance_trace.mark("row_allocation")
            self.table.setRowCount(len(self.invoices_list))
            if performance_trace is not None:
                performance_trace.mark("item_population")
            # SQL offset includes the review window's absolute start; table
            # rows are local to that window, including when we append a batch.
            start_idx = len(existing_rows)
            for idx in range(start_idx, len(self.invoices_list)):
                inv = self.invoices_list[idx]
                inv_num = str(inv.get("invoice_number") or "")
                inv_date = str(inv.get("invoice_date") or "")
                expense_date = str(inv.get("expense_date") or "").strip()
                date_source = str(inv.get("date_source") or "")
                display_date = expense_date or inv_date.strip()
                total_amt = str(inv.get("total_amount") or "")
                display_amount = format_currency_amount(inv.get("total_amount"), inv.get("currency"))
                category = str(inv.get("category") or "未分类")
                seller = str(inv.get("seller_name") or "")
                display_status = self._get_invoice_data_status(inv)
                review_status = inv.get("review_status") or TO_REVIEW
                buyer_check_warning = self._buyer_warning(inv)
                date_warn = get_date_warning(inv)
                combined_warning = ""
                if buyer_check_warning and date_warn:
                    combined_warning = f"{buyer_check_warning}\n{date_warn}"
                elif buyer_check_warning:
                    combined_warning = buyer_check_warning
                elif date_warn:
                    combined_warning = date_warn

                rev_chinese = self._get_invoice_review_status_chinese(inv)
                claim_name = self._get_invoice_claim_group(inv)
                row_items = [
                    rev_chinese,
                    display_status,
                    display_date or "—",
                    display_amount,
                    seller or "—",
                    inv_num or "—",
                    claim_name or "—",
                ]

                for col, text in enumerate(row_items):
                    item = _SortableTableWidgetItem(text)
                    item.setData(SORT_KEY_ROLE, self._sort_key_for_column(col, inv, text))
                    item.setData(SORT_ID_ROLE, inv.get("id"))

                    if col in (2, 3, 5):
                        item.setFont(self._ledger_font)
                    if col == 3:
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                        item.setToolTip(total_amt or display_amount)
                    if col == 2:
                        item.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                    if col in (0, 1):
                        item.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                    if col == 0:
                        font = item.font()
                        font.setBold(review_status == ERROR)
                        item.setFont(font)
                        badge = self._badge_spec_for_review_status(review_status)
                        if badge:
                            item.setData(TABLE_BADGE_ROLE, badge)
                        item.setToolTip(f"材料状态: {display_status}\n审核状态: {rev_chinese}")
                    elif col == 1:
                        font = item.font()
                        font.setBold(display_status != "正常")
                        item.setFont(font)
                        badge = self._badge_spec_for_data_status(display_status)
                        if badge:
                            item.setData(TABLE_BADGE_ROLE, badge)
                        item.setToolTip(f"材料状态: {display_status}")
                    elif col == 2:
                        date_source_disp = {
                            "travel_date": "乘车日期",
                            "invoice_date": "开票日期",
                            "legacy": "历史数据",
                            "service_date": "服务日期",
                            "payment_date": "付款日期",
                        }.get(date_source, "未知")
                        tooltip_lines = [
                            f"费用日期: {display_date or '—'}",
                            f"日期来源: {date_source_disp}",
                            f"开票日期: {inv_date or '—'}"
                        ]
                        item.setToolTip("\n".join(tooltip_lines))
                    elif col == 4 and seller:
                        item.setToolTip(seller)
                    elif col == 5 and inv_num:
                        item.setForeground(self._ledger_secondary_qcolor())
                        item.setToolTip(inv_num)
                    elif col == 6:
                        item.setToolTip(
                            f"报销组: {claim_name}" if claim_name else "尚未加入报销组"
                        )

                    if combined_warning:
                        existing_tip = item.toolTip()
                        item.setToolTip(f"{existing_tip}\n{combined_warning}" if existing_tip else combined_warning)

                    self.table.setItem(idx, col, item)
            if performance_trace is not None:
                # QTableWidget sorting is not changed by this probe.  The
                # marker records the existing state without invoking sorting.
                performance_trace.mark("sorting")
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
            render_elapsed_ms = int((time.perf_counter() - render_start) * 1000)
        self._reapply_review_sort()

        if performance_trace is not None:
            performance_trace.mark("selection_restore")
        if len(self.invoices_list) == 0:
            # Check if total records in DB is 0
            total_in_db = None
            try:
                total_in_db = self.db.count_invoices(include_deleted=True)
            except Exception as exc:
                _log.error("Invoice count query failed: error_type=%s", type(exc).__name__)

            if total_in_db == 0:
                self.lbl_empty_title.setText("还没有发票")
                self.lbl_guide.setText(
                    "导入后即可核对票面、补充材料，并生成报销包。"
                )
                self.lbl_guide.setStyleSheet("color: #667085; padding: 0px 4px;")
                self.lbl_guide.setVisible(True)
                self.empty_onboarding_widget.setVisible(True)
                self.empty_filter_actions.setVisible(False)
                self._apply_review_empty_chrome(empty_db=True)
            else:
                self._apply_review_empty_chrome(empty_db=False, no_matches=total_in_db is not None)
                if total_in_db is None:
                    self.lbl_empty_title.setText("暂时无法读取发票记录")
                    self.lbl_guide.setText("数据库查询失败，请重试；此状态不表示数据为空")
                else:
                    self.lbl_empty_title.setText("没有匹配的发票")
                    self.lbl_guide.setText("请清空搜索词或重置筛选条件")
                self.lbl_guide.setStyleSheet("color: #6B7280; line-height: 1.5; border: none; padding: 0px; background-color: transparent;")
                self.lbl_guide.setVisible(True)
                self.empty_onboarding_widget.setVisible(False)
                self.empty_filter_actions.setVisible(total_in_db is not None)

            self.left_stack.setCurrentWidget(self.empty_widget)
            self.current_invoice = None
            self.current_preview_docs = []
            self.current_preview_index = 0
            self._preview_empty_message = "没有匹配的发票" if total_in_db else "请选择一张发票查看原件"
            self._performance_mark_list("preview_trigger")
            self._update_document_preview()
            self._clear_detail_form()
            self._set_selection_total_status([])
            self._set_right_panel_state(False)
        else:
            self.left_stack.setCurrentWidget(self.table)
            self._apply_review_empty_chrome(empty_db=False)
            if not append:
                target_row = -1
                if prev_id is not None:
                    for idx, inv in enumerate(self.invoices_list):
                        if inv.get("id") == prev_id:
                            target_row = idx
                            break

                # A sorted table reorders rows, so resolve the selection by id.
                if target_row != -1 and getattr(self, "_column_sort_state", None) is not None:
                    target_row = self._table_row_for_invoice_id(
                        self.invoices_list[target_row].get("id")
                    )
                # Clear selection and focus to prevent carryover of multi-selection
                self.table.clearSelection()
                self.table.setCurrentItem(None)
                if self.table.selectionModel() is not None:
                    self.table.selectionModel().clearCurrentIndex()

                if target_row == -1 and len(self.invoices_list) > 0:
                    # A delete/mutation explicitly supplies the next row hint. If
                    # filtering removed the previous selection there is no such
                    # hint: select the first visible row, not a stale index.
                    hint = getattr(self, "_select_row_hint", -1)
                    if hint < 0 and prev_id is None:
                        hint = prev_row
                    if hint >= 0:
                        target_row = min(hint, len(self.invoices_list) - 1)
                    else:
                        target_row = 0
                # Consume the hint after use so it doesn't affect unrelated reloads
                self._select_row_hint = -1
                if target_row != -1:
                    self.table.blockSignals(True)
                    try:
                        self._apply_single_row_selection(target_row)
                    finally:
                        self.table.blockSignals(False)
                    self._ensure_single_row_selection(target_row)
                    self._on_table_selection_changed()
                    selection_model = self.table.selectionModel()
                    if selection_model is not None and not selection_model.selectedRows():
                        self._apply_single_row_selection(target_row)
                        self._on_table_selection_changed()
            self._set_right_panel_state(True)

        # Synchronously refresh the status bar to reflect the current limited-load state,
        # because _on_table_selection_changed uses QTimer.singleShot(0) which may not
        # fire until the next event loop iteration.
        selected = self.table.selectionModel().selectedRows() if hasattr(self, "table") else []
        self._update_record_header_summary(total_matching=total_matching)
        self._set_selection_total_status(selected)
        if performance_trace is not None:
            performance_trace.mark("layout_schedule")

        self.write_log(
            f"[性能] 发票列表刷新: db={db_elapsed_ms}ms "
            f"filter={filter_elapsed_ms}ms render={render_elapsed_ms}ms "
            f"rows={len(self.invoices_list)}"
        )
        if performance_trace is not None:
            performance_trace.finish(
                rows=len(self.invoices_list),
                db_ms=db_elapsed_ms,
                filter_ms=filter_elapsed_ms,
                render_ms=render_elapsed_ms,
                sorting_enabled=self.table.isSortingEnabled(),
            )
        self._performance_list_trace = None

    def _load_claims(self, selected_claim_id=None):
        """Populate the claim groups dropdown from DB."""
        if selected_claim_id is not None:
            self._quick_claim_target_id = selected_claim_id
        current_claim_id = selected_claim_id
        if current_claim_id is None and hasattr(self, "combo_claims"):
            current_claim_id = self.combo_claims.currentData()
        if current_claim_id == self._NEW_CLAIM_VALUE:
            current_claim_id = None
        try:
            claims = self.db.list_claim_groups()
        except Exception as e:
            _log.error("Failed to load claim groups from DB: %s", e)
            claims = []

        self.combo_claims.blockSignals(True)
        self.combo_claims.clear()
        for c in claims:
            period = ""
            if c.get("period_start") or c.get("period_end"):
                period = f" - {c.get('period_start')}~{c.get('period_end')}"
            status_label = {
                "exported": " · 已导出锁定",
                "reimbursed": " · 已报销",
            }.get(str(c.get("status") or "draft"), "")
            display_text = f"{c.get('name')}{period}{status_label}"
            self.combo_claims.addItem(display_text, c.get("id"))
        self.combo_claims.addItem("＋ 新建报销组…", self._NEW_CLAIM_VALUE)
        if current_claim_id is not None:
            idx = self.combo_claims.findData(current_claim_id)
            if idx >= 0:
                self.combo_claims.setCurrentIndex(idx)
        elif len(claims) > 1:
            self.combo_claims.setCurrentIndex(-1)
        self.combo_claims.blockSignals(False)
        if hasattr(self._detail_panel, "claim_empty_hint"):
            self._detail_panel.claim_empty_hint.setVisible(not claims)
        self._update_claim_total()
        if hasattr(self, "combo_export_claims"):
            self._refresh_export_page()

    def _fit_review_claim_target_width(self) -> None:
        """Size the review target combo to show the selected claim name fully."""
        target = getattr(self, "review_claim_target", None)
        if target is None:
            return
        text = target.currentText().strip()
        width = 140
        if text:
            width = target.fontMetrics().horizontalAdvance(text) + 52
        target.setMinimumWidth(max(140, min(260, width)))

    def _update_claim_total(self):
        if not hasattr(self, "lbl_claim_total"):
            return
        claim_idx = self.combo_claims.currentIndex() if hasattr(self, "combo_claims") else -1
        if hasattr(self, "review_claim_target"):
            self.review_claim_target.setCurrentIndex(claim_idx)
            self.review_claim_target.setToolTip(f"加入目标：{self.combo_claims.currentText() or '尚未选择'}\nCtrl+G 仅加入当前发票")
            self._fit_review_claim_target_width()
        if claim_idx < 0:
            self.lbl_claim_total.setText("加入目标：尚未选择")
            if hasattr(self._detail_panel, "lbl_claim_assignment"):
                self._detail_panel.lbl_claim_assignment.set_value(
                    (self._get_invoice_claim_group(self.current_invoice) or "未关联报销组") if self.current_invoice else "未关联报销组"
                )
                self._detail_panel.btn_claim_assignment.setText("选目标")
            if hasattr(self, "btn_add_to_claim"):
                self.btn_add_to_claim.setText("加入")
                self.btn_add_to_claim.setToolTip("请先选择报销组")
                self.btn_add_to_claim.setEnabled(False)
            if hasattr(self, "btn_export"):
                self.btn_export.setEnabled(False)
            if hasattr(self, "btn_delete_claim"):
                self.btn_delete_claim.setEnabled(False)
            return
        claim_id = self.combo_claims.itemData(claim_idx)
        if claim_id == self._NEW_CLAIM_VALUE:
            self._detail_panel._set_new_claim_input_visible(True, focus=False)
            self.lbl_claim_total.setText("输入名称并确认后即可加入发票")
            if hasattr(self._detail_panel, "lbl_claim_assignment"):
                self._detail_panel.lbl_claim_assignment.set_value(
                    (self._get_invoice_claim_group(self.current_invoice) or "未关联报销组") if self.current_invoice else "未关联报销组"
                )
                self._detail_panel.btn_claim_assignment.setText("选目标")
            self.btn_add_to_claim.setText("加入")
            self.btn_add_to_claim.setEnabled(False)
            self.btn_export.setEnabled(False)
            self.btn_delete_claim.setEnabled(False)
            return

        self._detail_panel._set_new_claim_input_visible(False)
        try:
            invoices = self.db.get_claim_invoices(claim_id)
        except Exception as exc:
            _log.debug("Failed to calculate claim total: %s", exc)
            invoices = []

        group_name = self.combo_claims.currentText().strip()
        if " - " in group_name:
            group_name = group_name.split(" - ", 1)[0]

        from ..reimbursement import amount_total, currency_total
        count, total, has_missing = amount_total(invoices)
        suffix = "，部分金额缺失" if has_missing else ""
        self.lbl_claim_total.setText(f"目标组：{group_name}\n{count} 条记录 · 合计 {currency_total(financial_rows(invoices))}{suffix}")
        self.lbl_claim_total.setToolTip(group_name)
        if hasattr(self._detail_panel, "lbl_claim_assignment"):
            self._detail_panel.lbl_claim_assignment.set_value(
                (self._get_invoice_claim_group(self.current_invoice) or "未关联报销组") if self.current_invoice else "未关联报销组"
            )
            self._detail_panel.btn_claim_assignment.setText("选目标")

        if hasattr(self, "btn_add_to_claim"):
            existing_group = ""
            can_add = False
            if getattr(self, "current_invoice", None):
                inv_id = self.current_invoice.get("id")
                existing_group = self._get_invoice_claim_group(self.current_invoice)
                try:
                    can_add = self.db.count_claim_links(inv_id) == 0
                except Exception as exc:
                    _log.debug("Failed to inspect invoice claim links: %s", exc)
            elif hasattr(self, "table") and self.table.selectionModel():
                for index in self.table.selectionModel().selectedRows():
                    invoice = self.invoices_list[index.row()]
                    if is_pending_evidence_invoice(invoice):
                        continue
                    try:
                        if self.db.count_claim_links(invoice.get("id")) == 0:
                            can_add = True
                            break
                    except Exception as exc:
                        _log.debug("Failed to inspect selected invoice claim links: %s", exc)
            if can_add:
                self.btn_add_to_claim.setText("加入")
                self.btn_add_to_claim.setToolTip(f"将当前选中的未归组发票加入“{group_name}”；Ctrl+G 仅加入当前行")
            else:
                self.btn_add_to_claim.setText("已加入")
                self.btn_add_to_claim.setToolTip("当前发票已有报销组，不能重复加入")
            self.btn_add_to_claim.setEnabled(can_add)
        if hasattr(self, "btn_export"):
            self.btn_export.setEnabled(count > 0)
        if hasattr(self, "btn_delete_claim"):
            self.btn_delete_claim.setEnabled(count == 0)
            self.btn_delete_claim.setToolTip(
                "删除当前空报销组" if count == 0 else "当前报销组有关联记录，不能删除"
            )
        if hasattr(self, "combo_export_claims") and self.combo_export_claims.count() > 0:
            export_idx = self.combo_export_claims.findData(claim_id)
            if export_idx >= 0 and self.combo_export_claims.currentIndex() != export_idx:
                self.combo_export_claims.blockSignals(True)
                self.combo_export_claims.setCurrentIndex(export_idx)
                self.combo_export_claims.blockSignals(False)
            self._sync_export_claim_selection()

    def _clear_detail_form(self):
        # Reset right hand details form to generic empty/placeholder state.
        self._suspend_dirty_tracking = True
        self.current_invoice = None
        self._invoice_snapshot = None
        self._detail_panel.clear_detail()
        if hasattr(self, "txt_invoice_reason_inline"):
            self.txt_invoice_reason_inline.blockSignals(True)
            self.txt_invoice_reason_inline.clear()
            self.txt_invoice_reason_inline.setEnabled(False)
            self.txt_invoice_reason_inline.setPlaceholderText("选择单张发票后编辑事由")
            self.txt_invoice_reason_inline.blockSignals(False)
            self._invoice_reason_editor_baseline = ""
            self._invoice_reason_editor_custom_reason = None
        self._set_right_panel_state(False)
        if hasattr(self, "action_copy_number"):
            self.action_copy_number.setEnabled(False)
            self.action_locate_file.setEnabled(False)
            self.action_open_dir.setEnabled(False)
        self._suspend_dirty_tracking = False

    def _format_status_count_prefix(self) -> str:
        """Return the leading count segment for the status bar, reflecting limited-load state."""
        shown = len(self.invoices_list)
        if self._limited_first_load_active and self._limited_first_load_total > shown:
            return f"当前显示 {shown} / {self._limited_first_load_total} 张｜首屏限量加载"
        return f"当前筛选 {shown} 张"

    def _set_selection_total_status(self, selected_indexes):
        generation = getattr(self, "_selection_summary_generation", 0) + 1
        self._selection_summary_generation = generation
        if not selected_indexes:
            prefix = self._format_status_count_prefix()
            self.lbl_status_left.setText(prefix)
            self.lbl_status_left.setToolTip(prefix)
            self._update_record_header_summary(selected_count=0)

            mid_text = "未选择发票"
            self.lbl_status_middle.setText(mid_text)
            self.lbl_status_middle.setToolTip(mid_text)
            return

        def calculate_async():
            if generation != self._selection_summary_generation:
                return
            if getattr(self, "_shutdown_requested", False) or not hasattr(self, "invoices_list") or not self.invoices_list:
                return
            rows = []
            for idx in selected_indexes:
                try:
                    if 0 <= idx.row() < len(self.invoices_list):
                        rows.append(self.invoices_list[idx.row()])
                except Exception:
                    pass
            if not rows:
                return
            prefix = self._format_status_count_prefix()
            rows = financial_rows(rows)
            count, total, has_missing = amount_total(rows)
            suffix = " (部分金额缺失)" if has_missing else ""

            self.lbl_status_left.setText(prefix)
            self.lbl_status_left.setToolTip(prefix)
            self._update_record_header_summary(selected_count=count)

            mid_text = f"已选中 {count} 张｜合计 {currency_total(rows)}{suffix}"
            self.lbl_status_middle.setText(mid_text)
            self.lbl_status_middle.setToolTip(mid_text)

        QTimer.singleShot(0, calculate_async)

    def _update_closing_card(self, inv):
        if not inv:
            self._detail_panel.set_closing_status()
            return
        inv_num = str(inv.get("invoice_number") or "").strip()
        inv_date = str(inv.get("expense_date") or inv.get("invoice_date") or "").strip()
        seller = str(inv.get("seller_name") or "").strip()
        total_amt = str(inv.get("total_amount") or "").strip()
        status = inv.get("review_status") or "to_review"
        missing = not inv_num or not inv_date or not seller or not total_amt
        self._detail_panel.set_closing_status(
            missing_fields=missing, is_error=(status == "error" and not missing)
        )

    def _on_table_selection_changed(self):
        if getattr(self._detail_panel, "_inline_edit_field", None):
            self._detail_panel._cancel_inline_edit()
        # Triggered when users select table rows. Handles single and multi-selection modes.
        if not self._persist_invoice_note():
            current_id = self.current_invoice["id"]
            for row, inv in enumerate(self.invoices_list):
                if inv["id"] == current_id:
                    self.table.blockSignals(True)
                    self._ensure_single_row_selection(row)
                    self.table.blockSignals(False)
                    break
            return
        selected_indexes = self.table.selectionModel().selectedRows()
        num_selected = len(selected_indexes)

        if num_selected == 0:
            self._preview_empty_message = "请选择一张发票查看原件"
            self._clear_detail_form()
            self._set_selection_total_status([])
            self.current_preview_docs = []
            self.current_preview_index = 0
            self._performance_mark_list("preview_trigger")
            self._update_document_preview()
            self._update_claim_total()
            self._sync_redownload_entry_state()
            return

        self._set_selection_total_status(selected_indexes)

        self.btn_app.setEnabled(True)
        self.btn_ign.setEnabled(True)
        self.btn_err.setEnabled(True)
        self.btn_rev.setEnabled(True)
        self.btn_inline_more.setEnabled(True)
        self.btn_add_to_claim.setEnabled(True)

        if hasattr(self, "action_inline_delete") and num_selected > 0:
            first_inv = self.invoices_list[selected_indexes[0].row()]
            if first_inv.get("is_deleted") == 1:
                self.action_inline_delete.setText("恢复发票")
            else:
                self.action_inline_delete.setText("删除发票")

        if hasattr(self, "btn_delete_invoice") and num_selected > 0:
            first_inv = self.invoices_list[selected_indexes[0].row()]
            if first_inv.get("is_deleted") == 1:
                self.btn_delete_invoice.setText(" 恢复发票")
                self.btn_delete_invoice.setProperty("variant", "secondary")
            else:
                self.btn_delete_invoice.setText(" 删除发票")
                self.btn_delete_invoice.setProperty("variant", "danger")
            self._refresh_widget_style(self.btn_delete_invoice)

        if num_selected == 1:
            row_idx = selected_indexes[0].row()
            inv = self.invoices_list[row_idx]
            self.current_invoice = inv
            self._suspend_dirty_tracking = True

            # Fetch core values
            inv_id = str(inv.get("id", ""))
            inv_num = str(inv.get("invoice_number") or "")
            inv_date = str(inv.get("invoice_date") or "")
            expense_date = str(inv.get("expense_date") or "")
            date_source = str(inv.get("date_source") or "")
            display_date = expense_date or inv_date
            seller = str(inv.get("seller_name") or "")
            buyer = str(inv.get("buyer_name") or "")
            total_amt = str(inv.get("total_amount") or "")
            category = str(inv.get("category") or "未分类")
            status = inv.get("review_status") or "to_review"
            att_path = str(inv.get("attachment_path") or "")

            # Populate form fields via panel
            date_source_disp = {
                "travel_date": "乘车日期",
                "invoice_date": "开票日期",
                "legacy": "历史数据",
                "service_date": "服务日期",
                "payment_date": "付款日期",
            }.get(date_source, date_source)
            mail_uid = inv.get("mail_uid")
            download_url = str(inv.get("download_url") or "").strip()
            has_file = bool(att_path)
            has_url = bool(download_url)

            self._performance_mark_list("detail_binding")
            self._detail_panel.set_form_fields(
                inv_id=inv_id, number=inv_num, date=display_date,
                invoice_date=inv_date, date_source=date_source_disp,
                seller=seller, buyer=buyer, amount=total_amt, category=category,
                subject=str(inv.get("mail_subject") or ""),
                item_name=str(inv.get("item_name") or ""),
                full_path=att_path,
                url=_mask_url(inv.get("download_url") or ""),
                category_memory_allowed=not is_pending_evidence_invoice(inv) and not inv.get("is_deleted"),
            )
            category_origin = {"manual": "手动修改", "seller_preference": "来自商户分类记忆", "rule": "自动分类"}
            origin = category_origin.get(inv.get("category_source"), "")
            self._detail_panel.lbl_core_category.setToolTip(category + ("\n" + origin if origin else ""))
            self._detail_panel.set_attachment_state(
                has_file=has_file, has_url=has_url,
                file_name=Path(att_path).name if att_path else "",
                file_path=att_path,
                can_download=(not att_path and (mail_uid is not None or download_url)),
            )
            self._update_supporting_docs_selector(inv)
            self._set_invoice_reason_editor(inv)

            # Note via panel
            note_content = str(inv.get("confirmed_note") or "").strip()
            self._detail_panel.set_note(note_content)

            buyer_check_warning = self._buyer_warning(inv)
            # Update summary card via panel
            self._detail_panel.set_summary(
                amount=total_amt, currency=inv.get("currency"), status=status, date=display_date,
                category=category, seller=seller, number=inv_num,
                buyer_warning=buyer_check_warning,
                date_warning=get_date_warning(inv),
            )
            if buyer_check_warning.startswith("购买方抬头不匹配"):
                # Buyer title risk surfaced near buyer field, not in summary card.
                cfg = load_config_safe()
                expected = str(cfg.get("reimbursement", {}).get("buyer_name") or "").strip()
                self.txt_buyer.setToolTip(f"抬头不匹配 — 期望抬头：{expected}\n实际抬头：{buyer}")
            else:
                self.txt_buyer.setToolTip(buyer if buyer else "")


            if not buyer.strip():
                self.txt_buyer.setPlaceholderText("待补全")
            else:
                self.txt_buyer.setPlaceholderText("")

            date_warn = get_date_warning(inv)
            self.lbl_date_warning.setText(date_warn)
            self.lbl_date_warning.setVisible(bool(date_warn))
            self._update_status_badge(status)

            if hasattr(self, "action_copy_number"):
                has_num = bool(inv_num)
                has_att = bool(att_path)
                self.action_copy_number.setEnabled(has_num)
                self.action_locate_file.setEnabled(has_att)
                self.action_open_dir.setEnabled(has_att)

            self._detail_panel.set_single_selection_state()
            self.btn_open_file.setEnabled(bool(att_path))

            self._invoice_snapshot = self._get_invoice_snapshot(inv)
            self._suspend_dirty_tracking = False
            self._update_save_button_state()

            if hasattr(self, "lbl_closing_desc"):
                self._update_closing_card(inv)

            # Update preview documents
            from .helpers import resolve_invoice_documents_with_evidence
            self.current_preview_docs = resolve_invoice_documents_with_evidence(inv, self.db, RUNTIME_DIR)
            self.current_preview_index = 0
            self._preview_empty_message = "当前发票没有可预览的原件"
            if self.current_preview_docs:
                self._preview_empty_message = "请选择一张发票查看原件"
            self._performance_mark_list("preview_trigger")
            self._update_document_preview()
        else:
            self._preview_empty_message = "已选择多张发票，请选择单张查看原件"
            self._performance_mark_list("detail_binding")
            self._clear_detail_form()
            self._detail_panel.set_multi_selection_state(num_selected)
            self.current_preview_docs = []
            self.current_preview_index = 0
            self._performance_mark_list("preview_trigger")
            self._show_preview_status(self._preview_empty_message)
            if hasattr(self, "lbl_closing_desc"):
                self.lbl_closing_desc.setText("已选中多张发票，请使用下方或右键菜单进行批量操作")

        self._update_claim_total()
        self._sync_redownload_entry_state()

    def _show_table_context_menu(self, pos):
        selected_indexes = self.table.selectionModel().selectedRows()
        if not selected_indexes:
            return

        menu = QMenu(self)

        # Check if all selected are deleted
        all_deleted = True
        for idx in selected_indexes:
            inv = self.invoices_list[idx.row()]
            if inv.get("is_deleted") != 1:
                all_deleted = False
                break

        if all_deleted:
            action_restore = menu.addAction(" 恢复发票")
            action_restore.triggered.connect(self._restore_selected_invoices)
        else:
            # Multi-select friendly claim linking options
            claim_idx = self.combo_claims.currentIndex()
            if claim_idx >= 0:
                claim_name = self.combo_claims.currentText()
                action_link = menu.addAction(f"关联报销组: {claim_name}")
                action_link.triggered.connect(self._link_invoices_to_claim)

                action_unlink = menu.addAction(" 从当前报销组取消关联")
                action_unlink.triggered.connect(self._unlink_selected_invoices)
                menu.addSeparator()

            # Batch review status configuration submenu
            menu_status = menu.addMenu(" 批量设置审核状态")
            action_app = menu_status.addAction(" 已通过")
            action_app.triggered.connect(lambda: self._set_selected_status(APPROVED))
            action_ign = menu_status.addAction(" 已忽略")
            action_ign.triggered.connect(lambda: self._set_selected_status(IGNORED))
            action_err = menu_status.addAction(" 异常")
            action_err.triggered.connect(lambda: self._set_selected_status(ERROR))
            action_rev = menu_status.addAction(" 待审核")
            action_rev.triggered.connect(lambda: self._set_selected_status(TO_REVIEW))
            menu.addSeparator()

            action_reparse = menu.addAction(" 重新解析发票")
            action_reparse.triggered.connect(self._reparse_selected_invoices)
            action_redownload = menu.addAction(" 重新下载发票")
            action_redownload.setEnabled(
                not getattr(self, "_redownload_worker", None)
                and not getattr(self, "_shutdown_requested", False)
            )
            action_redownload.triggered.connect(self._redownload_selected_invoices)
            menu.addSeparator()
            action_delete = menu.addAction(" 删除发票")
            action_delete.triggered.connect(self._delete_selected_invoices)

        menu.exec(self.table.mapToGlobal(pos))

    def _capture_selection_row_hint(self) -> int:
        """Return the first valid selected row for post-refresh selection fallback."""
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return -1

        selected_indexes = selection_model.selectedRows(0)
        if not selected_indexes:
            selected_indexes = selection_model.selectedIndexes()

        rows = {
            index.row()
            for index in selected_indexes
            if 0 <= index.row() < len(self.invoices_list)
        }
        return min(rows) if rows else -1

    def _capture_live_selection_invoice_id(self):
        """Capture the current table selection by invoice identity.

        ``current_invoice`` can be stale while a worker is running.  The table
        selection is the live user state, so it is the only source used for
        post-worker identity restoration.
        """
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return None

        selected_indexes = selection_model.selectedRows(0)
        if not selected_indexes:
            selected_indexes = selection_model.selectedIndexes()
        rows = {
            index.row()
            for index in selected_indexes
            if 0 <= index.row() < len(self.invoices_list)
        }
        if not rows:
            return None

        current_row = self.table.currentRow()
        target_row = current_row if current_row in rows else min(rows)
        return self.invoices_list[target_row].get("id")

    def _reparse_selected_invoices(self):
        """Start one immutable background reparse batch for selected invoices."""
        if getattr(self, "_shutdown_requested", False):
            return None
        worker = getattr(self, "_reparse_worker", None)
        if worker is not None:
            return worker

        selection_model = self.table.selectionModel()
        selected_indexes = selection_model.selectedRows() if selection_model is not None else []
        if not selected_indexes:
            return None

        snapshots: list[ReparseInvoiceSnapshot] = []
        for index in selected_indexes:
            row = index.row()
            if 0 <= row < len(self.invoices_list):
                snapshot = ReparseInvoiceSnapshot.from_mapping(self.invoices_list[row])
                if snapshot.invoice_id > 0:
                    snapshots.append(snapshot)
        if not snapshots:
            return None

        if not self._try_begin_data_operation("重新解析发票"):
            return None

        self._reparse_request_id += 1
        request_id = self._reparse_request_id
        worker = None
        try:
            request = InvoiceReparseRequest.from_values(
                request_id,
                snapshots,
                self.db_path,
                RUNTIME_DIR,
                deepcopy(self.config.get("categories", {})),
            )
            worker = InvoiceReparseWorker(request, parent=self)
            self._reparse_worker = worker
            worker.log.connect(self._reparse_log_received)
            worker.progress.connect(self._reparse_progress)
            worker.result.connect(
                lambda result, request_id=request_id: self._reparse_finished(result, request_id)
            )
            worker.error.connect(
                lambda message, request_id=request_id: self._reparse_error(message, request_id)
            )
            worker.finished.connect(
                lambda request_id=request_id: self._reparse_thread_done(request_id)
            )
            self.statusBar().showMessage(f"正在重新解析发票：0/{len(snapshots)}")
            worker.start()
        except Exception:
            self._reparse_worker = None
            self._end_data_operation("重新解析发票")
            if worker is not None:
                worker.deleteLater()
            raise
        return worker

    def _reparse_log_received(self, message: str) -> None:
        if not self._worker_callback_allowed():
            return
        self.write_log(message)

    def _reparse_progress(self, progress: dict) -> None:
        if not self._worker_callback_allowed():
            return
        processed = int(progress.get("processed", 0) or 0)
        total = int(progress.get("total", 0) or 0)
        self.statusBar().showMessage(f"正在重新解析发票：{processed}/{total}")

    def _reparse_render_result(self, result: dict) -> None:
        result = result or {}
        count = int(result.get("requested_count", 0) or 0)
        processed = int(result.get("processed_count", 0) or 0)
        success_count = int(result.get("success_count", 0) or 0)
        missing_files = list(result.get("missing_files") or ())
        duplicate_conflicts = list(result.get("duplicate_conflicts") or ())
        parse_failed_files = list(result.get("parse_failed_files") or ())

        self._select_row_hint = self._capture_selection_row_hint()
        self._load_invoices()
        self._load_claims()
        self._on_table_selection_changed()

        if result.get("cancelled"):
            self.statusBar().showMessage(
                f"重新解析已取消，已完成 {processed}/{count} 张",
                8000,
            )
            return

        msg = f"已完成 {count} 张发票的重新解析流程！\n\n成功重新解析并更新: {success_count} 张"
        if missing_files:
            msg += f"\n\n以下发票的本地文件不存在:\n" + "\n".join(missing_files[:10])
            if len(missing_files) > 10:
                msg += f"\n... 以及其他 {len(missing_files)-10} 个文件"
        if duplicate_conflicts:
            msg += f"\n\n以下发票已处理重复记录:\n" + "\n".join(duplicate_conflicts[:10])
            if len(duplicate_conflicts) > 10:
                msg += f"\n... 以及其他 {len(duplicate_conflicts)-10} 个重复项"
        if parse_failed_files:
            msg += f"\n\n以下发票解析失败:\n" + "\n".join(parse_failed_files[:10])
            if len(parse_failed_files) > 10:
                msg += f"\n... 以及其他 {len(parse_failed_files)-10} 个文件"

        QMessageBox.information(self, "重新解析结果", msg)
        self.statusBar().clearMessage()
        self.write_log(
            f" [重新解析] 完成。成功: {success_count}, 重复处理: {len(duplicate_conflicts)}, "
            f"缺失文件: {len(missing_files)}, 失败: {len(parse_failed_files)}"
        )

    def _reparse_finished(self, result: dict, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._reparse_request_id:
            return
        self._end_data_operation("重新解析发票")
        self._reparse_render_result(result)

    def _reparse_error(self, message: str, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._reparse_request_id:
            return
        self._end_data_operation("重新解析发票")
        self.statusBar().clearMessage()
        QMessageBox.warning(self, "重新解析失败", message)
        self.write_log("注意 [重新解析] 后台任务失败，未完成本次重新解析")

    def _reparse_thread_done(self, request_id: int) -> None:
        worker = getattr(self, "_reparse_worker", None)
        if worker is None or request_id != self._reparse_request_id:
            return
        callbacks_allowed = self._worker_callback_allowed()
        self._end_data_operation("重新解析发票")
        self._reparse_worker = None
        delete_later = getattr(worker, "deleteLater", None)
        if callable(delete_later):
            delete_later()
        if callbacks_allowed and not self.statusBar().currentMessage().startswith("重新解析已取消"):
            self.statusBar().clearMessage()

    def _redownload_is_active(self) -> bool:
        """Return whether a redownload worker is still owned by this window."""
        return getattr(self, "_redownload_worker", None) is not None

    def _refresh_redownload_entry_style(self) -> None:
        button = getattr(self, "btn_retry_download", None)
        if button is None:
            return
        style = button.style()
        if style is not None:
            style.unpolish(button)
            style.polish(button)

    def _sync_redownload_entry_state(self) -> None:
        """Keep the detail retry entry disabled while a batch is owned."""
        button = getattr(self, "btn_retry_download", None)
        if button is None:
            return
        if self._redownload_is_active():
            if button.property("_redownload_idle_label") is None:
                button.setProperty("_redownload_idle_label", button.text())
            button.setText("重新下载中...")
            button.setEnabled(False)
            button.setProperty("busy", "true")
        else:
            idle_label = button.property("_redownload_idle_label")
            if idle_label:
                button.setText(str(idle_label))
                button.setProperty("_redownload_idle_label", None)
            invoice = getattr(self, "current_invoice", None) or {}
            has_file = bool(invoice.get("attachment_path"))
            has_url = bool(str(invoice.get("download_url") or "").strip())
            button.setEnabled(not has_file and has_url)
            button.setProperty("busy", "false")
        self._refresh_redownload_entry_style()

    def _start_redownload_request(
        self,
        request: InvoiceRedownloadRequest,
        *,
        result_handler,
        cancelled_handler,
        error_handler,
        status_message: str,
    ):
        """Own and start one redownload worker without exposing UI to it."""
        worker = None
        try:
            worker = InvoiceRedownloadWorker(request, parent=self)
            self._redownload_worker = worker
            self._sync_redownload_entry_state()
            worker.log.connect(self._redownload_log_received)
            worker.progress.connect(self._redownload_progress)
            worker.result.connect(
                lambda result, request_id=request.request_id: result_handler(result, request_id)
            )
            worker.cancelled.connect(
                lambda result, request_id=request.request_id: cancelled_handler(result, request_id)
            )
            worker.error.connect(
                lambda message, request_id=request.request_id: error_handler(message, request_id)
            )
            worker.finished.connect(
                lambda request_id=request.request_id: self._redownload_thread_done(request_id)
            )
            self.statusBar().showMessage(status_message)
            worker.start()
        except Exception:
            self._redownload_worker = None
            self._sync_redownload_entry_state()
            self._end_data_operation("重新下载发票")
            if worker is not None:
                worker.deleteLater()
            raise
        return worker

    def _redownload_selected_invoices(self):
        """Start one immutable, background batch redownload request."""
        if getattr(self, "_shutdown_requested", False):
            return None
        worker = getattr(self, "_redownload_worker", None)
        if worker is not None:
            # Keep ownership until the QThread has actually finished.  This
            # also makes repeated context-menu activation a no-op.
            return worker

        selection_model = self.table.selectionModel()
        selected_indexes = selection_model.selectedRows() if selection_model is not None else []
        if not selected_indexes:
            return None

        snapshots: list[RedownloadInvoiceSnapshot] = []
        for index in selected_indexes:
            row = index.row()
            if 0 <= row < len(self.invoices_list):
                invoice = self.invoices_list[row]
                snapshot = RedownloadInvoiceSnapshot.from_mapping(invoice)
                if snapshot.invoice_id > 0:
                    snapshots.append(snapshot)
        if not snapshots:
            return None

        if not self._try_begin_data_operation("重新下载发票"):
            return None

        self._redownload_request_id += 1
        request_id = self._redownload_request_id
        try:
            config_snapshot = getattr(self, "config", None)
            if config_snapshot is None:
                config_snapshot = load_config_safe()
            request = InvoiceRedownloadRequest.from_values(
                request_id,
                snapshots,
                self.db_path,
                RUNTIME_DIR,
                deepcopy(config_snapshot),
                mode=REDOWNLOAD_MODE_BATCH,
            )
        except Exception:
            self._end_data_operation("重新下载发票")
            raise
        return self._start_redownload_request(
            request,
            result_handler=self._redownload_finished,
            cancelled_handler=self._redownload_cancelled,
            error_handler=self._redownload_error,
            status_message="正在启动下载引擎并获取发票文件...",
        )

    def _redownload_log_received(self, message: str) -> None:
        if not self._worker_callback_allowed():
            return
        self.write_log(message)

    def _redownload_progress(self, progress: dict) -> None:
        if not self._worker_callback_allowed():
            return
        processed = int(progress.get("processed", 0) or 0)
        total = int(progress.get("total", 0) or 0)
        status = str(progress.get("status") or "processing")
        if progress.get("cancelled"):
            status = "正在取消"
        suffix = f"：{status}" if status not in {"processing", ""} else ""
        self.statusBar().showMessage(f"正在重新下载发票：{processed}/{total}{suffix}")

    def _redownload_render_result(self, result: dict, *, cancelled: bool = False) -> None:
        result = result or {}
        requested = int(result.get("requested_count", 0) or 0)
        completed = int(result.get("completed_count", 0) or 0)
        buckets = dict(result.get("buckets") or {})
        failure_details = list(result.get("failure_details") or ())
        live_selection_id = self._capture_live_selection_invoice_id()
        self._select_row_hint = self._capture_selection_row_hint()
        self._load_invoices(preserve_invoice_id=live_selection_id)
        self._load_claims()
        self._on_table_selection_changed()
        self._sync_redownload_entry_state()

        if cancelled:
            self.statusBar().showMessage(
                f"重新下载已取消，已完成 {completed}/{requested} 张",
                8000,
            )
            self.write_log(
                f" [重新下载] 已取消。完成: {completed}/{requested}, "
                f"file_restored={int(buckets.get('file_restored', 0) or 0)}"
            )
            return

        msg = _format_redownload_bucket_summary(requested, buckets, failure_details)
        reread_count = int(result.get("reread_count", 0) or 0)
        reread_success_count = int(result.get("reread_success_count", 0) or 0)
        reread_failed_count = int(result.get("reread_failed_count", 0) or 0)
        no_url_count = int(result.get("no_url_count", 0) or 0)
        if reread_count:
            msg += (
                f"\n\n其中 {reread_count} 张需要重新读取邮件，"
                f"成功修复 {reread_success_count} 张，失败 {reread_failed_count} 张。"
            )
        if no_url_count:
            msg += f"\n\n{no_url_count} 张没有直接下载链接，已尝试从邮件重新读取。"

        if (
            int(buckets.get("download_failed", 0) or 0) > 0
            or (
                int(buckets.get("duplicate_only", 0) or 0) > 0
                and int(buckets.get("file_restored", 0) or 0) == 0
            )
        ):
            QMessageBox.warning(self, "重新下载结果", msg)
        else:
            QMessageBox.information(self, "重新下载结果", msg)
        self.statusBar().clearMessage()
        self.write_log(
            " [重新下载] 完成。"
            f"file_restored={int(buckets.get('file_restored', 0) or 0)} "
            f"metadata_refreshed={int(buckets.get('metadata_refreshed', 0) or 0)} "
            f"duplicate_only={int(buckets.get('duplicate_only', 0) or 0)} "
            f"download_failed={int(buckets.get('download_failed', 0) or 0)} "
            f"no_candidate_link={int(buckets.get('no_candidate_link', 0) or 0)} "
            f"回读邮件: {reread_success_count}/{reread_count}, "
            f"失败: {int(result.get('failed_count', 0) or 0)}"
        )

    def _redownload_finished(self, result: dict, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self._redownload_render_result(result, cancelled=False)

    def _redownload_cancelled(self, result: dict, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self._redownload_render_result(result, cancelled=True)

    def _redownload_error(self, message: str, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self.statusBar().clearMessage()
        QMessageBox.critical(self, "错误", sanitize_log_message(message))

    def _redownload_thread_done(self, request_id: int) -> None:
        worker = getattr(self, "_redownload_worker", None)
        if worker is None or request_id != self._redownload_request_id:
            return
        callbacks_allowed = self._worker_callback_allowed()
        self._end_data_operation("重新下载发票")
        self._redownload_worker = None
        # This callback is lifecycle-only.  It may clear worker ownership
        # during shutdown, but it must not re-touch normal GUI state then.
        if callbacks_allowed:
            self._sync_redownload_entry_state()
        delete_later = getattr(worker, "deleteLater", None)
        if callable(delete_later):
            delete_later()
        if getattr(self, "_redownload_shutdown_pending", False):
            self._redownload_shutdown_pending = False
            QTimer.singleShot(0, self.close)


    def _delete_selected_invoices(self):
        selected_indexes = self.table.selectionModel().selectedRows(0)
        if not selected_indexes:
            selected_indexes = self.table.selectionModel().selectedIndexes()
        if not selected_indexes:
            return

        # Deduplicate row numbers
        seen_rows = set()
        unique_indexes = []
        for idx in selected_indexes:
            r = idx.row()
            if 0 <= r < len(self.invoices_list) and r not in seen_rows:
                seen_rows.add(r)
                unique_indexes.append(idx)

        if not unique_indexes:
            return

        count = len(unique_indexes)
        reply = QMessageBox.question(
            self, "确认删除",
            f"确定要删除选中的 {count} 张发票吗？\n删除后发票将不会显示在列表中，但保留数据库恢复能力。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        success_count = 0
        for idx in unique_indexes:
            inv = self.invoices_list[idx.row()]
            inv_id = inv.get("id")
            if inv_id and self.db.soft_delete_invoice(inv_id):
                success_count += 1

        self.write_log(f" [删除发票] 成功删除 {success_count}/{count} 张发票。")
        self.statusBar().showMessage(f"成功删除 {success_count} 张发票", 4000)
        self._select_row_hint = self._capture_selection_row_hint()
        self._load_invoices()
        self._load_claims()

    def _restore_selected_invoices(self):
        selected_indexes = self.table.selectionModel().selectedRows(0)
        if not selected_indexes:
            selected_indexes = self.table.selectionModel().selectedIndexes()
        if not selected_indexes:
            return

        # Deduplicate row numbers
        seen_rows = set()
        unique_indexes = []
        for idx in selected_indexes:
            r = idx.row()
            if 0 <= r < len(self.invoices_list) and r not in seen_rows:
                seen_rows.add(r)
                unique_indexes.append(idx)

        if not unique_indexes:
            return

        count = len(unique_indexes)
        success_count = 0
        for idx in unique_indexes:
            inv = self.invoices_list[idx.row()]
            inv_id = inv.get("id")
            if inv_id and self.db.restore_invoice(inv_id):
                success_count += 1

        self.write_log(f" [恢复发票] 成功恢复 {success_count}/{count} 张发票。")
        self.statusBar().showMessage(f"成功恢复 {success_count} 张发票", 4000)
        self._select_row_hint = self._capture_selection_row_hint()
        self._load_invoices()
        self._load_claims()

    def _handle_detail_delete_clicked(self):
        selected_indexes = self.table.selectionModel().selectedRows()
        if not selected_indexes:
            return
        first_inv = self.invoices_list[selected_indexes[0].row()]
        if first_inv.get("is_deleted") == 1:
            self._restore_selected_invoices()
        else:
            self._delete_selected_invoices()

    def _open_local_path(self, path):
        """Open a local directory or file path using QDesktopServices safely."""
        success = False
        try:
            success = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as e:
            _log.error("Failed to open local path using QDesktopServices: %s", e)

        if not success:
            try:
                import os
                if hasattr(os, "startfile"):
                    # Resolve before ShellExecute so relative input cannot be
                    # interpreted against an unexpected working directory.
                    os.startfile(str(Path(path).resolve()))
            except Exception as ex:
                _log.error("Failed to open local path fallback startfile: %s", ex)

    def _resolve_attachment_path(self, attachment_path: str) -> Path | None:
        """Resolve a DB-stored attachment path to a real local file path."""
        if not attachment_path:
            return None
        return resolve_stored_path(attachment_path, RUNTIME_DIR)

    def _open_attachment(self):
        """Open attachment file locally using system default viewer safely."""
        if not self.current_invoice or not self.current_invoice.get("attachment_path"):
            return
        attachment_path = str(self.current_invoice.get("attachment_path") or "")
        file_path = self._resolve_attachment_path(attachment_path)
        if not file_path:
            return

        if not file_path.exists():
            QMessageBox.warning(
                self,
                "警告",
                f"文件不存在于路径:\n{file_path}\n\n原始记录:\n{attachment_path}",
            )
            return

        self._open_local_path(file_path)
        self.statusBar().showMessage(f"已成功加载本地附件: {file_path.name}", 2000)

    def _add_attachment_manually(self):
        if not self.current_invoice:
            return

        inv_id = self.current_invoice["id"]
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择发票原件",
            "",
            "发票文件 (*.pdf *.ofd *.png *.jpg *.jpeg);;所有文件 (*.*)"
        )
        if not file_path:
            return

        try:
            src_file = Path(file_path)
            ext = src_file.suffix.lower()

            inv_num = self.current_invoice.get("invoice_number") or ""
            inv_code = self.current_invoice.get("invoice_code") or ""
            code = inv_code or inv_num
            date_str = self.current_invoice.get("invoice_date") or self.current_invoice.get("mail_date") or "unknown_date"

            if "-" in date_str:
                date_dir_name = date_str[:10]
            else:
                date_dir_name = "unknown_date"

            dest_dir = RUNTIME_DIR / "attachments" / date_dir_name
            dest_dir.mkdir(parents=True, exist_ok=True)

            from scripts.invoice_fetch.attachment_handler import build_managed_attachment_name
            dest_name = build_managed_attachment_name(
                original_name=src_file.name,
                invoice_date=self.current_invoice.get("invoice_date"),
                expense_date=self.current_invoice.get("expense_date"),
                fallback_date=self.current_invoice.get("mail_date"),
                category=self.current_invoice.get("category"),
                total_amount=self.current_invoice.get("total_amount"),
                invoice_number=self.current_invoice.get("invoice_number"),
                role="原件",
            )
            if not dest_name.lower().endswith(ext):
                dest_name = os.path.splitext(dest_name)[0] + ext

            dest_path = dest_dir / dest_name
            if dest_path.exists():
                stem = dest_path.stem
                for n in range(1, 100):
                    cand = dest_dir / f"{stem}_{n}{ext}"
                    if not cand.exists():
                        dest_path = cand
                        break

            import shutil
            shutil.copy2(src_file, dest_path)

            h = hashlib.sha256()
            with open(dest_path, "rb") as f:
                while chunk := f.read(8192):
                    h.update(chunk)
            file_hash_val = h.hexdigest()

            rel_path = f"attachments/{date_dir_name}/{dest_path.name}"

            # Update DB
            self.db.update_invoice_file_paths(inv_id, attachment_path=rel_path, file_hash=file_hash_val)

            # Update memory state
            self.current_invoice["attachment_path"] = rel_path
            self.current_invoice["file_hash"] = file_hash_val

            # Refresh GUI and preview
            self._on_table_selection_changed()
            self.current_preview_docs = resolve_invoice_documents_with_evidence(self.current_invoice, self.db, RUNTIME_DIR)
            self.current_preview_index = 0
            self._update_document_preview()
            self._load_invoices()

            _log.info("用户手动补齐发票原件: invoice_id=%s, filename=%s", inv_id, dest_path.name)
            self.statusBar().showMessage("手动补齐原件成功", 3000)

        except Exception as e:
            _log.error("手动补齐原件失败: %s", e)
            QMessageBox.critical(self, "错误", f"补齐原件失败: {e}")

    def _add_evidence_manually(self):
        operation = "添加证明材料"
        if not self.current_invoice or not self._try_begin_data_operation(operation):
            return
        try:
            if not self._evidence_edit_ready() or is_pending_evidence_invoice(self.current_invoice):
                return
            self._add_evidence_file()
        finally:
            self._end_data_operation(operation)

    def _add_evidence_file(self):
        if not self.current_invoice:
            return
        from PySide6.QtWidgets import QFileDialog
        from ..evidence import material_paths
        from ..attachment_handler import build_managed_attachment_name
        import shutil

        inv_id = self.current_invoice["id"]
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择证明材料", "",
            "证明文件 (*.pdf *.ofd *.png *.jpg *.jpeg *.docx *.xlsx *.zip);;所有文件 (*.*)",
        )
        if not file_path:
            return
        dest_path = None
        saved = False
        try:
            src_file = Path(file_path)
            invoice = self.current_invoice
            date_str = str(invoice.get("invoice_date") or invoice.get("mail_date") or "unknown_date")
            date_dir_name = date_str[:10] if "-" in date_str else "unknown_date"
            dest_dir = RUNTIME_DIR / "attachments" / date_dir_name
            dest_dir.mkdir(parents=True, exist_ok=True)
            name = build_managed_attachment_name(
                original_name=src_file.name, invoice_date=invoice.get("invoice_date"),
                expense_date=invoice.get("expense_date"), fallback_date=invoice.get("mail_date"),
                category=invoice.get("category"), total_amount=invoice.get("total_amount"),
                invoice_number=invoice.get("invoice_number"), role="证明材料",
            )
            if not name.lower().endswith(src_file.suffix.lower()):
                name = os.path.splitext(name)[0] + src_file.suffix.lower()
            destination = dest_dir / name
            counter = 1
            while destination.exists():
                destination = dest_dir / f"{Path(name).stem}_{counter}{src_file.suffix.lower()}"
                counter += 1
            # Exclusive creation keeps cleanup scoped to this new copy.
            with destination.open("xb") as output, src_file.open("rb") as source:
                dest_path = destination
                shutil.copyfileobj(source, output)
            if not dest_path.stat().st_size:
                raise ValueError("证明文件为空，请选择有内容的文件。")
            rel_path = dest_path.relative_to(RUNTIME_DIR).as_posix()
            with self.db._atomic_savepoint():
                self.db._conn.execute("UPDATE invoices SET id=id WHERE 0")
                fresh = self.db.get_invoice(inv_id)
                if not fresh or is_pending_evidence_invoice(fresh):
                    raise ValueError("当前发票已删除或变为证明材料，请重新选择。")
                paths = material_paths(fresh.get("extra_paths"))
                paths.append(rel_path)
                self.db.update_invoice_file_paths(inv_id, extra_paths=paths)
            saved = True
            if self._refresh_after_evidence_change((inv_id,)):
                self.statusBar().showMessage("证明材料已添加，可通过“关联 / 解绑已有材料”供其他发票复用。", 6000)
            _log.info("Manual evidence added: invoice_id=%s", inv_id)
        except Exception as exc:
            if dest_path is not None and not saved:
                try:
                    dest_path.unlink()
                except OSError:
                    pass
            _log.error("Manual evidence add failed: %s", type(exc).__name__)
            QMessageBox.warning(self, "材料未添加", str(exc) if isinstance(exc, ValueError) else "未能保存材料，请重试。")

    def _retry_download_link(self):
        """Start the legacy detail-link retry without touching the GUI thread."""
        if getattr(self, "_shutdown_requested", False):
            return None
        worker = getattr(self, "_redownload_worker", None)
        if worker is not None:
            return worker

        invoice = getattr(self, "current_invoice", None)
        if not invoice:
            return None
        snapshot = RedownloadInvoiceSnapshot.from_mapping(invoice)
        if snapshot.invoice_id <= 0 or not snapshot.download_url.strip():
            return None

        if not self._try_begin_data_operation("重新下载发票"):
            return None

        self._redownload_request_id += 1
        request_id = self._redownload_request_id
        try:
            request = InvoiceRedownloadRequest.from_values(
                request_id,
                (snapshot,),
                self.db_path,
                RUNTIME_DIR,
                {},
                mode=REDOWNLOAD_MODE_DETAIL_LINK_RETRY,
            )
        except Exception:
            self._end_data_operation("重新下载发票")
            raise
        return self._start_redownload_request(
            request,
            result_handler=self._redownload_detail_finished,
            cancelled_handler=self._redownload_detail_cancelled,
            error_handler=self._redownload_detail_error,
            status_message="正在从链接尝试下载发票...",
        )

    def _redownload_detail_render_result(self, result: dict) -> None:
        result = result or {}
        requested = int(result.get("requested_count", 1) or 1)
        completed = int(result.get("completed_count", 0) or 0)
        if result.get("cancelled"):
            self.statusBar().showMessage(
                f"重新下载已取消，已完成 {completed}/{requested} 张",
                8000,
            )
            return

        self.statusBar().clearMessage()
        if not result.get("success"):
            QMessageBox.warning(
                self,
                "下载失败",
                "未能从链接获取官方 PDF/OFD，请尝试人工补齐原件。",
            )
            return

        live_selection_id = self._capture_live_selection_invoice_id()
        self._select_row_hint = self._capture_selection_row_hint()
        self._load_invoices(preserve_invoice_id=live_selection_id)
        self._load_claims()
        self._on_table_selection_changed()
        QMessageBox.information(self, "成功", "发票原件下载并关联成功！")

    def _redownload_detail_finished(self, result: dict, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self._redownload_detail_render_result(result)

    def _redownload_detail_cancelled(self, result: dict, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self._redownload_detail_render_result({**(result or {}), "cancelled": True})

    def _redownload_detail_error(self, _message: str, request_id: int) -> None:
        if not self._worker_callback_allowed() or request_id != self._redownload_request_id:
            return
        self._end_data_operation("重新下载发票")
        self.statusBar().clearMessage()
        QMessageBox.warning(
            self,
            "下载失败",
            "未能从链接获取官方 PDF/OFD，请尝试人工补齐原件。",
        )

    def _open_extra_docs(self):
        """Open the currently selected extra/unassociated supporting doc."""
        if not self.current_invoice:
            return

        if not hasattr(self, "supporting_doc_items") or not self.supporting_doc_items:
            QMessageBox.information(self, "提示", "未找到可供查看的证明材料文件。")
            return

        idx = self.combo_supporting_docs.currentIndex()
        if idx < 0 or idx >= len(self.supporting_doc_items):
            QMessageBox.information(self, "提示", "未找到可供查看的证明材料文件。")
            return

        item = self.supporting_doc_items[idx]
        file_path = item["path"]

        if file_path and file_path.exists():
            self._open_local_path(file_path)
            self.statusBar().showMessage(f"已打开证明材料: {file_path.name}", 2000)
        else:
            QMessageBox.warning(
                self,
                "警告",
                f"文件不存在于路径:\n{file_path}",
            )

    def _locate_attachment(self):
        """Open the folder containing the current attachment."""
        default_dir = RUNTIME_DIR / "attachments"
        attachment_path = ""
        file_path = None
        if self.current_invoice:
            attachment_path = str(self.current_invoice.get("attachment_path") or "")
            file_path = self._resolve_attachment_path(attachment_path)

        if file_path and file_path.is_file():
            target_dir = file_path.parent
        else:
            target_dir = default_dir
            target_dir.mkdir(parents=True, exist_ok=True)

        self._open_local_path(target_dir)
        self.statusBar().showMessage(f"已打开附件所在目录: {target_dir}", 2000)

    def _locate_attachment_file(self):
        """Open Explorer and highlight/select the current attachment file."""
        if not self.current_invoice or not self.current_invoice.get("attachment_path"):
            return
        attachment_path = str(self.current_invoice.get("attachment_path") or "")
        file_path = self._resolve_attachment_path(attachment_path)
        if not file_path or not file_path.exists():
            QMessageBox.warning(
                self,
                "警告",
                f"文件不存在于路径:\n{file_path}",
            )
            return

        import sys
        if sys.platform == "win32":
            try:
                import subprocess
                from ..windows_paths import windows_system_executable
                subprocess.run(
                    [windows_system_executable("explorer.exe"), "/select,", str(file_path.resolve())],
                    shell=False,
                    timeout=10,
                    check=False,
                )
                return
            except Exception as e:
                _log.error("Failed to run explorer /select: %s", e)

        self._open_local_path(file_path.parent)

    def _open_exports_directory(self):
        """Open global exports folder, write to status bar."""
        exports_dir = getattr(self, "_export_dir", None) or resolve_export_directory(self.config)
        exports_dir.mkdir(parents=True, exist_ok=True)
        self._open_local_path(exports_dir)
        self.statusBar().showMessage("已打开总导出 exports 目录", 3000)

    def _save_invoice_fields(self):
        if not self.current_invoice or not self._try_begin_data_operation("保存发票字段"):
            return False
        try:
            return self._save_invoice_fields_with_memory()
        finally:
            self._end_data_operation("保存发票字段")

    def _save_invoice_fields_with_memory(self):
        # Save manually edited metadata fields in the form to database.
        if not self.current_invoice:
            return False
        inv_id = self.current_invoice["id"]
        number = self.txt_number.text().strip()
        date = self.txt_date.text().strip()
        seller = self.txt_seller.text().strip()
        buyer = self.txt_buyer.text().strip()
        amount = self.txt_amount.text().strip()
        category = self.combo_category.currentText().strip()
        note = self.txt_note.toPlainText().strip()
        previous_category = str(self.current_invoice.get("category") or "").strip()
        remember = bool(self._detail_panel.remember_seller_category)

        if not amount:
            self.statusBar().showMessage("金额为空，已保存为待补全；标记通过前会再次确认。", 5000)
            self.write_log("注意 [手工补录] 当前记录金额为空，已按待补全材料保存。")

        saved = False
        try:
            success = self.db.update_invoice_fields(
                invoice_id=inv_id,
                invoice_number=number,
                expense_date=date,
                seller_name=seller,
                buyer_name=buyer,
                total_amount=amount,
                category=category,
                note=note,
                remember_seller_category=remember,
            )
            if not success:
                if getattr(self.db, "last_error", "") == "unique_conflict":
                    QMessageBox.warning(
                        self,
                        "保存失败",
                        "保存内容与已有发票重复，请检查发票号码、金额和销售方。",
                    )
                else:
                    QMessageBox.warning(self, "保存失败", "未能保存发票修改")
                return False

            saved = True
            message = "发票修改已保存"
            if (remember and category != previous_category and seller
                    and not is_pending_evidence_invoice(self.current_invoice)
                    and self.db.get_seller_category(seller) == category):
                message += "；已记住此销售方的分类"
            self.statusBar().showMessage(message, 5000)
            refreshed = self.db.get_invoice(inv_id)
            if refreshed:
                self.current_invoice = refreshed
                self._invoice_snapshot = self._get_invoice_form_snapshot()
            self._refresh_category_options(category)
            self._load_invoices(preserve_invoice_id=inv_id)
            self._detail_panel.set_dirty_state(False)
            self.btn_save_draft.setEnabled(False)
            return True
        except Exception as e:
            _log.error("Failed to save invoice edits: %s", type(e).__name__)
            message = "修改已保存，但界面未能刷新，请重新进入审核页。" if saved else "保存发票失败，请重试。"
            QMessageBox.critical(self, "错误", message)
            return saved

    def _approval_missing_fields(self, inv: dict) -> list[str]:
        missing = []
        if not str(inv.get("invoice_number") or "").strip():
            missing.append("发票号码")
        if not str(inv.get("total_amount") or "").strip():
            missing.append("金额")
        if not str(inv.get("expense_date") or inv.get("invoice_date") or "").strip():
            missing.append("费用日期")
        if not str(inv.get("attachment_path") or "").strip():
            missing.append("原件")
        return missing

    def _confirm_approve_incomplete_invoices(
        self,
        invoices: list[dict],
        skipped_evidence_count: int = 0,
    ) -> bool:
        incomplete = []
        has_missing_attachment = False
        for inv in invoices:
            missing = self._approval_missing_fields(inv)
            if missing:
                if "原件" in missing:
                    has_missing_attachment = True
                label = str(inv.get("invoice_number") or inv.get("seller_name") or f"ID {inv.get('id')}").strip()
                incomplete.append(f"- {label}: 缺 {', '.join(missing)}")

        if not incomplete and not skipped_evidence_count:
            return True

        preview = "\n".join(incomplete[:8])
        if len(incomplete) > 8:
            preview += f"\n... 另有 {len(incomplete) - 8} 条"
        selection_summary = ""
        if skipped_evidence_count:
            selection_summary = (
                f"将跳过 {skipped_evidence_count} 条待关联证明材料，"
                f"并处理 {len(invoices)} 条正式发票。\n\n"
            )
        missing_summary = (
            f"以下正式发票仍缺少关键信息：\n{preview}\n\n"
            if incomplete else ""
        )

        if len(invoices) == 1 and has_missing_attachment and len(incomplete) == 1:
            prompt_text = "该发票缺少本地原件文件，是否仍通过？"
        else:
            prompt_text = (
                selection_summary
                + missing_summary
                + "如果这是图片、receipt、水单或其他未识别材料，请确认原件和手工补录信息无误后再通过审核。是否继续标记为已通过？"
            )

        reply = QMessageBox.question(
            self,
            "确认通过审核",
            prompt_text,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def _animate_approval_feedback(self) -> None:
        """Pulse the persistent approval action after a successful status write."""
        button = getattr(getattr(self, "_detail_panel", None), "btn_app", None)
        if button is None:
            return
        previous = getattr(self, "_approval_feedback_animation", None)
        if previous is not None:
            previous.stop()
        duration = motion_duration(150)
        if duration == 0:
            effect = button.graphicsEffect()
            if isinstance(effect, QGraphicsOpacityEffect):
                effect.setOpacity(1.0)
            return
        effect = button.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(button)
            button.setGraphicsEffect(effect)
        effect.setOpacity(0.72)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(duration)
        animation.setStartValue(0.72)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.OutCubic)
        animation.finished.connect(lambda target=effect: target.setOpacity(1.0))
        self._approval_feedback_animation = animation
        animation.start()

    def _set_selected_status(self, status):
        """Set review status of all selected invoices, handles auto-advance selection."""
        if status == APPROVED and len(self.table.selectionModel().selectedRows()) > 1:
            return self._batch_approve_selected()
        if status == IGNORED and len(self.table.selectionModel().selectedRows()) > 1:
            return self._batch_ignore_selected()
        performance_trace = self._performance_probe.begin("review_action", status=status)
        result = {
            "success": 0,
            "evidence_only": 0,
            "not_found": 0,
            "other_failed": 0,
        }
        selected_indexes = self.table.selectionModel().selectedRows()
        if not selected_indexes:
            if performance_trace is not None:
                performance_trace.finish("no_selection", selected=0)
            return result

        max_row = -1
        row_indexes = []
        for idx in selected_indexes:
            row_indexes.append(idx.row())
            if idx.row() > max_row:
                max_row = idx.row()

        next_select_row = max_row + 1 - len(selected_indexes)
        selected_invoices = [self.invoices_list[row_idx] for row_idx in row_indexes]
        note = self.txt_note.toPlainText().strip() if len(selected_indexes) == 1 else "批量修改状态"

        actionable_invoices = selected_invoices
        if status == APPROVED:
            evidence_invoices = [
                inv for inv in selected_invoices if is_pending_evidence_invoice(inv)
            ]
            result["evidence_only"] = len(evidence_invoices)
            actionable_invoices = [
                inv for inv in selected_invoices if not is_pending_evidence_invoice(inv)
            ]
            if not actionable_invoices:
                QMessageBox.warning(
                    self,
                    "无法标记通过",
                    (
                        "待关联证明材料不能直接标记为已通过，"
                        "请先关联到主发票或补录为正式报销记录。"
                    ),
                )
                self.statusBar().showMessage(
                    f"已跳过 {result['evidence_only']} 条待关联证明材料。",
                    4000,
                )
                if performance_trace is not None:
                    performance_trace.finish("evidence_only", selected=len(selected_indexes))
                return result
            from ..amount_utils import parse_amount
            for invoice in actionable_invoices:
                try:
                    amount = str(invoice.get("total_amount") or "").strip()
                    expense_date = str(invoice.get("expense_date") or invoice.get("invoice_date") or "").strip()
                    if amount:
                        parse_amount(amount)
                    if expense_date and canonical_iso_date(expense_date) is None:
                        raise ValueError("expense date must be canonical YYYY-MM-DD")
                except ValueError:
                    QMessageBox.warning(self, "无法通过审核", "金额或费用日期格式无效，请先编辑修正。")
                    result["other_failed"] += 1
                    return result
            if not self._confirm_approve_incomplete_invoices(
                actionable_invoices,
                skipped_evidence_count=result["evidence_only"],
            ):
                cancel_message = "已取消标记通过，正式发票仍保持待审核。"
                if result["evidence_only"]:
                    cancel_message += f" 已跳过 {result['evidence_only']} 条待关联证明材料。"
                self.statusBar().showMessage(cancel_message, 4000)
                if performance_trace is not None:
                    performance_trace.finish("confirmation_cancelled", selected=len(selected_indexes))
                return result

        try:
            for inv in actionable_invoices:
                updated = self.db.update_invoice_review_status(inv["id"], status, note=note)
                if updated:
                    result["success"] += 1
                    continue
                error = getattr(self.db, "last_error", "")
                if error == "evidence_only":
                    result["evidence_only"] += 1
                elif error == "not_found":
                    result["not_found"] += 1
                else:
                    result["other_failed"] += 1

            if performance_trace is not None:
                performance_trace.mark("db_mutation")

            summary_parts = []
            if result["success"]:
                summary_parts.append(f"成功 {result['success']} 条")
            if result["evidence_only"]:
                summary_parts.append(f"跳过待关联证明材料 {result['evidence_only']} 条")
            if result["not_found"]:
                summary_parts.append(f"记录不存在 {result['not_found']} 条")
            if result["other_failed"]:
                summary_parts.append(f"失败 {result['other_failed']} 条")
            self.statusBar().showMessage("；".join(summary_parts), 4000)
            if status == APPROVED and result["success"]:
                self._animate_approval_feedback()
            self._load_invoices()
            if performance_trace is not None:
                performance_trace.mark("list_refresh")
            self._refresh_overview_page()

            num_rows = self.table.rowCount()
            if num_rows > 0:
                if status == APPROVED and result["success"] == 1 and len(selected_indexes) == 1:
                    for candidate_row in range(max(0, next_select_row), num_rows):
                        candidate = self.invoices_list[candidate_row]
                        if (candidate.get("review_status") or TO_REVIEW) == TO_REVIEW:
                            self._ensure_single_row_selection(candidate_row)
                            self.current_invoice = candidate
                            self._invoice_snapshot = self._get_invoice_snapshot(candidate)
                            break
                    else:
                        if next_select_row < 0:
                            next_select_row = 0
                        elif next_select_row >= num_rows:
                            next_select_row = num_rows - 1
                        self._ensure_single_row_selection(next_select_row)
                        self.current_invoice = self.invoices_list[next_select_row]
                        self._invoice_snapshot = self._get_invoice_snapshot(self.current_invoice)
                else:
                    if next_select_row < 0:
                        next_select_row = 0
                    elif next_select_row >= num_rows:
                        next_select_row = num_rows - 1
                    self._ensure_single_row_selection(next_select_row)
                    self.current_invoice = self.invoices_list[next_select_row]
                    self._invoice_snapshot = self._get_invoice_snapshot(self.current_invoice)
            else:
                self._clear_detail_form()
            if performance_trace is not None:
                performance_trace.finish("next_selection", selected=len(selected_indexes), success=result["success"])
            return result

        except Exception as e:
            _log.error("Failed to update status: %s", e)
            QMessageBox.critical(self, "错误", f"更新状态失败: {e}")
            result["other_failed"] += 1
            if performance_trace is not None:
                performance_trace.finish("failed", selected=len(selected_indexes))
            return result

    def _selected_batch_invoice_ids(self) -> tuple[int, ...]:
        rows = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        return tuple(self.invoices_list[row]["id"] for row in rows if 0 <= row < len(self.invoices_list))

    def _sync_batch_review_controls(self) -> None:
        if not all(hasattr(self, name) for name in ("batch_review_bar", "invoices_list", "review_page")):
            return
        from ..batch_review import batch_amount_summary
        ids = set(self._selected_batch_invoice_ids())
        rows = [row for row in self.invoices_list if row["id"] in ids]
        self.batch_review_bar.set_selection(len(rows), batch_amount_summary(rows))
        continuous = bool(self.review_page.property("hciContinuousReview"))
        self.btn_review_batch_menu.setEnabled(bool(self.invoices_list) and not continuous)
        self.action_select_loaded.setText(f"全选已加载 {len(self.invoices_list)} 张")
        self.action_approve_selected.setText(f"通过所选 {len(rows)} 张…")
        self.action_approve_selected.setEnabled(bool(rows))
        total = int(getattr(self, "_record_total_matching", 0) or 0)
        self.action_approve_filtered.setText(f"通过全部筛选结果 {total} 张…")
        self.action_approve_filtered.setEnabled(total > 0)
        self.batch_review_bar.setEnabled(not continuous)

    def _batch_approve_selected(self):
        return self._run_batch_approval(all_matching=False)

    def _batch_approve_filtered(self):
        return self._run_batch_approval(all_matching=True)

    def _run_batch_approval(self, *, all_matching: bool):
        from ..batch_review import prepare_batch_approval, apply_batch_approval, batch_skip_summary
        result = {"success": 0, "evidence_only": 0, "not_found": 0, "other_failed": 0, "skipped": 0}
        if self.center_stack.currentWidget() is not self.review_page:
            return result
        operation = "批量审核"
        if not self._try_begin_data_operation(operation):
            return result
        approval_completed = False
        try:
            if not self._persist_invoice_note():
                return result
            if (self.current_invoice and self._invoice_snapshot is not None
                    and self._get_invoice_form_snapshot() != self._invoice_snapshot):
                self.statusBar().showMessage("当前发票有未保存字段，请先保存或放弃修改后再批量审核。", 6000)
                return result
            if all_matching:
                query = self._build_review_query(status=self.current_filter_status)
                ids = self.db.list_review_invoice_ids(query)
                scope_text = "全部筛选结果（包括未加载记录）"
            else:
                ids = self._selected_batch_invoice_ids()
                scope_text = "所选已加载记录"
            if not ids:
                self.statusBar().showMessage("当前范围没有发票可处理。", 4000)
                return result
            plan = prepare_batch_approval(self.db, ids, deepcopy(self.config), RUNTIME_DIR)
            result["skipped"] = len(plan.skipped)
            result["evidence_only"] = sum("待关联证明材料" in item.reasons for item in plan.skipped)
            result["not_found"] = sum("记录不存在" in item.reasons for item in plan.skipped)
            text = (f"范围：{scope_text}\n共 {len(plan.requested_ids)} 张："
                    f"可通过 {len(plan.eligible_ids)} 张，跳过 {len(plan.skipped)} 张。\n"
                    "仅将检查通过的待审核记录标记为已通过，保留个人备注。")
            if plan.skipped:
                text += "\n\n跳过原因：" + batch_skip_summary(plan.skipped)
                text += "\n" + "\n".join(f"ID {item.invoice_id}：{'；'.join(item.reasons)}" for item in plan.skipped[:8])
                if len(plan.skipped) > 8:
                    text += f"\n另有 {len(plan.skipped) - 8} 张需逐张核对。"
            if not plan.eligible_ids:
                result["skipped"] = len(plan.skipped)
                result["evidence_only"] = sum("待关联证明材料" in item.reasons for item in plan.skipped)
                QMessageBox.information(self, "没有可批量通过的记录", text)
                self.statusBar().showMessage(f"本批 {len(plan.skipped)} 张记录需逐张核对，审核状态保持不变。", 6000)
                return result
            answer = QMessageBox.question(self, "确认批量通过", text + "\n\n是否继续？",
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes or getattr(self, "_shutdown_requested", False):
                message = "已取消批量审核，审核状态保持不变。"
                if result["evidence_only"]:
                    message += f" 已跳过 {result['evidence_only']} 条待关联证明材料。"
                self.statusBar().showMessage(message, 4000)
                return result
            previous_id = self._capture_live_selection_invoice_id()
            outcome = apply_batch_approval(self.db, plan, deepcopy(self.config), RUNTIME_DIR)
            approval_completed = True
            result["success"] = len(outcome.changed_ids)
            result["skipped"] = len(outcome.skipped)
            result["evidence_only"] = sum("待关联证明材料" in item.reasons for item in outcome.skipped)
            result["not_found"] = sum("记录不存在" in item.reasons for item in outcome.skipped)
            self._last_batch_approval_result = outcome
            if result["success"]:
                self._animate_approval_feedback()
            self._load_invoices(preserve_invoice_id=previous_id)
            self._refresh_overview_page()
            message = f"批量审核：通过 {result['success']} 张，跳过 {result['skipped']} 张。"
            if outcome.skipped:
                message += " " + batch_skip_summary(outcome.skipped)
            self.statusBar().showMessage(message, 10000)
            return result
        except Exception as exc:
            result["other_failed"] = 1
            _log.error("Batch review failed: %s", type(exc).__name__)
            message = ("批量审核已完成，但界面未能刷新。请刷新列表查看结果。" if approval_completed else
                       "未能完成批量审核，本批审核状态未写入。请检查数据库状态后重试。")
            QMessageBox.critical(self, "批量审核失败", message)
            return result
        finally:
            self._end_data_operation(operation)

    def _batch_ignore_selected(self):
        from ..batch_review import prepare_batch_ignore, apply_batch_ignore
        result = {"success": 0, "evidence_only": 0, "not_found": 0, "other_failed": 0, "skipped": 0}
        if self.center_stack.currentWidget() is not self.review_page or not self._try_begin_data_operation("批量忽略"):
            return result
        completed = False
        try:
            plan = prepare_batch_ignore(self.db, self._selected_batch_invoice_ids())
            result["skipped"] = len(plan.skipped)
            if not plan.eligible_ids:
                self.statusBar().showMessage("所选记录已忽略、已删除或不存在，无需重复处理。", 5000)
                return result
            text = f"是否忽略所选 {len(plan.eligible_ids)} 张已加载记录？个人备注将保留。"
            if plan.skipped:
                text += f"\n另有 {len(plan.skipped)} 张记录会跳过。"
            answer = QMessageBox.question(self, "确认忽略所选", text,
                                         QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes or getattr(self, "_shutdown_requested", False):
                return result
            previous_id = self._capture_live_selection_invoice_id()
            outcome = apply_batch_ignore(self.db, plan)
            completed = True
            result["success"] = len(outcome.changed_ids)
            result["skipped"] = len(outcome.skipped)
            self._load_invoices(preserve_invoice_id=previous_id)
            self._refresh_overview_page()
            self.statusBar().showMessage(f"已忽略 {result['success']} 张，跳过 {result['skipped']} 张。", 6000)
            return result
        except Exception as exc:
            result["other_failed"] = 1
            _log.error("Batch ignore failed: %s", type(exc).__name__)
            message = ("批量忽略已完成，请刷新列表查看结果。" if completed else "批量忽略失败，本批审核状态未写入。")
            QMessageBox.critical(self, "批量忽略失败", message)
            return result
        finally:
            self._end_data_operation("批量忽略")

    def _batch_link_selected(self):
        if not self._try_begin_data_operation("批量归组"):
            return
        try:
            self._link_invoices_to_claim()
        finally:
            self._end_data_operation("批量归组")

    def _open_export_invoice(self, item):
        invoice_id = item.data(Qt.UserRole)
        if invoice_id is None:
            return
        self._open_export_review_scope([invoice_id], "当前发票")
        self._select_invoice_by_id(invoice_id, fallback_first=False)

    def _sync_export_issue_buttons(self):
        issues = getattr(self, "_export_issue_ids", {})
        for key, button in self.export_fix_buttons.items():
            count = len(issues.get(key, ()))
            # The row already shows the count in its value column; repeating
            # it here produced "待处理 2 张（不导出） 处理 2 张". Keep the
            # action verb short and carry the count in tooltip/accessible
            # name instead.
            button.setText("去处理")
            button.setToolTip(f"在审核页查看这 {count} 张记录")
            button.setAccessibleName(f"处理{button.parentWidget().lbl_label.text()}，{count} 张")
            button.setVisible(count > 0)
        self.btn_export_business_issues.setVisible(bool(issues.get("business")))

    def _open_export_issue(self, issue: str):
        ids = getattr(self, "_export_issue_ids", {}).get(issue, ())
        if ids:
            self._open_export_review_scope(ids, "待处理记录")

    def _open_export_review_scope(self, invoice_ids, description: str):
        current = self.export_group_list.currentItem()
        selected = self.export_invoice_list.currentItem()
        self._export_return_context = {
            "claim_id": current.data(Qt.UserRole) if current else None,
            "invoice_id": selected.data(Qt.UserRole) if selected else None,
            "scroll": self.export_invoice_list.verticalScrollBar().value(),
        }
        self._clear_review_scope(reload=False)
        self._review_scope_ids = tuple(int(value) for value in invoice_ids)
        self._review_scope_total = len(self._review_scope_ids)
        self._review_scope_origin = "export"
        self._switch_main_page("review", preserve_review_scope=True)
        self._reset_invoice_filters()
        self.btn_return_claim.show()
        self.lbl_review_scope.setText(f"来自报销组 · {description}")
        self.table.setFocus(Qt.OtherFocusReason)

    def _return_to_export_group(self):
        context = getattr(self, "_export_return_context", {})
        self._clear_review_scope(reload=False)
        self.btn_return_claim.hide()
        self._switch_main_page("export")
        for index in range(self.export_group_list.count()):
            if self.export_group_list.item(index).data(Qt.UserRole) == context.get("claim_id"):
                self.export_group_list.setCurrentRow(index)
                break
        for index in range(self.export_invoice_list.count()):
            if self.export_invoice_list.item(index).data(Qt.UserRole) == context.get("invoice_id"):
                self.export_invoice_list.setCurrentRow(index)
                break
        self.export_invoice_list.verticalScrollBar().setValue(context.get("scroll", 0))
        self.export_invoice_list.setFocus(Qt.OtherFocusReason)
        self._export_return_context = {}

    def _choose_claim_invoices(self):
        current = self.export_group_list.currentItem()
        self._open_claim_review(current.data(Qt.UserRole) if current is not None else None)

    def _clear_claim_review_target(self):
        self._quick_claim_target_id = None
        self.combo_claims.setCurrentIndex(-1)
        self._update_claim_total()

    def _open_claim_review(self, claim_id) -> bool:
        self._switch_main_page("review")
        if self.center_stack.currentWidget() is not self.review_page:
            return False

        # An export refresh deliberately preserves its previous selection.
        # Bind the requested ID only after leaving that page so its selection
        # cannot restore a different group as the Review assignment target.
        target_available = True
        if claim_id is not None:
            try:
                self._load_claims(selected_claim_id=claim_id)
                target_available = self.combo_claims.currentData() == claim_id
            except Exception as exc:
                _log.warning("Unable to select Review claim target: %s", type(exc).__name__)
                target_available = False
            if not target_available:
                self._clear_claim_review_target()
        self._reset_invoice_filters()
        self._change_filter("all")
        self._detail_panel.detail_tabs.setCurrentIndex(1)
        if target_available:
            self.statusBar().showMessage("选择发票后，在右侧“报销信息”中关联报销组。", 8000)
        else:
            self.statusBar().showMessage("目标报销组已不存在或暂不可读取，请重新选择加入目标。", 8000)
        return True

    def _open_soft_duplicate_review(self):
        from .duplicate_review_dialog import DuplicateReviewDialog
        if not self._reason_edit_allowed():
            return
        def open_invoice(invoice_id):
            from .helpers import resolve_invoice_documents_with_evidence
            invoice = self.db.get_invoice(invoice_id)
            documents = resolve_invoice_documents_with_evidence(invoice or {}, self.db, RUNTIME_DIR)
            if not documents:
                self.statusBar().showMessage("该记录没有可打开的原件。", 4000)
                return
            path = documents[0].get("path")
            if path:
                self._open_local_path(Path(path))
        dialog = DuplicateReviewDialog(self.db, self, open_invoice, self._reason_edit_allowed)
        dialog.exec()
        if self.current_invoice:
            self._load_invoices(preserve_invoice_id=self.current_invoice["id"])

    def _reason_edit_allowed(self) -> bool:
        busy = self._data_operation_busy_reason()
        if busy:
            self.statusBar().showMessage(f"{busy}正在进行，请完成后再修改报销信息。", 4000)
            return False
        return True

    def _configure_export_filename(self):
        from ..claim_cover import claim_filename
        if not self._reason_edit_allowed():
            return
        current = str(self.config.get("reimbursement", {}).get("filename_template") or "reimbursement.xlsx")
        template, accepted = QInputDialog.getText(
            self, "导出文件名模板", "支持 {YYYYMM}、{部门}、{姓名}、{事由}；留空恢复默认文件名。",
            text=current,
        )
        if not accepted or not self._reason_edit_allowed():
            return
        try:
            claim_filename(template, {"name": "报销组"})
            cfg = load_config_safe()
            cfg.setdefault("reimbursement", {})["filename_template"] = template.strip()
            save_config(cfg)
            self.config = cfg
            if isinstance(getattr(self, "_desktop_settings_cfg", None), dict):
                self._desktop_settings_cfg.setdefault("reimbursement", {})["filename_template"] = template.strip()
            self.statusBar().showMessage("导出文件名模板已保存。", 4000)
        except Exception as exc:
            QMessageBox.warning(self, "模板未保存", str(exc))

    def _edit_claim_reason(self):
        from .claim_reason_dialog import ClaimReasonDialog
        if not self._reason_edit_allowed():
            return
        item = self.export_group_list.currentItem()
        claim_id = item.data(Qt.UserRole) if item else None
        claim = self.db.get_claim_group(claim_id) if claim_id is not None else None
        if not claim:
            self.statusBar().showMessage("请先选择报销组。", 4000)
            return
        if not self.db.is_claim_editable(int(claim_id)):
            QMessageBox.information(self, "报销组已锁定", "报销组成功导出后不能再修改报销信息。")
            return
        dialog = ClaimReasonDialog(claim, self)
        if dialog.exec() != QDialog.Accepted or not self._reason_edit_allowed():
            return
        try:
            if not self.db.update_claim_reason(claim_id, **dialog.values()):
                raise ValueError("报销组已不存在，请刷新后重试。")
            self._load_claims(selected_claim_id=claim_id)
            self.statusBar().showMessage("报销信息已保存；组内继承事由同步更新。", 4000)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def _edit_financial_fields(self):
        from .financial_fields_dialog import FinancialFieldsDialog
        if not self._reason_edit_allowed():
            return
        current = self.table.currentIndex()
        if (not current.isValid() or not self.table.selectionModel().isRowSelected(
                current.row(), current.parent())):
            self.statusBar().showMessage("请先选择一张发票。", 4000)
            return
        invoice_id = self.invoices_list[current.row()]["id"]
        invoice = self.db.get_invoice(invoice_id)
        if not invoice:
            return
        dialog = FinancialFieldsDialog(invoice, self)
        if dialog.exec() != QDialog.Accepted or not self._reason_edit_allowed():
            return
        try:
            if not self.db.update_invoice_financial_fields(invoice_id, **dialog.values()):
                raise ValueError("发票已不存在，请刷新后重试。")
            self._load_invoices(preserve_invoice_id=invoice_id)
            self.statusBar().showMessage("财税字段已保存；导出前会检查价税平衡。", 4000)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def _edit_invoice_reason(self):
        from ..claim_reason import resolve_claim_reason
        from .claim_reason_dialog import InvoiceReasonDialog
        if not self._reason_edit_allowed():
            return
        current = self.table.currentIndex()
        if (not current.isValid() or not self.table.selectionModel().isRowSelected(
                current.row(), current.parent())):
            self.statusBar().showMessage("请先选择一张发票。", 4000)
            return
        invoice_id = self.invoices_list[current.row()]["id"]
        invoice = self.db.get_invoice(invoice_id)
        if not invoice:
            return
        claim_id = self.db.get_invoice_claim_id(invoice_id)
        claim = self.db.get_claim_group(claim_id) if claim_id is not None else None
        inherited = resolve_claim_reason({}, claim)
        dialog = InvoiceReasonDialog(invoice, inherited, self)
        if dialog.exec() != QDialog.Accepted or not self._reason_edit_allowed():
            return
        try:
            if not self.db.update_invoice_reason(invoice_id, dialog.value()):
                raise ValueError("发票已不存在，请刷新后重试。")
            self._load_invoices(preserve_invoice_id=invoice_id)
            self.statusBar().showMessage("当前发票事由已保存。", 4000)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def _set_invoice_reason_editor(self, invoice: dict) -> None:
        editor = getattr(self, "txt_invoice_reason_inline", None)
        if editor is None:
            return
        invoice_id = invoice.get("id")
        custom_reason = invoice.get("custom_reason")
        try:
            effective_reason = self.db.get_invoice_reason(int(invoice_id)) if invoice_id is not None else ""
        except Exception:
            effective_reason = str(custom_reason or "")
        editor.blockSignals(True)
        editor.setText(effective_reason)
        locked = bool(
            invoice_id is not None
            and self.db.invoice_lock_reason(int(invoice_id))
            in {"invoice_reimbursed", "invoice_exported_locked"}
        )
        editor.setEnabled(not bool(invoice.get("is_deleted")) and not locked)
        if custom_reason is None:
            editor.setPlaceholderText("继承组事由；修改后按回车保存单票事由")
            editor.setToolTip("当前显示报销组继承事由；修改后按回车保存为单票事由。")
        else:
            editor.setPlaceholderText("单票事由；按回车保存，留空表示不填写")
            editor.setToolTip("按回车保存单票事由；如需恢复继承，请打开“当前发票事由”。")
        if locked:
            editor.setToolTip("该发票所在报销组已导出或核销，记录保持只读。")
        editor.blockSignals(False)
        self._invoice_reason_editor_baseline = str(effective_reason or "")
        self._invoice_reason_editor_custom_reason = custom_reason

    def _save_invoice_reason_inline(self) -> None:
        editor = getattr(self, "txt_invoice_reason_inline", None)
        invoice = getattr(self, "current_invoice", None)
        if editor is None or invoice is None or not editor.isEnabled():
            return
        if getattr(self, "center_stack", None) is None or self.center_stack.currentWidget() is not self.review_page:
            return

        requested_reason = editor.text().strip()
        original_custom = getattr(self, "_invoice_reason_editor_custom_reason", None)
        original_effective = getattr(self, "_invoice_reason_editor_baseline", "")
        if original_custom is None and requested_reason == original_effective:
            return
        if original_custom is not None and requested_reason == str(original_custom):
            return

        invoice_id = int(invoice["id"])
        operation = "保存发票事由"
        if not self._try_begin_data_operation(operation):
            return
        try:
            current = self.db.get_invoice(invoice_id)
            if not current:
                raise ValueError("发票已不存在，请刷新后重试。")
            current_custom = current.get("custom_reason")
            if current_custom != original_custom:
                self.statusBar().showMessage("事由已发生变化，已刷新记录；请确认后重新编辑。", 6000)
                self._load_invoices(preserve_invoice_id=invoice_id)
                return
            if not self.db.update_invoice_reason(invoice_id, requested_reason):
                raise ValueError("事由未能保存，请刷新后重试。")

            self._invoice_reason_editor_baseline = requested_reason
            self._invoice_reason_editor_custom_reason = requested_reason
            invoice["custom_reason"] = requested_reason
            try:
                self._load_invoices(preserve_invoice_id=invoice_id)
            except Exception as exc:
                _log.error("Invoice reason saved but review refresh failed: %s", type(exc).__name__)
                self.statusBar().showMessage("事由已保存，但列表刷新失败；重新进入审核页可查看。", 6000)
                return
            self.statusBar().showMessage("当前发票事由已保存。", 4000)
        except Exception as exc:
            _log.error("Inline invoice reason save failed: %s", type(exc).__name__)
            self.statusBar().showMessage("事由未能保存，输入内容已保留，请重试。", 6000)
            if isinstance(exc, ValueError):
                QMessageBox.warning(self, "事由未保存", str(exc))
        finally:
            self._end_data_operation(operation)

    def _create_export_claim(self):
        from PySide6.QtWidgets import QInputDialog
        name, accepted = QInputDialog.getText(self, "新建报销组", "报销组名称（例如：九月项目出差）")
        name = name.strip()
        if not accepted or not name:
            return
        try:
            claim_id = self.db.create_claim_group(name)
        except Exception:
            QMessageBox.warning(self, "创建失败", "报销组未能创建，请检查名称或数据目录。")
            return

        # Creation has committed. The new ID, not a possibly stale export
        # list row, is the intended target. Refresh export when it is next
        # visible instead of doing another material preflight before Review.
        self.export_dirty = True
        try:
            if not self._open_claim_review(claim_id):
                blocked_message = self.statusBar().currentMessage()
                self._load_claims()
                self._refresh_export_page()
                self.statusBar().showMessage(
                    "报销组已创建，尚未切换到审核页。" + (blocked_message or "请完成当前操作后再选择发票。"),
                    8000,
                )
            elif self.combo_claims.currentData() != claim_id:
                self.statusBar().showMessage("报销组已创建，但目标暂不可用，请刷新后重新选择加入目标。", 8000)
        except Exception as exc:
            _log.warning("Claim created but Review handoff failed: %s", type(exc).__name__)
            self.export_dirty = True
            if self.center_stack.currentWidget() is self.review_page:
                self._clear_claim_review_target()
            QMessageBox.warning(self, "报销组已创建", "报销组已创建，但界面未能更新。请刷新后重新选择加入目标。")

    def _create_claim(self):
        """Insert a new claim group into DB and reload dropdown."""
        name = self.txt_new_claim.text().strip()
        if not name:
            QMessageBox.warning(self, "输入有误", "请输入报销组名称！")
            return

        try:
            claim_id = self.db.create_claim_group(name=name)
            self.txt_new_claim.clear()
            self._load_claims(selected_claim_id=claim_id)
            self.statusBar().showMessage(f"成功创建报销组: '{name}'", 3000)
            if hasattr(self._detail_panel, "new_claim_widget"):
                self._detail_panel.new_claim_widget.setVisible(False)
            QMessageBox.information(self, "创建成功", f"已创建并选中报销组“{name}”；当前发票尚未加入。")
        except Exception as e:
            _log.error("Failed to create claim group: %s", e)
            QMessageBox.critical(self, "错误", f"新建报销组失败: {e}")

    def _delete_empty_claim(self):
        """Delete the selected claim group after confirming it has no records."""
        claim_idx = self.combo_claims.currentIndex()
        if claim_idx < 0:
            return
        claim_id = self.combo_claims.itemData(claim_idx)
        if claim_id == self._NEW_CLAIM_VALUE:
            return
        claim_name = self.combo_claims.currentText().split(" - ", 1)[0].strip()
        if QMessageBox.question(
            self,
            "删除报销组",
            f"确定删除空报销组“{claim_name}”吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return

        if not self.db.delete_claim_group_if_empty(claim_id):
            if getattr(self.db, "last_error", "") == "not_empty":
                QMessageBox.warning(self, "无法删除", "当前报销组已有记录，不能删除。")
            else:
                QMessageBox.warning(self, "无法删除", "报销组不存在或已被删除。")
            self._load_claims()
            return

        self._load_claims()
        self.statusBar().showMessage(f"已删除空报销组：{claim_name}", 3000)

    def _choose_review_claim_target(self, index: int):
        self.combo_claims.setCurrentIndex(index)
        self._quick_claim_target_id = self.combo_claims.currentData()
        if self._quick_claim_target_id == self._NEW_CLAIM_VALUE:
            self._detail_panel.detail_tabs.setCurrentIndex(1)
            self._detail_panel._set_new_claim_input_visible(True, focus=True)

    def _add_current_invoice_to_claim(self):
        """Keyboard assignment acts on the current row, even with multiple selection."""
        if self.center_stack.currentWidget() is not self.review_page:
            return
        if not self._reason_edit_allowed():
            return
        target = self.combo_claims.currentData()
        needs_choice = self.combo_claims.currentIndex() < 0 or (
            self.combo_claims.count() > 2 and target != getattr(self, "_quick_claim_target_id", None)
        )
        if self.table.selectionModel().selectedRows() and needs_choice:
            self.review_claim_target.setFocus()
            self.review_claim_target.showPopup()
            return
        self._link_invoices_to_claim(current_only=True, show_result=False)

    def _undo_claim_assignment(self):
        undo = getattr(self, "_claim_assignment_undo", None)
        if undo is None or not self._reason_edit_allowed():
            return
        claim_id, invoice_id, link_id = undo
        try:
            removed = self.db.remove_invoice_from_claim(claim_id, invoice_id, expected_link_id=link_id)
        except Exception as exc:
            _log.warning("Claim assignment undo failed: %s", type(exc).__name__)
            self.statusBar().showMessage("撤销未完成，请稍后重试。", 5000)
            return
        if removed:
            self._load_claims()
            self._load_invoices(preserve_invoice_id=invoice_id)
            self._refresh_overview_page()
            message = "已撤销本次归组。"
        else:
            message = "关联已变化或报销组已锁定，未撤销。"
        self._claim_assignment_undo = None
        self.claim_assignment_feedback.hide()
        self.statusBar().showMessage(message, 5000)

    def _link_invoices_to_claim(self, *, current_only=False, show_result=True):
        """Map selected invoices to the dropdown claim group in the SQLite DB."""
        if current_only:
            current = self.table.currentIndex()
            current_selected = current.isValid() and self.table.selectionModel().isRowSelected(
                current.row(), current.parent()
            )
            selected_indexes = [current] if current_selected else []
        else:
            selected_indexes = self.table.selectionModel().selectedRows()
        if not selected_indexes:
            QMessageBox.warning(self, "选择为空", "请先在左侧表格中选中发票记录！")
            return

        claim_idx = self.combo_claims.currentIndex()
        if claim_idx < 0:
            QMessageBox.warning(self, "选择为空", "请选择要关联的目标报销组！")
            return

        claim_id = self.combo_claims.itemData(claim_idx)
        if claim_id == self._NEW_CLAIM_VALUE:
            QMessageBox.warning(self, "选择为空", "请先创建或选择目标报销组！")
            return
        claim_name = self.combo_claims.currentText()
        linked_count = 0
        assigned_count = 0
        other_claim_count = 0
        evidence_only_count = 0
        locked_count = 0
        failed_count = 0

        try:
            for idx in selected_indexes:
                inv = self.invoices_list[idx.row()]
                link_id = self.db.add_invoice_to_claim_with_token(claim_id, inv["id"]) if current_only else None
                success = link_id is not None if current_only else self.db.add_invoice_to_claim(claim_id, inv["id"])
                if success:
                    linked_count += 1
                    if current_only:
                        self._claim_assignment_undo = (claim_id, inv["id"], link_id)
                    continue
                error = getattr(self.db, "last_error", "")
                if error == "already_in_other_claim":
                    other_claim_count += 1
                elif error == "integrity_error":
                    assigned_count += 1
                elif error == "evidence_only":
                    evidence_only_count += 1
                elif error == "claim_exported_locked":
                    locked_count += 1
                else:
                    failed_count += 1

            message_parts = []
            if linked_count:
                message_parts.append(f"成功关联 {linked_count} 张发票")
            if assigned_count:
                message_parts.append(f"已归组跳过 {assigned_count} 张")
            if other_claim_count:
                if len(selected_indexes) == 1 and not linked_count:
                    message_parts.append("这张发票已经属于另一个报销组，请先从原报销组移除后再加入当前组")
                else:
                    message_parts.append(f"已属于其他报销组（请先从原报销组移除） {other_claim_count} 张")
            if evidence_only_count:
                message_parts.append(f"跳过待关联证明材料 {evidence_only_count} 张")
            if locked_count:
                message_parts.append(f"报销组已导出锁定，未修改 {locked_count} 张")
            if failed_count:
                message_parts.append(f"失败 {failed_count} 张")
            if not linked_count and not other_claim_count:
                message_parts.insert(0, "未关联任何发票")
            msg = "；".join(message_parts) + "。"
            self.statusBar().showMessage(
                f"报销组【{claim_name}】: " + "；".join(message_parts),
                4000,
            )
            dialog_title = "关联结果" if linked_count else "未关联"
            if show_result:
                QMessageBox.information(self, dialog_title, msg)
            elif linked_count:
                self.statusBar().clearMessage()
                self.lbl_claim_assignment_feedback.setText(f"已加入：{claim_name}")
                self.lbl_claim_assignment_feedback.setToolTip(f"已将当前发票加入：{claim_name}")
                self.claim_assignment_feedback.show()
            self._load_claims()
            self._select_row_hint = self._capture_selection_row_hint()
            if current_only:
                original_page_size = self.review_paging.page_size
                self.review_paging.page_size = max(original_page_size, len(self.invoices_list))
                try:
                    self._load_invoices(preserve_invoice_id=inv["id"])
                finally:
                    self.review_paging.page_size = original_page_size
            else:
                self._load_invoices()
            self._refresh_overview_page()
            res = {
                "linked": linked_count,
                "assigned": assigned_count,
                "evidence_only": evidence_only_count,
                "locked": locked_count,
                "failed": failed_count,
            }
            if other_claim_count:
                res["other_claim"] = other_claim_count
            return res

        except Exception as e:
            _log.error("Failed to link invoices to claim: %s", e)
            QMessageBox.critical(self, "错误", f"关联发票失败: {e}")
            return {
                "linked": linked_count,
                "assigned": assigned_count,
                "evidence_only": evidence_only_count,
                "locked": locked_count,
                "failed": failed_count + 1,
            }

    def _unlink_selected_invoices(self):
        """Remove selected invoices from the active claim group in the SQLite DB."""
        selected_indexes = self.table.selectionModel().selectedRows()
        if not selected_indexes:
            QMessageBox.warning(self, "选择为空", "请先在左侧表格中选中发票记录！")
            return

        claim_idx = self.combo_claims.currentIndex()
        if claim_idx < 0:
            QMessageBox.warning(self, "选择为空", "请选择要取消关联的源报销组！")
            return

        claim_id = self.combo_claims.itemData(claim_idx)
        claim_name = self.combo_claims.currentText()
        unlinked_count = 0

        try:
            for idx in selected_indexes:
                inv = self.invoices_list[idx.row()]
                if self.db.remove_invoice_from_claim(claim_id, inv["id"]):
                    unlinked_count += 1

            if not unlinked_count and getattr(self.db, "last_error", "") == "claim_exported_locked":
                QMessageBox.information(self, "报销组已锁定", "成功导出后的报销组不能修改成员。")
                return

            self.statusBar().showMessage(f"已从报销组【{claim_name}】中取消关联 {unlinked_count} 张发票", 3000)
            QMessageBox.information(self, "成功", f"已成功取消关联 {unlinked_count} 张发票！")
            self._load_claims()
            self._select_row_hint = self._capture_selection_row_hint()
            self._load_invoices()
            self._refresh_overview_page()

        except Exception as e:
            _log.error("Failed to unlink invoices from claim: %s", e)
            QMessageBox.critical(self, "错误", f"取消关联失败: {e}")

    def _claim_export_preflight_stats(
        self,
        claim_id: int,
        *,
        include_to_review: bool = True,
        reimbursement_config: dict | None = None,
    ) -> dict:
        snapshot = getattr(self, "_export_material_snapshot", None)
        if snapshot is not None:
            if claim_id not in snapshot:
                from ..claim_export import inspect_materials_for_invoices
                rows = self.db.get_claim_invoices(claim_id)
                results = inspect_materials_for_invoices(rows, RUNTIME_DIR)
                snapshot[claim_id] = (rows, {int(row["id"]): result for row, result in zip(rows, results)})
            rows, materials = snapshot[claim_id]
            return self._claim_export_preflight_stats_for_range(
                claim_id, include_to_review=include_to_review,
                invoices=rows, materials_by_id=materials,
                reimbursement_config=reimbursement_config,
            )
        return self._claim_export_preflight_stats_for_range(
            claim_id,
            include_to_review=include_to_review,
            reimbursement_config=reimbursement_config,
        )

    def _claim_export_preflight_stats_for_range(
        self,
        claim_id: int,
        *,
        include_to_review: bool,
        invoices: list[dict] | None = None,
        materials_by_id: dict[int, dict] | None = None,
        duplicate_ids: set[int] | None = None,
        reimbursement_config: dict | None = None,
    ) -> dict:
        """Calculate preflight stats for the selected export status range.

        ``invoices``/``materials_by_id`` let a caller that already loaded the
        claim rows and inspected the files reuse them, so the workbench summary
        can inspect every claim's materials in a single pass.
        """
        from ..claim_export import claim_export_preflight
        if invoices is None:
            invoices = self.db.get_claim_invoices(claim_id)
        if duplicate_ids is None:
            decisions = getattr(self, "_export_duplicate_snapshot", None)
            if decisions is None:
                decisions = self.db.duplicate_review_snapshot()
                if getattr(self, "_export_material_snapshot", None) is not None:
                    self._export_duplicate_snapshot = decisions
            duplicate_ids = decisions["duplicate"]
        return claim_export_preflight(invoices, RUNTIME_DIR, include_to_review=include_to_review,
            reimbursement_config=self.config if reimbursement_config is None else reimbursement_config,
            duplicate_ids=duplicate_ids, materials_by_id=materials_by_id)

    def _format_claim_export_preflight_text(self, stats: dict) -> str:
        return (
            "导出检查\n"
            f"已通过发票：{stats.get(APPROVED, 0)} 张\n"
            f"待处理：{stats.get(TO_REVIEW, 0)} 张\n"
            f"缺原件：{stats.get('missing_attachment', 0)} 张\n"
            f"缺金额：{stats.get('missing_amount', 0)} 张\n"
            f"金额无效：{stats.get('invalid_amount', 0)} 张\n"
            f"缺补充材料：{stats.get('missing_extra', 0)} 张\n"
            f"材料不可用：{stats.get('unavailable_extra', 0)} 张\n"
            + "\n".join(stats.get("business_blockers", ())) + "\n已忽略和异常发票不会进入报销包。"
        )

    def _claim_export_material_blocker_text(self, stats: dict) -> str:
        """Return one fail-closed preflight message for all export invariants."""
        from ..claim_export import export_preflight_blockers
        blockers = export_preflight_blockers(stats)
        if not blockers:
            return ""
        return "导出已阻断：" + "；".join(blockers) + "。请修复后重试。"

    def _export_claim_package(self):
        """Validate the selected claim and start a non-blocking package export."""
        claim_idx = self.combo_claims.currentIndex()
        if claim_idx < 0:
            QMessageBox.warning(self, "未选择报销组", "请选择需要导出的报销组！")
            return

        claim_id = self.combo_claims.itemData(claim_idx)
        claim_name = self.combo_claims.currentText()
        claim = self.db.get_claim_group(int(claim_id)) if claim_id is not None else None
        if not claim:
            QMessageBox.warning(self, "报销组不存在", "请刷新报销组列表后重试。")
            return
        if claim.get("status") == "reimbursed":
            QMessageBox.information(self, "报销组已核销", "已核销的报销组不能再次导出。")
            return
        preflight_stats = self._claim_export_preflight_stats(claim_id)
        total_invoices = (
            preflight_stats.get(APPROVED, 0)
            + preflight_stats.get(TO_REVIEW, 0)
            + preflight_stats.get(IGNORED, 0)
            + preflight_stats.get(ERROR, 0)
        )
        if total_invoices == 0:
            QMessageBox.warning(self, "报销组为空", "当前报销组内没有发票，无法导出！")
            return

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setTextFormat(Qt.PlainText)
        page_scope = self._current_page_key() == "export"
        selected_pending = bool(self.export_scope.currentData()) if page_scope else False
        cfg = getattr(self, "config", None) or load_config_safe()
        configured_export_dir = getattr(self, "_export_dir", None) or resolve_export_directory(cfg)
        export_destination_label = "已配置的本机导出目录（可在设置中查看）"
        rows = financial_rows(self.db.get_claim_invoices(claim_id))
        approved_rows = [row for row in rows if (row.get("review_status") or TO_REVIEW) == APPROVED]
        pending_rows = [row for row in rows if (row.get("review_status") or TO_REVIEW) == TO_REVIEW]
        box.setWindowTitle("确认导出报销包")
        if page_scope:
            selected_rows = approved_rows + (pending_rows if selected_pending else [])
            scope_name = "已通过和待审核发票" if selected_pending else "仅已通过发票"
            box.setText(f"导出【{claim.get('name') or claim_name}】\n\n范围：{scope_name}\n"
                        f"共 {len(selected_rows)} 张 · {currency_total(selected_rows)}\n目录：{export_destination_label}")
            box.addButton("确认导出", QMessageBox.YesRole)
            btn_approved_only = btn_include_all = None
        else:
            box.setText(f"导出【{claim.get('name') or claim_name}】\n\n"
                        f"已通过：{len(approved_rows)} 张 · {currency_total(approved_rows)}\n"
                        f"待审核：{len(pending_rows)} 张 · {currency_total(pending_rows)}\n目录：{export_destination_label}")
            btn_approved_only = box.addButton(" 仅打包已通过发票", QMessageBox.YesRole)
            btn_include_all = box.addButton(" 导出已通过 + 待审核发票", QMessageBox.NoRole) if pending_rows else None
        box.setInformativeText(
            "成功导出后，报销组成员与财务信息将锁定。已忽略和异常发票不进入报销包。"
            + ("本次包含待审核发票，请确认票面与材料。" if selected_pending else "")
        )
        btn_cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        if box.clickedButton() is None or box.clickedButton() == btn_cancel:
            return

        include_to_review = selected_pending if page_scope else btn_include_all is not None and box.clickedButton() == btn_include_all
        # Another window may have saved company settings while this page or the
        # confirmation dialog was open. Validate and export using the same fresh
        # snapshot, without changing the destination already confirmed above.
        saved_config = load_config_safe()
        reimbursement_config = saved_config.get("reimbursement", saved_config)
        self.config = {**(self.config or {}), "reimbursement": deepcopy(reimbursement_config)}
        selected_stats = self._claim_export_preflight_stats(
            claim_id,
            include_to_review=include_to_review,
            reimbursement_config=reimbursement_config,
        )
        material_blocker = self._claim_export_material_blocker_text(selected_stats)
        if material_blocker:
            if page_scope:
                self._refresh_export_page()
            QMessageBox.warning(self, "导出已阻断", material_blocker)
            return
        if not self._try_begin_data_operation("报销组导出"):
            return

        self._claim_export_context = {
            "claim_name": claim_name,
            "configured_export_dir": Path(configured_export_dir),
        }
        self._set_action_busy(self.btn_toolbar_export, "导出中...")
        if hasattr(self, "btn_run_export_page"):
            self._set_action_busy(self.btn_run_export_page, "导出中...")
        if hasattr(self, "export_progress_bar"):
            self.export_progress_bar.show()
        if hasattr(self, "lbl_export_action_hint"):
            self.lbl_export_action_hint.setText("正在后台生成报销包，界面仍可响应")
        self.statusBar().showMessage(f"正在导出报销组【{claim_name}】…")

        worker = ClaimExportWorker(
            db_path=self.db_path,
            claim_id=claim_id,
            project_root=PROJECT_ROOT,
            runtime_dir=RUNTIME_DIR,
            include_to_review=include_to_review,
            reimbursement_config=reimbursement_config,
            export_root=Path(configured_export_dir),
        )
        self.claim_export_worker = worker
        worker.result.connect(self._claim_export_finished)
        worker.error.connect(self._claim_export_error)
        worker.finished.connect(self._claim_export_thread_finished)
        try:
            worker.start()
        except Exception as exc:
            self._claim_export_error(str(exc))
            self._claim_export_thread_finished()

    def _claim_export_finished(self, export_dir) -> None:
        if not self._worker_callback_allowed():
            return
        context = dict(getattr(self, "_claim_export_context", {}) or {})
        claim_name = str(context.get("claim_name") or "当前报销组")
        configured_export_dir = Path(
            context.get("configured_export_dir") or resolve_export_directory(load_config_safe())
        )
        export_dir = Path(export_dir)

        summary = _read_manifest_summary(export_dir)
        item_count = int(summary.get("item_count", 0) or 0)
        skipped = summary.get("skipped_counts", {}) or {}
        qa_warnings_count = int(summary.get("qa_warnings_count", 0) or 0)
        skip_items = [f"{key}: {value}张" for key, value in skipped.items() if value > 0]
        skip_text = ", ".join(skip_items) if skip_items else "无"

        summary_msg = (
            "<b>上一次导出结果：</b><br>"
            f"• 成功打包发票: <font color='{DESIGN_V1_COLORS['success']}'><b>{item_count}</b></font> 张<br>"
            f"• 过滤跳过记录: {skip_text}"
        )
        self.lbl_export_summary.setText(summary_msg)
        self.statusBar().showMessage(
            f"报销组【{claim_name}】打包导出成功，共计 {item_count} 张",
            4000,
        )

        try:
            relative_export_dir = export_dir.relative_to(configured_export_dir).as_posix()
        except Exception:
            try:
                relative_export_dir = export_dir.relative_to(PROJECT_ROOT).as_posix()
            except Exception:
                from ..log_privacy import mask_path
                relative_export_dir = mask_path(export_dir)

        qa_text = (
            "导出完成，质量检查未发现需确认项。"
            if qa_warnings_count == 0
            else f"导出完成，发现 {qa_warnings_count} 个需确认项，请查看质量报告。"
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("导出成功")
        box.setText(
            f"{qa_text}\n\n"
            f"共计打包发票: {item_count} 张\n"
            f"过滤跳过记录: {skip_text}\n\n"
            f"输出路径: {relative_export_dir}"
        )
        btn_open = box.addButton(" 打开导出目录", QMessageBox.AcceptRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == btn_open:
            self._open_local_path(export_dir)

        self._load_claims()
        self._load_invoices()
        self._refresh_overview_page()

    def _claim_export_error(self, err_msg: str) -> None:
        if not self._worker_callback_allowed():
            return
        _log.error("Failed to export claim package: %s", sanitize_log_message(err_msg))
        self.statusBar().showMessage("报销包导出失败", 4000)
        QMessageBox.critical(self, "错误", f"打包导出失败: {err_msg}")

    def _claim_export_thread_finished(self) -> None:
        if not self._worker_callback_allowed():
            return
        self._clear_action_busy(self.btn_toolbar_export, "导出报销组")
        if hasattr(self, "btn_run_export_page"):
            self._clear_action_busy(self.btn_run_export_page, "导出报销包")
        if hasattr(self, "export_progress_bar"):
            self.export_progress_bar.hide()
        self._end_data_operation("报销组导出")
        self._claim_export_context = {}
        worker = getattr(self, "claim_export_worker", None)
        if worker is not None:
            worker.deleteLater()
        self.claim_export_worker = None
        if hasattr(self, "export_group_list"):
            self._sync_export_claim_selection()

    def _scan_selected_email_accounts(self):
        checked_keys = []
        if hasattr(self, "mail_account_checkboxes"):
            for chk in self.mail_account_checkboxes:
                if chk.isChecked():
                    key = chk.property("account_key")
                    if key:
                        checked_keys.append(str(key))

        if not checked_keys:
            QMessageBox.warning(self, "扫描提示", "请先在上面的列表中勾选至少一个需要扫描的邮箱账户。")
            return

        trigger_btn = getattr(self, "btn_import_scan_selected", getattr(self, "btn_scan_email", None))
        self._scan_email_clicked(selected_keys=checked_keys, trigger_btn=trigger_btn)

    def _scan_default_email_clicked(self):
        from ..config import get_email_accounts, load_config_safe
        cfg = getattr(self, "config", None) or load_config_safe()
        accounts = get_email_accounts(cfg)
        default_acc = next((a for a in accounts if a.get("is_default")), None)

        if hasattr(self, "mail_account_checkboxes"):
            for chk in self.mail_account_checkboxes:
                chk.setChecked(bool(chk.property("is_default")))

        if not default_acc:
            QMessageBox.warning(self, "扫描提示", "未找到默认扫描邮箱账户，请先在系统设置中设置默认账号。")
            return

        default_key = str(default_acc.get("mailbox_key") or default_acc.get("address") or "").strip()
        trigger_btn = getattr(self, "btn_import_scan_default", getattr(self, "btn_scan_email", None))
        self._scan_email_clicked(selected_keys=[default_key], trigger_btn=trigger_btn)

    def _scan_email_clicked(
        self,
        selected_keys: list[str] | None = None,
        trigger_btn=None,
        *,
        retry_failed: bool = False,
    ):
        """Trigger background email incremental scanning and download."""
        from ..config import get_email_accounts, load_config_safe
        cfg = load_config_safe()
        accounts = get_email_accounts(cfg)

        if selected_keys:
            sel_set = {str(k).strip().lower() for k in selected_keys if k}
            accounts = [
                acc for acc in accounts
                if str(acc.get("mailbox_key") or acc.get("address") or "").strip().lower() in sel_set
            ]

        if not accounts:
            raw_accounts = cfg.get("email_accounts")
            raw_accounts = raw_accounts if isinstance(raw_accounts, list) else []
            legacy_email = str(cfg.get("email", {}).get("address") or "").strip()
            legacy_configured = bool(
                legacy_email
                and legacy_email.lower() not in {
                    "your_email@qq.com",
                    "your_email@example.com",
                }
            )
            self.write_log(
                "注意 [邮箱扫描] 未找到符合扫描条件的启用账号："
                f"legacy_email={'已配置' if legacy_configured else '未配置'}，"
                f"email_accounts={len(raw_accounts)}，selected_keys={selected_keys or 'all'}。"
            )
            QMessageBox.warning(
                self,
                "配置缺失",
                (
                    "未找到需要扫描的启用邮箱账号。\n"
                    "请先勾选需要扫描的邮箱账户，或在系统设置中启用对应账号。"
                ),
            )
            self._switch_main_page("settings", sub_tab=1)
            return

        from ..credentials import has_auth_code
        missing = [account for account in accounts if not has_auth_code(account.get("address", ""))]
        if missing:
            db = getattr(self, "db", None)
            if db is not None and getattr(db, "is_open", False):
                for account in missing:
                    try:
                        db.record_mailbox_sync(
                            self._sync_account_key(account),
                            status="failed",
                            failure_code="auth_failed",
                            failure_summary="未配置邮箱授权码安全凭证，请前往设置补充授权码",
                        )
                    except Exception:
                        pass
                try:
                    self._refresh_pending_issues_ui()
                except Exception:
                    pass
            missing_lines = "\n".join(f"  - {mask_email(account.get('address', ''))}" for account in missing[:8])
            if len(missing) > 8:
                missing_lines += f"\n  ... +{len(missing) - 8}"
            QMessageBox.warning(
                self,
                "凭据缺失",
                f"未检测到以下邮箱的授权码安全凭证：\n{missing_lines}\n请前往 [设置] 页面补充。",
            )
            self._switch_main_page("settings", sub_tab=1)
            return

        active_btn = trigger_btn or getattr(self, "btn_scan_email", None)
        if not self._try_begin_data_operation("邮箱扫描"):
            return
        self.write_log(" [邮箱扫描] 增量拉取任务已启动...")
        self.statusBar().showMessage("正在建立邮箱连接并扫描接收邮件...")
        self._scan_started_at = time.monotonic()
        self._scan_stage_display = "准备连接"
        self._scan_stage_counts = {}
        if hasattr(self, "lbl_import_scan_status"):
            self.lbl_import_scan_status.setText("扫描状态：准备连接（已耗时 0 秒）")
        if hasattr(self, "btn_import_scan_cancel"):
            self.btn_import_scan_cancel.setVisible(True)
            self.btn_import_scan_cancel.setEnabled(True)
        if hasattr(self, "_scan_elapsed_timer"):
            self._scan_elapsed_timer.start(500)
        if active_btn:
            self._set_action_busy(active_btn, "扫描中...")

        # Spawn asynchronous thread worker
        self.scan_worker = EmailScanWorker(
            self.db_path,
            selected_keys=selected_keys,
            retry_failed=retry_failed,
        )
        self.scan_worker._trigger_btn = active_btn
        self.scan_worker.log.connect(self._scan_log_received)
        self.scan_worker.stage.connect(self._scan_stage_updated)
        self.scan_worker.finished.connect(self._scan_email_finished)
        self.scan_worker.error.connect(self._scan_email_error)
        try:
            self.scan_worker.start()
        except Exception:
            self._end_data_operation("邮箱扫描")
            raise

    def _scan_stage_updated(self, event: dict):
        if not self._worker_callback_allowed():
            return
        if not isinstance(event, dict):
            return
        labels = {
            "connect": "连接",
            "tls": "TLS 握手",
            "authenticate": "认证",
            "query": "查询",
            "download": "下载",
            "parse": "解析",
            "save": "保存",
            "complete": "完成",
            "failed": "失败",
            "cancelled": "已取消",
        }
        stage_name = labels.get(str(event.get("stage") or ""), str(event.get("stage") or "处理中"))
        elapsed = int(event.get("elapsed_ms") or 0) / 1000
        counts = event.get("counts") or {}
        self._scan_stage_display = stage_name
        self._scan_stage_counts = dict(counts)
        count_text = ""
        if counts:
            count_text = " · " + ", ".join(f"{k}={v}" for k, v in counts.items())
        text = f"扫描状态：{stage_name}（已耗时 {elapsed:.1f} 秒{count_text}）"
        if hasattr(self, "lbl_import_scan_status"):
            self.lbl_import_scan_status.setText(text)
        self.statusBar().showMessage(text, 2500)

    def _scan_log_received(self, text: str) -> None:
        if not self._worker_callback_allowed():
            return
        self.write_log(text, mirror_to_file=False)

    def _refresh_scan_elapsed(self):
        if not self._worker_callback_allowed():
            return
        if not getattr(self, "_scan_started_at", None):
            return
        elapsed = time.monotonic() - self._scan_started_at
        count_text = ""
        if self._scan_stage_counts:
            count_text = " · " + ", ".join(
                f"{k}={v}" for k, v in self._scan_stage_counts.items()
            )
        text = f"扫描状态：{self._scan_stage_display}（已耗时 {elapsed:.1f} 秒{count_text}）"
        if hasattr(self, "lbl_import_scan_status"):
            self.lbl_import_scan_status.setText(text)

    def _cancel_email_scan_clicked(self):
        worker = getattr(self, "scan_worker", None)
        if worker is None or not worker.isRunning():
            return
        self.btn_import_scan_cancel.setEnabled(False)
        self.btn_import_scan_cancel.setText("正在取消…")
        self.statusBar().showMessage("正在关闭邮箱连接并取消扫描…", 4000)
        worker.request_cancel()

    def _finish_scan_ui(self, cancelled: bool = False):
        self._end_data_operation("邮箱扫描")
        worker = getattr(self, "scan_worker", None)
        btn = getattr(worker, "_trigger_btn", None) if worker else None
        if btn:
            orig_text = btn.property("original_text") or (
                "开始扫描" if btn is getattr(self, "btn_import_scan_selected", None)
                else ("默认" if btn is getattr(self, "btn_import_scan_default", None) else "同步")
            )
            self._clear_action_busy(btn, orig_text)
        if hasattr(self, "btn_import_scan_selected"):
            self.btn_import_scan_selected.setEnabled(True)
        if hasattr(self, "btn_import_scan_default"):
            self.btn_import_scan_default.setEnabled(True)
        if hasattr(self, "_scan_elapsed_timer"):
            self._scan_elapsed_timer.stop()
        if hasattr(self, "btn_import_scan_cancel"):
            self.btn_import_scan_cancel.setVisible(False)
            self.btn_import_scan_cancel.setEnabled(False)
            self.btn_import_scan_cancel.setText("取消扫描")
        if cancelled and hasattr(self, "lbl_import_scan_status"):
            elapsed = time.monotonic() - getattr(self, "_scan_started_at", time.monotonic())
            self.lbl_import_scan_status.setText(f"扫描状态：已取消（耗时 {elapsed:.1f} 秒）")

    def _scan_email_finished(self, res: dict):
        if not self._worker_callback_allowed():
            return
        t0 = res.get("_performance_t0_monotonic") if isinstance(res, dict) else None
        performance_trace = self._performance_probe.begin(
            "mail_complete",
            started_at=t0,
            t0_source="worker" if t0 is not None else "gui_signal",
        )
        self._performance_active_completion_trace = performance_trace
        if performance_trace is not None:
            performance_trace.mark("T1_gui_signal")
        cancelled = bool(isinstance(res, dict) and res.get("cancelled"))
        self._finish_scan_ui(cancelled=cancelled)
        if cancelled:
            counts = getattr(self, "_scan_stage_counts", {}) or {}
            self._record_import_activity(
                "mail",
                scanned=int(counts.get("processed", 0) or 0),
                status="cancelled",
            )
            if performance_trace is not None:
                performance_trace.mark("T2_state_update")
            self.write_log("⏹ [邮箱扫描] 用户已取消，当前邮箱事务保持一致，未开始后续邮箱。")
            self.statusBar().showMessage("邮箱扫描已取消", 4000)
            self._performance_completion_call(
                performance_trace,
                "refresh_imports",
                self._refresh_imports_page,
                surface="imports",
            )
            if performance_trace is not None:
                performance_trace.mark("T3_db_list_refresh_complete")
                self._performance_request_completion_paint(performance_trace, "imports")
                self._performance_consume_completion_paint("imports")
            self._performance_active_completion_trace = None
            return
        btn = getattr(getattr(self, "scan_worker", None), "_trigger_btn", None) or getattr(self, "btn_scan_email", None)
        if btn:
            orig_text = btn.property("original_text") or ("开始扫描" if btn is getattr(self, "btn_import_scan_selected", None) else ("默认" if btn is getattr(self, "btn_import_scan_default", None) else "同步"))
            self._clear_action_busy(btn, orig_text)
        summary = self._build_scan_summary(res, getattr(getattr(self, "scan_worker", None), "summary_logs", []))
        self._last_scan_summary = summary
        new_ids = res.get("new_invoice_ids", ()) if isinstance(res, dict) else ()
        review_ids = res.get("review_invoice_ids", new_ids) if isinstance(res, dict) else new_ids
        self._record_import_activity(
            "mail",
            scanned=summary.get("scanned") or summary.get("scanned_headers") or 0,
            classified=summary.get("classified_invoice") or 0,
            added=summary.get("new") or summary.get("new_email_headers") or 0,
            restored=summary.get("restored") or summary.get("restored_deleted") or 0,
            duplicates=summary.get("duplicates") or 0,
            failed=(
                int(summary.get("download_failed", 0) or 0)
                + int(summary.get("parse_failed", 0) or 0)
                + int(summary.get("link_failed", 0) or 0)
            ),
            status="complete",
            new_invoice_ids=new_ids,
            review_invoice_ids=review_ids,
        )
        if performance_trace is not None:
            performance_trace.mark("T2_state_update")
        self.write_log(f"合格 [邮箱扫描] 完成: {summary}")
        self.statusBar().showMessage(f"邮箱扫描完成: {summary}", 6000)

        failed_summaries = res.get("failed_summaries", []) if isinstance(res, dict) else []
        if failed_summaries:
            fail_text = "\n".join(f"  - {s}" for s in failed_summaries[:8])
            msg = (
                f"扫描完成，以下 {len(failed_summaries)} 项解析出错：\n{fail_text}\n"
                f"【统计】扫描邮件头: {summary.get('scanned_headers', 0)}, "
                f"新入库邮件头: {summary.get('new_email_headers', 0)}, "
                f"判定为发票候选: {summary.get('classified_invoice', 0)}"
            )
            self._performance_completion_call(
                performance_trace,
                "completion_dialog",
                QMessageBox.information,
                self,
                "扫描异常提示",
                msg,
                surface=self._performance_current_surface(),
            )
        self._performance_completion_call(
            performance_trace,
            "load_invoices",
            self._load_invoices,
            surface="review",
        )
        try:
            selected_keys = getattr(getattr(self, "scan_worker", None), "selected_keys", None)
            if selected_keys:
                self._sync_reminder_dismissed.difference_update(
                    str(key) for key in selected_keys if key
                )
            else:
                self._sync_reminder_dismissed.clear()
        except Exception:
            pass
        self._refresh_overview_page()
        self._refresh_imports_page()
        if performance_trace is not None:
            performance_trace.mark("T3_db_list_refresh_complete")
            surface = self._performance_current_surface()
            self._performance_request_completion_paint(performance_trace, surface)
            self._performance_consume_completion_paint(surface)
        self._performance_active_completion_trace = None

    def _scan_email_error(self, err_msg: str):
        if not self._worker_callback_allowed():
            return
        performance_trace = self._performance_probe.begin("mail_complete", t0_source="gui_signal")
        self._performance_active_completion_trace = performance_trace
        if performance_trace is not None:
            performance_trace.mark("T1_gui_signal")
        self._finish_scan_ui(cancelled=False)
        self._record_import_activity("mail", failed=1, status="failed")
        if performance_trace is not None:
            performance_trace.mark("T2_state_update")
        self._performance_completion_call(
            performance_trace,
            "refresh_imports",
            self._refresh_imports_page,
            surface="imports",
        )
        if performance_trace is not None:
            performance_trace.mark("T3_db_list_refresh_complete")
            surface = self._performance_current_surface()
            self._performance_request_completion_paint(performance_trace, surface)
            self._performance_consume_completion_paint(surface)
        btn = getattr(self.scan_worker, "_trigger_btn", None) or getattr(self, "btn_scan_email", None)
        if btn:
            orig_text = btn.property("original_text") or ("开始扫描" if btn is getattr(self, "btn_import_scan_selected", None) else ("默认" if btn is getattr(self, "btn_import_scan_default", None) else "同步"))
            self._clear_action_busy(btn, orig_text)
        self.write_log(f" [邮箱扫描] 失败: {err_msg}")
        self.statusBar().showMessage("邮箱扫描执行出错！", 4000)
        self._performance_completion_call(
            performance_trace,
            "completion_dialog",
            QMessageBox.critical,
            self,
            "错误",
            f"邮箱扫描执行出错: {err_msg}",
            surface=self._performance_current_surface(),
        )
        self._performance_active_completion_trace = None

    # ── Operations Bar Handlers ───────────────────────────────────────

    def _export_diagnostics_package(self):
        """Export a redacted diagnostics package for support and GitHub issues."""
        confirm = QMessageBox.question(
            self,
            "导出脱敏诊断包",
            (
                f"{FEEDBACK_PRIVACY_NOTICE}\n\n"
                "诊断包只包含 app_info.json、latest.log.redacted、config.redacted.json、"
                "environment.txt 和 privacy_scan_result.txt。\n\n"
                "不会打包 invoices.db、attachments/、exports/、PDF/OFD/图片、Excel、"
                "邮箱授权码、API Key 或完整下载链接。是否继续？"
            ),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        folder = QFileDialog.getExistingDirectory(self, "选择诊断包导出目录")
        if not folder:
            return
        try:
            zip_path = export_diagnostics_zip(folder)
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", f"导出脱敏诊断包失败: {exc}")
            return
        self.write_log(f"已导出脱敏诊断包: {zip_path.name}")
        self.statusBar().showMessage(f"已导出诊断包: {zip_path.name}", 5000)
        reply = QMessageBox.question(
            self,
            "导出完成",
            f"已生成脱敏诊断包:\n{zip_path}\n\n请勿额外上传 invoices.db、附件原件或未脱敏日志。\n\n是否打开所在文件夹？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if reply == QMessageBox.Yes:
            self._open_local_path(zip_path.parent)

    def _open_github_issues(self):
        """Open the GitHub issue chooser."""
        QMessageBox.information(
            self,
            "反馈前隐私提示",
            FEEDBACK_PRIVACY_NOTICE,
        )
        if not QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)):
            QApplication.clipboard().setText(GITHUB_ISSUES_URL)
            QMessageBox.warning(
                self,
                "无法打开浏览器",
                f"无法自动打开 GitHub Issues 页面，链接已复制到剪贴板:\n{GITHUB_ISSUES_URL}",
            )
            self.write_log("无法自动打开 GitHub Issues 页面，已复制链接到剪贴板。")
            self.statusBar().showMessage("GitHub Issues 链接已复制", 5000)
            return
        self.write_log("已打开 GitHub Issues 页面。")
        self.statusBar().showMessage("已打开 GitHub Issues", 3000)

    def _get_toolbar_action_buttons(self) -> list:
        """Return all top-level toolbar action buttons for busy-state management."""
        btns = []
        for attr in ("btn_import_local", "btn_mobile_upload", "btn_scan_email", "btn_toolbar_export"):
            btn = getattr(self, attr, None)
            if btn is not None:
                btns.append(btn)
        return btns

    def _set_action_busy(self, active_btn, busy_text: str):
        """Mark *active_btn* as the running action: show busy text, disable others.

        The active button gets a 'busy' QSS property so it stays visually blue/active,
        while other toolbar buttons are disabled (grey) and cleared of focus.
        """
        active_btn.setProperty("_original_text", active_btn.text())
        active_btn.setText(busy_text)
        # Mark as busy via QSS property (styled as active in CSS)
        active_btn.setProperty("busy", "true")
        active_btn.clearFocus()

        # Save enabled states of all toolbar buttons
        self._toolbar_btn_states = {}
        for btn in self._get_toolbar_action_buttons():
            self._toolbar_btn_states[btn] = btn.isEnabled()

        # Disable all buttons
        for btn in self._get_toolbar_action_buttons():
            btn.setEnabled(False)
            btn.clearFocus()

        # Polish to pick up the new property value in QSS
        active_btn.style().unpolish(active_btn)
        active_btn.style().polish(active_btn)

        # Process events so the visual change renders immediately
        QApplication.processEvents()

    def _clear_action_busy(self, active_btn, original_text: str):
        """Restore all toolbar buttons to their normal enabled state."""
        if active_btn is None or not hasattr(active_btn, "property"):
            return
        stored = active_btn.property("_original_text")
        active_btn.setText(stored if stored else original_text)
        active_btn.setProperty("busy", "false")
        active_btn.style().unpolish(active_btn)
        active_btn.style().polish(active_btn)

        # Restore saved states if they exist
        saved_states = getattr(self, "_toolbar_btn_states", {})
        for btn in self._get_toolbar_action_buttons():
            if btn in saved_states:
                btn.setEnabled(saved_states[btn])
            else:
                btn.setEnabled(True)
        self._toolbar_btn_states = {}
        QApplication.processEvents()

    def _import_local_clicked(self):
        """Trigger QFileDialog to choose a directory for invoice importing."""
        folder = QFileDialog.getExistingDirectory(self, "选择本地发票文件夹")
        if not folder:
            return

        self._start_local_import(Path(folder))

    def _import_local_files_clicked(self):
        """Pick individual invoice files without importing a whole folder."""
        files, _selected_filter = QFileDialog.getOpenFileNames(
            self,
            "选择本地发票文件",
            "",
            "发票文件 (*.pdf *.ofd *.xml *.png *.jpg *.jpeg *.heic *.zip);;所有文件 (*)",
        )
        if not files:
            return
        self._start_local_import_paths([Path(path) for path in files])

    def _start_local_import_paths(self, file_paths):
        """Import an explicit set of dropped files through the normal worker."""
        paths = tuple(Path(path).resolve() for path in file_paths)
        if not paths:
            return False
        return self._start_local_import(
            paths[0].parent,
            file_paths=paths,
            allow_external_file_paths=True,
        )

    def _start_local_import(
        self,
        path: Path,
        *,
        file_paths=None,
        allow_external_file_paths: bool = False,
    ) -> bool:
        path = Path(path)
        if not self._try_begin_data_operation("本地导入"):
            return False
        self._clear_local_failure_details()
        file_count = len(file_paths) if file_paths is not None else None
        if file_count is None:
            self.write_log(" [本地导入] 已选择本地发票文件夹。")
            self.statusBar().showMessage("正在读取与导入本地发票文件夹…")
        else:
            self.write_log(f" [本地导入] 已选择 {file_count} 个本地文件。")
            self.statusBar().showMessage(f"正在读取与导入 {file_count} 个本地文件…")
        self._set_action_busy(self.btn_import_local, "导入中...")

        # Spawn asynchronous thread worker
        self.import_worker = LocalImportWorker(
            path,
            self.db_path,
            file_paths=file_paths,
            allow_external_file_paths=allow_external_file_paths,
        )
        self.import_worker.finished.connect(self._import_local_finished)
        self.import_worker.error.connect(self._import_local_error)
        try:
            self.import_worker.start()
        except Exception:
            self._end_data_operation("本地导入")
            self._clear_action_busy(self.btn_import_local, "导入")
            raise
        return True

    def _mobile_upload_clicked(self):
        self._switch_main_page("imports")
        self._set_import_source_selected("mobile")

    def _mobile_upload_started(self, result: dict):
        self._mobile_upload_processing = True
        _log.info(
            "[手机上传] gui batch processing batch_id=%s",
            str(result.get("batch_id") or "<missing>"),
        )
        self._refresh_overview_page()
        self._refresh_imports_page()

    def _mobile_upload_finished(self, result: dict):
        t0 = result.get("_performance_t0_monotonic") if isinstance(result, dict) else None
        performance_trace = self._performance_probe.begin(
            "upload_complete",
            started_at=t0,
            t0_source="worker" if t0 is not None else "gui_signal",
        )
        self._performance_active_completion_trace = performance_trace
        if performance_trace is not None:
            performance_trace.mark("T1_gui_signal")
        self._mobile_upload_processing = False
        self._clear_review_scope(reload=False)
        imported = result.get("imported", {})
        imported_stats = imported if isinstance(imported, dict) else {}
        added = int(result.get("created", imported_stats.get("added", result.get("added", imported if isinstance(imported, int) else 0))) or 0)
        upload_duplicates = int(result.get("upload_duplicate", result.get("duplicate", 0)) or 0)
        business_duplicates = int(result.get("business_duplicate", imported_stats.get("duplicates", 0)) or 0)
        duplicates = upload_duplicates + business_duplicates
        upload_failed = int(result.get("upload_failed", result.get("failed", 0)) or 0)
        import_failed = int(result.get("import_failed", imported_stats.get("failed", 0)) or 0)
        failed = upload_failed + import_failed
        duplicate_outcomes = tuple(result.get(
            "duplicate_outcomes",
            imported_stats.get("duplicate_outcomes", ()),
        ))
        if duplicates != len(duplicate_outcomes):
            _log.warning(
                "[手机上传] duplicate outcome count mismatch expected=%s actual=%s",
                duplicates,
                len(duplicate_outcomes),
            )
        scanned = int(
            result.get(
                "received",
                int(result.get("accepted", 0) or 0) + upload_duplicates,
            ) or 0
        )
        new_ids = result.get(
            "new_invoice_ids",
            imported_stats.get("new_invoice_ids", ())
        )
        review_ids = result.get(
            "review_invoice_ids",
            imported_stats.get("review_invoice_ids", new_ids)
        )
        restored_ids = result.get(
            "restored_invoice_ids",
            imported_stats.get("restored_invoice_ids", ())
        )
        imported_restored = int(imported_stats.get("restored", 0) or 0)
        restored_id_tuple = tuple(dict.fromkeys(
            int(rid) for rid in restored_ids if int(rid) > 0
        ))
        if imported_restored > 0:
            imported_restored_ids = set(imported_stats.get("restored_invoice_ids", ()))
            direct_restored_count = sum(1 for rid in restored_id_tuple if rid not in imported_restored_ids)
            restored = imported_restored + direct_restored_count
        else:
            restored = len(restored_id_tuple)

        activity = None
        if added or duplicates or failed or restored or review_ids:
            activity = self._record_import_activity(
                "mobile",
                scanned=scanned,
                added=added,
                restored=restored,
                duplicates=duplicates,
                failed=failed,
                batch_id=str(result.get("batch_id") or ""),
                status="complete",
                new_invoice_ids=new_ids,
                review_invoice_ids=review_ids,
                duplicate_outcomes=duplicate_outcomes,
            )
            _log.info(
                "[手机上传] run history appended batch_id=%s",
                str(result.get("batch_id") or "<missing>"),
            )
        if performance_trace is not None:
            performance_trace.mark("T2_state_update")
        self.write_log(" [扫码上传] 手机上传批次已完成，正在刷新发票列表。")
        pending_ids = (
            self._remaining_review_ids(activity)
            if activity is not None and review_ids
            else ()
        )
        target_surface = "review" if pending_ids else "imports"
        if pending_ids and activity is not None:
            prepared_ids = self._prepare_import_activity_review(
                activity,
                pending_ids=pending_ids,
            )
            self._performance_completion_call(
                performance_trace,
                "load_invoices",
                self._load_invoices,
                surface="review",
            )
        else:
            prepared_ids = ()
            self._performance_completion_call(
                performance_trace,
                "load_invoices",
                self._load_invoices,
                surface="imports",
            )
        self._performance_completion_call(
            performance_trace,
            "load_claims",
            self._load_claims,
            surface="review",
        )
        self._mark_hidden_completion_pages(target_surface)
        if performance_trace is not None:
            performance_trace.mark("T3_db_list_refresh_complete")
            self._performance_request_completion_paint(
                performance_trace,
                target_surface,
            )
        if prepared_ids and activity is not None:
            self._performance_completion_call(
                performance_trace,
                "open_review",
                self._open_import_activity_review,
                activity,
                pending_ids=prepared_ids,
                scope_prepared=True,
                surface="review",
            )
        else:
            self._performance_completion_call(
                performance_trace,
                "page_handoff",
                self._switch_main_page,
                "imports",
                surface="imports",
            )
            self._set_import_source_selected("mobile")
        if performance_trace is not None and self._performance_pending_completion is not None:
            self._performance_consume_completion_paint(self._performance_current_surface())
        self._performance_active_completion_trace = None

    def _format_local_import_summary(self, stats: dict) -> str:
        lines = [
            "本地发票批量导入完成：",
            "",
            f"- 成功识别: {stats.get('added', 0)} 条",
            f"- 重复跳过: {stats.get('duplicates', 0)} 条",
            f"- 冲突待确认: {stats.get('conflicts', 0)} 条",
            f"- 需人工确认材料: {stats.get('pending_manual', 0)} 条",
            f"- 真正失败: {stats.get('failed', 0)} 条",
        ]
        discovered = int(stats.get("archive_members_discovered", 0) or 0)
        if discovered:
            processed = int(stats.get("archive_members_processed", 0) or 0)
            unprocessed = int(stats.get("archive_members_unprocessed", 0) or 0)
            lines.extend([
                "",
                f"- 压缩包成员: 发现 {discovered} / 已处理 {processed} / 未处理 {unprocessed}",
            ])
            details = list(stats.get("skipped_details", ()) or ())
            for item in details[:5]:
                source = str(item.get("source") or "压缩包")
                reason = str(item.get("reason") or "未处理")
                lines.append(f"  · {source}: {reason}")
        if stats.get("failure_details"):
            lines.extend(["", "关闭后可在导入中心的本次运行中点击“查看失败明细”，定位失败文件并按原因处理。"])
        return "\n".join(lines)

    def _import_local_finished(self, stats: dict):
        if not self._worker_callback_allowed():
            return
        t0 = stats.get("_performance_t0_monotonic") if isinstance(stats, dict) else None
        performance_trace = self._performance_probe.begin(
            "local_import",
            started_at=t0,
            t0_source="worker" if t0 is not None else "gui_signal",
        )
        self._performance_active_completion_trace = performance_trace
        if performance_trace is not None:
            performance_trace.mark("T1_gui_signal")
        self._end_data_operation("本地导入")
        self._clear_action_busy(self.btn_import_local, "导入")
        added = stats.get("added", 0)
        duplicates = stats.get("duplicates", 0)
        conflicts = stats.get("conflicts", 0)
        pending_manual = stats.get("pending_manual", 0)
        failed = stats.get("failed", 0)
        restored = stats.get("restored", 0)
        new_ids = stats.get("new_invoice_ids", ())
        review_ids = stats.get("review_invoice_ids", new_ids)
        if stats.get("cancelled"):
            self._record_import_activity(
                "local",
                added=added,
                restored=restored,
                duplicates=duplicates,
                failed=failed,
                status="cancelled",
                new_invoice_ids=new_ids,
                review_invoice_ids=review_ids,
                local_failure_details=stats.get("failure_details", ()),
            )
            if performance_trace is not None:
                performance_trace.mark("T2_state_update")
            self.write_log(
                f"⏹ [本地导入] 已取消：已完成 {added + duplicates + conflicts + pending_manual + failed} 项，"
                "未开始后续文件。"
            )
            self.statusBar().showMessage(
                f"本地导入已取消：已完成 {added + duplicates + conflicts + pending_manual + failed} 项",
                4000,
            )
            self._performance_completion_call(
                performance_trace,
                "load_invoices",
                self._load_invoices,
                surface="review",
            )
            self._refresh_visible_completion_page(performance_trace)
            if performance_trace is not None:
                performance_trace.mark("T3_db_list_refresh_complete")
                surface = self._performance_current_surface()
                self._performance_request_completion_paint(performance_trace, surface)
                self._performance_consume_completion_paint(surface)
            self._performance_active_completion_trace = None
            return
        self._record_import_activity(
            "local",
            added=added,
            restored=restored,
            duplicates=duplicates,
            failed=failed,
            status="complete",
            new_invoice_ids=new_ids,
            review_invoice_ids=review_ids,
            local_failure_details=stats.get("failure_details", ()),
        )
        if performance_trace is not None:
            performance_trace.mark("T2_state_update")
        self.write_log(
            f"合格 [本地导入] 完成：成功识别 {added} 条，重复 {duplicates} 条，"
            f"冲突待确认 {conflicts} 条，需人工确认材料 {pending_manual} 条，真正失败 {failed} 条。"
        )
        self.statusBar().showMessage(
            f"本地导入完成: 成功识别 {added}, 重复 {duplicates}, 冲突 {conflicts}, "
            f"需人工确认材料 {pending_manual}, 失败 {failed}",
            4000,
        )

        self._performance_completion_call(
            performance_trace,
            "load_invoices",
            self._load_invoices,
            surface="review",
        )
        self._refresh_visible_completion_page(performance_trace)
        if performance_trace is not None:
            performance_trace.mark("T3_db_list_refresh_complete")
            surface = self._performance_current_surface()
            self._performance_request_completion_paint(performance_trace, surface)
            self._performance_consume_completion_paint(surface)
        self._performance_completion_call(
            performance_trace,
            "completion_dialog",
            QMessageBox.information,
            self,
            "导入完成",
            self._format_local_import_summary(stats),
            surface=self._performance_current_surface(),
        )
        self._performance_active_completion_trace = None

    def _import_local_error(self, err_msg: str):
        if not self._worker_callback_allowed():
            return
        self._end_data_operation("本地导入")
        self._clear_action_busy(self.btn_import_local, "导入")
        self._record_import_activity("local", failed=1, status="failed")
        self.write_log(f" [本地导入] 失败: {err_msg}")
        self.statusBar().showMessage("本地发票导入失败！", 4000)
        self._refresh_imports_page()
        QMessageBox.critical(self, "错误", f"本地导入执行出错: {err_msg}")

    def _open_settings_dialog(self, sub_tab: int = 0):
        """Deprecated compatibility proxy for the former modal settings center.

        The in-window settings page is the single authoritative surface.  Keep
        this method for old callbacks only; the legacy modal settings center no longer exists.
        """
        self._switch_main_page("settings", sub_tab=sub_tab)


    def _v5_show_failed_details_dialog(self):
        from .pending_issues import PendingIssuesDialog
        dialog = PendingIssuesDialog(
            self,
            self._pending_failure_groups(),
            account_names=self._pending_failure_account_names(),
            retry_callback=self._retry_pending_failures,
            reauth_callback=self._open_reauth_from_pending,
        )
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _scan_email_finished_legacy(self, res: dict):
        self._clear_action_busy(self.btn_scan_email, "同步")
        summary = self._build_scan_summary(res, getattr(self.scan_worker, "summary_logs", []))
        self._last_scan_summary = summary

        self.write_log(
            "合格 [邮箱扫描] 完成！"
            f"新增 {summary['new']}，恢复 {summary['restored']}，重复 {summary['duplicates']}，"
            f"链接失败 {summary['link_failed']}，待重试 {summary['pending_retry']}。"
        )
        self.write_log(
            "[扫描摘要] "
            f"rule_excluded={summary['rule_excluded']} "
            f"no_candidate_link={summary['no_candidate_link']} "
            f"download_failed={summary['download_failed']} "
            f"manual_required={summary['manual_review_required']} "
            f"parse_failed={summary['parse_failed']} "
            f"ai_auth_failed={summary['ai_auth_failed']} "
            f"ai_pending_classification={summary['ai_pending_classification']}"
        )
        self.statusBar().showMessage(self._format_scan_summary_status(summary), 6000)

        QMessageBox.information(
            self, "扫描完成",
            self._format_scan_summary_message(summary)
        )
        self._load_invoices()
        self._load_claims()
        self._refresh_overview_page()
        self._refresh_imports_page()
        self._refresh_settings_page()

    def _build_scan_summary(self, res: dict, logs: list[str] | None = None) -> dict:
        logs = [str(line or "") for line in (logs or [])]
        restored = sum(1 for line in logs if "已恢复已删除的重复发票" in line)
        duplicates = sum(
            1 for line in logs
            if ("跳过重复" in line or "重复发票" in line) and "已恢复已删除" not in line
        )
        link_failed = sum(1 for line in logs if "未获得官方 PDF/OFD" in line or "链接下载失败" in line)
        pending_retry = sum(1 for line in logs if "保留为待下载" in line or "待下载以便重试" in line or "待重试" in line)
        manual_review_required = int(
            res.get("manual_review_required", res.get("pending_manual", 0)) or 0
        )
        downloaded = int(res.get("downloaded", 0) or 0)
        no_candidate_link = int(res.get("no_candidate_link", 0) or 0)
        download_failed = int(res.get("download_failed", 0) or 0)
        parse_failed = int(res.get("parse_failed", 0) or 0)
        link_failed = max(link_failed, no_candidate_link + download_failed + parse_failed)
        failed_summaries = [str(x or "") for x in (res.get("failed_summaries") or [])]
        ai_pending_classification = int(res.get("ai_pending_classification", 0) or 0)
        return {
            "scanned_headers": int(
                res.get("scanned_headers", res.get("scanned", 0)) or 0
            ),
            "new_email_headers": int(res.get("new_email_headers", 0) or 0),
            "classified_invoice": int(res.get("classified_invoice", 0) or 0),
            "downloaded_emails": int(
                res.get("downloaded_emails", downloaded) or 0
            ),
            "new": int(
                res.get("new_invoice_records", res.get("new", downloaded)) or 0
            ),
            "restored": max(
                int(res.get("restored_deleted", 0) or 0),
                restored,
            ),
            "duplicates": max(
                int(
                    res.get(
                        "duplicate_invoices",
                        res.get("duplicates", 0),
                    ) or 0
                ),
                duplicates,
            ),
            "link_failed": link_failed,
            "rule_excluded": int(res.get("rule_excluded", 0) or 0),
            "no_candidate_link": no_candidate_link,
            "download_failed": download_failed,
            "parse_failed": parse_failed,
            "manual_review_required": manual_review_required,
            "pending_retry": max(int(res.get("pending_retry", 0) or 0), pending_retry),
            "failed": int(res.get("failed", res.get("failed_count", 0)) or 0),
            "failed_summaries": failed_summaries[:5],
            "ai_auth_failed": bool(res.get("ai_auth_failed", False)),
            "ai_pending_classification": ai_pending_classification,
        }

    def _format_scan_summary_status(self, summary: dict) -> str:
        return (
            f"邮箱扫描完成: 新增记录 {summary.get('new', 0)}，恢复 {summary.get('restored', 0)}，"
            f"重复 {summary.get('duplicates', 0)}，需人工确认材料 {summary.get('manual_review_required', 0)}，"
            f"待重试 {summary.get('pending_retry', 0)}，"
            f"失败 {summary.get('failed', 0)}"
        )

    def _format_scan_summary_message(self, summary: dict) -> str:
        failures = [str(line or "") for line in (summary.get("failed_summaries") or [])]
        failure_text = "\n".join(f"  - {line}" for line in failures[:5]) if failures else "无"
        ai_pending = int(summary.get("ai_pending_classification", 0) or 0)
        ai_text = ""
        if summary.get("ai_auth_failed"):
            ai_text = f"- AI 已暂停，{ai_pending} 封邮件待分类。\n"
        return (
            "邮箱增量扫描完成。\n\n"
            f"- 扫描邮件头: {summary.get('scanned_headers', 0)} 封\n"
            f"- 新入库邮件头: {summary.get('new_email_headers', 0)} 封\n"
            f"- 判定为发票候选: {summary.get('classified_invoice', 0)} 封\n"
            f"- 成功处理邮件: {summary.get('downloaded_emails', 0)} 封\n"
            f"- 新增记录（发票或待补全材料）: {summary.get('new', 0)} 条\n"
            f"- 恢复软删除: {summary.get('restored', 0)} 条\n"
            f"- 重复已存在: {summary.get('duplicates', 0)} 条\n"
            f"- 规则排除历史误分类: {summary.get('rule_excluded', 0)} 封\n"
            f"- 未找到候选链接: {summary.get('no_candidate_link', 0)} 封\n"
            f"- 链接下载失败: {summary.get('download_failed', 0)} 封\n"
            f"- 需人工确认材料: {summary.get('manual_review_required', 0)} 条\n"
            f"- 下载内容解析失败: {summary.get('parse_failed', 0)} 封\n"
            f"- 待重试: {summary.get('pending_retry', 0)} 封\n"
            f"- 处理失败: {summary.get('failed', 0)} 封\n"
            f"{ai_text}"
            f"失败摘要:\n{failure_text}\n\n"
            "说明：新入库邮件头不等于新增发票；需人工确认材料不是处理失败。\n"
            "如果没有看到预期发票，请清空筛选，或用发票号、购买方、金额搜索。"
        )

    def _scan_email_error_legacy(self, err_msg: str):
        self._clear_action_busy(self.btn_scan_email, "同步")
        self.write_log(f" [邮箱扫描] 失败: {err_msg}")
        self.statusBar().showMessage("邮箱扫描处理失败！", 4000)
        QMessageBox.critical(self, "错误", f"邮箱扫描执行出错: {err_msg}")

class StartupSplash(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(400, 220)

        # Main layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Glassmorphic Dark Container
        self.container = QFrame(self)
        self.container.setObjectName("SplashContainer")
        self.container.setStyleSheet("""
            QFrame#SplashContainer {
                background-color: #1F2937;
                border: 1px solid #374151;
                border-radius: 10px;
            }
        """)
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(30, 30, 30, 30)
        container_layout.setSpacing(15)

        # App Title
        self.title_label = QLabel("Invoice Hub", self)
        self.title_label.setFont(QFont("Segoe UI", 20, QFont.Bold))
        self.title_label.setStyleSheet("color: white; border: none; background: transparent;")
        self.title_label.setAlignment(Qt.AlignCenter)
        container_layout.addWidget(self.title_label)

        # Separator line
        line = QFrame(self)
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("background-color: #374151; max-height: 1px; border: none;")
        container_layout.addWidget(line)

        # Subtitle / status
        self.status_label = QLabel("正在启动 Invoice Hub...", self)
        # Keep Chinese text on an installed CJK family. Requesting Segoe UI
        # makes the first Windows show enumerate fallback fonts, which caused
        # multi-second cold-start hard-fault stalls before first paint.
        status_font = QFont()
        status_font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"])
        status_font.setPointSize(10)
        self.status_label.setFont(status_font)
        self.status_label.setStyleSheet("color: #9CA3AF; border: none; background: transparent;")
        self.status_label.setAlignment(Qt.AlignCenter)
        container_layout.addWidget(self.status_label)

        # Progress bar
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: none;
                background-color: #374151;
                height: 4px;
                border-radius: 2px;
                text-align: center;
            }
            QProgressBar::chunk {
                background-color: #3B82F6;
                border-radius: 2px;
            }
        """)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(10)
        container_layout.addWidget(self.progress_bar)

        layout.addWidget(self.container)

        # Center on screen
        self._center()

    def _center(self):
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.geometry()
            x = (geo.width() - self.width()) // 2
            y = (geo.height() - self.height()) // 2
            self.move(x, y)

    def show_message(self, message: str, progress_val: int = None):
        self.status_label.setText(message)
        if progress_val is not None:
            self.progress_bar.setValue(progress_val)
        # Force processing of events to update immediately!
        if self.isVisible():
            QApplication.processEvents()


def start_gui_app(db_path: Path, startup_probe: bool = False, app_init_ms: int = 0):
    """QApplication instantiation launcher.

    Args:
        db_path: Path to the SQLite database.
        startup_probe: If True, exit immediately after the first idle event-loop
            cycle (used for CI startup-performance measurement).
        app_init_ms: Pre-measured import-time cost in milliseconds (APP_INIT_MS).
    """
    import time as _time
    import json
    _t_launch = _time.monotonic()
    configure_high_dpi_platform()
    app = QApplication(sys.argv)
    from .i18n import install_chinese_translations

    install_chinese_translations(app)

    env_probe = os.environ.get("INVOICE_HUB_STARTUP_PROBE") == "1"
    is_probe = startup_probe or env_probe

    splash = None
    if not is_probe:
        splash = StartupSplash()
        splash.show()
        splash.show_message("正在启动 Invoice Hub...", 15)

    window = InvoiceReviewApp(db_path, splash=splash, startup_probe=is_probe)

    if is_probe:
        main_window_show_ms = 0
        startup_ms = app_init_ms
        db_open_ms = getattr(window, "db_open_ms", 0)
        gui_init_ms = getattr(window, "gui_init_ms", 0)
        first_load_ms = getattr(window, "first_load_ms", 0)
        first_paint_ms = 0
        total_startup_ms = app_init_ms
    else:
        if splash is None:
            window.show()
        _t_shown = _time.monotonic()
        main_window_show_ms = int((_t_shown - _t_launch) * 1000)
        startup_ms = app_init_ms + main_window_show_ms
        db_open_ms = getattr(window, "db_open_ms", 0)
        gui_init_ms = getattr(window, "gui_init_ms", 0)
        first_load_ms = getattr(window, "first_load_ms", 0)
        first_paint_ms = int((_t_shown - _t_launch) * 1000)
        total_startup_ms = app_init_ms + first_paint_ms

    if is_probe:
        # Emit structured timing metrics to stdout for CI parsing.
        print(f"APP_INIT_MS={app_init_ms}", flush=True)
        print(f"DB_OPEN_MS={db_open_ms}", flush=True)
        print(f"MAIN_WINDOW_SHOW_MS={main_window_show_ms}", flush=True)
        print(f"STARTUP_MS={startup_ms}", flush=True)
        print(f"GUI_INIT_MS={gui_init_ms}", flush=True)
        print(f"FIRST_LOAD_MS={first_load_ms}", flush=True)
        print(f"FIRST_PAINT_MS={first_paint_ms}", flush=True)
        print(f"TOTAL_STARTUP_MS={total_startup_ms}", flush=True)
        _log.info(
            "[startup-probe] APP_INIT_MS=%d  DB_OPEN_MS=%d  MAIN_WINDOW_SHOW_MS=%d  STARTUP_MS=%d  GUI_INIT_MS=%d  FIRST_LOAD_MS=%d  FIRST_PAINT_MS=%d  TOTAL_STARTUP_MS=%d",
            app_init_ms, db_open_ms, main_window_show_ms, startup_ms, gui_init_ms, first_load_ms, first_paint_ms, total_startup_ms,
        )

        probe_file = os.environ.get("INVOICE_HUB_STARTUP_PROBE_FILE")
        if probe_file:
            try:
                metrics_data = {
                    "STARTUP_MS": startup_ms,
                    "APP_INIT_MS": app_init_ms,
                    "DB_OPEN_MS": db_open_ms,
                    "MAIN_WINDOW_SHOW_MS": main_window_show_ms,
                    "GUI_INIT_MS": gui_init_ms,
                    "FIRST_LOAD_MS": first_load_ms,
                    "FIRST_PAINT_MS": first_paint_ms,
                    "TOTAL_STARTUP_MS": total_startup_ms,
                }
                with open(probe_file, "w", encoding="utf-8") as f:
                    json.dump(metrics_data, f, indent=2)
                _log.info("Startup probe metrics written to file: %s", probe_file)
            except Exception as exc:
                _log.error("Failed to write startup probe file: %s", exc)

        os._exit(0)

    sys.exit(app.exec())
