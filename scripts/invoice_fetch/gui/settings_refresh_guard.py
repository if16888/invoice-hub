"""Lifecycle-safe coalescing guards for deferred UI refreshes."""

from __future__ import annotations

import weakref
from types import ModuleType

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid


_GUARD_STATES_ATTR = "_settings_refresh_guard_states"


def _is_valid_window(window) -> bool:
    if window is None:
        return False
    try:
        return bool(isValid(window))
    except RuntimeError:
        return False


def _pending_property_for(gate_property: str) -> str:
    """Return the companion flag used to advertise a pending trailing run."""
    suffix = "InFlight"
    if gate_property.endswith(suffix):
        return f"{gate_property[: -len(suffix)]}Pending"
    return f"{gate_property}Pending"


def _set_flag(window, property_name: str, value: bool) -> None:
    if not _is_valid_window(window):
        return
    try:
        window.setProperty(property_name, value)
    except RuntimeError:
        pass


def _property_bool(window, property_name: str) -> bool:
    if not _is_valid_window(window):
        return False
    try:
        return bool(window.property(property_name))
    except RuntimeError:
        return False


class _RefreshGateState:
    """Per-window coalescing state for one guarded refresh function."""

    __slots__ = ("pending", "pending_args", "pending_kwargs", "timer")

    def __init__(self) -> None:
        self.pending = False
        self.pending_args: tuple = ()
        self.pending_kwargs: dict = {}
        self.timer: QTimer | None = None


def _dispose_timer(state: _RefreshGateState) -> None:
    timer = state.timer
    state.timer = None
    if timer is None:
        return
    try:
        if isValid(timer):
            timer.stop()
            timer.deleteLater()
    except RuntimeError:
        pass


def _cleanup_guard_states(states: dict) -> None:
    """Stop every release timer owned by a window that is being destroyed."""
    for state in states.values():
        timer = state.timer
        state.timer = None
        state.pending = False
        state.pending_args = ()
        state.pending_kwargs = {}
        if timer is not None:
            try:
                if isValid(timer):
                    timer.stop()
            except RuntimeError:
                pass
    states.clear()


def _guard_state(window, gate_property: str) -> _RefreshGateState:
    states = getattr(window, _GUARD_STATES_ATTR, None)
    if states is None:
        states = {}
        try:
            setattr(window, _GUARD_STATES_ATTR, states)
            # Release timers are parented to the window so Qt tears them down
            # with their owner.  This callback clears Python-side references
            # immediately and stops any timer that is still alive during the
            # destruction sequence.
            window.destroyed.connect(
                lambda *_args, owned_states=states: _cleanup_guard_states(
                    owned_states
                )
            )
        except (RuntimeError, TypeError):
            # The window is already entering destruction; the caller's
            # validity checks still make the refresh a no-op.
            return _RefreshGateState()
    state = states.get(gate_property)
    if state is None:
        state = _RefreshGateState()
        states[gate_property] = state
    return state


def _clear_gate_state(
    window,
    gate_property: str,
    pending_property: str,
    state: _RefreshGateState | None = None,
) -> None:
    if state is None and window is not None:
        states = getattr(window, _GUARD_STATES_ATTR, None)
        if isinstance(states, dict):
            state = states.get(gate_property)
    if state is not None:
        _dispose_timer(state)
        state.pending = False
        state.pending_args = ()
        state.pending_kwargs = {}
    _set_flag(window, gate_property, False)
    _set_flag(window, pending_property, False)


def _schedule_release(
    window,
    state: _RefreshGateState,
    original,
    gate_property: str,
    pending_property: str,
) -> None:
    if not _is_valid_window(window) or bool(
        getattr(window, "_shutdown_requested", False)
    ):
        _clear_gate_state(window, gate_property, pending_property, state)
        return

    # Only one release timer may be armed per window/gate; replacing a stale
    # timer avoids duplicate trailing runs if the gate was reset externally.
    _dispose_timer(state)
    timer = QTimer(window)
    timer.setSingleShot(True)
    timer.setInterval(0)
    window_ref = weakref.ref(window)
    timer.timeout.connect(
        lambda: _on_release_timer(
            window_ref,
            state,
            original,
            gate_property,
            pending_property,
        )
    )
    state.timer = timer
    timer.start(0)


