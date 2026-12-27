# -*- coding: utf-8 -*-
"""Shared controller and embedded surface for mobile upload sessions."""

from io import BytesIO
import logging
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal, QThread, QTimer, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QComboBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from ..config import RUNTIME_DIR
from .performance_probe import emit_performance_event, performance_stage
from .ui_components import (
    AdaptiveStackedWidget,
    MiddleElidedTextLabel,
    WrappedTextLabel,
    make_badge,
    make_button,
)


_log = logging.getLogger("invoice_fetch.mobile_upload")


class _MobileUploadStartWorker(QObject):
    def __init__(self, runtime_dir: Path, db_path: Path, host: str | None):
        super().__init__()
        self.runtime_dir = runtime_dir
        self.db_path = db_path
        self.host = host
        self.result = None
        self.error = ""

    @Slot()
    def run(self):
        try:
            from ..mobile_upload import MobileUploadServer, enumerate_upload_hosts, log_upload_host_candidates

            # Starting the service is deliberately read-only with respect to
            # Windows Firewall. Any packaged/dev firewall mutation must come
            # from an explicit user action in the panel.
            options = enumerate_upload_hosts()
            log_upload_host_candidates(options)
            selected_option = next((option for option in options if option.host == self.host), None)
            if selected_option is None and self.host is None and options:
                selected_option = options[0]
            selected = self.host or (selected_option.host if selected_option else None)
            server = MobileUploadServer(
                runtime_dir=self.runtime_dir, db_path=self.db_path, host=selected,
                port=0, import_on_upload=True,
                interface_name=selected_option.interface_name if selected_option else "",
                network_priority=selected_option.priority if selected_option else 50,
                network_virtual=selected_option.is_virtual if selected_option else False,
            )
            session = server.start()
            server.run_local_self_check()
            self.result = (server, session, options)
        except Exception as exc:
            self.error = str(exc)
        finally:
            QThread.currentThread().quit()


