import email
import gc
import json
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from openpyxl import load_workbook

from scripts.invoice_fetch import services as cli
from scripts.invoice_fetch import link_downloader as link_dl
from scripts.invoice_fetch.ai_classifier import AIClassifier
from scripts.invoice_fetch.attachment_handler import Attachment
from scripts.invoice_fetch.attachment_handler import AttachmentHandler
from scripts.invoice_fetch.config import load_config
from scripts.invoice_fetch.db import InvoiceDB
from scripts.invoice_fetch.excel_export import export_excel
from scripts.invoice_fetch.invoice_parser import InvoiceInfo, InvoiceParser
from scripts.invoice_fetch.link_downloader import DownloadedFile, LinkDownloader
from scripts.invoice_fetch.rule_classifier import classify as rule_classify


class FakeDB:
    def __init__(self):
        self.marked = []

    def mark_downloaded(self, uid):
        self.marked.append(uid)


class FakeFetcher:
    def fetch_by_uid(self, uid, folder="INBOX"):
        msg = email.message.EmailMessage()
        msg["Subject"] = "发票"
        msg["From"] = "billing@example.com"
        msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
        return cli.MailMessage(uid=uid, raw_msg=msg)


class NoopLinkDownloader:
    def download_from_email(self, *args, **kwargs):
        return []


class StaticAttachmentHandler:
    def __init__(self, base, attachments):
        self._base = Path(base)
        self._attachments = attachments

    def extract(self, *args, **kwargs):
        return self._attachments


class StaticParser:
    def __init__(self, info):
        self._info = info

    def parse_pdf(self, path):
        return self._info


class MultiLinkDownloader(LinkDownloader):
    def __init__(self):
        super().__init__(tempfile.mkdtemp())

    def _download_url(self, url, mail_uid, idx, date_str, disable_fallback=False, deadline=None):
        return DownloadedFile(
            url=url,
            file_path=f"/tmp/invoice_{idx}.pdf",
            filename=f"invoice_{idx}.pdf",
            size=1024,
            is_invoice=True,
        )


class _FakePdfPage:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text


class _FakePdfDocument:
    def __init__(self, text):
        self.pages = [_FakePdfPage(text)]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakePdfPlumber:
    def __init__(self, text):
        self._text = text

    def open(self, path):
        return _FakePdfDocument(self._text)


