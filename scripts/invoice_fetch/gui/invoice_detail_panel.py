# -*- coding: utf-8 -*-



"""Invoice detail panel — right-side single-invoice review panel for Invoice Hub."""







from dataclasses import dataclass
from decimal import Decimal, InvalidOperation



from pathlib import Path
from ..amount_utils import parse_amount
from ..date_input import canonical_iso_date



from typing import Callable







from PySide6.QtWidgets import (



    QWidget, QVBoxLayout, QHBoxLayout, QFrame, QLabel, QPushButton,



    QLineEdit, QTextEdit, QComboBox, QFormLayout, QGridLayout, QCheckBox,



    QGroupBox, QScrollArea, QStackedWidget, QSizePolicy, QToolButton,



    QTabWidget, QMenu, QLayout, QDialog, QMessageBox,



)



from PySide6.QtCore import Qt, QEvent, QSize, Signal



from PySide6.QtGui import QFont



from .icon_provider import IconProvider
from .ui_components import ElidedValueLabel, StatusLine, make_button, make_badge, build_action_cluster


def _stack_contains(stack: QStackedWidget, widget) -> bool:
    """Return True only when *widget* is an actual page owned by *stack*."""
    return widget is not None and stack.indexOf(widget) >= 0


def _is_tab_internal_stack(stack: QStackedWidget) -> bool:
    """Return True for the private page stack owned by a QTabWidget."""
    return isinstance(stack.parentWidget(), QTabWidget)


def _reveal_widget(widget, boundary=None) -> None:
    """Reveal *widget* without changing the user's selected detail tab.

    Only select pages that are actually owned by an application-level
    QStackedWidget. The private stack inside QTabWidget must be left alone;
    QTabWidget is the sole owner of synchronising its tab bar and page index.
    """
    if widget is None:
        return
    child = widget
    child.show()
    parent = child.parentWidget()
    while parent is not None:
        if isinstance(parent, QStackedWidget):
            if not _is_tab_internal_stack(parent) and _stack_contains(parent, child):
                parent.setCurrentWidget(child)
        parent.show()
        if parent is boundary:
            break
        child = parent
        parent = parent.parentWidget()











class DoubleClickLineEdit(QLineEdit):



    """Read-only file field that exposes a clear double-click action."""







    doubleClicked = Signal()







    def mouseDoubleClickEvent(self, event):



        if event.button() == Qt.LeftButton:



            self.doubleClicked.emit()



            event.accept()



            return



        super().mouseDoubleClickEvent(event)











class DoubleClickLabel(QLabel):



    """Compact filename or missing-state label with a double-click action."""







    doubleClicked = Signal()







    def mouseDoubleClickEvent(self, event):



        if event.button() == Qt.LeftButton:



            self.doubleClicked.emit()



            event.accept()



            return



        super().mouseDoubleClickEvent(event)











def create_labeled_action_row(



    label_text: str,



    content_widget: QWidget,



    action_widgets: list[QWidget] | None,



    *,



    label_width: int = 64,



    spacing: int = 10,



    label_alignment=Qt.AlignRight | Qt.AlignVCenter,



) -> tuple[QHBoxLayout, QLabel, QFrame | None]:



    """Build a compact row with a fixed-width label, flexible content, and an optional fixed action cluster."""



    row_layout = QHBoxLayout()



    row_layout.setContentsMargins(0, 0, 0, 0)



    row_layout.setSpacing(spacing)







    label_widget = QLabel(label_text)



    label_widget.setProperty("class", "FieldLabel")



    label_widget.setFixedWidth(label_width)



    label_widget.setAlignment(label_alignment)



    row_layout.addWidget(label_widget)







    content_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



    row_layout.addWidget(content_widget, 1)







    action_cluster = None



    if action_widgets:



        action_cluster = build_action_cluster(action_widgets)



        row_layout.addWidget(action_cluster, 0)







    return row_layout, label_widget, action_cluster


def wrap_layout_in_card(row_layout: QHBoxLayout, object_name: str) -> QFrame:
    """Wrap an existing compact row layout in a lightweight card container."""
    card = QFrame()
    card.setObjectName(object_name)
    card.setProperty("class", "DetailRowCard")
    card_layout = QVBoxLayout(card)
    card_layout.setContentsMargins(10, 8, 10, 8)
    card_layout.setSpacing(0)
    card_layout.addLayout(row_layout)
    return card











@dataclass



class InvoiceDetailCallbacks:



    """Callbacks for InvoiceDetailPanel actions — wired by the owning window."""







    on_approve_next: Callable[[], None] = lambda: None



    on_ignore: Callable[[], None] = lambda: None



    on_mark_error: Callable[[], None] = lambda: None



    on_reset_review: Callable[[], None] = lambda: None



    on_delete_or_restore: Callable[[], None] = lambda: None







    on_open_file: Callable[[], None] = lambda: None



    on_add_attachment: Callable[[], None] = lambda: None



    on_add_evidence: Callable[[], None] = lambda: None
    on_manage_evidence: Callable[[], None] = lambda: None



    on_retry_download: Callable[[], None] = lambda: None



    on_open_evidence: Callable[[], None] = lambda: None







    on_copy_number: Callable[[], None] = lambda: None



    on_locate_file: Callable[[], None] = lambda: None



    on_open_dir: Callable[[], None] = lambda: None







    on_create_claim: Callable[[], None] = lambda: None



    on_delete_claim: Callable[[], None] = lambda: None



    on_link_to_claim: Callable[[], None] = lambda: None



    on_refresh_claims: Callable[[], None] = lambda: None



    on_export_claim: Callable[[], None] = lambda: None







    on_save_fields: Callable[[], bool | None] = lambda: None
    on_manage_seller_categories: Callable[[], None] = lambda: None
    on_save_note: Callable[[], None] = lambda: None
    on_discard_note: Callable[[], None] = lambda: None



    on_form_dirty: Callable[[], None] = lambda: None



    on_supporting_doc_changed: Callable[[int], None] = lambda idx: None



    on_claim_combo_changed: Callable[[], None] = lambda: None











