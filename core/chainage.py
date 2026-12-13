"""Chainage Intelligence: parsing, normalization, and spatial matching for Indian highway DPRs."""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from core.models import ChainageSpan

# System prefix: Design / Existing / Proposed / Project
_SYSTEM_PREFIX_RE = re.compile(
    r"(?P<system>Design|Existing|Proposed|Project|New)\s*(?:Chainage|Ch\.?|Km)?\s*[:\-]?\s*",
    re.IGNORECASE,
)

# Range pattern: e.g. "Design Ch. 12+450 to 15+200", "Km 12.450 - Km 15.200", "from Km 0+000 to Km 8+500"
_RANGE_RE = re.compile(
    r"(?:(?P<sys>Design|Existing|Proposed|Project)\s*)?"
    r"(?:Chainage|Ch\.?|Km|KM)?\s*[:\-]?\s*"
    r"(?P<s_km>\d{1,3})(?P<s_sep>[+./])(?P<s_m>\d{3}(?:\.\d{1,3})?)"
    r"\s*(?:to|–|—|-|and)\s*"
    r"(?:(?:Design|Existing|Proposed|Project)\s*)?"
    r"(?:Chainage|Ch\.?|Km|KM)?\s*[:\-]?\s*"
    r"(?P<e_km>\d{1,3})(?P<e_sep>[+./])(?P<e_m>\d{3}(?:\.\d{1,3})?)",
    re.IGNORECASE,
)

# Single point pattern with explicit Km+m (3 digits after +) OR explicit Ch./Km prefix with decimal
_SINGLE_PLUS_RE = re.compile(
    r"(?:(?P<sys>Design|Existing|Proposed|Project)\s*)?"
    r"(?:Chainage|Ch\.?|Km|KM)?\s*[:\-]?\s*"
    r"(?P<km>\d{1,3})\+(?P<m>\d{3}(?:\.\d{1,3})?)\b",
    re.IGNORECASE,
)

_SINGLE_DEC_RE = re.compile(
    r"(?:(?P<sys>Design|Existing|Proposed|Project)\s*)?"
    r"(?:Chainage|Ch\.?|Km|KM)\s*[:\-]?\s*"
    r"(?P<km>\d{1,3})\.(?P<m>\d{2,3})\b",
    re.IGNORECASE,
)

_SINGLE_SLASH_RE = re.compile(
    r"(?:(?P<sys>Design|Existing|Proposed|Project)\s*)?"
    r"(?:Chainage|Ch\.?|Km|KM)\s*[:\-]?\s*"
    r"(?P<km>\d{1,3})/(?P<m>\d{3})\b",
    re.IGNORECASE,
)


def _to_meters(km_str: str, m_str: str, sep: str) -> Optional[float]:
    try:
        km = int(km_str)
        if sep in ("+", "/"):
            meters = float(m_str)
            if meters >= 1000.0:
                return None
            return km * 1000.0 + meters
        elif sep == ".":
            # e.g. Km 12.450 -> 12450 m; Km 12.45 -> 12450 m
            val = float(f"{km_str}.{m_str}")
            return round(val * 1000.0, 2)
    except ValueError:
        return None
    return None


