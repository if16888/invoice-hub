"""User-facing sync, failure and reimbursement follow-up summaries."""

from __future__ import annotations

from datetime import datetime, timedelta

from .log_privacy import mask_email, mask_uid, sanitize_log_message
from .reimbursement import currency_amounts, format_currency_amount


SYNC_STATUS_LABELS = {
    "success": "成功",
    "partial": "部分失败",
    "failed": "失败",
    "unsupported": "暂不支持 OAuth2",
}

FAILURE_GROUP_SPECS = {
    "auth": {
        "label": "授权失效",
        "hint": "请重新补充邮箱授权码后再同步",
        "retryable": False,
    },
    "link_expired": {
        "label": "链接过期",
        "hint": "原下载链接已失效，可重新检查已知邮件",
        "retryable": True,
    },
    "no_candidate_link": {
        "label": "无可用链接或附件",
        "hint": "原邮件没有可下载的发票链接或附件，可重试检查",
        "retryable": True,
    },
    "download_failed": {
        "label": "下载失败",
        "hint": "下载或网络中断，可一键重试",
        "retryable": True,
    },
    "parse_failed": {
        "label": "解析失败",
        "hint": "附件已保留，重新处理后再核对票面",
        "retryable": True,
    },
    "connection": {
        "label": "连接或扫描失败",
        "hint": "邮箱连接或扫描未完成，可重试同步",
        "retryable": True,
    },
}

_FAILURE_GROUP_ORDER = (
    "auth",
    "link_expired",
    "no_candidate_link",
    "download_failed",
    "parse_failed",
    "connection",
)

_AUTH_FAILURE_CODES = {
    "auth",
    "auth_failed",
    "auth_expired",
    "authorization_failed",
    "credential_missing",
    "unauthorized",
    "oauth_required",
}

_CONNECTION_FAILURE_CODES = {
    "connection",
    "connection_failed",
    "scan_failed",
    "network_failed",
    "timeout",
}


def classify_sync_failure(message: object) -> str:
    """Map a provider/network exception to a stable user-facing failure code."""
    text = str(message or "").casefold()
    if any(token in text for token in (
        "auth", "login", "credential", "password", "unauthorized", "oauth",
        "授权", "认证", "登录", "凭据", "密码",
    )):
        return "auth_failed"
    if any(token in text for token in (
        "timeout", "timed out", "connect", "network", "ssl", "tls", "socket",
        "unreachable", "超时", "连接", "网络", "证书",
    )):
        return "connection_failed"
    return "scan_failed"


def failure_group_for_reason(reason_code: object, *, source: str = "email") -> str:
    code = str(reason_code or "").strip().lower()
    if code in _AUTH_FAILURE_CODES:
        return "auth"
    if code in {"link_expired", "expired_link"}:
        return "link_expired"
    if code == "no_candidate_link":
        return "no_candidate_link"
    if code == "parse_failed":
        return "parse_failed"
    if code in {"download_failed", "link_download_failed"}:
        return "download_failed"
    if code in _CONNECTION_FAILURE_CODES:
        return "connection"
    if source == "account":
        return "auth" if "auth" in code else "connection"
    return "download_failed"


def group_pending_failures(items: list[dict]) -> list[dict]:
    """Group flat pending-failure entries by user-facing reason."""
    buckets: dict[str, list[dict]] = {}
    for raw in items or ():
        if not isinstance(raw, dict):
            continue
        reason = raw.get("reason_code") or raw.get("group") or "download_failed"
        group = failure_group_for_reason(reason, source=str(raw.get("source") or "email"))
        entry = dict(raw)
        entry["group"] = group
        entry["reason_code"] = str(reason)
        spec = FAILURE_GROUP_SPECS[group]
        entry["retryable"] = bool(entry.get("retryable", spec["retryable"]))
        buckets.setdefault(group, []).append(entry)

    result = []
    for code in _FAILURE_GROUP_ORDER:
        entries = buckets.get(code)
        if not entries:
            continue
        spec = FAILURE_GROUP_SPECS[code]
        entries.sort(key=lambda item: (
            str(item.get("last_error_at") or ""),
            str(item.get("mailbox_key") or ""),
            int(item.get("uid") or 0),
        ), reverse=True)
        mailbox_keys = sorted({
            str(item.get("mailbox_key") or "").strip()
            for item in entries
            if item.get("mailbox_key") and item.get("retryable")
        })
        result.append({
            "code": code,
            "label": spec["label"],
            "hint": spec["hint"],
            "retryable": bool(spec["retryable"]),
            "count": len(entries),
            "items": entries,
            "mailbox_keys": mailbox_keys,
            "retryable_count": sum(1 for item in entries if item.get("retryable")),
        })
    return result


def format_failure_item(item: dict, *, account_names: dict[str, str] | None = None) -> str:
    account_key = str(item.get("mailbox_key") or "").strip()
    names = account_names or {}
    label = str(names.get(account_key) or "").strip() or (
        mask_email(account_key) if "@" in account_key else account_key or "未知邮箱"
    )
    parts = [label]
    uid = item.get("uid")
    if uid is not None:
        try:
            parts.append(mask_uid(int(uid)))
        except (TypeError, ValueError):
            parts.append("uid#***")
    summary = sanitize_log_message(str(item.get("summary") or "").strip())
    if summary:
        parts.append(summary[:96])
    return " · ".join(parts)


