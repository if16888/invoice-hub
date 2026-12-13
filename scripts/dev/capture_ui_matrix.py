"""Capture reproducible, local-only Invoice Hub UI review screenshots.

The utility creates an isolated database and writes only below
``runtime/ui-review``. It never captures a user's live data.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QDateTime, QEvent
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from scripts.invoice_fetch.gui.api_key_dialog import ApiKeyDialog
from scripts.invoice_fetch.gui.app import InvoiceReviewApp


PAGES = (
    "dashboard", "review", "imports-email", "imports-local", "imports-mobile",
    "export", "settings-mailbox", "settings-ai", "runtime", "privacy", "data",
    "about", "api-key",
)
SUPPORTED_STATES = {
    "dashboard": {"normal", "empty", "error"},
    "review": {"normal", "empty", "no-selection", "long-text"},
    "imports-email": {"normal"},
    "imports-local": {"normal"},
    "imports-mobile": {"normal", "error", "mobile-active"},
    "export": {"normal", "empty", "export-blocked"},
    "settings-mailbox": {"normal", "empty", "long-text", "missing-authorization", "disabled"},
    "settings-ai": {"normal", "empty", "multi-ai"},
    "runtime": {"normal"},
    "privacy": {"normal"},
    "data": {"normal", "empty"},
    "about": {"normal"},
    "api-key": {"normal", "empty", "error", "long-text"},
}
STATES = tuple(sorted({state for states in SUPPORTED_STATES.values() for state in states}))


def parse_size(value: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in value.lower().split("x", 1))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("size must be WIDTHxHEIGHT") from exc
    if width < 800 or height < 600:
        raise argparse.ArgumentTypeError("size must be at least 800x600")
    return width, height


def set_page(window: InvoiceReviewApp, page: str) -> ApiKeyDialog | None:
    if page == "dashboard":
        window._switch_main_page("overview")
    elif page == "review":
        window._switch_main_page("review")
    elif page.startswith("imports-"):
        window._switch_main_page("imports")
        window._set_import_source_selected(page.removeprefix("imports-"))
    elif page == "export":
        window._switch_main_page("export")
    elif page.startswith("settings-"):
        window._switch_main_page("settings")
        window.settings_tabs.setCurrentIndex({"settings-mailbox": 0, "settings-ai": 1}[page])
    elif page in {"runtime", "privacy", "data", "about"}:
        window._switch_main_page("settings")
        window.settings_tabs.setCurrentIndex({"runtime": 2, "privacy": 3, "data": 4, "about": 5}[page])
    elif page == "api-key":
        dialog = ApiKeyDialog("DeepSeek", window, has_existing_key=True)
        dialog.show()
        return dialog
    return None


def apply_state(window: InvoiceReviewApp, page: str, state: str) -> None:
    if page == "dashboard" and state == "empty":
        window.overview_state_stack.show_empty("本次运行还没有导入记录", "完成一次导入后，结果会显示在这里。")
    elif page == "dashboard" and state == "error":
        from PySide6.QtWidgets import QPushButton
        window.overview_state_stack.show_error("无法读取工作台数据", retry=QPushButton("重试"))
    elif page == "review" and state == "empty":
        window.invoices_list = []
        window.current_invoice = None
        window.table.setRowCount(0)
        window._update_record_header_summary(total_matching=0, selected_count=0)
        window._clear_detail_form()
    elif page == "review" and state == "no-selection":
        window.current_invoice = None
        window.table.clearSelection()
        window._clear_detail_form()
    elif page == "review" and state == "long-text":
        window.config = {
            "reimbursement": {
                "buyer_name": "示例科技有限公司",
                "strict_buyer_check": True,
            }
        }
        window.current_invoice = {
            "buyer_name": "上海远景科创智能科技有限公司",
        }
        window.invoices_list = [window.current_invoice]
        window._record_total_matching = 1
        window.table.setRowCount(1)
        window._detail_panel.set_summary(
            buyer_warning=(
                "购买方与默认开票主体不一致：当前发票："
                "上海远景科创智能科技有限公司；默认主体：示例科技有限公司"
            ),
        )
        window._set_right_panel_state(True)
        window.right_stack.setCurrentWidget(window.right_content_widget)
        window.table.selectRow(0)
    elif page == "settings-mailbox" and state == "missing-authorization":
        window.lbl_detail_credential_status.setText("需要授权")
        window.lbl_settings_mailbox_test_status.setText("请补充授权码后再测试连接。")
    elif state == "mobile-active" and page == "imports-mobile":
        controller = window.mobile_upload_controller
        controller.host_options = [SimpleNamespace(label="WLAN - 192.168.31.251", host="192.168.31.251")]
        controller.started.emit(SimpleNamespace(
            upload_url="http://192.168.31.251:54867/u/synthetic-review",
            host="192.168.31.251", port=54867,
        ))
        controller.stats_changed.emit({"accepted": 2, "duplicate": 0, "failed": 0, "imported": 2})
    elif state == "error" and page == "imports-mobile":
        window.mobile_upload_controller.failed.emit("Synthetic startup failure for visual review")
    elif state == "long-text" and page == "settings-mailbox":
        long_value = "long-synthetic-value-" * 12
        window.lbl_detail_name.setText(long_value)
        window.lbl_detail_email.setText(f"{long_value}@example.invalid")
        window.lbl_detail_server.setText(f"{long_value}.imap.example.invalid")
        for label in (window.lbl_detail_name, window.lbl_detail_email, window.lbl_detail_server):
            label.setToolTip(label.text())
    elif state == "multi-ai" and page == "settings-ai":
        profiles = [
            {"profile_id": "synthetic-a", "name": "Synthetic A", "provider": "Provider A", "model": "model-a", "enabled": True},
            {"profile_id": "synthetic-b", "name": "Synthetic B", "provider": "Provider B", "model": "model-b", "enabled": True},
        ]
        original = window._ai_profiles_for_settings
        window._ai_profiles_for_settings = lambda: profiles
        window._refresh_settings_ai_page()
        window._ai_profiles_for_settings = original
    elif state == "export-blocked" and page == "export":
        window.lbl_export_action_hint.setText("阻塞：请先选择报销组并补齐缺失材料。")
        window.btn_run_export_page.setEnabled(False)


def validate_applied_state(window: InvoiceReviewApp, page: str, state: str) -> None:
    if page == "dashboard" and state in {"empty", "error"}:
        expected = window.overview_state_stack.empty if state == "empty" else window.overview_state_stack.error
        if window.overview_state_stack.stack.currentWidget() is not expected:
            raise RuntimeError(f"state validation failed: {page}/{state}")
    elif page == "review" and state == "empty":
        if window.table.rowCount() != 0 or window.right_stack.currentWidget() is not window.right_empty_widget:
            raise RuntimeError(f"state validation failed: {page}/{state}")
    elif page == "review" and state == "no-selection":
        if window.current_invoice is not None or window.right_stack.currentWidget() is not window.right_empty_widget:
            raise RuntimeError(f"state validation failed: {page}/{state}")
    elif page == "review" and state == "long-text":
        label = window._detail_panel.lbl_buyer_warning
        if label.isHidden() or "上海远景科创智能科技有限公司" not in label.text():
            raise RuntimeError(f"state validation failed: {page}/{state}")
    elif page == "imports-mobile" and state == "mobile-active":
        panel = window.mobile_upload_panel
        if panel.stack.currentWidget() is not panel.active_page or not panel.txt_url.text() or panel.lbl_qr.pixmap() is None:
            raise RuntimeError(f"state validation failed: {page}/{state}")
    elif page == "settings-ai" and state == "multi-ai":
        if window.settings_ai_profile_list.isHidden() or window.settings_ai_profile_list.count() < 2:
            raise RuntimeError(f"state validation failed: {page}/{state}")


def capture_one(app: QApplication, page: str, state: str, size: tuple[int, int], scale: float, output: Path, mode: str, source_commit: str) -> dict:
    restore_config = restore_credentials = None
    if page == "settings-mailbox":
        from copy import deepcopy
        from scripts.invoice_fetch.gui import app as app_module
        from scripts.invoice_fetch import credentials as credentials_module
        synthetic_account = {
            "mailbox_key": "synthetic-mailbox", "name": "Synthetic Mailbox",
            "address": "synthetic@example.invalid", "provider": "custom",
            "enabled": state != "disabled", "is_default": True,
            "imap": {"server": "imap.example.invalid", "port": 993, "ssl": True},
            "search": {"folder": "INBOX", "months_back": 3},
        }
        synthetic_config = {"email_accounts": [synthetic_account], "email": {}, "imap": {}, "search": {}, "ai_profiles": [], "ai": {}}
        restore_config = app_module.load_config_safe
        restore_credentials = credentials_module.has_auth_code
        app_module.load_config_safe = lambda: deepcopy(synthetic_config)
        credentials_module.has_auth_code = lambda _address: state != "missing-authorization"
    with tempfile.TemporaryDirectory(prefix="invoice-hub-ui-", ignore_cleanup_errors=True) as td:
        window = InvoiceReviewApp(Path(td) / "review.db")
        window.resize(*size)
        dialog = set_page(window, page)
        apply_state(window, page, state)
        validate_applied_state(window, page, state)
        window.show()
        # Pump several rounds so deferred baseline pipelines and layout
        # polish settle; grabbing after only two rounds captured transient
        # squeezed label geometry that a real first paint never shows.
        for _ in range(6):
            app.processEvents()
        if page == "review" and state == "long-text":
            # The native window may restore the empty-state stack while it is
            # being shown; re-apply the synthetic warning after that transition.
            apply_state(window, page, state)
            validate_applied_state(window, page, state)
            app.processEvents(); app.processEvents()
        target = dialog or window
        name = f"{page}__{state}__{size[0]}x{size[1]}__scale-{scale:g}.png"
        path = output / name
        if not target.grab().save(str(path)):
            raise RuntimeError(f"failed to write {path}")
        screen = QGuiApplication.primaryScreen()
        entry = {
            "file": str(path), "page": page, "state": state, "requested_size": list(size),
            "actual_window_size": [target.width(), target.height()],
            "requested_scale": scale,
            "device_pixel_ratio": screen.devicePixelRatio() if screen else None,
            "logical_dpi": screen.logicalDotsPerInch() if screen else None,
            "platform": os.name, "qt_platform": os.environ.get("QT_QPA_PLATFORM", "windows"),
            "mode": mode, "state_validation": "passed", "source_commit": source_commit,
            "generated_at_utc": QDateTime.currentDateTimeUtc().toString("yyyy-MM-ddTHH:mm:ssZ"),
        }
        if dialog:
            dialog.close()
            dialog.deleteLater()
        window.close()
        # Destroy the captured window instead of leaving it closed-but-alive:
        # closed windows keep app-level event filters and timers referencing
        # them, and a long capture matrix accumulates them until Qt/Python
        # wrapper teardown crashes. Mirrors the test-suite tearDown pattern.
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()
        gc.collect()
        if restore_config is not None:
            from scripts.invoice_fetch.gui import app as app_module
            from scripts.invoice_fetch import credentials as credentials_module
            app_module.load_config_safe = restore_config
            credentials_module.has_auth_code = restore_credentials
        return entry


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--page", choices=(*PAGES, "all"), action="append", default=[])
    parser.add_argument("--state", choices=STATES, default="normal")
    parser.add_argument("--mode", choices=("offscreen", "windows"), default="offscreen")
    parser.add_argument("--size", type=parse_size, action="append", default=[])
    parser.add_argument("--scale", type=float, action="append", default=[])
    parser.add_argument("--output", type=Path, default=ROOT / "runtime" / "ui-review")
    args = parser.parse_args()
    pages = list(PAGES if "all" in args.page else (args.page or PAGES))
    if args.state not in SUPPORTED_STATES[pages[0]] or any(args.state not in SUPPORTED_STATES[page] for page in pages):
        requested = ", ".join(sorted(SUPPORTED_STATES[pages[0]])) if len(pages) == 1 else "use one page when selecting a non-normal state"
        parser.error(f"Unsupported state '{args.state}' for selected page(s). Supported states: {requested}")
    sizes = args.size or [(1366, 768), (1920, 1080), (2560, 1440)]
    scales = args.scale or [1.0]
    if len(scales) != 1:
        parser.error("run once per --scale so Qt can apply it before QApplication starts")
    if args.mode == "offscreen":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    else:
        os.environ.pop("QT_QPA_PLATFORM", None)
    os.environ["QT_SCALE_FACTOR"] = str(scales[0])
    source_commit = __import__("subprocess").check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    output = args.output.resolve(); output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    entries = [capture_one(app, page, args.state, size, scale, output, args.mode, source_commit)
               for page in pages for size in sizes for scale in scales]
    manifest = output / f"matrix-{QDateTime.currentDateTimeUtc().toString('yyyyMMdd-hhmmss')}.json"
    manifest.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"captured {len(entries)} local-only screenshots to {output}")
    print(f"manifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
