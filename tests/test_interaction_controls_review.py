"""Deep-review contracts for date inputs, column filters and shortcut scope."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QApplication

from scripts.invoice_fetch.date_input import canonical_iso_date
from scripts.invoice_fetch.db import InvoiceDB
from scripts.invoice_fetch.gui.column_filters import (
    ColumnFilterPopup,
    apply_column_filters,
)
from scripts.invoice_fetch.gui.date_range_dialog import DateRangeDialog
from scripts.invoice_fetch.review_query import ReviewColumnFilter, ReviewQuery
from scripts.invoice_fetch.gui.shortcut_tables import CORE_SHORTCUTS, SECONDARY_SHORTCUTS


class InteractionControlsReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_custom_date_range_filters_inclusively_in_memory_and_sql(self):
        with tempfile.TemporaryDirectory() as td:
            with InvoiceDB(Path(td) / "filters.db") as db:
                ids = [
                    db.insert_invoice({
                        "invoice_number": f"RANGE-{day}", "expense_date": day,
                        "total_amount": "10", "seller_name": "Synthetic",
                    })
                    for day in ("2026-05-31", "2026-06-01", "2026-06-15", "2026-06-16")
                ]
                rows = [db.get_invoice(invoice_id) for invoice_id in ids]
                spec = {"expense_date": {"min": "2026-06-01", "max": "2026-06-15"}}
                self.assertEqual([row["id"] for row in apply_column_filters(rows, spec)], ids[1:3])
                query = ReviewQuery(
                    today=date(2026, 6, 20),
                    column_filters=(ReviewColumnFilter(
                        "expense_date", minimum="2026-06-01", maximum="2026-06-15",
                    ),),
                )
                self.assertEqual(db.list_review_invoice_ids(query), tuple(reversed(ids[1:3])))
                self.assertEqual(db.count_review_invoices(query), 2)

    def test_date_fallback_trims_spaces_and_rejects_malformed_dates_for_all_presets(self):
        rows = [
            {"id": 1, "expense_date": "   ", "invoice_date": "2026-06-15"},
            {"id": 2, "expense_date": "2026-04-31", "invoice_date": "2026-06-15"},
            {"id": 3, "expense_date": "\t2026-06-15", "invoice_date": ""},
        ]
        for quick in ("today", "week", "month", "last_30_days", "last_3_months"):
            with self.subTest(quick=quick):
                result = apply_column_filters(
                    rows, {"expense_date": {"quick": quick}}, today=date(2026, 6, 15),
                )
                self.assertEqual([row["id"] for row in result], [1])
        values = apply_column_filters(rows, {"expense_date": {"values": {"2026-06-15"}}})
        self.assertEqual([row["id"] for row in values], [1])

    def test_amount_validation_keeps_popup_open_and_never_acts_as_active_filter(self):
        applied = []
        popup = ColumnFilterPopup("total_amount", [], {"min": "100", "max": "20"}, lambda key, spec: applied.append((key, spec)))
        try:
            popup.show()
            self.app.processEvents()
            popup._apply()
            self.assertTrue(popup.isVisible())
            self.assertTrue(popup.error_label.isVisible())
            self.assertIn("不能高于", popup.error_label.text())
            self.assertEqual(applied, [])
            popup.max_edit.setText("not-a-number")
            popup._apply()
            self.assertIn("最高金额", popup.error_label.text())
            self.assertEqual(applied, [])
            popup.max_edit.setText("200")
            popup._apply()
            self.assertEqual(applied, [("total_amount", {"min": "100", "max": "200"})])
            self.assertFalse(popup.isVisible())
        finally:
            popup.close()
            popup.deleteLater()

    def test_value_filter_select_all_is_tri_state_and_only_touches_visible_values(self):
        applied = []
        popup = ColumnFilterPopup(
            "seller_name", ["Alpha", "Beta", "Gamma"], {}, lambda key, spec: applied.append((key, spec)),
        )
        try:
            self.assertEqual(popup.select_all.checkState(), Qt.Checked)
            popup.value_list.item(0).setCheckState(Qt.Unchecked)
            self.assertEqual(popup.select_all.checkState(), Qt.PartiallyChecked)
            popup.value_list.item(1).setCheckState(Qt.Unchecked)
            self.assertEqual(popup.select_all.checkState(), Qt.PartiallyChecked)
            popup.search_edit.setText("bet")
            self.assertTrue(popup.value_list.item(1).isHidden() is False)
            self.assertEqual(popup.select_all.checkState(), Qt.Unchecked)
            popup.select_all.click()
            self.assertEqual(popup.value_list.item(0).checkState(), Qt.Unchecked)
            self.assertEqual(popup.value_list.item(1).checkState(), Qt.Checked)
            self.assertEqual(popup.value_list.item(2).checkState(), Qt.Checked)
            self.assertEqual(popup.select_all.checkState(), Qt.Checked)
            popup._apply()
            self.assertEqual(applied[-1], ("seller_name", {"values": {"Beta", "Gamma"}}))
        finally:
            popup.close()
            popup.deleteLater()

    def test_custom_date_popup_applies_bounds_and_presets_are_exclusive(self):
        applied = []
        popup = ColumnFilterPopup("expense_date", [], {}, lambda key, spec: applied.append((key, spec)))
        try:
            self.assertIsNotNone(popup.date_from_edit)
            self.assertEqual(popup.date_from_edit.minimumDate(), QDate(2000, 1, 1))
            self.assertFalse(popup.date_range_widget.isHidden())
            popup.date_from_edit.setDate(QDate(2026, 6, 1))
            popup.date_to_edit.setDate(QDate(2026, 6, 15))
            popup._apply()
            self.assertEqual(applied[-1], ("expense_date", {"min": "2026-06-01", "max": "2026-06-15"}))
        finally:
            popup.close()
            popup.deleteLater()
        dialog = DateRangeDialog()
        try:
            self.assertEqual(dialog.error_label.property("class"), "DialogError")
            self.assertTrue(dialog.preset_buttons["30d"].isChecked())
            dialog.preset_buttons["7d"].click()
            self.assertTrue(dialog.preset_buttons["7d"].isChecked())
            self.assertFalse(dialog.preset_buttons["30d"].isChecked())
            dialog.start_date_edit.setDate(QDate(2026, 5, 1))
            self.assertFalse(any(button.isChecked() for button in dialog.preset_buttons.values()))
            dialog.start_date_edit.setDate(QDate(2026, 6, 20))
            dialog.end_date_edit.setDate(QDate(2026, 6, 1))
            dialog.accept()
            self.assertFalse(dialog.error_label.isHidden())
            self.assertIn("起始日期", dialog.error_label.text())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_strict_canonical_dates_and_recent_30_day_recheck_inclusion(self):
        self.assertEqual(canonical_iso_date("2026-06-15"), "2026-06-15")
        for malformed in ("20260615", "2026-W25-1", "2026-6-15", "2026-02-30", " 2026-06-15\t"):
            with self.subTest(malformed=malformed):
                self.assertIsNone(canonical_iso_date(malformed))
        from scripts.invoice_fetch.gui import hci_v1
        fake_today = Mock(wraps=hci_v1.date)
        fake_today.today.return_value = date(2026, 7, 1)
        with patch.object(hci_v1, "date", fake_today), patch.object(hci_v1, "_start_history_recheck") as start:
            hci_v1._start_recent_30_day_recheck(object())
            hci_v1._start_known_attachment_reprocess(object())
        self.assertEqual(start.call_args_list[0].kwargs["since"], "2026-06-02")
        self.assertEqual(start.call_args_list[1].kwargs["since"], "2026-06-02")

    def test_search_shortcut_is_ignored_off_review_page_and_shortcut_help_lists_scope(self):
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp
        fake = SimpleNamespace(
            _current_page_key=lambda: "overview",
            txt_search=Mock(),
        )
        InvoiceReviewApp._focus_invoice_search(fake)
        fake.txt_search.setFocus.assert_not_called()
        fake._current_page_key = lambda: "review"
        fake.txt_search.isVisible.return_value = True
        InvoiceReviewApp._focus_invoice_search(fake)
        fake.txt_search.setFocus.assert_called_once()
        secondary = dict(SECONDARY_SHORTCUTS)
        self.assertIn("Ctrl+B", secondary)
        self.assertIn("预览全屏", secondary["F11"])
        self.assertIn("审核页", dict(CORE_SHORTCUTS)["Enter"])


if __name__ == "__main__":
    unittest.main()