def format_chainage_m(meters: Optional[float]) -> str:
    """Format meters as standard NHAI 'Km X+YYY' string."""
    if meters is None:
        return "Unspecified"
    km = int(meters // 1000)
    rem = meters - km * 1000
    if abs(rem - round(rem)) < 0.05:
        return f"Km {km}+{int(round(rem)):03d}"
    return f"Km {km}+{rem:06.2f}"


def normalize_system_label(raw_sys: Optional[str], context: str = "") -> str:
    candidate = (raw_sys or "").strip().lower()
    if not candidate and context:
        ctx_low = context.lower()
        if "existing" in ctx_low:
            candidate = "existing"
        elif "design" in ctx_low or "proposed" in ctx_low:
            candidate = "design"
    if candidate in ("design", "proposed", "project", "new"):
        return "Design"
    if candidate == "existing":
        return "Existing"
    return "Unspecified"


def parse_chainage_mentions(text: str) -> List[ChainageSpan]:
    """Extract all chainage points and ranges from text while preserving raw strings."""
    if not text:
        return []

    spans: List[ChainageSpan] = []
    occupied: List[Tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied)

    # 1. Ranges first
    for m in _RANGE_RE.finditer(text):
        s_sep = m.group("s_sep")
        e_sep = m.group("e_sep")
        # Require explicit prefix if using '.' or '/'
        raw = m.group(0).strip()
        if (s_sep in (".", "/") or e_sep in (".", "/")) and not re.search(
            r"(?:Ch\.?|Km|KM|Chainage)", raw, re.IGNORECASE
        ):
            continue
        start_m = _to_meters(m.group("s_km"), m.group("s_m"), s_sep)
        end_m = _to_meters(m.group("e_km"), m.group("e_m"), e_sep)
        if start_m is None or end_m is None:
            continue
        if end_m < start_m:
            start_m, end_m = end_m, start_m
        sys_label = normalize_system_label(m.group("sys"), text[max(0, m.start() - 25) : m.start()])
        norm_label = f"{format_chainage_m(start_m)} – {format_chainage_m(end_m)}"
        conf = 0.96 if ("+" in raw and re.search(r"Km|Ch", raw, re.I)) else 0.88
        spans.append(
            ChainageSpan(
                raw_text=raw,
                start_m=start_m,
                end_m=end_m,
                is_range=True,
                chainage_system=sys_label,
                normalized_label=norm_label,
                parse_confidence=conf,
            )
        )
        occupied.append((m.start(), m.end()))

    # 2. Single Km+m
    for m in _SINGLE_PLUS_RE.finditer(text):
        if _overlaps(m.start(), m.end()):
            continue
        raw = m.group(0).strip()
        val_m = _to_meters(m.group("km"), m.group("m"), "+")
        if val_m is None:
            continue
        sys_label = normalize_system_label(m.group("sys"), text[max(0, m.start() - 25) : m.start()])
        conf = 0.95 if re.search(r"Km|Ch|Chainage", raw, re.I) else 0.86
        spans.append(
            ChainageSpan(
                raw_text=raw,
                start_m=val_m,
                end_m=val_m,
                is_range=False,
                chainage_system=sys_label,
                normalized_label=format_chainage_m(val_m),
                parse_confidence=conf,
            )
        )
        occupied.append((m.start(), m.end()))

    # 3. Single Km X.YYY or Ch. X.YYY
    for regex, sep, conf in [(_SINGLE_DEC_RE, ".", 0.84), (_SINGLE_SLASH_RE, "/", 0.82)]:
        for m in regex.finditer(text):
            if _overlaps(m.start(), m.end()):
                continue
            raw = m.group(0).strip()
            val_m = _to_meters(m.group("km"), m.group("m"), sep)
            if val_m is None:
                continue
            sys_label = normalize_system_label(
                m.group("sys"), text[max(0, m.start() - 25) : m.start()]
            )
            spans.append(
                ChainageSpan(
                    raw_text=raw,
                    start_m=val_m,
                    end_m=val_m,
                    is_range=False,
                    chainage_system=sys_label,
                    normalized_label=format_chainage_m(val_m),
                    parse_confidence=conf,
                )
            )
            occupied.append((m.start(), m.end()))

    return spans


def chainage_distance_m(
    a_start: Optional[float],
    a_end: Optional[float],
    b_start: Optional[float],
    b_end: Optional[float],
) -> Tuple[Optional[float], str]:
    """Compute distance in meters between two chainage points or intervals."""
    if a_start is None or b_start is None:
        return None, "missing"

    ae = a_end if a_end is not None else a_start
    be = b_end if b_end is not None else b_start
    a0, a1 = min(a_start, ae), max(a_start, ae)
    b0, b1 = min(b_start, be), max(b_start, be)

    if a0 == b0 and a1 == b1:
        return 0.0, "exact"

    # Interval overlap check
    overlap = min(a1, b1) - max(a0, b0)
    if overlap >= 0:
        if (a0 <= b0 and b1 <= a1) or (b0 <= a0 and a1 <= b1):
            return 0.0, "contained"
        return 0.0, "overlap"

    gap = max(a0, b0) - min(a1, b1)
    if gap <= 50.0:
        return gap, "within_50m"
    if gap <= 250.0:
        return gap, "within_250m"
    return gap, "distant"