class MobileUploadSessionController(QObject):
    starting = Signal()
    started = Signal(object)
    stats_changed = Signal(dict)
    upload_batch_started = Signal(dict)
    upload_batch_completed = Signal(dict)
    firewall_status_changed = Signal(object)
    firewall_action_finished = Signal(object)
    dev_firewall_status_changed = Signal(object)
    dev_firewall_action_finished = Signal(object)
    failed = Signal(str)
    stopped = Signal()
    session_expired = Signal()

    def __init__(self, db_path: Path, parent=None, runtime_dir: Path = RUNTIME_DIR, operation_gate=None):
        super().__init__(parent)
        self.db_path = Path(db_path)
        self.runtime_dir = Path(runtime_dir)
        self.operation_gate = operation_gate
        self._gate_acquired = False
        self._operation_name = "手机上传"
        self.server = None
        self.session = None
        self.host_options = []
        self._last_completed_upload_seq = 0
        self._active_upload_batch_id = ""
        self._starting = False
        self._stop_requested = False
        self._shutdown_in_progress = False
        self._session_expired_handled = False
        self._start_thread = None
        self._start_worker = None
        self.firewall_status = None
        self.dev_firewall_status = None
        self._dev_firewall_rule_active = False
        self._dev_firewall_rule_present = False
        self._dev_firewall_port = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh_status)

    def enumerate_hosts(self):
        from ..mobile_upload import enumerate_upload_hosts
        self.host_options = enumerate_upload_hosts()
        return self.host_options

    @property
    def is_starting(self) -> bool:
        return self._starting

    @property
    def is_shutting_down(self) -> bool:
        return self._shutdown_in_progress

    def start(self, host: str | None = None):
        if self.server is not None or self._starting:
            return self.session
        if self.operation_gate is not None:
            if not self.operation_gate.try_acquire(self._operation_name):
                busy = self.operation_gate.busy_reason() or "其他数据操作"
                self.failed.emit(f"{busy}正在运行，请完成后再试。")
                return None
            self._gate_acquired = True
        self._starting = True
        self._stop_requested = False
        self.starting.emit()
        thread = QThread(self)
        worker = _MobileUploadStartWorker(self.runtime_dir, self.db_path, host)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        thread.finished.connect(self._finish_start)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._start_thread = thread
        self._start_worker = worker
        try:
            thread.start()
        except Exception:
            self._starting = False
            self._release_operation_gate()
            raise
        return None

    @Slot()
    def _finish_start(self):
        worker = self._start_worker
        if worker is None:
            return
        if worker.error:
            self._start_failed(worker.error)
        elif worker.result is not None:
            self._start_succeeded(*worker.result)
        self._clear_start_worker()

    @Slot(object, object, list)
    def _start_succeeded(self, server, session, options):
        self._starting = False
        if self._stop_requested:
            server.stop()
            self._stop_requested = False
            self._release_operation_gate()
            self.stopped.emit()
            return
        self.server = server
        self.session = session
        self.host_options = list(options)
        self._last_completed_upload_seq = 0
        self._active_upload_batch_id = ""
        self._session_expired_handled = False
        self.refresh_firewall_status()
        self.timer.start()
        self.started.emit(session)

    @Slot(str)
    def _start_failed(self, message: str):
        self._starting = False
        self.server = None
        self.session = None
        self._release_operation_gate()
        self.failed.emit(message)
        if self._stop_requested:
            self._stop_requested = False
            self.stopped.emit()

    @Slot()
    def _clear_start_worker(self):
        self._start_thread = None
        self._start_worker = None

    def _release_operation_gate(self):
        if not self._gate_acquired or self.operation_gate is None:
            return
        self._gate_acquired = False
        try:
            self.operation_gate.release(self._operation_name)
        except RuntimeError:
            pass

    def set_public_host(self, host: str):
        if self.server is None:
            return None
        try:
            option = next((item for item in self.host_options if item.host == host), None)
            if option is not None:
                self.server.set_network_metadata(
                    interface_name=option.interface_name,
                    priority=option.priority,
                    is_virtual=option.is_virtual,
                )
            self.session = self.server.set_public_host(host)
            self.server.run_local_self_check()
            self.started.emit(self.session)
            return self.session
        except Exception as exc:
            self.failed.emit(str(exc))
            return None

    def refresh_firewall_status(self):
        from ..windows_firewall import (
            get_current_development_executable,
            get_current_invoicehub_executable,
            get_mobile_upload_dev_firewall_status,
            get_mobile_upload_firewall_status,
        )

        with performance_stage(
            "mobile_diagnostics",
            "firewall_formal_query",
            active=True,
            timeout_ms=8000,
        ):
            self.firewall_status = get_mobile_upload_firewall_status(
                get_current_invoicehub_executable()
            )
        self.firewall_status_changed.emit(self.firewall_status)

        current_port = self.session.port if self.session is not None else None
        with performance_stage(
            "mobile_diagnostics",
            "firewall_dev_query",
            active=current_port is not None,
            timeout_ms=8000,
        ):
            self.dev_firewall_status = get_mobile_upload_dev_firewall_status(
                get_current_development_executable(),
                current_port,
            )
        dev_data = self.dev_firewall_status.as_dict()
        self._dev_firewall_rule_present = dev_data.get("state") in {
            "rule_present", "rule_disabled", "unknown"
        }
        local_port = str(dev_data.get("local_port") or "").strip()
        self._dev_firewall_port = int(local_port) if local_port.isdigit() else None
        self._dev_firewall_rule_active = bool(
            self.session is not None
            and dev_data.get("state") == "rule_present"
            and self._dev_firewall_port == int(self.session.port)
        )
        self.dev_firewall_status_changed.emit(self.dev_firewall_status)
        return self.firewall_status

    def request_firewall_access(self):
        from ..windows_firewall import (
            get_current_invoicehub_executable,
            request_mobile_upload_firewall_access,
        )

        result = request_mobile_upload_firewall_access(
            get_current_invoicehub_executable()
        )
        self.firewall_status = result.status
        self.firewall_status_changed.emit(self.firewall_status)
        self.firewall_action_finished.emit(result)
        return result

    def refresh_status(self):
        if self.server is None:
            return
        status = dict(self.server.status())
        if self.firewall_status is not None:
            status["firewall"] = self.firewall_status.as_dict()
        if self.dev_firewall_status is not None:
            status["dev_firewall"] = self.dev_firewall_status.as_dict()
        status["dev_firewall_active"] = self._dev_firewall_rule_active
        status["dev_firewall_present"] = self._dev_firewall_rule_present
        status["dev_firewall_port"] = self._dev_firewall_port
        active_batch_id = str(status.get("active_upload_batch_id") or "")
        if active_batch_id and active_batch_id != self._active_upload_batch_id:
            self._active_upload_batch_id = active_batch_id
            self.upload_batch_started.emit({"batch_id": active_batch_id})
        self.stats_changed.emit(status)
        self._emit_completed_batches(status)
        if status.get("expired") and not self._session_expired_handled:
            self._session_expired_handled = True
            server = self.server
            self.server = None
            self.session = None
            self.timer.stop()
            if server is not None:
                server.stop()
                self._emit_completed_batches(server=server)
            self._release_operation_gate()
            self.session_expired.emit()
            return

    def _emit_completed_batches(self, status: dict | None = None, *, server=None) -> None:
        server = server or self.server
        if server is None:
            return
        snapshot = dict(
            status
            or (server.status() if hasattr(server, "status") else {})
        )
        completed_seq = int(snapshot.get("completed_upload_seq", 0) or 0)
        completed = list(server.drain_completed_upload_results())
        if not completed and completed_seq > self._last_completed_upload_seq:
            latest = snapshot.get("last_upload_result")
            if isinstance(latest, dict) and latest:
                completed = [dict(latest)]
        for result in completed:
            result_seq = int(result.get("result_seq", 0) or 0)
            if result_seq and result_seq <= self._last_completed_upload_seq:
                continue
            batch_id = str(result.get("batch_id") or "")
            _log.info(
                "[手机上传] gui batch completed emitted batch_id=%s",
                batch_id or "<missing>",
            )
            completed_at = result.get("_performance_t0_monotonic")
            if completed_at is None:
                completed_at = time.perf_counter()
            emit_performance_event("upload_complete", "T0_worker_done", outcome="success")
            # Keep the monotonic marker only on the GUI signal payload.  The
            # persisted/server result and public HTTP response remain unchanged.
            gui_result = dict(result)
            gui_result["_performance_t0_monotonic"] = completed_at
            self.upload_batch_completed.emit(gui_result)
            if result_seq:
                self._last_completed_upload_seq = result_seq
            else:
                self._last_completed_upload_seq += 1
        self._last_completed_upload_seq = max(
            self._last_completed_upload_seq,
            completed_seq,
        )
        if not snapshot.get("upload_in_progress"):
            self._active_upload_batch_id = ""

    def stop(self, *, refresh_firewall: bool = True):
        if self._starting:
            self._stop_requested = True
        # Stopping the service must never trigger UAC or mutate firewall state.
        if self.server is not None:
            server = self.server
            self._emit_completed_batches(server=server)
            with performance_stage(
                "shutdown",
                "mobile_server_stop",
                active=True,
                timeout_ms=2000,
            ):
                server.stop()
            self._emit_completed_batches(server=server)
        self.server = None
        self.session = None
        with performance_stage(
            "shutdown",
            "mobile_status_timer_stop",
            active=self.timer.isActive(),
            timeout_requested="none",
        ):
            self.timer.stop()
        self._release_operation_gate()
        if refresh_firewall:
            with performance_stage(
                "shutdown",
                "mobile_stop_firewall_refresh",
                active=True,
                timeout_ms=8000,
            ):
                self.refresh_firewall_status()
        self.stopped.emit()

    def request_dev_firewall_access(self):
        """Explicitly allow only the current source-run upload port."""
        if self.server is None or self.session is None:
            return None
        from ..windows_firewall import (
            get_current_development_executable,
            request_mobile_upload_dev_firewall_access,
        )

        current_port = int(self.session.port)
        result = request_mobile_upload_dev_firewall_access(
            get_current_development_executable(),
            current_port,
        )
        self.refresh_firewall_status()
        self.dev_firewall_action_finished.emit(result)
        return result

    def request_dev_firewall_cleanup(self):
        """Explicitly remove marker-owned dev rules after user confirmation."""
        from ..windows_firewall import (
            clear_mobile_upload_dev_firewall_access,
            get_current_development_executable,
        )

        result = clear_mobile_upload_dev_firewall_access(
            get_current_development_executable()
        )
        self.refresh_firewall_status()
        self.dev_firewall_action_finished.emit(result)
        return result

    def shutdown(self, timeout_ms: int = 5000):
        """Release the owned service before the application closes its DB."""
        self._shutdown_in_progress = True
        with performance_stage(
            "shutdown",
            "mobile_session_shutdown",
            session_exists=self.server is not None or self.session is not None,
            server_active=self.server is not None,
            starting=self.is_starting,
            timeout_ms=timeout_ms,
        ):
            self._stop_requested = True
            self.timer.stop()
            thread = self._start_thread
            if thread is not None and thread.isRunning():
                with performance_stage(
                    "shutdown",
                    "mobile_start_thread_wait",
                    active=True,
                    timeout_ms=timeout_ms,
                    worker_thread_name=thread.objectName() or thread.__class__.__name__,
                ):
                    if not thread.wait(timeout_ms):
                        return False
                QCoreApplication.processEvents()
            if not self.is_starting and self.server is None and self.session is None:
                self._stop_requested = False
                self._release_operation_gate()
                self.stopped.emit()
                self._remind_lingering_dev_firewall_rule()
                return True
            self.stop(refresh_firewall=False)
            thread = self._start_thread
            self._remind_lingering_dev_firewall_rule()
            return not (thread is not None and thread.isRunning()) and self.server is None and not self.timer.isActive()

    def _remind_lingering_dev_firewall_rule(self) -> None:
        """A dev-session rule outlives the service on purpose; say so at exit."""
        if not self._dev_firewall_rule_present:
            return
        _log.warning(
            "[手机上传] 开发测试防火墙规则仍在（TCP %s）；下次打开手机上传页可一键清理",
            self._dev_firewall_port if self._dev_firewall_port is not None else "?",
        )

    @staticmethod
    def qr_png(url: str) -> bytes:
        import qrcode
        image = qrcode.make(url)
        buf = BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()