class InvoiceDetailPanel(QWidget):



    """Right-side single-invoice detail panel.







    Contains: summary card, review actions, core info, files,



    claim group, notes, more-source info, bottom status line, and save button.



    """







    NEW_CLAIM_VALUE = "__new_claim__"







    def __init__(self, callbacks: InvoiceDetailCallbacks = None, parent=None):



        super().__init__(parent)



        self._cb = callbacks or InvoiceDetailCallbacks()



        self._suspend_dirty_tracking = False

        self._invoice_snapshot = None
        self.remember_seller_category = True
        self.category_memory_allowed = True



        self.current_invoice = None



        self.supporting_doc_items: list[dict] = []



        self.blockSignals(True)  # prevent callback cascade during widget creation



        self._setup_ui()

        # Read-only business text must remain selectable; preserve link flags.
        for label in self.findChildren(QLabel):
            label.setTextInteractionFlags(
                label.textInteractionFlags() | Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard
            )
            label.setFocusPolicy(Qt.ClickFocus)

        self.blockSignals(False)



        self._connect_dirty_tracking()







    # ── public helpers ────────────────────────────────────────────







    def populate_category_options(self, options: list[str], current: str = None):



        """Fill the editable category dropdown with merged options."""



        self.combo_category.blockSignals(True)



        self.combo_category.clear()



        self.combo_category.addItems(options)



        if current:



            self.combo_category.setCurrentText(current)



        self.combo_category.blockSignals(False)







    def suspend_dirty_tracking(self):



        self._suspend_dirty_tracking = True







    def resume_dirty_tracking(self):



        self._suspend_dirty_tracking = False







    def _set_core_field_values(
        self, *, number="", date="", amount="", category="", buyer="", seller="", mark_dirty=False
    ):
        """Update compatibility inputs and read-only labels in one place."""
        values = {name: str(value or "").strip() for name, value in {
            "number": number, "date": date, "amount": amount,
            "category": category, "buyer": buyer, "seller": seller,
        }.items()}
        self.suspend_dirty_tracking()
        try:
            self.txt_number.setText(values["number"])
            self.txt_date.setText(values["date"])
            self.txt_amount.setText(values["amount"])
            self.combo_category.setCurrentText(values["category"])
            self.txt_buyer.setText(values["buyer"])
            self.txt_seller.setText(values["seller"])
        finally:
            self.resume_dirty_tracking()
        for name, value in values.items():
            getattr(self, f"lbl_core_{name}").setText(value or "—")
        for name in ("number", "buyer", "seller"):
            getattr(self, f"lbl_core_{name}").setToolTip(values[name])
        if mark_dirty:
            self.set_dirty_state(True)

    # ── internal helpers ──────────────────────────────────────────







    def _refresh_widget_style(self, widget):



        style = widget.style()



        style.unpolish(widget)



        style.polish(widget)



        widget.update()







    def _update_status_badge(self, status):



        status_styles = {



            "to_review": ("待审核", "review"),



            "approved": ("已通过", "approved"),



            "ignored": ("已忽略", "ignored"),



            "error": ("异常", "error"),



        }



        text, variant = status_styles.get(status, ("未知", "placeholder"))



        self.lbl_sum_status.setText(text)



        self.lbl_sum_status.setProperty("variant", variant)



        self._refresh_widget_style(self.lbl_sum_status)







    def _set_summary_placeholder(self):



        self.lbl_sum_status.setText("未选择发票")



        self.lbl_sum_status.setProperty("variant", "placeholder")



        self._refresh_widget_style(self.lbl_sum_status)







    def _toggle_more_source_info(self, expanded: bool):



        self.more_source_widget.setVisible(expanded)



        self.btn_more_source.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)







    def _apply_note_state(self, expanded: bool):
        """Apply the collapsed/expanded visual state for the note area.

        Rules:
        - expanded=True:  show note_content_row + txt_note, hide lbl_note_summary
        - expanded=False, has text:  hide note_content_row, show lbl_note_summary with summary
        - expanded=False, no text:   hide note_content_row, hide lbl_note_summary entirely
        """
        if not hasattr(self, "txt_note") or not hasattr(self, "btn_toggle_note"):
            return

        if expanded:
            self.txt_note.setVisible(True)
            if hasattr(self, "note_content_row"):
                self.note_content_row.setVisible(True)
            self.lbl_note_summary.setVisible(False)
            self.btn_toggle_note.setArrowType(Qt.DownArrow)
        else:
            note_text = self.txt_note.toPlainText().strip()
            self.txt_note.setVisible(False)
            if hasattr(self, "note_content_row"):
                self.note_content_row.setVisible(False)
            if note_text:
                summary = note_text[:60] + ("…" if len(note_text) > 60 else "")
                self.lbl_note_summary.setText(summary)
                self.lbl_note_summary.setToolTip(note_text)
                self.lbl_note_summary.setVisible(True)
            else:
                self.lbl_note_summary.setText("")
                self.lbl_note_summary.setVisible(False)
            self.btn_toggle_note.setArrowType(Qt.RightArrow)
        self.btn_toggle_note.setAccessibleName(
            "收起备注" if expanded else "展开备注"
        )

    def _toggle_note_visibility(self):
        if not hasattr(self, "txt_note") or not hasattr(self, "btn_toggle_note"):
            return

        # The editor lives inside note_content_row.  Checking the child alone is
        # incorrect when only the parent row is hidden: QWidget.isHidden() tracks
        # the widget's own explicit state, not the effective ancestor visibility.
        note_row = getattr(self, "note_content_row", None)
        expanding = note_row.isHidden() if note_row is not None else self.txt_note.isHidden()
        self._apply_note_state(expanded=expanding)







    def _connect_dirty_tracking(self):



        for widget in (self.txt_number, self.txt_date, self.txt_seller,



                       self.txt_buyer, self.txt_amount):



            widget.textEdited.connect(self._cb.on_form_dirty)



        self.combo_category.currentTextChanged.connect(self._cb.on_form_dirty)



        self.txt_note.textChanged.connect(self._cb.on_form_dirty)







    def _set_new_claim_input_visible(self, visible: bool, *, focus: bool = True):



        """Show the inline creator selected from the claim dropdown."""



        self.new_claim_widget.setVisible(visible)



        self.btn_new_claim_toggle.setVisible(False)



        if visible and focus:



            self.txt_new_claim.setFocus()







    def _toggle_new_claim_input(self):



        """Close the inline creator and return to the first available group."""



        visible = self.new_claim_widget.isHidden()



        self._set_new_claim_input_visible(visible)



        if visible or self.combo_claims.currentData() != self.NEW_CLAIM_VALUE:



            return



        for index in range(self.combo_claims.count()):



            if self.combo_claims.itemData(index) != self.NEW_CLAIM_VALUE:



                self.combo_claims.setCurrentIndex(index)



                return



        self.combo_claims.setCurrentIndex(-1)







    # ── public detail API ────────────────────────────────────────







    def clear_detail(self):



        """Reset all detail fields to empty/placeholder state."""



        self._cancel_inline_edit()
        self.txt_id.clear()



        self._set_core_field_values()



        self.txt_invoice_date.clear()



        self.txt_date_source.clear()






        self.txt_subject.clear()



        self.txt_path.clear()



        self.txt_path.setToolTip("")



        self.btn_open_file.setEnabled(False)



        self.btn_add_attachment.setEnabled(False)



        self.btn_retry_download.setEnabled(False)



        self.btn_retry_download.setVisible(False)
        self.set_attachment_state()
        self.set_claim_summary("")
        if hasattr(self, "btn_claim_assignment"):
            self.btn_claim_assignment.setText("选择")



        self.txt_full_path.clear()



        self.txt_full_path.setToolTip("")



        self.txt_url.clear()



        self.txt_item_name.clear()
        self.supporting_doc_items = []
        self.combo_supporting_docs.blockSignals(True)
        self.combo_supporting_docs.clear()
        self.combo_supporting_docs.addItem("暂无证明材料")
        self.combo_supporting_docs.setToolTip("酒店水单、行程记录、支付截图等证明材料会显示在这里。")
        self.combo_supporting_docs.blockSignals(False)
        self.update_evidence_row([], required=False)
        self.lbl_sum_amount.setText("¥—")



        self.lbl_sum_date.setText("—")



        self.lbl_sum_number.setText("发票号码: —")



        self.lbl_sum_seller.setText("—")



        self.lbl_sum_category.setText("—")



        self.lbl_date_warning.clear()



        self.lbl_date_warning.setVisible(False)



        self.lbl_buyer_warning.clear()



        self.lbl_buyer_warning.setVisible(False)



        self._set_summary_placeholder()
        self._update_fixed_header_height_cap()



        self.txt_buyer.setPlaceholderText("")



        # Notes — reset to: no text, collapsed, no content row, no summary
        self.txt_note.setPlainText("")
        self._apply_note_state(expanded=False)



        # Closing card



        self.lbl_closing_desc.setText("")



        self.lbl_closing_desc.setVisible(False)



        # Dirty hint



        self.lbl_dirty_hint.setText("")



        # Disable action buttons



        self.btn_app.setEnabled(False)



        self.btn_ign.setEnabled(False)



        self.btn_err.setEnabled(False)



        self.btn_rev.setEnabled(False)



        self.btn_inline_more.setEnabled(False)



        self.btn_add_to_claim.setEnabled(False)



        self.btn_save_draft.setEnabled(False)



        # Also disable form text fields



        self.txt_number.setEnabled(False)



        self.txt_date.setEnabled(False)



        self.txt_seller.setEnabled(False)



        self.txt_buyer.setEnabled(False)



        self.txt_amount.setEnabled(False)



        self.combo_category.setEnabled(False)



        self.combo_supporting_docs.setEnabled(False)



        self.txt_note.setEnabled(False)









    def set_no_selection_state(self):



        """Disable form fields — no invoice selected."""



        self.txt_number.setEnabled(False)



        self.txt_date.setEnabled(False)



        self.txt_seller.setEnabled(False)



        self.txt_buyer.setEnabled(False)



        self.txt_amount.setEnabled(False)



        self.combo_category.setEnabled(False)



        self.combo_supporting_docs.setEnabled(False)



        self.txt_note.setEnabled(False)



        self.lbl_batch_hint.setText("请选择一个发票记录")







    def set_single_selection_state(self):



        """Enable form fields — single invoice selected."""

        detail_tabs = getattr(self, "detail_tabs", None)
        selected_tab = detail_tabs.currentIndex() if detail_tabs is not None else -1



        self.txt_number.setEnabled(True)



        self.txt_date.setEnabled(True)



        self.txt_seller.setEnabled(True)



        self.txt_buyer.setEnabled(True)



        self.txt_amount.setEnabled(True)



        self.combo_category.setEnabled(True)



        self.txt_note.setEnabled(True)



        self.btn_app.setEnabled(True)



        self.btn_ign.setEnabled(True)



        self.btn_err.setEnabled(True)



        self.btn_rev.setEnabled(True)



        self.btn_inline_more.setEnabled(True)



        self.btn_add_to_claim.setEnabled(True)



        self.lbl_batch_hint.setText("已选择 1 张发票")

        # Keep the populated detail surface visible without changing the user's
        # selected detail tab (tab ownership stays with QTabWidget).
        right_stack = getattr(self, "right_stack", None)
        detail_page = getattr(self, "detail_page", None)
        if isinstance(right_stack, QStackedWidget) and _stack_contains(right_stack, detail_page):
            right_stack.setCurrentWidget(detail_page)

        status_line = getattr(self, "original_status_line", None)
        retry = getattr(self, "btn_retry_download", None)
        add_attachment = getattr(self, "btn_add_attachment", None)
        open_file = getattr(self, "btn_open_file", None)
        detail_files = getattr(self, "detail_files_section", None)
        if detail_files is not None:
            detail_files.show()
        if status_line is not None:
            status_line.show()
            active_action = None
            if retry is not None and retry.isEnabled():
                active_action = retry
            elif open_file is not None and open_file.isEnabled():
                active_action = open_file
            elif add_attachment is not None and add_attachment.isEnabled():
                active_action = add_attachment
            if active_action is not None:
                status_line.replace_action(active_action)
                _reveal_widget(active_action, boundary=self)

        if detail_tabs is not None and 0 <= selected_tab < detail_tabs.count():
            detail_tabs.setCurrentIndex(selected_tab)







    def _update_fixed_header_height_cap(self):
        compact_header = not self.lbl_date_warning.isVisible() and not self.lbl_buyer_warning.isVisible()
        self.fixed_header_container.setMaximumHeight(280 if compact_header else 310)

    def set_multi_selection_state(self, count: int):



        """Enable review buttons for multi-selection; disable form fields."""



        self.btn_app.setEnabled(True)



        self.btn_ign.setEnabled(True)



        self.btn_err.setEnabled(True)



        self.btn_rev.setEnabled(True)



        self.btn_inline_more.setEnabled(True)



        self.txt_number.setEnabled(False)



        self.txt_date.setEnabled(False)



        self.txt_seller.setEnabled(False)



        self.txt_buyer.setEnabled(False)



        self.txt_amount.setEnabled(False)



        self.combo_category.setEnabled(False)



        self.txt_note.setEnabled(False)



        self.lbl_batch_hint.setText(f"已选择 {count} 张发票，可批量处理")







    def set_summary(self, *, amount: str = "", status: str = "",



                    date: str = "", category: str = "", seller: str = "",



                    number: str = "", buyer_warning: str = "", date_warning: str = "",
                    currency: str | None = "CNY"):



        """Populate the summary card."""



        self.lbl_sum_amount.setText(self._format_amount_display(amount, currency))



        self.lbl_sum_date.setText(date if date else "—")



        self.lbl_sum_number.setText(f"发票号码: {number}" if number else "发票号码: —")



        self.lbl_sum_seller.setText(seller if seller else "—")



        self.lbl_sum_category.setText(category if category else "未分类")



        self._update_status_badge(status)



        if date_warning:



            self.lbl_date_warning.setText(date_warning)



            self.lbl_date_warning.setVisible(True)



        else:



            self.lbl_date_warning.setVisible(False)







        from .buyer_warning_controller import BuyerWarningController

        BuyerWarningController.for_window(self.window()).refresh(
            full_text=buyer_warning,
        )







    def set_form_fields(self, *, inv_id: str = "", number: str = "",



                        date: str = "", invoice_date: str = "",



                        date_source: str = "", seller: str = "", buyer: str = "",



                        amount: str = "", category: str = "",



                        subject: str = "", item_name: str = "",



                        full_path: str = "", url: str = "", category_memory_allowed: bool = True):



        """Populate the basic-info form fields."""



        if self.txt_id.text() != inv_id:
            self._cancel_inline_edit()
        self.txt_id.setText(inv_id)
        self.category_memory_allowed = category_memory_allowed



        self._set_core_field_values(
            number=number, date=date, amount=amount, category=category,
            buyer=buyer, seller=seller,
        )



        self.txt_invoice_date.setText(invoice_date)



        self.txt_date_source.setText(date_source)






        self.txt_subject.setText(subject)



        self.txt_item_name.setText(item_name)



        self.txt_full_path.setText(full_path)



        self.txt_full_path.setToolTip(full_path)



        self.txt_url.setText(url)







    def set_attachment_state(self, *, has_file: bool = False, has_url: bool = False,



                             file_name: str = "", file_path: str = "",



                             can_download: bool = False):



        """Update attachment-related widgets."""



        if not has_file and can_download:



            self.txt_path.setText("未下载原件（可重试下载或手动补原件）")



            self.txt_path.setToolTip("请点击右侧按钮重新尝试自动下载，或者人工补全发票原件文件。")



        else:



            self.txt_path.setText(file_name if file_name else "")



            self.txt_path.setToolTip(file_path)



        self.btn_open_file.setEnabled(has_file)



        self.btn_open_file.setVisible(has_file)



        self.btn_locate_file.setVisible(has_file)



        self.btn_add_attachment.setText("替换" if has_file else "补充")



        self.btn_add_attachment.setVisible(True)



        self.btn_retry_download.setEnabled(not has_file and has_url)



        self.btn_retry_download.setVisible(not has_file and has_url)



        self.btn_add_attachment.setEnabled(True)



        action = "替换" if has_file else "补充"



        self.txt_path.setStatusTip(f"双击{action}原件")
        if hasattr(self, "original_status_line"):
            if has_file:
                status, state = "正常", "success"
            elif can_download and has_url:
                status, state = "需重下", "warning"
            elif has_url:
                status, state = "下载失败", "danger"
            else:
                status, state = "缺失", "warning"
            self.original_status_line.set_status(status, state)
            action_button = self.btn_open_file if has_file else (
                self.btn_retry_download if can_download and has_url else self.btn_add_attachment
            )
            self.original_status_line.replace_action(action_button)







    def set_note(self, text: str):
        """Set the personal note content and apply collapsed display state.

        Default behaviour (regardless of whether text is empty):
        - Empty text:     collapsed, no summary row, no editor row.
        - Non-empty text: collapsed, lbl_note_summary shows a one-line preview.

        The user expands the 备注 disclosure to open the editor.
        """
        self.txt_note.setPlainText(text)
        # Always start collapsed so the note area never takes up unnecessary space.
        # _apply_note_state reads txt_note content to decide whether to show the summary.
        self._apply_note_state(expanded=False)







    def set_closing_status(self, missing_fields: bool = False, is_error: bool = False):



        """Set bottom status bar — only shown for warnings."""

        # Keep the short error status on one line; allow long guidance to grow
        # at narrow widths instead of clipping its completion instructions.
        self.lbl_closing_desc.setWordWrap(bool(missing_fields))
        policy = QSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred if missing_fields else QSizePolicy.Fixed
        )
        policy.setHeightForWidth(bool(missing_fields))
        self.lbl_closing_desc.setSizePolicy(policy)

        if missing_fields:



            self.lbl_closing_desc.setText("注意 关键字段缺失，请在上方表单中补全")



            self.lbl_closing_desc.setVisible(True)



        elif is_error:



            self.lbl_closing_desc.setText(" 异常发票 ｜ 需核对")



            self.lbl_closing_desc.setVisible(True)



        else:



            self.lbl_closing_desc.setText("")



            self.lbl_closing_desc.setVisible(False)







    def set_dirty_state(self, dirty: bool):



        """Update save button and dirty hint."""



        was_dirty = self.btn_save_draft.isEnabled()



        if dirty:



            if hasattr(self, "_saved_timer") and self._saved_timer.isActive():



                self._saved_timer.stop()



            self.btn_save_draft.setProperty("variant", "primary")



            self.btn_save_draft.setEnabled(True)



            self.lbl_dirty_hint.setText("已修改")



            self.lbl_dirty_hint.setProperty("class", "StatusHint")



            self.lbl_dirty_hint.setProperty("variant", "warning")



        else:



            self.btn_save_draft.setProperty("variant", "secondary")



            self.btn_save_draft.setEnabled(False)



            if was_dirty:
                self.show_saved_state()



            else:



                if not (hasattr(self, "_saved_timer") and self._saved_timer.isActive()):



                    self.lbl_dirty_hint.setText("")



        self._refresh_widget_style(self.lbl_dirty_hint)



        self._refresh_widget_style(self.btn_save_draft)

    def show_saved_state(self):

        """Show a saved acknowledgement after a refresh rebuilds the form."""

        self.lbl_dirty_hint.setText("已保存")

        self.lbl_dirty_hint.setProperty("class", "StatusHint")

        self.lbl_dirty_hint.setProperty("variant", "success")

        from PySide6.QtCore import QTimer

        if not hasattr(self, "_saved_timer"):

            self._saved_timer = QTimer(self)

            self._saved_timer.setSingleShot(True)

            self._saved_timer.timeout.connect(self._clear_saved_text)

        self._saved_timer.start(5000)

        self._refresh_widget_style(self.lbl_dirty_hint)







    def _clear_saved_text(self):



        try:



            self.lbl_dirty_hint.setText("")



        except RuntimeError:



            pass







    def set_claim_summary(self, text: str = "", export_enabled: bool = False):



        """Update claim group summary text and export button state."""



        self.lbl_claim_total.setText(text)
        if hasattr(self, "lbl_claim_assignment"):
            self.lbl_claim_assignment.set_value(text or "未关联报销组")
        if hasattr(self, "btn_claim_assignment"):
            self.btn_claim_assignment.setText("更换" if text else "选择")



        self.btn_export.setEnabled(export_enabled)







    def _show_claim_assignment_menu(self):
        menu = QMenu(self)
        def choose(index):
            self.combo_claims.setCurrentIndex(index)
            self.combo_claims.activated.emit(index)
        for index in range(self.combo_claims.count()):
            label = self.combo_claims.itemText(index)
            group_id = self.combo_claims.itemData(index)
            if not label or not isinstance(group_id, int) or group_id <= 0:
                continue
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(index == self.combo_claims.currentIndex())
            action.triggered.connect(lambda checked=False, i=index: choose(i))
        current_id = self.combo_claims.currentData()
        if isinstance(current_id, int) and current_id > 0:
            menu.addAction("清除加入目标", lambda: self.combo_claims.setCurrentIndex(-1))
        menu.addSeparator()
        menu.addAction("新建报销组", self._toggle_new_claim_input)
        menu.exec(self.btn_claim_assignment.mapToGlobal(self.btn_claim_assignment.rect().bottomLeft()))

    def set_supporting_documents(self, items: list[dict]):
        """Populate the supporting-documents combo from extra_paths."""
        self.combo_supporting_docs.blockSignals(True)
        self.combo_supporting_docs.clear()
        self.supporting_doc_items = items
        if not items:
            self.combo_supporting_docs.addItem("暂无证明材料")
            self.combo_supporting_docs.setToolTip("酒店水单、行程记录、支付截图等证明材料会显示在这里。")
            self.btn_open_extra_files.setEnabled(False)
        else:
            for doc in items:
                label = doc.get("label") or Path(doc.get("path", "")).name
                self.combo_supporting_docs.addItem(label, doc)
            self.combo_supporting_docs.setToolTip("")
            self.btn_open_extra_files.setEnabled(True)
        self.combo_supporting_docs.blockSignals(False)
        self.update_evidence_row(items)

    def update_evidence_row(
        self,
        items: list[dict],
        *,
        required: bool = True,
        optional: bool = False,
    ):
        """Render evidence truthfully: present, unavailable, required, optional or not needed."""
        has_doc = bool(items)
        unavailable = False
        if has_doc:
            for item in items:
                # Real preview items carry a linked/pending status.  Keep the
                # standalone panel API backward-compatible for callers that
                # only provide a display label/path.
                if item.get("status") not in {"linked", "pending"}:
                    continue
                raw_path = item.get("path")
                try:
                    path = Path(raw_path)
                    if not path.is_file() or path.stat().st_size <= 0:
                        unavailable = True
                        break
                    with path.open("rb") as stream:
                        if not stream.read(1):
                            unavailable = True
                            break
                except (OSError, TypeError, ValueError):
                    unavailable = True
                    break

            doc = items[0]
            label = doc.get("label") or str(doc.get("path", "")).split("/")[-1].split("\\")[-1]
            max_chars = 40
            display_name = (label[:max_chars] + "…") if len(label) > max_chars else label
            if len(items) > 1:
                self.lbl_evidence_name.setText(f"{display_name} +{len(items)-1}")
                self.btn_add_evidence.setText("管理")
            else:
                self.lbl_evidence_name.setText(display_name)
                self.btn_add_evidence.setText("管理")
                self.btn_add_evidence.setToolTip("管理或替换证明材料")

            self.lbl_evidence_name.setToolTip(
                f"{doc.get('path', '') or label}\n双击管理/替换证明材料"
            )
            self.evidence_content_widget.setCurrentWidget(self.evidence_name_page)
            self.lbl_evidence_name.setVisible(True)
            self.lbl_evidence_missing.setVisible(False)
            self.btn_open_extra_files.setEnabled(not unavailable)
            self.btn_open_extra_files.setVisible(
                self.evidence_card is not None and not unavailable
            )
            self.btn_add_evidence.setEnabled(True)
            self.btn_add_evidence.setVisible(True)
        else:
            self.evidence_content_widget.setCurrentWidget(self.evidence_missing_page)
            self.lbl_evidence_name.setVisible(False)
            self.lbl_evidence_missing.setVisible(True)
            if required:
                self.lbl_evidence_missing.setText("必需但缺失")
                self.btn_add_evidence.setText("补充")
            elif optional:
                self.lbl_evidence_missing.setText("未添加（可选）")
                self.btn_add_evidence.setText("添加")
            else:
                self.lbl_evidence_missing.setText("不需要")
                self.btn_add_evidence.setText("添加")
                self.btn_add_evidence.setToolTip("按需添加证明材料，当前发票不要求证明")
            self.btn_open_extra_files.setEnabled(False)
            self.btn_open_extra_files.setVisible(False)
            self.btn_add_evidence.setEnabled(True)
            self.btn_add_evidence.setVisible(True)

        if hasattr(self, "evidence_status_line"):
            if unavailable:
                status, state = "已关联不可用", "warning"
            elif has_doc:
                status, state = f"正常 · {len(items)} 份", "success"
            elif required:
                status, state = "必需但缺失", "warning"
            elif optional:
                status, state = "未添加（可选）", "muted"
            else:
                status, state = "不需要", "muted"
            self.evidence_status_line.set_status(status, state)
            self.evidence_status_line.replace_action(self.btn_add_evidence)

    def get_selected_supporting_document(self) -> dict | None:



        """Return the currently selected supporting document, or None."""



        idx = self.combo_supporting_docs.currentIndex()



        if idx < 0 or idx >= len(self.supporting_doc_items):



            return None



        return self.supporting_doc_items[idx]







    def get_form_values(self) -> dict:



        """Return current form field values for saving."""



        return {



            "invoice_number": self.txt_number.text().strip(),



            "expense_date": self.txt_date.text().strip(),



            "total_amount": self.txt_amount.text().strip(),



            "category": self.combo_category.currentText().strip(),



            "seller_name": self.txt_seller.text().strip(),



            "buyer_name": self.txt_buyer.text().strip(),



        }







    def _format_amount_display(self, amount_text: str, currency: str | None = "CNY") -> str:
        from ..reimbursement import format_currency_amount

        return format_currency_amount(amount_text, currency)







    # ── UI construction ───────────────────────────────────────────







    def _finalize_fixed_header_and_tabs(self):
        """Move the review summary outside the scrolling detail tab content."""
        self.right_stack.removeWidget(self.right_content_widget)

        self.detail_page = QWidget()
        page_layout = QVBoxLayout(self.detail_page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(6)

        self.fixed_header_container = QFrame()
        self.fixed_header_container.setObjectName("DetailFixedHeader")
        self.fixed_header_container.setMaximumHeight(280)
        fixed_layout = QVBoxLayout(self.fixed_header_container)
        fixed_layout.setContentsMargins(0, 0, 0, 0)
        fixed_layout.setSpacing(0)
        fixed_layout.addWidget(self.summary_card)
        self.fixed_summary = self.summary_card
        self.fixed_risk_notice = self.summary_card
        self.fixed_review_actions = self.summary_card
        page_layout.addWidget(self.fixed_header_container, 0)

        self.detail_tabs = QTabWidget()
        self.detail_tabs.setObjectName("DetailTabs")
        self.detail_tabs.setDocumentMode(True)
        self.detail_tabs.tabBar().setExpanding(True)
        self.detail_tabs.addTab(self.right_content_widget, "基本信息")

        self.reimbursement_scroll = QScrollArea()
        self.reimbursement_scroll.setWidgetResizable(True)
        self.reimbursement_scroll.setFrameShape(QFrame.NoFrame)
        self.reimbursement_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        reimbursement_content = QWidget()
        reimbursement_content.setProperty('surfaceRole', 'content')
        self.reimbursement_scroll.viewport().setProperty('surfaceRole', 'content')
        reimbursement_layout = QVBoxLayout(reimbursement_content)
        reimbursement_layout.setContentsMargins(8, 8, 8, 8)
        self.claim_empty_hint = QLabel("暂无报销组。可先新建报销组，再将当前发票加入报销")
        self.claim_empty_hint.setWordWrap(True)
        self.claim_empty_hint.setProperty("class", "SectionHint")
        self.claim_empty_hint.setProperty("variant", "compact")
        reimbursement_layout.addWidget(self.claim_empty_hint)
        reimbursement_layout.addWidget(self.claim_setup_section)
        reimbursement_layout.addStretch(1)
        self.reimbursement_scroll.setWidget(reimbursement_content)
        self.detail_tabs.addTab(self.reimbursement_scroll, "报销信息")

        self.contract_scroll = QScrollArea()
        self.contract_scroll.setWidgetResizable(True)
        self.contract_scroll.setFrameShape(QFrame.NoFrame)
        self.contract_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        contract_content = QWidget()
        contract_layout = QVBoxLayout(contract_content)
        contract_layout.setContentsMargins(12, 12, 12, 12)
        contract_layout.setSpacing(10)
        self.contract_placeholder = QFrame()
        self.contract_placeholder.setProperty("class", "DetailSection")
        self.contract_placeholder.setProperty("variant", "flat")
        contract_placeholder_layout = QVBoxLayout(self.contract_placeholder)
        contract_placeholder_layout.setContentsMargins(12, 12, 12, 12)
        contract_placeholder_layout.setSpacing(6)
        contract_title = QLabel("关联合同")
        contract_title.setProperty("class", "SectionTitle")
        contract_hint = QLabel("当前版本暂未接入合同数据，后续将在这里显示匹配结果与关联操作")
        contract_hint.setWordWrap(True)
        contract_hint.setProperty("class", "SectionHint")
        contract_placeholder_layout.addWidget(contract_title)
        contract_placeholder_layout.addWidget(contract_hint)
        contract_layout.addWidget(self.contract_placeholder)
        contract_layout.addStretch(1)
        self.contract_scroll.setWidget(contract_content)

        self.operation_scroll = QScrollArea()
        self.operation_scroll.setWidgetResizable(True)
        self.operation_scroll.setFrameShape(QFrame.NoFrame)
        self.operation_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        operation_content = QWidget()
        operation_layout = QVBoxLayout(operation_content)
        operation_layout.setContentsMargins(0, 0, 0, 0)
        operation_layout.setSpacing(0)
        self.operation_placeholder = QWidget()
        self.operation_placeholder.setVisible(False)
        operation_layout.addWidget(self.operation_placeholder)
        operation_layout.addStretch(1)
        self.operation_scroll.setWidget(operation_content)
        page_layout.addWidget(self.detail_tabs, 1)

        self.right_stack.insertWidget(0, self.detail_page)
        self.right_stack.setCurrentWidget(self.detail_page)

    def _setup_ui(self):



        layout = QVBoxLayout(self)



        layout.setContentsMargins(0, 0, 0, 0)



        layout.setSpacing(0)







        # Stack: detail content vs empty state



        self.right_stack = QStackedWidget()



        layout.addWidget(self.right_stack, 1)







        # ── scrollable detail content ─────────────────────────────



        self.right_content_widget = QScrollArea()



        self.right_content_widget.setWidgetResizable(True)



        self.right_content_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)



        self.right_content_widget.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)



        self.right_content_widget.setFrameShape(QFrame.NoFrame)







        self.right_detail_content = QWidget()



        right_content_layout = QVBoxLayout(self.right_detail_content)



        right_content_layout.setContentsMargins(0, 0, 0, 0)



        right_content_layout.setSpacing(0)



        # Allow the content widget to expand beyond minimum size to fill QScrollArea viewport
        # right_content_layout.setSizeConstraint(QLayout.SetMinimumSize)



        self.right_layout = right_content_layout



        self.right_content_widget.setWidget(self.right_detail_content)







        self.detail_workbench = QFrame()



        self.detail_workbench.setProperty("class", "DetailWorkbench")



        self.detail_workbench.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)



        workbench_layout = QVBoxLayout(self.detail_workbench)



        workbench_layout.setContentsMargins(0, 0, 0, 0)



        workbench_layout.setSpacing(0)



        self.detail_workbench_layout = workbench_layout



        right_content_layout.addWidget(self.detail_workbench, 1)







        def add_workbench_divider():



            divider = QFrame()



            divider.setProperty("class", "DetailDivider")



            divider.setFrameShape(QFrame.HLine)



            divider.setFixedHeight(1)



            workbench_layout.addWidget(divider)



            return divider







        # ── empty state widget ────────────────────────────────────



        self.right_empty_widget = QWidget()



        right_empty_layout = QVBoxLayout(self.right_empty_widget)



        right_empty_layout.setContentsMargins(16, 16, 16, 16)



        right_empty_layout.setSpacing(12)



        right_empty_layout.addStretch(1)







        right_empty_card = QWidget()



        right_empty_card.setProperty("class", "SummaryCard")



        right_empty_card_layout = QVBoxLayout(right_empty_card)



        right_empty_card_layout.setContentsMargins(20, 18, 20, 18)



        right_empty_card_layout.setSpacing(8)







        self.lbl_right_empty_title = QLabel("当前没有发票记录")



        self.lbl_right_empty_title.setFont(QFont("Segoe UI", 14, QFont.Bold))



        self.lbl_right_empty_title.setProperty("class", "EmptyTitle")



        self.lbl_right_empty_title.setAlignment(Qt.AlignCenter)



        right_empty_card_layout.addWidget(self.lbl_right_empty_title)







        self.lbl_right_empty_desc = QLabel(



            "导入本地发票或扫描邮箱后，这里会显示发票摘要、详情和原件预览。"



        )



        self.lbl_right_empty_desc.setWordWrap(True)



        self.lbl_right_empty_desc.setAlignment(Qt.AlignCenter)



        self.lbl_right_empty_desc.setProperty("class", "EmptyDesc")



        right_empty_card_layout.addWidget(self.lbl_right_empty_desc)







        right_empty_layout.addWidget(right_empty_card)



        right_empty_layout.addStretch(2)



        self.right_stack.addWidget(self.right_content_widget)



        self.right_stack.addWidget(self.right_empty_widget)



        self.right_stack.setCurrentWidget(self.right_content_widget)







        # ═══════════════════════════════════════════════════════════



        # Zone 1 — Summary + Review Actions



        # ═══════════════════════════════════════════════════════════



        self.summary_card = QFrame()
        self.summary_card.setObjectName("DetailSummaryCard")



        self.summary_card.setProperty("class", "SummaryCard")



        self.summary_card.setProperty("variant", "embedded")



        self.summary_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        summary_layout = QVBoxLayout(self.summary_card)



        summary_layout.setContentsMargins(12, 12, 12, 10)



        summary_layout.setSpacing(6)







        # Row 1: amount + status badge



        amount_row = QHBoxLayout()



        amount_row.setContentsMargins(0, 0, 0, 0)



        amount_row.setSpacing(6)



        self.lbl_sum_amount = QLabel("¥—")



        self.lbl_sum_amount.setProperty("class", "DetailAmount")



        amount_row.addWidget(self.lbl_sum_amount)



        amount_row.addStretch(1)



        self.lbl_sum_status = QLabel("未选择发票")



        self.lbl_sum_status.setAlignment(Qt.AlignCenter)



        self.lbl_sum_status.setMaximumWidth(80)



        self.lbl_sum_status.setProperty("class", "StatusBadge")
        self.lbl_sum_status.setProperty("surface", "detail")
        # The amount row is taller than a compact status pill. A Preferred
        # vertical policy stretches only this badge to the row height, which
        # makes a read-only status look like a large outlined button. Keep the
        # badge at its intrinsic compact size, matching other status surfaces.
        self.lbl_sum_status.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)



        self._set_summary_placeholder()



        amount_row.addWidget(self.lbl_sum_status)



        summary_layout.addLayout(amount_row)







        # Row 2: category | date (two key fields, readable)



        meta_row = QHBoxLayout()



        meta_row.setContentsMargins(0, 0, 0, 0)



        meta_row.setSpacing(6)



        self.lbl_sum_category = QLabel("—")



        self.lbl_sum_category.setProperty("class", "DetailMeta")



        meta_row.addWidget(self.lbl_sum_category)



        sep1 = QLabel("|")



        sep1.setProperty("class", "Separator")



        meta_row.addWidget(sep1)



        self.lbl_sum_date = QLabel("—")



        self.lbl_sum_date.setProperty("class", "DetailMeta")



        meta_row.addWidget(self.lbl_sum_date)



        meta_row.addStretch(1)



        summary_layout.addLayout(meta_row)







        # Row 3: seller (prominent)



        seller_row = QHBoxLayout()



        seller_row.setContentsMargins(0, 0, 0, 0)



        seller_row.setSpacing(8)



        self.lbl_sum_seller = QLabel("—")



        self.lbl_sum_seller.setProperty("class", "DetailSeller")
        self.lbl_sum_seller.setWordWrap(True)



        seller_row.addWidget(self.lbl_sum_seller, 1)



        summary_layout.addLayout(seller_row)







        # Row 4: invoice number



        num_row = QHBoxLayout()



        num_row.setContentsMargins(0, 0, 0, 0)



        num_row.setSpacing(8)



        self.lbl_sum_number = QLabel("发票号码: —")



        self.lbl_sum_number.setProperty("class", "DetailCaption")
        self.lbl_sum_number.setWordWrap(True)



        num_row.addWidget(self.lbl_sum_number)



        num_row.addStretch(1)



        summary_layout.addLayout(num_row)







        # Date warning (hidden by default)



        self.lbl_date_warning = QLabel("")



        self.lbl_date_warning.setWordWrap(True)



        self.lbl_date_warning.setProperty("class", "InlineWarning")
        self.lbl_date_warning.setProperty("surface", "detail")



        self.lbl_date_warning.setVisible(False)



        summary_layout.addWidget(self.lbl_date_warning)







        # Buyer warning (hidden by default)



        self.lbl_buyer_warning = QLabel("")



        self.lbl_buyer_warning.setWordWrap(True)



        self.lbl_buyer_warning.setProperty("class", "InlineWarning")
        self.lbl_buyer_warning.setProperty("surface", "detail")



        self.lbl_buyer_warning.setVisible(False)



        self.lbl_buyer_warning_title = QLabel("购买方信息提醒")
        self.lbl_buyer_warning_title.setProperty("role", "caption")
        self.lbl_buyer_warning_title.hide()
        self.btn_buyer_warning_detail = make_button("查看全部", variant="secondary", min_width=72)
        self.btn_buyer_warning_detail.setToolTip("查看完整的购买方警告")
        self.btn_buyer_warning_detail.setFixedHeight(28)
        self.btn_buyer_warning_detail.hide()
        self.btn_buyer_warning_detail.clicked.connect(self._show_full_buyer_warning)
        # Title and its detail action share one row: a separate full-width
        # button row below the warning cost ~40px of the fixed summary
        # height that the fields below need at 768px window heights.
        buyer_warning_title_row = QHBoxLayout()
        buyer_warning_title_row.setContentsMargins(0, 0, 0, 0)
        buyer_warning_title_row.setSpacing(8)
        buyer_warning_title_row.addWidget(self.lbl_buyer_warning_title)
        buyer_warning_title_row.addStretch(1)
        buyer_warning_title_row.addWidget(self.btn_buyer_warning_detail)
        summary_layout.addLayout(buyer_warning_title_row)
        summary_layout.addWidget(self.lbl_buyer_warning)







        # Row 5: review action buttons



        self.inline_review_layout = QHBoxLayout()



        self.inline_review_layout.setSpacing(4)



        self.inline_review_layout.setContentsMargins(0, 0, 0, 0)







        self.inline_review_layout.setSpacing(10)
        self.btn_app = make_button("通过", variant="primary", tooltip="通过后自动进入下一张 · 快捷键：Enter")
        self.btn_app.setFixedHeight(38)
        self.btn_app.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.btn_app.clicked.connect(self._cb.on_approve_next)



        # Equal-length peer decisions share width; the primary variant
        # communicates priority without making the button look oversized.
        self.inline_review_layout.addWidget(self.btn_app, 1)







        self.btn_ign = make_button("忽略", variant="secondary", tooltip="快捷键：Del")
        self.btn_ign.setFixedHeight(38)
        self.btn_ign.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.btn_ign.clicked.connect(self._cb.on_ignore)



        self.inline_review_layout.addWidget(self.btn_ign, 1)







        self.btn_err = make_button("异常", variant="secondary", tooltip="快捷键：Ctrl+E")
        self.btn_err.setProperty("tone", "warning")
        self.btn_err.setFixedHeight(38)
        self.btn_err.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.btn_err.clicked.connect(self._cb.on_mark_error)



        self.inline_review_layout.addWidget(self.btn_err, 1)







        self.inline_more_menu = QMenu(self)



        self.action_inline_reset = self.inline_more_menu.addAction("重置为待审核")



        self.action_inline_delete = self.inline_more_menu.addAction("删除发票")



        self.inline_more_menu.addSeparator()



        self.action_copy_number = self.inline_more_menu.addAction("复制发票号码")



        self.action_locate_file = self.inline_more_menu.addAction("定位原件文件")
        self.action_manage_evidence = self.inline_more_menu.addAction("管理 / 补充材料")
        self.action_manage_evidence.triggered.connect(
            lambda: getattr(self, "btn_add_evidence", None) and self.btn_add_evidence.click()
        )
        self.action_link_evidence = self.inline_more_menu.addAction("关联 / 解绑已有材料")
        self.action_link_evidence.triggered.connect(
            lambda: getattr(self, "btn_manage_evidence", None) and self.btn_manage_evidence.click()
        )



        self.action_open_dir = self.inline_more_menu.addAction("打开文件所在目录")







        self.action_inline_reset.triggered.connect(self._cb.on_reset_review)



        self.action_inline_delete.triggered.connect(self._cb.on_delete_or_restore)



        self.action_copy_number.triggered.connect(self._cb.on_copy_number)



        self.action_locate_file.triggered.connect(self._cb.on_locate_file)



        self.action_open_dir.triggered.connect(self._cb.on_open_dir)







        self.btn_inline_more = make_button("", variant="ghost")
        self.btn_inline_more.setProperty("iconOnly", True)
        self.btn_inline_more.setIcon(IconProvider.icon("more"))
        self.btn_inline_more.setIconSize(QSize(16, 16))
        self.btn_inline_more.setFixedSize(32, 32)
        self.btn_inline_more.setToolTip("更多发票操作")
        self.btn_inline_more.setAccessibleName("更多发票操作")



        self.btn_inline_more.setMenu(self.inline_more_menu)



        self.inline_review_layout.addWidget(self.btn_inline_more)



        # Keep the three primary review actions on one row at compact widths.
        # Equal labels get equal widths; the primary variant marks priority.
        self.inline_review_layout.setStretch(0, 1)
        self.inline_review_layout.setStretch(1, 1)
        self.inline_review_layout.setStretch(2, 1)







        summary_layout.addLayout(self.inline_review_layout)



        workbench_layout.addWidget(self.summary_card)



        add_workbench_divider()







        # Compat variables for hidden/deprecated review actions tab



        self.review_actions_section = QFrame(self)



        self.review_actions_section.setVisible(False)



        self.review_actions_section.setProperty("class", "DetailSection")







        self.lbl_batch_hint = QLabel("请选择一个发票记录", self)



        self.lbl_batch_hint.setVisible(False)







        self.btn_rev = QPushButton("重置为待审核", self)



        self.btn_rev.setVisible(False)



        self.btn_rev.setProperty("class", "SecondaryBtn")



        self.btn_rev.setMaximumWidth(132)







        self.btn_delete_invoice = QPushButton("删除发票", self)



        self.btn_delete_invoice.setVisible(False)



        self.btn_delete_invoice.setProperty("class", "TextDangerBtn")



        self.btn_delete_invoice.setMaximumWidth(96)



        self.btn_delete_invoice.clicked.connect(self._cb.on_delete_or_restore)







        # ═══════════════════════════════════════════════════════════



        # Zone 2 — 基本信息



        # ═══════════════════════════════════════════════════════════



        self.detail_core_section = QFrame()



        self.detail_core_section.setProperty("class", "DetailSection")



        self.detail_core_section.setProperty("variant", "flat")



        detail_core_layout = QVBoxLayout(self.detail_core_section)



        detail_core_layout.setContentsMargins(12, 10, 12, 10)



        detail_core_layout.setSpacing(10)







        # Title row with save button



        core_title_row = QHBoxLayout()



        core_title_row.setContentsMargins(0, 0, 0, 0)



        core_title_row.setSpacing(8)



        core_title = QLabel("核验字段")



        core_title.setProperty("class", "SectionTitle")



        core_title_row.addWidget(core_title)



        core_title_row.addStretch(1)







        self.lbl_dirty_hint = QLabel("")



        self.lbl_dirty_hint.setProperty("class", "SectionHint")



        core_title_row.addWidget(self.lbl_dirty_hint)

        self.btn_edit_fields = make_button("编辑", variant="secondary", min_width=64)
        self.btn_edit_fields.setFixedHeight(30)
        self.btn_edit_fields.setToolTip("在单任务弹窗中编辑当前发票字段")
        self.btn_edit_fields.clicked.connect(self._open_edit_dialog)
        core_title_row.addWidget(self.btn_edit_fields)
        self.btn_seller_preferences = make_button("分类记忆", variant="secondary", min_width=80)
        self.btn_seller_preferences.setFixedHeight(30)
        self.btn_seller_preferences.setToolTip("查看或删除商户分类记忆；已有发票分类保持不变")
        self.btn_seller_preferences.clicked.connect(self._cb.on_manage_seller_categories)
        core_title_row.addWidget(self.btn_seller_preferences)
        detail_core_layout.addLayout(core_title_row)

        # P1-17: one-field inline editing instead of always opening the
        # six-field modal. Double-click a core value (or call _begin_inline_edit).
        self.inline_edit_bar = QWidget(self.detail_core_section)
        inline_bar_layout = QHBoxLayout(self.inline_edit_bar)
        inline_bar_layout.setContentsMargins(0, 0, 0, 0)
        inline_bar_layout.setSpacing(6)
        self.inline_edit_label = QLabel("快速编辑")
        self.inline_edit_label.setProperty("role", "caption")
        self.inline_edit_input = QLineEdit(self.inline_edit_bar)
        self.inline_edit_input.setProperty("class", "DetailFieldInput")
        self.inline_edit_input.setFixedHeight(28)
        self.btn_inline_save = make_button("保存", variant="primary", min_width=56)
        self.btn_inline_cancel = make_button("取消", variant="secondary", min_width=56)
        inline_bar_layout.addWidget(self.inline_edit_label)
        inline_bar_layout.addWidget(self.inline_edit_input, 1)
        inline_bar_layout.addWidget(self.btn_inline_save)
        inline_bar_layout.addWidget(self.btn_inline_cancel)
        self.inline_edit_bar.hide()
        detail_core_layout.addWidget(self.inline_edit_bar)
        self.inline_edit_input.returnPressed.connect(self._commit_inline_edit)
        self.btn_inline_save.clicked.connect(self._commit_inline_edit)
        self.btn_inline_cancel.clicked.connect(self._cancel_inline_edit)
        self._inline_edit_field = None
        self._inline_edit_source = None







        self.btn_save_draft = make_button("保存", variant="secondary", min_width=72)



        self.btn_save_draft.setToolTip("保存字段修改")



        self.btn_save_draft.clicked.connect(self._cb.on_save_fields)



        self.btn_save_draft.setVisible(False)
        self.btn_save_draft.setParent(self.detail_core_section)







        # Form grid — 3 rows, compact layout



        core_fields = QWidget()



        core_fields.setObjectName("DetailFieldStack")
        self.invoice_core_grid = QGridLayout(core_fields)



        self.invoice_core_grid.setContentsMargins(0, 0, 0, 0)



        self.invoice_core_grid.setHorizontalSpacing(10)



        self.invoice_core_grid.setVerticalSpacing(10)







        def core_label(text):



            lbl = QLabel(text)



            lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)



            lbl.setProperty("class", "DetailFieldKey")



            lbl.setFixedWidth(74)



            return lbl







        self.txt_number = QLineEdit()
        self.txt_number.setProperty("class", "DetailFieldInput")
        self.txt_number.setProperty("readonly", "true")



        self.txt_number.setFixedHeight(28)



        self.txt_number.setMinimumWidth(100)



        self.txt_date = QLineEdit()
        self.txt_date.setProperty("class", "DetailFieldInput")
        self.txt_date.setProperty("readonly", "true")



        self.txt_date.setFixedHeight(28)



        self.txt_date.setMinimumWidth(100)



        self.txt_date.setPlaceholderText("YYYY-MM-DD")



        self.txt_amount = QLineEdit()
        self.txt_amount.setProperty("class", "DetailFieldInput")
        self.txt_amount.setProperty("readonly", "true")



        self.txt_amount.setFixedHeight(28)



        self.txt_amount.setMinimumWidth(100)



        self.combo_category = QComboBox()
        self.combo_category.setProperty("class", "DetailFieldInput")



        self.combo_category.setEditable(True)



        self.combo_category.setFixedHeight(28)



        self.combo_category.setMinimumWidth(100)



        self.txt_seller = QLineEdit()
        self.txt_seller.setProperty("class", "DetailFieldInput")



        self.txt_seller.setFixedHeight(28)



        self.txt_seller.setMinimumWidth(100)



        self.txt_buyer = QLineEdit()
        self.txt_buyer.setProperty("class", "DetailFieldInput")



        self.txt_buyer.setFixedHeight(28)



        self.txt_buyer.setMinimumWidth(100)



        self.txt_seller.textChanged.connect(self.txt_seller.setToolTip)



        self.txt_buyer.textChanged.connect(self.txt_buyer.setToolTip)







        # Row 0: number | date



        def core_value():
            value = ElidedValueLabel("—")
            # Text-editing cursor on the fields that support double-click
            # inline editing; the tooltip below repeats the gesture in words.
            value.setCursor(Qt.IBeamCursor)
            return value

        self.lbl_core_number = core_value()
        self.lbl_core_date = core_value()
        self.lbl_core_amount = core_value()
        self.lbl_core_category = core_value()
        self.lbl_core_buyer = core_value()
        self.lbl_core_seller = core_value()
        for value_label in (self.lbl_core_date, self.lbl_core_amount, self.lbl_core_seller):
            value_label.hide()
        for widget in (
            self.txt_number,
            self.txt_date,
            self.txt_amount,
            self.combo_category,
            self.txt_buyer,
            self.txt_seller,
        ):
            widget.hide()

        self.invoice_core_grid.addWidget(core_label("发票号码:"), 0, 0)



        self.invoice_core_grid.addWidget(self.lbl_core_number, 0, 1)



        self.invoice_core_grid.addWidget(core_label("费用日期:"), 0, 2)



        self.invoice_core_grid.addWidget(self.lbl_core_date, 0, 3)







        # Row 1: amount | category



        self.invoice_core_grid.addWidget(core_label("金额:"), 1, 0)



        self.invoice_core_grid.addWidget(self.lbl_core_amount, 1, 1)



        self.invoice_core_grid.addWidget(core_label("消费类型:"), 1, 2)



        self.invoice_core_grid.addWidget(self.lbl_core_category, 1, 3)







        # Row 2: buyer | seller (compactly sharing one row side-by-side)



        self.invoice_core_grid.addWidget(core_label("购买方:"), 2, 0)



        self.invoice_core_grid.addWidget(self.lbl_core_buyer, 2, 1)



        self.invoice_core_grid.addWidget(core_label("销售方:"), 2, 2)



        self.invoice_core_grid.addWidget(self.lbl_core_seller, 2, 3)
        # P1-17: double-click a core value to edit only that field inline.
        self._inline_edit_labels = {
            "number": self.lbl_core_number,
            "date": self.lbl_core_date,
            "amount": self.lbl_core_amount,
            "buyer": self.lbl_core_buyer,
            "seller": self.lbl_core_seller,
        }
        for field_name, label in self._inline_edit_labels.items():
            label.installEventFilter(self)
            label.setToolTip((label.toolTip() or "") + "（双击快速编辑）")







        self.invoice_core_grid.setColumnStretch(1, 1)



        self.invoice_core_grid.setColumnStretch(3, 1)

        date_label = self.invoice_core_grid.itemAtPosition(0, 2).widget()
        amount_label = self.invoice_core_grid.itemAtPosition(1, 0).widget()
        category_label = self.invoice_core_grid.itemAtPosition(1, 2).widget()
        buyer_label = self.invoice_core_grid.itemAtPosition(2, 0).widget()
        seller_label = self.invoice_core_grid.itemAtPosition(2, 2).widget()
        stacked_rows = (
            (0, self.invoice_core_grid.itemAtPosition(0, 0).widget(), self.lbl_core_number),
            (1, date_label, self.lbl_core_date),
            (2, amount_label, self.lbl_core_amount),
            (3, category_label, self.lbl_core_category),
            (4, buyer_label, self.lbl_core_buyer),
            (5, seller_label, self.lbl_core_seller),
        )
        for row_index, label_widget, field_widget in stacked_rows:
            self.invoice_core_grid.addWidget(label_widget, row_index, 0)
            self.invoice_core_grid.addWidget(field_widget, row_index, 1)
        self.invoice_core_grid.setColumnStretch(3, 0)



        detail_core_layout.addWidget(core_fields)



        workbench_layout.addWidget(self.detail_core_section)



        add_workbench_divider()







        # ═══════════════════════════════════════════════════════════



        # Zone 3 — 材料



        # ═══════════════════════════════════════════════════════════



        self.detail_files_section = QFrame()



        self.detail_files_section.setProperty("class", "DetailSection")



        self.detail_files_section.setProperty("variant", "flat")



        detail_files_layout = QVBoxLayout(self.detail_files_section)



        detail_files_layout.setContentsMargins(12, 10, 12, 10)



        detail_files_layout.setSpacing(8)



        files_title = QLabel("材料")



        files_title.setProperty("class", "SectionTitle")



        detail_files_layout.addWidget(files_title)







        self.txt_path = DoubleClickLineEdit()



        self.txt_path.setReadOnly(True)



        self.txt_path.setMinimumHeight(28)



        self.txt_path.setPlaceholderText("双击补充原件")



        self.txt_path.setProperty("class", "DetailValueField")
        self.txt_path.doubleClicked.connect(self._cb.on_open_dir)







        self.btn_open_file = make_button("打开", variant="secondary", min_width=56)



        self.btn_open_file.clicked.connect(self._cb.on_open_file)



        self.btn_open_file.setVisible(False)







        self.btn_locate_file = make_button("定位", variant="secondary", min_width=56)



        self.btn_locate_file.clicked.connect(self._cb.on_locate_file)







        self.btn_add_attachment = make_button("补充", variant="secondary", min_width=56)



        self.btn_add_attachment.clicked.connect(self._cb.on_add_attachment)



        self.btn_add_attachment.setVisible(False)







        self.btn_retry_download = make_button("重下", variant="secondary", min_width=56)



        self.btn_retry_download.clicked.connect(self._cb.on_retry_download)



        self.btn_retry_download.setVisible(False)







        self.original_row, self.original_label, self.original_actions_frame = create_labeled_action_row(



            "原件:",



            self.txt_path,



            [



                self.btn_open_file,



                self.btn_locate_file,



                self.btn_add_attachment,



                self.btn_retry_download,



            ],



        )



        self.original_card = wrap_layout_in_card(self.original_row, "DetailOriginalRowCard")
        # Legacy row kept for compatibility only.  Give it an explicit parent
        # so children toggled visible by state updates cannot become stray
        # top-level windows over the fixed summary header.
        self.original_card.setParent(self.detail_files_section)
        self.original_card.hide()
        self.original_status_line = StatusLine("原件", "缺失")
        detail_files_layout.addWidget(self.original_status_line)







        self.evidence_content_widget = QWidget()



        self.evidence_content_widget = QStackedWidget()



        self.evidence_content_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.evidence_content_widget.setMinimumHeight(28)







        self.evidence_missing_page = QWidget()



        missing_layout = QHBoxLayout(self.evidence_missing_page)



        missing_layout.setContentsMargins(0, 0, 0, 0)



        missing_layout.setSpacing(0)







        self.lbl_evidence_missing = DoubleClickLabel("缺失")



        self.lbl_evidence_missing.setMinimumHeight(20)



        self.lbl_evidence_missing.setProperty("class", "StatusBadge")



        self.lbl_evidence_missing.setProperty("variant", "warning")
        self.lbl_evidence_missing.setProperty("surface", "detail")



        self.lbl_evidence_missing.setAlignment(Qt.AlignCenter)



        self.lbl_evidence_missing.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)



        self.lbl_evidence_missing.setMinimumWidth(56)



        self.lbl_evidence_missing.setToolTip("双击补充证明材料")



        self.lbl_evidence_missing.doubleClicked.connect(self._cb.on_add_evidence)



        missing_layout.addWidget(self.lbl_evidence_missing, 0, Qt.AlignLeft | Qt.AlignVCenter)



        missing_layout.addStretch(1)







        self.evidence_name_page = QWidget()



        evidence_name_layout = QHBoxLayout(self.evidence_name_page)



        evidence_name_layout.setContentsMargins(0, 0, 0, 0)



        evidence_name_layout.setSpacing(0)







        self.lbl_evidence_name = DoubleClickLabel("")



        self.lbl_evidence_name.setProperty("class", "EvidenceFileName")



        self.lbl_evidence_name.setMinimumHeight(28)



        self.lbl_evidence_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.lbl_evidence_name.doubleClicked.connect(self._cb.on_add_evidence)



        self.lbl_evidence_name.setVisible(False)



        evidence_name_layout.addWidget(self.lbl_evidence_name, 1)







        self.evidence_content_widget.addWidget(self.evidence_missing_page)



        self.evidence_content_widget.addWidget(self.evidence_name_page)



        self.evidence_content_widget.setCurrentWidget(self.evidence_missing_page)







        self.btn_open_extra_files = make_button("打开", variant="secondary", min_width=56)



        self.btn_open_extra_files.clicked.connect(self._cb.on_open_evidence)



        self.btn_open_extra_files.setEnabled(False)



        self.btn_open_extra_files.setVisible(False)







        self.btn_add_evidence = make_button("补充", variant="secondary", min_width=56)



        self.btn_add_evidence.clicked.connect(self._cb.on_add_evidence)



        self.btn_add_evidence.setVisible(False)







        self.evidence_row, self.evidence_label, self.evidence_actions_frame = create_labeled_action_row(



            "证明:",



            self.evidence_content_widget,



            [



                self.btn_open_extra_files,



                self.btn_add_evidence,



            ],



        )



        self.evidence_card = wrap_layout_in_card(self.evidence_row, "DetailEvidenceRowCard")
        # The active UI is evidence_status_line.  The compatibility card must
        # remain a hidden child of the material section; without a parent its
        # "打开" action can surface as a floating top-level button.
        self.evidence_card.setParent(self.detail_files_section)
        self.evidence_card.hide()
        self.evidence_status_line = StatusLine("证明", "缺失")
        self.evidence_status_line.replace_action(self.btn_add_evidence)
        detail_files_layout.addWidget(self.evidence_status_line)
        self.btn_manage_evidence = make_button("关联 / 解绑已有材料", variant="secondary", min_width=0)
        self.btn_manage_evidence.setToolTip("跨邮件、本地或手机来源复用证明材料；解绑保留文件")
        self.btn_manage_evidence.clicked.connect(self._cb.on_manage_evidence)
        detail_files_layout.addWidget(self.btn_manage_evidence)
        # P2-7: material-row actions move into the inline More menu; the button
        # stays alive (and clickable by tests/legacy code) but is not shown.
        self.btn_manage_evidence.hide()
        self.btn_manage_evidence.setProperty("materialRowConsolidated", True)



        # Expose claim_setup_section for backward compat



        # Hidden QComboBox retained for backward-compat with on_supporting_doc_changed



        self.combo_supporting_docs = QComboBox()



        self.combo_supporting_docs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.combo_supporting_docs.view().setTextElideMode(Qt.ElideMiddle)



        self.combo_supporting_docs.currentIndexChanged.connect(self._cb.on_supporting_doc_changed)



        self.combo_supporting_docs.setVisible(False)



        detail_files_layout.addWidget(self.combo_supporting_docs)







        self.claim_setup_section = QFrame()



        self.claim_setup_section.setProperty("class", "DetailSection")



        self.claim_setup_section.setProperty("variant", "flat")



        claim_setup_layout = QVBoxLayout(self.claim_setup_section)



        claim_setup_layout.setContentsMargins(12, 10, 12, 10)



        claim_setup_layout.setSpacing(8)







        self.combo_claims = QComboBox()



        self.combo_claims.setMinimumHeight(28)



        self.combo_claims.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.combo_claims.currentIndexChanged.connect(self._cb.on_claim_combo_changed)
        self.lbl_claim_assignment = ElidedValueLabel("未关联报销组")
        self.lbl_claim_assignment.setProperty("class", "StatusLineValue")
        self.lbl_claim_assignment.setMinimumHeight(28)
        claim_setup_layout.addWidget(self.lbl_claim_assignment)
        self.btn_claim_assignment = make_button("选择", variant="secondary", min_width=56)
        self.btn_claim_assignment.clicked.connect(self._show_claim_assignment_menu)
        claim_setup_layout.addWidget(self.btn_claim_assignment, 0, Qt.AlignRight)
        self.combo_claims.hide()







        self.btn_new_claim_toggle = QPushButton("+")



        self.btn_new_claim_toggle.setToolTip("新建报销组")



        self.btn_new_claim_toggle.setProperty("class", "SecondaryBtn")



        self.btn_new_claim_toggle.setFixedSize(30, 28)



        self.btn_new_claim_toggle.clicked.connect(self._toggle_new_claim_input)



        self.btn_new_claim_toggle.setVisible(False)







        self.btn_add_to_claim = make_button("加入", variant="secondary", min_width=56)



        self.btn_add_to_claim.setToolTip("将当前选中的发票加入此报销组")



        self.btn_add_to_claim.clicked.connect(self._cb.on_link_to_claim)







        self.btn_export = make_button("导出", variant="secondary", min_width=56)



        self.btn_export.setToolTip("导出当前报销组")



        self.btn_export.setEnabled(False)



        self.btn_export.clicked.connect(self._cb.on_export_claim)







        self.btn_delete_claim = make_button("删除空组", variant="danger", min_width=76)



        self.btn_delete_claim.setToolTip("仅可删除没有关联记录的报销组")



        self.btn_delete_claim.setEnabled(False)



        self.btn_delete_claim.clicked.connect(self._cb.on_delete_claim)







        self.claim_row, self.claim_label, self.claim_actions_widget = create_labeled_action_row(



            "报销组:",



            self.combo_claims,



            [



                self.btn_add_to_claim,



                self.btn_export,



                self.btn_delete_claim,



            ],



        )



        claim_setup_layout.addLayout(self.claim_row)







        # Inline new claim widget (initially hidden)



        self.new_claim_widget = QWidget()



        new_claim_layout = QHBoxLayout(self.new_claim_widget)



        new_claim_layout.setContentsMargins(0, 2, 0, 0)



        new_claim_layout.setSpacing(6)



        self.txt_new_claim = QLineEdit()



        self.txt_new_claim.setPlaceholderText("输入新报销组名称...")



        self.txt_new_claim.setMinimumHeight(28)



        new_claim_layout.addWidget(self.txt_new_claim, 1)







        self.btn_create_claim = make_button("确认", variant="secondary", min_width=56)



        self.btn_create_claim.clicked.connect(self._cb.on_create_claim)



        new_claim_layout.addWidget(self.btn_create_claim)







        self.btn_cancel_create_claim = make_button("取消", variant="secondary", min_width=56)



        self.btn_cancel_create_claim.clicked.connect(self._toggle_new_claim_input)



        new_claim_layout.addWidget(self.btn_cancel_create_claim)







        self.new_claim_widget.setVisible(False)



        claim_setup_layout.addWidget(self.new_claim_widget)







        # Hidden compatibility controls keep existing app proxies stable.



        self.btn_refresh_claims = QPushButton("刷新")



        self.btn_refresh_claims.clicked.connect(self._cb.on_refresh_claims)



        self.btn_refresh_claims.setVisible(False)



        claim_setup_layout.addWidget(self.btn_refresh_claims)







        self.lbl_claim_total = QLabel("0 条记录 · 合计 ¥0.00", self)



        self.lbl_claim_total.setProperty("class", "ClaimTotal")



        self.lbl_claim_total.setVisible(True)



        self.lbl_claim_total.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)



        self.claim_total_row = QHBoxLayout()



        self.claim_total_row.setContentsMargins(0, 0, 0, 0)



        self.claim_total_row.setSpacing(8)



        self.claim_total_row.addWidget(self.lbl_claim_total, 1)



        claim_setup_layout.addLayout(self.claim_total_row)











        # Export summary (hidden, one-liner)



        self.lbl_export_summary = QLabel()



        self.lbl_export_summary.setProperty("class", "ExportSummary")



        self.lbl_export_summary.setWordWrap(True)



        self.lbl_export_summary.setText("上一次导出：暂无")



        self.lbl_export_summary.setVisible(False)



        claim_setup_layout.addWidget(self.lbl_export_summary)







        # Also expose claim_setup_section for backward compat



        self.claim_setup_section = self.claim_setup_section







        workbench_layout.addWidget(self.detail_files_section)



        add_workbench_divider()



        workbench_layout.addWidget(self.claim_setup_section)



        add_workbench_divider()







        # ═══════════════════════════════════════════════════════════



        # Zone 4 — 备注 / 来源信息



        # ═══════════════════════════════════════════════════════════



        self.review_note_section = QFrame()



        self.review_note_section.setProperty("class", "DetailSection")



        self.review_note_section.setProperty("variant", "flat")



        review_note_layout = QVBoxLayout(self.review_note_section)



        review_note_layout.setContentsMargins(12, 10, 12, 10)



        review_note_layout.setSpacing(6)







        # Inline note summary row



        note_row = QHBoxLayout()



        note_row.setContentsMargins(0, 0, 0, 0)



        note_row.setSpacing(6)



        self.btn_toggle_note = QToolButton()
        self.btn_toggle_note.setText("备注")
        self.btn_toggle_note.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_toggle_note.setArrowType(Qt.RightArrow)
        self.btn_toggle_note.setProperty("class", "Disclosure")
        self.btn_toggle_note.setToolTip("展开或收起备注")
        self.btn_toggle_note.setAccessibleName("展开备注")
        self.btn_toggle_note.clicked.connect(self._toggle_note_visibility)



        note_row.addWidget(self.btn_toggle_note)
        self.lbl_note_save_status = QLabel("自动保存")
        self.lbl_note_save_status.setProperty("class", "SectionHint")
        note_row.addWidget(self.lbl_note_save_status)



        self.lbl_note_summary = QLabel("")



        self.lbl_note_summary.setProperty("class", "NoteSummary")



        self.lbl_note_summary.setWordWrap(True)



        self.lbl_note_summary.setVisible(False)



        note_row.addWidget(self.lbl_note_summary, 1)



        review_note_layout.addLayout(note_row)
        self.note_save_actions = QWidget()
        note_actions = QHBoxLayout(self.note_save_actions)
        note_actions.setContentsMargins(0, 0, 0, 0)
        retry_note = make_button("重试保存", variant="secondary")
        retry_note.clicked.connect(self._cb.on_save_note)
        discard_note = make_button("放弃修改", variant="secondary")
        discard_note.clicked.connect(self._cb.on_discard_note)
        note_actions.addWidget(retry_note)
        note_actions.addWidget(discard_note)
        self.note_save_actions.hide()
        review_note_layout.addWidget(self.note_save_actions)







        self.txt_note = QTextEdit()



        self.txt_note.setMinimumHeight(56)



        self.txt_note.setMaximumHeight(72)



        self.txt_note.setPlaceholderText("可填写报销说明、事项背景、客户/项目等")



        self.txt_note.setVisible(False)



        # The disclosure header already labels this editor; keep the expanded
        # row full-width instead of repeating a second "备注:" label.
        self.note_editor_row = QHBoxLayout()
        self.note_editor_row.setContentsMargins(0, 0, 0, 0)
        self.note_editor_row.setSpacing(8)
        self.note_editor_row.addWidget(self.txt_note, 1)
        self.note_editor_label = None

        # Wrap the editor row in a QWidget so it can be hidden as a unit.
        # Add note_editor_row as a sub-layout to preserve its exact stretch factors.
        self.note_content_row = QWidget()
        note_content_row_layout = QVBoxLayout(self.note_content_row)
        note_content_row_layout.setContentsMargins(10, 8, 10, 8)
        note_content_row_layout.setSpacing(0)
        note_content_row_layout.addLayout(self.note_editor_row)
        note_save_row = QHBoxLayout()
        note_save_row.addStretch()
        self.btn_save_draft.setText("保存备注")
        self.btn_save_draft.setToolTip("保存当前发票的备注")
        self.btn_save_draft.setVisible(True)
        note_save_row.addWidget(self.btn_save_draft)
        note_content_row_layout.addLayout(note_save_row)
        self.note_content_row.setVisible(False)

        review_note_layout.addWidget(self.note_content_row)



        workbench_layout.addWidget(self.review_note_section)



        add_workbench_divider()







        # — More source info (folded) —



        self.source_info_section = QFrame()



        self.source_info_section.setProperty("class", "DetailSection")



        self.source_info_section.setProperty("variant", "flat")



        source_info_layout = QVBoxLayout(self.source_info_section)



        source_info_layout.setContentsMargins(12, 10, 12, 10)



        source_info_layout.setSpacing(4)







        self.btn_more_source = QToolButton()



        self.btn_more_source.setText("来源信息")



        self.btn_more_source.setCheckable(True)



        self.btn_more_source.setChecked(False)



        self.btn_more_source.setArrowType(Qt.RightArrow)



        self.btn_more_source.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)



        self.btn_more_source.setProperty("class", "Disclosure")



        self.btn_more_source.toggled.connect(self._toggle_more_source_info)



        source_info_layout.addWidget(self.btn_more_source, 0, Qt.AlignLeft)







        self.more_source_widget = QWidget()



        more_source_layout = QFormLayout(self.more_source_widget)



        more_source_layout.setContentsMargins(0, 6, 0, 2)



        more_source_layout.setLabelAlignment(Qt.AlignRight)



        more_source_layout.setSpacing(4)







        self.txt_id = QLineEdit()



        self.txt_id.setReadOnly(True)



        more_source_layout.addRow("发票 ID:", self.txt_id)







        self.txt_invoice_date = QLineEdit()



        self.txt_invoice_date.setReadOnly(True)



        more_source_layout.addRow("开票日期:", self.txt_invoice_date)







        self.txt_date_source = QLineEdit()



        self.txt_date_source.setReadOnly(True)



        more_source_layout.addRow("日期来源:", self.txt_date_source)







        self.txt_subject = QLineEdit()



        self.txt_subject.setReadOnly(True)



        more_source_layout.addRow("邮件主题:", self.txt_subject)







        self.txt_url = QLineEdit()



        self.txt_url.setReadOnly(True)



        more_source_layout.addRow("下载链接:", self.txt_url)







        self.txt_item_name = QLineEdit()



        self.txt_item_name.setReadOnly(True)



        more_source_layout.addRow("项目名称:", self.txt_item_name)







        self.txt_full_path = QLineEdit()



        self.txt_full_path.setReadOnly(True)



        more_source_layout.addRow("完整文件路径:", self.txt_full_path)



        self.more_source_widget.setVisible(False)



        source_info_layout.addWidget(self.more_source_widget)



        workbench_layout.addWidget(self.source_info_section)







        # ── Bottom status bar (minimal, only warnings) ────────────



        self.closing_card = QFrame()



        self.closing_card.setProperty("class", "DetailStatus")



        closing_layout = QHBoxLayout(self.closing_card)



        closing_layout.setContentsMargins(10, 4, 10, 4)



        closing_layout.setSpacing(4)







        self.lbl_closing_desc = QLabel("")



        self.lbl_closing_desc.setWordWrap(False)
        self.lbl_closing_desc.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lbl_closing_desc.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)



        self.lbl_closing_desc.setProperty("class", "ClosingDesc")



        self.lbl_closing_desc.setVisible(False)



        closing_layout.addWidget(self.lbl_closing_desc, 1)







        workbench_layout.addWidget(self.closing_card)



        workbench_layout.addStretch(1)







        # initial states



        self.btn_save_draft.setEnabled(False)



        self.lbl_dirty_hint.setText("")



        self.btn_app.setEnabled(False)



        self.btn_ign.setEnabled(False)



        self.btn_err.setEnabled(False)



        self.btn_rev.setEnabled(False)



        self.btn_inline_more.setEnabled(False)



        self.btn_add_to_claim.setEnabled(False)



        self.btn_open_file.setEnabled(False)



        self.btn_add_attachment.setEnabled(False)



        self.btn_retry_download.setEnabled(False)



        self.btn_retry_download.setVisible(False)



        self.btn_open_extra_files.setEnabled(False)



        self.txt_number.setEnabled(False)



        self.txt_date.setEnabled(False)



        self.txt_seller.setEnabled(False)



        self.txt_buyer.setEnabled(False)



        self.txt_amount.setEnabled(False)



        self.combo_category.setEnabled(False)



        self.combo_supporting_docs.setEnabled(False)



        self.txt_note.setEnabled(False)
        self._finalize_fixed_header_and_tabs()

    def eventFilter(self, obj, event):
        field_name = None
        for name, label in getattr(self, "_inline_edit_labels", {}).items():
            if obj is label:
                field_name = name
                break
        if field_name is not None:
            if event.type() == QEvent.MouseButtonDblClick:
                self._begin_inline_edit(field_name)
                return True
        return super().eventFilter(obj, event)

    def _begin_inline_edit(self, field_name: str) -> None:
        """Open the inline editor for one field, prefilled with its value."""
        editors = {
            "number": self.txt_number,
            "date": self.txt_date,
            "amount": self.txt_amount,
            "buyer": self.txt_buyer,
            "seller": self.txt_seller,
        }
        editor = editors.get(field_name)
        if editor is None:
            return
        if (getattr(self, "_inline_edit_field", None) == field_name
                and getattr(self, "_inline_edit_invoice_id", None) == self.txt_id.text()):
            self.inline_edit_bar.show()
            self.inline_edit_input.setFocus()
            return
        self._inline_edit_field = field_name
        self._inline_edit_invoice_id = self.txt_id.text()
        self._inline_edit_source = editor.text()
        self.inline_edit_label.setText(f"编辑{self._inline_edit_caption(field_name)}")
        self.inline_edit_input.setText(editor.text())
        self.inline_edit_bar.show()
        self.inline_edit_input.setFocus()
        self.inline_edit_input.selectAll()

    def _inline_edit_caption(self, field_name: str) -> str:
        return {
            "number": "发票号码",
            "date": "费用日期",
            "amount": "金额",
            "buyer": "购买方",
            "seller": "销售方",
        }.get(field_name, field_name)

    def _commit_inline_edit(self) -> None:
        field_name = getattr(self, "_inline_edit_field", None)
        if not field_name:
            return
        if self.txt_id.text() != self._inline_edit_invoice_id:
            self._cancel_inline_edit()
            return
        value = self.inline_edit_input.text().strip()
        values = {
            "number": self.txt_number.text(),
            "date": self.txt_date.text(),
            "amount": self.txt_amount.text(),
            "buyer": self.txt_buyer.text(),
            "seller": self.txt_seller.text(),
            "category": self.combo_category.currentText(),
        }
        original = dict(values)
        values[field_name] = value
        try:
            if values["amount"]:
                values["amount"] = format(parse_amount(values["amount"]), "f")
            if values["date"]:
                if canonical_iso_date(values["date"]) is None:
                    raise ValueError("expense date must be canonical YYYY-MM-DD")
        except ValueError:
            QMessageBox.warning(self, "字段校验", "金额必须是有效金额且最多两位小数；费用日期必须是 YYYY-MM-DD。")
            self.inline_edit_input.setFocus()
            return
        invoice_id = self._inline_edit_invoice_id
        try:
            self._set_core_field_values(**values)
            saved = self._cb is None or self._cb.on_save_fields() is not False
        except Exception:
            saved = False
            QMessageBox.warning(self, "保存失败", "未能保存发票修改，请重试。")
        if not saved:
            if self.txt_id.text() == invoice_id:
                self._set_core_field_values(**original)
                self._inline_edit_field = field_name
                self.inline_edit_bar.show()
                self.inline_edit_input.setText(value)
                self.inline_edit_input.setFocus()
            return
        self._cancel_inline_edit()

    def _cancel_inline_edit(self) -> None:
        self._inline_edit_field = None
        self.inline_edit_bar.hide()

    def _show_full_buyer_warning(self):
        detail = (self.lbl_buyer_warning.toolTip() or '').strip()
        if not detail:
            return
        QMessageBox.information(self, "购买方信息提醒", detail)

    def _open_edit_dialog(self):
        before = self.get_form_values()
        dialog = EditFieldsDialog(
            self,
            self.txt_number.text(),
            self.txt_date.text(),
            self.txt_amount.text(),
            self.combo_category.currentText(),
            self.txt_buyer.text(),
            self.txt_seller.text(),
        )
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        try:
            self.remember_seller_category = (dialog.chk_remember_category.isEnabled()
                                            and dialog.chk_remember_category.isChecked())
            self._set_core_field_values(**values)
            if self._cb.on_save_fields() is False:
                self._set_core_field_values(
                    number=before.get("invoice_number", ""), date=before.get("expense_date", ""),
                    amount=before.get("total_amount", ""), category=before.get("category", ""),
                    buyer=before.get("buyer_name", ""), seller=before.get("seller_name", ""),
                )
        except Exception as exc:
            self._set_core_field_values(
                number=before.get("invoice_number", ""),
                date=before.get("expense_date", ""),
                amount=before.get("total_amount", ""),
                category=before.get("category", ""),
                buyer=before.get("buyer_name", ""),
                seller=before.get("seller_name", ""),
            )
            QMessageBox.warning(self, "保存失败", f"发票字段未保存：{exc}")
        finally:
            self.remember_seller_category = True


