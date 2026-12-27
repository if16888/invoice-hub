# -*- coding: utf-8 -*-
"""
Invoice Hub PySide6 QSS StyleSheet
"""

from .design_tokens import (
    DESIGN_TOKEN_VERSION,
    DESIGN_V1_BUYER_WARNING,
    DESIGN_V1_COLORS,
    DESIGN_V1_METRICS,
    DESIGN_V1_SPACING,
    DESIGN_V1_TYPE,
    apply_legacy_color_tokens,
    canonical_legacy_color_tokens,
)

from PySide6.QtWidgets import QWidget

PRIMARY_BUTTON_STYLE = "QPushButton.PrimaryBtn"
SECONDARY_BUTTON_STYLE = "QPushButton.SecondaryBtn"
TOOLBAR_ACTION_STYLE = "QPushButton.ToolbarActionBtn"
FILTER_BUTTON_STYLE = "QPushButton.FilterBtn"
ACTIVE_FILTER_STYLE = "QPushButton.FilterBtn:checked"
DISABLED_BUTTON_STYLE = "QPushButton:disabled"
MENU_STYLE = """
/* QMenu dropdown styling */
QMenu {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    min-height: 28px;
    padding: 6px 24px 6px 16px;
    color: #374151;
    background: transparent;
    border-radius: 6px;
}
QMenu::icon {
    padding-left: 8px;
}
QMenu::item:selected {
    background-color: #F3F4F6;
    color: #111827;
}
QMenu::separator {
    height: 1px;
    background: #E5E7EB;
    margin: 6px 8px;
}
"""

# P1-21: every product value below is derived from the single Design v1
# authority in design_tokens; styles.py only keeps compatible names.
SIDEBAR_EXPANDED_WIDTH = DESIGN_V1_METRICS["sidebar_width"]
SIDEBAR_COLLAPSED_WIDTH = DESIGN_V1_METRICS["sidebar_compact_width"]
PAGE_MARGIN = DESIGN_V1_METRICS["page_margin"]
PAGE_HEADER_HEIGHT = 54
SECTION_GAP = DESIGN_V1_METRICS["section_gap"]
CARD_GAP = DESIGN_V1_SPACING["md"]
CARD_PADDING = DESIGN_V1_SPACING["md"]
DETAIL_PANEL_WIDTH = 352  # legacy alias; review_layout owns the elastic range
CONTEXT_PANEL_WIDTH = 380

SPACE_2 = 2  # exception: hairline separators only
SPACE_4 = DESIGN_V1_SPACING["xs"]
SPACE_8 = DESIGN_V1_SPACING["sm"]
SPACE_12 = DESIGN_V1_SPACING["md"]
SPACE_16 = DESIGN_V1_SPACING["lg"]
SPACE_20 = 20  # exception: pre-grid legacy spacing, do not extend
SPACE_24 = DESIGN_V1_SPACING["xl"]
SPACE_32 = DESIGN_V1_SPACING["xxl"]

CONTROL_HEIGHT_SM = 28
CONTROL_HEIGHT_MD = DESIGN_V1_METRICS["control_height"]
ICON_BUTTON_SIZE = DESIGN_V1_METRICS["icon_button_size"] + 2
COMPACT_ROW_HEIGHT = 28
LIST_ROW_HEIGHT = 56

RADIUS_SM = DESIGN_V1_METRICS["radius_small"]
RADIUS_MD = DESIGN_V1_METRICS["radius_medium"]
RADIUS_LG = DESIGN_V1_METRICS["radius_large"]
CARD_RADIUS = RADIUS_LG

TYPE_PAGE_TITLE = DESIGN_V1_TYPE["page_title"]
TYPE_SECTION_TITLE = DESIGN_V1_TYPE["section_title"]
TYPE_BODY = DESIGN_V1_TYPE["body"]
TYPE_SECONDARY = DESIGN_V1_TYPE["secondary"]
TYPE_CAPTION = DESIGN_V1_TYPE["caption"]
TYPE_METRIC = DESIGN_V1_TYPE["metric"]
TYPE_BADGE = DESIGN_V1_TYPE["badge"]

# Compatibility keys are derived from the Design v1 authority in design_tokens;
# this module must not maintain a second copy of product token values.
COLOR_TOKENS: dict[str, str] = canonical_legacy_color_tokens()