def _on_release_timer(
    window_ref: weakref.ReferenceType,
    state: _RefreshGateState,
    original,
    gate_property: str,
    pending_property: str,
) -> None:
    timer = state.timer
    state.timer = None
    if timer is not None:
        try:
            if isValid(timer):
                timer.deleteLater()
        except RuntimeError:
            pass

    window = window_ref()
    if not _is_valid_window(window):
        state.pending = False
        state.pending_args = ()
        state.pending_kwargs = {}
        return
    if bool(getattr(window, "_shutdown_requested", False)):
        _clear_gate_state(window, gate_property, pending_property, state)
        return
    if not state.pending:
        _set_flag(window, gate_property, False)
        _set_flag(window, pending_property, False)
        return

    # Consume the coalesced pending call and replay it once as the trailing
    # edge of this gate cycle.  Calls made while the replay runs are coalesced
    # into the next pending cycle instead of being silently dropped.
    args = state.pending_args
    kwargs = state.pending_kwargs
    state.pending = False
    state.pending_args = ()
    state.pending_kwargs = {}
    _set_flag(window, pending_property, False)
    _run_refresh(
        window,
        state,
        original,
        gate_property,
        pending_property,
        args,
        kwargs,
    )


def _run_refresh(
    window,
    state: _RefreshGateState,
    original,
    gate_property: str,
    pending_property: str,
    args: tuple,
    kwargs: dict,
) -> None:
    _set_flag(window, gate_property, True)
    _set_flag(window, pending_property, False)
    try:
        original(window, *args, **kwargs)
    except RuntimeError as exc:
        # A queued callback may run while Qt is destroying child widgets.
        # Treat deleted-object shutdown paths as a no-op while preserving
        # unrelated runtime errors.
        deleted = not _is_valid_window(window) or "deleted" in str(exc).lower()
        _clear_gate_state(window, gate_property, pending_property, state)
        if deleted:
            return
        raise
    except BaseException:
        _clear_gate_state(window, gate_property, pending_property, state)
        raise

    if not _is_valid_window(window) or bool(
        getattr(window, "_shutdown_requested", False)
    ):
        _clear_gate_state(window, gate_property, pending_property, state)
        return
    _schedule_release(
        window,
        state,
        original,
        gate_property,
        pending_property,
    )


def _install_function_guard(
    module: ModuleType,
    function_name: str,
    gate_property: str,
    pending_property: str | None = None,
) -> None:
    current = getattr(module, function_name)
    if bool(getattr(current, "_settings_lifecycle_guard", False)):
        return

    original = current
    pending_property = pending_property or _pending_property_for(gate_property)

    def guarded(window, *args, **kwargs) -> None:
        if not _is_valid_window(window):
            return
        # closeEvent marks the window as shutting down before child widgets are
        # destroyed.  A queued zero-delay refresh can therefore still receive a
        # valid Python/Qt window while its owned item views are already entering
        # teardown.  Once shutdown starts, UI refreshes have no useful work left
        # to do and must not touch that child tree.
        if bool(getattr(window, "_shutdown_requested", False)):
            _clear_gate_state(window, gate_property, pending_property)
            return
        if _property_bool(window, gate_property):
            state = _guard_state(window, gate_property)
            state.pending = True
            state.pending_args = args
            state.pending_kwargs = dict(kwargs)
            _set_flag(window, pending_property, True)
            return

        state = _guard_state(window, gate_property)
        _run_refresh(
            window,
            state,
            original,
            gate_property,
            pending_property,
            args,
            kwargs,
        )

    guarded._settings_lifecycle_guard = True
    guarded._settings_original_refresh = original
    guarded._settings_guarded_function = function_name
    guarded._settings_gate_property = gate_property
    guarded._settings_pending_property = pending_property
    setattr(module, function_name, guarded)


def install_settings_refresh_guard(page: QWidget | None) -> None:
    """Make existing zero-delay UI callbacks safe and coalesced.

    Existing signal lambdas resolve their module-level refresh functions only
    when they run. Replacing those functions after page migration protects
    callbacks that are already queued, without reconnecting anonymous signals.
    Multiple callbacks for one surface in the same event-loop turn collapse into
    one refresh.
    """
    if page is None or not isValid(page):
        return

    from . import review_layout
    from . import settings_common

    _install_function_guard(
        settings_common,
        "_normalize_ai",
        "settingsAiNormalizeInFlight",
    )
    _install_function_guard(
        settings_common,
        "_refresh_mailbox_visuals",
        "settingsMailboxRefreshInFlight",
    )
    _install_function_guard(
        review_layout,
        "_sync_seller_tooltips",
        "reviewSellerTooltipSyncInFlight",
    )
    _install_function_guard(
        settings_common,
        "_polish_mailbox_actions",
        "settingsMailboxActionsPolishInFlight",
    )
    _install_function_guard(
        settings_common,
        "_refresh_company_settings_page",
        "settingsCompanyProfileRefreshInFlight",
    )
    _install_function_guard(
        settings_common,
        "_fit_mailbox_status_wrapping",
        "settingsMailboxStatusWrapInFlight",
    )
    page.setProperty("settingsRefreshGuardInstalled", True)


__all__ = ["install_settings_refresh_guard"]