class EditFieldsDialog(QDialog):
    def __init__(self, parent, number, date, amount, category, buyer, seller):
        super().__init__(parent)
        self.setWindowTitle("编辑发票字段")
        self.resize(480, 360)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.txt_number = QLineEdit(number)
        self.txt_date = QLineEdit(date)
        self.txt_amount = QLineEdit(amount)
        self.txt_amount.setPlaceholderText("可稍后补全；通过和导出时会检查")
        self.combo_category = QComboBox()
        self.combo_category.setEditable(True)
        categories = [
            parent.combo_category.itemText(i)
            for i in range(parent.combo_category.count())
        ] or ["餐饮", "交通", "住宿", "办公", "通讯", "其他"]
        self.combo_category.addItems(categories)
        self.combo_category.setCurrentText(category)
        self.txt_buyer = QLineEdit(buyer)
        self.txt_seller = QLineEdit(seller)
        form.addRow("发票号码", self.txt_number)
        form.addRow("费用日期", self.txt_date)
        form.addRow("金额", self.txt_amount)
        form.addRow("消费类型", self.combo_category)
        form.addRow("购买方", self.txt_buyer)
        form.addRow("销售方", self.txt_seller)
        self.chk_remember_category = QCheckBox("修改分类时记住此销售方，用于以后新发票")
        self.chk_remember_category.setChecked(True)
        self.chk_remember_category.setToolTip("取消勾选仅修改本张发票；保存其他字段不会新增分类记忆。")

        def sync_memory_option():
            self.chk_remember_category.setEnabled(
                bool(getattr(parent, "category_memory_allowed", True))
                and bool(self.txt_seller.text().strip())
                and self.combo_category.currentText().strip() not in ("", "未分类")
                and self.combo_category.currentText().strip() != str(category or "").strip()
            )

        self.txt_seller.textChanged.connect(sync_memory_option)
        self.combo_category.currentTextChanged.connect(sync_memory_option)
        sync_memory_option()
        form.addRow("", self.chk_remember_category)
        layout.addLayout(form)
        from .dialog_form import style_dialog_form
        style_dialog_form(self, layout, form, "编辑发票", "核对票面信息后保存，备注在审核页单独填写。")

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button("取消", variant="secondary")
        cancel.clicked.connect(self.reject)
        confirm = make_button("保存", variant="primary")
        confirm.clicked.connect(self._accept_if_valid)
        buttons.addWidget(cancel)
        buttons.addWidget(confirm)
        from .dialog_shell import add_dialog_footer
        add_dialog_footer(self, layout, buttons)

        self.txt_buyer.setToolTip(buyer)
        self.txt_seller.setToolTip(seller)

    def values(self):
        number = self.txt_number.text().strip()
        expense_date = self.txt_date.text().strip()
        amount = self.txt_amount.text().strip()
        try:
            amount_value = parse_amount(amount) if amount else None
        except ValueError:
            self.txt_amount.setFocus()
            QMessageBox.warning(self, "字段校验", "金额格式不正确。")
            return None
        if amount_value is not None and not amount_value.is_finite():
            self.txt_amount.setFocus()
            QMessageBox.warning(self, "字段校验", "金额必须是有限数值。")
            return None
        if expense_date:
            try:
                if canonical_iso_date(expense_date) is None:
                    raise ValueError("expense date must be canonical YYYY-MM-DD")
            except ValueError:
                self.txt_date.setFocus()
                QMessageBox.warning(self, "字段校验", "费用日期必须是 YYYY-MM-DD。")
                return None
        return {
            "number": number,
            "date": expense_date,
            "amount": format(amount_value, "f") if amount_value is not None else "",
            "category": self.combo_category.currentText().strip(),
            "buyer": self.txt_buyer.text().strip(),
            "seller": self.txt_seller.text().strip(),
        }

    def _accept_if_valid(self):
        if self.values() is not None:
            self.accept()