_BASE_STYLESHEET = """
QMainWindow {
    background-color: #F6F8FB;
}
QFrame#WorkbenchNav {
    background-color: #FFFFFF;
    border-right: 1px solid #E5EAF2;
}
QLabel#WorkbenchNavTitle {
    color: #172033;
    background: transparent;
    font-size: 17px;
    font-weight: 700;
}
QLabel#WorkbenchNavSubtitle {
    color: #667085;
    background: transparent;
    font-size: 12px;
    font-weight: 500;
}
QPushButton.WorkbenchNavButton {
    background-color: transparent;
    color: #344054;
    border: none;
    border-radius: 8px;
    padding: 8px 12px;
    text-align: left;
    font-size: 13px;
    font-weight: 500;
    min-height: 40px;
}
QPushButton.WorkbenchNavButton:hover {
    background-color: #F8FAFC;
    color: #172033;
}
QPushButton.WorkbenchNavButton[collapsed="true"] {
    padding: 10px 0;
    text-align: center;
}
QPushButton.WorkbenchNavButton:checked {
    background-color: #EFF6FF;
    border: 1px solid #BFDBFE;
    color: #2563EB;
    font-weight: 600;
}
QPushButton.WorkbenchNavButton[collapsed="true"] {
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0;
}
QPushButton.WorkbenchNavButton[collapsed="true"]:hover {
    background-color: #F8FAFC;
}
QPushButton.WorkbenchNavButton[collapsed="true"]:checked {
    background: #EFF6FF;
    border: none;
    border-left: 3px solid #2563EB;
    border-radius: 6px;
}
QFrame#WorkbenchTopToolbar {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
    padding: 6px 12px;
    min-height: 56px;
    max-height: 56px;
}
QFrame.WorkbenchCard, QFrame#WorkbenchCard {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QSplitter::handle {
    background: transparent;
}
QToolButton#WorkbenchTopIconButton {
    background-color: #FFFFFF;
    color: #475569;
    border: 1px solid #E5EAF2;
    border-radius: 8px;
    padding: 0;
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
}
QToolButton#WorkbenchTopIconButton:hover {
    background-color: #F8FAFC;
    border-color: #CBD5E1;
    color: #172033;
}
QPushButton#WorkbenchUserButton {
    background-color: #FFFFFF;
    color: #172033;
    border: 1px solid #E5EAF2;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton#WorkbenchUserButton:hover {
    background-color: #F8FAFC;
    border-color: #CBD5E1;
}
QWidget {
    font-family: "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 9pt;
    color: #111827;
}
QLabel {
    font-size: 13px;
    font-weight: 500;
    color: #374151;
}
QLabel.StatusBadge {
    background-color: #F2F4F7;
    color: #475467;
    border: 1px solid #E2E8F0;
    border-radius: 999px;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 600;
}
QLabel.StatusBadge[variant="review"] {
    background-color: #FFFAEB;
    color: #B54708;
    border-color: #FED7AA;
}
QLabel.StatusBadge[variant="approved"] {
    background-color: #ECFDF3;
    color: #067647;
    border-color: #ABEFC6;
}
QLabel.StatusBadge[variant="ignored"] {
    background-color: #F2F4F7;
    color: #475467;
    border-color: #E2E8F0;
}
QLabel.StatusBadge[variant="error"] {
    background-color: #FEF3F2;
    color: #B91C1C;
    border-color: #FCA5A5;
}
QLabel.SummaryAmount {
    color: #111827;
    font-size: 17px;
    font-weight: 700;
    margin-top: 1px;
    margin-bottom: 1px;
}
QLabel.SummaryMeta {
    color: #4B5563;
    font-size: 11px;
}
QLabel.SummarySeller {
    color: #111827;
    font-size: 11px;
    font-weight: 600;
}
QFrame#InvoiceRecordHeader {
    background-color: transparent;
    border: none;
}
QFrame#SummaryStrip {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}

QFrame#EmptyStateCard, QFrame#LoadingCard, QFrame#InlineErrorCard {
    background: #F8FAFC;
    border: 1px solid #E4E7EC;
    border-radius: 10px;
}
QFrame#ImportRecentEmptyState {
    background: transparent;
    border: none;
    border-radius: 0;
}
QLabel#EmptyStateIcon { color: #98A2B3; font-size: 22px; }
QLabel#EmptyStateTitle { color: #344054; font-size: 15px; font-weight: 600; }
QLabel#EmptyStateDescription { color: #667085; font-size: 12px; }
QFrame#PageHeader {
    background: transparent;
    border: none;
}
QLabel[class="PageTitle"] {
    color: #172033;
    font-size: 22px;
    font-weight: 600;
}
QLabel[class="PageHint"], QLabel[class="PageSubtitle"] {
    color: #667085;
    font-size: 13px;
    font-weight: 400;
}
QWidget#SegmentControl {
    background: #F2F4F7;
    border: 1px solid #E4E7EC;
    border-radius: 8px;
}
QWidget#SettingsModeSegment {
    background: #F2F4F7;
    border: 1px solid #E4E7EC;
    border-radius: 8px;
}
QPushButton[class="SegmentItem"] {
    background: transparent;
    color: #475467;
    border: none;
    border-radius: 6px;
    padding: 0 14px;
    font-size: 13px;
    font-weight: 500;
    text-align: center;
    min-height: 30px;
    max-height: 30px;
}
QPushButton[class="SegmentItem"]:hover {
    background: rgba(255, 255, 255, 0.6);
    color: #1D2939;
}
QPushButton[class="SegmentItem"]:checked {
    background: #FFFFFF;
    color: #1D4ED8;
    border: 1px solid #E4E7EC;
    font-weight: 600;
}
QFrame#CommandBar {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QFrame#SectionCard {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QFrame#SelectableSourceCard {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QFrame#SelectableSourceCard:hover {
    background-color: #F8FAFC;
    border-color: #B8D9E3;
}
QLabel#SourceCardCheck {
    color: #2563EB;
    font-size: 13px;
    font-weight: 600;
}
QFrame#SelectableSourceCard[selected="true"] {
    background-color: #EFFBFE;
    border: 1.5px solid #2563EB;
}
QLabel[class="SourceCardTitle"] {
    color: #172033;
    font-size: 13px;
    font-weight: 700;
}
QLabel[class="SourceCardDescription"] {
    color: #667085;
    font-size: 12px;
}
QFrame#CompactFieldRow {
    background: transparent;
    border-bottom: 1px solid #F1F5F9;
}
QFrame#ActivityTimeline {
    background: transparent;
    border: none;
}
QFrame.ActivityTimelineRow {
    border-bottom: 1px solid #F1F5F9;
    background: transparent;
}
QLabel[class="ActivityTimelineWhen"] { color: #667085; font-size: 11px; }
QLabel[class="ActivityTimelineTitle"] { color: #172033; font-size: 12px; font-weight: 600; }
QLabel[class="ActivityTimelineSummary"] { color: #667085; font-size: 11px; }
QFrame#DangerZone {
    background: #FFF8F8;
    border: 1px solid #FECACA;
    border-radius: 10px;
}
QFrame#ReadOnlyDetailPanel {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QFrame#SecondaryNavStack {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}
QListWidget#SecondaryNavList {
    background-color: #F8FAFC;
    border: none;
    border-right: 1px solid #E5EAF2;
    padding: 8px;
}
QListWidget#SecondaryNavList::item {
    min-height: 32px;
    border-radius: 8px;
    padding: 8px 10px;
    color: #475467;
}
QListWidget#SecondaryNavList::item:selected {
    background-color: #EFF6FF;
    color: #1D4ED8;
    font-weight: 600;
}
QLabel#InvoiceRecordTitle {
    color: #111827;
    font-size: 13px;
    font-weight: 700;
}
QLabel#InvoiceRecordMeta,
QLabel#InvoiceRecordSort,
QLabel#InvoiceRecordSelection {
    color: #64748B;
    font-size: 11px;
    font-weight: 600;
}
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    gridline-color: #F1F5F9;
    selection-background-color: #2563EB;
    selection-color: #FFFFFF;
    font-size: 13px;
}
QTableWidget::item:hover {
    background-color: #EEF2F6;
}
QTableWidget::item:selected {
    background-color: #2563EB;
    color: #FFFFFF;
}
QTableWidget::item:selected:active {
    background-color: #2563EB;
    color: #FFFFFF;
}
QTableWidget::item:selected:!active {
    background-color: #E5E5EA;
    color: #475467;
}
QListWidget#EntityList {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    padding: 4px;
}
QListWidget#EntityList::item {
    min-height: 28px;
    border-radius: 8px;
    padding: 8px 10px;
}
QListWidget#EntityList::item:selected {
    background-color: #EFF6FF;
    color: #1D4ED8;
}
QListWidget#EntityList::item:focus {
    outline: none;
    border: none;
}
QLabel[class="EntityListTitle"] {
    color: #172033;
    font-size: 13px;
    font-weight: 600;
}
QLabel[class="EntityListSubtitle"] {
    color: #667085;
    font-size: 12px;
}
QLabel[class="EntityListMeta"] {
    color: #475467;
    font-size: 12px;
    font-weight: 600;
}
QLabel[class="DetailValue"] {
    color: #172033;
    font-size: 13px;
}
QHeaderView::section {
    background-color: #F8FAFC;
    border: none;
    border-bottom: 1.5px solid #E5E7EB;
    padding: 3px 8px;
    min-height: 28px;
    font-weight: 600;
    color: #4B5563;
    font-size: 12px;
}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 13px;
    color: #172033;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border: 1.5px solid #2563EB;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #111827;
    border: 1px solid #D1D5DB;
    selection-background-color: #DBEAFE;
    selection-color: #1D4ED8;
    outline: 0;
}
QComboBox QAbstractItemView::item {
    min-height: 26px;
    padding: 4px 8px;
    background-color: #FFFFFF;
    color: #111827;
}
QComboBox QAbstractItemView::item:selected {
    background-color: #DBEAFE;
    color: #1D4ED8;
}
QLineEdit:read-only, QTextEdit:read-only, QPlainTextEdit:read-only {
    background-color: #F8FAFC;
    color: #374151;
    border: 1px solid #E5E7EB;
}
QFrame.DetailSection {
    background-color: #FFFFFF;
    border: none;
    border-radius: 0;
}
QFrame.DetailRowCard {
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
}
QFrame.DetailSection QLineEdit,
QFrame.DetailSection QComboBox,
QFrame.DetailSection QTextEdit {
    font-size: 12px;
}
QFrame.DetailWorkbench {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QFrame.SummaryCard[variant="embedded"] {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QFrame#DetailSummaryCard {
    background-color: #FFFFFF;
    border: none;
    border-radius: 10px;
}
QFrame.DetailSection[variant="flat"] {
    background-color: #FFFFFF;
    border: none;
    border-radius: 0;
}
QFrame.DetailDivider {
    background-color: #E5E7EB;
    border: none;
    margin-left: 16px;
    margin-right: 16px;
}
QFrame.DetailSubDivider {
    background-color: #EEF2F7;
    border: none;
    margin-top: 4px;
    margin-bottom: 2px;
}
QFrame.DetailStatus {
    background-color: #F8FAFC;
    border: none;
    border-top: 1px solid #E5E7EB;
    border-bottom-left-radius: 8px;
    border-bottom-right-radius: 8px;
}
QLabel.SectionTitle {
    color: #111827;
    font-size: 13px;
    font-weight: 600;
}
QLabel.SectionEyebrow {
    color: #64748B;
    font-size: 11px;
    font-weight: 600;
}
QLabel.SectionHint {
    color: #6B7280;
    font-size: 12px;
    font-weight: 400;
}
QLabel.FieldLabel {
    color: #475569;
    font-size: 12px;
    font-weight: 500;
}
QLabel.DetailFieldKey {
    color: #64748B;
    font-size: 12px;
    font-weight: 500;
}
QLabel.DetailAmount {
    color: #1D4ED8;
    font-size: 22px;
    font-weight: 600;
}
QLabel.DetailMeta {
    color: #64748B;
    font-size: 12px;
    font-weight: 500;
}
QLabel.DetailSeller {
    color: #111827;
    font-size: 17px;
    font-weight: 600;
}
QLabel.DetailCaption {
    color: #667085;
    font-size: 11px;
    font-weight: 400;
}
QLabel.InlineWarning {
    min-height: 44px;
    max-height: 56px;
    padding: 8px 12px;
    margin-top: 8px;
    margin-bottom: 8px;
    border-radius: 8px;
    background-color: #FFF7ED;
    border: 1px solid #FED7AA;
    color: #C2410C;
    font-size: 12px;
    font-weight: 500;
}
QLabel#CompactBuyerWarning {
    min-height: __BUYER_WARNING_MIN_HEIGHT__px;
    padding: __BUYER_WARNING_PADDING_Y__px __BUYER_WARNING_PADDING_X__px;
    margin-top: __BUYER_WARNING_MARGIN_Y__px;
    margin-bottom: __BUYER_WARNING_MARGIN_Y__px;
    border-radius: 6px;
    font-size: 12px;
}
QLabel.EvidenceMissing {
    background-color: #FFFBEB;
    color: #B45309;
    border: 1px solid #FCD34D;
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 600;
}
QLabel.EvidenceFileName {
    color: #374151;
    font-size: 12px;
    background: transparent;
    border: none;
    padding: 0;
    font-weight: 600;
}
QLabel.EvidenceDotMissing {
    color: #D97706;
    font-size: 15px;
    background: transparent;
    border: none;
}
QLabel.EvidenceDotPresent {
    color: #10B981;
    font-size: 15px;
    background: transparent;
    border: none;
}
QLabel.InfoPanel {
    color: #4B5563;
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 8px;
    font-size: 12px;
    font-weight: 400;
}
QToolButton.Disclosure {
    color: #2563EB;
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0 4px;
    min-height: 28px;
    max-height: 28px;
    font-weight: 500;
}
QToolButton.Disclosure:hover {
    background-color: #EFF6FF;
    color: #1D4ED8;
}
QGroupBox {
    font-weight: bold;
    font-size: 13px;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 16px;
    background-color: #FFFFFF;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    color: #111827;
}

/* Default Button (looks like Secondary neutral) */
QPushButton {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #F9FAFB;
    color: #111827;
    border-color: #D1D5DB;
}
QPushButton:pressed {
    background-color: #F3F4F6;
}
QPushButton:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}
QPushButton::menu-indicator {
    image: none;
}

/* Variant-based buttons used by new code paths. Keep class selectors below for compatibility. */
QPushButton[variant="primary"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
}
QPushButton[variant="primary"]:hover {
    background-color: #1D4ED8;
    color: #FFFFFF;
    border: 1px solid #1D4ED8;
}
QPushButton[variant="primary"]:pressed {
    background-color: #1E40AF;
    color: #FFFFFF;
    border: 1px solid #1E40AF;
}
QPushButton[variant="primary"]:focus {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 2px solid #60A5FA;
}
QPushButton[variant="primary"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border: 1px solid #E5E7EB;}

QPushButton[variant="secondary"] {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #E5E7EB;
}
QPushButton[variant="secondary"]:hover {
    background-color: #F9FAFB;
    color: #111827;
    border-color: #D1D5DB;
}
QPushButton[variant="secondary"]:pressed {
    background-color: #F3F4F6;
    color: #111827;
    border-color: #D1D5DB;
}
QPushButton[variant="secondary"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

QPushButton[variant="accent"] {
    background-color: #F8FBFF;
    color: #2563EB;
    border: 1px solid #BFDBFE;
}
QPushButton[variant="accent"]:hover {
    background-color: #E8F1FF;
    color: #1D4ED8;
    border: 1px solid #60A5FA;
}
QPushButton[variant="accent"]:pressed {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border: 1px solid #3B82F6;
}
QPushButton[variant="accent"]:focus {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 2px solid #60A5FA;
}
QPushButton[variant="accent"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border: 1px solid #E5E7EB;}

QPushButton[variant="danger"] {
    background-color: #FEF2F2;
    color: #B91C1C;
    border: 1px solid #FCA5A5;
}
QPushButton[variant="secondary"][tone="warning"] {
    color: #B54708;
    border: 1px solid #FED7AA;
}
QPushButton[variant="secondary"][tone="danger"] {
    color: #B91C1C;
    border: 1px solid #FCA5A5;
    /* Match the 32px rendered peer height (30px content + border). */
    min-height: 30px;
    max-height: 30px;
}
QPushButton[variant="secondary"][tone="danger"]:hover {
    background-color: #FEF3F2;
    color: #B91C1C;
}
QPushButton[variant="secondary"][tone="warning"]:hover {
    background-color: #FFFAEB;
    color: #B54708;
}
QPushButton[variant="danger"]:hover {
    background-color: #FEE2E2;
    color: #991B1B;
    border: 1px solid #F87171;
}
QPushButton[variant="danger"]:pressed {
    background-color: #FECACA;
    color: #7F1D1D;
    border: 1px solid #EF4444;
}
QPushButton[variant="danger"]:focus {
    background-color: #FFF1F2;
    color: #991B1B;
    border: 2px solid #FB7185;
}
QPushButton[variant="danger"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border: 1px solid #E5E7EB;}

QPushButton[variant="toolbar"] {
    min-height: 34px;
    min-width: 72px;
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #D1D5DB;
    padding: 6px 14px;
}
QPushButton[variant="toolbar"]:hover {
    background-color: #F8FAFC;
    color: #1D4ED8;
    border-color: #93C5FD;
}
QPushButton[variant="toolbar"]:focus {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 2px solid #60A5FA;
    font-weight: 600;
}
QPushButton[variant="toolbar"]:pressed {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border: 2px solid #2563EB;
}
QPushButton[variant="toolbar"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}
QPushButton[variant="toolbar"][emphasis="primary"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
    font-weight: 600;
}
QPushButton[variant="toolbar"][emphasis="primary"]:hover {
    background-color: #1D4ED8;
    color: #FFFFFF;
    border-color: #1D4ED8;
}
QPushButton[variant="toolbar"][emphasis="primary"]:focus {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 2px solid #93C5FD;
}
QPushButton[variant="toolbar"][emphasis="primary"]:pressed {
    background-color: #1E40AF;
    color: #FFFFFF;
    border: 2px solid #1E3A8A;
}
QPushButton[variant="toolbar"][busy="true"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1.5px solid #1D4ED8;
    font-weight: 600;
}
QPushButton[variant="toolbar"][busy="true"]:disabled {
    background-color: #2563EB;
    color: #FFFFFF;
    border-color: #1D4ED8;
}

/* Primary Button (solid blue) */
QPushButton.PrimaryBtn {
    background-color: #2563EB;
    color: #FFFFFF;
    border: none;
}
QPushButton.PrimaryBtn:hover {
    background-color: #1D4ED8;
}
QPushButton.PrimaryBtn:pressed {
    background-color: #1E40AF;
}
QPushButton.PrimaryBtn:disabled {
    background-color: #E4E7EC;
    color: #667085;}

/* Outline Button (light blue bg, blue border) */
QPushButton.OutlineBtn {
    background-color: #EFF6FF;
    color: #2563EB;
    border: 1px solid #BFDBFE;
}
QPushButton.OutlineBtn:hover {
    background-color: #DBEAFE;
    border-color: #2563EB;
}
QPushButton.OutlineBtn:pressed {
    background-color: #BFDBFE;
}
QPushButton.OutlineBtn:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

/* Secondary Button (explicitly white bg, gray border) */
QPushButton.SecondaryBtn {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #E5E7EB;
}
QPushButton.SecondaryBtn:hover {
    background-color: #F9FAFB;
    color: #111827;
    border-color: #D1D5DB;
}
QPushButton.SecondaryBtn:pressed {
    background-color: #F3F4F6;
}

/* Work-entry buttons are peers, not competing primary actions. */
QPushButton.ToolbarActionBtn {
    min-height: 20px;
    min-width: 86px;
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #D1D5DB;
    padding: 6px 14px;
}
QPushButton.ToolbarActionBtn:hover {
    background-color: #F8FAFC;
    color: #1D4ED8;
    border-color: #93C5FD;
}
QPushButton.ToolbarActionBtn:focus {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 2px solid #60A5FA;
    font-weight: 600;
}
QPushButton.ToolbarActionBtn:pressed {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border: 2px solid #2563EB;
}
QPushButton.ToolbarActionBtn:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}
/* Busy = active action running: stays visually blue to indicate progress */
QPushButton.ToolbarActionBtn[busy="true"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1.5px solid #1D4ED8;
    font-weight: 600;
}
QPushButton.ToolbarActionBtn[busy="true"]:disabled {
    background-color: #2563EB;
    color: #FFFFFF;
    border-color: #1D4ED8;
}

QPushButton.SelectionCard {
    background-color: #FFFFFF;
    color: #111827;
    border: 1px solid #D1D5DB;
    border-radius: 8px;
    text-align: left;
}
QPushButton.SelectionCard:hover {
    background-color: #F8FAFC;
    border-color: #93C5FD;
}
QPushButton.SelectionCard:checked {
    background-color: #E8F1FF;
    color: #1D4ED8;
    border: 2px solid #2563EB;
}
QLabel.SelectionCardTitle {
    color: #1F2937;
    background: transparent;
    font-size: 12px;
    font-weight: 700;
}
QLabel.SelectionCardTitle[selected="true"] {
    color: #1D4ED8;
}
QLabel.SelectionCardDescription {
    color: #6B7280;
    background: transparent;
    font-size: 11px;
    font-weight: 400;
}
QFrame#CompactStatCard, QFrame.CompactStatCard {
    background-color: #FFFFFF;
    color: #111827;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
    text-align: left;
    padding: 0px;
}
QFrame#CompactStatCard:hover, QFrame.CompactStatCard:hover {
    background-color: #F8FAFC;
    border-color: #BFDBFE;
}
QFrame#CompactStatCard[selected="true"], QFrame.CompactStatCard[selected="true"] {
    border: 2px solid #2563EB;
    background-color: #EFF6FF;
}
QFrame#CompactStatCard[state="success"], QFrame.CompactStatCard[state="success"] { color: #065F46; }
QFrame#CompactStatCard[state="warning"], QFrame.CompactStatCard[state="warning"] { color: #92400E; }
QFrame#CompactStatCard[state="danger"], QFrame.CompactStatCard[state="danger"] { color: #B91C1C; }
QFrame#CompactStatCard[state="muted"], QFrame.CompactStatCard[state="muted"] { color: #374151; }
QLabel.CompactStatCardTitle {
    background: transparent;
    color: inherit;
    font-size: 12px;
    font-weight: 600;
}
QLabel.CompactStatCardValue {
    background: transparent;
    color: inherit;
    font-size: 17px;
    font-weight: 700;
}
QToolButton#ShortcutDisclosure, QToolButton.ShortcutDisclosure {
    color: #4B5563;
    background: transparent;
    border: none;
    padding: 4px 2px;
    font-weight: 600;
}
QToolButton#ShortcutDisclosure:hover, QToolButton.ShortcutDisclosure:hover { color: #111827; }
QToolButton#ShortcutDisclosure[expanded="true"], QToolButton.ShortcutDisclosure[expanded="true"] { color: #111827; }
QWidget#ShortcutDisclosureContent, QWidget.ShortcutDisclosureContent { background: transparent; }
QLabel.ShortcutBadge {
    color: #374151;
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 500;
}

QPushButton.TextBtn {
    background-color: transparent;
    color: #2563EB;
    border: none;
    padding: 0 6px;
    min-height: 28px;
    max-height: 28px;
}
QPushButton.TextBtn:hover {
    background-color: #EFF6FF;
    color: #1D4ED8;
}
QPushButton[class="SettingsNavButton"] {
    background-color: transparent;
    color: #334155;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 10px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
}
QPushButton[class="SettingsNavButton"]:hover {
    background-color: #F8FAFC;
    color: #0F172A;
    border-color: #E2E8F0;
}
QPushButton[class="SettingsNavButton"]:checked {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border-color: #BFDBFE;
}
QPushButton[class="SettingsNavButton"]:checked:hover {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border-color: #93C5FD;
}

QLabel.DialogTitle {
    color: #111827;
    font-size: 17px;
    font-weight: 700;
}
QLabel.DialogInfo {
    color: #4B5563;
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 8px 10px;
    font-weight: 400;
}
QLabel.WizardSteps {
    color: #6B7280;
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 8px 10px;
    font-weight: 500;
}
QLabel.QrPanel {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 8px;
    padding: 8px;
}
QFrame.PrivacyPanel {
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
}
QScrollArea.SettingsScroll,
QScrollArea.SettingsScroll > QWidget > QWidget,
QWidget.DialogCanvas {
    background-color: #FFFFFF;
}

/* Success Button (solid green) */
QPushButton.SuccessBtn {
    background-color: #16803C;
    color: #FFFFFF;
    border: none;
}
QPushButton.SuccessBtn:hover {
    background-color: #047857;
}
QPushButton.SuccessBtn:pressed {
    background-color: #065F46;
}

/* Danger Button (solid red) */
QPushButton.DangerBtn {
    background-color: #B42318;
    color: #FFFFFF;
    border: none;
}
QPushButton.DangerBtn:hover {
    background-color: #B91C1C;
}
QPushButton.DangerBtn:pressed {
    background-color: #991B1B;
}

/* Ignored Button (solid gray) */
QPushButton.IgnoredBtn {
    background-color: #6B7280;
    color: #FFFFFF;
    border: none;
}
QPushButton.IgnoredBtn:hover {
    background-color: #4B5563;
}
QPushButton.IgnoredBtn:pressed {
    background-color: #374151;
}

/* Warning Outline Button (white bg, orange border/color) */
QPushButton.WarningOutlineBtn {
    background-color: #FFFFFF;
    color: #D97706;
    border: 1px solid #FCD34D;
}
QPushButton.WarningOutlineBtn:hover {
    background-color: #FEF3C7;
    border-color: #D97706;
}
QPushButton.WarningOutlineBtn:pressed {
    background-color: #FDE68A;
}
QPushButton.DangerOutlineBtn {
    background-color: #FFFFFF;
    color: #B91C1C;
    border: 1px solid #FCA5A5;
}
QPushButton.DangerOutlineBtn:hover {
    background-color: #FEF2F2;
    border-color: #EF4444;
}
QPushButton.TextDangerBtn {
    background-color: transparent;
    color: #B91C1C;
    border: none;
    padding: 6px 8px;
}
QPushButton.TextDangerBtn:hover {
    background-color: #FEF2F2;
    color: #991B1B;
}

/* Calmer Segmented Style Filter Tab Buttons */
QPushButton.FilterBtn {
    background-color: #FFFFFF;
    color: #4B5563;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    font-weight: 500;
    padding: 6px 12px;
}
QPushButton.FilterBtn:hover {
    background-color: #F9FAFB;
    color: #111827;
    border-color: #D1D5DB;
}
QPushButton.FilterBtn:checked {
    background-color: #EFF6FF;
    color: #2563EB;
    border: 1px solid #93C5FD;
    font-weight: bold;
}

/* Summary Card Styling */
QGroupBox.SummaryCard {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    margin-top: 0px;
    padding-top: 8px;
}

/* QTabWidget Styling */
QTabWidget::pane {
    border: 1px solid #E5E7EB;
    background-color: #FFFFFF;
    border-radius: 0 6px 6px 6px;
    top: -1px;
}
QTabBar::tab {
    background-color: #F3F4F6;
    color: #6B7280;
    border: 1px solid #E5E7EB;
    border-bottom-color: #E5E7EB;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    min-width: 72px;
    padding: 7px 14px;
    font-weight: 500;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #111827;
    border-bottom-color: #FFFFFF;
    font-weight: 600;
}
QTabBar::tab:hover {
    background-color: #F9FAFB;
    color: #111827;
}

/* Settings Center Components */
QFrame.SettingsListRow {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
}
QFrame.SettingsListRow:hover {
    border-color: #3B82F6;
    background-color: #F9FAFB;
}
QLabel.SettingsListRowName {
    font-weight: bold;
    font-size: 13px;
    color: #111827;
}
QLabel.SettingsListRowDesc {
    color: #6B7280;
    font-size: 11px;
}
QLabel.SettingsListRowMeta {
    color: #374151;
    font-size: 12px;
    padding: 2px 6px;
}
QLabel.SettingsListHeader {
    font-weight: bold;
    font-size: 13px;
    color: #374151;
}
QLabel.SettingsSectionTitle {
    font-size: 17px;
    font-weight: bold;
    color: #1E3A8A;
}
QLabel.EmptyStateText {
    color: #6B7280;
    font-size: 13px;
    padding: 20px;
}
QPushButton.SettingsDangerBtn {
    background-color: #FEE2E2;
    color: #B42318;
    border: 1px solid #FCA5A5;
    border-radius: 6px;
}
QPushButton.SettingsDangerBtn:hover {
    background-color: #FEF2F2;
    color: #B91C1C;
    border-color: #EF4444;
}
QPushButton.SettingsDangerBtn:pressed {
    background-color: #FDE8E8;
    color: #991B1B;
}

/* StatusBadge Variants */
QLabel.StatusBadge[variant="active"] {
    background-color: #DBEAFE;
    color: #1D4ED8;
    border: 1px solid #93C5FD;
}
QLabel.StatusBadge[variant="success"] {
    background-color: #DCFCE7;
    color: #166534;
    border: 1px solid #86EFAC;
}
QLabel.StatusBadge[variant="warning"] {
    background-color: #FEF3C7;
    color: #92400E;
    border: 1px solid #FCD34D;
}
QLabel.StatusBadge[variant="info"] {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 1px solid #BFDBFE;
}
QLabel.StatusBadge[variant="muted"] {
    background-color: __MUTED_BADGE_SURFACE__;
    color: #4B5563;
    border: 1px solid #E5E7EB;
}
QLabel.StatusBadge[variant="danger"] {
    background-color: #FEE2E2;
    color: #B42318;
    border: 1px solid #FCA5A5;
}
QLabel.StatusBadge[variant="placeholder"] {
    background-color: transparent;
    color: #9CA3AF;
    border: 1px dashed #D1D5DB;
}

/* Button Variants */
QPushButton[variant="primary"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
    border-radius: 6px;
    font-weight: 500;
}
QPushButton[variant="primary"]:hover {
    background-color: #1D4ED8;
    border-color: #1D4ED8;
}
QPushButton[variant="primary"]:pressed {
    background-color: #1E40AF;
    border-color: #1E40AF;
}
QPushButton[variant="primary"]:disabled {
    background-color: #E4E7EC;
    border-color: #E5E7EB;
    color: #667085;}

QPushButton[variant="secondary"] {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #D1D5DB;
    border-radius: 6px;
    font-weight: 500;
}
QPushButton[variant="secondary"]:hover {
    background-color: #F9FAFB;
    color: #111827;
    border-color: #C4C6CA;
}
QPushButton[variant="secondary"]:pressed {
    background-color: #F3F4F6;
    border-color: #B2B4B7;
}
QPushButton[variant="secondary"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

QPushButton[variant="accent"] {
    background-color: #F8FBFF;
    color: #1D4ED8;
    border: 1px solid #BFDBFE;
    border-radius: 6px;
    font-weight: 600;
}
QPushButton[variant="accent"]:hover {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border-color: #93C5FD;
}
QPushButton[variant="accent"]:pressed {
    background-color: #DBEAFE;
    color: #1E40AF;
    border-color: #60A5FA;
}
QPushButton[variant="accent"]:focus {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border-color: #2563EB;
}
QPushButton[variant="accent"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

QPushButton[variant="danger"] {
    background-color: #FEE2E2;
    color: #B42318;
    border: 1px solid #FCA5A5;
    border-radius: 6px;
    font-weight: 500;
}
QPushButton[variant="danger"]:hover {
    background-color: #FEF2F2;
    color: #B91C1C;
    border-color: #EF4444;
}
QPushButton[variant="danger"]:pressed {
    background-color: #FDE8E8;
    color: #991B1B;
    border-color: #F87171;
}
QPushButton[variant="danger"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

QPushButton[variant="ghost"] {
    background-color: transparent;
    color: #4B5563;
    border: none;
    border-radius: 6px;
}
QPushButton[variant="ghost"]:hover {
    background-color: #F3F4F6;
    color: #111827;
}
QPushButton[variant="ghost"]:pressed {
    background-color: #E5E7EB;
}
QPushButton[variant="ghost"]:disabled {
    color: #667085;}

QPushButton[variant="toolbar"] {
    background-color: #FFFFFF;
    color: #374151;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}
QPushButton[variant="toolbar"]:hover {
    background-color: #F9FAFB;
    border-color: #D1D5DB;
    color: #111827;
}
QPushButton[variant="toolbar"]:pressed {
    background-color: #F3F4F6;
}
QPushButton[variant="toolbar"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}
QPushButton[variant="toolbar"][emphasis="primary"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #2563EB;
    font-weight: 600;
}
QPushButton[variant="toolbar"][emphasis="primary"]:hover {
    background-color: #1D4ED8;
    color: #FFFFFF;
    border-color: #1D4ED8;
}
QPushButton[variant="toolbar"][emphasis="primary"]:pressed {
    background-color: #1E40AF;
    color: #FFFFFF;
    border-color: #1E3A8A;
}
QPushButton[variant="toolbar"][emphasis="primary"]:disabled {
    background-color: #E4E7EC;
    color: #667085;
    border-color: #E5E7EB;}

QPushButton[variant="chip"] {
    background-color: #EFF6FF;
    color: #1D4ED8;
    border: 1px solid #BFDBFE;
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton[variant="chip"]:hover {
    background-color: #DBEAFE;
}
QPushButton[variant="chip"]:pressed {
    background-color: #BFDBFE;
}

/* Row states and Action clusters */
QFrame.SettingsListRow[active="true"] {
    border-color: #3B82F6;
    background-color: #EFF6FF;
}
QFrame.SettingsListRow[disabled="true"] {
    background-color: #F9FAFB;
    border-color: #E5E7EB;
}
QFrame.SettingsListRow[disabled="true"] QLabel {
    color: #9CA3AF;
}
QFrame.ActionCluster {
    border: none;
    background: transparent;
}

/* Inline warnings and hints */
QLabel.InlineWarning {
    min-height: 44px;
    max-height: 56px;
    padding: 8px 12px;
    margin-top: 8px;
    margin-bottom: 8px;
    border-radius: 8px;
    background-color: #FFF7ED;
    border: 1px solid #FED7AA;
    color: #C2410C;
    font-size: 12px;
    font-weight: 500;
}
QLabel#CompactBuyerWarning {
    min-height: __BUYER_WARNING_MIN_HEIGHT__px;
    padding: __BUYER_WARNING_PADDING_Y__px __BUYER_WARNING_PADDING_X__px;
    margin-top: __BUYER_WARNING_MARGIN_Y__px;
    margin-bottom: __BUYER_WARNING_MARGIN_Y__px;
    border-radius: 6px;
    font-size: 12px;
}
QLabel.InlineHint {
    color: #D97706;
    font-size: 11px;
}
QLabel.StatusHint {
    font-size: 11px;
    color: #374151;
}
QLabel.StatusHint[variant="success"] {
    color: #10B981;
    font-weight: bold;
}
QLabel.StatusHint[variant="danger"] {
    color: #EF4444;
    font-weight: bold;
}
QLabel.StatusHint[variant="warning"] {
    color: #D97706;
}
QLabel.StatusHint[variant="muted"] {
    color: #6B7280;
}
QLabel.EmptyTitle {
    color: #111827;
    font-size: 15px;
    font-weight: 600;
}
QLabel.EmptyDesc {
    color: #6B7280;
    font-size: 12px;
}
QLabel.PreviewEmptyState {
    color: #64748B;
    font-size: 13px;
    font-weight: 500;
    background-color: #F8FAFC;
    border: 1px dashed #E2E8F0;
    border-radius: 10px;
    padding: 18px 20px;
}
QStackedWidget#PreviewSurface {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QLabel.Separator {
    color: #D1D5DB;
}
QLabel.ClaimTotal {
    color: #64748B;
    font-size: 12px;
}
QLabel.ExportSummary {
    color: #9CA3AF;
}
QLabel.NoteSummary {
    color: #475569;
    font-size: 12px;
}
QLabel.ClosingDesc {
    color: #4B5563;
}
QPushButton[variant="toolbar"][busy="true"] {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1.5px solid #1D4ED8;
    font-weight: 600;
}
QPushButton[variant="toolbar"][busy="true"]:disabled {
    background-color: #2563EB;
    color: #FFFFFF;
    border-color: #1D4ED8;
}

/* CompactStatCard — workbench filter bar status cards */
QFrame#CompactStatCard {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
    min-width: 132px;
    min-height: 48px;
    max-height: 48px;
    padding: 0px 4px;
}
QFrame#CompactStatCard:hover {
    border-color: #BFDBFE;
    background-color: #F8FAFC;
}
QFrame#CompactStatCard[selected="true"] {
    background-color: #EFF6FF;
    border: 2px solid #2563EB;
}
QFrame#CompactStatCard[state="warning"] {
    border-color: #FCD34D;
}
QFrame#CompactStatCard[state="warning"][selected="true"] {
    background-color: #FFFBEB;
    border-color: #D97706;
}
QFrame#CompactStatCard[state="success"] {
    border-color: #A7F3D0;
}
QFrame#CompactStatCard[state="success"][selected="true"] {
    background-color: #F0FDF4;
    border-color: #16803C;
}
QFrame#CompactStatCard[state="danger"] {
    border-color: #FCA5A5;
}
QFrame#CompactStatCard[state="danger"][selected="true"] {
    background-color: #FEF2F2;
    border-color: #B42318;
}
QFrame#CompactStatCard[state="muted"] {
    border-color: #E5EAF2;
}
QFrame#CompactStatCard[state="info"] {
    border-color: #BFDBFE;
}
QLabel.CompactStatCardTitle {
    color: #667085;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    letter-spacing: 0.2px;
}
QLabel.CompactStatCardIcon {
    color: #94A3B8;
    font-size: 12px;
    font-weight: 600;
    background: transparent;
    margin-right: 2px;
}
QLabel.CompactStatCardValue {
    color: #172033;
    font-size: 17px;
    font-weight: 600;
    background: transparent;
}
QFrame#CompactStatCard[state="warning"] QLabel.CompactStatCardIcon {
    color: #D97706;
}
QFrame#CompactStatCard[state="success"] QLabel.CompactStatCardIcon {
    color: #16803C;
}
QFrame#CompactStatCard[state="danger"] QLabel.CompactStatCardIcon {
    color: #B42318;
}
QFrame#CompactStatCard[state="info"] QLabel.CompactStatCardIcon {
    color: #2563EB;
}
QFrame#CompactStatCard[selected="true"] QLabel.CompactStatCardTitle {
    color: #1D4ED8;
}
QFrame#CompactStatCard[selected="true"] QLabel.CompactStatCardValue {
    color: #1D4ED8;
}

/* ShortcutDisclosure — collapsible keyboard shortcut help */
QFrame#ShortcutDisclosure {
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    padding: 4px 6px;
}
QFrame#ShortcutDisclosure[expanded="true"] {
    background-color: #F1F5F9;
    border-color: #CBD5E1;
}
QToolButton#WorkbenchShortcutEntry {
    background-color: transparent;
    color: #334155;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 8px;
    font-weight: 600;
}
QToolButton#WorkbenchShortcutEntry:hover {
    background-color: #F8FAFC;
    border-color: #E5E7EB;
}
QLabel.ShortcutKey {
    color: #1D4ED8;
    font-weight: 600;
}
QLabel.ShortcutAction {
    color: #475569;
}
QScrollArea#PreviewThumbnailRail {
    background-color: #F8FAFC;
    border: 0;
    border-right: 1px solid #E5E7EB;
}
QPushButton#PreviewThumbnail {
    min-height: 52px;
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    color: #475569;
    padding: 3px;
    font-size: 11px;
}
QPushButton#PreviewThumbnail[selected="true"] {
    border: 2px solid #2563EB;
    color: #1D4ED8;
}
QPushButton#PreviewAddAttachment {
    min-height: 40px;
    border: 1px dashed #CBD5E1;
    background-color: #FFFFFF;
    color: #475569;
    font-size: 11px;
}
QFrame#DetailFixedHeader {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QTabWidget#DetailTabs::pane {
    border: 0;
}
QTabBar::tab {
    background-color: transparent;
    color: #64748B;
    padding: 10px 8px 8px 8px;
    margin-right: 4px;
    border-bottom: 2px solid transparent;
    font-weight: 600;
    min-width: 0;
}
QTabBar::tab:selected {
    color: #2563EB;
    border-bottom-color: #2563EB;
}
QTabBar::tab:hover:!selected {
    color: #334155;
    border-bottom-color: #CBD5E1;
}
QFrame#DetailFieldStack {
    background: transparent;
}
QFrame.DetailValueRow {
    background: transparent;
    border: none;
}
QLineEdit.DetailFieldInput,
QComboBox.DetailFieldInput {
    background-color: #F8FAFC;
    border: 1px solid #E2E8F0;
    border-radius: 8px;
    padding: 7px 10px;
    color: #0F172A;
    font-size: 13px;
}
QLineEdit.DetailFieldInput:focus,
QComboBox.DetailFieldInput:focus {
    background-color: #FFFFFF;
    border: 1.5px solid #93C5FD;
}
QLineEdit.DetailValueField {
    background-color: transparent;
    border: none;
    padding: 0;
    color: #111827;
    font-size: 13px;
}
QFrame#DetailOriginalRowCard QLabel.FieldLabel,
QFrame#DetailEvidenceRowCard QLabel.FieldLabel {
    color: #64748B;
    font-size: 12px;
    font-weight: 500;
}
QFrame#DetailOriginalRowCard,
QFrame#DetailEvidenceRowCard {
    background-color: #F8FAFC;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
}

/* ─── StatCard (CompactStatCard) – Status Filter Chip Cards ─── */
QFrame#CompactStatCard {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
    min-height: 44px;
    max-height: 48px;
}
QFrame#CompactStatCard:hover {
    border-color: #D0D5DD;
    background-color: #F8FAFC;
}
QFrame#CompactStatCard[selected="true"] {
    background-color: #EFF6FF;
    border: 1.5px solid #2563EB;
}
QFrame#CompactStatCard[selected="true"] QLabel.CompactStatCardTitle,
QFrame#CompactStatCard[selected="true"] QLabel.CompactStatCardValue {
    color: #1D4ED8;
    font-weight: 700;
}
QLabel.CompactStatCardIcon {
    font-size: 13px;
}
QLabel.CompactStatCardTitle {
    font-size: 12px;
    font-weight: 500;
    color: #374151;
}
QLabel.CompactStatCardValue {
    font-size: 13px;
    font-weight: 700;
    color: #111827;
}
QFrame#CompactStatCard[state="warning"] QLabel.CompactStatCardIcon { color: #F59E0B; }
QFrame#CompactStatCard[state="success"] QLabel.CompactStatCardIcon { color: #16A34A; }
QFrame#CompactStatCard[state="danger"]  QLabel.CompactStatCardIcon { color: #EF4444; }
QFrame#CompactStatCard[state="info"]    QLabel.CompactStatCardIcon { color: #2563EB; }
QFrame#CompactStatCard[state="muted"]   QLabel.CompactStatCardIcon { color: #9CA3AF; }

/* ─── PreviewToolbar ─── */
QWidget#PreviewToolbar {
    background-color: #FFFFFF;
    border-bottom: 1px solid #E5EAF2;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    min-height: 40px;
    max-height: 40px;
}
QPushButton.PreviewToolBtn {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 6px;
    color: #374151;
    font-size: 12px;
    font-weight: 500;
    padding: 0 10px;
    min-height: 32px;
    max-height: 32px;
}
QPushButton.PreviewToolBtn:hover {
    background-color: #F8FAFC;
    border-color: #D0D5DD;
}

/* ─── FormField label ─── */
QLabel.FormFieldLabel {
    color: #667085;
    font-size: 12px;
    font-weight: 500;
}

/* ─── AttachmentRow ─── */
QFrame.AttachmentRow {
    border-bottom: 1px solid #F1F5F9;
    background: transparent;
    min-height: 34px;
    max-height: 34px;
}

/* ─── ShortcutDisclosure popup ─── */
QFrame#ShortcutDisclosure {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 8px;
    padding: 8px 12px;
}
QLabel.ShortcutKey {
    color: #374151;
    font-size: 12px;
    font-weight: 600;
    font-family: "Consolas", "Courier New", monospace;
}
QLabel.ShortcutAction {
    color: #6B7280;
    font-size: 12px;
}

/* ─── StatusFilterCardGroup bar ─── */
QFrame#StatusFilterCardGroup {
    background-color: #FFFFFF;
    border: 1px solid #E5EAF2;
    border-radius: 10px;
}

/* ─── Flat workspace regions (P1-3): separators, not nested cards ─── */
QFrame#InvoiceTableCard {
    background-color: #FFFFFF;
    border: none;
    border-right: 1px solid #E4E7EC;
    border-radius: 0;
}
QFrame#PreviewPanel {
    background-color: #FFFFFF;
    border: none;
    border-top: 1px solid #E4E7EC;
    border-radius: 0;
}
QSplitter#WorkbenchMainSplitter::handle {
    background: #E4E7EC;
}

/* ─── Table bottom stats bar ─── */
QLabel#InvoiceTableStatsLabel {
    color: #667085;
    font-size: 12px;
}
""" + MENU_STYLE + """
"""

