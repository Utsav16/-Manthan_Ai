"""Formatting numbers the way the reader expects (12,34,567 / 48.2 lakh or 1,234,567 / 4.8M)
and finding numbers inside text (used to check that answers only use real numbers)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


def _group_indian(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


def fmt_number(v, style: str = "international", decimals: int = 2) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return str(v)
    if not isinstance(v, (int, float)):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return str(v)
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return str(v)
    neg = v < 0
    v = abs(v)
    if isinstance(v, float) and not v.is_integer():
        text = f"{v:.{decimals}f}".rstrip("0").rstrip(".")
    else:
        text = str(int(round(v)))
    int_part, _, frac = text.partition(".")
    grouped = _group_indian(int_part) if style == "indian" else f"{int(int_part):,}"
    out = grouped + (f".{frac}" if frac else "")
    return ("-" if neg else "") + out


def fmt_compact(v, style: str = "international") -> str:
    """48,20,113 -> '48.2 lakh' (indian) / 4,820,113 -> '4.82M' (international)."""
    if v is None:
        return "—"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    a = abs(x)
    sign = "-" if x < 0 else ""

    def trim(n: float) -> str:
        text = f"{n:.2f}" if n < 10 else f"{n:.1f}" if n < 100 else f"{n:.0f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    if style == "indian":
        if a >= 1e7:
            return f"{sign}{trim(a / 1e7)} crore"
        if a >= 1e5:
            return f"{sign}{trim(a / 1e5)} lakh"
        return fmt_number(x, style)
    if a >= 1e9:
        return f"{sign}{trim(a / 1e9)}B"
    if a >= 1e6:
        return f"{sign}{trim(a / 1e6)}M"
    if a >= 1e4:
        return f"{sign}{trim(a / 1e3)}K"
    return fmt_number(x, style)


def fmt_pct(p: float) -> str:
    """0.1834 -> '18.3%'."""
    v = p * 100
    text = f"{v:.1f}" if abs(v) < 100 else f"{v:.0f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text) + "%"


# ---- finding numbers in text -------------------------------------------------------

UNITS = {
    "k": 1e3, "thousand": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5,
    "crore": 1e7, "crores": 1e7, "cr": 1e7, "m": 1e6, "mn": 1e6, "million": 1e6,
    "bn": 1e9, "b": 1e9, "billion": 1e9,
}

NUM_RE = re.compile(r"""
    (?<![\w.,/:-])
    (?P<sign>[-−+])?
    (?P<cur>₹\s?|rs\.?\s?|inr\s?|\$|€|£)?
    (?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?:\s?(?P<unit>%|percent\b|lakhs?\b|lacs?\b|crores?\b|cr\b|thousand\b|million\b|billion\b|mn\b|bn\b|[kKmMbBlL]\b))?
    (?![\w/])
""", re.X | re.I)

MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
DATE_RES = [
    re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?\b"),
    re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b"),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTHS},?\s+\d{{2,4}}\b", re.I),
    re.compile(rf"\b{MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b", re.I),
    re.compile(rf"\b{MONTHS}[\s'’-]*\d{{2,4}}\b", re.I),
    re.compile(r"\b\d{4}-\d{2}\b"),
    re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:am|pm)?\b", re.I),
    re.compile(r"\b(?:q[1-4]|fy|h[12])\s?'?\d{2,4}\b", re.I),
]


@dataclass
class FoundNumber:
    value: float
    tol: float
    raw: str
    percent: bool
    plain_small: bool   # a bare integer 0-12 (list counts, months): not worth checking
    year_like: bool


def strip_non_claims(text: str) -> str:
    """Remove code blocks, citations, dates, times and list markers before looking for numbers."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"`[^`]*`", " ", t)
    t = re.sub(r"\[S\d+\]", " ", t)
    for rx in DATE_RES:
        t = rx.sub(" ", t)
    t = re.sub(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+", " ", t)
    return t


def find_numbers(text: str, strip: bool = True) -> list[FoundNumber]:
    t = strip_non_claims(text) if strip else text
    out = []
    for m in NUM_RE.finditer(t):
        num = m.group("num")
        unit = (m.group("unit") or "").lower()
        try:
            base = float(num.replace(",", ""))
        except ValueError:
            continue
        mult = 1.0
        percent = unit in ("%", "percent")
        if not percent and unit:
            mult = UNITS.get(unit, 1.0)
        decimals = len(num.split(".")[1]) if "." in num else 0
        if decimals:
            tol = 0.5 * 10 ** (-decimals) * mult
        else:
            digits = num.replace(",", "")
            zeros = len(digits) - len(digits.rstrip("0")) if digits.strip("0") else 0
            tol = 0.5 * (10 ** zeros) * mult if zeros >= 3 else 0.5 * mult
        value = base * mult
        if m.group("sign") in ("-", "−"):
            value = -value
        tol = max(tol, abs(value) * 0.0005)
        plain = not unit and not m.group("cur") and decimals == 0 and "," not in num
        out.append(FoundNumber(
            value=value, tol=tol, raw=m.group(0).strip(), percent=percent,
            plain_small=plain and 0 <= base <= 12,
            year_like=plain and 1900 <= base <= 2100,
        ))
    return out