SUMMARY_OWNED_FIELDS = ("amount", "category", "seller")
DETAIL_OWNED_FIELDS = ("number", "date", "buyer")


def _find_layout_containing(layout: QLayout | None, target: QWidget):
    if layout is None:
        return None
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is target:
            return layout
        nested = item.layout()
        if nested is not None:
            found = _find_layout_containing(nested, target)
            if found is not None:
                return found
    return None


def _remove_nested_layout(parent: QLayout | None, target: QLayout) -> bool:
    if parent is None:
        return False
    for index in range(parent.count() - 1, -1, -1):
        item = parent.itemAt(index)
        nested = item.layout()
        if nested is target:
            parent.takeAt(index)
            return True
        if nested is not None and _remove_nested_layout(nested, target):
            return True
    return False


def _preserve_hidden(widget: QWidget | None, parent: QWidget) -> None:
    if widget is None:
        return
    widget.setParent(parent)
    widget.hide()


def _remove_summary_row(summary_layout: QLayout, widget: QWidget, detail: QWidget) -> None:
    row = _find_layout_containing(summary_layout, widget)
    if row is None:
        widget.hide()
        return
    _remove_nested_layout(summary_layout, row)
    while row.count():
        item = row.takeAt(0)
        child = item.widget()
        nested = item.layout()
        if child is widget:
            _preserve_hidden(child, detail)
        elif child is not None:
            child.deleteLater()
        elif nested is not None:
            nested.deleteLater()
    row.deleteLater()