# The legacy QSS uses literal colors/metrics for its static rules. These tables
# are the single render step that binds them to the Design v1 token values.
_LITERAL_TOKEN_SUBSTITUTIONS: tuple[tuple[str, str], ...] = (
    ("#374151", "text_secondary"),
    ("#4B5563", "text_secondary"),
    ("#334155", "text_secondary"),
    ("#475569", "text_secondary"),
    ("#64748B", "text_muted"),
    ("#6B7280", "text_muted"),
    ("#F6F8FB", "app_background"),
    ("#FFFFFF", "surface_primary"),
    ("#F8FAFC", "surface_secondary"),
    ("#172033", "text_primary"),
    ("#475467", "text_secondary"),
    ("#667085", "text_muted"),
    ("#E4E7EC", "border_subtle"),
    ("#2563EB", "accent"),
)
_LITERAL_METRIC_SUBSTITUTIONS: tuple[tuple[str, str], ...] = (
    ("border-radius: 12px", f"border-radius: {RADIUS_LG}px"),
    ("border-radius: 10px", f"border-radius: {RADIUS_LG}px"),
    ("min-height: 34px", f"min-height: {CONTROL_HEIGHT_MD}px"),
    ("max-height: 34px", f"max-height: {CONTROL_HEIGHT_MD}px"),
)


