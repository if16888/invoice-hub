"""Strict canonical date input shared by editors and review gates."""

from __future__ import annotations

from datetime import date
import re


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def canonical_iso_date(value: object) -> str | None:
    """Return the original YYYY-MM-DD text when it names a real date.

    ``date.fromisoformat`` also accepts compact and ISO-week forms. Product
    dates are displayed and compared as YYYY-MM-DD, so accepting those forms
    would store a value that later date filters and month buckets cannot read.
    """
    text = str(value or "")
    if not _ISO_DATE.fullmatch(text):
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        return None
    return text


__all__ = ["canonical_iso_date"]