class InvoiceWorkflowTests(unittest.TestCase):
    def test_import_local_directory_records_parsed_pdf_without_moving_source(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "train_invoice.pdf"
            src.write_bytes(b"%PDF- local")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="12306",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(count.get("added"), 1)
            self.assertEqual(len(count.get("new_invoice_ids", [])), 1)
            self.assertEqual(count["added"], len(count["new_invoice_ids"]))
            self.assertTrue(src.exists())
            self.assertEqual(rows[0]["invoice_number"], "12345678")
            self.assertEqual(rows[0]["mail_subject"], "本地导入: train_invoice.pdf")
            self.assertTrue((runtime / rows[0]["attachment_path"]).exists())

    def test_import_local_directory_updates_existing_invoice_metadata_on_reimport(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "train_invoice.pdf"
            src.write_bytes(b"%PDF- local")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count1 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="旧销售方",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                )
                # Write different bytes to simulate a different file (different file_hash) with conflicting metadata
                src.write_bytes(b"%PDF- local diff bytes for conflict")
                count2 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="新销售方",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(count1.get("added"), 1)
            self.assertEqual(count2.get("conflicts"), 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["seller_name"], "新销售方")
            self.assertEqual(rows[0]["invoice_type"], "本地导入冲突")
            self.assertEqual(rows[0]["review_status"], "error")
            self.assertEqual(rows[1]["seller_name"], "旧销售方")

    def test_import_local_directory_reuses_runtime_files_without_copying_again(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            runtime = base / "runtime"
            attachments_root = runtime / "attachments"
            invoice_dir = attachments_root / "2026-05-18"
            invoice_dir.mkdir(parents=True)
            src = invoice_dir / "runtime_invoice.pdf"
            src.write_bytes(b"%PDF- runtime")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count1 = cli._import_local_directory(
                    import_dir=attachments_root,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="77777777",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="旧销售方",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=attachments_root,
                )
                # Write different bytes to simulate a different file (different file_hash) with conflicting metadata
                src.write_bytes(b"%PDF- runtime diff bytes for conflict")
                count2 = cli._import_local_directory(
                    import_dir=attachments_root,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="77777777",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="新销售方",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=attachments_root,
                )
                rows = db.get_all_invoices()

            self.assertEqual(count1.get("added"), 1)
            self.assertEqual(count2.get("conflicts"), 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["seller_name"], "新销售方")
            self.assertEqual(rows[0]["invoice_type"], "本地导入冲突")
            self.assertEqual(rows[0]["review_status"], "error")
            self.assertEqual(rows[1]["seller_name"], "旧销售方")
            self.assertEqual(Path(rows[0]["attachment_path"]).as_posix(), "attachments/2026-05-18/runtime_invoice.pdf")
            self.assertEqual(sum(1 for _ in attachments_root.rglob("runtime_invoice*.pdf")), 1)

    def test_import_local_directory_restores_soft_deleted_duplicate_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "train_invoice.pdf"
            src.write_bytes(b"%PDF- local")
            info = InvoiceInfo(
                invoice_number="12345678",
                invoice_code="031002500111",
                invoice_date="2026-05-18",
                total_amount="42.00",
                seller_name="Synthetic Seller",
                buyer_name="Synthetic Buyer",
                invoice_type="电子发票",
                parse_success=True,
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count1 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(info),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                row_id = db.get_all_invoices()[0]["id"]
                self.assertTrue(db.soft_delete_invoice(row_id))

                count2 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(info),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(count1.get("added"), 1)
            self.assertEqual(count2.get("added"), 0)
            self.assertEqual(count2.get("new_invoice_ids"), [])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_number"], "12345678")
            self.assertEqual(rows[0]["is_deleted"], 0)
            self.assertTrue(rows[0]["attachment_path"])

    def test_import_local_directory_does_not_restore_soft_deleted_different_seller_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "train_invoice.pdf"
            src.write_bytes(b"%PDF- local different seller")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                row_id = db.insert_invoice({
                    "invoice_number": "12345678",
                    "invoice_code": "031002500111",
                    "invoice_date": "2026-05-18",
                    "total_amount": "42.00",
                    "seller_name": "Old Synthetic Seller",
                    "buyer_name": "Synthetic Buyer",
                    "invoice_type": "电子发票",
                    "attachment_path": "",
                })
                self.assertTrue(db.soft_delete_invoice(row_id))

                count = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-05-18",
                        total_amount="42.00",
                        seller_name="New Synthetic Seller",
                        buyer_name="Synthetic Buyer",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                visible_rows = db.get_all_invoices()
                all_rows = db.get_all_invoices(include_deleted=True)

            self.assertEqual(count.get("added"), 1)
            self.assertEqual(len(visible_rows), 1)
            self.assertEqual(visible_rows[0]["seller_name"], "New Synthetic Seller")
            deleted_rows = [row for row in all_rows if row["seller_name"] == "Old Synthetic Seller"]
            self.assertEqual(len(deleted_rows), 1)
            self.assertEqual(deleted_rows[0]["is_deleted"], 1)

    def test_import_local_directory_date_only_difference_reviews_existing_invoice(self):
        # Same number, amount and seller; only the invoice date differs and the
        # file bytes differ. The import must stay on the existing invoice's
        # date-difference review path: honest duplicate outcome, no phantom
        # conflict record, no orphaned attachment.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "train_invoice.pdf"

            def parsed_info(invoice_date: str) -> InvoiceInfo:
                return InvoiceInfo(
                    invoice_number="12345678",
                    invoice_code="031002500111",
                    invoice_date=invoice_date,
                    total_amount="42.00",
                    seller_name="12306",
                    invoice_type="电子发票",
                    parse_success=True,
                )

            src.write_bytes(b"%PDF- original bytes")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count1 = cli._import_local_directory(
                    import_dir=import_dir, db=db, parser=StaticParser(parsed_info("2026-05-18")),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                )
                src.write_bytes(b"%PDF- regenerated bytes with a different date")
                count2 = cli._import_local_directory(
                    import_dir=import_dir, db=db, parser=StaticParser(parsed_info("2026-06-20")),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()
                conflict_rows = [r for r in rows if r["invoice_type"] == "本地导入冲突"]
                referenced = {r["attachment_path"] for r in rows if r["attachment_path"]}
                orphan_files = [
                    str(p.relative_to(runtime))
                    for p in (runtime / "attachments").rglob("*")
                    if p.is_file() and str(p.relative_to(runtime)) not in referenced
                ]

            self.assertEqual(count1.get("added"), 1)
            self.assertEqual(count2.get("duplicates"), 1)
            self.assertEqual(count2.get("conflicts"), 0)
            self.assertEqual(count2.get("failed"), 0)
            self.assertEqual(len(rows), 1)
            self.assertEqual(conflict_rows, [])
            # The existing invoice keeps its stored date; the date difference is
            # surfaced through the duplicate outcome flags for review.
            self.assertEqual(rows[0]["invoice_date"], "2026-05-18")
            self.assertEqual(count2["duplicate_outcomes"][0]["duplicate_kind"], "invoice_identity")
            self.assertEqual(
                count2["duplicate_outcomes"][0]["reason_flags"],
                {
                    "invoice_number_match": True,
                    "total_amount_match": True,
                    "seller_name_match": True,
                    "invoice_date_match": False,
                    "file_hash_match": False,
                },
            )
            self.assertEqual(orphan_files, [])

    def test_import_local_directory_evidence_key_holder_is_not_mutated(self):
        # The conflict record reuses the import's uniqueness key. When an
        # evidence/material record owns that key, the import must fail
        # honestly: the evidence row (and its links) stay byte-identical,
        # no phantom duplicate/conflict is claimed, and no orphan remains.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- regenerated file, only the date differs")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                # A material record that carries the import's uniqueness key
                # but stays invisible to the invoice lookups.
                db._conn.execute(
                    "INSERT INTO invoices (record_role, invoice_type, review_status,"
                    " invoice_number, total_amount, seller_name, invoice_date, attachment_path)"
                    " VALUES ('evidence', '证明材料', 'ignored', '12345678', '42.00', '12306',"
                    " '2026-01-01', 'attachments/seed_hidden.pdf')"
                )
                # The newest same-number invoice differs, so the import enters
                # the conflict branch.
                db._conn.execute(
                    "INSERT INTO invoices (invoice_number, total_amount, seller_name,"
                    " invoice_date, invoice_type, review_status, attachment_path)"
                    " VALUES ('12345678', '99.00', '12306', '2026-02-02', '电子发票',"
                    " 'to_review', 'attachments/seed_visible.pdf')"
                )
                db._conn.commit()
                key_holder_id = db._conn.execute(
                    "SELECT id FROM invoices WHERE record_role='evidence'"
                ).fetchone()["id"]
                evidence_before = dict(db._conn.execute(
                    "SELECT * FROM invoices WHERE id = ?", (key_holder_id,)
                ).fetchone())

                count = cli._import_local_directory(
                    import_dir=import_dir, db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-06-20",
                        total_amount="42.00",
                        seller_name="12306",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                    include_desktop_failure_details=True,
                )
                conflict_rows = [
                    r for r in db.get_all_invoices(include_deleted=True)
                    if r["invoice_type"] == "本地导入冲突"
                ]
                evidence_after = dict(db._conn.execute(
                    "SELECT * FROM invoices WHERE id = ?", (key_holder_id,)
                ).fetchone())
                visible_rows = db.get_all_invoices()
                managed_files = [
                    str(p.relative_to(runtime))
                    for p in (runtime / "attachments").rglob("*")
                    if p.is_file() and "local_import" not in p.parts
                ]

            self.assertEqual(count.get("failed"), 1)
            self.assertEqual(count.get("duplicates"), 0)
            self.assertEqual(count.get("conflicts"), 0)
            self.assertEqual(count.get("added"), 0)
            self.assertEqual(count["duplicate_outcomes"], [])
            self.assertEqual(conflict_rows, [])
            # The evidence record is completely untouched: in particular its
            # date was NOT overwritten with the new invoice's date.
            self.assertEqual(evidence_after, evidence_before)
            self.assertEqual(evidence_after["invoice_date"], "2026-01-01")
            # The visible same-number invoice is also untouched.
            self.assertEqual(len(visible_rows), 1)
            self.assertEqual(visible_rows[0]["total_amount"], "99.00")
            self.assertEqual(visible_rows[0]["invoice_date"], "2026-02-02")
            # The failure reason names the evidence-key cause, and the
            # original file in the import folder is preserved for retry.
            self.assertEqual(len(count["failure_details"]), 1)
            self.assertIn("证明材料", count["failure_details"][0]["reason"])
            self.assertTrue(src.exists())
            self.assertEqual(managed_files, [])

    def test_import_local_directory_evidence_only_key_conflict_fails_without_new_invoice(self):
        # Evidence-only conflict: no visible invoice shares the number, so
        # the import takes the normal insert path, hits the UNIQUE key owned
        # by the evidence record, rolls the attachment move back and reports
        # failed. The evidence row stays untouched and no invoice appears.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- evidence only conflict bytes")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db._conn.execute(
                    "INSERT INTO invoices (record_role, invoice_type, review_status,"
                    " invoice_number, total_amount, seller_name, invoice_date, attachment_path)"
                    " VALUES ('evidence', '证明材料', 'ignored', '12345678', '42.00', '12306',"
                    " '2026-01-01', 'attachments/seed_hidden.pdf')"
                )
                db._conn.commit()
                key_holder_id = db._conn.execute(
                    "SELECT id FROM invoices WHERE record_role='evidence'"
                ).fetchone()["id"]
                evidence_before = dict(db._conn.execute(
                    "SELECT * FROM invoices WHERE id = ?", (key_holder_id,)
                ).fetchone())

                count = cli._import_local_directory(
                    import_dir=import_dir, db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="12345678",
                        invoice_code="031002500111",
                        invoice_date="2026-06-20",
                        total_amount="42.00",
                        seller_name="12306",
                        invoice_type="电子发票",
                        parse_success=True,
                    )),
                    categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                    att_dir=runtime / "attachments",
                    include_desktop_failure_details=True,
                )
                evidence_after = dict(db._conn.execute(
                    "SELECT * FROM invoices WHERE id = ?", (key_holder_id,)
                ).fetchone())
                all_rows = [
                    dict(r) for r in db._conn.execute("SELECT * FROM invoices").fetchall()
                ]
                managed_files = [
                    str(p.relative_to(runtime))
                    for p in (runtime / "attachments").rglob("*")
                    if p.is_file() and "local_import" not in p.parts
                ]

            self.assertEqual(count.get("failed"), 1)
            self.assertEqual(count.get("added"), 0)
            self.assertEqual(count.get("duplicates"), 0)
            self.assertEqual(count.get("conflicts"), 0)
            self.assertEqual(evidence_after, evidence_before)
            self.assertEqual(len(all_rows), 1)
            self.assertEqual(all_rows[0]["record_role"], "evidence")
            self.assertEqual(len(count["failure_details"]), 1)
            self.assertIn("唯一键", count["failure_details"][0]["reason"])
            self.assertTrue(src.exists())
            self.assertEqual(managed_files, [])

    def test_import_local_evidence_conflict_preserves_links_and_deleted_evidence(self):
        # The evidence-key guard must also leave relationships untouched:
        # a linked evidence row keeps its invoice_evidence_relations rows,
        # and a soft-deleted evidence row is not restored by the conflict.
        def parsed_info(number: str, invoice_date: str) -> InvoiceInfo:
            return InvoiceInfo(
                invoice_number=number,
                invoice_code="031002500111",
                invoice_date=invoice_date,
                total_amount="42.00",
                seller_name="12306",
                invoice_type="电子发票",
                parse_success=True,
            )

        def seed_visible(db, number: str) -> int:
            db._conn.execute(
                "INSERT INTO invoices (invoice_number, total_amount, seller_name,"
                " invoice_date, invoice_type, review_status, attachment_path)"
                " VALUES (?, '99.00', '12306', '2026-02-02', '电子发票',"
                " 'to_review', 'attachments/seed_visible.pdf')",
                (number,),
            )
            return db._conn.execute(
                "SELECT id FROM invoices WHERE invoice_number = ? AND total_amount = '99.00'",
                (number,),
            ).fetchone()["id"]

        def seed_evidence(db, number: str, *, deleted: bool = False) -> int:
            db._conn.execute(
                "INSERT INTO invoices (record_role, invoice_type, review_status,"
                " invoice_number, total_amount, seller_name, invoice_date, attachment_path, is_deleted)"
                " VALUES ('evidence', '证明材料', 'ignored', ?, '42.00', '12306',"
                " '2026-01-01', 'attachments/seed_hidden.pdf', ?)",
                (number, 1 if deleted else 0),
            )
            return db._conn.execute(
                "SELECT id FROM invoices WHERE record_role = 'evidence' AND invoice_number = ?",
                (number,),
            ).fetchone()["id"]

        def row_snapshot(db, row_id: int) -> dict:
            return dict(db._conn.execute(
                "SELECT * FROM invoices WHERE id = ?", (row_id,)
            ).fetchone())

        def relation_snapshot(db) -> list[dict]:
            return [
                dict(r) for r in db._conn.execute(
                    "SELECT * FROM invoice_evidence_relations ORDER BY invoice_id, evidence_id"
                ).fetchall()
            ]

        with self.subTest(scenario="linked evidence keeps its relations"):
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                runtime = base / "runtime"
                import_dir = base / "local_invoices"
                import_dir.mkdir()
                src = import_dir / "invoice.pdf"
                src.write_bytes(b"%PDF- linked evidence conflict bytes")
                with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                    visible_id = seed_visible(db, "12345678")
                    evidence_id = seed_evidence(db, "12345678")
                    db._conn.commit()
                    self.assertTrue(db.link_evidence_to_invoice(visible_id, evidence_id))
                    relations_before = relation_snapshot(db)
                    self.assertEqual(len(relations_before), 1)
                    evidence_before = row_snapshot(db, evidence_id)
                    visible_before = row_snapshot(db, visible_id)

                    count = cli._import_local_directory(
                        import_dir=import_dir, db=db,
                        parser=StaticParser(parsed_info("12345678", "2026-06-20")),
                        categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                        att_dir=runtime / "attachments",
                        include_desktop_failure_details=True,
                    )
                    evidence_after = row_snapshot(db, evidence_id)
                    visible_after = row_snapshot(db, visible_id)
                    relations_after = relation_snapshot(db)

                self.assertEqual(count.get("failed"), 1)
                self.assertEqual(count.get("duplicates"), 0)
                self.assertEqual(count.get("conflicts"), 0)
                self.assertEqual(relations_after, relations_before)
                self.assertEqual(evidence_after, evidence_before)
                self.assertEqual(visible_after, visible_before)
                self.assertTrue(src.exists())

        with self.subTest(scenario="deleted evidence is not restored"):
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                runtime = base / "runtime"
                import_dir = base / "local_invoices"
                import_dir.mkdir()
                src = import_dir / "invoice.pdf"
                src.write_bytes(b"%PDF- deleted evidence conflict bytes")
                with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                    visible_id = seed_visible(db, "87654321")
                    evidence_id = seed_evidence(db, "87654321", deleted=True)
                    db._conn.commit()
                    relations_before = relation_snapshot(db)
                    evidence_before = row_snapshot(db, evidence_id)
                    self.assertEqual(evidence_before["is_deleted"], 1)

                    count = cli._import_local_directory(
                        import_dir=import_dir, db=db,
                        parser=StaticParser(parsed_info("87654321", "2026-06-20")),
                        categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                        att_dir=runtime / "attachments",
                        include_desktop_failure_details=True,
                    )
                    evidence_after = row_snapshot(db, evidence_id)
                    relations_after = relation_snapshot(db)

                self.assertEqual(count.get("failed"), 1)
                self.assertEqual(count.get("duplicates"), 0)
                self.assertEqual(count.get("conflicts"), 0)
                self.assertEqual(relations_after, relations_before)
                self.assertEqual(evidence_after, evidence_before)
                self.assertEqual(evidence_after["is_deleted"], 1)
                self.assertTrue(src.exists())

    def test_import_local_directory_reports_failed_when_conflict_insert_is_rejected(self):
        # Defense in depth: if the conflict insert is still rejected (for
        # example by a concurrent writer the pre-check could not see), the
        # batch must not claim a stored record and the already-moved
        # attachment must be rolled back instead of orphaned.
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- conflict bytes")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "12345678",
                    "invoice_date": "2026-02-02",
                    "total_amount": "99.00",
                    "seller_name": "12306",
                    "buyer_name": "Synthetic Buyer",
                    "invoice_type": "电子发票",
                })
                with patch.object(InvoiceDB, "insert_invoice", return_value=None):
                    count = cli._import_local_directory(
                        import_dir=import_dir, db=db,
                        parser=StaticParser(InvoiceInfo(
                            invoice_number="12345678",
                            invoice_code="031002500111",
                            invoice_date="2026-06-20",
                            total_amount="42.00",
                            seller_name="12306",
                            invoice_type="电子发票",
                            parse_success=True,
                        )),
                        categories={"transport": {"keywords": ["12306"], "extra_name": ""}},
                        att_dir=runtime / "attachments",
                    )
                conflict_rows = [
                    r for r in db.get_all_invoices(include_deleted=True)
                    if r["invoice_type"] == "本地导入冲突"
                ]
                moved_files = [
                    str(p.relative_to(runtime))
                    for p in (runtime / "attachments").rglob("*")
                    if p.is_file() and "local_import" not in p.parts
                ]

            self.assertEqual(count.get("conflicts"), 0)
            self.assertEqual(count.get("failed"), 1)
            self.assertEqual(count.get("added"), 0)
            self.assertEqual(count.get("new_invoice_ids"), [])
            self.assertEqual(conflict_rows, [])
            # The managed attachment move was undone: nothing is filed under
            # the invoice date directory and the staging copy is back.
            self.assertEqual(moved_files, [])
            self.assertTrue((runtime / "attachments" / "local_import" / "invoice.pdf").exists())

    def test_import_local_directory_skips_duplicate_file_hash_for_unparsed_files(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            (import_dir / "receipt-a.jpg").write_bytes(b"same image bytes")
            (import_dir / "receipt-b.jpg").write_bytes(b"same image bytes")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=InvoiceParser(),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(count.get("added"), 0)
            self.assertEqual(count.get("pending_manual"), 1)
            self.assertEqual(count.get("failed"), 0)
            self.assertEqual(count.get("duplicates"), 1)
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["file_hash"])

    def test_semantic_duplicate_with_different_bytes_keeps_auditable_existing_id(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            (import_dir / "invoice-01.pdf").write_bytes(b"%PDF- first representation")
            (import_dir / "invoice-02.pdf").write_bytes(b"%PDF- second representation")
            info = InvoiceInfo(
                invoice_number="SYN-IDENTITY-001",
                invoice_date="2026-08-22",
                total_amount="42.00",
                seller_name="Synthetic Seller",
                buyer_name="Synthetic Buyer",
                invoice_type="电子发票",
                parse_success=True,
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                stats = cli._import_local_directory(
                    import_dir,
                    db,
                    StaticParser(info),
                    {},
                    runtime / "attachments",
                )

            self.assertEqual(stats["added"], 1)
            self.assertEqual(stats["duplicates"], 1)
            self.assertEqual(len(stats["review_invoice_ids"]), 1)
            self.assertEqual(len(stats["duplicate_outcomes"]), 1)
            outcome = stats["duplicate_outcomes"][0]
            self.assertGreater(outcome["existing_invoice_id"], 0)
            self.assertEqual(outcome["duplicate_kind"], "invoice_identity")
            self.assertEqual(
                outcome["reason_flags"],
                {
                    "invoice_number_match": True,
                    "total_amount_match": True,
                    "seller_name_match": True,
                    "invoice_date_match": True,
                    "file_hash_match": False,
                },
            )

    def test_local_evidence_matching_existing_invoice_attaches_without_new_row(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir()
            evidence = import_dir / "电子票据行程单_05879011.pdf"
            evidence.write_bytes(b"%PDF- synthetic trip evidence")
            info = InvoiceInfo(
                invoice_number="05879011",
                invoice_type="电子票据行程单",
                parse_success=True,
                raw_text="江苏省车辆通行费电子票据行程单 发票号码 05879011",
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "05879011",
                    "invoice_date": "2026-06-01",
                    "total_amount": "30.00",
                    "seller_name": "示例道路服务有限公司",
                    "invoice_type": "电子发票",
                    "review_status": "to_review",
                    "extra_paths": [],
                })
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(info),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()
                updated = db.get_invoice(invoice_id)

            self.assertEqual(stats["added"], 0)
            self.assertEqual(stats["new_invoice_ids"], [])
            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(updated["extra_paths"])
            self.assertEqual(len(extra_paths), 1)
            self.assertTrue((runtime / extra_paths[0]).exists())
            self.assertTrue(updated["has_extra"])
            self.assertFalse(updated["missing_extra"])

    def test_local_unmatched_evidence_is_kept_as_pending_link_record(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir()
            evidence = import_dir / "电子票据行程单_待关联.pdf"
            evidence.write_bytes(b"%PDF- synthetic unmatched evidence")
            info = InvoiceInfo(
                invoice_type="电子票据行程单",
                parse_success=True,
                raw_text="江苏省车辆通行费电子票据行程单 2026-06-01 合计 35 元",
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(info),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(stats["pending_manual"], 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "待关联证明材料")
            self.assertIn(
                "发现疑似证明材料，但没有唯一匹配的主发票，请人工关联",
                rows[0]["parse_note"],
            )
            self.assertIn(rows[0]["review_status"], ("to_review", "error"))

    def test_reimported_evidence_does_not_duplicate_extra_paths(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir()
            evidence = import_dir / "通行费行程单_05879011.pdf"
            evidence.write_bytes(b"%PDF- same synthetic evidence")
            info = InvoiceInfo(
                invoice_number="05879011",
                invoice_type="通行费行程单",
                parse_success=True,
                raw_text="通行费行程单 05879011",
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "05879011",
                    "total_amount": "30.00",
                    "seller_name": "示例道路服务有限公司",
                    "invoice_type": "电子发票",
                    "extra_paths": [],
                })
                first = cli._import_local_directory(
                    import_dir, db, StaticParser(info), {}, runtime / "attachments"
                )
                second = cli._import_local_directory(
                    import_dir, db, StaticParser(info), {}, runtime / "attachments"
                )
                updated = db.get_invoice(invoice_id)

            self.assertEqual(first["added"], 0)
            self.assertEqual(first["new_invoice_ids"], [])
            self.assertEqual(second["duplicates"], 1)
            self.assertEqual(len(json.loads(updated["extra_paths"])), 1)

    def test_standard_electronic_invoice_is_not_treated_as_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            invoice = import_dir / "电子发票_05879012.pdf"
            invoice.write_bytes(b"%PDF- synthetic invoice")
            info = InvoiceInfo(
                invoice_number="05879012",
                invoice_date="2026-06-01",
                total_amount="30.00",
                seller_name="示例科技有限公司",
                invoice_type="增值税电子普通发票",
                parse_success=True,
                raw_text="增值税电子普通发票 发票号码 05879012",
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                stats = cli._import_local_directory(
                    import_dir, db, StaticParser(info), {}, runtime / "attachments"
                )
                rows = db.get_all_invoices()

            self.assertEqual(stats["added"], 1)
            self.assertEqual(len(stats["new_invoice_ids"]), 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "增值税电子普通发票")
            self.assertEqual(json.loads(rows[0]["extra_paths"]), [])

    def test_local_payment_screenshot_filename_attaches_to_existing_invoice(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir()
            screenshot = import_dir / "支付截图_05879013.png"
            screenshot.write_bytes(b"synthetic image bytes")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "05879013",
                    "total_amount": "30.00",
                    "seller_name": "示例科技有限公司",
                    "invoice_type": "电子发票",
                    "extra_paths": [],
                })
                stats = cli._import_local_directory(
                    import_dir, db, InvoiceParser(), {}, runtime / "attachments"
                )
                rows = db.get_all_invoices()
                updated = db.get_invoice(invoice_id)

            self.assertEqual(stats["added"], 0)
            self.assertEqual(stats["new_invoice_ids"], [])
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(json.loads(updated["extra_paths"])), 1)

    def test_import_local_directory_records_unparsed_ofd_as_exception(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir()
            src = import_dir / "invoice.ofd"
            src.write_bytes(b"OFD")
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                count = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(parse_success=False)),
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(count.get("pending_manual"), 1)
            self.assertEqual(count.get("failed"), 0)
            self.assertEqual(rows[0]["parse_success"], 0)
            self.assertIn("OFD", rows[0]["parse_note"])
            self.assertTrue(src.exists())

    def test_attachment_handler_extracts_single_part_pdf_attachment(self):
        msg = email.message.Message()
        msg["Content-Type"] = 'application/pdf; name="invoice.pdf"'
        msg["Content-Disposition"] = 'attachment; filename="invoice.pdf"'
        msg.set_payload(b"%PDF- invoice")

        with tempfile.TemporaryDirectory() as td:
            handler = AttachmentHandler(Path(td))
            attachments = handler.extract(msg, 7, "2026-05-18")

        self.assertEqual(len(attachments), 1)
        self.assertTrue(attachments[0].file_path.endswith("invoice.pdf"))

    def test_attachment_handler_rejects_executable_disguised_as_pdf(self):
        msg = email.message.Message()
        msg["Content-Type"] = 'application/pdf; name="invoice.pdf"'
        msg["Content-Disposition"] = 'attachment; filename="invoice.pdf"'
        msg.set_payload(b"MZ" + b"\x00" * 256)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "out"
            handler = AttachmentHandler(out_dir)
            attachments = handler.extract(msg, 7, "2026-05-18")

            self.assertEqual(attachments, [])
            self.assertEqual(list(out_dir.rglob("*.pdf")), [])

    def test_attachment_handler_unzips_invoice_files_inside_zip(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            zip_path = base / "bundle.zip"
            inner_pdf = b"%PDF- invoice"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("invoice.pdf", inner_pdf)
                zf.writestr("readme.txt", "ignore me")

            msg = email.message.Message()
            msg["Content-Type"] = 'application/zip; name="bundle.zip"'
            msg["Content-Disposition"] = 'attachment; filename="bundle.zip"'
            msg.set_payload(zip_path.read_bytes())

            handler = AttachmentHandler(base / "out")
            attachments = handler.extract(msg, 8, "2026-05-18")
            self.assertEqual(len(attachments), 1)
            self.assertTrue(attachments[0].file_path.endswith(".pdf"))
            self.assertTrue(Path(attachments[0].file_path).exists())

    def test_zip_parent_detail_keyword_does_not_hide_explicit_invoice_member(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            archive = base / "发票明细.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("invoice.pdf", b"%PDF- invoice")
                zf.writestr("行程单.pdf", b"%PDF- itinerary")
                zf.writestr("page1.pdf", b"%PDF- generic page")

            msg = email.message.EmailMessage()
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename=archive.name
            )
            attachments = AttachmentHandler(base / "out").extract(msg, 801, "2026-05-18")

        by_name = {item.original_name: item for item in attachments}
        self.assertTrue(by_name["invoice.pdf"].is_invoice)
        self.assertFalse(by_name["invoice.pdf"].is_extra)
        self.assertTrue(by_name["行程单.pdf"].is_extra)
        self.assertTrue(by_name["page1.pdf"].is_extra)

    def test_attachment_handler_extracts_zip_even_when_email_also_has_invoice_pdf(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            archive = base / "bundle.zip"
            itinerary_png = b"\x89PNG\r\n\x1a\ntrip image"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("行程单.png", itinerary_png)

            msg = email.message.EmailMessage()
            msg.add_attachment(
                b"%PDF- invoice", maintype="application", subtype="pdf", filename="发票.pdf"
            )
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename="bundle.zip"
            )

            handler = AttachmentHandler(base / "out")
            attachments = handler.extract(msg, 18, "2026-05-18")
            extracted_files_exist = all(Path(att.file_path).exists() for att in attachments)

        self.assertEqual({Path(att.file_path).suffix.lower() for att in attachments}, {".pdf", ".png"})
        invoice = next(att for att in attachments if att.file_path.lower().endswith(".pdf"))
        itinerary = next(att for att in attachments if att.file_path.lower().endswith(".png"))
        self.assertTrue(invoice.is_invoice)
        self.assertTrue(itinerary.is_extra)
        self.assertTrue(extracted_files_exist)

    def test_attachment_handler_preserves_over_limit_zip_without_partial_extraction(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            archive = base / "bundle.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                for index in range(21):
                    zf.writestr(f"proof_{index}.png", b"\x89PNG\r\n\x1a\nimage")

            msg = email.message.EmailMessage()
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename="bundle.zip"
            )
            out_dir = base / "out"
            attachments = AttachmentHandler(out_dir).extract(msg, 19, "2026-05-18")

            self.assertEqual(len(attachments), 1)
            self.assertTrue(attachments[0].file_path.lower().endswith(".zip"))
            self.assertIn("最多 20 个文件", attachments[0].extraction_warning)
            self.assertTrue(Path(attachments[0].file_path).exists())
            self.assertEqual(list(out_dir.rglob("*.png")), [])

    def test_attachment_handler_preserves_zip_over_uncompressed_size_limit(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            archive = base / "bundle.zip"
            png_payload = b"\x89PNG\r\n\x1a\n12345678"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("proof.png", png_payload)

            msg = email.message.EmailMessage()
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename="bundle.zip"
            )
            out_dir = base / "out"
            with patch(
                "scripts.invoice_fetch.attachment_handler._ZIP_MAX_UNCOMPRESSED_BYTES",
                len(png_payload) - 1,
            ):
                attachments = AttachmentHandler(out_dir).extract(msg, 20, "2026-05-18")

            self.assertEqual(len(attachments), 1)
            self.assertIn("超过安全展开限制", attachments[0].extraction_warning)
            self.assertTrue(Path(attachments[0].file_path).exists())
            self.assertEqual(list(out_dir.rglob("*.png")), [])

    def test_attachment_handler_rejects_disguised_file_inside_zip(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            zip_path = base / "bundle.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("invoice.pdf", b"MZ" + b"\x00" * 256)

            msg = email.message.Message()
            msg["Content-Type"] = 'application/zip; name="bundle.zip"'
            msg["Content-Disposition"] = 'attachment; filename="bundle.zip"'
            msg.set_payload(zip_path.read_bytes())

            out_dir = base / "out"
            handler = AttachmentHandler(out_dir)
            attachments = handler.extract(msg, 8, "2026-05-18")

            self.assertEqual(len(attachments), 1)
            self.assertTrue(attachments[0].file_path.lower().endswith(".zip"))
            self.assertIn("格式校验失败", attachments[0].extraction_warning)
            self.assertTrue(Path(attachments[0].file_path).exists())
            self.assertEqual(list(out_dir.rglob("*.pdf")), [])

    def test_invoice_parser_prefers_sales_section_over_generic_company_fallback(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方信息",
            "南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）",
            "统一社会信用代码/纳税人识别号: 91320104MAEAX8RN3T",
            "购买方名称: 远景智能零碳（江苏）科技有限公司",
            "统一社会信用代码/纳税人识别号: 91320292MA1YQ1NN9R",
            "发票号码: 2532200000445223017",
            "开票日期: 2025年09月24日",
            "合计 ¥30.00",
        ])

        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）")
        self.assertEqual(info.buyer_name, "远景智能零碳（江苏）科技有限公司")
        self.assertEqual(info.invoice_number, "2532200000445223017")
        self.assertEqual(info.invoice_date, "2025-09-24")

    def test_invoice_parser_handles_name_line_inside_sales_section(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方信息",
            "名称: 南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）",
            "统一社会信用代码/纳税人识别号: 91320104MAEAX8RN3T",
            "购买方名称: 远景智能零碳（江苏）科技有限公司",
            "统一社会信用代码/纳税人识别号: 91320292MA1YQ1NN9R",
            "发票号码: 2532200000445223017",
            "开票日期: 2025年09月24日",
            "合计 ¥30.00",
        ])

        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）")
        self.assertEqual(info.buyer_name, "远景智能零碳（江苏）科技有限公司")

    def test_invoice_parser_ignores_stamp_noise_in_sales_section(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "购买方信息",
            "名称: 远景智能零碳（江苏）科技有限公司",
            "销售方信息",
            "（章）",
            "销售方名称: 南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）",
            "统一社会信用代码/纳税人识别号: 91320104MAEAX8RN3T",
            "发票号码: 2532200000445223017",
            "开票日期: 2025年09月24日",
            "合计 ¥30.00",
        ])

        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市秦淮区福瑞得餐饮管理合伙企业（有限合伙）")
        self.assertEqual(info.buyer_name, "远景智能零碳（江苏）科技有限公司")

    def test_invoice_parser_handles_interleaved_buyer_seller_line(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "发票号码：26322000003477340276",
            "开票日期：2026年05月03日",
            "购 名称：远景智能零碳（江苏）科技有限公司 销 名称：小菜园南京餐饮管理有限责任公司",
            "买 售",
            "方 方",
            "信 统一社会信用代码/纳税人识别号：91320292MA1YQ1NN9R 信 统一社会信用代码/纳税人识别号：91320104MA223LC10G",
            "息 息",
            "项目名称 规格型号 单 位 数 量 单 价 金 额 税率/征收率 税 额",
            "*餐饮服务*餐饮服务 1 159.51 159.51 6% 9.57",
            "合 计 ¥159.51 ¥9.57",
            "价税合计（大写） 壹佰陆拾玖圆零捌分 （小写）¥169.08",
        ])

        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "小菜园南京餐饮管理有限责任公司")
        self.assertEqual(info.buyer_name, "远景智能零碳（江苏）科技有限公司")

    def test_railway_ticket_parser(self):
        text = "\n".join([
            "电子发票（铁路电子客票）",
            "发票号码:26329116804004609069 江苏省税务局 开票日期:2026年04月30日",
            "南京南 G47 杭州西",
            "￥129.00",
            "票价:",
            "交款人 : 李飞",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "rail_ticket.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.invoice_number, "26329116804004609069")
        self.assertEqual(info.invoice_date, "2026-04-30")
        self.assertEqual(info.total_amount, "129.00")
        self.assertEqual(info.amount, "129.00")
        self.assertEqual(info.seller_name, "中国国家铁路集团有限公司")
        self.assertEqual(info.buyer_name, "李飞")
        self.assertEqual(info.invoice_type, "铁路电子客票")

        # Verify CLI _classify maps to '交通' when seller is standard railway company
        cat, _, _ = cli._classify("本地导入: rail.pdf", "", "中国国家铁路集团有限公司", {})
        self.assertEqual(cat, "交通")

    def test_railway_ticket_type_is_not_overwritten_by_generic_e_invoice_type(self):
        text = "\n".join([
            "12306 电子发票",
            "发票号码:26329116804004609069 开票日期:2026年04月30日",
            "南京南 G47 杭州西",
            "￥129.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "rail_ticket.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertEqual(info.invoice_type, "铁路电子客票")

    def test_plain_invoice_mentioning_railway_is_not_rewritten_as_ticket(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "发票号码:12345678901234567890",
            "开票日期:2026年05月06日",
            "销售方名称:上海铁路物资供应有限公司",
            "购买方名称:远景智能零碳（江苏）科技有限公司",
            "项目:钢轨配件 ¥300.00",
            "价税合计（小写）¥500.00",
            "备注:铁路项目物资采购",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "railway_supplies.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertNotEqual(info.invoice_type, "铁路电子客票")
        self.assertNotEqual(info.seller_name, "中国国家铁路集团有限公司")
        # Must keep the real total, not the first ￥ line item.
        self.assertEqual(info.total_amount, "500.00")

    def test_date_like_and_phone_numbers_are_not_used_as_invoice_identity(self):
        text = "\n".join([
            "电子发票（普通发票）",
            "开票日期:2026年05月15日",
            "销售方名称:常州顺达服务有限公司",
            "购买方名称:远景智能零碳（江苏）科技有限公司",
            "联系电话:13812345678",
            "单据编号 11803786",
            "校验码 20260515",
            "价税合计（小写）¥88.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "plain_invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        # The real 8-digit number wins; a bare YYYYMMDD must not.
        self.assertEqual(info.invoice_number, "11803786")
        # The contact phone must not become the invoice code.
        self.assertNotEqual(info.invoice_code, "13812345678")

    def test_transport_receipt_parser_extracts_english_and_chinese_fields(self):
        samples = [
            "\n".join([
                "Electronic Receipt",
                "Order Details",
                "Order ID: RIDE-ORDER-20260101",
                "Supplier Order ID: SUPPLIER-001",
                "Ride City: Singapore",
                "Itinerary Info",
                "Time of Departure(Local time): [2026-01-01 09:30]",
                "Drop-off Time(Local time): [2026-01-01 10:00]",
                "Grand Total (Paid via Alipay): SGD 18.40",
            ]),
            "\n".join([
                "电子收据",
                "订单详情",
                "订单号：RIDE-ORDER-20260101",
                "供应商订单号：SUPPLIER-001",
                "用车城市：新加坡",
                "行程信息",
                "用车时间（当地时间）：[2026-01-01 09:30]",
                "下车时间（当地时间）：[2026-01-01 10:00]",
                "总计（通过支付宝支付）：SGD 18.40",
            ]),
        ]

        for text in samples:
            with self.subTest(language=text.splitlines()[0]):
                parser = InvoiceParser()
                fake_plumber = _FakePdfPlumber(text)
                with tempfile.TemporaryDirectory() as td, patch.object(
                    parser, "_plumber", return_value=fake_plumber
                ):
                    pdf_path = Path(td) / "receipt.pdf"
                    pdf_path.write_bytes(b"%PDF-1.4 synthetic")
                    info = parser.parse_pdf(str(pdf_path))

                self.assertTrue(info.parse_success)
                self.assertEqual(info.invoice_number, "RIDE-ORDER-20260101")
                self.assertEqual(info.invoice_date, "2026-01-01")
                self.assertEqual(info.total_amount, "18.40")
                self.assertEqual(info.invoice_type, "网约车电子收据")

    def test_transport_receipt_language_variants_share_one_record(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "receipts"
            import_dir.mkdir(parents=True)
            (import_dir / "receipt-en.pdf").write_bytes(b"%PDF English variant")
            (import_dir / "receipt-zh.pdf").write_bytes(b"%PDF Chinese variant")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                first_stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="RIDE-ORDER-20260101",
                        invoice_date="2026-01-01",
                        total_amount="18.40",
                        invoice_type="网约车电子收据",
                        parse_success=True,
                        parse_note="synthetic English transport receipt",
                    )),
                    categories={},
                    att_dir=runtime / "attachments",
                    file_paths=[import_dir / "receipt-en.pdf"],
                )
                second_stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=StaticParser(InvoiceInfo(
                        invoice_number="RIDE-ORDER-20260101",
                        invoice_date="2026-01-01",
                        total_amount="",
                        invoice_type="网约车电子收据",
                        parse_success=True,
                        parse_note="synthetic Chinese transport receipt",
                    )),
                    categories={},
                    att_dir=runtime / "attachments",
                    file_paths=[import_dir / "receipt-zh.pdf"],
                )
                rows = db.get_all_invoices()

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_number"], "RIDE-ORDER-20260101")
            self.assertEqual(rows[0]["invoice_type"], "网约车电子收据")
            self.assertEqual(rows[0]["total_amount"], "18.40")
            self.assertEqual(rows[0]["category"], "出租车")
            self.assertEqual(first_stats["added"], 1)
            self.assertEqual(second_stats["added"], 0)
            self.assertEqual(second_stats["new_invoice_ids"], [])
            self.assertEqual(second_stats["conflicts"], 0)
            self.assertEqual(len(json.loads(rows[0]["extra_paths"])), 1)

    def test_invoice_parser_extracts_seller_from_two_column_telecom_layout(self):
        """Regression: pdfplumber merges buyer/seller columns into one line.

        When the extracted text contains "名称李飞名称中国电信股份有限公司南京分公司"
        the parser must still pick out the seller (second 名称 field).
        """
        text = "\n".join([
            "电子发票（普通发票）",
            "发票号码：26327000000970967926",
            "开票日期：2026年05月23日",
            # Two-column merge: buyer name + seller name on one line
            "名称李飞名称中国电信股份有限公司南京分公司",
            "统一社会信用代码/纳税人识别号统一社会信用代码/纳税人识别号：91320100748211212",
            "地址、电话地址、电话：南京市建邺区江东中路301号",
            "开户行及账号开户行及账号：工商银行南京兴隆支行",
            "项目名称规格型号数量单价金额税率/征收率税额",
            "电信服务*电信服务费项1 945.50 945.50 *",
            "价税合计（小写）¥945.50",
        ])

        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)

        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "telecom_invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))

        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "中国电信股份有限公司南京分公司")
        self.assertEqual(info.invoice_number, "26327000000970967926")
        self.assertEqual(info.invoice_date, "2026-05-23")
        self.assertEqual(info.total_amount, "945.50")

    def test_normalize_date_kangxi_radicals(self):
        from scripts.invoice_fetch.invoice_parser import normalize_date
        # Test standard radicals and Kangxi radical variants
        self.assertEqual(normalize_date("2025年12\u2f4926\u2f47"), "2025-12-26")
        self.assertEqual(normalize_date("2026年05\u2f2601\u2f3c"), "2026-05-01")
        self.assertEqual(normalize_date("2024年08\u2f4915\u2f52"), "2024-08-15")

    def test_link_dedup_keeps_distinct_invoice_query_parameters(self):
        links = [
            "https://example.com/download?invoiceId=123",
            "https://example.com/download?invoiceId=456",
        ]

        self.assertEqual(link_dl._dedup_and_prioritize(links), links)

    def test_link_dedup_drops_tracking_query_parameters(self):
        links = [
            "https://example.com/download?invoiceId=123&utm_source=newsletter",
            "https://example.com/download?invoiceId=123&utm_campaign=spring",
        ]

        self.assertEqual(
            link_dl._dedup_and_prioritize(links),
            ["https://example.com/download?invoiceId=123&utm_source=newsletter"],
        )

    def test_rule_classifier_defers_when_invoice_and_exclusion_keywords_conflict(self):
        result, reason = rule_classify("您的航空电子发票及登机凭证", "airline@example.com")

        self.assertEqual(result, -1)
        self.assertIn("冲突", reason)

    def test_rule_classifier_excludes_github_invoice_hub_notification(self):
        result, reason = rule_classify(
            "[if16888/invoice-hub] Workflow run failed",
            "notifications@github.com",
        )

        self.assertEqual(result, 0)
        self.assertIn("技术通知", reason)

    def test_link_downloader_blocks_technical_hosts_with_invoice_text(self):
        html = """
        <html><body>
          <a href="https://github.com/if16888/invoice-hub/actions/runs/123">
            Invoice Hub workflow notification
          </a>
          <a href="https://billing.example.com/download?invoiceId=123">
            下载发票
          </a>
          <a href="https://portal.51fapiao.cn/document/123">查看</a>
          <a href="https://invoice.nuonuo.com/document/456">查看</a>
          <a href="https://billing.baiwang.com/document/789">查看</a>
        </body></html>
        """

        self.assertEqual(
            link_dl.extract_links_from_html(html),
            [
                "https://billing.example.com/download?invoiceId=123",
                "https://portal.51fapiao.cn/document/123",
                "https://invoice.nuonuo.com/document/456",
                "https://billing.baiwang.com/document/789",
            ],
        )

    def test_ai_classifier_keeps_failed_api_batch_unclassified(self):
        ai = object.__new__(AIClassifier)
        ai.provider = "deepseek"
        ai.model = "deepseek-chat"
        ai.batch_size = 20
        ai.api_key = "test-key"

        with patch("scripts.invoice_fetch.ai_classifier.requests.post",
                   side_effect=requests.Timeout("boom")), \
              patch("scripts.invoice_fetch.ai_classifier.time.sleep"):
            results = ai.classify_batch([
                {"uid": 1, "subject": "maybe invoice", "sender": "a@example.com"},
                {"uid": 2, "subject": "maybe invoice too", "sender": "b@example.com"},
            ])

        self.assertEqual([r["uid"] for r in results], [1, 2])
        self.assertTrue(all(r["is_invoice"] is None for r in results))
        self.assertTrue(all("重试" in r["reason"] for r in results))

    def test_run_classify_does_not_turn_ai_failures_into_non_invoice(self):
        class FailedAI:
            def __init__(self, *args, **kwargs):
                pass

            def classify_batch(self, emails):
                return [
                    {"uid": row["uid"], "is_invoice": None, "reason": "AI 分类 API 失败，将在下次运行时重试"}
                    for row in emails
                ]

        with tempfile.TemporaryDirectory() as td:
            db = InvoiceDB(Path(td) / "invoices.db")
            db.upsert_email(42, "plain subject", "sender@example.com", "2026-05-18")
            with patch.object(cli, "AIClassifier", FailedAI, create=True):
                cli._run_classify(db, {"provider": "deepseek", "model": "deepseek-chat"}, no_ai=False)
            stats = db.get_email_stats()
            db.close()

        self.assertEqual(stats["unclassified"], 1)
        self.assertEqual(stats["not_invoice"], 0)

    def test_run_classify_skips_ai_when_provider_is_none(self):
        with tempfile.TemporaryDirectory() as td:
            db = InvoiceDB(Path(td) / "invoices.db")
            db.upsert_email(43, "plain subject", "sender@example.com", "2026-05-18")
            with patch("scripts.invoice_fetch.ai_classifier.AIClassifier") as ai_class:
                cli._run_classify(db, {"provider": "none"}, no_ai=False)
            stats = db.get_email_stats()
            db.close()

        ai_class.assert_not_called()
        self.assertEqual(stats["unclassified"], 1)

    def test_run_classify_contains_ai_initialization_failure(self):
        class BrokenAI:
            def __init__(self, *args, **kwargs):
                raise RuntimeError("synthetic AI initialization failure")

        with tempfile.TemporaryDirectory() as td:
            db = InvoiceDB(Path(td) / "invoices.db")
            db.upsert_email(44, "plain subject", "sender@example.com", "2026-05-18")
            with patch("scripts.invoice_fetch.ai_classifier.AIClassifier", BrokenAI):
                cli._run_classify(
                    db,
                    {"provider": "deepseek", "model": "deepseek-chat"},
                    no_ai=False,
                )
            stats = db.get_email_stats()
            db.close()

        self.assertEqual(stats["unclassified"], 1)
        self.assertEqual(stats["not_invoice"], 0)

    def test_load_config_defaults_empty_ai_model_by_provider(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            cfg_path.write_text(json.dumps({
                "email": {"address": "user@example.com"},
                "ai": {"provider": "deepseek", "model": ""},
            }), encoding="utf-8")

            cfg = load_config(cfg_path)

        self.assertEqual(cfg["ai"]["model"], "deepseek-chat")

    def test_load_config_reports_json_syntax_errors_without_traceback(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.json"
            cfg_path.write_text('{"email": {"address": "user@example.com",}', encoding="utf-8")

            with self.assertRaises(SystemExit) as cm:
                load_config(cfg_path)

        self.assertIn("配置文件格式错误", str(cm.exception))

    def test_invoice_rename_collision_uses_numbered_filename(self):
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            att_dir = runtime / "attachments"
            src_dir = runtime / "incoming"
            src_dir.mkdir(parents=True)
            src = src_dir / "new.pdf"
            src.write_bytes(b"new")
            date_dir = att_dir / "2026-05-18"
            date_dir.mkdir(parents=True)
            existing = date_dir / "2026-05-18_meal_20.00_1001_原件.pdf"
            existing.write_bytes(b"old")

            with patch.object(cli, "RUNTIME_DIR", runtime):
                rel = cli._rename_by_invoice_code(
                    str(src), "1001", "2026-05-18", att_dir,
                    category="meal", total_amount="20", invoice_number="1001")

            self.assertEqual(rel, str(Path("attachments") / "2026-05-18" / "2026-05-18_meal_20.00_1001_原件_1.pdf"))
            self.assertTrue((runtime / rel).exists())
            self.assertTrue(existing.exists())

    def test_invoice_rename_sanitizes_date_directory(self):
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            att_dir = runtime / "attachments"
            src_dir = runtime / "incoming"
            src_dir.mkdir(parents=True)
            src = src_dir / "new.pdf"
            src.write_bytes(b"new")

            with patch.object(cli, "RUNTIME_DIR", runtime):
                rel = cli._rename_by_invoice_code(
                    str(src), "1001", "../../etc", att_dir,
                    category="meal", total_amount="20", invoice_number="1001")

            self.assertEqual(rel, str(Path("attachments") / "unknown_date" / "unknown-date_meal_20.00_1001_原件.pdf"))
            self.assertTrue((runtime / rel).exists())
            self.assertNotIn("..", Path(rel).parts)

    def test_link_downloader_ignores_unsafe_url_schemes(self):
        html = """
        <html><body>
          <a href="file:///etc/passwd">鍙戠エ</a>
          <a href="javascript:alert(1)">鍙戠エ</a>
          <a href="data:text/plain,abc">鍙戠エ</a>
          <a href="https://example.com/download?invoiceId=123">鍙戠エ</a>
        </body></html>
        """

        links = link_dl.extract_links_from_html(html)
        self.assertEqual(links, ["https://example.com/download?invoiceId=123"])

    def test_link_downloader_ignores_local_and_private_network_urls(self):
        html = """
        <html><body>
          <a href="http://127.0.0.1/download?invoiceId=123">下载发票</a>
          <a href="http://192.168.1.5/download?invoiceId=123">下载发票</a>
          <a href="http://localhost/download?invoiceId=123">下载发票</a>
          <a href="https://user:pass@example.com/download?invoiceId=123">下载发票</a>
          <a href="https://example.com/download?invoiceId=123">下载发票</a>
        </body></html>
        """

        links = link_dl.extract_links_from_html(html)
        self.assertEqual(links, ["https://example.com/download?invoiceId=123"])

    def test_link_downloader_auto_prefers_edge_before_chrome(self):
        class FakeBrowser:
            def close(self):
                pass

        class FakeChromium:
            def __init__(self):
                self.calls = []

            def launch(self, channel=None, headless=False, args=None, timeout=None,
                       chromium_sandbox=None, proxy=None):
                self.calls.append((channel or "chromium", timeout))
                if channel == "msedge":
                    return FakeBrowser()
                raise RuntimeError(f"{channel or 'chromium'} unavailable")

        class FakePlaywright:
            def __init__(self, chromium):
                self.chromium = chromium
                self.stopped = False

            def stop(self):
                self.stopped = True

        class FakeSyncPlaywright:
            def __init__(self, chromium):
                self._chromium = chromium

            def start(self):
                return FakePlaywright(self._chromium)

        chromium = FakeChromium()
        with patch("scripts.invoice_fetch.config.load_config_safe", return_value={"playwright": {"channel": "auto"}}), \
                patch("playwright.sync_api.sync_playwright", return_value=FakeSyncPlaywright(chromium)):
            downloader = LinkDownloader(tempfile.mkdtemp())
            downloader._ensure_browser()

        self.assertEqual(len(chromium.calls), 1)
        self.assertEqual(chromium.calls[0][0], "msedge")
        self.assertEqual(chromium.calls[0][1], downloader._timeout)
        downloader.close()

    def test_save_download_to_path_swallows_download_errors(self):
        class FakeDownload:
            def save_as(self, _):
                raise RuntimeError("Target page, context or browser has been closed")

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "invoice.pdf"
            ok = link_dl._save_download_to_path(FakeDownload(), dest)

        self.assertFalse(ok)
        self.assertFalse(dest.exists())

    def test_link_downloader_does_not_treat_printed_webpage_as_invoice_pdf(self):
        class FakePage:
            url = "https://example.com/invoice/view"

            def title(self):
                return "Invoice detail"

            def pdf(self, path, format="A4", print_background=True):
                Path(path).write_bytes(b"%PDF-" + b"x" * 6000)

        with tempfile.TemporaryDirectory() as td:
            downloader = LinkDownloader(td)
            result = downloader._try_page_print_pdf(FakePage(), Path(td), 123, 0)

            self.assertIsNone(result)
            self.assertEqual(list(Path(td).glob("*.pdf")), [])

    def test_transport_categories_are_split_for_download_names(self):
        categories = {
            "taxi": {"keywords": ["打车", "滴滴", "grab"], "extra_name": "行程记录"},
            "transport": {"keywords": ["火车", "高铁", "通行费", "高速", "过路费"], "extra_name": ""},
        }

        self.assertEqual(
            cli._classify("高铁火车票报销凭证", "rail@example.com", "", categories)[0],
            "火车票",
        )
        self.assertEqual(
            cli._classify("滴滴打车电子发票", "billing@example.com", "", categories)[0],
            "出租车",
        )
        self.assertEqual(
            cli._classify("高速公路通行费电子发票", "billing@example.com", "", categories)[0],
            "过路费",
        )

    def test_default_rules_reduce_other_category_for_common_receipts(self):
        self.assertEqual(
            cli._classify("【海底捞电子发票】您有一张电子发票", "", "", {})[0],
            "餐饮",
        )
        self.assertEqual(
            cli._classify("用车服务电子收据", "支付宝提醒 <service@mail.alipay.com>", "", {})[0],
            "出租车",
        )
        self.assertEqual(
            cli._classify("e-receipt", "NO REPLY <ereceipt@changiairport.com>", "", {})[0],
            "交通",
        )

    def test_failed_processing_does_not_mark_email_downloaded(self):
        row = {"uid": 123}
        db = FakeDB()

        with patch.object(cli, "_process_email", return_value=0):
            marked = cli._handle_pending_email(
                row=row,
                fetcher=FakeFetcher(),
                folder="INBOX",
                att_handler=object(),
                parser=object(),
                link_dl=object(),
                db=db,
                categories={},
            )

        self.assertFalse(marked)
        self.assertEqual(db.marked, [])

    def test_handle_pending_email_passes_row_mailbox_key_to_process_email(self):
        row = {
            "uid": 123,
            "mail_date": "2026-06-07",
            "mailbox_key": "train@example.com",
        }
        db = Mock()

        with patch.object(cli, "_process_email", return_value=1) as mock_process:
            marked = cli._handle_pending_email(
                row=row,
                fetcher=FakeFetcher(),
                folder="INBOX",
                att_handler=object(),
                parser=object(),
                link_dl=object(),
                db=db,
                categories={},
            )

        self.assertTrue(marked)
        self.assertEqual(mock_process.call_args.kwargs["mailbox_key"], "train@example.com")

    def test_duplicate_subject_fallback_marks_email_downloaded(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.bulk_upsert_emails([{
                    "uid": 457,
                    "subject": "synthetic invoice subject",
                    "sender": "billing@example.com",
                    "date": "2026-05-18",
                }])
                db.bulk_classify([{
                    "uid": 457,
                    "is_invoice": True,
                    "by": "test",
                    "reason": "synthetic",
                }])
                db.insert_invoice({
                    "invoice_number": "1234567890",
                    "invoice_date": "2026-05-18",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                })

                with (
                    patch.object(cli, "parse_subject", return_value={
                        "invoice_number": "1234567890",
                        "total_amount": "12.30",
                        "seller_name": "Synthetic Seller",
                        "invoice_date": "2026-05-18",
                        "invoice_type": "synthetic invoice",
                    }),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                ):
                    marked = cli._handle_pending_email(
                        row={"uid": 457, "mail_date": "2026-05-18"},
                        fetcher=FakeFetcher(),
                        folder="INBOX",
                        att_handler=StaticAttachmentHandler(runtime / "attachments", []),
                        parser=StaticParser(InvoiceInfo(parse_success=False)),
                        link_dl=NoopLinkDownloader(),
                        db=db,
                        categories={},
                    )

                pending = db.get_invoice_emails_to_download()

            self.assertTrue(marked)
            self.assertEqual(pending, [])

    def test_subject_fallback_without_number_does_not_drop_receipt_by_weak_identity(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic receipt subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.bulk_upsert_emails([{
                    "uid": 459,
                    "subject": "synthetic receipt subject",
                    "sender": "billing@example.com",
                    "date": "2026-05-18",
                }])
                db.bulk_classify([{
                    "uid": 459,
                    "is_invoice": True,
                    "by": "test",
                    "reason": "synthetic",
                }])
                db.insert_invoice({
                    "invoice_number": "",
                    "invoice_date": "2026-05-18",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                })

                with (
                    patch.object(cli, "parse_subject", return_value={
                        "total_amount": "12.30",
                        "seller_name": "Synthetic Seller",
                        "invoice_date": "2026-05-18",
                        "invoice_type": "synthetic receipt",
                    }),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                ):
                    marked = cli._handle_pending_email(
                        row={"uid": 459, "mail_date": "2026-05-18"},
                        fetcher=FakeFetcher(),
                        folder="INBOX",
                        att_handler=StaticAttachmentHandler(runtime / "attachments", []),
                        parser=StaticParser(InvoiceInfo(parse_success=False)),
                        link_dl=NoopLinkDownloader(),
                        db=db,
                        categories={},
                    )

                pending = db.get_invoice_emails_to_download()
                rows = db.get_all_invoices()

            self.assertTrue(marked)
            self.assertEqual(pending, [])
            self.assertEqual(len(rows), 2)
            self.assertEqual({row["invoice_number"] for row in rows}, {None})

    def test_subject_fallback_does_not_use_seller_amount_for_different_number(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "A001",
                    "invoice_date": "2026-05-18",
                    "total_amount": "100.00",
                    "seller_name": "中国移动",
                })

                with (
                    patch.object(cli, "parse_subject", return_value={
                        "invoice_number": "B002",
                        "total_amount": "100.00",
                        "seller_name": "中国移动",
                        "invoice_date": "2026-05-18",
                        "invoice_type": "synthetic invoice",
                    }),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                ):
                    recorded = cli._process_email(
                        cli.MailMessage(uid=463, raw_msg=msg),
                        StaticAttachmentHandler(runtime / "attachments", []),
                        StaticParser(InvoiceInfo(parse_success=False)),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual(
                {row["invoice_number"] for row in rows},
                {"A001", "B002"},
            )

    def test_subject_fallback_early_return_still_cleans_unkept_attachments(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments_dir = runtime / "attachments" / "2026-05-18"
            attachments_dir.mkdir(parents=True)
            leftover = attachments_dir / "unused-note.txt"
            leftover.write_bytes(b"synthetic non-invoice attachment")

            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "SEQ-0001",
                    "invoice_date": "2026-05-18",
                    "total_amount": "66.00",
                    "seller_name": "Synthetic Seller",
                })

                with (
                    patch.object(cli, "parse_subject", return_value={
                        "invoice_number": "SEQ-0001",
                        "total_amount": "66.00",
                        "seller_name": "Synthetic Seller",
                        "invoice_date": "2026-05-18",
                        "invoice_type": "synthetic invoice",
                    }),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                ):
                    recorded = cli._process_email(
                        cli.MailMessage(uid=464, raw_msg=msg),
                        StaticAttachmentHandler(
                            runtime / "attachments",
                            [Attachment(
                                file_path=str(leftover),
                                original_name="unused-note.txt",
                                content_type="text/plain",
                                size=leftover.stat().st_size,
                            )],
                        ),
                        StaticParser(InvoiceInfo(parse_success=False)),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )

            self.assertEqual(recorded, 1)
            # The subject/body duplicate early-return must not skip the
            # attachment cleanup: the unkept temp file is gone.
            self.assertFalse(leftover.exists())

    def test_locked_attachment_file_does_not_abort_email_processing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)

            locked_source = att_dir / "locked.pdf"
            locked_source.write_bytes(b"%PDF-1.4 locked")
            free_source = att_dir / "free.pdf"
            free_source.write_bytes(b"%PDF-1.4 free")

            msg = email.message.EmailMessage()
            msg["Subject"] = "invoice"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            locked_info = InvoiceInfo(
                invoice_number="LOCK-1",
                invoice_date="2026-05-18",
                total_amount="88.00",
                seller_name="Synthetic Seller",
                parse_success=True,
                parse_note="parsed",
            )
            parser = Mock()
            parser.parse_pdf.side_effect = [
                locked_info,
                replace(locked_info, invoice_number="FREE-2"),
            ]

            def fake_rename(file_path, *_args, **_kwargs):
                if Path(file_path).name == "locked.pdf":
                    raise PermissionError("simulated Windows file lock")
                dest = att_dir / "2026-05-18" / "free.pdf"
                dest.parent.mkdir(parents=True, exist_ok=True)
                import shutil as _shutil

                _shutil.move(str(file_path), str(dest))
                return dest.relative_to(runtime).as_posix()

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(
                cli, "RUNTIME_DIR", runtime
            ), patch.object(cli, "_rename_by_invoice_code", side_effect=fake_rename):
                recorded = cli._process_email(
                    cli.MailMessage(uid=471, raw_msg=msg),
                    StaticAttachmentHandler(
                        att_dir,
                        [
                            Attachment(
                                file_path=str(locked_source),
                                original_name="locked.pdf",
                                content_type="application/pdf",
                                size=locked_source.stat().st_size,
                                is_invoice=True,
                            ),
                            Attachment(
                                file_path=str(free_source),
                                original_name="free.pdf",
                                content_type="application/pdf",
                                size=free_source.stat().st_size,
                                is_invoice=True,
                            ),
                        ],
                    ),
                    parser,
                    NoopLinkDownloader(),
                    db,
                    {},
                    mailbox_key="legacy",
                )
                rows = db.get_all_invoices()

            # Distinct invoices must both retain usable originals; a second
            # copy of the same invoice must not hide a missing-path failure.
            self.assertEqual(recorded, 2)
            self.assertTrue(locked_source.exists())
            self.assertEqual(len(rows), 2)
            by_number = {row["invoice_number"]: row for row in rows}
            self.assertEqual(
                (runtime / by_number["LOCK-1"]["attachment_path"]).resolve(),
                locked_source.resolve(),
            )
            self.assertTrue((runtime / by_number["FREE-2"]["attachment_path"]).is_file())

    def test_locked_only_attachment_records_original_before_acknowledging_email(self):
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)
            source = att_dir / "locked.pdf"
            source.write_bytes(b"%PDF-1.4 synthetic locked original")
            attachment = Attachment(
                str(source), source.name, "application/pdf", source.stat().st_size,
                is_invoice=True,
            )
            parser = StaticParser(InvoiceInfo(
                invoice_number="LOCK-ONLY", invoice_date="2026-05-18",
                total_amount="88.00", seller_name="Synthetic Seller", parse_success=True,
            ))
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(
                cli, "RUNTIME_DIR", runtime
            ), patch.object(
                cli, "_rename_by_invoice_code", side_effect=PermissionError("synthetic file lock")
            ):
                db.upsert_email(471, "invoice", "billing@example.com", "2026-05-18")
                db.classify_email(471, True, "rule")
                result = cli._handle_pending_email(
                    {"uid": 471, "mailbox_key": "legacy"}, FakeFetcher(), "INBOX",
                    StaticAttachmentHandler(att_dir, [attachment]), parser,
                    NoopLinkDownloader(), db, {},
                )
                self.assertTrue(result)
                row = db.get_all_invoices()[0]
                self.assertEqual((runtime / row["attachment_path"]).resolve(), source.resolve())
                self.assertTrue(source.is_file())
                self.assertEqual(
                    db._conn.execute("SELECT downloaded FROM emails WHERE uid=471").fetchone()[0],
                    1,
                )

    def test_rename_error_without_remaining_original_keeps_email_pending(self):
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)
            source = att_dir / "vanished.pdf"
            source.write_bytes(b"%PDF-1.4 synthetic original")

            def failed_rename(*args, **kwargs):
                source.unlink()
                raise PermissionError("synthetic interrupted move")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(
                cli, "RUNTIME_DIR", runtime
            ), patch.object(cli, "_rename_by_invoice_code", side_effect=failed_rename):
                db.upsert_email(472, "invoice", "billing@example.com", "2026-05-18")
                db.classify_email(472, True, "rule")
                with self.assertRaises(PermissionError):
                    cli._handle_pending_email(
                        {"uid": 472, "mailbox_key": "legacy"}, FakeFetcher(), "INBOX",
                        StaticAttachmentHandler(att_dir, [Attachment(
                            str(source), source.name, "application/pdf", source.stat().st_size,
                            is_invoice=True,
                        )]),
                        StaticParser(InvoiceInfo(
                            invoice_number="VANISHED", invoice_date="2026-05-18",
                            total_amount="88.00", seller_name="Synthetic Seller", parse_success=True,
                        )), NoopLinkDownloader(), db, {},
                    )
                self.assertEqual(db.count_invoices(), 0)
                self.assertEqual(len(db.get_invoice_emails_to_download()), 1)

    def test_is_duplicate_requires_invoice_number_identity(self):
        with tempfile.TemporaryDirectory() as td, InvoiceDB(Path(td) / "invoices.db") as db:
            db.insert_invoice({
                "invoice_number": "A001",
                "total_amount": "100.00",
                "seller_name": "中国移动",
            })

            self.assertTrue(db.is_duplicate("A001", "100.00", "中国移动"))
            self.assertFalse(db.is_duplicate("B002", "100.00", "中国移动"))
            self.assertFalse(db.is_duplicate("", "100.00", "中国移动"))

    def test_get_failed_downloads_avoids_one_query_per_email(self):
        with tempfile.TemporaryDirectory() as td, InvoiceDB(Path(td) / "invoices.db") as db:
            db.bulk_upsert_emails(
                [
                    {"uid": uid, "subject": f"s{uid}", "sender": "x", "date": "2026-05-18"}
                    for uid in range(1, 26)
                ]
            )
            for uid in range(1, 26):
                db._conn.execute(
                    "UPDATE emails SET is_invoice = 1, downloaded = 1 WHERE uid = ?",
                    (uid,),
                )
            db._conn.commit()
            db.insert_invoice({
                "invoice_number": "DONE-1",
                "mail_uid": 1,
                "mailbox_key": "legacy",
                "attachment_path": "attachments/a.pdf",
            })
            db.insert_invoice({
                "invoice_number": "FAIL-2",
                "mail_uid": 2,
                "mailbox_key": "legacy",
                "attachment_path": "",
            })

            statements: list[str] = []
            db._conn.set_trace_callback(statements.append)
            try:
                failed = db.get_failed_downloads()
            finally:
                db._conn.set_trace_callback(None)

            failed_keys = {(item["mailbox_key"], item["mail_uid"]) for item in failed}
            self.assertIn(("legacy", 2), failed_keys)
            self.assertIn(("legacy", 3), failed_keys)
            self.assertNotIn(("legacy", 1), failed_keys)
            self.assertEqual(
                sum(1 for item in failed if item["mail_uid"] == 2),
                1,
                "an invoice and an email describing the same UID must merge",
            )
            select_count = sum(
                1 for sql in statements if sql.lstrip().upper().startswith("SELECT")
            )
            self.assertLessEqual(select_count, 2, statements)

    def test_rescanning_soft_deleted_attachment_restores_invoice(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)
            src = att_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- synthetic invoice")
            attachment = Attachment(
                file_path=str(src),
                original_name="invoice.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            info = InvoiceInfo(
                invoice_number="SOFT-DEL-001",
                invoice_code="CODE001",
                invoice_date="2026-05-18",
                amount="11.00",
                total_amount="12.30",
                seller_name="Synthetic Seller",
                buyer_name="Synthetic Buyer",
                invoice_type="synthetic invoice",
                parse_success=True,
            )
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                row_id = db.insert_invoice({
                    "invoice_number": "SOFT-DEL-001",
                    "invoice_code": "CODE001",
                    "invoice_date": "2026-05-18",
                    "amount": "11.00",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                    "buyer_name": "Synthetic Buyer",
                    "invoice_type": "synthetic invoice",
                    "attachment_path": "",
                })
                self.assertTrue(db.soft_delete_invoice(row_id))

                recorded = cli._process_email(
                    cli.MailMessage(uid=458, raw_msg=msg),
                    StaticAttachmentHandler(att_dir, [attachment]),
                    StaticParser(info),
                    NoopLinkDownloader(),
                    db,
                    {},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_number"], "SOFT-DEL-001")
            self.assertEqual(rows[0]["is_deleted"], 0)
            self.assertTrue(rows[0]["attachment_path"])

    def test_email_rescan_restores_soft_deleted_record_with_same_code_and_number(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)
            src = att_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- synthetic invoice")
            attachment = Attachment(
                file_path=str(src),
                original_name="invoice.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            info = InvoiceInfo(
                invoice_number="SOFT-DEL-SELLER-001",
                invoice_code="CODE001",
                invoice_date="2026-05-18",
                amount="11.00",
                total_amount="12.30",
                seller_name="Different Synthetic Seller",
                buyer_name="Synthetic Buyer",
                invoice_type="synthetic invoice",
                parse_success=True,
            )
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                row_id = db.insert_invoice({
                    "invoice_number": "SOFT-DEL-SELLER-001",
                    "invoice_code": "CODE001",
                    "invoice_date": "2026-05-18",
                    "amount": "11.00",
                    "total_amount": "12.30",
                    "seller_name": "Original Synthetic Seller",
                    "buyer_name": "Synthetic Buyer",
                    "invoice_type": "synthetic invoice",
                    "attachment_path": "",
                })
                self.assertTrue(db.soft_delete_invoice(row_id))

                with self.assertLogs("invoice_fetch", level="INFO") as logs:
                    recorded = cli._process_email(
                        cli.MailMessage(uid=459, raw_msg=msg),
                        StaticAttachmentHandler(att_dir, [attachment]),
                        StaticParser(info),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )
                all_rows = db.get_all_invoices(include_deleted=True)
                active_rows = db.get_all_invoices()

            # invoice_code + invoice_number + total_amount all match, so this is
            # the same document even though the parsed seller string differs:
            # the soft-deleted record is restored in place instead of inserting
            # a second row.  The default duplicate refresh is a safe backfill,
            # so the stored (non-empty) seller name is preserved, not overwritten.
            self.assertEqual(recorded, 1)
            self.assertEqual(len(all_rows), 1)
            self.assertEqual(len(active_rows), 1)
            self.assertEqual(active_rows[0]["id"], row_id)
            self.assertEqual(active_rows[0]["is_deleted"], 0)
            self.assertEqual(active_rows[0]["invoice_code"], "CODE001")
            self.assertEqual(active_rows[0]["seller_name"], "Original Synthetic Seller")
            self.assertIn("已恢复已删除的重复发票", "\n".join(logs.output))

    def test_email_rescan_skips_existing_duplicate_with_diagnostic_log(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            att_dir = runtime / "attachments"
            att_dir.mkdir(parents=True)
            src = att_dir / "invoice.pdf"
            src.write_bytes(b"%PDF- synthetic invoice")
            attachment = Attachment(
                file_path=str(src),
                original_name="invoice.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            info = InvoiceInfo(
                invoice_number="DUP-EXIST-001",
                invoice_code="CODE001",
                invoice_date="2026-05-18",
                amount="11.00",
                total_amount="12.30",
                seller_name="Synthetic Seller",
                buyer_name="Synthetic Buyer",
                invoice_type="synthetic invoice",
                parse_success=True,
            )
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                row_id = db.insert_invoice({
                    "invoice_number": "DUP-EXIST-001",
                    "invoice_code": "CODE001",
                    "invoice_date": "2026-05-18",
                    "amount": "11.00",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                    "buyer_name": "Synthetic Buyer",
                    "invoice_type": "synthetic invoice",
                    "review_status": "approved",
                    "attachment_path": "",
                })

                with self.assertLogs("invoice_fetch", level="INFO") as logs:
                    recorded = cli._process_email(
                        cli.MailMessage(uid=460, raw_msg=msg),
                        StaticAttachmentHandler(att_dir, [attachment]),
                        StaticParser(info),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )
                rows = db.get_all_invoices(include_deleted=True)

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], row_id)
            log_text = "\n".join(logs.output)
            self.assertIn("duplicate_reason", log_text)
            self.assertIn("existing_id", log_text)
            self.assertIn("review_status=approved", log_text)
            self.assertIn("is_deleted=0", log_text)

    def test_subject_body_fallback_preserves_soft_deleted_without_invoice_number(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic receipt subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                row_id = db.insert_invoice({
                    "invoice_number": "",
                    "invoice_date": "2026-05-18",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                    "parse_note": "old subject fallback",
                })
                self.assertTrue(db.soft_delete_invoice(row_id))

                with (
                    patch.object(cli, "parse_subject", return_value={
                        "total_amount": "12.30",
                        "seller_name": "Synthetic Seller",
                        "invoice_date": "2026-05-18",
                        "invoice_type": "synthetic receipt",
                    }),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                    self.assertLogs("invoice_fetch", level="INFO") as logs,
                ):
                    recorded = cli._process_email(
                        cli.MailMessage(uid=461, raw_msg=msg),
                        StaticAttachmentHandler(runtime / "attachments", []),
                        StaticParser(InvoiceInfo(parse_success=False)),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )
                rows = db.get_all_invoices()
                all_rows = db.get_all_invoices(include_deleted=True)

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0]["id"], row_id)
            self.assertEqual(rows[0]["is_deleted"], 0)
            self.assertIsNone(rows[0]["invoice_number"])
            self.assertEqual(len(all_rows), 2)
            self.assertEqual(
                next(row for row in all_rows if row["id"] == row_id)["is_deleted"],
                1,
            )
            self.assertNotIn("已恢复已删除的重复发票", "\n".join(logs.output))

    def test_subject_body_unmatched_dedup_stays_pending_without_false_success(self):
        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice link"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                with (
                    patch.object(cli, "parse_subject", return_value={}),
                    patch.object(cli, "extract_html_from_message", return_value=""),
                    patch.object(cli, "parse_html_body", return_value={}),
                    self.assertLogs("invoice_fetch", level="WARNING") as logs,
                ):
                    recorded = cli._process_email(
                        cli.MailMessage(uid=462, raw_msg=msg),
                        StaticAttachmentHandler(runtime / "attachments", []),
                        StaticParser(InvoiceInfo(parse_success=False)),
                        NoopLinkDownloader(),
                        db,
                        {},
                    )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 0)
            self.assertEqual(rows, [])
            self.assertIn("链接下载未获得官方 PDF/OFD", "\n".join(logs.output))

    def test_process_email_fallback_subject_parser_is_available(self):
        """Regression: re-read fallback must not fail with missing parser imports."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            db = InvoiceDB(base / "invoices.db")
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            with (
                patch.object(cli, "parse_subject", return_value={
                    "invoice_number": "1234567890",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                    "invoice_date": "2026-05-18",
                    "invoice_type": "synthetic invoice",
                }),
                patch.object(cli, "extract_html_from_message", return_value=""),
                patch.object(cli, "parse_html_body", return_value={}),
            ):
                recorded = cli._process_email(
                    cli.MailMessage(uid=456, raw_msg=msg),
                    StaticAttachmentHandler(base, []),
                    StaticParser(InvoiceInfo(parse_success=False)),
                    NoopLinkDownloader(),
                    db,
                    {},
                )

            rows = db.get_all_invoices()
            db.close()

            self.assertEqual(recorded, 1)
            self.assertEqual(rows[0]["invoice_number"], "1234567890")

    def test_process_email_subject_fallback_preserves_mailbox_key(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            db = InvoiceDB(base / "invoices.db")
            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice subject"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

            with (
                patch.object(cli, "parse_subject", return_value={
                    "invoice_number": "1234567891",
                    "total_amount": "12.30",
                    "seller_name": "Synthetic Seller",
                    "invoice_date": "2026-05-18",
                    "invoice_type": "synthetic invoice",
                }),
                patch.object(cli, "extract_html_from_message", return_value=""),
                patch.object(cli, "parse_html_body", return_value={}),
            ):
                cli._process_email(
                    cli.MailMessage(uid=457, raw_msg=msg),
                    StaticAttachmentHandler(base, []),
                    StaticParser(InvoiceInfo(parse_success=False)),
                    NoopLinkDownloader(),
                    db,
                    {},
                    mailbox_key="account_b",
                )

            rows = db.get_all_invoices()
            db.close()

            self.assertEqual(rows[0]["mailbox_key"], "account_b")

    def test_link_downloader_keeps_multiple_invoice_pdfs_from_one_email(self):
        msg = email.message.EmailMessage()
        msg.set_content(
            """
            <html><body>
              <a href="https://example.com/download/invoice-1">下载发票</a>
              <a href="https://example.com/download/invoice-2">下载发票</a>
            </body></html>
            """,
            subtype="html",
        )

        files = MultiLinkDownloader().download_from_email(msg, 99, "2026-05-18")

        self.assertEqual([f.filename for f in files], ["invoice_0.pdf", "invoice_1.pdf"])

    def test_download_from_email_prefers_pdf_over_ofd_from_same_source(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pdf_file = base / "invoice.pdf"
            ofd_file = base / "invoice.ofd"
            pdf_file.write_bytes(b"%PDF-1.4 synthetic pdf")
            ofd_file.write_bytes(b"PK\x03\x04 synthetic ofd")

            msg = email.message.EmailMessage()
            msg.set_content(
                """
                <html><body>
                  <a href="https://example.com/invoice/pdf">下载发票</a>
                  <a href="https://example.com/invoice/ofd">下载发票</a>
                </body></html>
                """,
                subtype="html",
            )

            dl = LinkDownloader(base / "downloads")

            def fake_download(url, mail_uid, idx, date_str, disable_fallback=False, deadline=None):
                if idx == 0:
                    return DownloadedFile(
                        url=url,
                        file_path=str(pdf_file),
                        filename="invoice.pdf",
                        size=pdf_file.stat().st_size,
                        is_invoice=True,
                        source_type="official_download",
                    )
                return DownloadedFile(
                    url=url,
                    file_path=str(ofd_file),
                    filename="invoice.ofd",
                    size=ofd_file.stat().st_size,
                    is_invoice=True,
                    source_type="official_download",
                )

            with patch.object(dl, "_download_url", side_effect=fake_download):
                results = dl.download_from_email(msg, 77, "2026-06-13")

            # RR-1: Both PDF and OFD from the same email are retained
            self.assertEqual(len(results), 2)
            result_filenames = [r.filename for r in results]
            self.assertIn("invoice.pdf", result_filenames)
            self.assertIn("invoice.ofd", result_filenames)

    def test_process_email_prefers_downloaded_pdf_over_failed_ofd(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments = runtime / "attachments"
            attachments.mkdir(parents=True, exist_ok=True)

            pdf_file = base / "invoice.pdf"
            ofd_file = base / "invoice.ofd"
            pdf_file.write_bytes(b"%PDF-1.4 synthetic pdf")
            ofd_file.write_bytes(b"PK\x03\x04 synthetic ofd")

            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice download"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 13 Jun 2026 10:00:00 +0800"
            msg.set_content(
                """
                <html><body>
                  <a href="https://example.com/invoice/pdf">下载发票</a>
                  <a href="https://example.com/invoice/ofd">下载发票</a>
                </body></html>
                """,
                subtype="html",
            )

            dl = LinkDownloader(base / "downloads")

            def fake_download(url, mail_uid, idx, date_str, disable_fallback=False, deadline=None):
                if idx == 0:
                    return DownloadedFile(
                        url=url,
                        file_path=str(pdf_file),
                        filename="invoice.pdf",
                        size=pdf_file.stat().st_size,
                        is_invoice=True,
                        source_type="official_download",
                    )
                return DownloadedFile(
                    url=url,
                    file_path=str(ofd_file),
                    filename="invoice.ofd",
                    size=ofd_file.stat().st_size,
                    is_invoice=True,
                    source_type="official_download",
                )

            class PathAwareParser:
                def parse_pdf(self, path):
                    if str(path).lower().endswith(".ofd"):
                        return InvoiceInfo(
                            parse_success=False,
                            parse_note="OFD parse failed",
                        )
                    return InvoiceInfo(
                        invoice_number="PAIR-001",
                        invoice_date="2026-06-13",
                        total_amount="88.00",
                        seller_name="Synthetic Seller",
                        invoice_type="电子发票",
                        parse_success=True,
                    )

            with (
                patch.object(dl, "_download_url", side_effect=fake_download),
                InvoiceDB(runtime / "invoices.db") as db,
            ):
                recorded = cli._process_email(
                    cli.MailMessage(uid=77, raw_msg=msg),
                    StaticAttachmentHandler(attachments, []),
                    PathAwareParser(),
                    dl,
                    db,
                    {},
                )
                rows = db.get_all_invoices()

            # RR-1: Both PDF (parsed invoice) and OFD (source artifact record) are preserved
            self.assertEqual(recorded, 2)
            self.assertEqual(len(rows), 2)
            self.assertTrue(any(r["invoice_number"] == "PAIR-001" for r in rows))

    def test_excel_export_adds_summary_exception_sheet_and_file_links(self):
        rows = [
            {
                "invoice_number": "1001",
                "invoice_date": "2026-05-18",
                "total_amount": "20.50",
                "category": "餐饮",
                "missing_extra": 0,
                "attachment_path": "attachments/2026-05-18/a.pdf",
            },
            {
                "invoice_number": "1002",
                "invoice_date": "2026-05-19",
                "total_amount": "88.00",
                "category": "打车出行",
                "missing_extra": 1,
                "parse_note": "缺少行程记录",
                "attachment_path": "",
            },
        ]

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "发票汇总.xlsx"
            export_excel(rows, dest)
            wb = load_workbook(dest)
            try:
                self.assertIn("发票汇总", wb.sheetnames)
                self.assertIn("分类汇总", wb.sheetnames)
                self.assertIn("异常待处理", wb.sheetnames)
                self.assertEqual(wb["分类汇总"]["A2"].value, "餐饮")
                self.assertEqual(wb["异常待处理"]["A2"].value, "1002")
                self.assertIsNotNone(wb["发票汇总"]["P2"].hyperlink)
            finally:
                wb.close()
                del wb
                gc.collect()

    def test_overseas_receipt_pdf_is_preserved_without_invoice_number(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir(parents=True, exist_ok=True)
            src = runtime / "changi_receipt.pdf"
            src.write_bytes(b"%PDF- receipt")
            msg = email.message.EmailMessage()
            msg["Subject"] = "e-receipt"
            msg["From"] = "NO REPLY <ereceipt@changiairport.com>"
            msg["Date"] = "Fri, 16 Oct 2025 10:00:00 +0800"
            attachment = Attachment(
                file_path=str(src),
                original_name="changi_receipt.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            db = InvoiceDB(runtime / "invoices.db")

            with patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    cli.MailMessage(uid=3842, raw_msg=msg),
                    StaticAttachmentHandler(runtime, [attachment]),
                    StaticParser(InvoiceInfo(parse_success=False, parse_note="内容不像发票")),
                    NoopLinkDownloader(),
                    db,
                    {},
                )
                rows = db.get_all_invoices()
                db.close()

                self.assertEqual(recorded, 1)
                self.assertEqual(rows[0]["invoice_type"], "海外凭证/收据")
                self.assertEqual(rows[0]["parse_success"], 1)
                self.assertTrue((runtime / rows[0]["attachment_path"]).exists())

    def test_non_receipt_bad_pdf_is_kept_for_manual_review(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "random.pdf"
            src.write_bytes(b"%PDF- random")
            msg = email.message.EmailMessage()
            msg["Subject"] = "weekly report"
            msg["From"] = "noreply@example.com"
            msg["Date"] = "Fri, 16 Oct 2025 10:00:00 +0800"
            attachment = Attachment(
                file_path=str(src),
                original_name="random.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            db = InvoiceDB(base / "invoices.db")

            recorded = cli._process_email(
                cli.MailMessage(uid=99, raw_msg=msg),
                StaticAttachmentHandler(base, [attachment]),
                StaticParser(InvoiceInfo(parse_success=False, parse_note="内容不像发票")),
                NoopLinkDownloader(),
                db,
                {},
            )
            rows = db.get_all_invoices()
            db.close()

            # An unparsable PDF is still the user's document: it must land in
            # review as a manual task instead of being dropped with the file.
            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "PDF待人工处理")
            self.assertTrue(src.exists(), "解析失败的 PDF 原件不能被清理删除")

    def test_process_email_repairs_missing_paths_on_duplicate_invoice(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments_root = runtime / "attachments"
            attachments_root.mkdir(parents=True, exist_ok=True)

            invoice_file = base / "invoice.pdf"
            invoice_file.write_bytes(b"%PDF- invoice")
            extra_file = base / "trip_record.pdf"
            extra_file.write_bytes(b"%PDF- trip")

            msg = email.message.EmailMessage()
            msg["Subject"] = "江苏省收费公路通行费电子票据"
            msg["From"] = "jsgs96777fapiao@mail.fapiao.js96777.com"
            msg["Date"] = "Fri, 26 Dec 2025 10:00:00 +0800"

            attachments = [
                Attachment(
                    file_path=str(invoice_file),
                    original_name="invoice.pdf",
                    content_type="application/pdf",
                    size=invoice_file.stat().st_size,
                    is_invoice=True,
                    is_extra=False,
                ),
                Attachment(
                    file_path=str(extra_file),
                    original_name="江苏高速通行费电子票据行程单_20251226.pdf",
                    content_type="application/pdf",
                    size=extra_file.stat().st_size,
                    is_invoice=False,
                    is_extra=True,
                ),
            ]

            parser_info = InvoiceInfo(
                invoice_number="32020125",
                invoice_code="0052691226",
                invoice_date="2025-12-26",
                total_amount="30.00",
                seller_name="科技有限公司",
                buyer_name="",
                invoice_type="电子发票",
                parse_success=True,
                parse_note="ok",
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "32020125",
                    "invoice_code": "0052691226",
                    "invoice_date": "2025-12-26",
                    "total_amount": "30.00",
                    "seller_name": "科技有限公司",
                    "invoice_type": "电子发票",
                    "category": "过路费",
                    "has_extra": False,
                    "missing_extra": True,
                    "attachment_path": "",
                    "extra_paths": [],
                    "mail_uid": 4050,
                    "mail_subject": "江苏省收费公路通行费电子票据",
                    "mail_date": "2025-12-26",
                    "mail_sender": "jsgs96777fapiao@mail.fapiao.js96777.com",
                    "parse_success": True,
                    "parse_note": "旧记录",
                    "review_status": "to_review",
                })

                recorded = cli._process_email(
                    cli.MailMessage(uid=4050, raw_msg=msg),
                    StaticAttachmentHandler(attachments_root, attachments),
                    StaticParser(parser_info),
                    NoopLinkDownloader(),
                    db,
                    {"toll": {"keywords": ["通行费"], "extra_name": "行程单"}},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertTrue((runtime / row["attachment_path"]).exists())
            extra_paths = json.loads(row["extra_paths"]) if isinstance(row["extra_paths"], str) else row["extra_paths"]
            self.assertEqual(len(extra_paths), 1)
            self.assertTrue((runtime / extra_paths[0]).exists())
            self.assertTrue(row["has_extra"])
            self.assertFalse(row["missing_extra"])

    def test_process_email_keeps_rows_when_seller_conflicts_without_shared_code(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "invoice.pdf"
            src.write_bytes(b"%PDF- invoice")
            msg = email.message.EmailMessage()
            msg["Subject"] = "Invoice reminder"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Fri, 16 Oct 2025 10:00:00 +0800"
            attachment = Attachment(
                file_path=str(src),
                original_name="invoice.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=True,
                is_extra=False,
            )
            db = InvoiceDB(base / "invoices.db")
            db.insert_invoice({
                "invoice_number": "EMAIL001",
                "total_amount": "88.00",
                "seller_name": "旧销售方",
                "invoice_date": "2025-10-16",
                "review_status": "to_review",
            })

            recorded = cli._process_email(
                cli.MailMessage(uid=101, raw_msg=msg),
                StaticAttachmentHandler(base, [attachment]),
                StaticParser(InvoiceInfo(
                    invoice_number="EMAIL001",
                    invoice_code="31001519300050031029",
                    invoice_date="2025-10-16",
                    total_amount="88.00",
                    seller_name="新销售方",
                    buyer_name="购买方",
                    invoice_type="电子发票",
                    parse_success=True,
                )),
                NoopLinkDownloader(),
                db,
                {},
            )
            rows = db.get_all_invoices()
            db.close()

            # The stored row has no invoice_code, so number+amount cannot prove
            # it is the same document as the parsed invoice: keep both rows
            # instead of silently merging two different sellers' invoices.
            by_seller = {row["seller_name"]: row for row in rows}
            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 2)
            self.assertEqual(set(by_seller), {"旧销售方", "新销售方"})
            self.assertEqual(by_seller["旧销售方"]["invoice_number"], "EMAIL001")
            self.assertEqual(by_seller["旧销售方"]["total_amount"], "88.00")
            self.assertFalse(by_seller["旧销售方"]["invoice_code"])
            self.assertEqual(
                by_seller["新销售方"]["invoice_code"], "31001519300050031029"
            )
            self.assertEqual(by_seller["新销售方"]["buyer_name"], "购买方")

    def test_standalone_hotel_folio_attachment_is_recorded_as_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "hotel_folio.pdf"
            src.write_bytes(b"%PDF- folio")
            msg = email.message.EmailMessage()
            msg["Subject"] = "Your hotel folio"
            msg["From"] = "hotel@example.sg"
            msg["Date"] = "Fri, 16 Oct 2025 10:00:00 +0800"
            attachment = Attachment(
                file_path=str(src),
                original_name="hotel_folio.pdf",
                content_type="application/pdf",
                size=src.stat().st_size,
                is_invoice=False,
                is_extra=True,
            )
            db = InvoiceDB(base / "invoices.db")

            recorded = cli._process_email(
                cli.MailMessage(uid=100, raw_msg=msg),
                StaticAttachmentHandler(base, [attachment]),
                StaticParser(InvoiceInfo(parse_success=False, parse_note="内容不像发票")),
                NoopLinkDownloader(),
                db,
                {"hotel": {"keywords": ["hotel"], "extra_name": "水单"}},
            )
            rows = db.get_all_invoices()
            db.close()

            self.assertEqual(recorded, 1)
            self.assertEqual(rows[0]["category"], "酒店住宿")
            self.assertEqual(rows[0]["invoice_type"], "海外凭证/收据")
            self.assertFalse(rows[0]["missing_extra"])

    def test_unbalanced_parentheses_repair_seller(self):
        """测试 1：缺中文右括号时自动补全"""
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方名称：南京市钾程水饺店（有限合伙",
            "统一社会信用代码：91320000123456789A",
            "购买方名称：远景智能零碳（江苏）科技有限公司",
            "发票号码：2632200002260046326",
            "开票日期：2026年03月24日",
            "价税合计（小写）¥30.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)
        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))
        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市钾程水饺店（有限合伙）")
        self.assertEqual(info.buyer_name, "远景智能零碳（江苏）科技有限公司")

    def test_balanced_parentheses_no_double_repair(self):
        """测试 2：完整括号不重复补"""
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方名称：南京市钾程水饺店（有限合伙）",
            "统一社会信用代码：91320000123456789A",
            "购买方名称：远景智能零碳（江苏）科技有限公司",
            "发票号码：2632200002260046326",
            "开票日期：2026年03月24日",
            "价税合计（小写）¥30.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)
        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))
        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市钾程水饺店（有限合伙）")

    def test_unbalanced_english_parentheses_repair(self):
        """测试 3：英文括号缺失时也能补"""
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方名称：南京市钾程水饺店(有限合伙",
            "统一社会信用代码：91320000123456789A",
            "购买方名称：远景智能零碳（江苏）科技有限公司",
            "发票号码：2632200002260046326",
            "开票日期：2026年03月24日",
            "价税合计（小写）¥30.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)
        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))
        self.assertTrue(info.parse_success)
        self.assertEqual(info.seller_name, "南京市钾程水饺店(有限合伙)")

    def test_unbalanced_parentheses_no_repair_for_general_remarks(self):
        """测试 4：不应乱补普通文本"""
        text = "\n".join([
            "电子发票（普通发票）",
            "销售方名称：南京市钾程水饺店（测试数据",
            "统一社会信用代码：91320000123456789A",
            "购买方名称：远景智能零碳（江苏）科技有限公司",
            "发票号码：2632200002260046326",
            "开票日期：2026年03月24日",
            "价税合计（小写）¥30.00",
        ])
        parser = InvoiceParser()
        fake_plumber = _FakePdfPlumber(text)
        with tempfile.TemporaryDirectory() as td, patch.object(parser, "_plumber", return_value=fake_plumber):
            pdf_path = Path(td) / "invoice.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 synthetic")
            info = parser.parse_pdf(str(pdf_path))
        self.assertTrue(info.parse_success)
        # 括号内不是组织后缀，不应补右括号
        self.assertEqual(info.seller_name, "南京市钾程水饺店（测试数据")

    def test_didi_evidence_matching_by_invoice_number(self):
        """测试 1：滴滴行程单按发票号匹配仍然有效"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir(parents=True)
            evidence = import_dir / "滴滴行程单_2532700001694376933.pdf"
            evidence.write_bytes(b"%PDF- trip evidence")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "2532700001694376933",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                # Mock parse_pdf returning a non-success parse (evidence typically fails standard invoice parse)
                parser = StaticParser(InvoiceInfo(parse_success=False, parse_note="行程单无标准发票号"))
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()
                updated = db.get_invoice(invoice_id)

            self.assertEqual(stats["added"], 0)
            self.assertEqual(stats["new_invoice_ids"], [])
            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(updated["extra_paths"])
            self.assertEqual(len(extra_paths), 1)

    def test_same_mail_extra_file_attaches_to_multiple_invoices(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            evidence_file = attachments_dir / "trip.pdf"
            evidence_file.write_bytes(b"%PDF-evidence")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id_1 = db.insert_invoice({
                    "invoice_number": "SHARED001",
                    "invoice_code": "001",
                    "invoice_date": "2026-05-18",
                    "total_amount": "88.00",
                    "seller_name": "Shared Seller A",
                    "invoice_type": "电子发票",
                    "extra_paths": [],
                    "has_extra": False,
                    "missing_extra": True,
                })
                invoice_id_2 = db.insert_invoice({
                    "invoice_number": "SHARED002",
                    "invoice_code": "002",
                    "invoice_date": "2026-05-18",
                    "total_amount": "188.00",
                    "seller_name": "Shared Seller B",
                    "invoice_type": "电子发票",
                    "extra_paths": [],
                    "has_extra": False,
                    "missing_extra": True,
                })

                attachment = Attachment(
                    file_path=str(evidence_file),
                    original_name="trip.pdf",
                    content_type="application/pdf",
                    size=evidence_file.stat().st_size,
                    is_invoice=False,
                    is_extra=True,
                )
                cli._attach_email_extras_to_invoice(
                    db=db,
                    invoice_id=invoice_id_1,
                    extra_files=[attachment],
                    code="001",
                    inv_date="2026-05-18",
                    att_base=attachments_dir,
                    category="餐饮",
                    total_amount="88.00",
                    invoice_number="SHARED001",
                    kept_paths=set(),
                )
                cli._attach_email_extras_to_invoice(
                    db=db,
                    invoice_id=invoice_id_2,
                    extra_files=[attachment],
                    code="002",
                    inv_date="2026-05-18",
                    att_base=attachments_dir,
                    category="餐饮",
                    total_amount="188.00",
                    invoice_number="SHARED002",
                    kept_paths=set(),
                )
                rows = sorted(db.get_all_invoices(), key=lambda row: row["id"])

            self.assertEqual(len(rows), 2)
            for row in rows:
                extra_paths = json.loads(row["extra_paths"])
                self.assertEqual(len(extra_paths), 1)
                self.assertTrue((runtime / extra_paths[0]).exists())
                self.assertTrue(row["has_extra"])
                self.assertFalse(row["missing_extra"])

    def test_email_image_attachment_is_recorded_as_pending_manual(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            image_file = attachments_dir / "IMG_001.jpg"
            image_file.write_bytes(b"\xff\xd8\xff synthetic image")
            attachments = [
                Attachment(file_path=str(image_file), original_name="IMG_001.jpg", content_type="image/jpeg", size=image_file.stat().st_size, is_invoice=False, is_extra=False),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "plain photo receipt"
            msg["From"] = "sender@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=778, raw_msg=msg)

            parser = StaticParser(InvoiceInfo(parse_success=False, parse_note="not invoice"))

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                handler = StaticAttachmentHandler(attachments_dir, attachments)
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "图片待识别")
            self.assertIn("图片待识别", rows[0]["parse_note"])
            self.assertFalse(rows[0]["parse_success"])
            stored_path = runtime / rows[0]["attachment_path"]
            self.assertTrue(stored_path.exists())
            self.assertEqual(stored_path.read_bytes(), b"\xff\xd8\xff synthetic image")

    def test_receipt_duplicate_scan_is_deduped_by_hash_and_source(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            receipt_file1 = attachments_dir / "receipt1.pdf"
            receipt_file1.write_bytes(b"%PDF-receipt-same")
            receipt_file2 = attachments_dir / "receipt2.pdf"
            receipt_file2.write_bytes(b"%PDF-receipt-same")

            msg1 = email.message.EmailMessage()
            msg1["Subject"] = "hotel receipt"
            msg1["From"] = "hotel@example.com"
            msg1["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            msg2 = email.message.EmailMessage()
            msg2["Subject"] = "hotel receipt"
            msg2["From"] = "hotel@example.com"
            msg2["Date"] = "Mon, 18 May 2026 10:05:00 +0800"

            attachment1 = Attachment(
                file_path=str(receipt_file1),
                original_name="receipt.pdf",
                content_type="application/pdf",
                size=receipt_file1.stat().st_size,
                is_invoice=False,
                is_extra=True,
            )
            attachment2 = Attachment(
                file_path=str(receipt_file2),
                original_name="receipt.pdf",
                content_type="application/pdf",
                size=receipt_file2.stat().st_size,
                is_invoice=False,
                is_extra=True,
            )

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                handler1 = StaticAttachmentHandler(attachments_dir, [attachment1])
                handler2 = StaticAttachmentHandler(attachments_dir, [attachment2])
                cli._process_email(
                    msg=cli.MailMessage(uid=900, raw_msg=msg1),
                    att_handler=handler1,
                    parser=StaticParser(InvoiceInfo(parse_success=False, parse_note="not invoice")),
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                    mailbox_key="account_a",
                )
                cli._process_email(
                    msg=cli.MailMessage(uid=900, raw_msg=msg2),
                    att_handler=handler2,
                    parser=StaticParser(InvoiceInfo(parse_success=False, parse_note="not invoice")),
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                    mailbox_key="account_a",
                )
                rows = db.get_all_invoices()

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "\u6d77\u5916\u51ed\u8bc1/\u6536\u636e")
            self.assertTrue(rows[0]["file_hash"])
            self.assertTrue((runtime / rows[0]["attachment_path"]).exists())

    def test_didi_evidence_matching_by_date_and_amount(self):
        """测试 2：滴滴行程单无发票号时，用日期 + 金额 + 滴滴关键词唯一匹配"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir(parents=True)
            evidence = import_dir / "滴滴行程单.pdf"
            # Simulate parsed raw_text containing dates and amounts
            raw_text = "滴滴出行行程单 日期：2025-12-20 金额：1142.81"
            evidence.write_bytes(b"%PDF- trip evidence text")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "2532700001694376933",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                parser = StaticParser(InvoiceInfo(
                    parse_success=False,
                    parse_note="行程单无标准发票号",
                    raw_text=raw_text
                ))
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()
                updated = db.get_invoice(invoice_id)

            self.assertEqual(stats["added"], 0)
            self.assertEqual(stats["new_invoice_ids"], [])
            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(updated["extra_paths"])
            self.assertEqual(len(extra_paths), 1)
            self.assertIn("2532700001694376933_证明材料.pdf", extra_paths[0])

    def test_evidence_amount_candidates_support_integer_and_currency_forms(self):
        samples = {
            "滴滴行程单 2026-06-01 实付 ¥35": "35.00",
            "高德打车 2026年6月1日 合计35元": "35.00",
            "T3出行 金额 RMB 35.0": "35.00",
            "出租车 总计 CNY 35": "35.00",
        }
        for text, expected in samples.items():
            with self.subTest(text=text):
                self.assertIn(
                    expected,
                    cli._extract_amount_candidates_for_evidence(text),
                )

    def test_evidence_amount_candidates_ignore_long_order_numbers(self):
        self.assertEqual(
            cli._extract_amount_candidates_for_evidence(
                "滴滴行程单 2026-06-01 订单号 2026060112345678"
            ),
            [],
        )

    def test_transport_evidence_integer_amount_matches_by_date_and_context(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            evidence = base / "stored.pdf"
            evidence.write_bytes(b"%PDF- evidence")
            parsed = InvoiceInfo(
                parse_success=False,
                raw_text="滴滴行程单 2026-06-01 实付 ¥35",
            )
            with InvoiceDB(base / "invoices.db") as db:
                invoice_id = db.insert_invoice({
                    "invoice_number": "INTEGER-AMOUNT-001",
                    "invoice_date": "2026-06-01",
                    "total_amount": "35.00",
                    "seller_name": "Synthetic Taxi",
                    "category": "出租车",
                })
                matched, status = cli._find_matching_invoice_for_evidence(
                    db,
                    parsed,
                    evidence,
                )

            self.assertIsNone(status)
            self.assertEqual(matched["id"], invoice_id)

    def test_evidence_matching_uses_original_source_name_hints(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            stored_file = base / "stored.pdf"
            stored_file.write_bytes(b"%PDF- evidence")
            parsed = InvoiceInfo(parse_success=False, parse_note="", raw_text="")

            with InvoiceDB(runtime / "invoices.db") as db:
                invoice_id = db.insert_invoice({
                    "invoice_number": "DIDI-SOURCE-001",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                })
                matched, status = cli._find_matching_invoice_for_evidence(
                    db,
                    parsed,
                    stored_file,
                    source_name="滴滴行程单_2025-12-20_1142.81.pdf",
                )

            self.assertIsNone(status)
            self.assertEqual(matched["id"], invoice_id)

    def test_didi_evidence_matching_multiple_candidates_fails(self):
        """测试 3：候选多张时不自动关联"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir(parents=True)
            evidence = import_dir / "滴滴行程单.pdf"
            raw_text = "滴滴出行行程单 日期：2025-12-20 金额：1142.81"
            evidence.write_bytes(b"%PDF- trip evidence text")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "11111111",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                db.insert_invoice({
                    "invoice_number": "22222222",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                parser = StaticParser(InvoiceInfo(
                    parse_success=False,
                    parse_note="行程单无标准发票号",
                    raw_text=raw_text
                ))
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(stats["pending_manual"], 1)
            self.assertEqual(len(rows), 3)  # Two standard invoices + one pending manual evidence
            evidence_row = [r for r in rows if r["invoice_type"] == "待关联证明材料"][0]
            self.assertIn("疑似滴滴/出租车证明材料，但匹配到多张候选发票，请人工关联", evidence_row["parse_note"])

    def test_non_evidence_failed_pdf_is_not_associated(self):
        """测试 4：普通解析失败 PDF 不应误判为行程单"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_invoices"
            import_dir.mkdir(parents=True)
            unknown_pdf = import_dir / "unknown.pdf"
            unknown_pdf.write_bytes(b"%PDF- bad file")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                # Target candidates with date and amount matching to try to trigger it
                db.insert_invoice({
                    "invoice_number": "2532700001694376933",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                parser = StaticParser(InvoiceInfo(
                    parse_success=False,
                    parse_note="无法解析发票内容",
                    raw_text="Random text here dated 2025-12-20 with amount 1142.81"
                ))
                stats = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                rows = db.get_all_invoices()

            self.assertEqual(stats["pending_manual"], 1)
            self.assertEqual(len(rows), 2)
            evidence_row = [r for r in rows if r["invoice_type"] == "本地导入待处理"][0]
            self.assertNotIn("待关联证明材料", evidence_row["invoice_type"])

    def test_duplicate_evidence_import_is_idempotent(self):
        """测试 5：重复导入同一行程单不重复写入 extra_paths"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            import_dir = base / "local_evidence"
            import_dir.mkdir(parents=True)
            evidence = import_dir / "滴滴行程单_2532700001694376933.pdf"
            evidence.write_bytes(b"%PDF- trip evidence content")

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                invoice_id = db.insert_invoice({
                    "invoice_number": "2532700001694376933",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })
                parser = StaticParser(InvoiceInfo(parse_success=False, parse_note="行程单"))
                # Import once
                stats1 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                # Import twice
                stats2 = cli._import_local_directory(
                    import_dir=import_dir,
                    db=db,
                    parser=parser,
                    categories={},
                    att_dir=runtime / "attachments",
                )
                updated = db.get_invoice(invoice_id)

            self.assertEqual(stats1["added"], 0)
            self.assertEqual(stats1["new_invoice_ids"], [])
            self.assertEqual(stats2["duplicates"], 1)
            extra_paths = json.loads(updated["extra_paths"])
            self.assertEqual(len(extra_paths), 1)

    def test_email_attachment_classification_for_extra_files(self):
        """测试 1：邮箱附件分类"""
        from scripts.invoice_fetch.attachment_handler import AttachmentHandler
        import email.message
        msg = email.message.EmailMessage()
        msg["Subject"] = "发票行程单邮件"
        msg["From"] = "user@example.com"
        msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"

        attachments_to_add = [
            ("用车明细.pdf", b"%PDF-detail"),
            ("行程记录.pdf", b"%PDF-record"),
            ("ride_detail.pdf", b"%PDF-ride"),
            ("invoice.pdf", b"%PDF-invoice"),
            ("发票_行程单.pdf", b"%PDF-both"),
        ]
        for filename, data in attachments_to_add:
            msg.add_attachment(data, maintype="application", subtype="pdf", filename=filename)

        with tempfile.TemporaryDirectory() as td:
            handler = AttachmentHandler(td)
            extracted = handler.extract(msg, mail_uid=123, date_str="2026-06-06")

            by_name = {a.original_name: a for a in extracted}

            self.assertIn("用车明细.pdf", by_name)
            self.assertTrue(by_name["用车明细.pdf"].is_extra)
            self.assertFalse(by_name["用车明细.pdf"].is_invoice)

            self.assertIn("行程记录.pdf", by_name)
            self.assertTrue(by_name["行程记录.pdf"].is_extra)
            self.assertFalse(by_name["行程记录.pdf"].is_invoice)

            self.assertIn("ride_detail.pdf", by_name)
            self.assertTrue(by_name["ride_detail.pdf"].is_extra)
            self.assertFalse(by_name["ride_detail.pdf"].is_invoice)

            self.assertIn("invoice.pdf", by_name)
            self.assertFalse(by_name["invoice.pdf"].is_extra)
            self.assertTrue(by_name["invoice.pdf"].is_invoice)

            self.assertIn("发票_行程单.pdf", by_name)
            self.assertTrue(by_name["发票_行程单.pdf"].is_extra)
            self.assertFalse(by_name["发票_行程单.pdf"].is_invoice)

            invoice_pdfs = [a for a in extracted if a.is_invoice and a.file_path.lower().endswith(".pdf")]
            self.assertEqual(len(invoice_pdfs), 1)
            self.assertEqual(invoice_pdfs[0].original_name, "invoice.pdf")

    def test_same_email_invoice_and_itinerary_import(self):
        """测试 2：同一封邮件发票 + 行程单入库"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            inv_file = attachments_dir / "invoice.pdf"
            inv_file.write_bytes(b"%PDF-invoice")
            iti_file = attachments_dir / "用车明细.pdf"
            iti_file.write_bytes(b"%PDF-iti")

            attachments = [
                Attachment(file_path=str(inv_file), original_name="invoice.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(iti_file), original_name="用车明细.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "滴滴打车发票及明细"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=101, raw_msg=msg)

            parser = StaticParser(InvoiceInfo(
                invoice_number="DIDI999888",
                invoice_code="11002233",
                invoice_date="2025-12-20",
                total_amount="123.45",
                seller_name="南京滴滴出行科技有限公司",
                invoice_type="电子发票",
                parse_success=True,
            ))
            handler = StaticAttachmentHandler(attachments_dir, attachments)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_number"], "DIDI999888")
            self.assertEqual(rows[0]["category"], "出租车")

            extra_paths = json.loads(rows[0]["extra_paths"])
            self.assertEqual(len(extra_paths), 1)
            self.assertIn("DIDI999888_证明材料.pdf", extra_paths[0].replace("\\", "/"))
            self.assertTrue(rows[0]["has_extra"])
            self.assertFalse(rows[0]["missing_extra"])

    def test_email_zip_itinerary_survives_invoice_processing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir(parents=True)

            archive = base / "itinerary.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("行程单.png", b"\x89PNG\r\n\x1a\ntrip image")

            msg = email.message.EmailMessage()
            msg["Subject"] = "滴滴打车发票及行程单"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0000"
            msg.add_attachment(
                b"%PDF- invoice", maintype="application", subtype="pdf", filename="发票.pdf"
            )
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename="itinerary.zip"
            )
            mail_msg = cli.MailMessage(uid=2027, raw_msg=msg)
            parser = StaticParser(InvoiceInfo(
                invoice_number="ZIP-ITINERARY-2026",
                invoice_code="ZIP-ITINERARY-CODE",
                invoice_date="2026-05-18",
                total_amount="88.00",
                seller_name="南京滴滴出行科技有限公司",
                invoice_type="电子发票",
                parse_success=True,
            ))

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=AttachmentHandler(attachments_dir),
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()
                evidence_paths = []
                for row in rows:
                    paths = [row.get("attachment_path") or ""]
                    extras = row.get("extra_paths") or []
                    if isinstance(extras, str):
                        extras = json.loads(extras)
                    for path in paths + extras:
                        if str(path).lower().endswith(".png"):
                            evidence_paths.append(runtime / path)

            invoice_row = next(row for row in rows if row["invoice_number"] == "ZIP-ITINERARY-2026")

            self.assertGreaterEqual(recorded, 1)
            self.assertTrue(any(path and path.exists() for path in evidence_paths))
            self.assertTrue(invoice_row["attachment_path"])

    def test_email_over_limit_zip_is_preserved_in_manual_review_with_invoice(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir(parents=True)

            archive = base / "proofs.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                for index in range(21):
                    zf.writestr(f"proof_{index}.png", b"\x89PNG\r\n\x1a\nimage")

            msg = email.message.EmailMessage()
            msg["Subject"] = "报销发票和行程材料"
            msg["From"] = "traveler@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0000"
            msg.add_attachment(
                b"%PDF- invoice", maintype="application", subtype="pdf", filename="发票.pdf"
            )
            msg.add_attachment(
                archive.read_bytes(), maintype="application", subtype="zip", filename="proofs.zip"
            )
            mail_msg = cli.MailMessage(uid=2026, raw_msg=msg)
            parser = StaticParser(InvoiceInfo(
                invoice_number="ZIP-REVIEW-2026",
                invoice_date="2026-05-18",
                total_amount="88.00",
                seller_name="Synthetic Seller",
                invoice_type="电子发票",
                parse_success=True,
            ))
            downloader = NoopLinkDownloader()

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=AttachmentHandler(attachments_dir),
                    parser=parser,
                    link_dl=downloader,
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            by_type = {row["invoice_type"]: row for row in rows}
            self.assertEqual(recorded, 2)
            self.assertIn("ZIP待人工检查", by_type)
            self.assertIn("ZIP-REVIEW-2026", {row["invoice_number"] for row in rows})
            archive_row = by_type["ZIP待人工检查"]
            self.assertFalse(archive_row["parse_success"])
            self.assertEqual(archive_row["review_status"], "to_review")
            self.assertIn("最多 20 个文件", archive_row["parse_note"])
            self.assertTrue((runtime / archive_row["attachment_path"]).exists())
            self.assertEqual(list(attachments_dir.rglob("*.png")), [])
            self.assertEqual(downloader.last_process_outcome, "manual_required")

    def test_multi_invoice_email_keeps_unmatched_evidence_pending(self):
        class MappingParser:
            def parse_pdf(self, path):
                name = Path(path).name
                if name == "invoice-a.pdf":
                    return InvoiceInfo(
                        invoice_number="MULTI-A-001",
                        invoice_date="2026-06-01",
                        total_amount="35.00",
                        seller_name="Synthetic Seller A",
                        invoice_type="电子发票",
                        parse_success=True,
                    )
                return InvoiceInfo(
                    invoice_number="MULTI-B-002",
                    invoice_date="2026-06-02",
                    total_amount="45.00",
                    seller_name="Synthetic Seller B",
                    invoice_type="电子发票",
                    parse_success=True,
                )

        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir(parents=True)
            invoice_a = attachments_dir / "invoice-a.pdf"
            invoice_b = attachments_dir / "invoice-b.pdf"
            evidence = attachments_dir / "用车明细.pdf"
            invoice_a.write_bytes(b"%PDF-invoice-a")
            invoice_b.write_bytes(b"%PDF-invoice-b")
            evidence.write_bytes(b"%PDF-evidence")
            attachments = [
                Attachment(
                    file_path=str(invoice_a),
                    original_name=invoice_a.name,
                    content_type="application/pdf",
                    size=invoice_a.stat().st_size,
                    is_invoice=True,
                ),
                Attachment(
                    file_path=str(invoice_b),
                    original_name=invoice_b.name,
                    content_type="application/pdf",
                    size=invoice_b.stat().st_size,
                    is_invoice=True,
                ),
                Attachment(
                    file_path=str(evidence),
                    original_name=evidence.name,
                    content_type="application/pdf",
                    size=evidence.stat().st_size,
                    is_extra=True,
                ),
            ]
            msg = email.message.EmailMessage()
            msg["Subject"] = "两张电子发票及用车明细"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 1 Jun 2026 10:00:00 +0800"

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(
                cli, "RUNTIME_DIR", runtime
            ):
                recorded = cli._process_email(
                    msg=cli.MailMessage(uid=1901, raw_msg=msg),
                    att_handler=StaticAttachmentHandler(attachments_dir, attachments),
                    parser=MappingParser(),
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                    mailbox_key="account_a",
                )
                rows = db.get_all_invoices()

            standard_rows = [
                row for row in rows if row["invoice_type"] == "电子发票"
            ]
            pending_rows = [
                row for row in rows if row["invoice_type"] == "待关联证明材料"
            ]
            self.assertEqual(recorded, 3)
            self.assertEqual(len(standard_rows), 2)
            self.assertEqual(len(pending_rows), 1)
            self.assertTrue(all(json.loads(row["extra_paths"]) == [] for row in standard_rows))
            self.assertTrue((runtime / pending_rows[0]["attachment_path"]).exists())

    def test_multi_invoice_email_attaches_only_uniquely_named_evidence(self):
        class MappingParser:
            def parse_pdf(self, path):
                if Path(path).name == "invoice-a.pdf":
                    return InvoiceInfo(
                        invoice_number="MATCH-A-001",
                        invoice_date="2026-06-01",
                        total_amount="35.00",
                        seller_name="Synthetic Seller A",
                        invoice_type="电子发票",
                        parse_success=True,
                    )
                return InvoiceInfo(
                    invoice_number="MATCH-B-002",
                    invoice_date="2026-06-02",
                    total_amount="45.00",
                    seller_name="Synthetic Seller B",
                    invoice_type="电子发票",
                    parse_success=True,
                )

        with tempfile.TemporaryDirectory() as td:
            runtime = Path(td) / "runtime"
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir(parents=True)
            files = {
                "invoice-a.pdf": b"%PDF-invoice-a",
                "invoice-b.pdf": b"%PDF-invoice-b",
                "行程单_MATCH-A-001.pdf": b"%PDF-evidence-a",
                "行程单_MATCH-B-002.pdf": b"%PDF-evidence-b",
            }
            attachments = []
            for name, content in files.items():
                path = attachments_dir / name
                path.write_bytes(content)
                attachments.append(
                    Attachment(
                        file_path=str(path),
                        original_name=name,
                        content_type="application/pdf",
                        size=path.stat().st_size,
                        is_invoice=name.startswith("invoice-"),
                        is_extra=name.startswith("行程单_"),
                    )
                )
            msg = email.message.EmailMessage()
            msg["Subject"] = "两张电子发票及各自行程单"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 1 Jun 2026 10:00:00 +0800"

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(
                cli, "RUNTIME_DIR", runtime
            ):
                cli._process_email(
                    msg=cli.MailMessage(uid=1902, raw_msg=msg),
                    att_handler=StaticAttachmentHandler(attachments_dir, attachments),
                    parser=MappingParser(),
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                    mailbox_key="account_a",
                )
                rows = sorted(db.get_all_invoices(), key=lambda row: row["invoice_number"])

            self.assertEqual(len(rows), 2)
            for row in rows:
                extra_paths = json.loads(row["extra_paths"])
                self.assertEqual(len(extra_paths), 1)
                self.assertIn(row["invoice_number"], extra_paths[0])
                self.assertTrue((runtime / extra_paths[0]).exists())

    def test_multi_invoice_email_matches_evidence_by_unique_date_and_amount(self):
        invoice_a = InvoiceInfo(
            invoice_number="DATE-A-001",
            invoice_date="2026-06-01",
            total_amount="35.00",
            parse_success=True,
        )
        invoice_b = InvoiceInfo(
            invoice_number="DATE-B-002",
            invoice_date="2026-06-02",
            total_amount="45.00",
            parse_success=True,
        )
        extra = Attachment(
            file_path="滴滴行程单_2026-06-01_实付35元.pdf",
            original_name="滴滴行程单_2026-06-01_实付35元.pdf",
            content_type="application/pdf",
            size=1,
            is_extra=True,
        )

        matched, unmatched = cli._match_email_extras_to_invoices(
            [extra],
            [invoice_a, invoice_b],
        )

        self.assertEqual(matched[id(invoice_a)], [extra])
        self.assertNotIn(id(invoice_b), matched)
        self.assertEqual(unmatched, [])

    def test_multi_invoice_email_does_not_match_ambiguous_date_and_amount(self):
        invoice_a = InvoiceInfo(
            invoice_number="AMB-A-001",
            invoice_date="2026-06-01",
            total_amount="35.00",
            parse_success=True,
        )
        invoice_b = InvoiceInfo(
            invoice_number="AMB-B-002",
            invoice_date="2026-06-01",
            total_amount="35.00",
            parse_success=True,
        )
        extra = Attachment(
            file_path="滴滴行程单_2026-06-01_实付35元.pdf",
            original_name="滴滴行程单_2026-06-01_实付35元.pdf",
            content_type="application/pdf",
            size=1,
            is_extra=True,
        )

        matched, unmatched = cli._match_email_extras_to_invoices(
            [extra],
            [invoice_a, invoice_b],
        )

        self.assertEqual(matched, {})
        self.assertEqual(unmatched, [extra])

    def test_link_downloaded_invoice_with_email_extra_updates_extra_flags(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir(parents=True)

            downloaded_file = base / "downloaded-invoice.pdf"
            downloaded_file.write_bytes(b"%PDF-downloaded-invoice")
            extra_file = base / "用车明细.pdf"
            extra_file.write_bytes(b"%PDF-trip-detail")

            class StaticLinkDownloader:
                def download_from_email(self, *args, **kwargs):
                    return [
                        DownloadedFile(
                            url="https://example.invalid/synthetic-invoice",
                            file_path=str(downloaded_file),
                            filename=downloaded_file.name,
                            size=downloaded_file.stat().st_size,
                            is_invoice=True,
                        )
                    ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "电子发票及用车明细"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            attachment = Attachment(
                file_path=str(extra_file),
                original_name="用车明细.pdf",
                content_type="application/pdf",
                size=extra_file.stat().st_size,
                is_invoice=False,
                is_extra=True,
            )
            parser = StaticParser(InvoiceInfo(
                invoice_number="LINK-EXTRA-001",
                invoice_code="LINKCODE001",
                invoice_date="2026-05-18",
                total_amount="88.00",
                seller_name="Synthetic Mobility Seller",
                invoice_type="电子发票",
                parse_success=True,
            ))

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=cli.MailMessage(uid=102, raw_msg=msg),
                    att_handler=StaticAttachmentHandler(attachments_dir, [attachment]),
                    parser=parser,
                    link_dl=StaticLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(json.loads(rows[0]["extra_paths"])), 1)
            self.assertTrue(rows[0]["has_extra"])
            self.assertFalse(rows[0]["missing_extra"])

    def test_duplicate_email_scanning_does_not_duplicate_extra_paths(self):
        """测试 3：重复扫描同一封邮件不重复 extra_paths"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            inv_file = attachments_dir / "invoice.pdf"
            inv_file.write_bytes(b"%PDF-invoice")
            iti_file = attachments_dir / "用车明细.pdf"
            iti_file.write_bytes(b"%PDF-iti")

            attachments = [
                Attachment(file_path=str(inv_file), original_name="invoice.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(iti_file), original_name="用车明细.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "滴滴打车发票及明细"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=101, raw_msg=msg)

            parser = StaticParser(InvoiceInfo(
                invoice_number="DIDI999888",
                invoice_code="11002233",
                invoice_date="2025-12-20",
                total_amount="123.45",
                seller_name="南京滴滴出行科技有限公司",
                invoice_type="电子发票",
                parse_success=True,
            ))

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                handler1 = StaticAttachmentHandler(attachments_dir, attachments)
                cli._process_email(
                    msg=mail_msg,
                    att_handler=handler1,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )

                inv_file2 = attachments_dir / "invoice2.pdf"
                inv_file2.write_bytes(b"%PDF-invoice")
                iti_file2 = attachments_dir / "用车明细2.pdf"
                iti_file2.write_bytes(b"%PDF-iti")
                attachments2 = [
                    Attachment(file_path=str(inv_file2), original_name="invoice2.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                    Attachment(file_path=str(iti_file2), original_name="用车明细2.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
                ]
                handler2 = StaticAttachmentHandler(attachments_dir, attachments2)
                cli._process_email(
                    msg=mail_msg,
                    att_handler=handler2,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )

                rows = db.get_all_invoices()

            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(rows[0]["extra_paths"])
            self.assertEqual(len(extra_paths), 1)

    def test_itinerary_only_email_matches_existing_invoice(self):
        """测试 4：只有行程单邮件，能匹配已有发票"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            iti_file = attachments_dir / "滴滴行程单_2025-12-20_1142.81.pdf"
            iti_file.write_bytes(b"%PDF-iti-content")

            attachments = [
                Attachment(file_path=str(iti_file), original_name="滴滴行程单_2025-12-20_1142.81.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "行程单"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=102, raw_msg=msg)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "DIDI111222",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })

                handler = StaticAttachmentHandler(attachments_dir, attachments)
                parser = StaticParser(InvoiceInfo(parse_success=False, parse_note="滴滴行程单"))

                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )

                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(rows[0]["extra_paths"])
            self.assertEqual(len(extra_paths), 1)
            self.assertIn("DIDI111222_证明材料", extra_paths[0])

    def test_unknown_failed_pdf_is_kept_without_being_attached(self):
        """测试 5：只有普通未知 PDF 邮件，不误判；原件保留为待人工处理"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            unknown_file = attachments_dir / "unknown.pdf"
            unknown_file.write_bytes(b"%PDF-unknown")

            attachments = [
                Attachment(file_path=str(unknown_file), original_name="unknown.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "未知邮件"
            msg["From"] = "stranger@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=103, raw_msg=msg)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                db.insert_invoice({
                    "invoice_number": "DIDI111222",
                    "invoice_date": "2025-12-20",
                    "total_amount": "1142.81",
                    "seller_name": "南京滴滴出行科技有限公司",
                    "category": "出租车",
                    "extra_paths": [],
                })

                handler = StaticAttachmentHandler(attachments_dir, attachments)
                parser = StaticParser(InvoiceInfo(parse_success=False, parse_note="解析失败"))

                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )

                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 2)
            existing = [r for r in rows if r["invoice_number"] == "DIDI111222"]
            self.assertEqual(len(existing), 1)
            extra_paths = json.loads(existing[0]["extra_paths"])
            self.assertEqual(len(extra_paths), 0)
            self.assertEqual(
                len([r for r in rows if r["invoice_type"] == "PDF待人工处理"]), 1
            )
            self.assertTrue(unknown_file.exists(), "解析失败的未知 PDF 也不能被删除")

    def test_failed_invoice_pdf_and_itinerary_extra(self):
        """单个解析失败 invoice_pdf + 一个行程单 extra"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            inv_file = attachments_dir / "failed_invoice.pdf"
            inv_file.write_bytes(b"%PDF-failed")
            iti_file = attachments_dir / "滴滴行程单.pdf"
            iti_file.write_bytes(b"%PDF-iti")

            attachments = [
                Attachment(file_path=str(inv_file), original_name="failed_invoice.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(iti_file), original_name="滴滴行程单.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "滴滴打车发票"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=201, raw_msg=msg)

            parser = StaticParser(InvoiceInfo(
                parse_success=False,
                parse_note="无法解析发票内容",
            ))
            handler = StaticAttachmentHandler(attachments_dir, attachments)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 2)
            self.assertEqual(len(rows), 2)
            by_type = {row["invoice_type"]: row for row in rows}
            self.assertIn("待关联证明材料", by_type)
            self.assertIn("PDF待人工处理", by_type)
            self.assertTrue((runtime / by_type["待关联证明材料"]["attachment_path"]).exists())
            self.assertTrue(inv_file.exists(), "解析失败的发票原件必须保留")

    def test_single_success_invoice_pdf_and_multiple_extras(self):
        """单个解析成功 invoice_pdf + 多个 extra，全部挂到该发票"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            inv_file = attachments_dir / "invoice.pdf"
            inv_file.write_bytes(b"%PDF-invoice")
            iti_file1 = attachments_dir / "行程单1.pdf"
            iti_file1.write_bytes(b"%PDF-iti1")
            iti_file2 = attachments_dir / "用车明细2.pdf"
            iti_file2.write_bytes(b"%PDF-iti2")

            attachments = [
                Attachment(file_path=str(inv_file), original_name="invoice.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(iti_file1), original_name="行程单1.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
                Attachment(file_path=str(iti_file2), original_name="用车明细2.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "发票行程单"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=202, raw_msg=msg)

            parser = StaticParser(InvoiceInfo(
                invoice_number="DIDI777",
                invoice_code="220033",
                invoice_date="2025-12-20",
                total_amount="100.00",
                seller_name="滴滴出行",
                invoice_type="电子发票",
                parse_success=True,
            ))
            handler = StaticAttachmentHandler(attachments_dir, attachments)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=parser,
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            extra_paths = json.loads(rows[0]["extra_paths"])
            self.assertEqual(len(extra_paths), 2)
            self.assertIn("DIDI777_证明材料.pdf", extra_paths[0].replace("\\", "/"))
            self.assertIn("DIDI777_证明材料_1.pdf", extra_paths[1].replace("\\", "/"))

    def test_multiple_success_invoice_pdfs_and_multiple_extras(self):
        """多个解析成功 invoice_pdf + 多个 extra，按发票号/日期金额唯一匹配，不能全量互挂"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()
            attachments_dir = runtime / "attachments"
            attachments_dir.mkdir()

            inv_file1 = attachments_dir / "invoice1.pdf"
            inv_file1.write_bytes(b"%PDF-invoice1")
            inv_file2 = attachments_dir / "invoice2.pdf"
            inv_file2.write_bytes(b"%PDF-invoice2")

            iti_file1 = attachments_dir / "行程单_DIDI001.pdf"
            iti_file1.write_bytes(b"%PDF-iti1")

            iti_file2 = attachments_dir / "行程单_DIDI002.pdf"
            iti_file2.write_bytes(b"%PDF-iti2")

            attachments = [
                Attachment(file_path=str(inv_file1), original_name="invoice1.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(inv_file2), original_name="invoice2.pdf", content_type="application/pdf", size=1024, is_invoice=True, is_extra=False),
                Attachment(file_path=str(iti_file1), original_name="行程单_DIDI001.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
                Attachment(file_path=str(iti_file2), original_name="行程单_DIDI002.pdf", content_type="application/pdf", size=1024, is_invoice=False, is_extra=True),
            ]

            msg = email.message.EmailMessage()
            msg["Subject"] = "发票行程单"
            msg["From"] = "didi@example.com"
            msg["Date"] = "Mon, 18 May 2026 10:00:00 +0800"
            mail_msg = cli.MailMessage(uid=203, raw_msg=msg)

            class MultiStaticParser:
                def parse_pdf(self, path):
                    if "invoice1.pdf" in path:
                        return InvoiceInfo(
                            invoice_number="DIDI001",
                            invoice_code="111",
                            invoice_date="2025-12-20",
                            total_amount="100.00",
                            seller_name="滴滴出行",
                            invoice_type="电子发票",
                            parse_success=True,
                        )
                    else:
                        return InvoiceInfo(
                            invoice_number="DIDI002",
                            invoice_code="222",
                            invoice_date="2025-12-20",
                            total_amount="200.00",
                            seller_name="滴滴出行",
                            invoice_type="电子发票",
                            parse_success=True,
                        )

            handler = StaticAttachmentHandler(attachments_dir, attachments)

            with InvoiceDB(runtime / "invoices.db") as db, patch.object(cli, "RUNTIME_DIR", runtime):
                recorded = cli._process_email(
                    msg=mail_msg,
                    att_handler=handler,
                    parser=MultiStaticParser(),
                    link_dl=NoopLinkDownloader(),
                    db=db,
                    categories={},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 2)
            self.assertEqual(len(rows), 2)

            rows = sorted(rows, key=lambda r: r["invoice_number"])
            self.assertEqual(rows[0]["invoice_number"], "DIDI001")
            self.assertEqual(rows[1]["invoice_number"], "DIDI002")

            extra_paths1 = json.loads(rows[0]["extra_paths"])
            extra_paths2 = json.loads(rows[1]["extra_paths"])

            self.assertEqual(len(extra_paths1), 1)
            self.assertEqual(len(extra_paths2), 1)

            self.assertIn("DIDI001_证明材料.pdf", extra_paths1[0].replace("\\", "/"))
            self.assertIn("DIDI002_证明材料.pdf", extra_paths2[0].replace("\\", "/"))

    def test_extract_item_names_cjk_asterisk(self):
        """测试从发票文本中提取前 3 个明细项目名称"""
        from scripts.invoice_fetch.invoice_parser import InvoiceParser
        parser = InvoiceParser()

        # Case 1: Standard header-based item extraction
        text1 = (
            "货物或应税劳务、服务名称   规格型号   单位   数量   单价   金额   税率   税额\n"
            "*餐饮服务*48元炒饭      无        份     1     48.00  48.00  6%     2.88\n"
            "*餐饮服务*可乐         无        瓶     1     10.00  10.00  6%     0.60\n"
            "合计                                                 58.00         3.48\n"
        )
        item_names1 = parser._extract_item_names(text1)
        self.assertEqual(item_names1, "*餐饮服务*48元炒饭, *餐饮服务*可乐")

        # Case 2: Max 3 items
        text2 = (
            "项目名称   金额\n"
            "项目A\n"
            "项目B\n"
            "项目C\n"
            "项目D\n"
            "合计\n"
        )
        item_names2 = parser._extract_item_names(text2)
        self.assertEqual(item_names2, "项目A, 项目B, 项目C")

        # Case 3: Whole-text scan fallback with asterisk patterns
        text3 = (
            "Some unrelated headers\n"
            "*餐饮*炒饭 其他干扰信息\n"
            "其他文本\n"
        )
        item_names3 = parser._extract_item_names(text3)
        self.assertEqual(item_names3, "*餐饮*炒饭")

    def test_classify_prioritizes_item_name(self):
        """测试消费类型分类优先级：项目名称强餐饮/交通关键词 > 销售方/主题"""
        # Define categories dict
        categories = {
            "transport": {"keywords": ["客运", "铁路"], "extra_name": ""},
            "dining": {"keywords": ["餐费", "餐饮"], "extra_name": ""},
        }

        # Case 1: Railway dining invoice (seller is railway, item is dining) -> "餐饮"
        cat, _, _ = cli._classify(
            subject="电子发票",
            sender="invoice@info.nuonuo.com",
            seller="北京京铁列车服务有限公司",
            categories=categories,
            item_name="*餐饮服务*炒饭",
            invoice_type="电子发票",
        )
        self.assertEqual(cat, "餐饮")

        # Case 2: Railway ticket invoice (seller is railway, item is transport) -> "交通"
        cat, _, _ = cli._classify(
            subject="电子发票",
            sender="12306@railway.com.cn",
            seller="中国国家铁路集团有限公司",
            categories=categories,
            item_name="*旅客运输服务*火车票",
            invoice_type="铁路电子客票",
        )
        self.assertEqual(cat, "交通")

        # Case 3: Empty item name fallback (based on seller keyword) -> "交通"
        cat_rail, _, _ = cli._classify(
            subject="电子发票",
            sender="12306@railway.com.cn",
            seller="中国国家铁路集团有限公司",
            categories=categories,
            item_name="",
        )
        self.assertEqual(cat_rail, "交通")

    def test_duplicate_backfill_dining_safe(self):
        """测试重复发票安全回填消费分类的逻辑"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()

            with InvoiceDB(runtime / "invoices.db") as db:
                # Insert V5 migration to ensure table is upgraded
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(db._conn)

                # Case 1: Existing invoice is "其他", review_status is "to_review", should backfill to "餐饮"
                inv_id1 = db.insert_invoice({
                    "invoice_number": "FP001",
                    "total_amount": "100.00",
                    "seller_name": "列车服务公司",
                    "category": "其他",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing1 = db.get_invoice(inv_id1)
                refreshed1 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing1,
                    invoice_number="FP001",
                    invoice_code="111",
                    invoice_date="2026-05-18",
                    amount="100.00",
                    total_amount="100.00",
                    seller_name="列车服务公司",
                    buyer_name="公司",
                    invoice_type="电子发票",
                    category="餐饮",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="重复发票",
                    item_name="*餐饮服务*炒饭",
                )
                self.assertTrue(refreshed1)
                updated1 = db.get_invoice(inv_id1)
                self.assertEqual(updated1["category"], "餐饮")
                self.assertEqual(updated1["item_name"], "*餐饮服务*炒饭")

                # Case 2: Existing invoice has non-empty valid category (e.g. "交通"), should NOT backfill to "餐饮"
                inv_id2 = db.insert_invoice({
                    "invoice_number": "FP002",
                    "total_amount": "200.00",
                    "seller_name": "列车服务公司",
                    "category": "交通",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing2 = db.get_invoice(inv_id2)
                refreshed2 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing2,
                    invoice_number="FP002",
                    invoice_code="222",
                    invoice_date="2026-05-18",
                    amount="200.00",
                    total_amount="200.00",
                    seller_name="列车服务公司",
                    buyer_name="公司",
                    invoice_type="电子发票",
                    category="餐饮",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="重复发票",
                    item_name="*餐饮服务*餐费",
                )
                self.assertTrue(refreshed2)
                updated2 = db.get_invoice(inv_id2)
                self.assertEqual(updated2["category"], "交通")  # Preserved

                # Case 3: Existing invoice is approved/claimed, should NOT backfill to "餐饮"
                inv_id3 = db.insert_invoice({
                    "invoice_number": "FP003",
                    "total_amount": "300.00",
                    "seller_name": "列车服务公司",
                    "category": "未分类",
                    "review_status": "approved",
                    "item_name": "",
                })
                existing3 = db.get_invoice(inv_id3)
                refreshed3 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing3,
                    invoice_number="FP003",
                    invoice_code="333",
                    invoice_date="2026-05-18",
                    amount="300.00",
                    total_amount="300.00",
                    seller_name="列车服务公司",
                    buyer_name="公司",
                    invoice_type="电子发票",
                    category="餐饮",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="重复发票",
                    item_name="*餐饮服务*盒饭",
                )
                self.assertTrue(refreshed3)
                updated3 = db.get_invoice(inv_id3)
                self.assertEqual(updated3["category"], "未分类")  # Preserved due to approved review_status

    def test_is_fiscal_toll_invoice_detection(self):
        """测试财政/通行费票据的识别检测逻辑"""
        from scripts.invoice_fetch.invoice_parser import InvoiceParser
        parser = InvoiceParser()

        # 1. platform + toll clue (multi-region platform names)
        self.assertTrue(parser._is_fiscal_toll_invoice("四川省财政电子票据公共服务平台 包含通行费"))
        self.assertTrue(parser._is_fiscal_toll_invoice("浙江省财政电子票据服务平台 车牌号：粤B12345"))
        self.assertTrue(parser._is_fiscal_toll_invoice("江苏省财政电子票据公共服务平台，入站：苏州"))

        # 2. stamp + toll clue
        self.assertTrue(parser._is_fiscal_toll_invoice("财务专用章 入站：深圳"))
        self.assertTrue(parser._is_fiscal_toll_invoice("财政电子票据专用章 出口站：广州"))

        # 3. toll structure
        self.assertTrue(parser._is_fiscal_toll_invoice("车牌号：粤B12345，入站：深圳，出口站：广州"))
        self.assertTrue(parser._is_fiscal_toll_invoice("通行费 高速公路"))

        # False cases
        self.assertFalse(parser._is_fiscal_toll_invoice("这是一张普通的增值税专用发票"))
        self.assertFalse(parser._is_fiscal_toll_invoice("这是一张财政电子票据"))  # No toll clues
        self.assertFalse(parser._is_fiscal_toll_invoice(""))

    def test_extract_fiscal_issuer_fallback(self):
        """测试开票单位/销售方 fallback 提取逻辑"""
        from scripts.invoice_fetch.invoice_parser import InvoiceParser
        parser = InvoiceParser()

        # Priority 1: Explicit fields
        text1 = "收费单位：江苏宁沪高速公路股份有限公司\n收款人：王某"
        issuer1, reason1 = parser._extract_fiscal_issuer_fallback(text1)
        self.assertEqual(issuer1, "江苏宁沪高速公路股份有限公司")
        self.assertEqual(reason1, "explicit_field")

        # Priority 2: Stamp proximity (with updated reason stamp_text_near)
        text2 = "江苏宁沪高速公路股份有限公司  一些其他文字 财务专用章"
        issuer2, reason2 = parser._extract_fiscal_issuer_fallback(text2)
        self.assertEqual(issuer2, "江苏宁沪高速公路股份有限公司")
        self.assertEqual(reason2, "stamp_text_near")

        # Priority 3: Platform fallback (returns empty seller name and platform_only reason)
        text3 = "电子票据网址：四川省财政电子票据公共服务平台"
        issuer3, reason3 = parser._extract_fiscal_issuer_fallback(text3)
        self.assertEqual(issuer3, "")
        self.assertEqual(reason3, "platform_only")

        # Noise exclusion
        text4 = "收款人：张三\n复核人：李四\n合计：100.00\n财务专用章"
        issuer4, reason4 = parser._extract_fiscal_issuer_fallback(text4)
        self.assertEqual(issuer4, "")
        self.assertEqual(reason4, "")

    def test_classify_fiscal_toll(self):
        """测试过路费分类的识别逻辑（优先规避餐饮，但不被普通餐饮覆盖）"""
        categories = {
            "toll": {"keywords": ["通行费", "高速公路"], "extra_name": ""},
            "dining": {"keywords": ["餐费", "餐饮"], "extra_name": ""},
        }

        # Case 1: Dining item name takes absolute priority
        cat, _, _ = cli._classify(
            subject="通行费电子发票",
            sender="etc@service.com",
            seller="高速公路ETC",
            categories=categories,
            item_name="*餐饮服务*炒饭",
            raw_text="通行费 ETC 财务专用章",
        )
        self.assertEqual(cat, "餐饮")

        # Case 2: Standard Toll classification
        cat2, _, _ = cli._classify(
            subject="电子票据",
            sender="etc@service.com",
            seller="江苏宁沪高速公路",
            categories=categories,
            item_name="",
            raw_text="车牌号：苏A12345 出口站：南京 财务专用章 通行费",
        )
        self.assertEqual(cat2, "过路费")

    def test_safe_backfill_fiscal_toll(self):
        """测试财政票据/通行费票据的重复发票安全回填与旧数据清理逻辑"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()

            with InvoiceDB(runtime / "invoices.db") as db:
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(db._conn)

                # Case 1: Unclaimed + to_review: should backfill valid explicit seller and category
                inv_id1 = db.insert_invoice({
                    "invoice_number": "ETC001",
                    "total_amount": "50.00",
                    "seller_name": "",
                    "category": "其他",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing1 = db.get_invoice(inv_id1)

                refreshed1 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing1,
                    invoice_number="ETC001",
                    invoice_code="222",
                    invoice_date="2026-06-01",
                    amount="50.00",
                    total_amount="50.00",
                    seller_name="江苏宁沪高速公路股份有限公司",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="过路费",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="销售方由财政票据开票/收款/执收单位识别",
                    item_name="通行费",
                )
                self.assertTrue(refreshed1)
                updated1 = db.get_invoice(inv_id1)
                self.assertEqual(updated1["seller_name"], "江苏宁沪高速公路股份有限公司")
                self.assertEqual(updated1["category"], "过路费")

                # Case 2: Claimed: should NOT backfill metadata even with valid parse
                group_id = db.create_claim_group("Test Group")
                db.add_invoice_to_claim(group_id, inv_id1)

                existing1_claimed = db.get_invoice(inv_id1)
                self.assertGreater(db.count_claim_links(inv_id1), 0)

                refreshed_claimed = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing1_claimed,
                    invoice_number="ETC001",
                    invoice_code="222",
                    invoice_date="2026-06-01",
                    amount="50.00",
                    total_amount="50.00",
                    seller_name="另一个新销售方",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="其他",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="销售方由财政票据开票/收款/执收单位识别",
                    item_name="通行费",
                )
                self.assertTrue(refreshed_claimed)
                updated_claimed = db.get_invoice(inv_id1)
                # Should preserve the existing one, not overwrite with "另一个新销售方"
                self.assertEqual(updated_claimed["seller_name"], "江苏宁沪高速公路股份有限公司")

                # Case 3: to_review + unclaimed with legacy miswritten platform name:
                # Should clear seller_name to "" when parsed as platform-only.
                inv_id3 = db.insert_invoice({
                    "invoice_number": "ETC003",
                    "total_amount": "80.00",
                    "seller_name": "江苏省财政电子票据",
                    "category": "其他",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing3 = db.get_invoice(inv_id3)
                refreshed3 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing3,
                    invoice_number="ETC003",
                    invoice_code="333",
                    invoice_date="2026-06-01",
                    amount="80.00",
                    total_amount="80.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="过路费",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位，建议人工核对红章; platform_only",
                    item_name="通行费",
                )
                self.assertTrue(refreshed3)
                updated3 = db.get_invoice(inv_id3)
                self.assertEqual(updated3["seller_name"], "") # cleared!
                self.assertEqual(updated3["category"], "过路费") # category backfilled!

                # Case 4: approved + unclaimed with legacy platform name:
                # Should NOT clear seller_name.
                inv_id4 = db.insert_invoice({
                    "invoice_number": "ETC004",
                    "total_amount": "120.00",
                    "seller_name": "浙江省财政电子票据公共服务平台",
                    "category": "过路费",
                    "review_status": "approved",
                    "item_name": "",
                })
                existing4 = db.get_invoice(inv_id4)
                refreshed4 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing4,
                    invoice_number="ETC004",
                    invoice_code="444",
                    invoice_date="2026-06-01",
                    amount="120.00",
                    total_amount="120.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="过路费",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位，建议人工核对红章; platform_only",
                    item_name="通行费",
                )
                self.assertTrue(refreshed4)
                updated4 = db.get_invoice(inv_id4)
                self.assertEqual(updated4["seller_name"], "浙江省财政电子票据公共服务平台") # preserved

    def test_platform_only_does_not_write_seller_name(self):
        """1. 验证 platform_only 时，提取结果为空且不写入 seller_name"""
        from scripts.invoice_fetch.invoice_parser import InvoiceParser
        parser = InvoiceParser()

        raw_text = "江苏省财政电子票据公共服务平台\n财务专用章\n车牌号：苏A11111\n入站：南京\n出口站：苏州"

        # Direct fallback extraction must return platform_only
        issuer, reason = parser._extract_fiscal_issuer_fallback(raw_text)
        self.assertEqual(issuer, "")
        self.assertEqual(reason, "platform_only")

        # Verify that _is_fiscal_toll_invoice correctly identifies the text
        self.assertTrue(parser._is_fiscal_toll_invoice(raw_text))

        # Parse via mocked plumber - use text with invoice number so parse_note isn't overwritten
        # Add invoice number to get past the "未提取到发票号码" early exit
        raw_with_number = raw_text + "\n发票号码：12345678"
        fake_plumber = _FakePdfPlumber(raw_with_number)
        with tempfile.TemporaryDirectory() as td:
            pdf_path = Path(td) / "dummy.pdf"
            pdf_path.write_bytes(b"%PDF-1.4 fake")
            with patch.object(parser, "_plumber", return_value=fake_plumber):
                info = parser.parse_pdf(str(pdf_path))
        # seller_name must be empty (not written from platform)
        self.assertEqual(info.seller_name, "")
        # parse_note must mention platform hint
        self.assertIn("未识别到具体开票单位", info.parse_note)

    def test_multi_region_platforms_all_platform_only(self):
        """2. 验证多地区平台均不写入 seller_name，且都被归类为 platform_only"""
        from scripts.invoice_fetch.invoice_parser import InvoiceParser
        parser = InvoiceParser()

        platforms = [
            "浙江省财政电子票据公共服务平台",
            "上海市财政电子票据公共服务平台",
            "广东省财政电子票据公共服务平台",
            "四川省财政电子票据公共服务平台",
            "江苏省财政电子票据公共服务平台",
        ]
        for plat in platforms:
            # Direct test via _extract_fiscal_issuer_fallback
            raw_text = f"电子票据网址：{plat}"
            issuer, reason = parser._extract_fiscal_issuer_fallback(raw_text)
            self.assertEqual(issuer, "", f"Expected empty issuer for platform: {plat}")
            self.assertEqual(reason, "platform_only", f"Expected platform_only for: {plat}")

        # Full parse-path test: add toll clues + invoice number so we can check parse_note
        for plat in platforms:
            raw_text = f"电子票据：{plat}\n车牌号：粤B12345\n入站：深圳\n出口站：广州\n发票号码：88887777"
            fake_plumber = _FakePdfPlumber(raw_text)
            with tempfile.TemporaryDirectory() as td:
                pdf_path = Path(td) / "dummy.pdf"
                pdf_path.write_bytes(b"%PDF-1.4 fake")
                with patch.object(parser, "_plumber", return_value=fake_plumber):
                    info = parser.parse_pdf(str(pdf_path))
            self.assertEqual(info.seller_name, "", f"seller_name must be empty for platform: {plat}")
            self.assertIn("未识别到具体开票单位", info.parse_note, f"parse_note must mention hint for: {plat}")

    def test_legacy_platform_seller_cleanup(self):
        """3. 验证历史误写平台销售方在 platform_only 重新解析时被安全清空且保留过路费分类"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()

            with InvoiceDB(runtime / "invoices.db") as db:
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(db._conn)

                inv_id = db.insert_invoice({
                    "invoice_number": "ETC_CLEANUP",
                    "total_amount": "99.00",
                    "seller_name": "江苏省财政电子票据",
                    "category": "其他",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing = db.get_invoice(inv_id)

                refreshed = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing,
                    invoice_number="ETC_CLEANUP",
                    invoice_code="111",
                    invoice_date="2026-06-01",
                    amount="99.00",
                    total_amount="99.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="过路费",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位，建议人工核对红章; platform_only",
                    item_name="通行费",
                    force_refresh_metadata=False
                )
                self.assertTrue(refreshed)
                updated = db.get_invoice(inv_id)
                self.assertEqual(updated["seller_name"], "") # Cleared!
                self.assertEqual(updated["category"], "过路费") # Category backfilled!

    def test_approved_claimed_do_not_clear_legacy_platform_seller(self):
        """4. 验证已审核/已报销的记录不清理历史误写平台名且不覆盖业务字段"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()

            with InvoiceDB(runtime / "invoices.db") as db:
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(db._conn)

                # Approved record
                inv_id1 = db.insert_invoice({
                    "invoice_number": "ETC_APPROVED",
                    "total_amount": "150.00",
                    "seller_name": "江苏省财政电子票据",
                    "category": "过路费",
                    "review_status": "approved",
                    "item_name": "",
                })
                existing1 = db.get_invoice(inv_id1)
                refreshed1 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing1,
                    invoice_number="ETC_APPROVED",
                    invoice_code="222",
                    invoice_date="2026-06-01",
                    amount="150.00",
                    total_amount="150.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="其他",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位，建议人工核对红章; platform_only",
                    item_name="通行费",
                    force_refresh_metadata=False
                )
                self.assertTrue(refreshed1)
                updated1 = db.get_invoice(inv_id1)
                self.assertEqual(updated1["seller_name"], "江苏省财政电子票据") # Preserved
                self.assertEqual(updated1["category"], "过路费") # Preserved

                # Claimed record
                inv_id2 = db.insert_invoice({
                    "invoice_number": "ETC_CLAIMED",
                    "total_amount": "200.00",
                    "seller_name": "江苏省财政电子票据",
                    "category": "过路费",
                    "review_status": "to_review",
                    "item_name": "",
                })
                group_id = db.create_claim_group("Group A")
                db.add_invoice_to_claim(group_id, inv_id2)
                existing2 = db.get_invoice(inv_id2)
                refreshed2 = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing2,
                    invoice_number="ETC_CLAIMED",
                    invoice_code="333",
                    invoice_date="2026-06-01",
                    amount="200.00",
                    total_amount="200.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="其他",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位，建议人工核对红章; platform_only",
                    item_name="通行费",
                    force_refresh_metadata=False
                )
                self.assertTrue(refreshed2)
                updated2 = db.get_invoice(inv_id2)
                self.assertEqual(updated2["seller_name"], "江苏省财政电子票据") # Preserved
                self.assertEqual(updated2["category"], "过路费") # Preserved

    def test_force_refresh_default_protection(self):
        """5. 验证 force_refresh_metadata 默认为 False，且不覆盖用户填写的非空销售方"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            runtime.mkdir()

            with InvoiceDB(runtime / "invoices.db") as db:
                from scripts.invoice_fetch.migrations import check_and_migrate
                check_and_migrate(db._conn)

                inv_id = db.insert_invoice({
                    "invoice_number": "ETC_USER_CUSTOM",
                    "total_amount": "50.00",
                    "seller_name": "某定制高速运营公司",
                    "category": "过路费",
                    "review_status": "to_review",
                    "item_name": "",
                })
                existing = db.get_invoice(inv_id)

                # Simulate a parse result where seller_name is empty (e.g. platform-only)
                # under default force_refresh_metadata=False; existing non-empty seller preserved
                refreshed = cli._refresh_invoice_from_parse(
                    db=db,
                    existing=existing,
                    invoice_number="ETC_USER_CUSTOM",
                    invoice_code="444",
                    invoice_date="2026-06-01",
                    amount="50.00",
                    total_amount="50.00",
                    seller_name="",
                    buyer_name="测试公司",
                    invoice_type="电子票据",
                    category="过路费",
                    has_extra=False,
                    extra_type="",
                    missing_extra=False,
                    parse_note="检测到财政电子票据平台，但未识别到具体开票单位; platform_only",
                    item_name="通行费",
                )
                self.assertTrue(refreshed)
                updated = db.get_invoice(inv_id)
                self.assertEqual(updated["seller_name"], "某定制高速运营公司") # Not cleared!

    def test_no_hardcoded_fiscal_sellers_in_production(self):
        """6. 验证生产代码中不得出现特定硬编码省份财政平台/厅写入行为"""
        from pathlib import Path
        import re

        repo_root = Path(__file__).resolve().parents[1]
        src_root = repo_root / "scripts" / "invoice_fetch"
        files = list(src_root.rglob("*.py"))
        self.assertGreater(len(files), 0, "Expected to find production .py files")

        forbidden_literals = [
            'seller_name="江苏省财政电子票据"',
            "seller_name='江苏省财政电子票据'",
            'seller_name="江苏省财政厅"',
            "seller_name='江苏省财政厅'",
            'return"江苏省财政电子票据"',
            "return'江苏省财政电子票据'",
        ]

        forbidden_regexes = [
            r'seller_name\s*=\s*["\'][^"\']{0,12}(?:省|市|自治区|特别行政区)?财政电子票据["\']',
            r'return\s+["\'][^"\']{0,12}(?:省|市|自治区|特别行政区)?财政电子票据["\']',
        ]

        for fpath in files:
            with open(fpath, "r", encoding="utf-8") as f:
                code = f.read()

            # 1. Check normalized space-free literals
            normalized = code.replace(" ", "").replace("\t", "")
            for lit in forbidden_literals:
                self.assertNotIn(
                    lit,
                    normalized,
                    f"Forbidden hardcoded literal found in {fpath.relative_to(repo_root)}: {lit}"
                )

            # 2. Check regex patterns
            for pattern in forbidden_regexes:
                match = re.search(pattern, code)
                if match:
                    self.fail(
                        f"Forbidden regex match {repr(pattern)} found in "
                        f"{fpath.relative_to(repo_root)}: {repr(match.group(0))}"
                    )

    def test_ofd_downloaded_does_not_call_pdf_parser(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments = runtime / "attachments"
            attachments.mkdir(parents=True, exist_ok=True)

            ofd_file = base / "invoice.ofd"
            ofd_file.write_bytes(b"PK\x03\x04 synthetic ofd.xml" + b"x" * 600)

            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice download ofd"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 13 Jun 2026 10:00:00 +0800"
            msg.set_content(
                """
                <html><body>
                  <a href="https://example.com/invoice/ofd">下载发票</a>
                </body></html>
                """,
                subtype="html",
            )

            dl = LinkDownloader(base / "downloads")

            def fake_download(url, mail_uid, idx, date_str, disable_fallback=False, deadline=None):
                return DownloadedFile(
                    url=url,
                    file_path=str(ofd_file),
                    filename="invoice.ofd",
                    size=ofd_file.stat().st_size,
                    is_invoice=True,
                    source_type="official_download",
                )

            class FailIfCalledParser:
                def parse_pdf(self, path):
                    raise AssertionError(f"PDF parser must not be called on OFD: {path}")

            with (
                patch.object(dl, "_download_url", side_effect=fake_download),
                InvoiceDB(runtime / "invoices.db") as db,
            ):
                recorded = cli._process_email(
                    cli.MailMessage(uid=88, raw_msg=msg),
                    StaticAttachmentHandler(attachments, []),
                    FailIfCalledParser(),
                    dl,
                    db,
                    {},
                )
                rows = db.get_all_invoices()

            self.assertEqual(recorded, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["invoice_type"], "OFD待手动处理")
            self.assertIn("unsupported_ofd", rows[0]["parse_note"])

    def test_link_download_save_as_exception_enters_download_failed(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            runtime = base / "runtime"
            attachments = runtime / "attachments"
            attachments.mkdir(parents=True, exist_ok=True)

            msg = email.message.EmailMessage()
            msg["Subject"] = "synthetic invoice download fail"
            msg["From"] = "billing@example.com"
            msg["Date"] = "Mon, 13 Jun 2026 10:00:00 +0800"
            msg.set_content(
                """
                <html><body>
                  <a href="https://example.com/invoice/pdf">下载发票</a>
                </body></html>
                """,
                subtype="html",
            )

            dl = LinkDownloader(base / "downloads")

            mail_msg = cli.MailMessage(uid=99, raw_msg=msg)
            mock_fetcher = Mock()
            mock_fetcher.fetch_by_uid.return_value = mail_msg

            with (
                patch.object(dl, "_download_url", return_value=None),
                InvoiceDB(runtime / "invoices.db") as db,
            ):
                recorded = cli._process_email(
                    mail_msg,
                    StaticAttachmentHandler(attachments, []),
                    Mock(),
                    dl,
                    db,
                    {},
                )
                
                result = cli._handle_pending_email(
                    row={"uid": 99, "mailbox_key": "legacy"},
                    fetcher=mock_fetcher,
                    folder="INBOX",
                    att_handler=StaticAttachmentHandler(attachments, []),
                    parser=Mock(),
                    link_dl=dl,
                    db=db,
                    categories={},
                )
                
            self.assertEqual(recorded, 0)
            self.assertEqual(result.status, "download_failed")
            self.assertEqual(dl.last_download_diagnostics["attempted"], 1)
            self.assertEqual(dl.last_download_diagnostics["failed"], 1)


if __name__ == "__main__":
    unittest.main()