def _focus_ring_stylesheet() -> str:
    """Keyboard focus must stay visible on every interactive surface."""
    width = DESIGN_V1_METRICS["focus_border_width"]
    ring = DESIGN_V1_COLORS["focus_ring"]
    radius = DESIGN_V1_METRICS["radius_small"]
    return f"""
/* Keyboard focus ring (WCAG 2.4.7). Kept last so it wins over hover rules. */
QPushButton:focus, QToolButton:focus, QCheckBox:focus, QRadioButton:focus {{
    border: {width}px solid {ring};
    border-radius: {radius}px;
}}
QPushButton[variant="primary"]:focus,
QPushButton[variant="secondary"]:focus,
QPushButton[variant="toolbar"]:focus,
QPushButton[variant="ghost"]:focus,
QPushButton[variant="danger"]:focus,
QPushButton[variant="link"]:focus,
QPushButton.PrimaryBtn:focus,
QPushButton.SecondaryBtn:focus,
QPushButton.ToolbarActionBtn:focus,
QPushButton.FilterBtn:focus,
QPushButton.FilterBtn:checked:focus {{
    border: {width}px solid {ring};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus,
QTextEdit:focus, QPlainTextEdit:focus {{
    border: {width}px solid {ring};
}}
QListView::item:focus, QTableView::item:focus, QListWidget::item:focus {{
    border: {width}px solid {ring};
}}
"""