def _deduplicate_summary(detail) -> None:
    if detail.property("detailSummaryOwnershipApplied"):
        return
    detail.setProperty("detailSummaryOwnershipApplied", True)
    summary_layout = detail.summary_card.layout()

    # Amount, category and seller are the compact decision header. Invoice
    # number, expense date and buyer belong to the complete field grid below.
    _remove_summary_row(summary_layout, detail.lbl_sum_buyer, detail)
    _remove_summary_row(summary_layout, detail.lbl_sum_number, detail)

    date_row = _find_layout_containing(summary_layout, detail.lbl_sum_date)
    if date_row is not None:
        for index in range(date_row.count() - 1, -1, -1):
            item = date_row.itemAt(index)
            child = item.widget()
            if child is detail.lbl_sum_date:
                date_row.removeWidget(child)
                _preserve_hidden(child, detail)
            elif isinstance(child, QLabel) and child.text().strip() in {"费用日期", "|"}:
                date_row.removeWidget(child)
                child.deleteLater()
    else:
        detail.lbl_sum_date.hide()

    detail.lbl_sum_date.setProperty("detailDuplicateHidden", True)
    detail.lbl_sum_buyer.setProperty("detailDuplicateHidden", True)
    detail.lbl_sum_number.setProperty("detailDuplicateHidden", True)
    # Keep the long-standing embedded-header surface contract. Information
    # ownership is now deduplicated without changing the surrounding workbench
    # hierarchy expected by the detail-section integration tests.
    detail.summary_card.setProperty("variant", "embedded")
    detail.summary_card.layout().setSpacing(6)
    detail.fixed_header_container.setMaximumHeight(310)


