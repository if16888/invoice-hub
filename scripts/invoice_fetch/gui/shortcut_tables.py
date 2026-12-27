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
    ("Enter", "通过所选发票（审核页）"),
    ("Del", "忽略所选发票（审核页）"),
    ("Ctrl+E", "标记异常（审核页）"),
)

#: Secondary shortcuts shown only when disclosure is expanded.
SECONDARY_SHORTCUTS: tuple[tuple[str, str], ...] = (
    ("↑ / ↓", "切换发票"),
    ("Ctrl+G", "当前发票加入报销组"),
    ("Ctrl+B", "收起 / 展开详情（审核页）"),
    ("Ctrl+F", "聚焦搜索框（审核页）"),
    ("F11", "进入 / 退出预览全屏（审核页）"),
    ("Ctrl+← / →", "切换预览文件（审核页）"),
    ("Ctrl+ + / - / 0", "缩放 / 还原预览（审核页）"),
    ("Ctrl+I", "导入"),
    ("Ctrl+U", "扫码上传"),
    ("Ctrl+M", "邮箱同步"),
    ("Ctrl+R", "刷新发票数据"),
)
