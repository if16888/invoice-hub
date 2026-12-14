# -*- coding: utf-8 -*-
"""Keyboard shortcut tables shared by the shortcut disclosures.

Kept free of Qt imports so both the legacy ``ui_components`` module and
the ``ui.components`` kit can import them without a cycle (or a display).
This is the single source of truth; the actual ``QShortcut`` bindings live
in ``app._bind_review_shortcuts`` / ``_register_shortcut`` registrations.
"""

from __future__ import annotations

#: Core shortcuts always visible in the collapsed disclosure summary.
CORE_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("Enter", "通过"),
    ("Del", "忽略"),
    ("Ctrl+E", "异常"),
)

#: Secondary shortcuts shown only when disclosure is expanded.
SECONDARY_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("↑ / ↓", "切换发票"),
    ("Ctrl+G", "当前发票加入报销组"),
    ("Ctrl+F", "搜索"),
    ("F11", "预览全屏"),
    ("Ctrl+I", "导入"),
    ("Ctrl+U", "扫码上传"),
    ("Ctrl+M", "邮箱同步"),
    ("Ctrl+R", "刷新"),
)