def _field_position(grid: QGridLayout, field: QWidget) -> tuple[int, QWidget | None]:
    index = grid.indexOf(field)
    if index < 0:
        return -1, None
    row, _column, _row_span, _column_span = grid.getItemPosition(index)
    label_item = grid.itemAtPosition(row, 0)
    label = label_item.widget() if label_item is not None else None
    if label is field:
        label = None
    return row, label


def _remove_core_field(detail, name: str) -> None:
    grid = detail.invoice_core_grid
    field = getattr(detail, f"lbl_core_{name}")
    row, label = _field_position(grid, field)
    if row < 0:
        field.hide()
        return
    grid.removeWidget(field)
    _preserve_hidden(field, detail.detail_core_section)
    field.setProperty("summaryOwned", True)
    if label is not None:
        grid.removeWidget(label)
        label.hide()
        label.deleteLater()
    grid.setRowMinimumHeight(row, 0)
    grid.setRowStretch(row, 0)


def _move_core_field(detail, name: str, target_row: int) -> None:
    grid = detail.invoice_core_grid
    field = getattr(detail, f"lbl_core_{name}")
    _row, label = _field_position(grid, field)
    if label is None:
        return
    grid.removeWidget(label)
    grid.removeWidget(field)
    grid.addWidget(label, target_row, 0)
    grid.addWidget(field, target_row, 1)
    label.show()
    field.show()
    field.setProperty("detailOwned", True)


