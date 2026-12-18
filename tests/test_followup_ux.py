"""Follow-up UX: sync history, grouped pending issues, pending reimbursement."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from scripts.invoice_fetch.db import InvoiceDB
from scripts.invoice_fetch.followup_state import (
    format_currency_totals,
    format_failure_item,
    group_pending_failures,
    pending_reimbursement_headline,
    pending_reimbursement_month_lines,
    reimbursement_history_entry_text,
    sync_history_entry_text,
    sync_reminder_state,
)
from scripts.invoice_fetch.migrations import LATEST_SCHEMA_VERSION, validate_latest_schema


def _seed_invoice(db: InvoiceDB, number: str, amount: str, *, date: str = "2026-12-01",
                  status: str = "approved", currency: str = "CNY", **extra) -> int:
    record = {
        "invoice_number": number,
        "total_amount": amount,
        "currency": currency,
        "invoice_date": date,
        "expense_date": date,
        "seller_name": "Synthetic Seller",
        "record_role": "invoice",
        "review_status": status,
    }
    record.update(extra)
    row_id = db.insert_invoice(record)
    assert row_id is not None
    return int(row_id)


class FollowupStateTests(unittest.TestCase):
    def test_sync_history_copy_and_stale_reminder(self):
        now = datetime(2026, 12, 18, 9, 0, 0)
        recent = {
            "status": "success",
            "synced_at": "2026-12-10 10:20:30",
            "new_count": 3,
        }
        self.assertIn("上次同步 2026-12-10 10:20 · 新增 3 张", sync_history_entry_text("QQ", recent))
        self.assertFalse(sync_reminder_state(recent, now=now)["show"])

        old = {
            "status": "success",
            "synced_at": "2026-11-01 08:00:00",
            "last_success_at": "2026-11-01 08:00:00",
            "new_count": 1,
        }
        state = sync_reminder_state(old, now=now)
        self.assertTrue(state["show"])
        self.assertEqual(state["kind"], "stale")
        self.assertGreaterEqual(state["days"], 14)
        self.assertIn("建议立即同步", state["message"])

        never = sync_reminder_state(None, now=now)
        self.assertTrue(never["show"])
        self.assertEqual(never["kind"], "never")

        unsupported = {"status": "unsupported", "failure_code": "oauth_required"}
        self.assertFalse(sync_reminder_state(unsupported, now=now)["show"])
        self.assertFalse(sync_reminder_state(None, now=now, account_outlook=True)["show"])
        self.assertIn("暂不支持 OAuth2", sync_history_entry_text("Outlook", unsupported))

        auth_failed = {
            "status": "failed",
            "failure_code": "auth_failed",
            "synced_at": "2026-12-17 08:00:00",
        }
        self.assertFalse(sync_reminder_state(auth_failed, now=now)["show"])

    def test_failure_groups_are_ordered_and_retryability_is_explicit(self):
        groups = group_pending_failures([
            {"source": "email", "mailbox_key": "qq@example.com", "uid": 9,
             "reason_code": "download_failed", "summary": "timeout"},
            {"source": "account", "mailbox_key": "qq@example.com", "uid": None,
             "reason_code": "auth_failed", "summary": "credential missing"},
            {"source": "email", "mailbox_key": "qq@example.com", "uid": 10,
             "reason_code": "link_expired", "summary": "expired"},
            {"source": "email", "mailbox_key": "qq@example.com", "uid": 11,
             "reason_code": "parse_failed", "summary": "bad pdf"},
        ])
        self.assertEqual(
            [group["code"] for group in groups],
            ["auth", "link_expired", "download_failed", "parse_failed"],
        )
        by_code = {group["code"]: group for group in groups}
        self.assertEqual(by_code["auth"]["label"], "授权失效")
        self.assertFalse(by_code["auth"]["retryable"])
        self.assertEqual(by_code["auth"]["mailbox_keys"], [])
        self.assertTrue(by_code["download_failed"]["retryable"])
        self.assertEqual(by_code["download_failed"]["mailbox_keys"], ["qq@example.com"])
        self.assertEqual(by_code["link_expired"]["label"], "链接过期")
        text = format_failure_item(
            by_code["download_failed"]["items"][0],
            account_names={"qq@example.com": "QQ 邮箱"},
        )
        self.assertIn("QQ 邮箱", text)
        self.assertIn("timeout", text)

    def test_pending_reimbursement_summary_keeps_currencies_and_months_separate(self):
        summary = {
            "count": 3,
            "totals": {"CNY": Decimal("12.50"), "USD": Decimal("4.00")},
            "months": [
                {"month": "2026-12", "count": 2, "totals": {"CNY": Decimal("12.50"), "USD": Decimal("4.00")}},
                {"month": "2026-11", "count": 1, "totals": {"CNY": Decimal("3.00")}},
            ],
        }
        self.assertEqual(pending_reimbursement_headline(summary), "待报销 3 张 · ¥12.50 / USD 4.00")
        self.assertEqual(format_currency_totals({}), "¥0.00")
        lines = pending_reimbursement_month_lines(summary)
        self.assertEqual(lines[0], "2026-12：2 张 · ¥12.50 / USD 4.00")
        self.assertEqual(lines[1], "2026-11：1 张 · ¥3.00")

        entry = reimbursement_history_entry_text({
            "name": "12 月报销",
            "reimbursed_at": "2026-12-18 12:30:00",
            "item_count": 2,
            "totals": {"CNY": Decimal("20.00")},
        })
        self.assertIn("2026-12-18 12:30", entry)
        self.assertIn("12 月报销", entry)
        self.assertIn("2 张", entry)
        self.assertIn("¥20.00", entry)


class SyncHistoryDatabaseTests(unittest.TestCase):
    def test_v16_migration_is_idempotent_from_v15_and_validates_contract(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "v15-to-v16.db"
            with InvoiceDB(db_path) as db:
                self.assertEqual(
                    db._conn.execute("PRAGMA user_version").fetchone()[0],
                    LATEST_SCHEMA_VERSION,
                )
                # Simulate an existing V15 database without the V16 table/index.
                db._conn.execute("DROP TABLE mailbox_sync_history")
                db._conn.execute("PRAGMA user_version = 15")
                db._conn.commit()
            with InvoiceDB(db_path) as migrated:
                self.assertEqual(
                    migrated._conn.execute("PRAGMA user_version").fetchone()[0],
                    16,
                )
                validate_latest_schema(migrated._conn)
                migrated.record_mailbox_sync("qq@example.com", status="success")
                self.assertEqual(
                    migrated.get_latest_mailbox_sync_history("qq@example.com")["status"],
                    "success",
                )
            with closing(sqlite3.connect(db_path)) as conn:
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(conn)
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 16)

    def test_v16_history_round_trip_prunes_old_rows_and_tracks_last_success(self):
        with tempfile.TemporaryDirectory() as td:
            with InvoiceDB(Path(td) / "history.db") as db:
                self.assertEqual(
                    db._conn.execute("PRAGMA user_version").fetchone()[0],
                    LATEST_SCHEMA_VERSION,
                )
                validate_latest_schema(db._conn)
                for index in range(55):
                    db.record_mailbox_sync(
                        "QQ@Example.com",
                        status="success",
                        synced_at=f"2026-12-{(index % 28) + 1:02d} 10:00:00",
                        scanned=index + 1,
                        new_count=index % 3,
                    )
                self.assertEqual(len(db.get_mailbox_sync_history("QQ@Example.com", limit=100)), 50)
                failed_id = db.record_mailbox_sync(
                    "QQ@Example.com",
                    status="failed",
                    synced_at="2026-12-18 11:00:00",
                    failure_code="connection_failed",
                    failure_summary="synthetic timeout",
                )
                latest = db.get_latest_mailbox_sync_history("QQ@Example.com")
                self.assertEqual(latest["id"], failed_id)
                self.assertEqual(latest["status"], "failed")
                self.assertTrue(latest["last_success_at"])
                all_latest = db.get_latest_mailbox_sync_history()
                self.assertEqual(all_latest["QQ@Example.com"]["id"], failed_id)

    def test_pending_failures_combine_account_and_email_entries_without_unsupported(self):
        with tempfile.TemporaryDirectory() as td:
            with InvoiceDB(Path(td) / "issues.db") as db:
                db.record_mailbox_sync(
                    "broken@example.com",
                    status="failed",
                    failure_code="auth_failed",
                    failure_summary="bad credential",
                )
                db.record_mailbox_sync(
                    "connect@example.com",
                    status="failed",
                    failure_code="connection_failed",
                    failure_summary="timeout",
                )
                db.record_mailbox_sync(
                    "outlook@example.com",
                    status="unsupported",
                    failure_code="oauth_required",
                    failure_summary="OAuth2 only",
                )
                db.record_email_download_failure("qq@example.com", 101, "download_failed", "network reset")
                db.record_email_download_failure("qq@example.com", 102, "parse_failed", "bad pdf")
                db.record_email_download_failure("qq@example.com", 103, "link_expired", "expired link")
                db.record_email_download_failure("qq@example.com", 104, "no_candidate_link", "no link")

                entries = db.list_pending_failures()
                groups = {group["code"]: group for group in group_pending_failures(entries)}
                self.assertEqual(groups["auth"]["count"], 1)
                self.assertFalse(groups["auth"]["retryable"])
                self.assertEqual(groups["connection"]["count"], 1)
                self.assertTrue(groups["connection"]["retryable"])
                self.assertEqual(groups["download_failed"]["count"], 1)
                self.assertEqual(groups["parse_failed"]["count"], 1)
                self.assertEqual(groups["link_expired"]["count"], 1)
                self.assertEqual(groups["no_candidate_link"]["count"], 1)
                self.assertNotIn("outlook@example.com", {
                    entry["mailbox_key"] for entry in entries
                })

                # A later successful scan clears that account's account-level failure.
                db.record_mailbox_sync("connect@example.com", status="success")
                refreshed = db.list_pending_failures()
                self.assertFalse(any(
                    entry["source"] == "account" and entry["mailbox_key"] == "connect@example.com"
                    for entry in refreshed
                ))


class PendingReimbursementDatabaseTests(unittest.TestCase):
    def test_pending_pool_respects_status_role_group_and_reimbursement_filters(self):
        with tempfile.TemporaryDirectory() as td:
            with InvoiceDB(Path(td) / "pending.db") as db:
                pending_cny_1 = _seed_invoice(db, "PENDING-CNY-1", "10.00", date="2026-12-03")
                pending_cny_2 = _seed_invoice(db, "PENDING-CNY-2", "2.50", date="2026-12-04")
                pending_usd = _seed_invoice(
                    db, "PENDING-USD", "4.00", date="2026-11-15", currency="USD",
                )
                pending_unknown_date = _seed_invoice(db, "PENDING-UNDATED", "1.00", date="")

                excluded = []
                excluded.append(_seed_invoice(db, "EXCLUDED-TO-REVIEW", "20.00", status="to_review"))
                excluded.append(_seed_invoice(db, "EXCLUDED-IGNORED", "20.00", status="ignored"))
                excluded.append(_seed_invoice(db, "EXCLUDED-ERROR", "20.00", status="error"))
                deleted_id = _seed_invoice(db, "EXCLUDED-DELETED", "20.00")
                self.assertTrue(db.soft_delete_invoice(deleted_id))
                excluded.append(deleted_id)
                excluded.append(_seed_invoice(
                    db, "EXCLUDED-EVIDENCE-ROLE", "20.00",
                    record_role="evidence", invoice_type="证明材料",
                ))
                excluded.append(_seed_invoice(
                    db, "EXCLUDED-EVIDENCE-TYPE", "20.00",
                    invoice_type="待关联证明材料",
                ))
                reimbursed_id = _seed_invoice(db, "EXCLUDED-REIMBURSED", "20.00")
                db._conn.execute(
                    "UPDATE invoices SET reimbursed_at='2026-12-01 09:00:00', reimbursed_group_id=99 "
                    "WHERE id=?",
                    (reimbursed_id,),
                )
                db._conn.commit()

                draft_claim = db.create_claim_group("Draft")
                exported_claim = db.create_claim_group("Exported")
                reimbursed_claim = db.create_claim_group("Reimbursed")
                db._conn.execute("UPDATE claim_groups SET status='exported' WHERE id=?", (exported_claim,))
                db._conn.execute("UPDATE claim_groups SET status='reimbursed' WHERE id=?", (reimbursed_claim,))
                db._conn.commit()
                for claim_id, number in (
                    (draft_claim, "EXCLUDED-DRAFT-GROUP"),
                    (exported_claim, "EXCLUDED-EXPORTED-GROUP"),
                    (reimbursed_claim, "EXCLUDED-REIMBURSED-GROUP"),
                ):
                    invoice_id = _seed_invoice(db, number, "20.00")
                    cursor = db._conn.execute(
                        "INSERT INTO claim_group_items (claim_id, invoice_id) VALUES (?, ?)",
                        (claim_id, invoice_id),
                    )
                    self.assertIsNotNone(cursor.lastrowid)
                db._conn.commit()

                # A relation to a non-valid claim status does not remove the invoice
                # from the pending pool.
                invalid_claim = db._conn.execute(
                    "INSERT INTO claim_groups (name, status) VALUES ('Void', 'void')"
                ).lastrowid
                invalid_linked = _seed_invoice(db, "PENDING-INVALID-GROUP", "6.00", date="2026-12-05")
                db._conn.execute(
                    "INSERT INTO claim_group_items (claim_id, invoice_id) VALUES (?, ?)",
                    (invalid_claim, invalid_linked),
                )
                db._conn.commit()

                rows = db.list_pending_reimbursement_invoices()
                self.assertEqual(
                    {int(row["id"]) for row in rows},
                    {pending_cny_1, pending_cny_2, pending_usd, pending_unknown_date, invalid_linked},
                )
                summary = db.get_pending_reimbursement_summary()
                self.assertEqual(summary["count"], 5)
                self.assertEqual(summary["totals"]["CNY"], Decimal("19.50"))
                self.assertEqual(summary["totals"]["USD"], Decimal("4.00"))
                self.assertEqual(summary["months"][0]["month"], "2026-12")
                self.assertEqual(summary["months"][0]["count"], 3)
                self.assertEqual(summary["months"][-1]["month"], "未识别日期")
                self.assertTrue(all(row["id"] not in excluded for row in rows))

    def test_group_export_and_reimburse_remove_from_pool_and_keep_history(self):
        with tempfile.TemporaryDirectory() as td:
            with InvoiceDB(Path(td) / "flow.db") as db:
                first = _seed_invoice(db, "FLOW-1", "12.50")
                second = _seed_invoice(db, "FLOW-2", "7.50")
                remaining = _seed_invoice(db, "FLOW-REMAIN", "3.00")
                claim_id = db.create_claim_group("本期报销")
                self.assertTrue(db.add_invoice_to_claim(claim_id, first))
                self.assertTrue(db.add_invoice_to_claim(claim_id, second))
                pending_ids = {int(row["id"]) for row in db.list_pending_reimbursement_invoices()}
                self.assertEqual(pending_ids, {remaining})

                run_id = db.add_export_run(
                    claim_id,
                    "exports/synthetic",
                    "generic_excel",
                    2,
                    invoice_ids=(first, second),
                    expected_member_ids=(first, second),
                )
                self.assertEqual(db.get_claim_group(claim_id)["status"], "exported")
                self.assertEqual(
                    {int(row["id"]) for row in db.list_pending_reimbursement_invoices()},
                    {remaining},
                )
                self.assertTrue(db.mark_claim_reimbursed(claim_id, run_id))
                self.assertEqual(db.get_claim_group(claim_id)["status"], "reimbursed")
                self.assertEqual(
                    {int(row["id"]) for row in db.list_pending_reimbursement_invoices()},
                    {remaining},
                )
                history = db.list_reimbursed_claim_history()
                self.assertEqual(len(history), 1)
                self.assertEqual(history[0]["id"], claim_id)
                self.assertEqual(history[0]["item_count"], 2)
                self.assertEqual(history[0]["totals"]["CNY"], Decimal("20.00"))


class SyncServiceHistoryTests(unittest.TestCase):
    def _write_config(self, path: Path, accounts: list[dict]) -> None:
        path.write_text(json.dumps({
            "email_accounts": accounts,
            "ai": {"provider": "none"},
            "categories": {},
        }), encoding="utf-8")

    def test_scan_persists_per_account_success_partial_and_unsupported(self):
        from scripts.invoice_fetch.services import scan_email_and_download

        class FakeFetcher:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def scan_headers(self, **kwargs):
                return [{
                    "uid": 701,
                    "subject": "电子发票 synthetic",
                    "sender": "billing@example.com",
                    "date": "2026-12-18",
                }]

        def fake_classify(db, ai_cfg, no_ai, mailbox_key=None):
            db.classify_email(701, True, by="test", reason="synthetic", mailbox_key=mailbox_key)
            return {}

        def fake_handle_pending_email(**kwargs):
            row = kwargs["row"]
            kwargs["db"].insert_invoice({
                "invoice_number": "SYNC-NEW-1",
                "invoice_date": "2026-12-18",
                "total_amount": "18.00",
                "seller_name": "Synthetic Seller",
                "parse_success": True,
                "mail_uid": row["uid"],
                "mailbox_key": row["mailbox_key"],
            })
            from scripts.invoice_fetch.services import PendingEmailResult
            return PendingEmailResult("recorded")

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "sync-history.db"
            config_file = Path(td) / "config.json"
            self._write_config(config_file, [
                {
                    "name": "Outlook",
                    "provider": "outlook",
                    "address": "outlook@outlook.com",
                    "mailbox_key": "outlook@outlook.com",
                    "enabled": True,
                    "imap": {"server": "outlook.office365.com", "port": 993, "ssl": True},
                },
                {
                    "name": "QQ",
                    "provider": "qq",
                    "address": "qq@qq.com",
                    "mailbox_key": "qq@qq.com",
                    "enabled": True,
                    "imap": {"server": "imap.qq.com", "port": 993, "ssl": True},
                },
            ])
            auth_addresses = []

            def fake_auth(address):
                auth_addresses.append(address)
                return "synthetic-code"

            with patch("scripts.invoice_fetch.services.get_auth_code", side_effect=fake_auth), \
                 patch("scripts.invoice_fetch.services.MailFetcher", FakeFetcher), \
                 patch("scripts.invoice_fetch.services._run_classify", side_effect=fake_classify), \
                 patch(
                     "scripts.invoice_fetch.services._handle_pending_email",
                     side_effect=fake_handle_pending_email,
                 ):
                result = scan_email_and_download(db_path, config_path=config_file)

            self.assertEqual(auth_addresses, ["qq@qq.com"])
            self.assertEqual(result["accounts_total"], 1)
            self.assertEqual(result["accounts_success"], 1)
            self.assertEqual(result["accounts_unsupported"], 1)
            by_key = {row["mailbox_key"]: row for row in result["account_results"]}
            self.assertEqual(by_key["outlook@outlook.com"]["status"], "unsupported")
            self.assertEqual(by_key["qq@qq.com"]["status"], "success")
            self.assertEqual(by_key["qq@qq.com"]["new_count"], 1)
            with InvoiceDB(db_path) as db:
                latest = db.get_latest_mailbox_sync_history()
                self.assertEqual(latest["outlook@outlook.com"]["status"], "unsupported")
                self.assertEqual(latest["qq@qq.com"]["status"], "success")
                self.assertEqual(latest["qq@qq.com"]["new_count"], 1)
                self.assertEqual(latest["qq@qq.com"]["scanned"], 1)
                self.assertFalse(any(
                    entry["mailbox_key"] == "outlook@outlook.com"
                    for entry in db.list_pending_failures()
                ))

    def test_scan_persists_partial_result_and_groupable_email_failure(self):
        from scripts.invoice_fetch.services import scan_email_and_download
        from scripts.invoice_fetch.services import PendingEmailResult

        class FakeFetcher:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "partial.db"
            config_file = Path(td) / "config.json"
            self._write_config(config_file, [{
                "name": "QQ",
                "provider": "qq",
                "address": "qq@qq.com",
                "mailbox_key": "qq@qq.com",
                "enabled": True,
                "imap": {"server": "imap.qq.com", "port": 993, "ssl": True},
            }])
            with InvoiceDB(db_path) as db:
                db.upsert_email(801, "电子发票", "billing@example.com", "2026-12-18", mailbox_key="qq@qq.com")
                db.classify_email(801, True, by="test", reason="synthetic", mailbox_key="qq@qq.com")

            with patch("scripts.invoice_fetch.services.get_auth_code", return_value="code"), \
                 patch("scripts.invoice_fetch.services.MailFetcher", FakeFetcher), \
                 patch(
                     "scripts.invoice_fetch.services._handle_pending_email",
                     return_value=PendingEmailResult("parse_failed"),
                 ):
                result = scan_email_and_download(
                    db_path, config_path=config_file, download_only=True,
                )

            self.assertEqual(result["parse_failed"], 1)
            with InvoiceDB(db_path) as db:
                latest = db.get_latest_mailbox_sync_history("qq@qq.com")
                self.assertEqual(latest["status"], "partial")
                self.assertEqual(latest["failed"], 1)
                groups = group_pending_failures(db.list_pending_failures())
                self.assertEqual([group["code"] for group in groups], ["parse_failed"])
                self.assertTrue(groups[0]["retryable"])

    def test_missing_credential_records_auth_failure_group_and_still_raises(self):
        from scripts.invoice_fetch.services import scan_email_and_download

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "auth.db"
            config_file = Path(td) / "config.json"
            self._write_config(config_file, [{
                "name": "QQ",
                "provider": "qq",
                "address": "qq@qq.com",
                "mailbox_key": "qq@qq.com",
                "enabled": True,
                "imap": {"server": "imap.qq.com", "port": 993, "ssl": True},
            }])
            with patch(
                "scripts.invoice_fetch.services.get_auth_code",
                side_effect=SystemExit("missing auth"),
            ):
                with self.assertRaises(ValueError) as caught:
                    scan_email_and_download(db_path, config_path=config_file)
                self.assertIn("未配置邮箱授权码", str(caught.exception))
            with InvoiceDB(db_path) as db:
                latest = db.get_latest_mailbox_sync_history("qq@qq.com")
                self.assertEqual(latest["status"], "failed")
                self.assertEqual(latest["failure_code"], "auth_failed")
                groups = group_pending_failures(db.list_pending_failures())
                self.assertEqual(groups[0]["code"], "auth")
                self.assertFalse(groups[0]["retryable"])

    def test_retry_failed_resets_pending_email_and_clears_failure_on_success(self):
        from scripts.invoice_fetch.services import scan_email_and_download
        from scripts.invoice_fetch.services import PendingEmailResult

        class FakeFetcher:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        handled = []

        def fake_handle(**kwargs):
            handled.append(kwargs["row"]["uid"])
            return PendingEmailResult("duplicate")

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "retry.db"
            config_file = Path(td) / "config.json"
            self._write_config(config_file, [{
                "name": "QQ",
                "provider": "qq",
                "address": "qq@qq.com",
                "mailbox_key": "qq@qq.com",
                "enabled": True,
                "imap": {"server": "imap.qq.com", "port": 993, "ssl": True},
            }])
            with InvoiceDB(db_path) as db:
                db.upsert_email(901, "电子发票", "billing@example.com", "2026-12-18", mailbox_key="qq@qq.com")
                db.classify_email(901, True, by="test", reason="synthetic", mailbox_key="qq@qq.com")
                db.mark_downloaded(901, mailbox_key="qq@qq.com")
                db.record_email_download_failure("qq@qq.com", 901, "download_failed", "timeout")
                self.assertEqual(len(db.get_invoice_emails_to_download("qq@qq.com")), 0)

            with patch("scripts.invoice_fetch.services.get_auth_code", return_value="code"), \
                 patch("scripts.invoice_fetch.services.MailFetcher", FakeFetcher), \
                 patch(
                     "scripts.invoice_fetch.services._handle_pending_email",
                     side_effect=fake_handle,
                 ):
                result = scan_email_and_download(
                    db_path,
                    config_path=config_file,
                    download_only=True,
                    retry_failed=True,
                )

            self.assertEqual(handled, [901])
            self.assertEqual(result["duplicates"], 1)
            with InvoiceDB(db_path) as db:
                self.assertEqual(db.list_email_download_failures("qq@qq.com"), [])
                self.assertEqual(db.get_latest_mailbox_sync_history("qq@qq.com")["status"], "success")

    def test_worker_passes_retry_failed_to_service(self):
        from scripts.invoice_fetch.gui.workers import EmailScanWorker

        worker = EmailScanWorker(Path("unused.db"), selected_keys=["qq@qq.com"], retry_failed=True)
        captured = []
        finished = []

        def fake_scan(**kwargs):
            captured.append(kwargs)
            return {"cancelled": False}

        worker.finished.connect(finished.append)
        with patch("scripts.invoice_fetch.services.scan_email_and_download", side_effect=fake_scan):
            worker.run()
        self.assertTrue(captured)
        self.assertEqual(captured[0]["retry_failed"], True)
        self.assertEqual(captured[0]["selected_keys"], ["qq@qq.com"])
        self.assertEqual(len(finished), 1)


class FollowupGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _config(self) -> dict:
        return {
            "email_accounts": [
                {
                    "name": "QQ 邮箱",
                    "enabled": True,
                    "is_default": True,
                    "provider": "qq",
                    "address": "qq@qq.com",
                    "username": "qq@qq.com",
                    "imap": {"server": "imap.qq.com", "port": 993, "ssl": True},
                    "search": {"folder": "INBOX", "months_back": 3},
                    "mailbox_key": "qq@qq.com",
                },
                {
                    "name": "Outlook 邮箱",
                    "enabled": True,
                    "is_default": False,
                    "provider": "outlook",
                    "address": "outlook@outlook.com",
                    "username": "outlook@outlook.com",
                    "imap": {"server": "outlook.office365.com", "port": 993, "ssl": True},
                    "search": {"folder": "INBOX", "months_back": 3},
                    "mailbox_key": "outlook@outlook.com",
                },
                {
                    "name": "其他邮箱",
                    "enabled": True,
                    "is_default": False,
                    "provider": "custom",
                    "address": "other@example.com",
                    "username": "other@example.com",
                    "imap": {"server": "imap.example.com", "port": 993, "ssl": True},
                    "search": {"folder": "INBOX", "months_back": 3},
                    "mailbox_key": "other@example.com",
                },
            ],
            "reimbursement": {},
            "categories": {},
            "ai": {"provider": "none"},
        }

    def _pump(self, count: int = 12) -> None:
        for _ in range(count):
            self.app.processEvents()

    def _close_window(self, window) -> None:
        try:
            window.close()
        finally:
            try:
                window.deleteLater()
            except RuntimeError:
                pass
        self._pump(6)

    def test_dashboard_sync_status_stale_reminder_and_grouped_pending_retry(self):
        from PySide6.QtWidgets import QLabel
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp
        from scripts.invoice_fetch.gui.pending_issues import PendingIssuesDialog

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "followup-gui.db"
            old_stamp = (datetime.now() - timedelta(days=20)).strftime("%Y-%m-%d %H:%M:%S")
            with InvoiceDB(db_path) as db:
                db.record_mailbox_sync(
                    "qq@qq.com",
                    status="success",
                    synced_at=old_stamp,
                    scanned=5,
                    new_count=2,
                )
                db.record_mailbox_sync(
                    "outlook@outlook.com",
                    status="unsupported",
                    failure_code="oauth_required",
                )
                db.record_mailbox_sync(
                    "other@example.com",
                    status="failed",
                    failure_code="auth_failed",
                    failure_summary="synthetic credential expired",
                )
                db.record_email_download_failure(
                    "qq@qq.com", 77, "download_failed", "synthetic timeout",
                )
            cfg = self._config()
            with patch("scripts.invoice_fetch.config.load_config_safe", return_value=cfg), \
                 patch("scripts.invoice_fetch.gui.app.load_config_safe", return_value=cfg):
                window = InvoiceReviewApp(db_path, splash=None)
                try:
                    window._deferred_init()
                    window.show()
                    window.resize(1400, 900)
                    window._switch_main_page("overview")
                    self._pump(20)

                    sync_text = window.lbl_hci_sync_history.text()
                    self.assertIn("上次同步", sync_text)
                    self.assertIn("新增 2 张", sync_text)
                    self.assertIn("暂不支持 OAuth2", sync_text)
                    self.assertIn("其他邮箱：上次同步", sync_text)
                    outlook_line = next(
                        line for line in sync_text.splitlines() if "Outlook 邮箱" in line
                    )
                    self.assertNotIn("成功", outlook_line)

                    self.assertTrue(window.overview_sync_reminder.isVisible())
                    self.assertIn("天", window.lbl_hci_sync_reminder.text())
                    window._scan_email_clicked = Mock()
                    window.btn_hci_sync_reminder_now.click()
                    self._pump(4)
                    window._scan_email_clicked.assert_called_once()
                    reminder_call = window._scan_email_clicked.call_args
                    self.assertEqual(reminder_call.kwargs["selected_keys"], ["qq@qq.com"])
                    self.assertNotIn("outlook@outlook.com", reminder_call.kwargs["selected_keys"])

                    window.btn_hci_sync_reminder_dismiss.click()
                    self._pump(4)
                    self.assertFalse(window.overview_sync_reminder.isVisible())
                    window._refresh_sync_status_ui()
                    self.assertFalse(window.overview_sync_reminder.isVisible())

                    window._switch_main_page("imports")
                    self._pump(20)
                    card_labels = [
                        label.text()
                        for label in window.import_mail_accounts_card.findChildren(QLabel)
                    ]
                    self.assertTrue(any("上次同步" in text and "新增 2 张" in text for text in card_labels))
                    self.assertTrue(window.import_pending_issues_panel.isVisible())
                    self.assertEqual(window.lbl_import_pending_title.text(), "待处理 2 项")
                    summary = window.lbl_import_pending_summary.text()
                    self.assertIn("授权失效 1", summary)
                    self.assertIn("下载失败 1", summary)
                    self.assertTrue(window.btn_import_retry_pending.isVisible())
                    self.assertEqual(window.btn_import_retry_pending.text(), "一键重试失败项")
                    self.assertTrue(window.btn_import_reauth_pending.isVisible())

                    window._scan_email_clicked = Mock()
                    window.btn_import_retry_pending.click()
                    self._pump(4)
                    window._scan_email_clicked.assert_called_once()
                    retry_call = window._scan_email_clicked.call_args
                    self.assertTrue(retry_call.kwargs["retry_failed"])
                    self.assertEqual(retry_call.kwargs["selected_keys"], ["qq@qq.com"])

                    groups = window._pending_failure_groups()
                    dialog = PendingIssuesDialog(
                        window,
                        groups,
                        account_names=window._pending_failure_account_names(),
                    )
                    try:
                        self.assertIn("共 2 项待处理", dialog.lbl_summary.text())
                        self.assertFalse(dialog.btn_retry.isHidden())
                        self.assertFalse(dialog.btn_reauth.isHidden())
                    finally:
                        dialog.close()
                        dialog.deleteLater()
                finally:
                    self._close_window(window)

    def test_dashboard_pending_reimbursement_months_create_period_claim_and_history(self):
        from scripts.invoice_fetch.gui.app import InvoiceReviewApp

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "reimbursement-gui.db"
            with InvoiceDB(db_path) as db:
                cny1 = _seed_invoice(db, "RMB-1", "12.50", date="2026-12-01")
                usd = _seed_invoice(
                    db, "USD-1", "4.00", date="2026-12-02", currency="USD",
                )
                cny2 = _seed_invoice(db, "RMB-2", "3.00", date="2026-11-15")
                _seed_invoice(db, "PENDING-REVIEW", "99.00", status="to_review")
                already_grouped = db.create_claim_group("Existing")
                grouped_invoice = _seed_invoice(db, "GROUPED-1", "50.00")
                db.add_invoice_to_claim(already_grouped, grouped_invoice)
                evidence_id = _seed_invoice(
                    db, "EVIDENCE-ROLE", "20.00",
                    record_role="evidence", invoice_type="证明材料",
                )
            cfg = {
                "email_accounts": [],
                "reimbursement": {},
                "categories": {},
                "ai": {"provider": "none"},
            }
            with patch("scripts.invoice_fetch.config.load_config_safe", return_value=cfg), \
                 patch("scripts.invoice_fetch.gui.app.load_config_safe", return_value=cfg):
                window = InvoiceReviewApp(db_path, splash=None)
                try:
                    window._deferred_init()
                    window.show()
                    window.resize(1400, 900)
                    window._switch_main_page("overview")
                    self._pump(20)

                    self.assertEqual(
                        window.lbl_overview_pending_reimbursement.text(),
                        "待报销 3 张 · ¥15.50 / USD 4.00",
                    )
                    self.assertTrue(window.btn_hci_create_period_claim.isEnabled())
                    self.assertFalse(window.lbl_overview_pending_months.isVisible())
                    window.btn_overview_pending_months.click()
                    self._pump(4)
                    self.assertTrue(window.lbl_overview_pending_months.isVisible())
                    months_text = window.lbl_overview_pending_months.text()
                    self.assertIn("2026-12：2 张 · ¥12.50 / USD 4.00", months_text)
                    self.assertIn("2026-11：1 张 · ¥3.00", months_text)
                    self.assertEqual(
                        window.hci_dashboard_task_cards.keys(),
                        {"to_review", "missing_evidence", "buyer_mismatch", "parse_error"},
                    )

                    claim_id = window._create_period_reimbursement_claim("2026-12 本期报销")
                    self.assertIsNotNone(claim_id)
                    self._pump(20)
                    self.assertEqual(window._current_page_key(), "export")
                    claim = window.db.get_claim_group(claim_id)
                    self.assertEqual(claim["name"], "2026-12 本期报销")
                    self.assertEqual(claim["status"], "draft")
                    grouped = {int(row["id"]) for row in window.db.get_claim_invoices(claim_id)}
                    self.assertEqual(grouped, {cny1, usd, cny2})
                    self.assertNotIn(grouped_invoice, grouped)
                    self.assertNotIn(evidence_id, grouped)
                    self.assertEqual(
                        window.db.get_pending_reimbursement_summary()["count"],
                        0,
                    )

                    window._switch_main_page("overview")
                    self._pump(15)
                    self.assertEqual(
                        window.lbl_overview_pending_reimbursement.text(),
                        "待报销 0 张 · ¥0.00",
                    )
                    self.assertFalse(window.btn_hci_create_period_claim.isEnabled())

                    run_id = window.db.add_export_run(
                        claim_id,
                        "exports/synthetic",
                        "generic_excel",
                        3,
                        invoice_ids=(cny1, usd, cny2),
                        expected_member_ids=(cny1, usd, cny2),
                    )
                    self.assertTrue(window.db.mark_claim_reimbursed(claim_id, run_id))
                    window._refresh_overview_page()
                    self._pump(15)
                    self.assertIn("待报销 0 张", window.lbl_overview_pending_reimbursement.text())
                    history_text = window.lbl_overview_reimbursed_history.text()
                    self.assertIn("2026-12 本期报销", history_text)
                    self.assertIn("3 张", history_text)
                    self.assertIn("¥15.50 / USD 4.00", history_text)
                    self.assertEqual(window.db.list_reimbursed_claim_history()[0]["id"], claim_id)
                finally:
                    self._close_window(window)


if __name__ == "__main__":
    unittest.main()
