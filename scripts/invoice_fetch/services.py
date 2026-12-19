from __future__ import annotations

import email
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from itertools import count
from pathlib import Path
from typing import Iterable

from . import review_status
from .config import (
    PROJECT_ROOT,
    RUNTIME_DIR,
    get_email_accounts,
    is_outlook_like_account,
    load_config_safe,
)
from .credentials import get_auth_code, has_auth_code
from .filename_safety import escape_windows_reserved_stem
from .mail_fetcher import MailFetcher, MailMessage
from .attachment_handler import AttachmentHandler, build_managed_attachment_name
from .invoice_parser import (
    InvoiceInfo,
    IsolatedInvoiceParser as InvoiceParser,
    InvoiceParser as StructuredInvoiceParser,
    parse_html_body,
    parse_subject,
)
from .pdf_boundary import extract_pdf_text
from .link_downloader import LinkDownloader, extract_html_from_message
from .db import InvoiceDB, is_pending_evidence_invoice
from .evidence import is_evidence_record
from .followup_state import classify_sync_failure
from .excel_export import export_excel
from .log_privacy import (
    PrivacyLogFilter,
    mask_email,
    mask_filename,
    mask_invoice_number,
    mask_path,
    mask_uid,
    redact_text,
    sanitize_log_message,
)
from .rule_classifier import classify as rule_classify
from .scan_lifecycle import (
    ScanCancelled,
    ScanControl,
    ScanStage,
    new_scan_id,
    redacted_progress,
)
from .url_utils import _mask_url

_log = logging.getLogger("invoice_fetch")
_log.addFilter(PrivacyLogFilter())


class ProcessEmailResult(int):
    """Structured integer return value preserving exact batch identities."""

    new_invoice_ids: tuple[int, ...]
    review_invoice_ids: tuple[int, ...]
    restored_invoice_ids: tuple[int, ...]

    def __new__(
        cls,
        value: int,
        new_invoice_ids: tuple[int, ...] | list[int] = (),
        review_invoice_ids: tuple[int, ...] | list[int] = (),
        restored_invoice_ids: tuple[int, ...] | list[int] = (),
    ):
        obj = super().__new__(cls, max(0, int(value or 0)))
        obj.new_invoice_ids = tuple(dict.fromkeys(int(i) for i in new_invoice_ids if int(i) > 0))
        obj.review_invoice_ids = tuple(dict.fromkeys(int(i) for i in review_invoice_ids if int(i) > 0))
        obj.restored_invoice_ids = tuple(dict.fromkeys(int(i) for i in restored_invoice_ids if int(i) > 0))
        return obj


@dataclass(frozen=True)
class PendingEmailResult:
    """Structured pending-email outcome with legacy truthiness compatibility."""

    status: str
    new_invoice_ids: tuple[int, ...] = ()
    review_invoice_ids: tuple[int, ...] = ()
    restored_invoice_ids: tuple[int, ...] = ()

    def __bool__(self) -> bool:
        return self.status in {
            "recorded",
            "file_restored",
            "metadata_refreshed",
            "duplicate",
            "manual_required",
        }

RECEIPT_KEYWORDS = [
    "receipt", "e-receipt", "ereceipt", "folio", "hotel bill",
    "tax invoice", "trip receipt", "itinerary", "grab", "sgd",
    "singapore", ".sg", "changi", "restaurant", "dining", "meal",
    "food", "ride", "taxi", "水单", "行程单", "行程记录", "账单",
]

TRANSPORT_DETAIL_RULES = [
    ("火车票", ["火车票", "火车", "高铁", "动车", "铁路", "12306", "train", "rail"]),
    ("过路费", ["过路费", "通行费", "高速", "路桥", "etc", "toll", "expressway"]),
    ("出租车", ["出租车", "打车", "网约车", "用车", "滴滴", "曹操", "t3出行", "高德打车", "美团打车", "grab", "taxi", "cab", "ride"]),
]

DEFAULT_CATEGORY_RULES = [
    ("餐饮", ["海底捞", "餐饮", "餐厅", "饭店", "美食", "食品", "restaurant", "dining", "meal", "food"]),
    ("酒店住宿", ["酒店", "住宿", "hotel", "folio"]),
    ("通信", ["电信", "移动", "联通", "话费", "通信", "宽带", "流量"]),
    ("交通", ["changi", "airport", "机场", "行李", "地铁", "公交"]),
]

# ── Logging setup ────────────────────────────────────────────────────

def _classify(subject: str, sender: str, seller: str,
              categories: dict, item_name: str | None = None,
              invoice_type: str | None = None,
              raw_text: str | None = None,
              parse_note: str | None = None,
              *, db: InvoiceDB | None = None) -> tuple[str, str, bool]:
    """Prefer explicit seller memories while retaining evidence requirements."""
    category, extra_type, extra_required = _classify_rules(
        subject, sender, seller, categories, item_name, invoice_type, raw_text, parse_note,
    )
    lookup = getattr(db, "get_seller_category", None)
    preferred = lookup(seller) if callable(lookup) else ""
    if isinstance(preferred, str) and preferred:
        category = preferred
        # A different label must never erase proof required by the original rules.
        if not extra_type:
            labels = {"hotel": "酒店住宿", "taxi": "出租车", "train": "火车票",
                      "toll": "过路费", "meal": "餐饮", "telecom": "通信", "transport": "交通"}
            for key, settings in categories.items():
                if not isinstance(settings, dict) or settings.get("disabled"):
                    continue
                label = settings.get("name") or settings.get("label") or labels.get(key, key)
                if label == preferred and settings.get("extra_name"):
                    extra_type = str(settings["extra_name"])
                    extra_required = True
                    break
    return category, extra_type, extra_required


def _classify_rules(subject: str, sender: str, seller: str,
                    categories: dict, item_name: str | None = None,
                    invoice_type: str | None = None,
                    raw_text: str | None = None,
                    parse_note: str | None = None) -> tuple[str, str, bool]:
    """Return (category, extra_type, extra_required)."""
    dining_kws = ["餐饮服务", "餐费", "盒饭", "炒饭", "饭", "饮品", "早餐", "午餐", "晚餐", "小吃"]
    traffic_kws = ["旅客运输服务", "客运服务", "火车票", "铁路客运", "车票"]

    # 1. item_name strong keywords (highest priority)
    if item_name:
        item_name_lower = item_name.lower()
        if any(kw in item_name_lower for kw in dining_kws):
            return "餐饮", "", False

        if any(kw in item_name_lower for kw in traffic_kws):
            return "交通", "", False

    # 1.5 Toll keyword classification (should not override dining)
    toll_kws = ["通行费", "高速公路", "入站", "出口站", "车牌号", "ETC", "收费站"]
    check_str = ""
    if raw_text:
        check_str += " " + raw_text
    if item_name:
        check_str += " " + item_name
    if parse_note:
        check_str += " " + parse_note
    if invoice_type:
        check_str += " " + invoice_type
    if subject:
        check_str += " " + subject

    if any(kw in check_str for kw in toll_kws):
        return "过路费", "", False

    # 2. Existing seller/subject checks
    if seller == "中国国家铁路集团有限公司":
        return "交通", "", False
    combined = (subject + " " + sender + " " + seller).lower()
    cat_map = {
        "hotel": "酒店住宿",
        "taxi": "出租车",
        "train": "火车票",
        "toll": "过路费",
        "meal": "餐饮",
        "telecom": "通信",
        "transport": "交通",
    }
    for label, keywords in TRANSPORT_DETAIL_RULES:
        if any(kw.lower() in combined for kw in keywords):
            taxi_extra = categories.get("taxi", {}).get("extra_name", "")
            extra = taxi_extra if label == "出租车" else ""
            return label, extra, bool(extra)

    for label, keywords in DEFAULT_CATEGORY_RULES:
        if any(kw.lower() in combined for kw in keywords):
            return label, "", False

    for key, cfg in categories.items():
        kws = cfg.get("keywords", [])
        if any(kw.lower() in combined for kw in kws):
            label = cat_map.get(key, key)
            extra = cfg.get("extra_name", "")
            return label, extra, bool(extra)
    return "其他", "", False


def _safe_date_dirname(invoice_date: str) -> str:
    """Return a safe YYYY-MM-DD directory name or a fallback."""
    text = (invoice_date or "").strip()
    if not text:
        return "unknown_date"
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        return "unknown_date"


# Module-level context for filename conflict log severity
_rename_source_mode: str = "normal"


def _rename_by_invoice_code(
    file_path: str, invoice_code: str, invoice_date: str,
    att_dir: Path, is_extra: bool = False,
    category: str = "", total_amount: str = "", invoice_number: str = "",
    source_mode: str | None = None,
    original_name: str | None = None,
    expense_date: str | None = None,
    fallback_date: str | None = None,
) -> str:
    """Rename a file to ``{date}/{YYYY-MM-DD_original_filename.ext}``.

    Returns the new relative path under RUNTIME_DIR.

    ``source_mode`` controls log severity for name conflicts:
    - ``"normal"`` – WARNING (first scan)
    - ``"reprocess"`` / ``"repair"`` – INFO (safe re-download / reprocess)
    If ``None`` (default), defers to the module-level ``_rename_source_mode``.
    """
    if not file_path:
        return file_path

    src = Path(file_path)
    if not src.exists():
        return file_path

    ext = src.suffix.lower() or ".pdf"
    date_dir = att_dir / _safe_date_dirname(invoice_date)
    date_dir.mkdir(parents=True, exist_ok=True)

    # Build the unified filename
    orig_name_to_use = original_name or src.name
    new_name = build_managed_attachment_name(
        original_name=orig_name_to_use,
        invoice_date=invoice_date,
        expense_date=expense_date,
        fallback_date=fallback_date,
        category=category or None,
        total_amount=total_amount or None,
        invoice_number=invoice_number or None,
        role="证明材料" if is_extra else "原件",
    )

    # Ensure extension matches src extension
    if not new_name.lower().endswith(ext):
        new_name = os.path.splitext(new_name)[0] + ext

    dest = date_dir / new_name
    # Avoid overwriting a different file; keep both invoices visible.
    effective_mode = source_mode if source_mode is not None else _rename_source_mode
    if dest.exists() and dest != src:
        try:
            if _sha256_file(dest) == _sha256_file(src):
                if not is_extra:
                    src.unlink()
                _log.info("  检测到相同附件内容，复用已存在文件: %s", mask_filename(dest.name))
                try:
                    return os.path.relpath(str(dest), RUNTIME_DIR)
                except ValueError:
                    return str(dest)
        except Exception:
            pass
        stem = dest.stem
        for n in range(1, 100):
            candidate = date_dir / f"{stem}_{n}{ext}"
            if not candidate.exists():
                dest = candidate
                conflict_msg = f"  检测到同名文件，已安全改名保存: {mask_filename(dest.name)}"
                if effective_mode in ("reprocess", "repair"):
                    _log.info(conflict_msg)
                else:
                    _log.warning(conflict_msg)
                break
        else:
            timestamp = datetime.now().strftime("%H%M%S")
            dest = date_dir / f"{stem}_{timestamp}{ext}"
            conflict_msg = f"  文件名冲突过多，改用时间戳保存: {mask_filename(dest.name)}"
            if effective_mode in ("reprocess", "repair"):
                _log.warning(conflict_msg)
            else:
                _log.warning(conflict_msg)

    if src != dest:
        if is_extra:
            shutil.copy2(str(src), str(dest))
            _log.info(
                "  已复制证明材料: %s -> %s/%s",
                mask_filename(src.name),
                redact_text(invoice_date, "date"),
                mask_filename(new_name),
            )
        else:
            shutil.move(str(src), str(dest))
            _log.info(
                "  已整理发票文件: %s -> %s/%s",
                mask_filename(src.name),
                redact_text(invoice_date, "date"),
                mask_filename(new_name),
            )

    try:
        return os.path.relpath(str(dest), RUNTIME_DIR)
    except ValueError:
        return str(dest)


def _safe_local_import_name(path: Path, max_len: int = 80) -> str:
    name = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in path.name)
    name = name[:max_len] if len(name) > max_len else name
    return escape_windows_reserved_stem(name) or "file"


def _copy_local_file_to_staging(src: Path, staging_dir: Path) -> Path:
    staging_dir.mkdir(parents=True, exist_ok=True)
    original = staging_dir / _safe_local_import_name(src)
    for n in count():
        dest = original if n == 0 else original.with_name(f"{original.stem}_{n}{original.suffix}")
        try:
            output = dest.open("xb")
        except FileExistsError:
            continue
        try:
            with output, src.open("rb") as source:
                shutil.copyfileobj(source, output)
            shutil.copystat(src, dest)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        return dest


def _runtime_relative(path: Path) -> str:
    try:
        return os.path.relpath(str(path), RUNTIME_DIR)
    except ValueError:
        return str(path)


def _existing_files_under(directory: Path) -> set[Path]:
    """Snapshot the resolved files below a managed attachment directory."""
    try:
        return {p.resolve() for p in directory.rglob("*") if p.is_file()}
    except OSError:
        return set()


def _undo_managed_attachment_move(
    attachment_path: str,
    file_path: Path,
    preexisting: set[Path],
    source_name: str,
) -> None:
    """Reverse this import's managed attachment move when its DB insert failed.

    ``_rename_by_invoice_code`` may also reuse an identical file that another
    record already owns; such a pre-existing file is never touched and is
    reported for deliberate cleanup instead, so a rejected import can neither
    silently strand a new orphan nor steal another record's bytes.
    """
    if not attachment_path:
        return
    moved = RUNTIME_DIR / attachment_path
    if moved == file_path:
        return
    try:
        resolved = moved.resolve()
    except OSError:
        return
    if resolved in preexisting or not resolved.exists() or file_path.exists():
        _log.warning(
            "  导入记录未入库，附件保持原地待人工清理: %s (%s)",
            mask_filename(moved.name), mask_filename(source_name),
        )
        return
    try:
        shutil.move(str(moved), str(file_path))
        _log.info(
            "  已回退未入库导入的附件: %s (%s)",
            mask_filename(moved.name), mask_filename(source_name),
        )
    except OSError:
        _log.warning(
            "  导入记录未入库，附件回退失败待人工清理: %s (%s)",
            mask_filename(moved.name), mask_filename(source_name),
        )


