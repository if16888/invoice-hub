"""Automatic evidence matching must not choose one of several possible invoices."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook

from scripts.invoice_fetch import services
from scripts.invoice_fetch.claim_export import export_claim_package, verify_export_manifest
from scripts.invoice_fetch.db import InvoiceDB
from scripts.invoice_fetch.invoice_parser import InvoiceInfo
from scripts.invoice_fetch.scan_lifecycle import ScanControl


NUMBER = "90005501"
OTHER_NUMBER = "90005502"
PROOF = b"%PDF- synthetic payment proof"
INVOICES = {
    b"%PDF- synthetic invoice A": InvoiceInfo(
        invoice_number=NUMBER, invoice_code="099900000001",
        invoice_date="2026-10-01", expense_date="2026-10-01",
        date_source="invoice_date", total_amount="58.00", amount="58.00",
        seller_name="Synthetic Office A", invoice_type="电子发票",
        parse_success=True,
    ),
    b"%PDF- synthetic invoice B": InvoiceInfo(
        invoice_number=NUMBER, invoice_code="099900000002",
        invoice_date="2026-10-02", expense_date="2026-10-02",
        date_source="invoice_date", total_amount="58.00", amount="58.00",
        seller_name="Synthetic Office B", invoice_type="电子发票",
        parse_success=True,
    ),
}
PARSED_PROOF = InvoiceInfo(
    invoice_type="支付凭证", raw_text="支付凭证", invoice_number=NUMBER,
)


class AmbiguousEvidenceImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root / "runtime"
        self.input = self.root / "input"
        self.input.mkdir()
        self.db = InvoiceDB(self.runtime / "invoices.db")
        self.addCleanup(self.db.close)
        runtime_patch = patch.object(services, "RUNTIME_DIR", self.runtime)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)

    def insert_invoice(self, number=NUMBER, **fields):
        return self.db.insert_invoice({
            "invoice_number": number,
            "invoice_date": "2026-10-01",
            "total_amount": "58.00",
            "seller_name": "Synthetic Office A",
            "invoice_type": "电子发票",
            **fields,
        })

    def import_folder(self, directory=None, *, scan_control=None, parser=None):
        if parser is None:
            parser = Mock()
            parser.parse_pdf.side_effect = lambda path: INVOICES.get(Path(path).read_bytes(), PARSED_PROOF)
        return services._import_local_directory(
            directory or self.input, self.db, parser, {},
            self.runtime / "attachments", scan_control=scan_control,
        )

    def assert_pending_proof(self):
        matches = self.db.list_evidence_sources()
        self.assertEqual(len(matches), 1)
        evidence = matches[0]
        self.assertEqual(evidence["invoice_type"], "待关联证明材料")
        self.assertEqual(self.db.evidence_consumers(evidence["id"]), ())
        self.assertTrue((self.runtime / evidence["attachment_path"]).is_file())
        self.assertEqual((self.runtime / evidence["attachment_path"]).read_bytes(), PROOF)
        self.assertIn(evidence["id"], {row["id"] for row in self.db.get_all_invoices()})
        return evidence

    def test_matching_considers_all_exact_numbers_before_transport_hints(self):
        first = self.insert_invoice(seller_name="Synthetic Office A", category="交通")
        second = self.insert_invoice(seller_name="Synthetic Office B", invoice_date="2026-10-02")
        proof = self.input / ("支付凭证_" + NUMBER + ".pdf")
        proof.write_bytes(PROOF)
        parsed = InvoiceInfo(
            invoice_number=NUMBER, raw_text="滴滴行程单 2026-10-01 58.00",
        )
        self.assertEqual(
            services._find_matching_invoice_for_evidence(self.db, parsed, proof),
            (None, "multiple_numbers"),
        )
        self.db.soft_delete_invoice(second)
        other = self.insert_invoice(OTHER_NUMBER)
        self.assertEqual(
            services._find_matching_invoice_for_evidence(
                self.db, parsed, proof, source_name=f"支付凭证_{OTHER_NUMBER}.pdf",
            ),
            (None, "multiple_numbers"),
        )
        self.db.soft_delete_invoice(other)
        self.insert_invoice(invoice_type="待关联证明材料", seller_name="Synthetic Material")
        # A deleted invoice, a material record and repeated mentions of the
        # same live invoice must not make a uniquely matched proof ambiguous.
        match, status = services._find_matching_invoice_for_evidence(
            self.db, parsed, proof, source_name=f"{NUMBER}_{NUMBER}_9999888877776666.pdf",
        )
        self.assertIsNone(status)
        self.assertEqual(match["id"], first)

    def test_same_batch_considers_invoices_after_the_proof(self):
        data = list(INVOICES)
        # Realistic independent selections: run each order in its own DB.
        for sequence in ((0, 1, 2), (1, 2, 0), (2, 0, 1), (0, 2, 1)):
            with self.subTest(sequence=sequence), tempfile.TemporaryDirectory(dir=self.root) as td:
                base = Path(td)
                runtime = base / "data"
                folder = base / "input"
                folder.mkdir()
                originals = {}
                for index, item in enumerate(sequence):
                    filename = f"{index}-invoice.pdf" if item < 2 else f"{index}-支付凭证_{NUMBER}.pdf"
                    payload = data[item] if item < 2 else PROOF
                    (folder / filename).write_bytes(payload)
                    originals[filename] = payload
                with InvoiceDB(runtime / "invoices.db") as db, patch.object(services, "RUNTIME_DIR", runtime):
                    parser = Mock()
                    parser.parse_pdf.side_effect = lambda path: INVOICES.get(Path(path).read_bytes(), PARSED_PROOF)
                    stats = services._import_local_directory(
                        folder, db, parser, {}, runtime / "attachments",
                    )
                    self.assertEqual((stats["added"], stats["conflicts"], stats["pending_manual"], stats["failed"]),
                                     (1, 1, 1, 0))
                    records = db.find_invoices_by_number(NUMBER)
                    self.assertEqual({row["seller_name"] for row in records}, {"Synthetic Office A", "Synthetic Office B"})
                    self.assertTrue(all(not db.list_invoice_evidence(row["id"]) for row in records))
                    evidence, = db.list_evidence_sources()
                    self.assertIn("多张候选发票", evidence["parse_note"])
                    self.assertIn(evidence["id"], stats["review_invoice_ids"])
                    self.assertEqual((runtime / evidence["attachment_path"]).read_bytes(), PROOF)
                    self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, originals)

    def test_zip_members_and_standalone_invoices_share_same_batch_candidates(self):
        first, second = list(INVOICES)
        with zipfile.ZipFile(self.input / "00-local.zip", "w") as archive:
            archive.writestr(f"支付凭证_{NUMBER}.pdf", PROOF)
            archive.writestr("one.pdf", first)
        (self.input / "01-invoice.pdf").write_bytes(second)
        stats = self.import_folder()
        self.assertEqual(stats["archive_members_processed"], 2)
        self.assertEqual(stats["pending_manual"], 1)
        self.assertEqual(stats["failed"], 0)
        self.assert_pending_proof()

    def test_cancelled_batch_preserves_encountered_evidence(self):
        invoice = self.insert_invoice()
        (self.input / f"00-支付凭证_{NUMBER}.pdf").write_bytes(PROOF)
        (self.input / "01-later.pdf").write_bytes(list(INVOICES)[1])
        control = ScanControl()
        parser = Mock()

        def parse(path):
            self.assertEqual(Path(path).read_bytes(), PROOF)
            control.cancel()
            return PARSED_PROOF

        parser.parse_pdf.side_effect = parse
        stats = self.import_folder(scan_control=control, parser=parser)
        self.assertTrue(stats["cancelled"])
        self.assertEqual(stats["pending_manual"], 1)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(len(self.db.find_invoices_by_number(NUMBER)), 1)
        self.assertEqual(self.db.list_invoice_evidence(invoice), [])
        self.assert_pending_proof()

    def test_existing_registered_material_path_is_not_moved_or_relinked(self):
        first = self.insert_invoice()
        self.insert_invoice(seller_name="Synthetic Office B")
        path = self.runtime / "attachments" / f"支付凭证_{NUMBER}.pdf"
        path.parent.mkdir()
        path.write_bytes(PROOF)
        self.db.append_invoice_extra_paths(first, [path.relative_to(self.runtime).as_posix()])
        registered, = self.db.list_invoice_evidence(first)
        stats = self.import_folder(path.parent)
        self.assertEqual((stats["duplicates"], stats["pending_manual"], stats["failed"]), (1, 0, 0))
        self.assertEqual(self.db.evidence_consumers(registered["id"]), (first,))
        self.assertEqual(path.read_bytes(), PROOF)
        self.assertEqual(len(self.db.list_evidence_sources()), 1)

    def test_changed_candidates_do_not_commit_stale_association(self):
        first = self.insert_invoice()
        original = self.input / f"支付凭证_{NUMBER}.pdf"
        original.write_bytes(PROOF)
        matcher = services._find_matching_invoice_for_evidence
        with InvoiceDB(self.runtime / "invoices.db") as other:
            def match_then_write(*args, **kwargs):
                matched, status = matcher(*args, **kwargs)
                self.assertEqual(matched["id"], first)
                self.assertIsNone(status)
                new_id = other.insert_invoice({
                    "invoice_number": NUMBER, "total_amount": "58.00",
                    "seller_name": "Synthetic Office B",
                })
                self.assertIsNotNone(new_id)
                return matched, status
            with patch.object(services, "_find_matching_invoice_for_evidence", side_effect=match_then_write):
                result = self.import_folder()
        self.assertEqual((result["failed"], result["duplicates"]), (1, 0))
        self.assertEqual(self.db.list_invoice_evidence(first), [])
        self.assertEqual(original.read_bytes(), PROOF)
        result = self.import_folder()
        self.assertEqual((result["pending_manual"], result["failed"]), (1, 0))
        self.assert_pending_proof()

    def test_many_equal_staging_names_keep_every_copy(self):
        source = self.input / "proof.pdf"
        staging = self.runtime / "staging"
        files = []
        for i in range(102):
            source.write_bytes(f"synthetic document {i}".encode())
            files.append(services._copy_local_file_to_staging(source, staging))
        self.assertEqual(len(set(files)), 102)
        self.assertEqual([p.read_bytes() for p in files],
                         [f"synthetic document {i}".encode() for i in range(102)])

    def test_manual_choice_only_exports_proof_for_the_selected_invoice(self):
        for index, payload in enumerate(INVOICES):
            (self.input / f"{index}-invoice.pdf").write_bytes(payload)
        (self.input / f"2-支付凭证_{NUMBER}.pdf").write_bytes(PROOF)
        self.import_folder()
        evidence = self.assert_pending_proof()
        records = {row["seller_name"]: row for row in self.db.find_invoices_by_number(NUMBER)}
        first, second = [records[name]["id"] for name in ("Synthetic Office A", "Synthetic Office B")]
        self.assertEqual(self.db.link_evidence_to_invoices((first,), (evidence["id"],)), 1)
        self.assertEqual(self.db.evidence_consumers(evidence["id"]), (first,))
        group = self.db.create_claim_group("Synthetic Office Expenses")
        for invoice_id in (first, second):
            self.assertTrue(self.db.update_invoice_review_status(invoice_id, "approved"))
            self.assertTrue(self.db.add_invoice_to_claim(group, invoice_id))
        package = export_claim_package(self.db, group, self.root, self.runtime,
                                       export_root=self.root / "exports")
        manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
        items = {item["invoice_id"]: item for item in manifest["items"]}
        self.assertFalse(items[second]["evidence_references"])
        reference, = items[first]["evidence_references"]
        self.assertEqual(reference["evidence_id"], evidence["id"])
        self.assertEqual((package / reference["copied_path"]).read_bytes(), PROOF)
        book = load_workbook(package / manifest["spreadsheet"])
        try:
            sheet = book["发票汇总"]
            headers = {cell.value: cell.column for cell in sheet[1]}
            proofs = {
                sheet.cell(i, headers["销售方"]).value: sheet.cell(i, headers["证明材料"]).value
                for i in range(2, sheet.max_row + 1)
            }
            self.assertTrue(proofs["Synthetic Office A"])
            self.assertFalse(proofs["Synthetic Office B"])
        finally:
            book.close()
        self.assertTrue(verify_export_manifest(package)["valid"])
