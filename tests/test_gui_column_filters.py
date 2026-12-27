import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from scripts.invoice_fetch.db import InvoiceDB


class GuiColumnFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
            import sys

            cls.app = QApplication.instance() or QApplication(sys.argv)
        except (ImportError, RuntimeError) as exc:
            raise unittest.SkipTest(f"Skipping GUI tests: {exc}")

    def _make_window(self, rows):
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        db_path = Path(temp_dir.name) / "column_filters.db"
        with InvoiceDB(db_path) as db:
            claim_ids = {}
            for row in rows:
                payload = {
                    "invoice_number": row.get("invoice_number", "INV"),
                    "expense_date": row.get("expense_date", "2026-06-01"),
                    "invoice_date": row.get("invoice_date", "2026-06-01"),
                    "total_amount": row.get("total_amount", "10.00"),
                    "seller_name": row.get("seller_name", "Seller"),
                    "buyer_name": row.get("buyer_name", "Buyer"),
                    "category": row.get("category", "餐饮"),
                    "review_status": row.get("review_status", "to_review"),
                    "mail_uid": row.get("mail_uid"),
                    "mail_sender": row.get("mail_sender", ""),
                    "attachment_path": row.get("attachment_path", "file.pdf"),
                    "download_url": row.get("download_url", ""),
                    "missing_extra": row.get("missing_extra", 0),
                }
                inv_id = db.insert_invoice(payload)
                claim_name = row.get("claim_name")
                if claim_name:
                    if claim_name not in claim_ids:
                        claim_ids[claim_name] = db.create_claim_group(claim_name)
                    db.add_invoice_to_claim(claim_ids[claim_name], inv_id)

        config = {"reimbursement": {"strict_buyer_check": False}}
        config_patch = patch("scripts.invoice_fetch.gui.app.load_config_safe", return_value=config)
        config_patch.start()
        self.addCleanup(config_patch.stop)
        window = InvoiceReviewApp(db_path, splash=None)
        window._deferred_init()
        self.app.processEvents()

        def close_window():
            if getattr(window, "db", None) is not None:
                window.db.close()
            window.close()
            window.deleteLater()
            self.app.processEvents()

        self.addCleanup(close_window)
        return window

    def _numbers(self, window):
        return [row.get("invoice_number") for row in window.invoices_list]

    def _wait_for_redownload(self, window):
        worker = getattr(window, "_redownload_worker", None)
        if worker is None:
            return
        worker.wait()
        self.app.processEvents()
        self.app.processEvents()


    def test_text_filters_by_seller_and_invoice_number(self):
        window = self._make_window([
            {"invoice_number": "INV-A", "seller_name": "Alpha"},
            {"invoice_number": "INV-B", "seller_name": "Beta"},
        ])

        window._set_column_filter("seller_name", {"values": {"Alpha"}})
        self.assertEqual(self._numbers(window), ["INV-A"])
        window._set_column_filter("seller_name", {})
        window._set_column_filter("invoice_number", {"values": {"INV-B"}})
        self.assertEqual(self._numbers(window), ["INV-B"])

    def test_search_shortcut_replaces_previous_query(self):
        from PySide6.QtTest import QTest

        window = self._make_window([
            {"invoice_number": "INV-A"},
            {"invoice_number": "INV-B"},
        ])
        window.show()
        window._switch_main_page("review")
        window.activateWindow()
        self.app.processEvents()
        window.table.setFocus()
        for query in ("INV-A", "INV-B"):
            QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
            self.assertTrue(window.txt_search.hasFocus())
            self.assertEqual(window.txt_search.selectedText(), window.txt_search.text())
            QTest.keyClicks(window.txt_search, query)
            self.assertEqual(window.txt_search.text(), query)
            for _ in range(120):
                if self._numbers(window) == [query]:
                    break
                QTest.qWait(25)
            self.assertEqual(self._numbers(window), [query])

    def test_date_and_amount_filters(self):
        window = self._make_window([
            {"invoice_number": "LOW", "expense_date": "2026-06-01", "total_amount": "10"},
            {"invoice_number": "MID", "expense_date": "2026-06-02", "total_amount": "50"},
            {"invoice_number": "HIGH", "expense_date": "2026-06-02", "total_amount": "200"},
        ])

        window._set_column_filter("expense_date", {"values": {"2026-06-02"}})
        window._set_column_filter("total_amount", {"min": "20", "max": "100"})

        self.assertEqual(self._numbers(window), ["MID"])


    def test_seller_header_left_arrow_opens_filter_popup(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        window = self._make_window([
            {"invoice_number": "A", "seller_name": "Alpha"},
            {"invoice_number": "B", "seller_name": "Beta"},
        ])
        window.resize(1500, 800)
        window.show()
        self.app.processEvents()

        header = window.table.horizontalHeader()
        section = 4
        marker_x = header.sectionViewportPosition(section) + 8
        QTest.mouseClick(
            header.viewport(),
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(marker_x, header.height() // 2),
        )
        self.app.processEvents()

        self.assertIsNotNone(window._column_filter_popup)
        self.assertEqual(window._column_filter_popup.key, "seller_name")
        window._column_filter_popup.close()

    def test_left_arrow_clickable_area_works_for_narrow_columns(self):
        window = self._make_window([
            {"invoice_number": "FOOD", "category": "餐饮"},
            {"invoice_number": "HOTEL", "category": "住宿"},
        ])

        section = 0
        window._ignore_min_widths = True
        window.table.setColumnWidth(section, 24)
        self.app.processEvents()
        header = window.table.horizontalHeader()
        left_edge_x = header.sectionViewportPosition(section) + 1
        window._column_filter_header_press_pos = QPoint(left_edge_x, header.height() // 2)
        window._show_column_filter_popup(section)
        self.app.processEvents()

        self.assertIsNotNone(window._column_filter_popup)
        window._column_filter_popup.close()


    def test_empty_value_selection_remains_active_when_popup_reopens(self):
        from PySide6.QtCore import Qt

        window = self._make_window([
            {"invoice_number": "FOOD", "category": "餐饮"},
            {"invoice_number": "HOTEL", "category": "住宿"},
        ])

        window._set_column_filter("invoice_number", {"values": set()})
        self.assertEqual(window.table.rowCount(), 0)
        self.assertIn("已筛选", window.table.horizontalHeaderItem(5).text())
        header = window.table.horizontalHeader()
        window._column_filter_header_press_pos = QPoint(
            header.sectionViewportPosition(5) + 10,
            header.height() // 2,
        )
        window._show_column_filter_popup(5)
        self.app.processEvents()

        popup = window._column_filter_popup
        self.assertFalse(popup.select_all.isChecked())
        self.assertTrue(all(
            popup.value_list.item(i).checkState() == Qt.Unchecked
            for i in range(popup.value_list.count())
        ))
        popup.close()

    def test_selection_is_preserved_when_selected_invoice_remains_visible(self):
        window = self._make_window([
            {"invoice_number": "FOOD-A", "category": "餐饮", "expense_date": "2026-06-03"},
            {"invoice_number": "FOOD-B", "category": "餐饮", "expense_date": "2026-06-02"},
            {"invoice_number": "HOTEL", "category": "住宿", "expense_date": "2026-06-01"},
        ])
        window.table.selectRow(1)
        self.app.processEvents()
        selected_id = window.current_invoice["id"]

        window._set_column_filter("category", {"values": {"餐饮"}})
        self.app.processEvents()

        self.assertEqual(window.current_invoice["id"], selected_id)


    def test_table_columns_use_queue_alignment_and_muted_invoice_number(self):
        window = self._make_window([
            {
                "invoice_number": "INV-0001-0002-0003",
                "expense_date": "2026-06-02",
                "total_amount": "28.9",
                "seller_name": "示例商户名称",
                "attachment_path": "file.pdf",
                "review_status": "to_review",
            },
        ])

        self.assertEqual(window.table.item(0, 0).textAlignment(), int(Qt.AlignCenter | Qt.AlignVCenter))
        self.assertEqual(window.table.item(0, 1).textAlignment(), int(Qt.AlignCenter | Qt.AlignVCenter))
        self.assertEqual(window.table.item(0, 2).textAlignment(), int(Qt.AlignCenter | Qt.AlignVCenter))
        self.assertEqual(window.table.item(0, 3).textAlignment(), int(Qt.AlignRight | Qt.AlignVCenter))
        self.assertEqual(window.table.item(0, 3).text(), "¥28.90")
        # Invoice numbers are informative text, so keep normal-text contrast
        # instead of the decorative-only #94A3B8 gray.
        self.assertEqual(window.table.item(0, 5).foreground().color().name(), "#56657a")


    def test_invoice_record_header_row_exists(self):
        window = self._make_window([
            {"invoice_number": "A", "seller_name": "Alpha"},
        ])
        window.show()
        self.app.processEvents()
        self.assertEqual(window.lbl_record_section_title.text(), "发票记录")
        self.assertLessEqual(window.record_header.height(), 28)
        self.assertTrue(any(k in window.lbl_record_count.text() for k in ("已加载", "当前")))

    def test_invoice_row_tooltips_are_readable_and_user_button_is_neutral(self):
        window = self._make_window([
            {
                "invoice_number": "COMPLETE-1",
                "expense_date": "2026-06-01",
                "invoice_date": "2026-06-01",
                "total_amount": "88.00",
                "seller_name": "完整商户",
                "attachment_path": "file.pdf",
                "review_status": "approved",
            },
            {
                "invoice_number": "",
                "expense_date": "2026-06-02",
                "invoice_date": "2026-06-02",
                "total_amount": "66.00",
                "seller_name": "待补全商户",
                "attachment_path": "file.pdf",
                "review_status": "to_review",
            },
        ])
        window.show()
        self.app.processEvents()
        window._load_invoices()
        self.app.processEvents()

        self.assertEqual(window.table.rowCount(), 2)
        for row in range(window.table.rowCount()):
            review_item = window.table.item(row, 0)
            material_item = window.table.item(row, 1)
            self.assertIsNotNone(review_item)
            self.assertIsNotNone(material_item)
            self.assertNotIn("????", review_item.toolTip())
            self.assertNotIn("????", material_item.toolTip())
            self.assertIn("材料状态", review_item.toolTip())
            self.assertIn("审核状态", review_item.toolTip())
            self.assertIn("材料状态", material_item.toolTip())
            self.assertNotEqual(review_item.text(), "??")
            self.assertNotEqual(material_item.text(), "??")

        self.assertNotIn("张伟", window.btn_toolbar_user.text())
        self.assertEqual(window.btn_toolbar_user.text(), "本地模式 ▾")


    def test_reset_clears_all_filter_states_chips_and_markers(self):
        # 重置会清空顶部过滤、搜索、列过滤、active marker、筛选摘要。
        window = self._make_window([
            {"invoice_number": "INV-1", "category": "餐饮"},
            {"invoice_number": "", "total_amount": "50.00"},
        ])

        window.txt_search.setText("INV")
        window.chk_needs_fix.setChecked(True)
        window._set_column_filter("category", {"values": {"餐饮"}})
        window.current_filter_status = "approved"

        self.app.processEvents()

        # Reset
        window._reset_invoice_filters()
        self.app.processEvents()

        self.assertEqual(window.txt_search.text(), "")
        self.assertFalse(window.chk_needs_fix.isChecked())
        self.assertFalse(window.chk_unlinked.isChecked())
        self.assertEqual(window.column_filters, {})
        self.assertIsNone(window.current_filter_status)
        self.assertFalse(window.filter_chips_widget.isVisible())
        self.assertEqual(window.table.horizontalHeaderItem(0).text(), "状态")


    @patch("scripts.invoice_fetch.link_downloader.LinkDownloader")
    @patch("scripts.invoice_fetch.invoice_parser.IsolatedInvoiceParser")
    def test_redownload_direct_ofd_download_should_not_call_pdf_parser(self, mock_parser_cls, mock_dl_cls):
        mock_dl = mock_dl_cls.return_value
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        ofd_file = Path(temp_dir.name) / "test.ofd"
        ofd_file.write_bytes(b"OFD content")

        class FakeDownloadedFile:
            file_path = str(ofd_file)

        mock_dl._download_url.return_value = FakeDownloadedFile()

        mock_parser = mock_parser_cls.return_value
        mock_parser.parse_pdf.side_effect = AssertionError("parse_pdf should not be called for OFD")

        window = self._make_window([
            {
                "invoice_number": "OFD123",
                "download_url": "http://example.com/inv.ofd",
                "mail_uid": 1001,
                "mail_date": "2026-06-19",
                "attachment_path": "",
            }
        ])

        window.table.selectRow(0)

        with patch("PySide6.QtWidgets.QMessageBox.information") as mock_info, \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            window._redownload_selected_invoices()
            self._wait_for_redownload(window)

        mock_parser.parse_pdf.assert_not_called()

    @patch("scripts.invoice_fetch.link_downloader.LinkDownloader")
    @patch("scripts.invoice_fetch.invoice_parser.IsolatedInvoiceParser")
    def test_redownload_direct_ofd_download_should_keep_original_and_mark_manual_required(self, mock_parser_cls, mock_dl_cls):
        mock_dl = mock_dl_cls.return_value
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        ofd_file = Path(temp_dir.name) / "test.ofd"
        ofd_file.write_bytes(b"OFD content")

        class FakeDownloadedFile:
            file_path = str(ofd_file)

        mock_dl._download_url.return_value = FakeDownloadedFile()
        mock_parser = mock_parser_cls.return_value

        window = self._make_window([
            {
                "invoice_number": "OFD456",
                "download_url": "http://example.com/inv.ofd",
                "mail_uid": 1002,
                "mail_date": "2026-06-19",
                "attachment_path": "",
            }
        ])
        inv_id = window.invoices_list[0]["id"]

        window.table.selectRow(0)

        with patch("PySide6.QtWidgets.QMessageBox.information") as mock_info, \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            window._redownload_selected_invoices()
            self._wait_for_redownload(window)

        refreshed = window.db.get_invoice(inv_id)
        att_path = refreshed.get("attachment_path")
        self.assertTrue(att_path.endswith(".ofd"))

        resolved_path = Path(window._resolve_attachment_path(att_path))
        self.assertTrue(resolved_path.exists())
        self.assertEqual(resolved_path.read_bytes(), b"OFD content")

        self.assertIn("OFD 原件已恢复，需手动处理/转换后再解析。", refreshed.get("parse_note"))
        mock_warn.assert_not_called()
        mock_info.assert_called_once()
        summary_msg = mock_info.call_args[0][2]
        self.assertIn("仅刷新元数据/待手动下载: 1 张", summary_msg)
        self.assertIn("下载失败: 0 张", summary_msg)

    @patch("scripts.invoice_fetch.link_downloader.LinkDownloader")
    @patch("scripts.invoice_fetch.invoice_parser.IsolatedInvoiceParser")
    def test_redownload_direct_pdf_parse_failure_should_keep_failure_bucket(self, mock_parser_cls, mock_dl_cls):
        mock_dl = mock_dl_cls.return_value
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        pdf_file = Path(temp_dir.name) / "test.pdf"
        pdf_file.write_bytes(b"invalid pdf content")

        class FakeDownloadedFile:
            file_path = str(pdf_file)

        mock_dl._download_url.return_value = FakeDownloadedFile()

        mock_parser = mock_parser_cls.return_value
        class FakeParsedInfo:
            parse_success = False
            parse_note = "corrupted pdf structure"
        mock_parser.parse_pdf.return_value = FakeParsedInfo()

        window = self._make_window([
            {
                "invoice_number": "PDF789",
                "download_url": "http://example.com/inv.pdf",
                "mail_uid": None,
                "mail_date": "2026-06-19",
                "attachment_path": "",
            }
        ])

        window.table.selectRow(0)

        with patch("PySide6.QtWidgets.QMessageBox.information") as mock_info, \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            window._redownload_selected_invoices()
            self._wait_for_redownload(window)

        # The mocked downloader returns a path outside the managed attachment
        # root. Its ownership cannot be proven, so cleanup must fail closed
        # rather than unlinking an arbitrary external file.
        self.assertTrue(pdf_file.exists())
        mock_warn.assert_called_once()
        summary_msg = mock_warn.call_args[0][2]
        self.assertIn("下载失败: 1 张", summary_msg)
        self.assertIn("链接下载后解析失败: corrupted pdf structure", summary_msg)

    @patch("scripts.invoice_fetch.link_downloader.LinkDownloader")
    @patch("scripts.invoice_fetch.mail_fetcher.MailFetcher")
    @patch("scripts.invoice_fetch.services._handle_pending_email")
    @patch("scripts.invoice_fetch.credentials.has_auth_code", return_value=True)
    @patch("scripts.invoice_fetch.credentials.get_auth_code", return_value="fake_code")
    @patch("scripts.invoice_fetch.config.get_email_accounts")
    def test_redownload_duplicate_missing_file_should_still_report_not_restored(
        self, mock_get_accounts, mock_has_auth, mock_get_auth, mock_handle_email, mock_mail_fetcher, mock_dl_cls
    ):
        mock_get_accounts.return_value = [{"address": "test@example.com", "mailbox_key": "legacy"}]
        mock_dl = mock_dl_cls.return_value
        mock_dl._download_url.return_value = None

        class FakeRereadResult:
            status = "duplicate"
        mock_handle_email.return_value = FakeRereadResult()

        window = self._make_window([
            {
                "invoice_number": "DUP999",
                "download_url": "",
                "mail_uid": 1003,
                "mail_date": "2026-06-19",
                "attachment_path": "non_existent_file.pdf",
            }
        ])

        window.table.selectRow(0)

        with patch("PySide6.QtWidgets.QMessageBox.information") as mock_info, \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            window._redownload_selected_invoices()
            self._wait_for_redownload(window)

        mock_warn.assert_called_once()
        summary_msg = mock_warn.call_args[0][2]
        self.assertIn("下载失败: 1 张", summary_msg)
        self.assertNotIn("仅命中已有重复记录: 1 张", summary_msg)

    def test_column_header_minimum_widths_and_label_visibility(self):
        window = self._make_window([
            {"invoice_number": "A", "seller_name": "Alpha"},
        ])
        window.resize(1200, 800)
        window.show()
        # This contract exercises the full-column layout. Narrow viewports
        # intentionally collapse secondary columns and have separate coverage.
        window.table.setFixedWidth(1000)
        self.app.processEvents()

        expected_min_widths = {
            0: 68,
            1: 80,
            2: 86,
            3: 120,
            4: 160,
            5: 178,
        }
        for index, min_w in expected_min_widths.items():
            self.assertGreaterEqual(
                window.table.columnWidth(index), min_w,
                f"Column {index} width is {window.table.columnWidth(index)}, expected at least {min_w}",
            )

        for index, min_w in expected_min_widths.items():
            if index == 4:
                continue
            window.table.setColumnWidth(index, 20)
            self.app.processEvents()
            # Invoice number also fills spare space in the wide layout.
            assertion = self.assertGreaterEqual if index == 5 else self.assertEqual
            assertion(
                window.table.columnWidth(index), min_w,
                f"Column {index} width did not respect minimum {min_w}",
            )

        header = window.table.horizontalHeader()
        item = window.table.horizontalHeaderItem(5)
        text_width = header.fontMetrics().horizontalAdvance(item.text())
        column_width = window.table.columnWidth(5)
        self.assertGreater(
            column_width,
            text_width + 10,
            f"Column 5 width ({column_width}) is not enough for label width ({text_width}) plus padding",
        )

    def test_status_badges_show_full_plain_text_without_punctuation_prefixes(self):
        from PySide6.QtGui import QFontMetrics

        from scripts.invoice_fetch.gui.app import (
            DATA_STATUS_BADGES,
            REVIEW_STATUS_BADGES,
            TABLE_BADGE_ROLE,
        )

        window = self._make_window([
            {"invoice_number": "BADGE-MISSING", "attachment_path": ""},
            {"invoice_number": "BADGE-ERROR", "review_status": "error"},
        ])
        window.resize(1440, 900)
        window.show()
        # Exercise the full-width column contract explicitly: hosted runners
        # may not give a shown top-level window real screen geometry.
        window.table.setFixedWidth(1000)
        for _ in range(10):
            self.app.processEvents()
            if window.table.columnWidth(1) >= 80:
                break
            QTest.qWait(20)
        self.assertGreaterEqual(window.table.columnWidth(1), 80)

        rows = {
            window.table.item(row, 5).text(): row
            for row in range(window.table.rowCount())
        }
        missing = window.table.item(rows["BADGE-MISSING"], 1)
        abnormal = window.table.item(rows["BADGE-ERROR"], 0)
        self.assertEqual(missing.text(), "缺原件")
        self.assertEqual(abnormal.text(), "异常")
        for item in (missing, abnormal):
            badge = item.data(TABLE_BADGE_ROLE)
            self.assertEqual(set(badge), {"fill", "stroke", "text"})
        for badges in (DATA_STATUS_BADGES, REVIEW_STATUS_BADGES):
            for badge in badges.values():
                self.assertNotIn("icon", badge)

        # The delegate reserves 7px around the pill and 6px inside each side
        # before drawing the label. Three-character data statuses must fit.
        badge_font = window.table.font()
        badge_font.setBold(True)
        base_point_size = badge_font.pointSize()
        badge_font.setPointSize(max(8, base_point_size - 1) if base_point_size > 0 else 8)
        metrics = QFontMetrics(badge_font)
        for label in ("待补全", "缺原件", "缺证明", "未识别"):
            self.assertGreaterEqual(
                window.table.columnWidth(1) - 26,
                metrics.horizontalAdvance(label),
                f"Column 1 cannot display the full {label!r} badge",
            )


if __name__ == "__main__":
    unittest.main()