class MobileUploadSessionPanel(QFrame):
    def __init__(self, controller: MobileUploadSessionController, parent=None):
        super().__init__(parent)
        self.setObjectName("MobileUploadSessionPanel")
        self.controller = controller
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.stack = AdaptiveStackedWidget(self)
        self.stack.currentChanged.connect(self.stack.updateGeometry)
        root.addWidget(self.stack, 0, Qt.AlignTop)
        self.idle_page = self._build_idle()
        self.starting_page = self._build_starting()
        self.active_page = self._build_active()
        self.error_page = self._build_error()
        self.stack.addWidget(self.idle_page)
        self.stack.addWidget(self.starting_page)
        self.stack.addWidget(self.active_page)
        self.stack.addWidget(self.error_page)
        self.stack.currentChanged.connect(self._sync_content_height)
        controller.starting.connect(self.show_starting)
        controller.started.connect(self._show_active)
        controller.stats_changed.connect(self._set_stats)
        controller.firewall_status_changed.connect(self._set_firewall_status)
        controller.firewall_action_finished.connect(self._firewall_action_finished)
        controller.dev_firewall_status_changed.connect(self._set_dev_firewall_status)
        controller.dev_firewall_action_finished.connect(self._dev_firewall_action_finished)
        controller.failed.connect(self._show_error)
        controller.stopped.connect(self.show_idle)
        controller.session_expired.connect(self._show_expired)
        # Do not synchronously query Windows Firewall while constructing the
        # hidden Imports page. The query shells out to PowerShell and can take
        # several seconds on real Windows machines. Firewall status becomes
        # authoritative when the user explicitly starts mobile upload.

    def _build_idle(self):
        page = QWidget(self)
        layout = QVBoxLayout(page); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(10)
        surface = QFrame(page)
        surface.setObjectName("MobilePrepSurface")
        surface_layout = QVBoxLayout(surface)
        surface_layout.setContentsMargins(16, 14, 16, 14)
        surface_layout.setSpacing(7)
        title = QLabel("连接准备", surface)
        title.setObjectName("MobilePrepHeading")
        desc = QLabel(
            "从手机上传发票原件、行程单或证明材料。\n"
            "手机和电脑需要连接同一局域网。",
            surface,
        )
        desc.setObjectName("MobilePrepBody")
        desc.setWordWrap(True)
        self.lbl_idle_network = QLabel(
            "网络：局域网 · 自动检测\n支持：PDF / OFD / PNG / JPG / JPEG / HEIC\n上传后：自动进入审核队列"
        )
        self.lbl_idle_network.setObjectName("MobilePrepMeta")
        self.lbl_idle_network.setWordWrap(True)
        self.lbl_idle_firewall = QLabel("Windows 防火墙：启动手机上传后检查")
        self.lbl_idle_firewall.setObjectName("MobilePrepMeta")
        self.lbl_idle_firewall.setWordWrap(True)
        surface_layout.addWidget(title)
        surface_layout.addWidget(desc)
        surface_layout.addWidget(self.lbl_idle_network)
        surface_layout.addWidget(self.lbl_idle_firewall)
        self.lbl_idle_notice = WrappedTextLabel("")
        self.lbl_idle_notice.setObjectName("MobilePrepSafety")
        self.lbl_idle_notice.hide()
        self.lbl_idle_safety = QLabel(
            "服务仅在本机局域网开启，原件经明文 HTTP 传输；"
            "请仅在受信任网络使用，用完请停止服务。",
            surface,
        )
        self.lbl_idle_safety.setObjectName("MobilePrepSafety")
        self.lbl_idle_safety.setWordWrap(True)
        surface_layout.addWidget(self.lbl_idle_notice)
        surface_layout.addWidget(self.lbl_idle_safety)
        self.btn_idle_network_diagnosis = make_button("手机连接排查", variant="ghost")
        self.btn_idle_network_diagnosis.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.btn_idle_network_diagnosis.clicked.connect(self._show_network_diagnosis)
        self.btn_idle_firewall_authorize = make_button("允许手机访问", variant="secondary")
        self.btn_idle_firewall_authorize.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.btn_idle_firewall_authorize.clicked.connect(self._request_firewall_access)
        self.btn_idle_dev_firewall_cleanup = make_button("清理开发测试授权", variant="secondary")
        self.btn_idle_dev_firewall_cleanup.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.btn_idle_dev_firewall_cleanup.clicked.connect(self._request_dev_firewall_cleanup)
        self.btn_idle_dev_firewall_cleanup.setVisible(False)
        self.btn_start = make_button("启动手机上传", variant="primary")
        self.btn_start.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.btn_start.clicked.connect(lambda _checked=False: self.controller.start())
        layout.addWidget(surface)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addWidget(self.btn_start)
        actions.addWidget(self.btn_idle_firewall_authorize)
        actions.addWidget(self.btn_idle_dev_firewall_cleanup)
        actions.addWidget(self.btn_idle_network_diagnosis)
        actions.addStretch(1)
        layout.addLayout(actions)
        layout.addStretch(1)
        return page

    def _build_starting(self):
        page = QWidget(self)
        layout = QVBoxLayout(page); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(8)
        title = QLabel("正在启动手机上传…"); title.setProperty("class", "SectionTitle")
        description = QLabel("正在检测局域网并创建临时上传地址")
        description.setProperty("class", "SectionHint")
        layout.addWidget(title); layout.addWidget(description); layout.addStretch(1)
        return page

    def _build_active(self):
        page = QWidget(self)
        page.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(page); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(10)
        header = QHBoxLayout(); title = QLabel("手机扫码上传"); title.setProperty("class", "SectionTitle")
        self.status_badge = make_badge("运行中", "success")
        header.addWidget(title); header.addWidget(self.status_badge); header.addStretch(1)
        body = QBoxLayout(QBoxLayout.LeftToRight); body.setSpacing(16)
        self._active_body_layout = body

        qr_column = QVBoxLayout()
        qr_column.setContentsMargins(0, 0, 0, 0)
        qr_column.setSpacing(8)
        self.lbl_qr = QLabel(); self.lbl_qr.setObjectName("MobileUploadQr")
        self.lbl_qr.setAlignment(Qt.AlignCenter); self.lbl_qr.setFixedSize(220, 220)
        self.btn_copy_url = make_button("复制链接", variant="secondary")
        self.btn_copy_url.clicked.connect(self._copy_url)
        qr_column.addWidget(self.lbl_qr, 0, Qt.AlignHCenter | Qt.AlignTop)

        details = QWidget(); details.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(8)
        connection_title = QLabel("连接状态")
        connection_title.setProperty("class", "SectionTitle")
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(7)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self._active_details = details
        self._active_details_form = form
        self.txt_url = MiddleElidedTextLabel("—", page)
        self.txt_url.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.txt_url.setToolTip("")
        qr_column.addWidget(self.txt_url)
        qr_column.addStretch(1)
        self.combo_upload_host = QComboBox(); self.combo_upload_host.activated.connect(self._host_changed)
        self.combo_upload_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.lbl_service_address = self._responsive_label("—")
        self.lbl_service_address.setVisible(False)
        self.lbl_network_interface = self._responsive_label("—")
        self.lbl_service_state = self._responsive_label("运行中")
        self.lbl_service_state.setVisible(False)
        self.lbl_local_self_check = self._responsive_label("检查中")
        self.lbl_lan_client_access = self._responsive_label("尚未确认")
        self.lbl_last_access = self._responsive_label("—")
        self.lbl_lan_access_hint = WrappedTextLabel(
            "仅在受信任的局域网使用；原件经明文 HTTP 传输，用完请点击“停止服务”"
        )
        self.lbl_lan_access_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_lan_access_hint.setWordWrap(True)
        self.lbl_firewall_state = self._responsive_label("检查中")
        self.lbl_firewall_hint = WrappedTextLabel("")
        self.lbl_firewall_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_firewall_hint.setWordWrap(True)
        self.btn_firewall_authorize = make_button("允许手机访问", variant="secondary")
        self.btn_firewall_authorize.clicked.connect(self._request_firewall_access)
        self.btn_dev_firewall = make_button("允许本次访问", variant="secondary")
        self.btn_dev_firewall.clicked.connect(self._request_dev_firewall_access)
        self.btn_dev_firewall_cleanup = make_button("清理开发测试授权", variant="secondary")
        self.btn_dev_firewall_cleanup.clicked.connect(self._request_dev_firewall_cleanup)
        self.btn_dev_firewall_cleanup.setVisible(False)
        firewall_details = QWidget(details)
        self._firewall_details = firewall_details
        firewall_layout = QVBoxLayout(firewall_details)
        firewall_layout.setContentsMargins(0, 0, 0, 0)
        firewall_layout.setSpacing(4)
        firewall_layout.addWidget(self.lbl_firewall_state)
        firewall_layout.addWidget(self.lbl_firewall_hint)
        firewall_layout.addWidget(self.btn_firewall_authorize, 0, Qt.AlignLeft)
        firewall_layout.addWidget(self.btn_dev_firewall, 0, Qt.AlignLeft)
        self.lbl_stats = self._responsive_label("接收 0 · 新增 0 · 重复 0 · 失败 0")
        self.btn_active_network_diagnosis = make_button("手机连接排查", variant="ghost")
        self.btn_active_network_diagnosis.clicked.connect(self._show_network_diagnosis)
        form.addRow("当前网络", self.lbl_network_interface)
        form.addRow("手机连接", self.lbl_lan_client_access)
        form.addRow("最近访问", self.lbl_last_access)
        form.addRow("本次上传", self.lbl_stats)
        form.addRow("本机访问", self.lbl_local_self_check)
        form.addRow("Windows 防火墙", firewall_details)
        form.addRow("切换网络", self.combo_upload_host)
        details_layout.addWidget(connection_title)
        details_layout.addLayout(form)

        self._active_tech_toggle = QToolButton(details)
        self._active_tech_toggle.setText("连接详情  ＋")
        self._active_tech_toggle.setCheckable(True)
        self._active_tech_toggle.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self._active_tech_toggle.setAutoRaise(True)
        self._active_tech_toggle.toggled.connect(self._toggle_technical_details)
        self._active_tech_details = QWidget(details)
        tech_form = QFormLayout(self._active_tech_details)
        tech_form.setContentsMargins(8, 0, 0, 0)
        tech_form.setHorizontalSpacing(12)
        tech_form.setVerticalSpacing(4)
        self.lbl_tech_bind = self._responsive_label("—")
        self.lbl_tech_public = self._responsive_label("—")
        self.lbl_tech_priority = self._responsive_label("—")
        self.lbl_tech_virtual = self._responsive_label("—")
        self.lbl_tech_local_self_check = self._responsive_label("—")
        self.lbl_tech_firewall = self._responsive_label("—")
        tech_form.addRow("绑定地址", self.lbl_tech_bind)
        tech_form.addRow("公开地址", self.lbl_tech_public)
        tech_form.addRow("网络优先级", self.lbl_tech_priority)
        tech_form.addRow("虚拟接口", self.lbl_tech_virtual)
        tech_form.addRow("本机检查原始状态", self.lbl_tech_local_self_check)
        tech_form.addRow("防火墙原始状态", self.lbl_tech_firewall)
        tech_form.addRow("清理授权", self.btn_dev_firewall_cleanup)
        self._active_tech_details.setVisible(False)
        details_layout.addWidget(self._active_tech_toggle, 0, Qt.AlignLeft)
        details_layout.addWidget(self._active_tech_details)
        details_layout.addStretch(1)

        self._active_details_scroll = None
        body.addLayout(qr_column, 0)
        body.addWidget(details, 1)
        footer = QBoxLayout(QBoxLayout.LeftToRight)
        self._active_footer_layout = footer
        self.btn_change_network = make_button("更换网络", variant="ghost"); self.btn_change_network.clicked.connect(self._choose_network)
        self.btn_stop = make_button("停止服务", variant="secondary"); self.btn_stop.setProperty("danger", True); self.btn_stop.clicked.connect(self.controller.stop)
        footer.addWidget(self.lbl_lan_access_hint, 1)
        footer.addWidget(self.btn_active_network_diagnosis, 0)
        footer.addWidget(self.btn_copy_url, 0)
        footer.addWidget(self.btn_change_network, 0)
        footer.addWidget(self.btn_stop, 0)
        layout.addLayout(header); layout.addLayout(body, 1); layout.addLayout(footer)
        return page

    def _build_error(self):
        page = QWidget(self)
        layout = QVBoxLayout(page); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(8)
        title = QLabel("无法启动手机上传"); title.setProperty("class", "SectionTitle")
        self.lbl_error = QLabel("未找到可用网络，或端口启动失败")
        self.lbl_error.setWordWrap(True); self.lbl_error.setProperty("class", "SectionHint")
        actions = QHBoxLayout()
        self.btn_retry = make_button("重试", variant="primary")
        self.btn_retry.clicked.connect(lambda _checked=False: self.controller.start())
        self.btn_network_settings = make_button("网络设置", variant="secondary")
        self.btn_network_settings.clicked.connect(self.show_idle)
        self.btn_error_network_diagnosis = make_button("手机连接排查", variant="secondary")
        self.btn_error_network_diagnosis.clicked.connect(self._show_network_diagnosis)
        actions.addWidget(self.btn_error_network_diagnosis)
        actions.addWidget(self.btn_retry); actions.addWidget(self.btn_network_settings); actions.addStretch(1)
        layout.addWidget(title); layout.addWidget(self.lbl_error); layout.addLayout(actions); layout.addStretch(1)
        return page

    def show_idle(self):
        self.btn_start.setEnabled(True)
        self.btn_start.setText("启动手机上传")
        self.lbl_idle_notice.hide()
        self.btn_dev_firewall.setVisible(False)
        self.stack.setCurrentWidget(self.idle_page)
        if not self.controller.is_shutting_down:
            self.controller.refresh_firewall_status()
        self._apply_import_workspace_hint()

    def _show_expired(self):
        self.btn_start.setEnabled(True)
        self.btn_start.setText("重新生成二维码")
        self.lbl_idle_notice.setText(
            "二维码已过期，上传服务已自动停止。请重新生成二维码后再扫码。"
        )
        self.lbl_idle_notice.show()
        self.stack.setCurrentWidget(self.idle_page)
        if not self.controller.is_shutting_down:
            self.controller.refresh_firewall_status()
        self._apply_import_workspace_hint()

    def show_starting(self):
        self.btn_start.setEnabled(False)
        self.stack.setCurrentWidget(self.starting_page)
        self._apply_import_workspace_hint()

    def _show_active(self, session):
        self._mobile_connection_confirmed = False
        self._active_tech_toggle.setChecked(False)
        self.combo_upload_host.blockSignals(True); self.combo_upload_host.clear()
        for option in self.controller.host_options:
            self.combo_upload_host.addItem(option.label, option.host)
        selected_index = self.combo_upload_host.findData(session.host)
        if selected_index >= 0:
            self.combo_upload_host.setCurrentIndex(selected_index)
        self.combo_upload_host.blockSignals(False)
        self.txt_url.set_value(session.upload_url)
        self.txt_url.setToolTip(session.upload_url)
        self.lbl_service_address.setText(f"bind 0.0.0.0:{session.port}\npublic {session.host}:{session.port}")
        self.lbl_tech_bind.setText(f"0.0.0.0:{session.port}")
        self.lbl_tech_public.setText(f"{session.host}:{session.port}")
        self.lbl_service_state.setText("运行中")
        try:
            pixmap = QPixmap(); pixmap.loadFromData(self.controller.qr_png(session.upload_url), "PNG")
            self.lbl_qr.setPixmap(pixmap.scaled(220, 220, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except Exception:
            self.lbl_qr.setText("二维码不可用\n请复制上传链接")
        self.stack.setCurrentWidget(self.active_page)
        self._apply_responsive_layout()
        self._apply_import_workspace_hint()
        self.controller.refresh_firewall_status()
        if self.controller.server is not None:
            self._set_stats(self.controller.server.status())

    def _set_stats(self, stats):
        latest = stats.get("last_upload_result")
        current = latest if isinstance(latest, dict) and latest else stats
        if stats.get("upload_in_progress"):
            self.lbl_stats.setText("正在处理本批上传…")
        else:
            imported = current.get("imported", {})
            imported_stats = imported if isinstance(imported, dict) else {}
            duplicate_total = int(current.get("upload_duplicate", current.get("duplicate", 0)) or 0) + int(
                current.get("business_duplicate", imported_stats.get("duplicates", 0)) or 0
            )
            failed_total = int(current.get("upload_failed", current.get("failed", 0)) or 0) + int(
                current.get("import_failed", imported_stats.get("failed", 0)) or 0
            )
            self.lbl_stats.setText("接收 {received} · 新增 {created} · 重复 {duplicate} · 失败 {failed}".format(
                received=current.get("received", current.get("accepted", 0)),
                created=current.get("created", imported_stats.get("added", current.get("imported", 0))),
                duplicate=duplicate_total,
                failed=failed_total,
            ))
        interface = str(stats.get("interface_name") or "").strip()
        host = str(stats.get("public_host") or "").strip()
        self.lbl_network_interface.setText(
            f"{interface or '网络接口'} · {host}" if host else (interface or "自动检测")
        )
        self.lbl_local_self_check.setText({
            "pass": "正常",
            "fail": "失败",
            "pending": "检查中",
        }.get(str(stats.get("local_self_check") or "pending"), "检查中"))
        confirmed = bool(stats.get("lan_client_access_confirmed"))
        self._mobile_connection_confirmed = confirmed
        self._mobile_local_check_failed = stats.get("local_self_check") == "fail"
        self.lbl_lan_client_access.setText("已确认" if confirmed else "尚未确认")
        last_access = str(stats.get("last_lan_client_access_at") or "").strip()
        self.lbl_last_access.setText(last_access[11:19] if len(last_access) >= 19 else (last_access or "—"))
        self.lbl_service_state.setText("运行中" if stats.get("active", True) else "已停止")
        self.lbl_tech_bind.setText(
            f"{stats.get('bind_host') or '—'}:{self.controller.session.port}"
            if self.controller.session is not None else "—"
        )
        self.lbl_tech_public.setText(
            f"{host}:{self.controller.session.port}"
            if host and self.controller.session is not None else "—"
        )
        self.lbl_tech_priority.setText(str(stats.get("network_priority", "—")))
        self.lbl_tech_virtual.setText("是" if stats.get("network_virtual") else "否")
        self.lbl_tech_local_self_check.setText(str(stats.get("local_self_check") or "pending"))
        firewall = stats.get("firewall")
        if isinstance(firewall, dict):
            self._set_firewall_status(firewall)
            self.lbl_tech_firewall.setText(str(firewall.get("state") or "unknown"))
        dev_firewall = stats.get("dev_firewall")
        if isinstance(dev_firewall, dict):
            self._set_dev_firewall_status(dev_firewall)
        self._sync_connection_details()

    def _show_error(self, message):
        self.btn_start.setEnabled(True)
        self.btn_dev_firewall.setVisible(False)
        self.lbl_error.setText(message or "未找到可用网络，或端口启动失败")
        self.stack.setCurrentWidget(self.error_page)
        self._apply_import_workspace_hint()

    def _copy_url(self):
        QApplication.clipboard().setText(self.txt_url.text())

    def _show_network_diagnosis(self):
        status = {}
        server = getattr(self.controller, "server", None)
        if server is not None:
            try:
                status = dict(server.status() or {})
            except Exception:
                status = {}
        active = bool(status.get("active", server is not None))
        self_check = str(status.get("local_self_check") or "pending")
        phone_reached = bool(status.get("lan_client_access_confirmed"))
        firewall = getattr(self.controller, "firewall_status", None)
        firewall_data = firewall.as_dict() if hasattr(firewall, "as_dict") else dict(firewall or {})
        firewall_state = str(firewall_data.get("state") or "unknown")
        interface = str(status.get("interface_name") or "未启动或未检测")
        host = str(status.get("public_host") or "")
        selected_network = f"{interface} · {host}" if host else interface

        if not active:
            summary = "手机上传服务尚未启动，电脑端探针也还未运行。"
        elif self_check == "pass" and phone_reached:
            summary = "电脑端探针正常，且已收到手机访问；AP 隔离不是当前连接阻塞点。"
        elif self_check == "pass":
            summary = "电脑端探针正常，但尚未收到手机访问。电脑无法仅凭本机检查区分 AP 隔离、防火墙或 Wi-Fi 网络隔离。"
        elif self_check == "fail":
            summary = "电脑端本机探针未通过；先检查服务状态与 Windows 防火墙，再让手机重新扫码。"
        else:
            summary = "电脑端探针状态尚未确认；启动服务后再检查手机访问情况。"

        firewall_summary = {
            "rule_present": "已允许专用网络访问",
            "rule_missing": "尚未允许专用网络访问",
            "rule_disabled": "专用网络防火墙规则已禁用",
            "non_windows": "当前系统未提供 Windows 防火墙状态",
        }.get(firewall_state, "防火墙状态尚未确认")
        details = (
            f"当前网络：{selected_network}\n"
            f"电脑本机探针：{ {'pass': '正常', 'fail': '失败'}.get(self_check, '未运行') }\n"
            f"手机访问电脑：{'已收到访问' if phone_reached else '尚未收到访问'}\n"
            f"Windows 防火墙：{firewall_summary}\n\n"
            "排查顺序：\n"
            "1. 确认手机与电脑连接到可互通的同一 Wi-Fi，避开访客网络；在上传面板的“切换网络”中选择 Wi-Fi 网卡并重新生成二维码。\n"
            "2. 如果电脑本机探针正常、手机仍无法打开链接，常见原因是路由器开启 AP/客户端隔离，或网络阻止设备互访。\n"
            "3. 可让电脑连接手机个人热点后重新启动上传；若仍失败，再检查 Windows 网络是否为专用网络及防火墙访问授权。\n"
            "4. 无法切换网络时，可将票据从微信保存到手机，再用微信文件传输助手传到电脑并拖入 Invoice Hub。"
        )
        box = QMessageBox(QMessageBox.Information, "手机连接排查", summary, QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.setDetailedText(details)
        box.exec()

    def _host_changed(self, _index: int = -1):
        host = self.combo_upload_host.currentData()
        if host: self.controller.set_public_host(str(host))

    @staticmethod
    def _responsive_label(text: str) -> QLabel:
        label = WrappedTextLabel(text)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        return label

    def _set_firewall_status(self, status):
        data = status.as_dict() if hasattr(status, "as_dict") else dict(status or {})
        state = str(data.get("state") or "unknown")
        development_mode = bool(data.get("development_mode"))
        if state == "rule_present":
            summary = "已允许 · 仅私人网络"
            hint = "手机仍无法连接时，请使用“手机连接排查”"
            button_visible = False
        elif state in {"rule_missing", "rule_disabled"}:
            summary = "未授权"
            hint = "点击“允许手机访问”，仅对当前程序的私人网络开放"
            button_visible = True
        elif state == "supported" and development_mode:
            summary = "本次访问尚未允许"
            hint = "启动服务后，可仅为本次端口授权"
            button_visible = False
        elif state == "non_windows":
            summary = "当前系统不支持"
            hint = "请在 Windows 正式构建中验证局域网访问"
            button_visible = False
        else:
            summary = "无法确认"
            hint = "可重试授权，或使用“手机连接排查”"
            button_visible = True
        self._firewall_status = status
        self.lbl_idle_firewall.setText(f"Windows 防火墙：{summary}")
        self.btn_idle_firewall_authorize.setVisible(button_visible)
        self.btn_idle_firewall_authorize.setEnabled(button_visible)
        if hasattr(self, "lbl_firewall_state"):
            self.lbl_firewall_state.setText(summary)
            self.lbl_firewall_hint.setText(hint)
            self.btn_firewall_authorize.setVisible(button_visible)
            self.btn_firewall_authorize.setEnabled(button_visible)
            self._update_dev_firewall_buttons()
            self._sync_connection_details()

    def _set_dev_firewall_status(self, status):
        self._dev_firewall_status = status
        data = status.as_dict() if hasattr(status, "as_dict") else dict(status or {})
        state = str(data.get("state") or "unknown")
        development_mode = bool(data.get("development_mode"))
        local_port = str(data.get("local_port") or "").strip()
        current_port = str(self.controller.session.port) if self.controller.session is not None else ""
        current_rule = state == "rule_present" and local_port and local_port == current_port
        rule_present = state in {"rule_present", "rule_disabled", "unknown"}

        if development_mode and state == "rule_present":
            if current_rule:
                summary = "本次访问已允许"
                hint = f"仅当前 Python、Private 网络和当前端口（TCP {local_port}）生效。停止服务不会自动修改防火墙。"
            elif current_port:
                summary = "本次访问尚未允许"
                hint = f"检测到上次开发测试端口（TCP {local_port}）。点击“允许本次访问”将自动更新为当前端口。"
            else:
                summary = "开发测试授权仍在"
                hint = f"上次开发测试授权（TCP {local_port}）仍然存在，未随服务停止自动移除。点击“清理开发测试授权”可移除。"
            if hasattr(self, "lbl_firewall_state"):
                self.lbl_firewall_state.setText(summary)
                self.lbl_firewall_hint.setText(hint)
            self.lbl_idle_firewall.setText(f"Windows 防火墙：{summary}（TCP {local_port}）" if local_port else f"Windows 防火墙：{summary}")
        elif development_mode and state == "rule_disabled":
            if hasattr(self, "lbl_firewall_state"):
                self.lbl_firewall_state.setText("本次访问尚未允许")
                self.lbl_firewall_hint.setText("开发测试规则处于禁用状态。点击“允许本次访问”将重新启用并更新为当前端口")
            self.lbl_idle_firewall.setText("Windows 防火墙：本次访问尚未允许")
        elif development_mode and state == "rule_missing":
            if hasattr(self, "lbl_firewall_state"):
                self.lbl_firewall_state.setText("本次访问尚未允许")
                self.lbl_firewall_hint.setText("点击“允许本次访问”，仅开放当前端口")
            self.lbl_idle_firewall.setText("Windows 防火墙：本次访问尚未允许")
        elif development_mode and state == "unknown":
            if hasattr(self, "lbl_firewall_state"):
                self.lbl_firewall_state.setText("本次访问尚未允许")
                self.lbl_firewall_hint.setText(data.get("reason") or "无法确认开发测试授权状态")
            self.lbl_idle_firewall.setText("Windows 防火墙：本次访问尚未允许")
        self.btn_idle_dev_firewall_cleanup.setVisible(development_mode and rule_present)
        self._update_dev_firewall_buttons()
        self._sync_connection_details()

    def _firewall_action_finished(self, result):
        self._set_firewall_status(result.status)
        if not result.success and hasattr(self, "lbl_firewall_hint"):
            self._active_tech_toggle.setChecked(True)
            self.lbl_firewall_hint.setText(
                "未授权。你仍可使用本地导入或邮箱扫描。"
                if result.message
                else "未授权。"
            )

    def _dev_firewall_action_finished(self, result):
        if result is None:
            return
        if hasattr(self, "lbl_firewall_hint") and result.message:
            self.lbl_firewall_hint.setText(result.message)
        self._update_dev_firewall_buttons()

    def _update_dev_firewall_buttons(self):
        if not hasattr(self, "btn_dev_firewall"):
            return
        formal_status = getattr(self, "_firewall_status", None)
        formal_data = formal_status.as_dict() if hasattr(formal_status, "as_dict") else dict(formal_status or {})
        development_mode = bool(formal_data.get("development_mode"))
        dev_status = getattr(self, "_dev_firewall_status", None)
        dev_data = dev_status.as_dict() if hasattr(dev_status, "as_dict") else dict(dev_status or {})
        dev_state = str(dev_data.get("state") or "rule_missing")
        local_port = str(dev_data.get("local_port") or "").strip()
        server_ready = self.controller.server is not None and self.controller.session is not None
        current_port = str(self.controller.session.port) if self.controller.session is not None else ""
        current_rule = dev_state == "rule_present" and local_port and local_port == current_port

        visible = development_mode and server_ready
        self.btn_dev_firewall.setVisible(visible)
        self.btn_dev_firewall.setEnabled(visible and not current_rule)
        self.btn_dev_firewall.setText(
            "本次访问已允许" if current_rule else "允许本次访问"
        )
        cleanup_visible = development_mode and dev_state in {"rule_present", "rule_disabled", "unknown"}
        self.btn_dev_firewall_cleanup.setVisible(cleanup_visible)
        self.btn_idle_dev_firewall_cleanup.setVisible(development_mode and cleanup_visible)

    def _request_firewall_access(self):
        status = getattr(self, "_firewall_status", None)
        data = status.as_dict() if hasattr(status, "as_dict") else dict(status or {})
        if data.get("development_mode") or data.get("state") in {"non_windows", "rule_present"}:
            return
        answer = QMessageBox.question(
            self,
            "允许手机访问",
            "将请求 Windows 管理员授权，创建仅对正式 InvoiceHub.exe、Private 网络、TCP 入站生效的规则。\n"
            "不会开放 Public 网络。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self.lbl_firewall_hint.setText("未授权。你仍可使用本地导入或邮箱扫描")
            self.lbl_idle_firewall.setText("Windows 防火墙：未授权")
            return
        self.btn_idle_firewall_authorize.setEnabled(False)
        self.btn_firewall_authorize.setEnabled(False)
        self.lbl_firewall_hint.setText("正在请求 Windows 授权…")
        self.controller.request_firewall_access()

    def _request_dev_firewall_access(self):
        if self.controller.server is None or self.controller.session is None:
            return
        dev_status = getattr(self, "_dev_firewall_status", None)
        dev_data = dev_status.as_dict() if hasattr(dev_status, "as_dict") else dict(dev_status or {})
        local_port = str(dev_data.get("local_port") or "").strip()
        current_port = str(self.controller.session.port)
        stale_note = f"（并将替换上次开发测试的端口 TCP {local_port}）" if local_port and local_port != current_port else ""

        answer = QMessageBox.question(
            self,
            "允许本次访问",
            f"将请求 Windows 管理员授权，仅允许当前开发解释器访问本次手机上传端口 "
            f"TCP {current_port}{stale_note}。\n停止服务不会自动修改防火墙。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        self.btn_dev_firewall.setEnabled(False)
        self.lbl_firewall_hint.setText("正在请求本次访问授权…")
        self.controller.request_dev_firewall_access()

    def _request_dev_firewall_cleanup(self):
        status = getattr(self, "_dev_firewall_status", None)
        data = status.as_dict() if hasattr(status, "as_dict") else dict(status or {})
        if str(data.get("state") or "rule_missing") == "rule_missing":
            return
        answer = QMessageBox.question(
            self,
            "清理开发测试授权",
            "将请求 Windows 管理员授权，仅删除 Invoice Hub 标记且属于当前开发解释器的开发测试规则。是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.btn_dev_firewall_cleanup.setEnabled(False)
        self.btn_idle_dev_firewall_cleanup.setEnabled(False)
        if hasattr(self, "lbl_firewall_hint"):
            self.lbl_firewall_hint.setText("正在清理开发测试授权…")
        self.controller.request_dev_firewall_cleanup()
        self.btn_dev_firewall_cleanup.setEnabled(True)
        self.btn_idle_dev_firewall_cleanup.setEnabled(True)

    def _toggle_technical_details(self, expanded: bool):
        self._active_tech_details.setVisible(expanded)
        self._sync_connection_details()

    def _choose_network(self):
        self._active_tech_toggle.setChecked(True)
        self.combo_upload_host.showPopup()

    def _sync_connection_details(self):
        expanded = self._active_tech_toggle.isChecked()
        raw = getattr(self, "_firewall_status", None)
        state = raw.as_dict() if hasattr(raw, "as_dict") else dict(raw or {})
        confirmed = getattr(self, "_mobile_connection_confirmed", False)
        needs_action = not confirmed and state.get("state") in {"rule_missing", "rule_disabled"}
        form = self._active_details_form
        form.setRowVisible(self.lbl_local_self_check, expanded or getattr(self, "_mobile_local_check_failed", False))
        form.setRowVisible(self._firewall_details, expanded or needs_action)
        form.setRowVisible(self.combo_upload_host, expanded)
        suffix = "（访问权限待确认）" if not confirmed and state.get("state") == "unknown" else ""
        self._active_tech_toggle.setText(f"连接详情{suffix}  {'－' if expanded else '＋'}")

    def _apply_import_workspace_hint(self):
        parent = self.window()
        apply_layout = getattr(parent, "_apply_import_workspace_layout", None)
        if callable(apply_layout):
            apply_layout()
            QTimer.singleShot(0, apply_layout)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_responsive_layout()
        self._sync_content_height()

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest:
            self._sync_content_height()
        return handled

    def _sync_content_height(self, *_args):
        if not hasattr(self, 'stack') or self.stack.currentWidget() is None:
            return
        page = self.stack.currentWidget()
        if page is getattr(self, 'active_page', None):
            height = 16777215
        else:
            # QStackedLayout still aggregates hidden pages for height-for-width
            # even when the widget's sizeHint only describes the current page.
            natural = page.heightForWidth(max(1, self.width())) if page.hasHeightForWidth() else -1
            height = max(page.minimumSizeHint().height(), natural if natural >= 0 else page.sizeHint().height())
            margins = self.layout().contentsMargins()
            height += margins.top() + margins.bottom() + 2 * self.frameWidth()
        if self.maximumHeight() != height:
            self.setMaximumHeight(height)

    def _apply_responsive_layout(self):
        if not hasattr(self, "_active_body_layout"):
            return
        narrow = self.width() < 720
        self._active_body_layout.setDirection(
            QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        )
        self._active_footer_layout.setDirection(
            QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        )
        self._active_details_form.setRowWrapPolicy(
            QFormLayout.WrapAllRows if narrow else QFormLayout.WrapLongRows
        )
        self.lbl_qr.setAlignment(Qt.AlignCenter)