def _compact_core_information(detail) -> None:
    if detail.property("detailCoreOwnershipApplied"):
        return
    detail.setProperty("detailCoreOwnershipApplied", True)

    for name in SUMMARY_OWNED_FIELDS:
        _remove_core_field(detail, name)
    _move_core_field(detail, "buyer", 2)

    for name in DETAIL_OWNED_FIELDS:
        field = getattr(detail, f"lbl_core_{name}")
        field.show()
        field.setProperty("detailOwned", True)

    detail.invoice_core_grid.setColumnStretch(0, 0)
    detail.invoice_core_grid.setColumnStretch(1, 1)
    detail.invoice_core_grid.setHorizontalSpacing(10)
    detail.invoice_core_grid.setVerticalSpacing(8)

    for label in detail.detail_core_section.findChildren(QLabel):
        if label.text().strip() == "核验字段":
            # P2-7: the tab is already titled 基本信息; a second heading only
            # costs vertical space in the 320-420px inspector.
            label.setProperty("class", "DetailSectionTitleHidden")
            label.hide()
            break


def _detach_legacy_card(detail, attr: str, preserved: tuple[QWidget | None, ...]) -> None:
    card = getattr(detail, attr, None)
    if card is None:
        return
    for widget in preserved:
        if widget is not None and card.isAncestorOf(widget):
            _preserve_hidden(widget, detail)
    card.setParent(None)
    card.deleteLater()
    setattr(detail, attr, None)