def _resolve_runtime_path(stored_path: str) -> Path | None:
    """Resolve a stored attachment path to an existing file on disk."""
    if not stored_path:
        return None

    raw_path = Path(str(stored_path))
    candidates = [raw_path] if raw_path.is_absolute() else [
        RUNTIME_DIR / raw_path,
        RUNTIME_DIR / "attachments" / raw_path,
        PROJECT_ROOT / raw_path,
        PROJECT_ROOT / "runtime" / raw_path,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _needs_original_replacement(stored_path: str, candidate_path: str) -> bool:
    """Upgrade an XML-only original to a successfully parsed PDF ticket."""
    existing = _resolve_runtime_path(stored_path)
    if existing is None:
        return True
    if Path(candidate_path).suffix.lower() != ".pdf":
        return False
    if existing.suffix.lower() not in (".xml", ".zip"):
        return False
    return StructuredInvoiceParser().parse_einvoice_xml(str(existing)).parse_success


def _normalize_path_list(raw_value) -> list[str]:
    if not raw_value:
        return []
    if isinstance(raw_value, list):
        return [str(v) for v in raw_value if v]
    if isinstance(raw_value, str):
        try:
            parsed = json.loads(raw_value)
        except Exception:
            return [raw_value]
        if isinstance(parsed, list):
            return [str(v) for v in parsed if v]
        return [str(raw_value)]
    return [str(raw_value)]


EVIDENCE_DOCUMENT_KEYWORDS = (
    "电子票据行程单",
    "通行费行程单",
    "行程单",
    "水单",
    "支付截图",
    "订单截图",
    "交易记录",
    "滴滴行程",
    "高德打车",
    "用车明细",
    "费用明细",
    "支付凭证",
    "订单明细",
    "铁路电子客票",
    "机票行程单",
)

STANDARD_INVOICE_TITLES = (
    "增值税电子普通发票",
    "增值税普通发票",
    "增值税专用发票",
    "电子发票",
    "数电发票",
)


def _normalize_amount_for_match(value: str) -> str:
    if not value:
        return ""
    try:
        from decimal import Decimal, ROUND_HALF_UP
        val = Decimal(value.replace(",", "").strip())
        return str(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except Exception:
        return ""


def _looks_like_transport_evidence(text: str) -> bool:
    keywords = ["滴滴", "出行", "出租车", "网约车", "用车明细", "行程单", "行程记录", "高德打车", "T3出行", "曹操出行"]
    text_lower = text.lower()
    return any(kw.lower() in text_lower for kw in keywords)


def _extract_amount_candidates_for_evidence(text: str) -> list[str]:
    """Extract conservative money candidates from evidence-oriented text."""
    text = str(text or "")
    patterns = [
        r"(?:实付|合计|总计|金额)\s*[:：]?\s*(?:¥|￥|CNY|RMB)?\s*(\d{1,6}(?:\.\d{1,2})?)",
        r"(?:¥|￥|CNY|RMB)\s*(\d{1,6}(?:\.\d{1,2})?)",
        r"(?<!\d)(\d{1,6}(?:\.\d{1,2})?)\s*元",
        r"(?<!\d)(\d{1,6}\.\d{2})(?!\d)",
    ]
    candidates: list[str] = []
    for pattern in patterns:
        for value in re.findall(pattern, text, flags=re.IGNORECASE):
            normalized = _normalize_amount_for_match(value)
            if not normalized:
                continue
            try:
                numeric = float(normalized)
            except ValueError:
                continue
            if not 1 <= numeric <= 100000:
                continue
            if normalized not in candidates:
                candidates.append(normalized)
    return candidates


def _extract_evidence_match_hints(parsed, file_path: Path, source_name: str = "") -> dict:
    from .invoice_parser import normalize_date
    combined_text = " ".join([
        file_path.name,
        source_name,
        getattr(parsed, "raw_text", "") or "",
        getattr(parsed, "parse_note", "") or ""
    ])

    dates = []
    # YYYY-MM-DD
    for d in re.findall(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", combined_text):
        dates.append(f"{d[0]}-{int(d[1]):02d}-{int(d[2]):02d}")
    # YYYY年MM月DD日
    for d in re.findall(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", combined_text):
        dates.append(f"{d[0]}-{int(d[1]):02d}-{int(d[2]):02d}")

    amounts = _extract_amount_candidates_for_evidence(combined_text)

    parsed_date = normalize_date(getattr(parsed, "invoice_date", "") or "")
    if parsed_date and parsed_date not in dates:
        dates.append(parsed_date)
    parsed_amount = getattr(parsed, "total_amount", "") or getattr(parsed, "amount", "") or ""
    if parsed_amount:
        norm_parsed = _normalize_amount_for_match(parsed_amount)
        if norm_parsed and norm_parsed not in amounts:
            amounts.append(norm_parsed)

    return {
        "dates": list(set(dates)),
        "amounts": list(set(amounts)),
        "combined_text": combined_text
    }


def _is_evidence_document(parsed, file_path: Path, text_hint: str = "") -> bool:
    """Identify supporting evidence without reclassifying standard invoices."""
    document_text = " ".join([
        str(file_path.name if file_path else ""),
        str(getattr(parsed, "raw_text", "") or ""),
        str(getattr(parsed, "parse_note", "") or ""),
        str(text_hint or ""),
    ])
    if any(title in document_text for title in STANDARD_INVOICE_TITLES):
        return False

    evidence_text = " ".join([
        document_text,
        str(getattr(parsed, "invoice_type", "") or ""),
    ])
    return any(keyword in evidence_text for keyword in EVIDENCE_DOCUMENT_KEYWORDS)


def _find_matching_invoice_for_evidence(
    db: InvoiceDB,
    parsed,
    file_path: Path,
    source_name: str = "",
) -> tuple[dict | None, str | None]:
    """Find a standard invoice using exact invoice-number matches or conservative hints."""
    candidates: list[str] = []
    parsed_number = str(getattr(parsed, "invoice_number", "") or "").strip()
    if parsed_number:
        candidates.append(parsed_number)
    candidates.extend(
        number
        for number in re.findall(
            r"(?<!\d)(\d{8,20})(?!\d)",
            " ".join((file_path.stem, Path(source_name).stem)),
        )
        if number not in candidates
    )

    # 1. An invoice number (especially an older short number) can identify
    # multiple records. Consider every exact hit before attaching anything.
    exact_matches = {
        invoice["id"]: invoice
        for invoice_number in candidates
        for invoice in db.find_invoices_by_number(invoice_number)
        if not is_pending_evidence_invoice(invoice)
    }
    if len(exact_matches) == 1:
        return next(iter(exact_matches.values())), None
    if exact_matches:
        # A weaker date/amount match must not resolve conflicting numbers.
        return None, "multiple_numbers"

    # 2. Try conservative transport/taxi matching rules
    # First, gather hints
    hints = _extract_evidence_match_hints(parsed, file_path, source_name)
    combined_text = hints["combined_text"]
    if not _looks_like_transport_evidence(combined_text):
        return None, None

    dates = hints["dates"]
    amounts = hints["amounts"]

    # We must have at least one date and one amount to attempt a guess match
    if not dates or not amounts:
        return None, "unmatched" if dates or amounts else None

    from .invoice_parser import normalize_date
    # Retrieve all invoices and filter
    all_invoices = db.get_all_invoices(include_deleted=False)
    matches = []
    transport_kws = ["滴滴", "出行", "出租车", "网约车", "高德打车", "t3出行", "曹操出行"]

    for inv in all_invoices:
        if is_pending_evidence_invoice(inv):
            continue

        # Check date
        inv_date = normalize_date(str(inv.get("invoice_date") or ""))
        if inv_date not in dates:
            continue

        # Check amount
        inv_amount = _normalize_amount_for_match(str(inv.get("total_amount") or ""))
        if inv_amount not in amounts:
            continue

        # Check transport category/context
        combined_inv_fields = " ".join([
            str(inv.get("seller_name") or ""),
            str(inv.get("mail_subject") or ""),
            str(inv.get("attachment_path") or "")
        ]).lower()
        has_transport_context = (
            inv.get("category") in ("出租车", "交通") or
            any(kw in combined_inv_fields for kw in transport_kws)
        )
        if has_transport_context:
            matches.append(inv)

    if len(matches) == 1:
        return matches[0], None
    elif len(matches) > 1:
        return None, "multiple"

    return None, "unmatched"




def _semantic_evidence_fingerprint(path: str | Path) -> str:
    """Return a stable full-document visible-text fingerprint for small PDFs."""
    p = Path(path)
    if not p.exists() or p.suffix.lower() != ".pdf":
        return ""
    try:
        # Semantic matching needs every page and fails open to byte dedup
        # when the isolated parser cannot safely read the complete document.
        visible_text = extract_pdf_text(p, semantic=True)
    except Exception:
        return ""
    visible_text = visible_text.replace("\u2f26", "月").replace("\u2f49", "月")
    visible_text = visible_text.replace("\u2f3c", "日").replace("\u2f47", "日").replace("\u2f52", "日")
    normalized = re.sub(r"\s+", " ", str(visible_text or "")).strip().casefold()
    if len(normalized) < 32:
        return ""
    digest = hashlib.sha256(normalized.encode("utf-8", errors="ignore")).hexdigest()
    return f"pdftext:{digest}"

def _attach_evidence_to_invoice(
    db: InvoiceDB,
    invoice: dict,
    file_path: Path,
) -> bool:
    """Attach evidence to an invoice, deduplicating by path and file content."""
    if db.is_registered_evidence_path(file_path, RUNTIME_DIR):
        from .evidence import path_key
        for source in db.list_evidence_sources():
            resolved = _resolve_runtime_path(source["attachment_path"])
            if resolved and path_key(resolved.resolve()) == path_key(file_path.resolve()):
                return bool(db.link_evidence_to_invoices((invoice["id"],), (source["id"],)))
    code = invoice.get("invoice_code") or invoice.get("invoice_number") or "extra"
    inv_date = invoice.get("invoice_date") or invoice.get("mail_date") or "unknown_date"
    att_dir = RUNTIME_DIR / "attachments"

    extra_paths = _normalize_path_list(invoice.get("extra_paths"))
    incoming_semantic = _semantic_evidence_fingerprint(file_path)
    if incoming_semantic:
        for existing_path in extra_paths:
            resolved = _resolve_runtime_path(existing_path)
            if resolved and _semantic_evidence_fingerprint(resolved) == incoming_semantic:
                _log.info(
                    "  检测到语义相同证明材料，复用已有关联: invoice_id=%s file=%s",
                    invoice["id"],
                    mask_filename(file_path.name),
                )
                return False

    try:
        renamed_rel = _rename_by_invoice_code(
            str(file_path),
            invoice_code=code,
            invoice_date=inv_date,
            att_dir=att_dir,
            is_extra=True,
            category=invoice.get("category") or "",
            total_amount=invoice.get("total_amount") or "",
            invoice_number=invoice.get("invoice_number") or "",
            expense_date=invoice.get("expense_date"),
            fallback_date=invoice.get("mail_date") or invoice.get("created_at"),
        )
    except OSError as exc:
        _log.warning("  证明材料文件被占用，跳过本次关联: %s", type(exc).__name__)
        return False
    if not renamed_rel:
        return False

    resolved_path = RUNTIME_DIR / renamed_rel
    stored_path = renamed_rel

    if stored_path in extra_paths:
        return False

    file_hash = _sha256_file(resolved_path) if resolved_path.exists() else ""
    if file_hash:
        for existing_path in extra_paths:
            resolved = _resolve_runtime_path(existing_path)
            if resolved and _sha256_file(resolved) == file_hash:
                if (resolved.resolve() != resolved_path.resolve()
                        and not db.is_registered_evidence_path(resolved_path, RUNTIME_DIR)):
                    try:
                        resolved_path.unlink()
                    except OSError:
                        pass
                return False

    db.append_invoice_extra_paths(invoice["id"], [stored_path])
    db.update_invoice_extra_flags(
        invoice["id"],
        has_extra=True,
        missing_extra=False,
    )
    _log.info(
        "  已将证明材料关联到发票: invoice_id=%s file=%s",
        invoice["id"],
        mask_filename(resolved_path.name),
    )
    return True


def _attach_email_extras_to_invoice(
    db: InvoiceDB,
    invoice_id: int,
    extra_files: list,
    code: str,
    inv_date: str,
    att_base: Path,
    category: str,
    total_amount: str,
    invoice_number: str,
    kept_paths: set,
    attached_source_paths: set[str] | None = None,
    expense_date: str | None = None,
    fallback_date: str | None = None,
) -> list[str]:
    """Rename and associate extra files with an invoice, avoiding duplicate paths or file hashes.

    Returns the list of all associated extra paths (stored relative paths).
    """
    inv = db.get_invoice(invoice_id)
    if not inv:
        return []
    current_extras = _normalize_path_list(inv.get("extra_paths"))

    # Pre-calculate byte and visible-text fingerprints of existing extras.
    existing_hashes = set()
    existing_semantic_fingerprints = set()
    for ep in current_extras:
        res = _resolve_runtime_path(ep)
        if res and res.exists():
            try:
                existing_hashes.add(_sha256_file(res))
            except Exception:
                pass
            semantic = _semantic_evidence_fingerprint(res)
            if semantic:
                existing_semantic_fingerprints.add(semantic)

    updated = False
    new_extras: list[str] = []
    for e in extra_files:
        e_path = Path(e.file_path)
        source_path = ""
        incoming_semantic = ""
        if e_path.exists():
            source_path = str(e_path.resolve())
            incoming_semantic = _semantic_evidence_fingerprint(e_path)
            if incoming_semantic and incoming_semantic in existing_semantic_fingerprints:
                if attached_source_paths is not None:
                    attached_source_paths.add(source_path)
                _log.info(
                    "  检测到语义相同证明材料，跳过重复追加: invoice_id=%s file=%s",
                    invoice_id,
                    mask_filename(getattr(e, "original_name", e_path.name)),
                )
                continue
            kept_paths.add(source_path)
            try:
                h = _sha256_file(e_path)
                if h in existing_hashes:
                    if attached_source_paths is not None:
                        attached_source_paths.add(source_path)
                    continue
            except Exception:
                pass

        try:
            ep = _rename_by_invoice_code(
                e.file_path, code, inv_date, att_base, is_extra=True,
                category=category, total_amount=total_amount,
                invoice_number=invoice_number,
                original_name=getattr(e, "original_name", None),
                expense_date=expense_date,
                fallback_date=fallback_date,
            )
        except OSError as exc:
            if source_path:
                kept_paths.add(source_path)
            _log.warning(
                "  证明材料文件被占用，跳过本次关联: %s", type(exc).__name__
            )
            continue
        if ep:
            if ep in current_extras:
                kept_paths.add(str((att_base.parent / ep).resolve()))
                if attached_source_paths is not None and source_path:
                    attached_source_paths.add(source_path)
                continue

            res_ep = _resolve_runtime_path(ep)
            if res_ep and res_ep.exists():
                try:
                    h_new = _sha256_file(res_ep)
                    if h_new in existing_hashes:
                        if (str(res_ep.resolve()) not in kept_paths
                                and not db.is_registered_evidence_path(res_ep, RUNTIME_DIR)):
                            res_ep.unlink()
                        if attached_source_paths is not None and source_path:
                            attached_source_paths.add(source_path)
                        continue
                    existing_hashes.add(h_new)
                except Exception:
                    pass

            kept_paths.add(str((att_base.parent / ep).resolve()))
            current_extras.append(ep)
            new_extras.append(ep)
            if incoming_semantic:
                existing_semantic_fingerprints.add(incoming_semantic)
            updated = True
            if attached_source_paths is not None and source_path:
                attached_source_paths.add(source_path)

    if updated and new_extras:
        # Merge against the stored list inside one DB transaction so a
        # concurrent import cannot lose another writer's association.
        merged_extras = db.append_invoice_extra_paths(invoice_id, new_extras)
        if merged_extras:
            current_extras = merged_extras
        _log.info("  已为发票 %s 关联/追加额外的证明材料: %s", invoice_id, current_extras)

    if current_extras:
        db.update_invoice_extra_flags(
            invoice_id,
            has_extra=True,
            missing_extra=False,
        )

    return current_extras


def _extract_pdf_text_simple(path: Path) -> str:
    """Extract first 2 pages text from a PDF file simply without creating InvoiceParser."""
    if not path or not path.exists() or path.suffix.lower() != ".pdf":
        return ""
    try:
        text = extract_pdf_text(path)
        text = text.replace("\u2f26", "月").replace("\u2f49", "月")
        return text.replace("\u2f3c", "日").replace("\u2f47", "日").replace("\u2f52", "日")
    except Exception as e:
        _log.debug("PDF 文本提取失败 %s: %s", path, e)
        return ""


def _extract_possible_order_index(filename: str) -> int | None:
    """Extract a 1-2 digit sequence number from a filename stem."""
    if not filename:
        return None
    name_without_ext = Path(filename).stem
    # Match standalone 1-2 digits
    matches = re.findall(r"(?:^|[^0-9])([0-9]{1,2})(?:$|[^0-9])", name_without_ext)
    if matches:
        try:
            return int(matches[-1]) # Use the last sequence number candidate
        except ValueError:
            pass
    return None


def score_evidence_invoice_match(
    evidence_hint: dict,
    invoice_hint: dict,
    invoice_count: int,
    evidence_count: int,
) -> tuple[int, list[str]]:
    """Calculate match score and return reasons for a pair of evidence and invoice."""
    score = 0
    reasons = []

    # 0. Invoice number or code directly present in filename stem (Strong matching signal)
    inv_num = invoice_hint.get("invoice_number")
    inv_code = invoice_hint.get("invoice_code")
    ev_orig = (evidence_hint.get("original_name") or "").lower()

    if inv_num and len(inv_num) >= 6 and inv_num.lower() in ev_orig:
        score += 100
        reasons.append(f"发票号存在于文件名中(+100): {inv_num}")
    if inv_code and len(inv_code) >= 6 and inv_code.lower() in ev_orig:
        score += 100
        reasons.append(f"发票代码存在于文件名中(+100): {inv_code}")

    # 1. Amount matching (Total amount or Pre-tax amount)
    inv_amt = invoice_hint.get("total_amount") or invoice_hint.get("amount") or ""
    if inv_amt and inv_amt in evidence_hint["amounts"]:
        score += 50
        reasons.append(f"金额一致(+50): {inv_amt}")
    elif inv_amt and evidence_hint["amounts"]:
        score -= 60
        reasons.append("金额冲突(-60)")

    # 2. Date matching
    inv_date = invoice_hint.get("invoice_date") or ""
    if inv_date and inv_date in evidence_hint["dates"]:
        score += 30
        reasons.append(f"日期一致(+30): {inv_date}")
    elif inv_date and evidence_hint["dates"]:
        score -= 30
        reasons.append("日期冲突(-30)")

    # 3. Sequence number matching (like -01, _02, (3))
    inv_seq = invoice_hint.get("possible_order_index")
    ev_seq = evidence_hint.get("possible_order_index")
    if inv_seq is not None and ev_seq is not None and inv_seq == ev_seq:
        score += 20
        reasons.append(f"文件名序号一致(+20): {inv_seq}")

    # 4. Attachment order matching (when counts match)
    if invoice_count == evidence_count and invoice_count > 0:
        inv_rank = invoice_hint.get("attachment_rank")
        ev_rank = evidence_hint.get("attachment_rank")
        if inv_rank is not None and ev_rank is not None and inv_rank == ev_rank:
            score += 15
            reasons.append(f"附件顺序一致(+15): rank {inv_rank}")

    # 5. Shared token in filenames (such as order number or serials >= 4 chars)
    inv_orig = invoice_hint.get("original_name") or ""
    ev_orig = evidence_hint.get("original_name") or ""

    def get_meaningful_tokens(name: str) -> set[str]:
        name_lower = name.lower()
        stem = Path(name_lower).stem
        tokens = set(re.findall(r"[a-z0-9]{4,}", stem))
        noise = {"fapiao", "invoice", "pdf", "ofd", "xingcheng", "xingchengdan", "evidence", "extra"}
        return tokens - noise

    inv_tokens = get_meaningful_tokens(inv_orig)
    ev_tokens = get_meaningful_tokens(ev_orig)
    shared = inv_tokens & ev_tokens
    if shared:
        score += 10
        reasons.append(f"文件名共享标识符(+10): {list(shared)}")

    return score, reasons


def _match_email_extras_to_invoices(
    extra_files: list,
    invoice_infos: list,
    config: dict | None = None,
) -> tuple[dict[int, list], list]:
    """Map each extra to one parsed invoice using scoring or single-invoice routing."""
    if not invoice_infos:
        return {}, list(extra_files)

    invoice_count = len(invoice_infos)
    evidence_count = len(extra_files)

    allow_unconditional = False
    if config:
        allow_unconditional = config.get("allow_unconditional_single_invoice_extras", False)

    # Case 1: Single Invoice in Email with unconditional matching enabled
    if invoice_count == 1 and allow_unconditional:
        matched = invoice_infos[0]
        for extra in extra_files:
            orig_name = getattr(extra, "original_name", "") or (Path(extra.file_path).name if getattr(extra, "file_path", None) else "")
            _log.info(
                "  单发票邮件：证明材料 %s 直接自动关联到唯一的发票 %s (无条件配置生效)",
                mask_filename(orig_name),
                mask_invoice_number(str(getattr(matched, "invoice_number", "") or "")),
            )
        return {id(matched): list(extra_files)}, []

    # Calculate attachment rank for sorting consistency
    def get_info_idx(info):
        orig = getattr(info, "original_file", None)
        return getattr(orig, "attachment_index", 999)
    sorted_infos = sorted(invoice_infos, key=get_info_idx)
    for r, info in enumerate(sorted_infos):
        info.attachment_rank = r

    def get_extra_idx(extra):
        return getattr(extra, "attachment_index", 999)
    sorted_extras = sorted(extra_files, key=get_extra_idx)
    for r, extra in enumerate(sorted_extras):
        extra.attachment_rank = r

    # Construct invoice hints
    invoice_hints = {}
    for info in invoice_infos:
        orig_file = getattr(info, "original_file", None)
        orig_name = ""
        if orig_file:
            orig_name = getattr(orig_file, "original_name", "") or (Path(orig_file.file_path).name if getattr(orig_file, "file_path", None) else "")
        invoice_hints[id(info)] = {
            "invoice_number": getattr(info, "invoice_number", ""),
            "invoice_code": getattr(info, "invoice_code", ""),
            "invoice_date": getattr(info, "invoice_date", ""),
            "total_amount": _normalize_amount_for_match(getattr(info, "total_amount", "")),
            "amount": _normalize_amount_for_match(getattr(info, "amount", "")),
            "seller_name": getattr(info, "seller_name", ""),
            "original_name": orig_name,
            "attachment_index": getattr(orig_file, "attachment_index", 999),
            "attachment_rank": getattr(info, "attachment_rank", 999),
            "possible_order_index": _extract_possible_order_index(orig_name),
        }

    # Construct evidence hints
    evidence_hints = {}
    for extra in extra_files:
        orig_name = getattr(extra, "original_name", "") or (Path(extra.file_path).name if getattr(extra, "file_path", None) else "")
        file_path_str = getattr(extra, "file_path", "")
        file_path = Path(file_path_str) if file_path_str else None

        # Simple text extraction for scoring dates and amounts
        pdf_text = ""
        if file_path:
            pdf_text = _extract_pdf_text_simple(file_path)

        hints = _extract_evidence_match_hints(None, file_path, orig_name)
        if pdf_text:
            # Extract date (YYYY-MM-DD)
            for d in re.findall(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", pdf_text):
                hints["dates"].append(f"{d[0]}-{int(d[1]):02d}-{int(d[2]):02d}")
            # YYYY年MM月DD日
            for d in re.findall(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", pdf_text):
                hints["dates"].append(f"{d[0]}-{int(d[1]):02d}-{int(d[2]):02d}")
            # Extract money candidates
            for amt in _extract_amount_candidates_for_evidence(pdf_text):
                hints["amounts"].append(amt)

            hints["dates"] = list(set(hints["dates"]))
            hints["amounts"] = list(set(hints["amounts"]))

        evidence_hints[id(extra)] = {
            "original_name": orig_name,
            "text": pdf_text,
            "dates": hints["dates"],
            "amounts": hints["amounts"],
            "attachment_index": getattr(extra, "attachment_index", 999),
            "attachment_rank": getattr(extra, "attachment_rank", 999),
            "possible_order_index": _extract_possible_order_index(orig_name),
        }

    # Case 2: Single Invoice conservative matching (allow_unconditional = False)
    if invoice_count == 1:
        matched_info = invoice_infos[0]
        matched_extras = []
        unmatched_extras = []
        for extra in extra_files:
            ev_hint = evidence_hints[id(extra)]
            inv_hint = invoice_hints[id(matched_info)]
            score, reasons = score_evidence_invoice_match(ev_hint, inv_hint, invoice_count, evidence_count)

            file_path_str = getattr(extra, "file_path", "")
            file_path = Path(file_path_str) if file_path_str else None

            combined_text_for_transport = ev_hint["original_name"] + " " + ev_hint["text"]
            is_evidence = _is_evidence_document(None, file_path, text_hint=ev_hint["original_name"]) or \
                          _looks_like_transport_evidence(combined_text_for_transport)

            # 排除附件顺序分和随机 shared token 分，必须有强证据（如日期/金额/发票号代码/文件名序号）
            effective_score = score
            for r_msg in reasons:
                if "附件顺序" in r_msg:
                    effective_score -= 15
                elif "文件名共享标识符" in r_msg:
                    effective_score -= 10

            if effective_score > 0 or is_evidence:
                matched_extras.append(extra)
                _log.info(
                    "  单发票邮件（保守模式）：证明材料 %s 匹配成功 (score=%d, reasons=%s, is_evidence=%s)，关联到唯一发票 %s",
                    mask_filename(ev_hint["original_name"]),
                    score,
                    ", ".join(reasons),
                    is_evidence,
                    mask_invoice_number(str(getattr(matched_info, "invoice_number", "") or "")),
                )
            else:
                unmatched_extras.append(extra)
                _log.info(
                    "  单发票邮件（保守模式）：证明材料 %s 未通过保守匹配校验，准备保留为待关联 (score=%d)",
                    mask_filename(ev_hint["original_name"]),
                    score,
                )
        return {id(matched_info): matched_extras}, unmatched_extras

    # Case 3: Multiple Invoices in Email -> strict matching
    matches_by_invoice: dict[int, list] = {}
    unmatched = []
    extra_matches = []

    for extra in extra_files:
        ev_hint = evidence_hints[id(extra)]
        scores = []
        for info in invoice_infos:
            inv_hint = invoice_hints[id(info)]
            score, reasons = score_evidence_invoice_match(ev_hint, inv_hint, invoice_count, evidence_count)
            scores.append((info, score, reasons))

        scores.sort(key=lambda x: x[1], reverse=True)
        if not scores:
            unmatched.append(extra)
            continue

        best_info, best_score, best_reasons = scores[0]

        is_valid_match = False
        if best_score >= 70:
            if len(scores) > 1:
                second_score = scores[1][1]
                if best_score - second_score >= 20:
                    is_valid_match = True
                else:
                    _log.info(
                        "  多发票邮件：证明材料 %s 与两张发票匹配分数太接近(最高分=%d, 次高分=%d)，置信度不足，准备保留为待关联",
                        mask_filename(ev_hint["original_name"]), best_score, second_score
                    )
            else:
                is_valid_match = True
        else:
            _log.info(
                "  多发票邮件：证明材料未达到自动关联阈值，准备保留为待关联: %s (最高分=%d, 原因=%s)",
                mask_filename(ev_hint["original_name"]), best_score, ", ".join(best_reasons)
            )

        if is_valid_match:
            extra_matches.append((extra, best_info, best_score, best_reasons))
        else:
            unmatched.append(extra)

    # Assign matches greedily by score
    extra_matches.sort(key=lambda x: x[2], reverse=True)
    assigned_extras = set()
    assigned_invoices = set()
    strict_one_to_one = (invoice_count == evidence_count and invoice_count > 1)

    for extra, info, score, reasons in extra_matches:
        if id(extra) in assigned_extras:
            continue

        if strict_one_to_one and id(info) in assigned_invoices:
            unmatched.append(extra)
            _log.info(
                "  多发票同数目邮件（一对一硬化）：证明材料 %s 的最佳匹配发票 %s 已被更匹配的材料占用，退回为待关联",
                mask_filename(getattr(extra, "original_name", "") or Path(extra.file_path).name),
                mask_invoice_number(str(getattr(info, "invoice_number", "") or "")),
            )
            continue

        assigned_extras.add(id(extra))
        if strict_one_to_one:
            assigned_invoices.add(id(info))

        matches_by_invoice.setdefault(id(info), []).append(extra)
        _log.info(
            "  多发票邮件：证明材料按 %s 自动匹配到发票 %s，score=%d reason=%s",
            "日期+金额/文件名/顺序",
            mask_invoice_number(str(getattr(info, "invoice_number", "") or "")),
            score,
            ", ".join(reasons)
        )

    return matches_by_invoice, unmatched



@dataclass(frozen=True)
class LocalImportItemResult:
    status: str
    invoice_id: int | None = None
    created: bool = False
    restored: bool = False
    reviewable: bool = False
    source_name: str = ""
    duplicate_kind: str = ""
    match_flags: tuple[tuple[str, bool], ...] = ()
    failure_reason: str = ""

    def __iter__(self):
        return iter((self.status, self.invoice_id))

    def duplicate_outcome(self) -> dict | None:
        if self.status != "duplicate" or self.invoice_id is None:
            return None
        return {
            "source_name": self.source_name,
            "existing_invoice_id": int(self.invoice_id),
            "duplicate_kind": self.duplicate_kind or "invoice_identity",
            "reason_flags": dict(self.match_flags),
        }


@dataclass(frozen=True)
class DeferredLocalEvidence:
    """Evidence recognized during a directory import, ready to match after its invoices."""

    parsed: InvoiceInfo | None
    file_path: Path
    source_name: str
    preserve_source_path: bool


def _duplicate_item_result(
    existing: dict,
    source_name: str,
    *,
    duplicate_kind: str,
    parsed=None,
    file_hash: str = "",
    restored: bool = False,
    reviewable: bool = False,
) -> LocalImportItemResult:
    """Keep a privacy-safe explanation for a duplicate import decision."""
    flags = {
        "invoice_number_match": bool(
            parsed is not None
            and getattr(parsed, "invoice_number", "")
            and existing.get("invoice_number") == getattr(parsed, "invoice_number", "")
        ),
        "total_amount_match": bool(
            parsed is not None
            and getattr(parsed, "total_amount", "")
            and existing.get("total_amount") == getattr(parsed, "total_amount", "")
        ),
        "seller_name_match": bool(
            parsed is not None
            and getattr(parsed, "seller_name", "")
            and existing.get("seller_name") == getattr(parsed, "seller_name", "")
        ),
        "invoice_date_match": bool(
            parsed is not None
            and getattr(parsed, "invoice_date", "")
            and existing.get("invoice_date") == getattr(parsed, "invoice_date", "")
        ),
        "file_hash_match": bool(
            file_hash and existing.get("file_hash") == file_hash
        ),
    }
    return LocalImportItemResult(
        status="restored" if restored else "duplicate",
        invoice_id=int(existing["id"]),
        created=False,
        restored=restored,
        reviewable=(reviewable if restored else False),
        source_name=source_name,
        duplicate_kind=duplicate_kind,
        match_flags=tuple(flags.items()),
    )


def _import_local_evidence(
    db: InvoiceDB,
    parsed,
    file_path: Path,
    source_name: str,
    categories: dict,
    preserve_source_path: bool = False,
    *,
    defer: bool = False,
    cancelled: bool = False,
) -> LocalImportItemResult | DeferredLocalEvidence | None:
    """Attach strong-matched evidence or retain it as a pending-link record."""
    if not _is_evidence_document(parsed, file_path, source_name):
        return None
    if defer:
        return DeferredLocalEvidence(parsed, file_path, source_name, preserve_source_path)

    # Keep the candidate lookup and association on a single SQLite snapshot.
    with db.automatic_evidence_transaction():
        if cancelled:
            matching_invoice, match_status = None, "cancelled"
        else:
            matching_invoice, match_status = _find_matching_invoice_for_evidence(
                db, parsed, file_path, source_name=source_name,
            )
        if matching_invoice:
            attached = _attach_evidence_to_invoice(db, matching_invoice, file_path)
            if not attached and not preserve_source_path and not db.is_registered_evidence_path(file_path, RUNTIME_DIR):
                try:
                    file_path.unlink()
                except OSError:
                    pass
            return _duplicate_item_result(
                matching_invoice,
                source_name,
                duplicate_kind="evidence_duplicate",
                parsed=parsed,
                file_hash=_sha256_file(file_path) if file_path.exists() else "",
            )

        parse_note = str(getattr(parsed, "parse_note", "") or "")
        if match_status == "cancelled":
            note = "导入已取消，待关联证明材料，请人工核对"
        elif match_status == "multiple_numbers":
            note = "发票号码对应多张候选发票，请核对原件后人工关联证明材料"
            _log.info("  发现多个号码匹配的主发票，已保留为待关联证明材料")
        elif match_status == "multiple":
            note = "疑似滴滴/出租车证明材料，但匹配到多张候选发票，请人工关联"
            _log.info("  发现多个候选主发票，已保留为待关联证明材料")
        elif match_status == "unmatched":
            note = "发现疑似证明材料，但没有唯一匹配的主发票，请人工关联"
            _log.info("  发现疑似证明材料，但没有唯一匹配的主发票，请人工关联")
        else:
            note = f"待关联证明材料: {parse_note or '未匹配到已有发票号码'}"

        # An existing material may have been explicitly associated before
        # this import. Keep its identity and registered path intact.
        registered = db.find_registered_evidence_source(file_path, RUNTIME_DIR)
        if registered is not None:
            return _duplicate_item_result(
                registered, source_name, duplicate_kind="exact_file",
                file_hash=_sha256_file(file_path) if file_path.exists() else "",
            )
        return _insert_local_exception(
            db=db,
            file_path=file_path,
            original_name=source_name,
            note=note,
            categories=categories,
            invoice_type="待关联证明材料",
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _path_is_within(path: Path, parent: Path) -> bool:
    try:
        path = path.resolve()
        parent = parent.resolve()
    except Exception:
        return False
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _looks_like_fiscal_platform_seller_name(name: str) -> bool:
    if not name:
        return False
    name = name.strip()
    # Matches XX省/市/自治区/特别行政区财政电子票据
    pat = re.compile(
        r"^(?:[\u4e00-\u9fff]{2,12}?(?:省|市|自治区|特别行政区))?财政电子票据$"
    )
    if pat.match(name):
        return True

    # Matches various platform names
    platforms = [
        "财政电子票据公共服务平台",
        "财政电子票据服务平台",
        "财政票据公共服务平台",
    ]
    if any(p in name for p in platforms):
        return True

    return False


def _refresh_invoice_from_parse(
    db: InvoiceDB,
    existing: dict,
    *,
    invoice_number: str,
    invoice_code: str,
    invoice_date: str,
    amount: str,
    total_amount: str,
    seller_name: str,
    buyer_name: str,
    invoice_type: str,
    category: str,
    has_extra: bool,
    extra_type: str,
    missing_extra: bool,
    parse_note: str,
    item_name: str = "",
    expense_date: str = "",
    date_source: str = "",
    buyer_tax_id: str | None = None,
    tax_amount: str | None = None,
    tax_rate: str | None = None,
    force_refresh_metadata: bool = False,
    evidence_required: bool | None = None,
) -> bool:
    """Refresh parsed invoice metadata in place, with safe backfill.

    - approved/claimed invoices: skip business-field refresh (only backfill attachment_path)
    - to_review/error invoices: refresh all fields + safe backfill missing fields

    Safety constraints on force_refresh_metadata:
    - force_refresh_metadata=True is a dangerous explicit overwrite mode, which will overwrite
      existing business metadata fields. It should only be used in scenarios where explicit user
      intent requires metadata force-refresh.
    - By default, force_refresh_metadata=False is used for safe backfilling, ensuring existing
      fields (seller_name, amount, invoice_date, category) are preserved if non-empty.
    - Both approved and claimed records are never overwritten for business fields under any circumstances.
    """
    existing_status = str(existing.get("review_status") or "to_review")
    is_approved = existing_status in ("approved",)
    is_claimed = db.count_claim_links(existing["id"]) > 0

    if is_approved or is_claimed:
        # Approved or Claimed: skip business-field metadata overwrite, but signal
        # success so callers can still backfill attachment_path.
        reason = "已审核" if is_approved else "已报销"
        _log.info("  重复发票%s，跳过元数据刷新但允许附件回填: existing_id=%d", reason, existing["id"])
        return True

    # For to_review / error / ignored: refresh + safe backfill missing fields
    existing_category = str(existing.get("category") or "").strip()
    existing_seller = str(existing.get("seller_name") or "").strip()

    backfill_dining = False
    if existing_category in ("", "其他", "未分类") and category == "餐饮" and item_name:
        dining_kws = ["餐饮服务", "餐费", "盒饭", "炒饭", "饭", "饮品", "早餐", "午餐", "晚餐", "小吃"]
        if any(kw in item_name.lower() for kw in dining_kws):
            backfill_dining = True

    backfill_fiscal_seller = False
    backfill_fiscal_category = False
    clear_miswritten_platform_seller = False
    if existing_status == "to_review" and not is_claimed:
        new_is_fiscal_fallback = (
            seller_name
            and ("开票/收款/执收单位识别" in parse_note or "票据章附近文本推断" in parse_note)
            and not any(kw in parse_note for kw in ["检测到财政电子票据平台", "未识别到具体开票单位", "platform_only"])
        )
        if not existing_seller and new_is_fiscal_fallback:
            backfill_fiscal_seller = True
        if existing_category in ("", "其他", "未分类") and category == "过路费":
            backfill_fiscal_category = True

        is_platform_only_parse = "未识别到具体开票单位" in parse_note or "platform_only" in parse_note
        if _looks_like_fiscal_platform_seller_name(existing_seller) and is_platform_only_parse:
            clear_miswritten_platform_seller = True

    if force_refresh_metadata:
        backfill_fields = {}
        for field_key, new_val in [
            ("seller_name", seller_name),
            ("buyer_name", buyer_name),
            ("invoice_date", invoice_date),
            ("total_amount", total_amount),
            ("amount", amount),
            ("category", category),
            ("invoice_type", invoice_type),
        ]:
            existing_val = str(existing.get(field_key) or "").strip()
            new_val_str = str(new_val or "").strip()
            if new_val_str and not existing_val:
                backfill_fields[field_key] = new_val_str

        # If safe backfill dining applies, ensure we backfill category as dining even if not empty (like "其他")
        if backfill_dining and backfill_fields.get("category") != "餐饮":
            backfill_fields["category"] = "餐饮"

        # Apply fiscal fallback backfills if conditions met
        if backfill_fiscal_seller:
            backfill_fields["seller_name"] = seller_name
        if backfill_fiscal_category:
            backfill_fields["category"] = "过路费"

        if backfill_fields:
            db.update_invoice_missing_fields(
                existing["id"], backfill_fields, only_if_empty=True,
            )

        if backfill_dining:
            _log.info("重复发票根据项目名称回填消费类型: existing_id=%d, category=餐饮", existing["id"])

        if backfill_fiscal_seller or backfill_fiscal_category:
            f_list = []
            if backfill_fiscal_seller:
                f_list.append("seller_name")
            if backfill_fiscal_category:
                f_list.append("category")
            _log.info("财政票据开票单位 fallback 已回填: existing_id=%d, fields=%s", existing["id"], ",".join(f_list))

        if clear_miswritten_platform_seller:
            _log.info("财政票据平台名不是销售方，已清空旧的 seller_name: existing_id=%d", existing["id"])

        return db.update_invoice_parsed_metadata(
            existing["id"],
            invoice_number=invoice_number,
            invoice_code=invoice_code,
            invoice_date=invoice_date,
            amount=amount,
            total_amount=total_amount,
            seller_name=seller_name,
            buyer_name=buyer_name,
            buyer_tax_id=buyer_tax_id, tax_amount=tax_amount, tax_rate=tax_rate,
            invoice_type=invoice_type,
            category=category,
            has_extra=has_extra,
            extra_type=extra_type,
            missing_extra=missing_extra,
            evidence_required=evidence_required,
            parse_success=True,
            parse_note=parse_note,
            item_name=item_name,
            expense_date=expense_date,
            date_source=date_source,
        )
    else:
        # Safe backfill (default): do not overwrite non-empty fields in existing.
        # Ensure seller_name, amount, invoice_date (date), category, etc. are preserved if non-empty.
        if clear_miswritten_platform_seller:
            updated_seller_name = ""
        elif backfill_fiscal_seller:
            updated_seller_name = seller_name
        else:
            updated_seller_name = existing.get("seller_name") if str(existing.get("seller_name") or "").strip() else seller_name

        updated_amount = existing.get("amount") if str(existing.get("amount") or "").strip() else amount
        updated_total_amount = existing.get("total_amount") if str(existing.get("total_amount") or "").strip() else total_amount
        updated_invoice_date = existing.get("invoice_date") if str(existing.get("invoice_date") or "").strip() else invoice_date

        weak_sources = {"", "unknown", "legacy", "invoice_date"}
        strong_sources = {"travel_date", "service_date", "payment_date"}

        new_expense_date_clean = str(expense_date or "").strip()
        new_date_source_clean = str(date_source or "").strip()
        existing_expense_date_clean = str(existing.get("expense_date") or "").strip()
        existing_date_source_clean = str(existing.get("date_source") or "").strip()

        # Date source upgrade rule
        is_upgrade = (
            new_expense_date_clean
            and new_date_source_clean in strong_sources
            and existing_date_source_clean in weak_sources
            and existing_expense_date_clean != new_expense_date_clean
        )

        if is_upgrade:
            updated_expense_date = new_expense_date_clean
            updated_date_source = new_date_source_clean
            _log.info(
                "  重复发票费用日期升级: existing_id=%d, %s(%s) -> %s(%s)",
                existing["id"],
                existing_expense_date_clean or "空",
                existing_date_source_clean or "空",
                new_expense_date_clean,
                new_date_source_clean
            )
        else:
            updated_expense_date = existing.get("expense_date") if existing_expense_date_clean else expense_date
            updated_date_source = existing.get("date_source") if existing_date_source_clean else date_source

        if backfill_fiscal_category:
            updated_category = "过路费"
        elif backfill_dining:
            updated_category = "餐饮"
        else:
            updated_category = existing.get("category") if str(existing.get("category") or "").strip() else category

        updated_buyer_name = existing.get("buyer_name") if str(existing.get("buyer_name") or "").strip() else buyer_name
        updated_invoice_type = existing.get("invoice_type") if str(existing.get("invoice_type") or "").strip() else invoice_type
        updated_invoice_code = existing.get("invoice_code") if str(existing.get("invoice_code") or "").strip() else invoice_code
        updated_item_name = existing.get("item_name") if str(existing.get("item_name") or "").strip() else item_name

        # Log fields being backfilled
        backfilled_logs = []
        fiscal_logged_fields = set()
        if backfill_fiscal_seller:
            fiscal_logged_fields.add("seller_name")
        if backfill_fiscal_category:
            fiscal_logged_fields.add("category")

        for k, old, new in [
            ("seller_name", existing.get("seller_name"), seller_name),
            ("amount", existing.get("amount"), amount),
            ("total_amount", existing.get("total_amount"), total_amount),
            ("invoice_date", existing.get("invoice_date"), invoice_date),
            ("expense_date", existing.get("expense_date"), expense_date),
            ("category", existing.get("category"), updated_category),
            ("buyer_name", existing.get("buyer_name"), buyer_name),
            ("invoice_type", existing.get("invoice_type"), invoice_type),
            ("invoice_code", existing.get("invoice_code"), invoice_code),
        ]:
            if k in fiscal_logged_fields:
                continue
            if not str(old or "").strip() and str(new or "").strip():
                backfilled_logs.append(k)

        if backfilled_logs:
            _log.info("  重复发票回填空字段: existing_id=%d, fields=%s", existing["id"], ",".join(backfilled_logs))

        if backfill_dining:
            _log.info("重复发票根据项目名称回填消费类型: existing_id=%d, category=餐饮", existing["id"])

        if backfill_fiscal_seller or backfill_fiscal_category:
            f_list = sorted(list(fiscal_logged_fields))
            _log.info("财政票据开票单位 fallback 已回填: existing_id=%d, fields=%s", existing["id"], ",".join(f_list))

        if clear_miswritten_platform_seller:
            _log.info("财政票据平台名不是销售方，已清空旧的 seller_name: existing_id=%d", existing["id"])

        return db.update_invoice_parsed_metadata(
            existing["id"],
            invoice_number=existing.get("invoice_number") or invoice_number,
            invoice_code=updated_invoice_code,
            invoice_date=updated_invoice_date,
            amount=updated_amount,
            total_amount=updated_total_amount,
            seller_name=updated_seller_name,
            buyer_name=updated_buyer_name,
            buyer_tax_id=existing.get("buyer_tax_id") if existing.get("buyer_tax_id") is not None else buyer_tax_id,
            tax_amount=existing.get("tax_amount") if existing.get("tax_amount") is not None else tax_amount,
            tax_rate=existing.get("tax_rate") if existing.get("tax_rate") is not None else tax_rate,
            invoice_type=updated_invoice_type,
            category=updated_category,
            use_seller_preference=(
                not existing_category or updated_category != existing_category
                or (existing.get("parse_success") in (0, False, "0")
                    and existing_category in ("其他", "未分类"))
            ),
            has_extra=has_extra,
            extra_type=extra_type,
            missing_extra=missing_extra,
            parse_success=True,
            parse_note=parse_note,
            item_name=updated_item_name,
            expense_date=updated_expense_date,
            date_source=updated_date_source,
        )


def _restore_existing_invoice_if_deleted(db: InvoiceDB, existing: dict, context: str) -> dict:
    """Restore a matching soft-deleted invoice before refreshing parsed metadata."""
    if int(existing.get("is_deleted") or 0) != 1:
        return existing
    if db.restore_invoice(existing["id"]):
        existing = dict(existing)
        existing["is_deleted"] = 0
        existing["_was_restored"] = True
        _log.info("  已恢复已删除的重复发票(%s): %s", context, mask_invoice_number(existing.get("invoice_number", "")))
    return existing


def _identity_key(value: object) -> str:
    """Return a comparison key that ignores case and incidental whitespace."""
    return " ".join(str(value or "").split()).casefold()


def _same_identity_value(left: object, right: object) -> bool:
    left_key = _identity_key(left)
    right_key = _identity_key(right)
    return bool(left_key) and left_key == right_key


def _find_existing_invoice_for_parse(
    db: InvoiceDB,
    invoice_number: str,
    total_amount: str,
    seller_name: str,
    invoice_code: str = "",
    include_deleted: bool = True,
) -> dict | None:
    """Find an existing invoice using the strongest parsed identity available.

    Identity precedence:

    1. ``invoice_code + invoice_number`` when the parsed document exposes a
       code: legacy 8/12-digit invoice numbers are only unique inside one
       issuer, so the code is part of the document identity.
    2. the exact DB unique key ``(invoice_number, total_amount, seller_name)``.
    3. ``invoice_number + total_amount`` only while the stored seller does not
       contradict the parsed seller.  A same-number, same-amount record with a
       different seller is a different invoice (another issuer reusing the
       number); this returns ``None`` so the caller inserts it as its own row
       instead of silently folding two invoices together.  The DB unique key
       permits that row because the seller is part of the key.

    Genuine duplicates (1 and 2) keep the existing soft-delete restore
    behaviour; the weak fallback (3) never resurrects a deleted record.
    Records without an invoice number have no stable identity and never match.
    """
    invoice_number = str(invoice_number or "").strip()
    total_amount = str(total_amount or "").strip()
    seller_name = str(seller_name or "").strip()
    invoice_code = str(invoice_code or "").strip()

    if not invoice_number:
        # Seller + amount is only a weak heuristic and cannot establish invoice
        # identity for either a numbered invoice or an unnumbered receipt.
        return None

    # 1) Code + number identity.  The public DB lookup API cannot filter by
    #    invoice_code, so inspect the newest same-number row and accept it only
    #    when the stored code agrees; otherwise fall through to the keys below.
    if invoice_code:
        by_number = db.find_invoice_by_number(
            invoice_number, include_deleted=include_deleted
        )
        if by_number and _same_identity_value(
            by_number.get("invoice_code"), invoice_code
        ):
            return by_number

    # 2) The exact identity the DB unique constraint already enforces.
    if seller_name:
        exact = db.find_invoice_by_unique_fields(
            invoice_number, total_amount, seller_name, include_deleted=include_deleted
        )
        if exact:
            return exact

    # 3) Number + amount, but never across a contradictory seller.
    candidate = db.find_invoice_by_number_and_amount(
        invoice_number, total_amount, include_deleted=include_deleted
    )
    if not candidate:
        return None
    stored_seller = str(candidate.get("seller_name") or "").strip()
    if (
        seller_name
        and stored_seller
        and not _same_identity_value(seller_name, stored_seller)
    ):
        # Same number+amount from a different seller => a different invoice.
        return None
    if int(candidate.get("is_deleted") or 0) != 0:
        # Keep the previous behaviour: the weak fallback never restores a
        # deleted record; genuine duplicates are restored through 1 or 2.
        return None
    return candidate


def _log_existing_invoice_duplicate(existing: dict, reason: str) -> None:
    _log.info(
        "  跳过重复发票: existing_id=%s review_status=%s is_deleted=%s duplicate_reason=%s",
        existing.get("id"),
        existing.get("review_status", ""),
        existing.get("is_deleted", 0),
        reason,
    )


def _insert_local_exception(
    db: InvoiceDB,
    file_path: Path,
    original_name: str,
    note: str,
    categories: dict,
    invoice_type: str = "本地导入待处理",
) -> LocalImportItemResult:
    file_hash = _sha256_file(file_path) if file_path.exists() else ""
    existing_by_hash = db.find_invoice_by_file_hash(file_hash, include_deleted=True) if file_hash else None
    if existing_by_hash:
        existing_by_hash = _restore_existing_invoice_if_deleted(db, existing_by_hash, "本地导入")
        is_restored = bool(existing_by_hash.get("_was_restored"))
        is_rev = (existing_by_hash.get("review_status") or review_status.TO_REVIEW) == review_status.TO_REVIEW
        if int(existing_by_hash.get("is_deleted") or 0) == 0 and not is_restored and existing_by_hash.get("attachment_path"):
            _log.info("  本地导入跳过重复文件: %s", mask_filename(original_name))
            return _duplicate_item_result(
                existing_by_hash,
                original_name,
                duplicate_kind="exact_file",
                file_hash=file_hash,
            )
        category, _, _ = _classify(original_name, "local import", "", categories)
        import_date = datetime.now().strftime("%Y-%m-%d")
        att_dir = RUNTIME_DIR / "attachments"
        attachment_path = _rename_by_invoice_code(
            str(file_path),
            invoice_code="exception",
            invoice_date=import_date,
            att_dir=att_dir,
            category=category,
            original_name=original_name,
            fallback_date=import_date,
        )
        db.update_invoice_file_paths(existing_by_hash["id"], attachment_path=attachment_path)
        _log.info("  本地导入恢复已删除待处理文件: %s", mask_filename(original_name))
        return _duplicate_item_result(
            existing_by_hash,
            original_name,
            duplicate_kind="exact_file",
            file_hash=file_hash,
            restored=is_restored,
            reviewable=is_rev,
        )

    category, extra_type, extra_required = _classify(original_name, "local import", "", categories)
    import_date = datetime.now().strftime("%Y-%m-%d")
    att_dir = RUNTIME_DIR / "attachments"
    attachment_path = _rename_by_invoice_code(
        str(file_path),
        invoice_code="exception",
        invoice_date=import_date,
        att_dir=att_dir,
        category=category,
        original_name=original_name,
        fallback_date=import_date,
    )

    rec = {
        "invoice_number": "",
        "invoice_code": "",
        "invoice_date": "",
        "expense_date": "",
        "date_source": "unknown",
        "amount": "",
        "total_amount": "",
        "seller_name": "",
        "buyer_name": "",
        "invoice_type": invoice_type,
        "category": category,
        "has_extra": False,
        "extra_type": extra_type,
        "missing_extra": extra_required,
        "evidence_required": extra_required,
        "mail_uid": None,
        "mail_subject": f"本地导入: {original_name}",
        "mail_date": "",
        "mail_sender": "local import",
        "parse_success": False,
        "parse_note": note,
        "attachment_path": attachment_path,
        "extra_paths": [],
        "file_hash": file_hash,
    }
    row_id = db.insert_invoice(rec)
    return LocalImportItemResult(
        status="pending_manual",
        invoice_id=row_id,
        created=True,
        restored=False,
        reviewable=True,
    )


def _import_local_pdf(
    source_name: str,
    file_path: Path,
    db: InvoiceDB,
    parser: InvoiceParser,
    categories: dict,
    att_dir: Path,
    preserve_source_path: bool = False,
    *,
    defer_evidence: bool = False,
) -> LocalImportItemResult | DeferredLocalEvidence:
    file_hash = _sha256_file(file_path) if file_path.exists() else ""
    existing_by_hash = db.find_invoice_by_file_hash(file_hash, include_deleted=True) if file_hash else None

    info = parser.parse_pdf(str(file_path))
    evidence_result = _import_local_evidence(
        db=db,
        parsed=info,
        file_path=file_path,
        source_name=source_name,
        categories=categories,
        preserve_source_path=preserve_source_path,
        defer=defer_evidence,
    )
    if evidence_result is not None:
        return evidence_result

    if not info.parse_success:
        return _insert_local_exception(
            db=db,
            file_path=file_path,
            original_name=source_name,
            note=info.parse_note or "本地导入PDF解析失败",
            categories=categories,
        )

    # If duplicate file hash, check if it's a re-import of the exact same record or a new file
    if existing_by_hash:
        existing_by_hash = _restore_existing_invoice_if_deleted(db, existing_by_hash, "本地导入")
        is_restored = bool(existing_by_hash.get("_was_restored"))
        is_rev = (existing_by_hash.get("review_status") or review_status.TO_REVIEW) == review_status.TO_REVIEW
        category, extra_type, extra_required = _classify(
            f"{source_name} {info.invoice_type or ''}", "local import",
            info.seller_name or "", categories,
            item_name=info.item_name, invoice_type=info.invoice_type,
            raw_text=info.raw_text, parse_note=info.parse_note,
            db=db,
        )
        refreshed = _refresh_invoice_from_parse(
            db=db,
            existing=existing_by_hash,
            invoice_number=info.invoice_number or "",
            invoice_code=info.invoice_code or "",
            invoice_date=info.invoice_date or "",
            expense_date=info.expense_date or "",
            date_source=info.date_source or "",
            amount=info.amount or "",
            total_amount=info.total_amount or "",
            seller_name=info.seller_name or "",
            buyer_name=info.buyer_name or "",
            buyer_tax_id=getattr(info, "buyer_tax_id", None),
            tax_amount=getattr(info, "tax_amount", None),
            tax_rate=getattr(info, "tax_rate", None),
            invoice_type=info.invoice_type or "本地导入发票",
            category=category,
            has_extra=bool(extra_type),
            extra_type=extra_type,
            missing_extra=extra_required,
            evidence_required=extra_required,
            parse_note=info.parse_note or "本地导入",
            item_name=info.item_name,
        )
        if refreshed:
            _log.info(
                "  本地导入更新已存在发票: %s (%s)",
                mask_invoice_number(info.invoice_number),
                mask_filename(source_name),
            )
            return _duplicate_item_result(
                existing_by_hash,
                source_name,
                duplicate_kind="exact_file",
                parsed=info,
                file_hash=file_hash,
                restored=is_restored,
                reviewable=is_rev,
            )
        _log.info("  本地导入跳过重复文件: %s", mask_filename(source_name))
        return _duplicate_item_result(
            existing_by_hash,
            source_name,
            duplicate_kind="exact_file",
            parsed=info,
            file_hash=file_hash,
            restored=is_restored,
            reviewable=is_rev,
        )

    # A bilingual or regenerated receipt can have different bytes and omit
    # different optional fields. Its provider order ID remains the stable key.
    if info.invoice_type == "网约车电子收据" and info.invoice_number:
        existing_receipt = db.find_invoice_by_number(info.invoice_number, include_deleted=True)
        if existing_receipt and existing_receipt.get("invoice_type") == "网约车电子收据":
            existing_receipt = _restore_existing_invoice_if_deleted(
                db, existing_receipt, "本地导入收据"
            )
            is_restored = bool(existing_receipt.get("_was_restored"))
            is_rev = (existing_receipt.get("review_status") or review_status.TO_REVIEW) == review_status.TO_REVIEW
            category, extra_type, extra_required = _classify(
                f"{source_name} {info.invoice_type or ''}", "local import",
                info.seller_name or existing_receipt.get("seller_name") or "", categories,
                item_name=info.item_name, invoice_type=info.invoice_type,
                raw_text=info.raw_text, parse_note=info.parse_note,
                db=db,
            )
            _refresh_invoice_from_parse(
                db=db,
                existing=existing_receipt,
                invoice_number=info.invoice_number,
                invoice_code=info.invoice_code or existing_receipt.get("invoice_code") or "",
                invoice_date=info.invoice_date or existing_receipt.get("invoice_date") or "",
                expense_date=info.expense_date or existing_receipt.get("expense_date") or "",
                date_source=info.date_source or existing_receipt.get("date_source") or "",
                amount=info.amount or existing_receipt.get("amount") or "",
                total_amount=info.total_amount or existing_receipt.get("total_amount") or "",
                seller_name=info.seller_name or existing_receipt.get("seller_name") or "",
                buyer_name=info.buyer_name or existing_receipt.get("buyer_name") or "",
                buyer_tax_id=getattr(info, "buyer_tax_id", None),
                tax_amount=getattr(info, "tax_amount", None),
                tax_rate=getattr(info, "tax_rate", None),
                invoice_type=info.invoice_type or existing_receipt.get("invoice_type") or "",
                category=category or existing_receipt.get("category") or "",
                has_extra=bool(extra_type) or bool(existing_receipt.get("has_extra")),
                extra_type=extra_type or existing_receipt.get("extra_type") or "",
                missing_extra=extra_required,
                evidence_required=extra_required,
                parse_note=info.parse_note or existing_receipt.get("parse_note") or "",
                item_name=info.item_name,
            )
            attached = _attach_evidence_to_invoice(db, existing_receipt, file_path)
            if attached:
                _log.info(
                    "  已合并同一订单的收据版本: invoice_id=%s file=%s",
                    existing_receipt["id"],
                    mask_filename(source_name),
                )
                return _duplicate_item_result(
                    existing_receipt,
                    source_name,
                    duplicate_kind="receipt_version",
                    parsed=info,
                    file_hash=file_hash,
                    restored=is_restored,
                    reviewable=is_rev,
                )
            return _duplicate_item_result(
                existing_receipt,
                source_name,
                duplicate_kind="receipt_version",
                parsed=info,
                file_hash=file_hash,
                restored=is_restored,
                reviewable=is_rev,
            )

    # Check for duplicate by the full invoice uniqueness key.
    existing_by_fields = db.find_invoice_by_unique_fields(
        info.invoice_number, info.total_amount, info.seller_name, include_deleted=True
    )
    if existing_by_fields:
        existing_by_fields = _restore_existing_invoice_if_deleted(db, existing_by_fields, "本地导入")
        is_restored = bool(existing_by_fields.get("_was_restored"))
        is_rev = (existing_by_fields.get("review_status") or review_status.TO_REVIEW) == review_status.TO_REVIEW
        if existing_by_fields.get("seller_name") == info.seller_name:
            att_path = existing_by_fields.get("attachment_path")
            if att_path:
                full_att_path = RUNTIME_DIR / att_path
                if full_att_path.exists() and _sha256_file(full_att_path) == file_hash:
                    category, extra_type, extra_required = _classify(
                        f"{source_name} {info.invoice_type or ''}", "local import",
                        info.seller_name or "", categories,
                        item_name=info.item_name, invoice_type=info.invoice_type,
                        raw_text=info.raw_text, parse_note=info.parse_note,
                        db=db,
                    )
                    _refresh_invoice_from_parse(
                        db=db,
                        existing=existing_by_fields,
                        invoice_number=info.invoice_number or "",
                        invoice_code=info.invoice_code or "",
                        invoice_date=info.invoice_date or "",
                        expense_date=info.expense_date or "",
                        date_source=info.date_source or "",
                        amount=info.amount or "",
                        total_amount=info.total_amount or "",
                        seller_name=info.seller_name or "",
                        buyer_name=info.buyer_name or "",
                        buyer_tax_id=getattr(info, "buyer_tax_id", None),
                        tax_amount=getattr(info, "tax_amount", None),
                        tax_rate=getattr(info, "tax_rate", None),
                        invoice_type=info.invoice_type or "本地导入发票",
                        category=category,
                        has_extra=bool(extra_type),
                        extra_type=extra_type,
                        missing_extra=extra_required,
                        evidence_required=extra_required,
                        parse_note=info.parse_note or "本地导入",
                        item_name=info.item_name,
                    )
                    return _duplicate_item_result(
                        existing_by_fields,
                        source_name,
                        duplicate_kind="exact_file",
                        parsed=info,
                        file_hash=file_hash,
                        restored=is_restored,
                        reviewable=is_rev,
                    )

            if info.invoice_type == "网约车电子收据":
                attached = _attach_evidence_to_invoice(db, existing_by_fields, file_path)
                if attached:
                    _log.info(
                        "  已将同一订单的收据版本关联为证明材料: invoice_id=%s file=%s",
                        existing_by_fields["id"],
                        mask_filename(source_name),
                    )
                    return _duplicate_item_result(
                        existing_by_fields,
                        source_name,
                        duplicate_kind="receipt_version",
                        parsed=info,
                        file_hash=file_hash,
                        restored=is_restored,
                        reviewable=is_rev,
                    )

            _log.info(
                "  本地导入跳过重复发票: %s (%s)",
                mask_invoice_number(info.invoice_number),
                mask_filename(source_name),
            )
            try:
                if not preserve_source_path:
                    file_path.unlink()
            except OSError:
                pass
            return _duplicate_item_result(
                existing_by_fields,
                source_name,
                duplicate_kind="invoice_identity",
                parsed=info,
                file_hash=file_hash,
                restored=is_restored,
                reviewable=is_rev,
            )

    # Check for conflict: same number but different amount/seller/date
    existing_same_num = db.find_invoice_by_number(info.invoice_number)
    if existing_same_num:
        if (existing_same_num.get("total_amount") != info.total_amount or
            existing_same_num.get("seller_name") != info.seller_name or
            existing_same_num.get("invoice_date") != info.invoice_date):

            _log.warning(
                "  本地导入发现冲突发票 (发票号相同但内容不一致): %s (%s)",
                mask_invoice_number(info.invoice_number),
                mask_filename(source_name),
            )
            category, extra_type, extra_required = _classify(
                f"{source_name} {info.invoice_type or ''}", "local import",
                info.seller_name, categories,
                item_name=info.item_name, invoice_type=info.invoice_type,
                raw_text=info.raw_text, parse_note=info.parse_note,
                db=db,
            )
            # The conflict record below reuses the import's uniqueness key
            # (invoice_number + total_amount + seller_name). When that key is
            # already stored, the insert can only fail against the UNIQUE
            # constraint, silently losing the record together with its moved
            # attachment. When the key holder is an invoice, route the import
            # through its date-difference review instead of the doomed
            # insert. When the holder is an evidence/material record, never
            # refresh it with invoice data: fail honestly (below).
            existing_by_key = (
                db.find_invoice_by_unique_fields(
                    info.invoice_number, info.total_amount, info.seller_name,
                    include_deleted=True, include_material_records=True,
                )
                if info.invoice_number
                else None
            )
            if existing_by_key is not None and is_evidence_record(existing_by_key):
                # Evidence/material records own the unique key but are not
                # invoices: never refresh or restore them with invoice parse
                # data. That would corrupt the evidence identity (and its
                # links) while the new invoice vanished into a row the
                # review queue cannot approve. Report failed honestly; the
                # evidence record and its relations stay untouched.
                _log.warning(
                    "  本地导入冲突被证据材料占用唯一键，未入库: %s evidence_id=%s (%s)",
                    mask_invoice_number(info.invoice_number),
                    existing_by_key["id"],
                    mask_filename(source_name),
                )
                try:
                    if not preserve_source_path:
                        file_path.unlink()
                except OSError:
                    pass
                return LocalImportItemResult(
                    status="failed",
                    invoice_id=None,
                    created=False,
                    restored=False,
                    reviewable=False,
                    failure_reason=(
                        "与已有证明材料记录的唯一键冲突（发票号/金额/销售方相同），"
                        "未能作为发票入库；证明材料记录未被修改，请处理该记录后重新导入。"
                    ),
                )
            if existing_by_key is not None:
                existing_by_key = _restore_existing_invoice_if_deleted(
                    db, existing_by_key, "本地导入冲突"
                )
                is_restored = bool(existing_by_key.get("_was_restored"))
                is_rev = (
                    existing_by_key.get("review_status") or review_status.TO_REVIEW
                ) == review_status.TO_REVIEW
                _refresh_invoice_from_parse(
                    db=db,
                    existing=existing_by_key,
                    invoice_number=info.invoice_number or "",
                    invoice_code=info.invoice_code or "",
                    invoice_date=info.invoice_date or "",
                    expense_date=info.expense_date or "",
                    date_source=info.date_source or "",
                    amount=info.amount or "",
                    total_amount=info.total_amount or "",
                    seller_name=info.seller_name or "",
                    buyer_name=info.buyer_name or "",
                    buyer_tax_id=getattr(info, "buyer_tax_id", None),
                    tax_amount=getattr(info, "tax_amount", None),
                    tax_rate=getattr(info, "tax_rate", None),
                    invoice_type=info.invoice_type or "本地导入发票",
                    category=category,
                    has_extra=bool(extra_type),
                    extra_type=extra_type,
                    missing_extra=extra_required,
                    evidence_required=extra_required,
                    parse_note=info.parse_note or "本地导入",
                    item_name=info.item_name,
                )
                _log.info(
                    "  本地导入冲突转为已有记录的日期差异复核: %s existing_id=%s (%s)",
                    mask_invoice_number(info.invoice_number),
                    existing_by_key["id"],
                    mask_filename(source_name),
                )
                try:
                    if not preserve_source_path:
                        file_path.unlink()
                except OSError:
                    pass
                return _duplicate_item_result(
                    existing_by_key,
                    source_name,
                    duplicate_kind="invoice_identity",
                    parsed=info,
                    file_hash=file_hash,
                    restored=is_restored,
                    reviewable=is_rev,
                )
            if preserve_source_path:
                attachment_path = _runtime_relative(file_path)
            else:
                code = info.invoice_code or info.invoice_number
                managed_dir = att_dir / _safe_date_dirname(
                    info.invoice_date or "unknown_date"
                )
                preexisting_managed = _existing_files_under(managed_dir)
                attachment_path = _rename_by_invoice_code(
                    str(file_path),
                    code,
                    info.invoice_date or "unknown_date",
                    att_dir,
                    category=category,
                    total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    original_name=source_name,
                    expense_date=info.expense_date,
                    fallback_date=datetime.now().strftime("%Y-%m-%d"),
                )
            rec = {
                "invoice_number": info.invoice_number,
                "invoice_code": info.invoice_code,
                "invoice_date": info.invoice_date,
                "expense_date": info.expense_date,
                "date_source": info.date_source,
                "amount": info.amount,
                "total_amount": info.total_amount,
                "seller_name": info.seller_name,
                "buyer_name": info.buyer_name,
                "buyer_tax_id": getattr(info, "buyer_tax_id", None),
                "tax_amount": getattr(info, "tax_amount", None),
                "tax_rate": getattr(info, "tax_rate", None),
                "invoice_type": "本地导入冲突",
                "category": category,
                "has_extra": False,
                "extra_type": extra_type,
                "missing_extra": extra_required,
                "evidence_required": extra_required,
                "mail_uid": None,
                "mail_subject": f"本地导入冲突: {source_name}",
                "mail_date": info.invoice_date,
                "mail_sender": "local import",
                "parse_success": True,
                "review_status": "error",
                "parse_note": "发票号重复但信息不一致，请人工确认",
                "attachment_path": attachment_path,
                "extra_paths": [],
                "file_hash": file_hash,
                "item_name": info.item_name,
            }
            row_id = db.insert_invoice(rec)
            if row_id is None:
                # insert_invoice swallows the UNIQUE rejection and returns
                # None: the conflict record was not stored. Report the item as
                # failed instead of claiming created=True, and never leave
                # the already-moved attachment behind as a silent orphan.
                if not preserve_source_path:
                    _undo_managed_attachment_move(
                        attachment_path, file_path, preexisting_managed, source_name,
                    )
                _log.warning(
                    "  本地导入冲突记录未能入库(唯一键已占用): %s (%s)",
                    mask_invoice_number(info.invoice_number),
                    mask_filename(source_name),
                )
                return LocalImportItemResult(
                    status="failed",
                    invoice_id=None,
                    created=False,
                    restored=False,
                    reviewable=False,
                    failure_reason=(
                        "发票号相同但金额/销售方/日期不一致，冲突记录未能入库"
                        "（唯一键已被占用），请人工核对已有记录后重新导入。"
                    ),
                )
            return LocalImportItemResult(
                status="conflict",
                invoice_id=row_id,
                created=True,
                restored=False,
                reviewable=False,
            )

    category, extra_type, extra_required = _classify(
        f"{source_name} {info.invoice_type or ''}", "local import",
        info.seller_name, categories,
        item_name=info.item_name, invoice_type=info.invoice_type,
        raw_text=info.raw_text, parse_note=info.parse_note,
        db=db,
    )
    if preserve_source_path:
        attachment_path = _runtime_relative(file_path)
    else:
        code = info.invoice_code or info.invoice_number
        managed_dir = att_dir / _safe_date_dirname(
            info.invoice_date or "unknown_date"
        )
        preexisting_managed = _existing_files_under(managed_dir)
        attachment_path = _rename_by_invoice_code(
            str(file_path),
            code,
            info.invoice_date or "unknown_date",
            att_dir,
            category=category,
            total_amount=info.total_amount,
            invoice_number=info.invoice_number,
            original_name=source_name,
            expense_date=info.expense_date,
            fallback_date=datetime.now().strftime("%Y-%m-%d"),
        )
    rec = {
        "invoice_number": info.invoice_number,
        "invoice_code": info.invoice_code,
        "invoice_date": info.invoice_date,
        "expense_date": info.expense_date,
        "date_source": info.date_source,
        "amount": info.amount,
        "total_amount": info.total_amount,
        "seller_name": info.seller_name,
        "buyer_name": info.buyer_name,
        "buyer_tax_id": getattr(info, "buyer_tax_id", None),
        "tax_amount": getattr(info, "tax_amount", None),
        "tax_rate": getattr(info, "tax_rate", None),
        "invoice_type": info.invoice_type or "本地导入发票",
        "category": category,
        "has_extra": False,
        "extra_type": extra_type,
        "missing_extra": extra_required,
        "evidence_required": extra_required,
        "mail_uid": None,
        "mail_subject": f"本地导入: {source_name}",
        "mail_date": info.invoice_date,
        "mail_sender": "local import",
        "parse_success": True,
        "parse_note": info.parse_note or "本地导入",
        "attachment_path": attachment_path,
        "extra_paths": [],
        "file_hash": file_hash,
        "item_name": info.item_name,
    }
    row_id = db.insert_invoice(rec)
    if row_id is None:
        # insert_invoice swallows the UNIQUE rejection and returns None: the
        # invoice record was not stored. Report the item as failed instead of
        # claiming added/created=True, and never leave the already-moved
        # attachment behind as a silent orphan.
        if not preserve_source_path:
            _undo_managed_attachment_move(
                attachment_path, file_path, preexisting_managed, source_name,
            )
        _log.warning(
            "  本地导入发票记录未能入库(唯一键已占用): %s (%s)",
            mask_invoice_number(info.invoice_number),
            mask_filename(source_name),
        )
        return LocalImportItemResult(
            status="failed",
            invoice_id=None,
            created=False,
            restored=False,
            reviewable=False,
            failure_reason=(
                "发票号、金额与销售方与已有记录相同，唯一键已被占用，未能入库；"
                "请核对已有记录后重新导入。"
            ),
        )
    return LocalImportItemResult(
        status="added",
        invoice_id=row_id,
        created=True,
        restored=False,
        reviewable=True,
    )


_LOCAL_ZIP_MEMBER_EXTS = {".pdf", ".ofd", ".xml", ".png", ".jpg", ".jpeg", ".heic"}
_LOCAL_ZIP_MAX_FILES = 20
_LOCAL_ZIP_MAX_BYTES = 50 * 1024 * 1024


def _inspect_local_zip(src: Path) -> tuple[int, int]:
    """Return supported-member count and total uncompressed bytes.

    The local-import path is fail-closed at the same safety limits used by the
    attachment handler.  Preflighting the full archive prevents the old
    partial-success behaviour where member 21 was silently left behind.
    """
    with zipfile.ZipFile(src) as zf:
        members = [
            member
            for member in zf.infolist()
            if not member.is_dir()
            and Path(member.filename).suffix.lower() in _LOCAL_ZIP_MEMBER_EXTS
        ]
        return len(members), sum(int(member.file_size or 0) for member in members)


def _extract_local_zip(src: Path, att_dir: Path) -> list[Path]:
    msg = email.message.Message()
    msg["Content-Type"] = f'application/zip; name="{src.name}"'
    msg["Content-Disposition"] = f'attachment; filename="{src.name}"'
    msg.set_payload(src.read_bytes())
    handler = AttachmentHandler(att_dir)
    attachments = handler.extract(msg, mail_uid=0, date_str="local_import")
    return [
        Path(a.file_path)
        for a in attachments
        if Path(a.file_path).suffix.lower() in _LOCAL_ZIP_MEMBER_EXTS
    ]


def _local_import_failure_reason(exc: Exception, *, reading_archive: bool = False) -> str:
    """Fixed, actionable copy; exception messages may contain private paths."""
    if isinstance(exc, FileNotFoundError):
        return "文件不存在或已移动。请确认原文件后重新导入。"
    if isinstance(exc, PermissionError):
        return "无法访问文件。请检查权限或关闭占用文件的程序后重试。"
    if isinstance(exc, zipfile.BadZipFile):
        return "压缩包损坏或不是有效 ZIP。请重新获取原始压缩包。"
    if isinstance(exc, sqlite3.Error):
        return "本地数据库操作失败。请确认数据目录可用后重试。"
    if isinstance(exc, OSError):
        return "文件读取或保存失败。请检查原件、数据目录权限和可用空间。"
    if reading_archive:
        return "压缩包无法正常展开。请确认压缩包可正常解压且未加密后重新导入。"
    return "文件处理失败。请确认原件可正常打开，再重新导入。"


def _import_local_directory(
    import_dir: str | Path,
    db: InvoiceDB,
    parser: InvoiceParser,
    categories: dict,
    att_dir: Path,
    file_paths=None,
    scan_control: ScanControl | None = None,
    allow_external_file_paths: bool = False,
    include_desktop_failure_details: bool = False,
) -> dict:
    root = Path(import_dir)
    if not root.exists() or not root.is_dir():
        raise SystemExit(f"本地导入目录不存在或不是文件夹: {root}")

    root = root.resolve()
    runtime_root = RUNTIME_DIR.resolve()
    staging_dir = att_dir / "local_import"
    supported_exts = {".pdf", ".ofd", ".xml", ".zip", ".png", ".jpg", ".jpeg", ".heic"}
    if file_paths is None:
        files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in supported_exts)
    else:
        files = []
        for item in file_paths:
            candidate = Path(item).resolve()
            if not allow_external_file_paths and not candidate.is_relative_to(root):
                raise ValueError(f"导入文件不在指定目录内: {candidate}")
            if candidate.is_file() and candidate.suffix.lower() in supported_exts:
                files.append(candidate)
        files.sort()

    stats = {
        "added": 0,
        "duplicates": 0,
        "conflicts": 0,
        "pending_manual": 0,
        "failed": 0,
        "restored": 0,
        "new_invoice_ids": [],
        "review_invoice_ids": [],
        "restored_invoice_ids": [],
        "duplicate_outcomes": [],
        "archive_members_discovered": 0,
        "archive_members_processed": 0,
        "archive_members_unprocessed": 0,
        "skipped": 0,
        "skipped_details": [],
    }
    # Opt-in only: desktop paths are session data, not CLI/mobile results.
    if include_desktop_failure_details:
        stats["failure_details"] = []

    # Local import intentionally cancels only between top-level source files.
    # The current source must finish its parser/file/DB operation so its
    # existing business result remains committed and internally consistent.
    if scan_control is not None and scan_control.cancelled:
        stats["cancelled"] = True
        return stats

    def record_failure(src: Path, reason: str, error_kind: str = "") -> None:
        stats["failed"] += 1
        if include_desktop_failure_details:
            # Folder imports have a user-selected root. Explicit external
            # drops do not, so keep the absolute local paths for those files.
            if file_paths is not None and allow_external_file_paths:
                source = str(src)
            else:
                source = src.relative_to(root).as_posix()
            stats["failure_details"].append({"source": source, "reason": reason})
        _log.warning("本地导入失败 %s: %s%s", mask_path(src), reason,
                     f" ({error_kind})" if error_kind else "")

    deferred_evidence: list[tuple[DeferredLocalEvidence, Path]] = []

    def record_item_result(res: LocalImportItemResult | DeferredLocalEvidence, src: Path) -> None:
        if isinstance(res, DeferredLocalEvidence):
            deferred_evidence.append((res, src))
            return
        if res.status == "failed":
            record_failure(src, res.failure_reason or "文件处理失败。请确认原件可正常打开，再重新导入。")
        elif res.status in stats:
            stats[res.status] += 1
        else:
            key = res.status + "s" if res.status in ("duplicate", "conflict") else res.status
            stats[key] += 1
        if res.invoice_id is not None:
            rid = int(res.invoice_id)
            if res.created and rid not in stats["new_invoice_ids"]:
                stats["new_invoice_ids"].append(rid)
            if res.restored and rid not in stats["restored_invoice_ids"]:
                stats["restored_invoice_ids"].append(rid)
            if res.reviewable and rid not in stats["review_invoice_ids"]:
                stats["review_invoice_ids"].append(rid)
        duplicate_outcome = res.duplicate_outcome()
        if duplicate_outcome is not None:
            stats["duplicate_outcomes"].append(duplicate_outcome)

    if not files:
        _log.warning("本地导入目录没有发现 PDF/OFD/ZIP/图片: %s", mask_path(root))
        return stats

    _log.info("开始本地导入: %s (%d 个文件)", mask_path(root), len(files))
    for src in files:
        if scan_control is not None and scan_control.cancelled:
            stats["cancelled"] = True
            break
        ext = src.suffix.lower()
        reading_archive = ext == ".zip"
        try:
            preserve_source_path = _path_is_within(src, runtime_root)
            if preserve_source_path and ("inbox/mobile_upload" in src.as_posix() or "inbox\\mobile_upload" in str(src)):
                preserve_source_path = False

            if ext == ".zip":
                discovered, total_uncompressed = _inspect_local_zip(src)
                stats["archive_members_discovered"] += discovered
                if discovered > _LOCAL_ZIP_MAX_FILES:
                    stats["archive_members_unprocessed"] += discovered
                    stats["skipped"] += discovered
                    reason = f"压缩包含 {discovered} 个可处理文件，超过安全上限 {_LOCAL_ZIP_MAX_FILES}，已整包拒绝"
                    stats["skipped_details"].append({
                        "source": src.name,
                        "reason": reason,
                        "count": discovered,
                    })
                    record_failure(src, reason + "。请拆分压缩包或单独导入其中的文件。")
                    continue
                if total_uncompressed > _LOCAL_ZIP_MAX_BYTES:
                    stats["archive_members_unprocessed"] += discovered
                    stats["skipped"] += discovered
                    reason = "压缩包解压后体积超过 50 MB，已整包拒绝"
                    stats["skipped_details"].append({
                        "source": src.name,
                        "reason": reason,
                        "count": discovered,
                    })
                    record_failure(src, reason + "。请拆分压缩包或单独导入其中的文件。")
                    continue

                extracted = _extract_local_zip(src, att_dir)
                reading_archive = False
                stats["archive_members_processed"] += len(extracted)
                unprocessed = max(0, discovered - len(extracted))
                if unprocessed:
                    stats["archive_members_unprocessed"] += unprocessed
                    stats["skipped"] += unprocessed
                    stats["skipped_details"].append({
                        "source": src.name,
                        "reason": "压缩包中部分文件格式或内容校验未通过",
                        "count": unprocessed,
                    })
                if not extracted:
                    copied = _copy_local_file_to_staging(src, staging_dir)
                    res = _insert_local_exception(
                        db, copied, src.name, "ZIP中未发现可处理 PDF/OFD/图片文件", categories
                    )
                    record_item_result(res, src)
                    continue

                for extracted_file in extracted:
                    inner_ext = extracted_file.suffix.lower()
                    if inner_ext in {".pdf", ".xml"}:
                        res = _import_local_pdf(
                            src.name, extracted_file, db, parser, categories, att_dir,
                            defer_evidence=True,
                        )
                        record_item_result(res, src)
                    elif inner_ext in {".png", ".jpg", ".jpeg", ".heic"}:
                        evidence_result = _import_local_evidence(
                            db=db,
                            parsed=None,
                            file_path=extracted_file,
                            source_name=extracted_file.name,
                            categories=categories,
                            preserve_source_path=True,
                            defer=True,
                        )
                        if evidence_result is None:
                            res = _insert_local_exception(
                                db,
                                extracted_file,
                                extracted_file.name,
                                "ZIP内图片待识别，请人工处理",
                                categories,
                            )
                        else:
                            res = evidence_result
                        record_item_result(res, src)
                    else:
                        res = _insert_local_exception(
                            db,
                            extracted_file,
                            extracted_file.name,
                            "本地导入暂不支持OFD解析，请人工处理",
                            categories,
                        )
                        record_item_result(res, src)
                continue

            working_file = src if preserve_source_path else _copy_local_file_to_staging(src, staging_dir)
            if ext in {".pdf", ".xml"}:
                res = _import_local_pdf(
                    src.name,
                    working_file,
                    db,
                    parser,
                    categories,
                    att_dir,
                    preserve_source_path=preserve_source_path,
                    defer_evidence=True,
                )
                record_item_result(res, src)
            elif ext in {".png", ".jpg", ".jpeg", ".heic"}:
                evidence_result = _import_local_evidence(
                    db=db,
                    parsed=None,
                    file_path=working_file,
                    source_name=src.name,
                    categories=categories,
                    preserve_source_path=preserve_source_path,
                    defer=True,
                )
                if evidence_result is None:
                    res = _insert_local_exception(
                        db,
                        working_file,
                        src.name,
                        "本地导入图片待识别，请人工处理",
                        categories,
                    )
                else:
                    res = evidence_result
                record_item_result(res, src)
            else:
                evidence_result = _import_local_evidence(
                    db=db,
                    parsed=None,
                    file_path=working_file,
                    source_name=src.name,
                    categories=categories,
                    preserve_source_path=preserve_source_path,
                    defer=True,
                )
                if evidence_result is None:
                    res = _insert_local_exception(
                        db, working_file, src.name,
                        "本地导入暂不支持OFD解析，请人工处理",
                        categories,
                    )
                else:
                    res = evidence_result
                record_item_result(res, src)
        except ScanCancelled:
            # A cancellation surfacing from a source operation must not look
            # like a failed file: keep completed results and stop cleanly.
            _log.info("本地导入已取消: %s", mask_path(src))
            stats["cancelled"] = True
            break
        except Exception as exc:
            record_failure(src, _local_import_failure_reason(exc, reading_archive=reading_archive), type(exc).__name__)

    # Observe a request made while the final source was executing as well.
    # There is no next source to skip, but the caller still needs a neutral
    # partial-result outcome and must not start the export stage.
    if scan_control is not None and scan_control.cancelled:
        stats["cancelled"] = True

    # Match after the other files in this batch have been processed. Filename
    # ordering must not decide which of several same-number invoices gets a
    # proof. Preserve already encountered evidence when a batch is cancelled.
    for candidate, src in deferred_evidence:
        if scan_control is not None and scan_control.cancelled:
            stats["cancelled"] = True
        try:
            result = _import_local_evidence(
                db, candidate.parsed, candidate.file_path, candidate.source_name,
                categories, preserve_source_path=candidate.preserve_source_path,
                cancelled=bool(stats.get("cancelled")),
            )
            assert isinstance(result, LocalImportItemResult)
            record_item_result(result, src)
        except Exception as exc:
            record_failure(src, _local_import_failure_reason(exc), type(exc).__name__)

    if scan_control is not None and scan_control.cancelled:
        stats["cancelled"] = True

    stats["new_invoice_ids"] = list(stats["new_invoice_ids"])
    stats["restored_invoice_ids"] = list(stats["restored_invoice_ids"])
    stats["review_invoice_ids"] = list(stats["review_invoice_ids"])

    total_recorded = stats["added"] + stats["conflicts"] + stats["pending_manual"]
    _log.info(
        "本地导入完成: 入库/待处理 %d 条 (新增: %d, 重复: %d, 冲突: %d, 失败: %d, "
        "压缩包成员: 发现 %d / 已处理 %d / 未处理 %d)",
        total_recorded,
        stats["added"],
        stats["duplicates"],
        stats["conflicts"],
        stats["failed"],
        stats["archive_members_discovered"],
        stats["archive_members_processed"],
        stats["archive_members_unprocessed"],
    )
    return stats


def _looks_like_receipt_evidence(
    subject: str, sender: str, filename: str = "", html: str = "",
) -> bool:
    """Return True for overseas/non-invoice reimbursement evidence."""
    text = " ".join([subject or "", sender or "", filename or "", html or ""]).lower()
    return any(kw.lower() in text for kw in RECEIPT_KEYWORDS)


def _rename_receipt_file(
    file_path: str,
    mail_uid: int,
    invoice_date: str,
    att_dir: Path,
    category: str = "",
    filename_hint: str = "",
) -> str:
    """Rename a non-invoice receipt under the normal attachment tree."""
    if not file_path:
        return ""
    src = Path(file_path)
    if not src.exists():
        return file_path

    ext = src.suffix.lower() or ".pdf"
    date_dir = att_dir / _safe_date_dirname(invoice_date)
    date_dir.mkdir(parents=True, exist_ok=True)

    orig_name_to_use = filename_hint or src.name
    new_name = build_managed_attachment_name(
        original_name=orig_name_to_use,
        invoice_date=invoice_date,
        fallback_date=invoice_date,
    )
    if not new_name.lower().endswith(ext):
        new_name = os.path.splitext(new_name)[0] + ext

    dest = date_dir / new_name
    if dest.exists() and dest != src:
        stem = dest.stem
        for n in range(1, 100):
            candidate = date_dir / f"{stem}_{n}{ext}"
            if not candidate.exists():
                dest = candidate
                break

    if src != dest:
        shutil.move(str(src), str(dest))
        _log.info("  保存海外凭证/收据: %s -> %s", mask_filename(src.name), mask_filename(dest.name))

    try:
        return os.path.relpath(str(dest), RUNTIME_DIR)
    except ValueError:
        return str(dest)


def _insert_receipt_record(
    msg: MailMessage,
    db: InvoiceDB,
    att_handler: AttachmentHandler,
    categories: dict,
    file_path: str,
    filename_hint: str = "",
    parse_note: str = "海外凭证/收据",
    download_url: str = "",
    mailbox_key: str = "legacy",
) -> int | None:
    """Insert a non-invoice reimbursement receipt and preserve its file."""
    src = Path(file_path)
    file_hash = _sha256_file(src) if src.exists() else ""
    if file_hash:
        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
        if existing:
            existing = _restore_existing_invoice_if_deleted(db, existing, "海外凭证/收据")
            if int(existing.get("is_deleted") or 0) == 0:
                _log.info("  海外凭证/收据已存在: %s", mask_filename(filename_hint or src.name))
                return None

        existing = db.find_receipt_by_source(
            mailbox_key=mailbox_key,
            mail_uid=msg.uid,
            filename_hint=filename_hint,
            include_deleted=True,
        )
        if existing:
            existing = _restore_existing_invoice_if_deleted(db, existing, "海外凭证/收据")
            if int(existing.get("is_deleted") or 0) == 0:
                _log.info(
                    "  海外凭证/收据已存在: mailbox_key=%s uid=%s hint=%s",
                    mailbox_key,
                    mask_uid(msg.uid),
                    mask_filename(filename_hint or src.name),
                )
                return None

    cat, extra_type, _ = _classify(msg.subject, msg.sender, msg.sender, categories)
    att_path = _rename_receipt_file(
        file_path=file_path,
        mail_uid=msg.uid,
        invoice_date=msg.date,
        att_dir=att_handler._base,
        category=cat,
        filename_hint=filename_hint,
    )
    rec = {
        "invoice_number": "",
        "invoice_code": "",
        "invoice_date": msg.date,
        "expense_date": msg.date,
        "date_source": "invoice_date",
        "amount": "",
        "total_amount": "",
        "seller_name": msg.sender,
        "buyer_name": "",
        "invoice_type": "海外凭证/收据",
        "category": cat,
        "has_extra": bool(extra_type),
        "extra_type": extra_type,
        "missing_extra": False,
        "mail_uid": msg.uid,
        "mail_subject": msg.subject,
        "mail_date": msg.date,
        "mail_sender": msg.sender,
        "parse_success": True,
        "parse_note": parse_note,
        "attachment_path": att_path,
        "extra_paths": [],
        "download_url": download_url,
        "mailbox_key": mailbox_key,
        "file_hash": file_hash,
    }
    return db.insert_invoice(rec)


def _insert_pending_image_record(
    msg: MailMessage,
    db: InvoiceDB,
    file_path: str,
    original_name: str,
    categories: dict,
    mailbox_key: str = "legacy",
) -> int | None:
    """Insert a pending-manual image attachment record without silently dropping it."""
    src = Path(file_path)
    file_hash = _sha256_file(src) if src.exists() else ""
    if file_hash:
        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
        if existing:
            existing = _restore_existing_invoice_if_deleted(db, existing, "图片待识别")
            if int(existing.get("is_deleted") or 0) == 0:
                _log.info("  图片待识别已存在: %s", mask_filename(original_name or src.name))
                return None

    cat, extra_type, extra_required = _classify(msg.subject, msg.sender, original_name, categories)
    rec = {
         "invoice_number": "",
         "invoice_code": "",
         "invoice_date": msg.date,
         "expense_date": msg.date,
         "date_source": "invoice_date",
         "amount": "",
         "total_amount": "",
         "seller_name": msg.sender,
         "buyer_name": "",
         "invoice_type": "图片待识别",
         "category": cat,
         "has_extra": bool(extra_type),
         "extra_type": extra_type,
         "missing_extra": extra_required,
         "evidence_required": extra_required,
         "mail_uid": msg.uid,
         "mail_subject": msg.subject,
         "mail_date": msg.date,
         "mail_sender": msg.sender,
         "parse_success": False,
         "parse_note": "图片待识别，请人工处理",
         "attachment_path": _runtime_relative(src),
         "extra_paths": [],
         "download_url": "",
         "mailbox_key": mailbox_key,
         "file_hash": file_hash,
    }
    return db.insert_invoice(rec)


def _insert_unsupported_ofd_record(
    *,
    msg: MailMessage,
    db: InvoiceDB,
    file_path: str,
    filename_hint: str,
    mailbox_key: str,
) -> int:
    src = Path(file_path)
    file_hash = _sha256_file(src) if src.exists() else ""
    if file_hash:
        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
        if existing:
            if int(existing.get("is_deleted") or 0) == 1:
                db.restore_deleted_invoices_by_file_hashes({file_hash})
                return int(existing.get("id") or 0)
            return 0

    rec = {
        "invoice_number": "",
        "invoice_code": "",
        "invoice_date": msg.date or "",
        "expense_date": msg.date or "",
        "date_source": "mail_date",
        "amount": "",
        "total_amount": "",
        "seller_name": "",
        "buyer_name": "",
        "invoice_type": "OFD待手动处理",
        "category": "其他",
        "has_extra": False,
        "extra_type": "",
        "missing_extra": False,
        "mail_uid": msg.uid,
        "mail_subject": msg.subject,
        "mail_date": msg.date,
        "mail_sender": msg.sender,
        "parse_success": False,
        "parse_note": "unsupported_ofd: 当前版本暂不解析 OFD，请手动转换或补充 PDF 原件",
        "attachment_path": _runtime_relative(src),
        "extra_paths": [],
        "download_url": "",
        "mailbox_key": mailbox_key,
        "file_hash": file_hash,
    }
    row_id = db.insert_invoice(rec)
    if row_id:
        _log.info("  OFD 暂不解析，已作为待人工处理记录入库: %s", mask_filename(filename_hint))
    return row_id


def _insert_pending_archive_record(
    *,
    msg: MailMessage,
    db: InvoiceDB,
    file_path: str,
    filename_hint: str,
    warning: str,
    mailbox_key: str,
) -> tuple[dict | None, bool]:
    """Keep an unprocessed email archive visible in review instead of dropping it."""
    src = Path(file_path)
    file_hash = _sha256_file(src) if src.exists() else ""
    if file_hash:
        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
        if existing:
            existing = _restore_existing_invoice_if_deleted(db, existing, "ZIP待人工检查")
            needs_path_repair = _resolve_runtime_path(existing.get("attachment_path") or "") is None
            if needs_path_repair:
                db.update_invoice_file_paths(
                    existing["id"],
                    attachment_path=_runtime_relative(src),
                    file_hash=file_hash,
                )
                existing["attachment_path"] = _runtime_relative(src)
                existing["_archive_path_repaired"] = True
            changed = bool(existing.get("_was_restored") or needs_path_repair)
            return existing, changed

    rec = {
        "invoice_number": "",
        "invoice_code": "",
        "invoice_date": msg.date or "",
        "expense_date": msg.date or "",
        "date_source": "mail_date",
        "amount": "",
        "total_amount": "",
        "seller_name": msg.sender or "",
        "buyer_name": "",
        "invoice_type": "ZIP待人工检查",
        "category": "其他",
        "has_extra": False,
        "extra_type": "",
        "missing_extra": False,
        "mail_uid": msg.uid,
        "mail_subject": msg.subject,
        "mail_date": msg.date,
        "mail_sender": msg.sender,
        "parse_success": False,
        "parse_note": warning,
        "attachment_path": _runtime_relative(src),
        "extra_paths": [],
        "download_url": "",
        "mailbox_key": mailbox_key,
        "file_hash": file_hash,
    }
    row_id = db.insert_invoice(rec)
    if not row_id:
        return None, False
    rec["id"] = row_id
    rec["_archive_created"] = True
    _log.info("  邮件 ZIP 已保留到人工审核队列: %s", mask_filename(filename_hint))
    return rec, True


def _insert_parse_failed_pdf_record(
    msg: MailMessage,
    db: InvoiceDB,
    file_path: str,
    filename_hint: str,
    parse_note: str,
    categories: dict,
    mailbox_key: str = "legacy",
) -> int | None:
    """Keep an unparsed PDF in the review queue instead of deleting it.

    Scanned invoices, damaged font maps and parser timeouts all end up with
    ``parse_success=False``.  Such attachments used to be logged and then
    removed together with the other temporary attachments, so the user never
    saw the invoice at all.  This record keeps the original file and surfaces
    it as an incomplete entry that needs manual confirmation.
    """
    src = Path(file_path)
    file_hash = _sha256_file(src) if src.exists() else ""
    if file_hash:
        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
        if existing:
            existing = _restore_existing_invoice_if_deleted(db, existing, "PDF解析失败待人工处理")
            if int(existing.get("is_deleted") or 0) == 0:
                _log.info("  PDF 解析失败记录已存在: %s", mask_filename(filename_hint or src.name))
                return None

    cat, extra_type, extra_required = _classify(
        msg.subject, msg.sender, msg.sender, categories, parse_note=parse_note,
    )
    note = (parse_note or "").strip() or "PDF 解析失败，请人工确认票面信息"
    rec = {
        "invoice_number": "",
        "invoice_code": "",
        "invoice_date": msg.date or "",
        "expense_date": msg.date or "",
        "date_source": "mail_date",
        "amount": "",
        "total_amount": "",
        "seller_name": msg.sender or "",
        "buyer_name": "",
        "invoice_type": "PDF待人工处理",
        "category": cat,
        "has_extra": bool(extra_type),
        "extra_type": extra_type,
        "missing_extra": extra_required,
        "evidence_required": extra_required,
        "mail_uid": msg.uid,
        "mail_subject": msg.subject,
        "mail_date": msg.date,
        "mail_sender": msg.sender,
        "parse_success": False,
        "parse_note": f"parse_failed: {note}",
        "attachment_path": _runtime_relative(src),
        "extra_paths": [],
        "download_url": "",
        "mailbox_key": mailbox_key,
        "file_hash": file_hash,
    }
    row_id = db.insert_invoice(rec)
    if row_id:
        _log.info(
            "  PDF 解析失败，已保留原件并加入人工审核队列: %s",
            mask_filename(filename_hint or src.name),
        )
    else:
        _log.warning(
            "  PDF 解析失败且未能建立待处理记录，请人工检查: %s",
            mask_filename(filename_hint or src.name),
        )
    return row_id


def _process_email(
    msg: MailMessage,
    att_handler: AttachmentHandler,
    parser: InvoiceParser,
    link_dl: LinkDownloader,
    db: InvoiceDB,
    categories: dict,
    mailbox_key: str = "legacy",
    config: dict | None = None,
    source_mode: str = "normal",
) -> int:
    """Process a single email.  Return the number of invoices recorded."""
    _log.info("── 处理 %s: %s", mask_uid(msg.uid), redact_text(msg.subject[:60], "subject"))

    # 1. Extract attachments
    attachments = att_handler.extract(msg.raw_msg, msg.uid, date_str=msg.date)
    invoice_pdfs = [a for a in attachments if a.is_invoice and a.file_path.lower().endswith((".pdf", ".xml"))]
    invoice_ofds = [a for a in attachments if a.is_invoice and a.file_path.lower().endswith(".ofd")]
    extra_files = [a for a in attachments if a.is_extra]
    parsed_invoice_pdfs = [
        (att, parser.parse_pdf(att.file_path))
        for att in invoice_pdfs
    ]
    kept_paths = set()
    attached_extra_source_paths: set[str] = set()
    link_pdf_skipped_as_duplicate = False
    link_download_failed = False
    manual_required_recorded = False
    metadata_refreshed_recorded = False
    file_restored_recorded = False
    recorded = 0
    new_invoice_ids: list[int] = []
    review_invoice_ids: list[int] = []
    restored_invoice_ids: list[int] = []

    def _track_inserted(row_id: int | None, rev_status: str = review_status.TO_REVIEW) -> None:
        if row_id is not None and int(row_id) > 0:
            rid = int(row_id)
            if rid not in new_invoice_ids:
                new_invoice_ids.append(rid)
            if rev_status == review_status.TO_REVIEW and rid not in review_invoice_ids:
                review_invoice_ids.append(rid)

    def _track_restored(existing_record: dict) -> None:
        if existing_record and existing_record.get("_was_restored") and existing_record.get("id"):
            rid = int(existing_record["id"])
            if rid not in restored_invoice_ids:
                restored_invoice_ids.append(rid)
            if (existing_record.get("review_status") or review_status.TO_REVIEW) == review_status.TO_REVIEW:
                if rid not in review_invoice_ids:
                    review_invoice_ids.append(rid)

    def set_process_outcome(status: str) -> None:
        try:
            link_dl.last_process_outcome = status
        except (AttributeError, TypeError):
            pass

    def _cleanup_unused_attachments() -> None:
        """Remove temp attachments that no recorded invoice kept."""
        for attachment in attachments:
            try:
                path = Path(attachment.file_path).resolve()
                if path.exists() and str(path) not in kept_paths:
                    path.unlink()
                    _log.debug("  🗑️ 清理未使用的临时附件: %s", mask_filename(path.name))
            except Exception:
                pass

    def _rename_attachment(file_path, *args, **kwargs) -> str:
        """Settle one attachment without letting a locked file abort the email.

        Windows can hold a fresh download or extracted attachment open (AV
        scanner, indexer, preview handler).  On a rename/move failure the
        original file is recorded at its existing path instead of breaking
        the whole email or creating a successful record with no original.
        """
        try:
            return _rename_by_invoice_code(file_path, *args, **kwargs)
        except OSError as exc:
            source = Path(file_path).resolve()
            if not source.is_file():
                # No usable source remains: let the caller keep the email
                # pending instead of acknowledging a missing original.
                raise
            kept_paths.add(str(source))
            _log.warning(
                "  附件无法改名，已保留并记录原文件路径: %s", type(exc).__name__
            )
            try:
                return source.relative_to(att_handler._base.parent.resolve()).as_posix()
            except ValueError:
                return str(source)

    for att in attachments:
        if not att.extraction_warning:
            continue
        archive_record, changed = _insert_pending_archive_record(
            msg=msg,
            db=db,
            file_path=att.file_path,
            filename_hint=att.original_name,
            warning=att.extraction_warning,
            mailbox_key=mailbox_key,
        )
        if not archive_record:
            continue
        archive_id = int(archive_record.get("id") or 0)
        if changed:
            recorded += 1
            manual_required_recorded = True
            if archive_record.get("_archive_created"):
                _track_inserted(archive_id)
            else:
                if archive_record.get("_was_restored"):
                    _track_restored(archive_record)
                if (
                    archive_id
                    and (archive_record.get("review_status") or review_status.TO_REVIEW)
                    == review_status.TO_REVIEW
                    and archive_id not in review_invoice_ids
                ):
                    review_invoice_ids.append(archive_id)
        stored_archive = _resolve_runtime_path(archive_record.get("attachment_path") or "")
        if stored_archive and stored_archive.resolve() == Path(att.file_path).resolve():
            kept_paths.add(str(stored_archive.resolve()))

    for att in invoice_ofds:
        row_id = _insert_unsupported_ofd_record(
            msg=msg,
            db=db,
            file_path=att.file_path,
            filename_hint=att.original_name,
            mailbox_key=mailbox_key,
        )
        if row_id:
            recorded += 1
            _track_inserted(row_id)
            manual_required_recorded = True
            try:
                kept_paths.add(str(Path(att.file_path).resolve()))
            except Exception:
                pass

    # 2. Try downloading links via browser in addition to attachments
    combined_text = (msg.subject + " " + msg.sender).lower()
    has_invoice_hint = any(kw in combined_text
                           for kw in ["发票", "invoice", "fapiao", "电子发票", "行程单"])
    downloaded = []
    if has_invoice_hint:
        # ── Skip browser link download when attachment invoices already parse successfully ──
        skip_for_attachment = False
        if getattr(link_dl, "_skip_when_attachment_invoice_present", True):
            success_attachment_pdfs = [
                att for att, info in parsed_invoice_pdfs
                if info.parse_success and att.file_path.lower().endswith(".pdf")
            ]
            if success_attachment_pdfs:
                skip_for_attachment = True
                _log.info("附件中已存在可解析 PDF 票面，跳过浏览器链接下载")

        if not skip_for_attachment:
            downloaded = link_dl.download_from_email(msg.raw_msg, msg.uid, msg.date)

    downloaded_ofds = [
        dl for dl in downloaded
        if dl.is_invoice and str(dl.file_path).lower().endswith(".ofd")
    ]
    for dl in downloaded_ofds:
        row_id = _insert_unsupported_ofd_record(
            msg=msg,
            db=db,
            file_path=dl.file_path,
            filename_hint=dl.filename,
            mailbox_key=mailbox_key,
        )
        if row_id:
            recorded += 1
            _track_inserted(row_id)
            manual_required_recorded = True
            try:
                kept_paths.add(str(Path(dl.file_path).resolve()))
            except Exception:
                pass
        else:
            link_pdf_skipped_as_duplicate = True
            try:
                if os.path.exists(dl.file_path):
                    os.remove(dl.file_path)
            except Exception:
                pass

    downloaded_invoice_items = [
        (dl, parser.parse_pdf(dl.file_path))
        for dl in downloaded
        if dl.is_invoice and str(dl.file_path).lower().endswith(".pdf")
    ]
    parsed_invoice_infos = [
        info for _, info in (downloaded_invoice_items + parsed_invoice_pdfs)
        if info.parse_success
    ]

    # 动态注入附件 index 以及绑定 info 的 original_file，用于多发票/单发票评分关联算法
    for idx, att in enumerate(attachments):
        att.attachment_index = idx
    for idx, dl in enumerate(downloaded):
        dl.attachment_index = len(attachments) + idx

    for f, info in (downloaded_invoice_items + parsed_invoice_pdfs):
        if info.parse_success:
            info.original_file = f
    matched_extra_files, unmatched_extra_files = _match_email_extras_to_invoices(
        extra_files,
        parsed_invoice_infos,
        config=config,
    )

    def extras_for_invoice(info) -> list:
        return matched_extra_files.get(id(info), [])

    if has_invoice_hint:
        if not downloaded and not invoice_pdfs:
            link_download_failed = True
        if downloaded:
            for dl, info in downloaded_invoice_items:
                if not info.parse_success:
                    if _looks_like_receipt_evidence(
                        msg.subject, msg.sender, dl.filename,
                        extract_html_from_message(msg.raw_msg),
                    ):
                        row_id = _insert_receipt_record(
                            msg=msg,
                            db=db,
                            att_handler=att_handler,
                            categories=categories,
                            file_path=dl.file_path,
                            filename_hint=dl.filename,
                            parse_note=info.parse_note or "海外凭证/收据",
                            download_url=dl.url,
                            mailbox_key=mailbox_key,
                        )
                        if row_id:
                            recorded += 1
                            _track_inserted(row_id)
                            _log.info("  已入库海外凭证/收据: %s", mask_filename(dl.filename))
                        continue
                    if dl.source_type == "invoice_page_pdf_fallback":
                        _log.info("  发票展示页面 PDF 副本未参与结构化解析，仅作为原件候选保留/或已跳过重复结构化入库")
                    else:
                        _log.warning("  下载的 PDF 解析失败 (不是有效的发票文件): %s", redact_text(info.parse_note, "parse_note"))
                    if os.path.exists(dl.file_path):
                        os.remove(dl.file_path)
                    continue
                existing = _find_existing_invoice_for_parse(
                    db, info.invoice_number, info.total_amount, info.seller_name,
                    invoice_code=info.invoice_code or "",
                    include_deleted=True,
                )
                if existing:
                    was_deleted = int(existing.get("is_deleted") or 0) == 1
                    existing = _restore_existing_invoice_if_deleted(db, existing, "链接下载")
                    _track_restored(existing)
                    existing_attachment_missing = _needs_original_replacement(existing.get("attachment_path") or "", dl.file_path)
                    repaired_attachment_path = ""
                    category, extra_type, extra_req = _classify(
                        msg.subject, msg.sender, info.seller_name, categories,
                        item_name=info.item_name, invoice_type=info.invoice_type,
                        raw_text=info.raw_text, parse_note=info.parse_note,
                        db=db,
                    )
                    if existing_attachment_missing:
                        code = info.invoice_code or info.invoice_number
                        repaired_attachment_path = _rename_attachment(
                            dl.file_path, code, info.invoice_date or msg.date,
                            att_handler._base,
                            category=category, total_amount=info.total_amount,
                            invoice_number=info.invoice_number,
                            original_name=dl.filename,
                            expense_date=info.expense_date,
                            fallback_date=msg.date)
                        if repaired_attachment_path:
                            kept_paths.add(str((att_handler._base.parent / repaired_attachment_path).resolve()))

                    repaired_extra_paths = _normalize_path_list(existing.get("extra_paths"))
                    invoice_extras = extras_for_invoice(info)
                    if invoice_extras:
                        code = info.invoice_code or info.invoice_number
                        repaired_extra_paths = _attach_email_extras_to_invoice(
                            db=db,
                            invoice_id=existing["id"],
                            extra_files=invoice_extras,
                            code=code,
                            inv_date=info.invoice_date or msg.date,
                            att_base=att_handler._base,
                            category=category,
                            total_amount=info.total_amount,
                            invoice_number=info.invoice_number,
                            kept_paths=kept_paths,
                            attached_source_paths=attached_extra_source_paths,
                            expense_date=info.expense_date,
                            fallback_date=msg.date,
                        )

                    if _refresh_invoice_from_parse(
                        db,
                        existing,
                        invoice_number=info.invoice_number,
                        invoice_code=info.invoice_code,
                        invoice_date=info.invoice_date,
                        expense_date=info.expense_date or "",
                        date_source=info.date_source or "",
                        amount=info.amount,
                        total_amount=info.total_amount,
                        seller_name=info.seller_name,
                        buyer_name=info.buyer_name,
                        buyer_tax_id=getattr(info, "buyer_tax_id", None),
                        tax_amount=getattr(info, "tax_amount", None),
                        tax_rate=getattr(info, "tax_rate", None),
                        invoice_type=info.invoice_type,
                        category=category,
                        has_extra=bool(repaired_extra_paths),
                        extra_type=extra_type,
                        missing_extra=extra_req and not bool(repaired_extra_paths),
                        evidence_required=extra_req,
                        parse_note=info.parse_note or "链接下载",
                        item_name=info.item_name,
                    ):
                        if repaired_attachment_path:
                            db.update_invoice_file_paths(
                                existing["id"],
                                attachment_path=repaired_attachment_path,
                            )
                            file_restored_recorded = True
                            _log.info(
                                "  已刷新重复发票元数据(链接下载)并修复附件路径: %s",
                                mask_invoice_number(info.invoice_number),
                            )
                        else:
                            metadata_refreshed_recorded = True
                            _log.info("  已刷新重复发票元数据(链接下载): %s", mask_invoice_number(info.invoice_number))
                        if not was_deleted:
                            _log_existing_invoice_duplicate(existing, "link_download_parsed_pdf")
                        recorded += 1
                    link_pdf_skipped_as_duplicate = True
                    if os.path.exists(dl.file_path):
                        os.remove(dl.file_path)
                    continue
                duplicate = _find_existing_invoice_for_parse(
                    db, info.invoice_number, info.total_amount, info.seller_name,
                    invoice_code=info.invoice_code or "",
                    include_deleted=False,
                )
                if duplicate:
                    _log.info("  跳过重复: %s", mask_invoice_number(info.invoice_number))
                    _log_existing_invoice_duplicate(duplicate, "link_download_duplicate")
                    code = info.invoice_code or info.invoice_number
                    cat_ld, extra_type_ld, extra_req_ld = _classify(
                        msg.subject, msg.sender, info.seller_name, categories,
                        item_name=info.item_name, invoice_type=info.invoice_type,
                        raw_text=info.raw_text, parse_note=info.parse_note,
                        db=db,
                    )
                    # ── Backfill attachment_path before removing the download ──
                    if os.path.exists(dl.file_path):
                        backfill_path = _rename_attachment(
                            dl.file_path, code, info.invoice_date or msg.date,
                            att_handler._base,
                            category=cat_ld, total_amount=info.total_amount,
                            invoice_number=info.invoice_number,
                            original_name=dl.filename,
                            expense_date=info.expense_date,
                            fallback_date=msg.date)
                        if backfill_path:
                            backfill_abs = str((att_handler._base.parent / backfill_path).resolve())
                            if backfill_abs not in kept_paths:
                                kept_paths.add(backfill_abs)
                            file_hash_val = _sha256_file(Path(backfill_abs)) if os.path.exists(backfill_abs) else ""
                            if db.update_invoice_attachment_path_if_missing(
                                duplicate["id"], backfill_path, file_hash=file_hash_val or None,
                            ):
                                file_restored_recorded = True
                                _log.info("重复发票已有记录缺少原件，已回填链接下载文件: existing_id=%d", duplicate["id"])
                            else:
                                _log.debug("重复发票已有原件，跳过链接文件回填")
                        # Clean up the downloaded file for the duplicate
                        if os.path.exists(dl.file_path):
                            os.remove(dl.file_path)
                    invoice_extras = extras_for_invoice(info)
                    if invoice_extras:
                        _attach_email_extras_to_invoice(
                            db=db,
                            invoice_id=duplicate["id"],
                            extra_files=invoice_extras,
                            code=code,
                            inv_date=info.invoice_date or msg.date,
                            att_base=att_handler._base,
                            category=cat_ld,
                            total_amount=info.total_amount,
                            invoice_number=info.invoice_number,
                            kept_paths=kept_paths,
                            attached_source_paths=attached_extra_source_paths,
                            expense_date=info.expense_date,
                            fallback_date=msg.date,
                        )
                    link_pdf_skipped_as_duplicate = True
                    recorded += 1
                    continue
                cat, extra_type, extra_req = _classify(
                    msg.subject, msg.sender, info.seller_name, categories,
                    item_name=info.item_name, invoice_type=info.invoice_type,
                    raw_text=info.raw_text, parse_note=info.parse_note,
                    db=db,
                )
                # Rename file: {invoice_code}.pdf under {invoice_date}/
                code = info.invoice_code or info.invoice_number
                att_path = _rename_attachment(
                    dl.file_path, code, info.invoice_date or msg.date,
                    att_handler._base,
                    category=cat, total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    original_name=dl.filename,
                    expense_date=info.expense_date,
                    fallback_date=msg.date)
                if att_path:
                    kept_paths.add(str((att_handler._base.parent / att_path).resolve()))
                rec = {
                    "invoice_number": info.invoice_number,
                    "invoice_code": info.invoice_code,
                    "invoice_date": info.invoice_date,
                    "expense_date": info.expense_date or "",
                    "date_source": info.date_source or "",
                    "amount": info.amount,
                    "total_amount": info.total_amount,
                    "seller_name": info.seller_name,
                    "buyer_name": info.buyer_name,
                    "buyer_tax_id": getattr(info, "buyer_tax_id", None),
                    "tax_amount": getattr(info, "tax_amount", None),
                    "tax_rate": getattr(info, "tax_rate", None),
                    "invoice_type": info.invoice_type,
                    "category": cat,
                    "has_extra": False,
                    "extra_type": extra_type,
                    "missing_extra": extra_req,
                    "evidence_required": extra_req,
                    "mail_uid": msg.uid,
                    "mail_subject": msg.subject,
                    "mail_date": msg.date,
                    "mail_sender": msg.sender,
                    "parse_success": info.parse_success,
                    "parse_note": info.parse_note or "链接下载",
                    "attachment_path": att_path,
                    "extra_paths": [],
                    "download_url": dl.url,
                    "item_name": info.item_name,
                }
                row_id = db.insert_invoice(rec)
                if row_id:
                    _track_inserted(row_id)
                    invoice_extras = extras_for_invoice(info)
                    if invoice_extras:
                        _attach_email_extras_to_invoice(
                            db=db,
                            invoice_id=row_id,
                            extra_files=invoice_extras,
                            code=code,
                            inv_date=info.invoice_date or msg.date,
                            att_base=att_handler._base,
                            category=cat,
                            total_amount=info.total_amount,
                            invoice_number=info.invoice_number,
                            kept_paths=kept_paths,
                            attached_source_paths=attached_extra_source_paths,
                            expense_date=info.expense_date,
                            fallback_date=msg.date,
                        )
                    recorded += 1
                    _log.info("  ✅ 已入库(链接下载): %s (%s)", mask_invoice_number(info.invoice_number), cat)

            # Clean up all downloaded files if none of them successfully imported
            for other_dl in downloaded:
                try:
                    p = Path(other_dl.file_path).resolve()
                    if p.exists() and str(p) not in kept_paths:
                        p.unlink()
                except Exception:
                    pass

    # 3. Parse each invoice PDF from attachments
    for att, info in parsed_invoice_pdfs:
        if not info.parse_success:
            evidence_res = _import_local_evidence(
                db=db,
                parsed=info,
                file_path=Path(att.file_path),
                source_name=att.original_name,
                categories=categories,
                preserve_source_path=True
            )
            if evidence_res:
                status, row_id = evidence_res
                recorded += 1
                if row_id is not None:
                    kept_paths.add(str(Path(att.file_path).resolve()))
                    _track_inserted(row_id)
                _log.info("  已处理解析失败PDF作为证明材料(邮箱路径): %s, 结果=%s, ID=%s",
                          mask_filename(att.original_name), status, row_id)
                continue

            if _looks_like_receipt_evidence(msg.subject, msg.sender, att.original_name):
                row_id = _insert_receipt_record(
                    msg=msg,
                    db=db,
                    att_handler=att_handler,
                    categories=categories,
                    file_path=att.file_path,
                    filename_hint=att.original_name,
                    parse_note=info.parse_note or "海外凭证/收据",
                    mailbox_key=mailbox_key,
                )
                if row_id:
                    recorded += 1
                    _track_inserted(row_id)
                    _log.info("  已入库海外凭证/收据: %s", mask_filename(att.original_name))
                continue

            # A PDF we cannot parse is still a real invoice for the user.  Keep
            # it in review as an incomplete record and never let the temporary
            # attachment cleanup delete the original.
            row_id = _insert_parse_failed_pdf_record(
                msg=msg,
                db=db,
                file_path=att.file_path,
                filename_hint=att.original_name,
                parse_note=info.parse_note or "",
                categories=categories,
                mailbox_key=mailbox_key,
            )
            if row_id:
                recorded += 1
                _track_inserted(row_id)
            # The original must survive either way: an attachment we cannot
            # represent in review is better kept than silently deleted.
            kept_paths.add(str(Path(att.file_path).resolve()))
            continue
        existing = _find_existing_invoice_for_parse(
            db, info.invoice_number, info.total_amount, info.seller_name,
            invoice_code=info.invoice_code or "",
            include_deleted=True,
        )
        if existing:
            was_deleted = int(existing.get("is_deleted") or 0) == 1
            existing = _restore_existing_invoice_if_deleted(db, existing, "附件")
            _track_restored(existing)
            cat, extra_type, extra_req = _classify(
                msg.subject, msg.sender, info.seller_name, categories,
                item_name=info.item_name, invoice_type=info.invoice_type,
                raw_text=info.raw_text, parse_note=info.parse_note,
                db=db,
            )
            existing_attachment_missing = _needs_original_replacement(existing.get("attachment_path") or "", att.file_path)
            repaired_attachment_path = ""
            if existing_attachment_missing:
                code = info.invoice_code or info.invoice_number
                repaired_attachment_path = _rename_attachment(
                    att.file_path, code, info.invoice_date or msg.date,
                    att_handler._base,
                    category=cat, total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    original_name=att.original_name,
                    expense_date=info.expense_date,
                    fallback_date=msg.date)
                if repaired_attachment_path:
                    kept_paths.add(str((att_handler._base.parent / repaired_attachment_path).resolve()))

            repaired_extra_paths = _normalize_path_list(existing.get("extra_paths"))
            invoice_extras = extras_for_invoice(info)
            if invoice_extras:
                code = info.invoice_code or info.invoice_number
                repaired_extra_paths = _attach_email_extras_to_invoice(
                    db=db,
                    invoice_id=existing["id"],
                    extra_files=invoice_extras,
                    code=code,
                    inv_date=info.invoice_date or msg.date,
                    att_base=att_handler._base,
                    category=cat,
                    total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    kept_paths=kept_paths,
                    attached_source_paths=attached_extra_source_paths,
                    expense_date=info.expense_date,
                    fallback_date=msg.date,
                )

            if _refresh_invoice_from_parse(
                db,
                existing,
                invoice_number=info.invoice_number,
                invoice_code=info.invoice_code,
                invoice_date=info.invoice_date,
                expense_date=info.expense_date or "",
                date_source=info.date_source or "",
                amount=info.amount,
                total_amount=info.total_amount,
                seller_name=info.seller_name,
                buyer_name=info.buyer_name,
                buyer_tax_id=getattr(info, "buyer_tax_id", None),
                tax_amount=getattr(info, "tax_amount", None),
                tax_rate=getattr(info, "tax_rate", None),
                invoice_type=info.invoice_type,
                category=cat,
                has_extra=bool(repaired_extra_paths),
                extra_type=extra_type,
                missing_extra=extra_req and not bool(repaired_extra_paths),
                evidence_required=extra_req,
                parse_note=info.parse_note,
                item_name=info.item_name,
            ):
                if repaired_attachment_path:
                    db.update_invoice_file_paths(
                        existing["id"],
                        attachment_path=repaired_attachment_path,
                    )
                    file_restored_recorded = True
                    _log.info("  已刷新重复发票元数据并修复附件路径: %s", mask_invoice_number(info.invoice_number))
                else:
                    metadata_refreshed_recorded = True
                    _log.info("  已刷新重复发票元数据: %s", mask_invoice_number(info.invoice_number))
                if not was_deleted:
                    _log_existing_invoice_duplicate(existing, "attachment_parsed_pdf")
                recorded += 1
            continue
        duplicate = _find_existing_invoice_for_parse(
            db, info.invoice_number, info.total_amount, info.seller_name,
            invoice_code=info.invoice_code or "",
            include_deleted=False,
        )
        if duplicate:
            _log.info("  跳过重复: %s", mask_invoice_number(info.invoice_number))
            _log_existing_invoice_duplicate(duplicate, "attachment_duplicate")
            # Define category for both backfill and extras
            cat_dup, extra_type_dup, extra_req_dup = _classify(
                msg.subject, msg.sender, info.seller_name, categories,
                item_name=info.item_name, invoice_type=info.invoice_type,
                raw_text=info.raw_text, parse_note=info.parse_note,
                db=db,
            )
            code = info.invoice_code or info.invoice_number
            # ── Backfill attachment_path for duplicate with missing original ──
            if att.file_path and os.path.exists(att.file_path):
                dup_att_path = _rename_attachment(
                    att.file_path, code, info.invoice_date or msg.date,
                    att_handler._base,
                    category=cat_dup, total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    original_name=att.original_name,
                    expense_date=info.expense_date,
                    fallback_date=msg.date)
                if dup_att_path:
                    dup_abs = str((att_handler._base.parent / dup_att_path).resolve())
                    if dup_abs not in kept_paths:
                        kept_paths.add(dup_abs)
                    file_hash_val = _sha256_file(Path(dup_abs)) if os.path.exists(dup_abs) else ""
                    if db.update_invoice_attachment_path_if_missing(
                        duplicate["id"], dup_att_path, file_hash=file_hash_val or None,
                    ):
                        file_restored_recorded = True
                        _log.info("重复发票已有记录缺少原件，已回填附件路径: existing_id=%d", duplicate["id"])
                    else:
                        _log.debug("重复发票已有原件，跳过附件文件回填")
            invoice_extras = extras_for_invoice(info)
            if invoice_extras:
                _attach_email_extras_to_invoice(
                    db=db,
                    invoice_id=duplicate["id"],
                    extra_files=invoice_extras,
                    code=code,
                    inv_date=info.invoice_date or msg.date,
                    att_base=att_handler._base,
                    category=cat_dup,
                    total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    kept_paths=kept_paths,
                    attached_source_paths=attached_extra_source_paths,
                    expense_date=info.expense_date,
                    fallback_date=msg.date,
                )
            recorded += 1
            continue

        cat, extra_type, extra_req = _classify(
            msg.subject, msg.sender, info.seller_name, categories,
            item_name=info.item_name, invoice_type=info.invoice_type,
            raw_text=info.raw_text, parse_note=info.parse_note,
            db=db,
        )

        invoice_extras = extras_for_invoice(info)
        has_extra = bool(invoice_extras) if extra_req else False

        # Rename files by invoice code under invoice_date/
        code = info.invoice_code or info.invoice_number
        inv_date = info.invoice_date or msg.date
        att_path = _rename_attachment(
            att.file_path, code, inv_date, att_handler._base,
            category=cat, total_amount=info.total_amount,
            invoice_number=info.invoice_number,
            original_name=att.original_name,
            expense_date=info.expense_date,
            fallback_date=msg.date)
        if att_path:
            kept_paths.add(str((att_handler._base.parent / att_path).resolve()))

        rec = {
            "invoice_number": info.invoice_number,
            "invoice_code": info.invoice_code,
            "invoice_date": info.invoice_date,
            "expense_date": info.expense_date or "",
            "date_source": info.date_source or "",
            "amount": info.amount,
            "total_amount": info.total_amount,
            "seller_name": info.seller_name,
            "buyer_name": info.buyer_name,
            "buyer_tax_id": getattr(info, "buyer_tax_id", None),
            "tax_amount": getattr(info, "tax_amount", None),
            "tax_rate": getattr(info, "tax_rate", None),
            "invoice_type": info.invoice_type,
            "category": cat,
            "has_extra": has_extra,
            "extra_type": extra_type,
            "missing_extra": extra_req and not has_extra,
            "evidence_required": extra_req,
            "mail_uid": msg.uid,
            "mail_subject": msg.subject,
            "mail_date": msg.date,
            "mail_sender": msg.sender,
            "parse_success": info.parse_success,
            "parse_note": info.parse_note,
            "attachment_path": att_path,
            "extra_paths": [],
            "mailbox_key": mailbox_key,
            "item_name": info.item_name,
        }
        row_id = db.insert_invoice(rec)
        if row_id:
            _track_inserted(row_id)
            if invoice_extras:
                _attach_email_extras_to_invoice(
                    db=db,
                    invoice_id=row_id,
                    extra_files=invoice_extras,
                    code=code,
                    inv_date=inv_date,
                    att_base=att_handler._base,
                    category=cat,
                    total_amount=info.total_amount,
                    invoice_number=info.invoice_number,
                    kept_paths=kept_paths,
                    attached_source_paths=attached_extra_source_paths,
                )
            recorded += 1
            _log.info("  ✅ 已入库: %s (%s)", mask_invoice_number(info.invoice_number), cat)

    # 3b. Preserve standalone or unmatched receipts/water bills/folios.
    remaining_extra_files = [
        att
        for att in unmatched_extra_files
        if (
            not Path(att.file_path).exists()
            or str(Path(att.file_path).resolve()) not in attached_extra_source_paths
        )
    ]
    if remaining_extra_files:
        for att in remaining_extra_files:
            file_path = Path(att.file_path)
            file_hash = _sha256_file(file_path) if file_path.exists() else ""

            evidence_res = _import_local_evidence(
                db=db,
                parsed=None,
                file_path=file_path,
                source_name=att.original_name,
                categories=categories,
                preserve_source_path=True
            )

            processed_id = None
            if evidence_res:
                status, row_id = evidence_res
                recorded += 1
                if row_id is not None:
                    processed_id = row_id
                    _track_inserted(row_id)
                else:
                    if file_hash:
                        existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True)
                        if existing:
                            processed_id = existing["id"]

                kept_paths.add(str(file_path.resolve()))

                if status == "added":
                    _log.info("  已处理待关联证明材料(邮箱路径): %s, 结果=%s, ID=%s",
                              mask_filename(att.original_name), status, row_id)
                else:
                    if processed_id:
                        _log.info("  已保留待关联证明材料: invoice_id=%s file=%s",
                                  processed_id, mask_filename(att.original_name))
                continue

            if _looks_like_receipt_evidence(msg.subject, msg.sender, att.original_name):
                row_id = _insert_receipt_record(
                    msg=msg,
                    db=db,
                    att_handler=att_handler,
                    categories=categories,
                    file_path=att.file_path,
                    filename_hint=att.original_name,
                    mailbox_key=mailbox_key,
                )
                if row_id:
                    recorded += 1
                    _track_inserted(row_id)
                    kept_paths.add(str(file_path.resolve()))
                    _log.info("  已入库独立水单/收据(海外凭证): %s", mask_filename(att.original_name))
                    continue

            # Fallback 逻辑
            existing = db.find_invoice_by_file_hash(file_hash, include_deleted=True) if file_hash else None
            if existing:
                existing = _restore_existing_invoice_if_deleted(db, existing, "证明材料")
                _track_restored(existing)
                if not existing.get("attachment_path"):
                    db.update_invoice_file_paths(existing["id"], attachment_path=_runtime_relative(file_path))
                processed_id = existing["id"]
            else:
                category, extra_type, extra_required = _classify(att.original_name, msg.sender or "", "", categories)
                rec = {
                    "invoice_number": "",
                    "invoice_code": "",
                    "invoice_date": "",
                    "expense_date": "",
                    "date_source": "unknown",
                    "amount": "",
                    "total_amount": "",
                    "seller_name": "",
                    "buyer_name": "",
                    "invoice_type": "待关联证明材料",
                    "category": category,
                    "has_extra": False,
                    "extra_type": extra_type,
                    "missing_extra": False,
                    "mail_uid": msg.uid,
                    "mail_subject": msg.subject,
                    "mail_date": msg.date,
                    "mail_sender": msg.sender,
                    "parse_success": False,
                    "parse_note": "多发票邮件证明材料未唯一匹配，请人工关联",
                    "attachment_path": _runtime_relative(file_path),
                    "extra_paths": [],
                    "file_hash": file_hash,
                    "mailbox_key": mailbox_key,
                }
                processed_id = db.insert_invoice(rec)
                _track_inserted(processed_id)

            recorded += 1
            kept_paths.add(str(file_path.resolve()))
            if processed_id:
                _log.info("  已保留待关联证明材料: invoice_id=%s file=%s",
                          processed_id, mask_filename(att.original_name))

    image_attachments = [
        att for att in attachments
        if Path(att.file_path).suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".heic"}
        and not att.is_extra
    ]
    for att in image_attachments:
        row_id = _insert_pending_image_record(
            msg=msg,
            db=db,
            file_path=att.file_path,
            original_name=att.original_name,
            categories=categories,
            mailbox_key=mailbox_key,
        )
        if row_id:
            recorded += 1
            _track_inserted(row_id)
            kept_paths.add(str(Path(att.file_path).resolve()))
            _log.info("  图片待识别已入库: %s", mask_filename(att.original_name))

    # 4. Fallback: parse subject or HTML body when no PDF available
    if not invoice_pdfs and recorded == 0 and not link_pdf_skipped_as_duplicate:
        subj_info = parse_subject(msg.subject)
        html_body = extract_html_from_message(msg.raw_msg)
        body_info = parse_html_body(html_body)

        # Merge results, prioritizing subject over body
        merged = {**body_info, **subj_info}
        if "invoice_date" in merged:
            merged["expense_date"] = merged.get("expense_date") or merged["invoice_date"]
            merged["date_source"] = merged.get("date_source") or "invoice_date"

        has_useful = merged.get("invoice_number") or (
            merged.get("seller_name") and merged.get("total_amount"))
        if has_useful:
            inv_num = merged.get("invoice_number", "")
            seller = merged.get("seller_name", "")
            amount = merged.get("total_amount", "")
            dedup_key = inv_num or f"{seller}_{amount}"
            cat, extra_type, extra_req = _classify(
                msg.subject, msg.sender, seller, categories,
                db=db,
            )

            if inv_num:
                existing = _find_existing_invoice_for_parse(
                    db, inv_num, amount, seller,
                    invoice_code=merged.get("invoice_code", ""),
                    include_deleted=True,
                )
                if existing:
                    was_deleted = int(existing.get("is_deleted") or 0) == 1
                    existing = _restore_existing_invoice_if_deleted(db, existing, "主题/正文")
                    _track_restored(existing)
                    if _refresh_invoice_from_parse(
                        db,
                        existing,
                        invoice_number=inv_num,
                        invoice_code=merged.get("invoice_code", ""),
                        invoice_date=merged.get("invoice_date", "") or msg.date,
                        expense_date=merged.get("expense_date", "") or merged.get("invoice_date", "") or msg.date,
                        date_source=merged.get("date_source", "") or "invoice_date",
                        amount="",
                        total_amount=amount,
                        seller_name=seller,
                        buyer_name="",
                        invoice_type=merged.get("invoice_type", ""),
                        category=cat,
                        has_extra=False,
                        extra_type=extra_type,
                        missing_extra=extra_req,
                        evidence_required=extra_req,
                        parse_note="从主题/正文提取",
                    ):
                        recorded += 1
                        metadata_refreshed_recorded = True
                        _log.info("  已刷新重复发票元数据(主题/正文): %s", redact_text(dedup_key, "dedup_key"))
                        if not was_deleted:
                            _log_existing_invoice_duplicate(existing, "subject_body_invoice_number")
                    set_process_outcome("metadata_refreshed" if recorded else "duplicate")
                    _cleanup_unused_attachments()
                    return ProcessEmailResult(recorded, new_invoice_ids, review_invoice_ids, restored_invoice_ids)

            # No number+amount duplicate guard here: the smart lookup above
            # already applied the full identity (code+number, exact unique key,
            # seller-compatible number+amount) and returned None, so this is a
            # genuinely new invoice.  db.is_duplicate() must not be used as a
            # fallback because it ignores the seller and would merge two
            # different invoices that happen to share invoice number+amount.

            rec = {
                "invoice_number": inv_num,
                "invoice_code": merged.get("invoice_code", ""),
                "invoice_date": merged.get("invoice_date", "") or msg.date,
                "expense_date": merged.get("expense_date", "") or merged.get("invoice_date", "") or msg.date,
                "date_source": merged.get("date_source", "") or "invoice_date",
                "amount": "",
                "total_amount": amount,
                "seller_name": seller,
                "buyer_name": "",
                "invoice_type": merged.get("invoice_type", ""),
                "category": cat,
                "has_extra": False,
                "extra_type": extra_type,
                "missing_extra": extra_req,
                "evidence_required": extra_req,
                "mail_uid": msg.uid,
                "mail_subject": msg.subject,
                "mail_date": msg.date,
                "mail_sender": msg.sender,
                "parse_success": True,
                "parse_note": "⬇️待手动下载",
                "attachment_path": "",
                "extra_paths": [],
                "mailbox_key": mailbox_key,
            }
            row_id = db.insert_invoice(rec)
            if row_id:
                recorded += 1
                manual_required_recorded = True
                _track_inserted(row_id)
                _log.info("  📝 从主题/正文提取: %s — 待手动下载", redact_text(dedup_key, "dedup_key"))

    # Clean up any leftover attachment files that were not successfully kept
    _cleanup_unused_attachments()

    if recorded == 0:
        if link_pdf_skipped_as_duplicate:
            _log.info("  ℹ️ 发票已存在于数据库，跳过（重复）")
        elif invoice_pdfs:
            # Had attachment PDFs but all were duplicates
            _log.info("  ℹ️ 附件发票已存在于数据库，跳过（重复）")
        else:
            if link_download_failed:
                _log.warning("  链接下载未获得官方 PDF/OFD，保留为待下载重试")
            _log.warning("  ⚠️ 未发现可用的发票附件或下载链接，且无法从主题提取有效信息")

    diagnostics = getattr(link_dl, "last_download_diagnostics", {}) or {}
    if manual_required_recorded:
        process_outcome = "manual_required"
    elif file_restored_recorded:
        process_outcome = "file_restored"
    elif metadata_refreshed_recorded:
        process_outcome = "metadata_refreshed"
    elif link_pdf_skipped_as_duplicate:
        process_outcome = "duplicate"
    elif recorded > 0:
        process_outcome = "recorded"
    elif invoice_pdfs or downloaded:
        process_outcome = "parse_failed"
    elif int(diagnostics.get("attempted", 0) or 0) > 0:
        process_outcome = "download_failed"
    else:
        process_outcome = "no_candidate_link"
    set_process_outcome(process_outcome)

    return ProcessEmailResult(recorded, new_invoice_ids, review_invoice_ids, restored_invoice_ids)


# ── Subcommand Handlers ───────────────────────────────────────────────

def _scan_mailboxes_with_db(
    db: InvoiceDB,
    db_path: Path,
    cfg: dict,
    months: int | None = None,
    limit: int | None = None,
    scan_only: bool = False,
    download_only: bool = False,
    headed: bool = False,
    retry_failed: bool = False,
    log_callback=None,
    no_ai: bool = False,
    selected_keys: list[str] | None = None,
    scan_control: ScanControl | None = None,
    progress_callback=None,
) -> dict:
    """Sequentially scan multiple enabled mailboxes and process pending invoices."""

    def emit(message: str) -> None:
        message = sanitize_log_message(str(message or ""))
        if log_callback:
            log_callback(message)
        else:
            _log.info(message)

    scan_control = scan_control or ScanControl()
    scan_id = new_scan_id()
    scan_started = time.monotonic()

    def stage(mailbox: str, stage_name: str, counts: dict | None = None,
              reason: str = "", exc: BaseException | None = None) -> None:
        event = redacted_progress(
            scan_id=scan_id,
            mailbox=mailbox,
            stage=stage_name,
            started_at=scan_started,
            counts=counts,
            reason=reason,
            exception_type=type(exc).__name__ if exc else "",
        )
        if progress_callback:
            progress_callback(event)
        _log.info(
            "scan_id=%s mailbox=%s stage=%s elapsed_ms=%s counts=%s reason=%s exception_type=%s",
            event["scan_id"], event["mailbox"], event["stage"], event["elapsed_ms"],
            event["counts"], event["reason"], event["exception_type"],
        )

    def make_fetcher(account: dict, mailbox: str):
        imap_cfg = account.get("imap", {}) if isinstance(account.get("imap"), dict) else {}
        kwargs = {
            "address": account.get("address", ""),
            "auth_code": account["auth_code"],
            "server": imap_cfg.get("server", "imap.qq.com"),
            "port": imap_cfg.get("port", 993),
            "control": scan_control,
            "progress_callback": lambda name, counts=None: stage(mailbox, name, counts),
            "timeouts": (
                imap_cfg.get("timeouts")
                if isinstance(imap_cfg.get("timeouts"), dict)
                else (cfg.get("imap", {}).get("timeouts") if isinstance(cfg.get("imap"), dict) else None)
            ),
        }
        try:
            return MailFetcher(**kwargs)
        except TypeError as exc:
            # Keep existing test doubles and third-party integrations compatible
            # while the production MailFetcher receives lifecycle controls.
            if "unexpected keyword" not in str(exc):
                raise
            return MailFetcher(
                kwargs["address"], kwargs["auth_code"],
                kwargs["server"], kwargs["port"],
            )

    accounts = get_email_accounts(cfg)
    if selected_keys:
        sel_set = {str(k).strip().lower() for k in selected_keys if k}
        accounts = [
            acc for acc in accounts
            if str(acc.get("mailbox_key") or acc.get("address") or "").strip().lower() in sel_set
        ]
    if not accounts:
        raise ValueError("至少需要配置一个启用的邮箱账号。")

    categories = cfg.get("categories", {})
    ai_cfg = cfg.get("ai", {})
    att_dir = db_path.parent / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    att_handler = AttachmentHandler(att_dir)
    parser = InvoiceParser()
    parser.cancel_check = (lambda: scan_control.cancelled) if scan_control is not None else None
    link_dl = LinkDownloader(att_dir, headed=headed, scan_control=scan_control)

    scanned_headers = 0
    new_email_headers = 0
    downloaded_emails = 0
    new_invoice_records = 0
    restored_deleted = 0
    classified_invoice = 0
    duplicates = 0
    pending_manual = 0
    failed = 0
    failed_summaries: list[str] = []
    rule_excluded = 0
    no_candidate_link = 0
    download_failed = 0
    parse_failed = 0
    ai_auth_failed = False
    ai_pending_classification = 0
    scan_new_invoice_ids: list[int] = []
    scan_review_invoice_ids: list[int] = []
    scan_restored_invoice_ids: list[int] = []
    account_stats: dict[str, dict] = {}
    account_errors: dict[str, tuple[str, str]] = {}

    def _account_key(account: dict) -> str:
        return str(account.get("mailbox_key") or account.get("address") or "legacy").strip() or "legacy"

    def _stats_for(account: dict) -> dict:
        key = _account_key(account)
        return account_stats.setdefault(key, {
            "scanned": 0,
            "new_headers": 0,
            "classified": 0,
            "downloaded": 0,
            "new": 0,
            "restored": 0,
            "duplicates": 0,
            "pending_manual": 0,
            "failed": 0,
            "no_candidate_link": 0,
            "download_failed": 0,
            "parse_failed": 0,
            "rule_excluded": 0,
            "duration_ms": 0.0,
        })

    account_contexts: list[dict] = []
    unsupported_accounts: list[dict] = []
    for account in accounts:
        address = account.get("address", "")
        provider = account.get("provider", "")
        server = account.get("imap", {}).get("server", "")
        if is_outlook_like_account(provider, address, server):
            emit(f"⚠️ 跳过 Outlook/Microsoft 邮箱：当前版本需要 OAuth2，暂不支持扫描。邮箱：{mask_email(address)}")
            unsupported_accounts.append({**account})
            continue

        try:
            auth_code = get_auth_code(address)
        except SystemExit as exc:
            failure_summary = f"未配置邮箱授权码安全凭证: {mask_email(address)}，请前往 [设置] 页面配置。"
            try:
                db.record_mailbox_sync(
                    _account_key(account),
                    status="failed",
                    failure_code="auth_failed",
                    failure_summary=failure_summary,
                )
            except Exception:
                _log.debug("Unable to persist missing mailbox credential failure", exc_info=True)
            raise ValueError(failure_summary) from exc
        account_contexts.append({**account, "auth_code": auth_code})

    # Ensure every selected account has an explicit result, even when its
    # header/download loop is skipped in the current operation mode.
    for _account in [*account_contexts, *unsupported_accounts]:
        _stats_for(_account)

    if retry_failed:
        for account in account_contexts:
            scan_control.raise_if_cancelled()
            mailbox_key = _account_key(account)
            failure_rows = db.list_email_download_failures(mailbox_key=mailbox_key)
            failed_invoices = db.get_failed_downloads(mailbox_key=mailbox_key)
            reset_uids = {
                int(inv["mail_uid"])
                for inv in failed_invoices
                if inv.get("mail_uid") is not None
            }
            reset_uids.update(
                int(row["uid"])
                for row in failure_rows
                if row.get("uid") is not None
            )
            if reset_uids:
                ordered_uids = sorted(reset_uids)
                db.reset_emails_download_status(ordered_uids, mailbox_key=mailbox_key)
                db.delete_invoices_by_uid(ordered_uids, mailbox_key=mailbox_key)
                emit(f"Reset {len(ordered_uids)} failed invoice emails for {mask_email(account.get('address', ''))}")
            else:
                emit(f"No failed invoice downloads to retry for {mask_email(account.get('address', ''))}")

    accounts_total = len(account_contexts)
    failed_account_keys: set[str] = set()

    if not download_only:
        for account in account_contexts:
            scan_control.raise_if_cancelled()
            mailbox_key = _account_key(account)
            stat = _stats_for(account)
            account_started = time.monotonic()
            email_addr = account.get("address", "")
            folder = account.get("search", {}).get("folder", "INBOX")

            provider = account.get("provider", "")
            server = account.get("imap", {}).get("server", "")
            if is_outlook_like_account(provider, email_addr, server):
                emit(f"⚠️ 跳过 Outlook/Microsoft 邮箱：当前版本需要 OAuth2，暂不支持扫描。邮箱：{mask_email(email_addr)}")
                continue
            months_back = int(account.get("search", {}).get("months_back", months or 3) or (months or 3))
            try:
                since = "" if folder != "INBOX" else db.get_last_scanned_date(mailbox_key=mailbox_key)
                if since:
                    emit(f"Incremental scan from {since} [{mask_email(email_addr)}]")
                else:
                    emit(f"Full scan of the most recent {months_back} months [{mask_email(email_addr)}]")

                known = db.get_all_email_uids(mailbox_key=mailbox_key)
                with make_fetcher(account, email_addr) as fetcher:
                    headers = fetcher.scan_headers(
                        folder=folder,
                        months_back=months_back,
                        since_date=since,
                        known_uids=known,
                        limit=limit,
                    )
                    scan_control.raise_if_cancelled()
                    scanned_headers += len(headers)
                    stat["scanned"] += len(headers)
                    inserted_headers = db.bulk_upsert_emails(
                        headers,
                        mailbox_key=mailbox_key,
                    )
                    stage(
                        email_addr,
                        ScanStage.SAVE,
                        {"headers": len(headers), "new_headers": inserted_headers},
                    )
                    scan_control.raise_if_cancelled()
                    new_email_headers += inserted_headers
                    stat["new_headers"] += inserted_headers
                    emit(
                        f"Scan complete for {mask_email(email_addr)}: "
                        f"{len(headers)} headers, {inserted_headers} new headers"
                    )
                    classify_result = _run_classify(
                        db,
                        ai_cfg,
                        no_ai or ai_auth_failed,
                        mailbox_key=mailbox_key,
                    ) or {}
                    if classify_result.get("auth_failed"):
                        ai_auth_failed = True
                        ai_pending_classification += int(
                            classify_result.get("pending_classification", 0) or 0
                        )
                        if ai_pending_classification:
                            emit(f"AI API Key 鉴权失败，请检查设置；当前应用会话已暂停 AI 分类，{ai_pending_classification} 封邮件待分类。")
                        else:
                            emit("AI API Key 鉴权失败，请检查设置；当前应用会话已暂停 AI 分类。")
                    stage(
                        email_addr,
                        ScanStage.COMPLETE,
                        {"headers": len(headers), "new_headers": inserted_headers},
                    )
            except ScanCancelled as exc:
                stage(email_addr, ScanStage.CANCELLED, reason="用户取消扫描", exc=exc)
                raise
            except Exception as exc:
                stage(email_addr, ScanStage.FAILED, reason="扫描失败", exc=exc)
                failed_account_keys.add(mailbox_key)
                summary_text = sanitize_log_message(str(exc))
                account_errors[mailbox_key] = (
                    classify_sync_failure(summary_text),
                    summary_text,
                )
                failed_summaries.append(sanitize_log_message(f"scan failed for {mask_email(email_addr)}: {exc}"))
                emit(sanitize_log_message(f"Scan failed for {mask_email(email_addr)}: {exc}"))
            finally:
                stat["duration_ms"] += (time.monotonic() - account_started) * 1000.0

    if not scan_only:
        for account in account_contexts:
            mailbox_key = _account_key(account)
            stat = _stats_for(account)
            download_started = time.monotonic()
            email_addr = account.get("address", "")
            folder = account.get("search", {}).get("folder", "INBOX")

            provider = account.get("provider", "")
            server = account.get("imap", {}).get("server", "")
            if is_outlook_like_account(provider, email_addr, server):
                emit(f"⚠️ 跳过 Outlook/Microsoft 邮箱：当前版本需要 OAuth2，暂不支持扫描。邮箱：{mask_email(email_addr)}")
                continue

            pending_for_account: list[dict] = []
            handled_pending_uids: set[int] = set()
            try:
                # Kept inside the try: a cancellation here must funnel through
                # the ScanCancelled handler below so the browser is reaped.
                scan_control.raise_if_cancelled()
                pending_for_account = db.get_invoice_emails_to_download(
                    mailbox_key=mailbox_key,
                    bypass_cooldown=retry_failed,
                )
                if not pending_for_account:
                    emit(f"No invoice emails pending download for {mask_email(email_addr)}")
                    stat["duration_ms"] += (time.monotonic() - download_started) * 1000.0
                    continue
                emit(f"Downloading {len(pending_for_account)} invoice emails for {mask_email(email_addr)}")
                with make_fetcher(account, email_addr) as fetcher:
                    for row in pending_for_account:
                        scan_control.raise_if_cancelled()
                        rule_result, rule_reason = rule_classify(
                            row.get("subject", ""),
                            row.get("sender", ""),
                        )
                        if rule_result == 0:
                            db.classify_email(
                                row["uid"],
                                False,
                                "rule_pre_download",
                                rule_reason,
                                mailbox_key=mailbox_key,
                            )
                            db.clear_email_download_failure(mailbox_key, row["uid"])
                            rule_excluded += 1
                            stat["rule_excluded"] += 1
                            emit(
                                "Rule excluded historical false positive: "
                                f"{mask_uid(row.get('uid', 0))}"
                            )
                            handled_pending_uids.add(int(row["uid"]))
                            scan_control.raise_if_cancelled()
                            continue
                        classified_invoice += 1
                        stat["classified"] += 1
                        try:
                            stage(
                                email_addr,
                                ScanStage.DOWNLOAD,
                                {"pending": len(pending_for_account), "processed": downloaded_emails},
                            )
                            before_active_count = db.count_invoices()
                            before_total_count = db.count_invoices(include_deleted=True)
                            before_pending_manual = db.count_pending_manual_invoices()
                            outcome = _handle_pending_email(
                                row=row,
                                fetcher=fetcher,
                                folder=folder,
                                att_handler=att_handler,
                                parser=parser,
                                link_dl=link_dl,
                                db=db,
                                categories=categories,
                                config=cfg,
                                progress_callback=lambda name: stage(email_addr, name),
                            )
                            after_active_count = db.count_invoices()
                            after_total_count = db.count_invoices(include_deleted=True)
                            after_pending_manual = db.count_pending_manual_invoices()
                            if isinstance(outcome, PendingEmailResult):
                                outcome_status = outcome.status
                            else:
                                outcome_status = "recorded" if outcome else "download_failed"
                            if outcome:
                                db.clear_email_download_failure(mailbox_key, row["uid"])
                                downloaded_emails += 1
                                stat["downloaded"] += 1
                                pending_delta = max(
                                    0,
                                    after_pending_manual - before_pending_manual,
                                )
                                if outcome_status == "manual_required" and after_pending_manual <= before_pending_manual:
                                    pending_delta += 1
                                pending_manual += pending_delta
                                stat["pending_manual"] += pending_delta
                                if isinstance(outcome, PendingEmailResult):
                                    for nid in outcome.new_invoice_ids:
                                        if nid not in scan_new_invoice_ids:
                                            scan_new_invoice_ids.append(nid)
                                    for rid in outcome.review_invoice_ids:
                                        if rid not in scan_review_invoice_ids:
                                            scan_review_invoice_ids.append(rid)
                                    for sid in outcome.restored_invoice_ids:
                                        if sid not in scan_restored_invoice_ids:
                                            scan_restored_invoice_ids.append(sid)
                                new_delta = max(
                                    0,
                                    after_total_count - before_total_count,
                                )
                                restored_delta = max(
                                    0,
                                    (after_active_count - before_active_count) - new_delta,
                                )
                                new_invoice_records += new_delta
                                restored_deleted += restored_delta
                                stat["new"] += new_delta
                                stat["restored"] += restored_delta
                                if new_delta == 0 and restored_delta == 0:
                                    duplicates += 1
                                    stat["duplicates"] += 1
                            elif outcome_status == "no_candidate_link":
                                no_candidate_link += 1
                                stat["no_candidate_link"] += 1
                                db.record_email_download_failure(
                                    mailbox_key,
                                    row["uid"],
                                    "no_candidate_link",
                                    "No candidate invoice link or attachment",
                                )
                            else:
                                if outcome_status == "parse_failed":
                                    parse_failed += 1
                                    stat["parse_failed"] += 1
                                else:
                                    download_failed += 1
                                    stat["download_failed"] += 1
                                failed += 1
                                stat["failed"] += 1
                                db.record_email_download_failure(
                                    mailbox_key,
                                    row["uid"],
                                    outcome_status,
                                    f"Failed to process {mask_uid(row.get('uid', 0))}",
                                )
                                failed_summaries.append(
                                    f"{outcome_status}: {mask_uid(row.get('uid', 0))}"
                                )
                        except Exception as exc:
                            if isinstance(exc, ScanCancelled):
                                raise
                            download_failed += 1
                            stat["download_failed"] += 1
                            failed += 1
                            stat["failed"] += 1
                            db.record_email_download_failure(
                                mailbox_key,
                                row["uid"],
                                "download_failed",
                                sanitize_log_message(str(exc)),
                            )
                            failed_summaries.append(sanitize_log_message(str(exc)))
                            emit(sanitize_log_message(f"Failed to process {mask_uid(row.get('uid', 0))}: {exc}"))
                        handled_pending_uids.add(int(row["uid"]))
                        scan_control.raise_if_cancelled()
                stat["duration_ms"] += (time.monotonic() - download_started) * 1000.0
            except ScanCancelled as exc:
                # Cancellation unwinds the whole scan: reap the browser child
                # processes before the stack is torn down, or the Playwright
                # driver and Chromium leak for the rest of the GUI session.
                stat["duration_ms"] += (time.monotonic() - download_started) * 1000.0
                try:
                    link_dl.close()
                except Exception:
                    pass
                stage(email_addr, ScanStage.CANCELLED, reason="用户取消扫描", exc=exc)
                raise
            except Exception as exc:
                stat["duration_ms"] += (time.monotonic() - download_started) * 1000.0
                stage(email_addr, ScanStage.FAILED, reason="下载处理失败", exc=exc)
                failed_account_keys.add(mailbox_key)
                account_errors[mailbox_key] = (
                    classify_sync_failure(str(exc)),
                    sanitize_log_message(str(exc)),
                )
                unfinished_rows = [
                    row for row in pending_for_account
                    if int(row["uid"]) not in handled_pending_uids
                ]
                pending_count = len(unfinished_rows)
                if pending_count:
                    classified_invoice += pending_count
                    stat["classified"] += pending_count
                    download_failed += pending_count
                    stat["download_failed"] += pending_count
                    failed += pending_count
                    stat["failed"] += pending_count
                    error_summary = sanitize_log_message(str(exc))
                    for row in unfinished_rows:
                        db.record_email_download_failure(
                            mailbox_key,
                            row["uid"],
                            "download_failed",
                            error_summary,
                        )
                    failed_summaries.append(
                        sanitize_log_message(
                            f"download failed for {mask_email(email_addr)}: "
                            f"{pending_count} pending invoice emails incomplete: {exc}"
                        )
                    )
                    emit(
                        sanitize_log_message(
                            f"Download failed for {mask_email(email_addr)}: "
                            f"{pending_count} pending invoice emails will retry: {exc}"
                        )
                    )
                else:
                    failed_summaries.append(sanitize_log_message(f"download failed for {mask_email(email_addr)}: {exc}"))
                    emit(sanitize_log_message(f"Download failed for {mask_email(email_addr)}: {exc}"))

    if ai_auth_failed:
        pending_total = len(db.get_unclassified_emails())
        if pending_total > ai_pending_classification:
            ai_pending_classification = pending_total
            emit(f"AI 已暂停，{ai_pending_classification} 封邮件待分类。")

    link_dl.close()
    accounts_failed = len(failed_account_keys)
    accounts_success = max(0, accounts_total - accounts_failed)
    synced_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    unsupported_keys = {_account_key(account) for account in unsupported_accounts}
    account_results: list[dict] = []
    seen_account_keys: set[str] = set()
    for account in accounts:
        account_key = _account_key(account)
        if account_key in seen_account_keys:
            continue
        seen_account_keys.add(account_key)
        stat = _stats_for(account)
        if account_key in unsupported_keys:
            status = "unsupported"
            failure_code = "oauth_required"
            failure_summary = "Outlook/Microsoft 邮箱需要 OAuth2，当前版本暂不支持扫描"
        elif account_key in account_errors:
            status = "failed"
            failure_code, failure_summary = account_errors[account_key]
        elif stat["no_candidate_link"] or stat["download_failed"] or stat["parse_failed"]:
            status = "partial"
            failure_code = "partial_failed"
            failure_summary = (
                f"{stat['no_candidate_link'] + stat['download_failed'] + stat['parse_failed']}"
                " 项邮件下载或解析未完成"
            )
        else:
            status = "success"
            failure_code = ""
            failure_summary = ""
        issue_count = (
            stat["no_candidate_link"] + stat["download_failed"] + stat["parse_failed"]
        )
        try:
            db.record_mailbox_sync(
                account_key,
                status=status,
                synced_at=synced_at,
                scanned=stat["scanned"],
                new_count=stat["new"],
                downloaded=stat["downloaded"],
                duplicates=stat["duplicates"],
                failed=issue_count,
                pending_manual=stat["pending_manual"],
                failure_code=failure_code,
                failure_summary=failure_summary,
                duration_ms=int(round(stat["duration_ms"])),
            )
        except Exception:
            _log.warning("Unable to persist mailbox sync history", exc_info=True)
        account_results.append({
            "name": account.get("name", ""),
            "address": mask_email(account.get("address", "")),
            "mailbox_key": account.get("mailbox_key", account_key),
            "status": status,
            "scanned": int(stat["scanned"]),
            "new_count": int(stat["new"]),
            "downloaded": int(stat["downloaded"]),
            "duplicates": int(stat["duplicates"]),
            "failed": int(issue_count),
            "pending_manual": int(stat["pending_manual"]),
            "failure_code": failure_code,
            "failure_summary": failure_summary,
            "duration_ms": int(round(stat["duration_ms"])),
        })
    new_invoice_ids = tuple(scan_new_invoice_ids)
    review_invoice_ids = tuple(scan_review_invoice_ids)
    restored_invoice_ids = tuple(scan_restored_invoice_ids)
    if new_invoice_ids:
        new_invoice_records = len(new_invoice_ids)
    if restored_invoice_ids:
        restored_deleted = len(restored_invoice_ids)
    return {
        "scanned": scanned_headers,
        "scanned_headers": scanned_headers,
        "new_email_headers": new_email_headers,
        "new": new_invoice_records,
        "new_invoice_records": new_invoice_records,
        "new_invoice_ids": new_invoice_ids,
        "review_invoice_ids": review_invoice_ids,
        "restored_invoice_ids": restored_invoice_ids,
        "restored_deleted": restored_deleted,
        "classified_invoice": classified_invoice,
        "downloaded": downloaded_emails,
        "downloaded_emails": downloaded_emails,
        "duplicates": duplicates,
        "duplicate_invoices": duplicates,
        "pending_manual": pending_manual,
        "manual_review_required": pending_manual,
        "failed": failed,
        "failed_count": failed,
        "failed_summaries": failed_summaries,
        "rule_excluded": rule_excluded,
        "no_candidate_link": no_candidate_link,
        "download_failed": download_failed,
        "manual_required": pending_manual,
        "parse_failed": parse_failed,
        "pending_retry": download_failed + parse_failed,
        "ai_auth_failed": ai_auth_failed,
        "ai_pending_classification": ai_pending_classification,
        "accounts_total": accounts_total,
        "accounts_success": accounts_success,
        "accounts_failed": accounts_failed,
        "accounts_unsupported": len(unsupported_accounts),
        "accounts": [
            {
                "name": a.get("name", ""),
                "address": mask_email(a.get("address", "")),
                "mailbox_key": a.get("mailbox_key", ""),
            }
            for a in account_contexts
        ],
        "account_results": account_results,
    }

def _run_classify(
    db: InvoiceDB,
    ai_cfg: dict,
    no_ai: bool,
    mailbox_key: str | None = None,
) -> dict:
    """Run rule + AI classification on unclassified emails."""
    if mailbox_key is None:
        all_unclassified = db.get_unclassified_emails()
        if not all_unclassified:
            _log.info("没有未分类的邮件")
            return
        mailbox_keys = sorted({str(row.get("mailbox_key") or "legacy") for row in all_unclassified})
        if len(mailbox_keys) > 1:
            for key in mailbox_keys:
                _run_classify(db, ai_cfg, no_ai, mailbox_key=key)
            return
        mailbox_key = mailbox_keys[0]

    unclassified = db.get_unclassified_emails(mailbox_key=mailbox_key)
    if not unclassified:
        _log.info("没有未分类的邮件")
        return

    # Rule classification (including trusted senders)
    rule_results = []
    rule_count = 0
    for row in unclassified:
        row_mailbox_key = str(row.get("mailbox_key") or mailbox_key or "legacy")
        # 1. Run local keyword classifier first (exclusion rules take absolute highest priority)
        result, reason = rule_classify(row["subject"], row["sender"])
        if result == 0:
            # Blocked by local exclusion keywords (even if sender is whitelisted)
            rule_results.append({
                "uid": row["uid"], "is_invoice": False,
                "by": "rule", "reason": reason,
                "mailbox_key": row_mailbox_key,
            })
            rule_count += 1
            continue
        elif result == 1:
            # Confirmed by local positive keywords
            rule_results.append({
                "uid": row["uid"], "is_invoice": True,
                "by": "rule", "reason": reason,
                "mailbox_key": row_mailbox_key,
            })
            rule_count += 1
            continue

        # 2. Check trusted senders whitelist if rules are uncertain (-1)
        if db.is_trusted_sender(row["sender"]):
            rule_results.append({
                "uid": row["uid"], "is_invoice": True,
                "by": "whitelist", "reason": "发送者在白名单中",
                "mailbox_key": row_mailbox_key,
            })
            rule_count += 1
            continue

    if rule_results:
        db.bulk_classify(rule_results, mailbox_key=mailbox_key or "legacy")
    _log.info("规则/白名单分类: %d/%d", rule_count, len(unclassified))

    # AI classification
    still_unknown = db.get_unclassified_emails(mailbox_key=mailbox_key)
    provider = str(ai_cfg.get("provider", "none") or "none").strip().lower()

    from .ai_classifier import is_provider_session_paused, provider_session_pause_reason
    if still_unknown and provider != "none" and is_provider_session_paused(provider):
        auth_failed = provider_session_pause_reason(provider) == "auth"
        _log.warning("AI 已因鉴权失败暂停，请检查 API Key。" if auth_failed else "AI 会话已手动暂停，未调用远端服务。")
        return {"auth_failed": auth_failed, "pending_classification": len(still_unknown), "session_paused": True}

    ai_disabled = no_ai or provider in {"", "none", "off", "disabled"}
    if still_unknown and not ai_disabled:
        try:
            classifier_cls = globals().get("AIClassifier")
            if classifier_cls is None:
                from .ai_classifier import AIClassifier as classifier_cls
            ai = classifier_cls(
                provider=provider,
                model=ai_cfg.get("model", ""),
                batch_size=ai_cfg.get("batch_size", 20),
                profile_id=ai_cfg.get("profile_id", ""),
            )
            results = ai.classify_batch(still_unknown)
            auth_failed = bool(getattr(ai, "auth_failed", False))
            classified_results = [r for r in results if r.get("is_invoice") is not None]
            pending_count = len(results) - len(classified_results)
            db.bulk_classify([
                {"uid": r["uid"], "is_invoice": r["is_invoice"],
                 "by": provider, "reason": r.get("reason", ""),
                 "mailbox_key": mailbox_key or "legacy"}
                for r in classified_results
            ], mailbox_key=mailbox_key or "legacy")
            if pending_count and not auth_failed:
                _log.warning("⚠️ AI 分类 API 失败，%d 封邮件将在下次运行时重试", pending_count)

            if auth_failed:
                _log.error("AI API Key 鉴权失败，请检查设置")
                return {"auth_failed": True, "pending_classification": len(still_unknown)}

            # Save confirmed senders to whitelist
            uid_to_sender = {
                (str(r.get("mailbox_key") or mailbox_key or "legacy"), r["uid"]): r["sender"]
                for r in still_unknown
            }
            for r in classified_results:
                if r["is_invoice"]:
                    sender = uid_to_sender.get((str(mailbox_key or "legacy"), r["uid"]))
                    if sender:
                        db.add_trusted_sender(sender)

            _log.info("AI 分类: %d/%d", len(classified_results), len(still_unknown))
        except SystemExit as exc:
            _log.warning(
                "AI 分类不可用，保留 %d 封邮件待后续分类: %s",
                len(still_unknown),
                exc,
            )
        except Exception as exc:
            _log.warning(
                "AI 分类不可用，保留 %d 封邮件待后续分类: %s",
                len(still_unknown),
                exc,
            )
    elif still_unknown:
        _log.info("AI 分类已关闭: %d 封邮件保持未分类", len(still_unknown))

    stats = db.get_email_stats()
    _log.info("分类结果: 发票 %d, 非发票 %d, 未分类 %d",
              stats["invoice"], stats["not_invoice"], stats["unclassified"])
    return {"auth_failed": False}

def _handle_pending_email(
    row: dict,
    fetcher: MailFetcher,
    folder: str,
    att_handler: AttachmentHandler,
    parser: InvoiceParser,
    link_dl: LinkDownloader,
    db: InvoiceDB,
    categories: dict,
    config: dict | None = None,
    progress_callback=None,
) -> PendingEmailResult:
    """Fetch and process one pending invoice email.

    Returns True only when at least one invoice record was created. This avoids
    hiding failed downloads from future retries.
    """
    msg = fetcher.fetch_by_uid(row["uid"], folder=folder)
    if not msg:
        _log.warning("  获取 %s 失败，跳过", mask_uid(row["uid"]))
        return PendingEmailResult("download_failed")
    if not msg.date:
        msg.date = row.get("mail_date", "")

    if progress_callback:
        progress_callback(ScanStage.PARSE)

    try:
        link_dl.last_download_diagnostics = {
            "found_links": 0,
            "candidate_links": 0,
            "attempted": 0,
            "failed": 0,
        }
        link_dl.last_process_outcome = ""
    except (AttributeError, TypeError):
        pass
    if progress_callback:
        progress_callback(ScanStage.SAVE)
    recorded = _process_email(
        msg,
        att_handler,
        parser,
        link_dl,
        db,
        categories,
        mailbox_key=row.get("mailbox_key", "legacy"),
        config=config,
    )
    new_ids = getattr(recorded, "new_invoice_ids", ())
    review_ids = getattr(recorded, "review_invoice_ids", ())
    restored_ids = getattr(recorded, "restored_invoice_ids", ())
    process_outcome = str(
        getattr(link_dl, "last_process_outcome", "") or ""
    )
    if recorded > 0:
        db.mark_downloaded(row["uid"], mailbox_key=row.get("mailbox_key", "legacy"))
        if process_outcome in {
            "file_restored",
            "metadata_refreshed",
            "manual_required",
            "duplicate",
        }:
            return PendingEmailResult(
                process_outcome,
                new_invoice_ids=new_ids,
                review_invoice_ids=review_ids,
                restored_invoice_ids=restored_ids,
            )
        return PendingEmailResult(
            "recorded",
            new_invoice_ids=new_ids,
            review_invoice_ids=review_ids,
            restored_invoice_ids=restored_ids,
        )

    if process_outcome in {
        "no_candidate_link",
        "download_failed",
        "parse_failed",
        "duplicate",
    }:
        return PendingEmailResult(
            process_outcome,
            new_invoice_ids=new_ids,
            review_invoice_ids=review_ids,
            restored_invoice_ids=restored_ids,
        )

    diagnostics = getattr(link_dl, "last_download_diagnostics", {}) or {}
    candidate_links = int(diagnostics.get("candidate_links", 0) or 0)
    attempted = int(diagnostics.get("attempted", 0) or 0)
    failed = int(diagnostics.get("failed", 0) or 0)
    if candidate_links == 0:
        _log.info(
            "  %s 未找到候选发票链接或附件，不自动重试",
            mask_uid(row["uid"]),
        )
        return PendingEmailResult("no_candidate_link")
    if attempted > 0 and failed > 0:
        _log.warning(
            "  %s 候选链接下载失败，将按冷却策略重试",
            mask_uid(row["uid"]),
        )
        return PendingEmailResult("download_failed")
    _log.warning(
        "  %s 下载内容解析失败，将按冷却策略重试",
        mask_uid(row["uid"]),
    )
    return PendingEmailResult("parse_failed")




def import_local_directory(
    import_dir: str | Path,
    db_path: Path,
    config_path: Path | None = None,
    file_paths: Iterable[str | Path] | None = None,
    scan_control: ScanControl | None = None,
    allow_external_file_paths: bool = False,
    include_desktop_failure_details: bool = False,
) -> dict:
    """Public wrapper to import a local directory of invoices."""
    try:
        cfg = load_config_safe(config_path)
        categories = cfg.get("categories", {})

        att_dir = db_path.parent / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)

        parser = InvoiceParser()
        parser.cancel_check = (lambda: scan_control.cancelled) if scan_control is not None else None
        with InvoiceDB(db_path) as db:
            import_options = {
                "file_paths": file_paths,
                "scan_control": scan_control,
            }
            if allow_external_file_paths:
                import_options["allow_external_file_paths"] = True
            if include_desktop_failure_details:
                import_options["include_desktop_failure_details"] = True
            stats = _import_local_directory(
                import_dir=import_dir,
                db=db,
                parser=parser,
                categories=categories,
                att_dir=att_dir,
                **import_options,
            )
            if scan_control is not None and scan_control.cancelled:
                stats["cancelled"] = True
            if not stats.get("cancelled"):
                excel_path = db_path.parent / "发票汇总.xlsx"
                export_excel(db.get_all_invoices(), excel_path)
            return stats
    except SystemExit as sys_err:
        raise ValueError(str(sys_err)) from None


def scan_email_and_download(
    db_path: Path,
    config_path: Path | None = None,
    months: int | None = None,
    limit: int | None = None,
    scan_only: bool = False,
    download_only: bool = False,
    headed: bool = False,
    retry_failed: bool = False,
    log_callback=None,
    selected_keys: list[str] | None = None,
    scan_control: ScanControl | None = None,
    progress_callback=None,
) -> dict:
    """Public wrapper to scan emails and download invoices safely from GUI/CLI."""
    def log(msg: str):
        msg = sanitize_log_message(str(msg or ""))
        _log.info(msg)
        if log_callback:
            log_callback(msg)

    try:
        cfg = load_config_safe(config_path)
        with InvoiceDB(db_path) as db:
            return _scan_mailboxes_with_db(
                db=db,
                db_path=db_path,
                cfg=cfg,
                months=months,
                limit=limit,
                scan_only=scan_only,
                download_only=download_only,
                headed=headed,
                retry_failed=retry_failed,
                log_callback=log,
                selected_keys=selected_keys,
                scan_control=scan_control,
                progress_callback=progress_callback,
            )

    except SystemExit as sys_err:
        raise ValueError(f"Unexpected SystemExit: {sys_err}") from None