def _scrollbar_stylesheet() -> str:
    """One thin, low-contrast scrollbar for every scrollable surface."""
    return """
/* Unified scrollbars (P2-2): thin track, quiet handle, no native arrows. */
QScrollBar:vertical, QScrollBar:horizontal {
    background: transparent;
    width: 8px;
    height: 8px;
    margin: 0;
}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: #D0D5DD;
    border-radius: 999px;
    min-height: 24px;
    min-width: 24px;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #98A2B3;
}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {
    width: 0;
    height: 0;
    background: transparent;
}
"""


def build_app_stylesheet() -> str:
    """Build core QSS from the shared token values."""
    stylesheet = _BASE_STYLESHEET
    for literal, token in _LITERAL_TOKEN_SUBSTITUTIONS:
        stylesheet = stylesheet.replace(literal, COLOR_TOKENS[token])
    for literal, replacement in _LITERAL_METRIC_SUBSTITUTIONS:
        stylesheet = stylesheet.replace(literal, replacement)
    for placeholder, key in (
        ("__BUYER_WARNING_MIN_HEIGHT__", "min_height"),
        ("__BUYER_WARNING_MAX_HEIGHT__", "max_height"),
        ("__BUYER_WARNING_PADDING_Y__", "padding_y"),
        ("__BUYER_WARNING_PADDING_X__", "padding_x"),
        ("__BUYER_WARNING_MARGIN_Y__", "margin_y"),
    ):
        stylesheet = stylesheet.replace(
            placeholder,
            str(DESIGN_V1_BUYER_WARNING[key]),
        )
    stylesheet = stylesheet.replace(
        "__MUTED_BADGE_SURFACE__", DESIGN_V1_COLORS["muted_surface"]
    )
    return stylesheet + _focus_ring_stylesheet() + _scrollbar_stylesheet()