def _remove_material_compatibility_surfaces(detail) -> None:
    if detail.property("materialCompatibilitySurfacesRemoved"):
        return
    detail.setProperty("materialCompatibilitySurfacesRemoved", True)

    _detach_legacy_card(
        detail,
        "original_card",
        (
            detail.txt_path,
            detail.btn_open_file,
            detail.btn_locate_file,
            detail.btn_add_attachment,
            detail.btn_retry_download,
        ),
    )
    _detach_legacy_card(
        detail,
        "evidence_card",
        (
            detail.evidence_content_widget,
            detail.btn_open_extra_files,
            detail.btn_add_evidence,
        ),
    )

    for attr in (
        "original_row",
        "original_actions_frame",
        "evidence_row",
        "evidence_actions_frame",
    ):
        setattr(detail, attr, None)

    # The combo remains a compatibility data model for preview callbacks, but it
    # is no longer part of the visible material layout or a hidden UI surface.
    combo = detail.combo_supporting_docs
    layout = _find_layout_containing(detail.layout(), combo)
    if layout is not None:
        layout.removeWidget(combo)
    combo.setParent(detail)
    combo.hide()
    combo.setAttribute(Qt.WA_DontShowOnScreen, True)
    combo.setProperty("compatibilityModelOnly", True)

    for line in (detail.original_status_line, detail.evidence_status_line):
        line.setProperty("finalMaterialRow", True)
        line.lbl_label.setFixedWidth(40)
        line.lbl_status.setSizePolicy(line.lbl_status.sizePolicy())


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.updateGeometry()


def install_invoice_detail_ownership(page: QWidget) -> None:
    """Apply the final information-ownership and material-row contract."""
    if page is None or page.property("reviewDetailClosureApplied"):
        return
    window = page.window()
    if page is not getattr(window, "review_page", None):
        return
    detail = getattr(window, "_detail_panel", None)
    if detail is None:
        return

    page.setProperty("reviewDetailClosureApplied", True)
    _deduplicate_summary(detail)
    _compact_core_information(detail)
    _remove_material_compatibility_surfaces(detail)
    _repolish(detail.summary_card)
    _repolish(detail.detail_core_section)