def parse_sync_timestamp(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def format_sync_timestamp(value: object) -> str:
    parsed = parse_sync_timestamp(value)
    if parsed is not None:
        return parsed.strftime("%Y-%m-%d %H:%M")
    text = str(value or "").strip()
    return text[:16] if text else "暂无记录"


def sync_history_entry_text(account_name: str, latest: dict | None) -> str:
    name = str(account_name or "邮箱").strip() or "邮箱"
    if not isinstance(latest, dict) or not latest:
        return f"{name}：尚未同步"
    status = str(latest.get("status") or "").strip()
    if status == "unsupported":
        return f"{name}：暂不支持 OAuth2（Outlook/Microsoft），未同步"
    when = format_sync_timestamp(latest.get("synced_at"))
    new_count = int(latest.get("new_count", 0) or 0)
    result_label = SYNC_STATUS_LABELS.get(status, "结果未知")
    return f"{name}：上次同步 {when} · 新增 {new_count} 张 · {result_label}"


def sync_reminder_state(
    latest: dict | None,
    *,
    now: datetime | None = None,
    account_outlook: bool = False,
    stale_days: int = 14,
) -> dict:
    """Describe whether an account needs a visible stale-sync reminder."""
    if account_outlook or (isinstance(latest, dict) and latest.get("status") == "unsupported"):
        return {"show": False, "kind": None, "days": 0, "message": ""}
    if not isinstance(latest, dict) or not latest:
        return {
            "show": True,
            "kind": "never",
            "days": 0,
            "message": "尚未同步，建议立即同步",
        }
    if latest.get("status") == "failed" and str(latest.get("failure_code") or "").startswith("auth"):
        return {"show": False, "kind": None, "days": 0, "message": ""}

    last_success = latest.get("last_success_at")
    if not last_success and latest.get("status") in {"success", "partial"}:
        last_success = latest.get("synced_at")
    success_at = parse_sync_timestamp(last_success)
    if success_at is None:
        if latest.get("status") == "failed":
            return {"show": False, "kind": None, "days": 0, "message": ""}
        return {
            "show": True,
            "kind": "never",
            "days": 0,
            "message": "尚未同步成功，建议立即同步",
        }
    current = now or datetime.now()
    elapsed = current - success_at
    if elapsed > timedelta(days=max(1, int(stale_days))):
        days = max(1, elapsed.days)
        return {
            "show": True,
            "kind": "stale",
            "days": days,
            "message": (
                f"距上次成功同步已 {days} 天（{format_sync_timestamp(last_success)}），"
                "建议立即同步"
            ),
        }
    return {"show": False, "kind": None, "days": 0, "message": ""}


def format_currency_totals(totals: dict | None) -> str:
    values = totals or {}
    if not values:
        return format_currency_amount(0, "CNY")
    return " / ".join(
        format_currency_amount(value, currency)
        for currency, value in sorted(values.items())
    )


def summarize_pending_invoices(rows: list[dict]) -> dict:
    """Group approved, ungrouped, unreimbursed invoices by currency and month."""
    safe_rows = [dict(row) for row in (rows or ()) if isinstance(row, dict)]
    by_month: dict[str, list[dict]] = {}
    for row in safe_rows:
        date_text = str(row.get("expense_date") or row.get("invoice_date") or "").strip()
        month = date_text[:7] if len(date_text) >= 7 and date_text[4] == "-" else "未识别日期"
        by_month.setdefault(month, []).append(row)
    months = []
    for month in sorted((key for key in by_month if key != "未识别日期"), reverse=True):
        month_rows = by_month[month]
        months.append({
            "month": month,
            "count": len(month_rows),
            "totals": currency_amounts(month_rows),
        })
    if "未识别日期" in by_month:
        month_rows = by_month["未识别日期"]
        months.append({
            "month": "未识别日期",
            "count": len(month_rows),
            "totals": currency_amounts(month_rows),
        })
    return {
        "count": len(safe_rows),
        "totals": currency_amounts(safe_rows),
        "months": months,
    }


def pending_reimbursement_headline(summary: dict | None) -> str:
    data = summary or {}
    count = int(data.get("count", 0) or 0)
    return f"待报销 {count} 张 · {format_currency_totals(data.get('totals'))}"


def pending_reimbursement_month_lines(summary: dict | None) -> list[str]:
    months = list((summary or {}).get("months") or ())
    if not months:
        return ["暂无待报销发票"]
    return [
        f"{item.get('month', '未识别日期')}：{int(item.get('count', 0) or 0)} 张 · "
        f"{format_currency_totals(item.get('totals'))}"
        for item in months
    ]


def reimbursement_history_entry_text(claim: dict) -> str:
    when = format_sync_timestamp(
        claim.get("reimbursed_at") or claim.get("exported_at") or claim.get("created_at")
    )
    name = str(claim.get("name") or "未命名报销组").strip()
    count = int(claim.get("item_count", 0) or 0)
    return f"{when} · {name} · {count} 张 · {format_currency_totals(claim.get('totals'))}"