APP_STYLESHEET = build_app_stylesheet()

try:
    from .ui import build_qss
    APP_STYLESHEET += "\n" + build_qss()
except ImportError:
    pass


# ── Global baseline stylesheet assembly (merged from design_baseline_styles) ──
# Compatibility export retained for existing imports. The mapping itself is the
# authoritative Design v1 dictionary, not a second independently maintained set.
BASELINE_COLORS = DESIGN_V1_COLORS

BASELINE_QSS = f"""
QWidget {{
    font-family: "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: {DESIGN_V1_TYPE['body']}px;
}}
QMainWindow {{ background-color: {BASELINE_COLORS['page']}; }}
QDialog {{ background-color: {BASELINE_COLORS['surface']}; }}
QDialog QLabel {{ font-size: 12px; font-weight: 400; }}
QDialog QPushButton {{ min-height: 30px; padding: 0 12px; font-size: 12px; font-weight: 400; }}
QDialog QLineEdit, QDialog QComboBox, QDialog QSpinBox, QDialog QDateEdit {{
    background: {BASELINE_COLORS['surface']};
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: 6px; min-height: 28px; padding: 1px 9px;
    font-size: 12px; font-weight: 400;
}}
QDialog QLineEdit:focus, QDialog QComboBox:focus, QDialog QDateEdit:focus {{
    border: 1px solid {BASELINE_COLORS['accent']};
}}
QDialog QSpinBox {{ padding-right: 30px; }}
QDialog QSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right;
    width: 24px; border-left: 1px solid {BASELINE_COLORS['border']};
    border-bottom: 1px solid {BASELINE_COLORS['border']};
    border-top-right-radius: 5px; background: {BASELINE_COLORS['surface_secondary']};
}}
QDialog QSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 24px; border-left: 1px solid {BASELINE_COLORS['border']};
    border-bottom-right-radius: 5px; background: {BASELINE_COLORS['surface_secondary']};
}}
QDialog QSpinBox::up-button:hover, QDialog QSpinBox::down-button:hover {{
    background: {BASELINE_COLORS['navigation_selected']};
}}
QDialog[inputDialog="true"] {{ background: {BASELINE_COLORS['surface']}; }}
QWidget#DialogFormBody {{ background: {BASELINE_COLORS['surface']}; }}
QDialog[inputDialog="true"] QScrollArea {{ background: {BASELINE_COLORS['surface']}; border: none; }}
QLabel[class="DialogTitle"] {{
    font-size: 17px;
    font-weight: 600;
    color: {BASELINE_COLORS['text']};
}}
QLabel[class="DialogHint"] {{ color: {BASELINE_COLORS['muted']}; }}
QLabel[class="DialogError"] {{ color: {BASELINE_COLORS['danger']}; }}
QLabel[class="EmailSuffix"] {{
    background: {BASELINE_COLORS['surface_secondary']};
    color: {BASELINE_COLORS['text_secondary']};
    padding: 4px 8px;
    border-radius: 6px;
}}
QDialog[inputDialog="true"] QLineEdit,
QDialog[inputDialog="true"] QComboBox,
QDialog[inputDialog="true"] QSpinBox {{
    background: {BASELINE_COLORS['surface']};
    border: 1px solid {BASELINE_COLORS['navigation_border']};
    border-radius: 6px;
    min-height: 28px;
    padding: 1px 9px;
    font-size: 12px;
    font-weight: 400;
}}
QDialog[inputDialog="true"] QLineEdit:focus,
QDialog[inputDialog="true"] QComboBox:focus,
QDialog[inputDialog="true"] QSpinBox:focus {{ border: 1px solid {BASELINE_COLORS['accent']}; }}
QDialog[inputDialog="true"] QSpinBox {{ padding-right: 30px; }}
QFrame#WorkbenchNav {{
    background: {BASELINE_COLORS['navigation']};
    border-right: 1px solid {BASELINE_COLORS['navigation_border']};
}}
QPushButton.WorkbenchNavButton {{
    font-size: {DESIGN_V1_TYPE['section_title']}px;
    font-weight: 600;
}}
QPushButton.WorkbenchNavButton:checked {{
    background: {BASELINE_COLORS['navigation_selected']};
    border: 1px solid {BASELINE_COLORS['accent_border']};
    color: {BASELINE_COLORS['accent_hover']};
    font-weight: 700;
}}
QFrame#WorkbenchTopToolbar {{
    background: {BASELINE_COLORS['surface']};
    border: 1px solid {BASELINE_COLORS['navigation_border']};
    border-radius: {DESIGN_V1_METRICS['radius_medium']}px;
}}
QLabel[class="PageTitle"] {{
    color: {BASELINE_COLORS['text']};
    font-size: {DESIGN_V1_TYPE['page_title']}px;
    font-weight: 600;
}}
QLabel[class="PageHint"] {{
    color: {BASELINE_COLORS['muted']};
    font-size: {DESIGN_V1_TYPE['body']}px;
    font-weight: 400;
}}
QLabel[class="SectionTitle"] {{
    color: {BASELINE_COLORS['text']};
    font-size: {DESIGN_V1_TYPE['section_title']}px;
    font-weight: 600;
}}
QFrame#SectionCard,
QFrame#SummaryStrip,
QFrame#CommandBar,
QFrame#ReadOnlyDetailPanel,
QFrame#SecondaryNavStack {{
    background: {BASELINE_COLORS['surface']};
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: {DESIGN_V1_METRICS['radius_medium']}px;
}}
QFrame#EmptyStateCard,
QFrame#LoadingCard,
QFrame#InlineErrorCard {{
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: {DESIGN_V1_METRICS['radius_medium']}px;
}}
QFrame#SelectableSourceCard {{
    background: {BASELINE_COLORS['surface']};
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: {DESIGN_V1_METRICS['radius_medium']}px;
}}
QFrame#SelectableSourceCard[selected="true"] {{
    background: {BASELINE_COLORS['selected']};
    border: 1px solid {BASELINE_COLORS['accent']};
}}
QPushButton[variant="primary"],
QPushButton[emphasis="primary"] {{
    background: {BASELINE_COLORS['accent']};
    color: #FFFFFF;
    border: 1px solid {BASELINE_COLORS['accent']};
    border-radius: {DESIGN_V1_METRICS['radius_small']}px;
    min-height: {DESIGN_V1_METRICS['control_height']}px;
    padding: 0 14px;
    font-size: {DESIGN_V1_TYPE['body']}px;
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover,
QPushButton[emphasis="primary"]:hover {{
    background: {BASELINE_COLORS['accent_hover']};
    border-color: {BASELINE_COLORS['accent_hover']};
}}
QPushButton[variant="secondary"],
QPushButton[emphasis="secondary"] {{
    background: {BASELINE_COLORS['surface']};
    color: {BASELINE_COLORS['text']};
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: {DESIGN_V1_METRICS['radius_small']}px;
    min-height: {DESIGN_V1_METRICS['control_height']}px;
    padding: 0 12px;
    font-size: {DESIGN_V1_TYPE['body']}px;
    font-weight: 500;
}}
QLabel[class="StatusBadge"] {{
    border-radius: 999px;
    padding: 2px 8px;
    font-size: {DESIGN_V1_TYPE['badge']}px;
    font-weight: 600;
}}
QListWidget#SecondaryNavList::item:selected {{
    background: {BASELINE_COLORS['selected']};
    color: {BASELINE_COLORS['accent']};
}}
QTableWidget {{
    border: 1px solid {BASELINE_COLORS['border']};
    border-radius: {DESIGN_V1_METRICS['radius_medium']}px;
    selection-background-color: {BASELINE_COLORS['selected']};
    selection-color: {BASELINE_COLORS['accent']};
}}
QFrame[class="ChecklistRow"] QLabel[class="ChecklistValue"][state="success"] {{
    color: {BASELINE_COLORS['success']};
}}
QFrame[class="ChecklistRow"] QLabel[class="ChecklistValue"][state="warning"] {{
    color: {BASELINE_COLORS['warning']};
}}
QFrame[class="ChecklistRow"] QLabel[class="ChecklistValue"][state="danger"] {{
    color: {BASELINE_COLORS['danger']};
}}
QFrame[class="ChecklistRow"] QLabel[class="ChecklistValue"][state="muted"] {{
    color: {BASELINE_COLORS['muted']};
}}
"""


def build_canonical_application_stylesheet() -> str:
    """Build the full application QSS from the Design v1 token authority."""
    apply_legacy_color_tokens(COLOR_TOKENS)
    core_qss = build_app_stylesheet() + "\n" + BASELINE_QSS
    try:
        from .ui import build_qss

        core_qss += "\n" + build_qss()
    except ImportError:
        pass

    # Keep late imports of APP_STYLESHEET aligned with the same authority.
    global APP_STYLESHEET
    APP_STYLESHEET = core_qss
    return core_qss


def apply_global_design_baseline(page: QWidget) -> None:
    """Install the canonical product stylesheet once on the main window."""
    if page is None:
        return
    window = page.window()
    if window.property("designBaselineV1Applied"):
        return

    window.setStyleSheet(build_canonical_application_stylesheet())
    window.setProperty("designBaselineTokenVersion", DESIGN_TOKEN_VERSION)
    window.setProperty("designBaselineV1Applied", True)
