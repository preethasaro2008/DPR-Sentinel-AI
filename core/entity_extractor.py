"""Engineering entity and standards clause extractor for NHAI highway DPR documents."""

from __future__ import annotations

import hashlib
import re
from typing import Dict, List, Optional, Tuple

from core.chainage import parse_chainage_mentions
from core.models import (
    DocumentRecord,
    ExtractedEntity,
    StandardsClauseEntry,
)

# Ordered from most specific to more general so e.g. "Box Culvert" wins over "Culvert",
# and "LVUP" wins over "VUP".
ASSET_PATTERNS: List[Tuple[str, str, re.Pattern[str]]] = [
    ("Major Bridge", "Bridge", re.compile(r"\b(?:Major\s+Bridge|MJB)\b", re.IGNORECASE)),
    ("Minor Bridge", "Bridge", re.compile(r"\b(?:Minor\s+Bridge|MNB)\b", re.IGNORECASE)),
    ("ROB", "Grade Separator", re.compile(r"\b(?:Rail[\s\-]+Over[\s\-]+Bridge|ROB)\b", re.IGNORECASE)),
    ("RUB", "Grade Separator", re.compile(r"\b(?:Rail[\s\-]+Under[\s\-]+Bridge|RUB)\b", re.IGNORECASE)),
    ("LVUP", "Grade Separator", re.compile(r"\b(?:Light\s+Vehicular\s+Underpass|LVUP)\b", re.IGNORECASE)),
    ("SVUP", "Grade Separator", re.compile(r"\b(?:Small\s+Vehicular\s+Underpass|SVUP)\b", re.IGNORECASE)),
    ("VUP", "Grade Separator", re.compile(r"\b(?:Vehicular\s+Underpass|VUP)\b", re.IGNORECASE)),
    ("PUP", "Grade Separator", re.compile(r"\b(?:Pedestrian\s+Underpass|Cattle\s+Underpass|PUP|CUP)\b", re.IGNORECASE)),
    ("Flyover", "Grade Separator", re.compile(r"\b(?:Flyover|Fly[\-\s]over|Viaduct|Elevated\s+Corridor)\b", re.IGNORECASE)),
    ("Box Culvert", "Cross-Drainage", re.compile(r"\b(?:RCC\s+)?Box\s+Culvert\b", re.IGNORECASE)),
    ("Pipe Culvert", "Cross-Drainage", re.compile(r"\b(?:Hume\s+Pipe\s+Culvert|Pipe\s+Culvert|HPC)\b", re.IGNORECASE)),
    ("Slab Culvert", "Cross-Drainage", re.compile(r"\bSlab\s+Culvert\b", re.IGNORECASE)),
    ("Culvert", "Cross-Drainage", re.compile(r"\bCulvert\b", re.IGNORECASE)),
    ("Toll Plaza", "Facility", re.compile(r"\b(?:Toll\s+Plaza|Fee\s+Plaza)\b", re.IGNORECASE)),
    ("Wayside Amenity", "Facility", re.compile(r"\b(?:Wayside\s+Amenit(?:y|ies)|Rest\s+Area|WSA)\b", re.IGNORECASE)),
    ("Bus Bay", "Facility", re.compile(r"\b(?:Bus\s+Bay|Bus\s+Shelter|Passenger\s+Shelter)\b", re.IGNORECASE)),
    ("Truck Lay-by", "Facility", re.compile(r"\b(?:Truck\s+Lay[\-\s]?by)\b", re.IGNORECASE)),
    ("Major Junction", "Junction", re.compile(r"\b(?:Major\s+Junction|Major\s+Intersection|Grade\s+Separated\s+Junction)\b", re.IGNORECASE)),
    ("Minor Junction", "Junction", re.compile(r"\b(?:Minor\s+Junction|Minor\s+Intersection)\b", re.IGNORECASE)),
    ("Service Road", "Corridor / Cross-Section", re.compile(r"\b(?:Service\s+Road|Slip\s+Road)\b", re.IGNORECASE)),
    ("Retaining Wall / RE Wall", "Retaining Structure", re.compile(r"\b(?:RE\s+Wall|Reinforced\s+Earth\s+Wall|Retaining\s+Wall|Breast\s+Wall)\b", re.IGNORECASE)),
    ("Bypass / Realignment", "Alignment", re.compile(r"\b(?:Bypass|Realignment|Greenfield\s+Alignment)\b", re.IGNORECASE)),
    ("Drain", "Drainage", re.compile(r"\b(?:Lined\s+Drain|RCC\s+Drain|Storm\s+Water\s+Drain|Covered\s+Drain|Catchwater\s+Drain)\b", re.IGNORECASE)),
    (
        "Pavement / Highway Stretch",
        "Pavement",
        re.compile(
            r"\b(?:Main\s+Carriageway|Flexible\s+Pavement|Rigid\s+Pavement|4[\-\s]Lan(?:e|ing)|2[\-\s]Lan(?:e|ing)\s+with\s+Paved\s+Shoulder|Overlay|Widening\s+&\s+Strengthening)\b",
            re.IGNORECASE,
        ),
    ),
]

# Engineering parameter regexes
_SPAN_3D_RE = re.compile(
    r"(?P<count>\d{1,2})\s*[x×X]\s*(?P<span_w>\d+(?:\.\d+)?)\s*m?\s*[x×X]\s*(?P<span_h>\d+(?:\.\d+)?)\s*m\b",
    re.IGNORECASE,
)
_SPAN_2D_RE = re.compile(
    r"(?:(?:span|arrangement|ventway|size|opening)\s*[:=\-]?\s*)?"
    r"(?P<count>\d{1,2})\s*[x×X]\s*(?P<span_len>\d+(?:\.\d+)?)\s*m\b",
    re.IGNORECASE,
)
_SPANS_OF_RE = re.compile(
    r"(?P<count>\d{1,2})\s+spans?\s+of\s+(?P<span_len>\d+(?:\.\d+)?)\s*m\b",
    re.IGNORECASE,
)
_TOTAL_LEN_RE = re.compile(
    r"(?:total\s+length|bridge\s+length|structure\s+length|length|L)\s*[:=\-]?\s*(?P<len>\d+(?:\.\d+)?)\s*(?P<unit>km|m)\b",
    re.IGNORECASE,
)
_WIDTH_MULTI_RE = re.compile(
    r"(?:deck\s+width|overall\s+width|carriageway\s+width|structure\s+width|formation\s+width|width|W)\s*[:=\-]?\s*"
    r"(?:(?P<mult>\d)\s*[x×X]\s*)?(?P<val>\d+(?:\.\d+)?)\s*m\b",
    re.IGNORECASE,
)
_VC_RE = re.compile(
    r"(?:vertical\s+clearance|headroom|clear\s+height|VC)\s*[:=\-]?\s*(?P<vc>\d+(?:\.\d+)?)\s*m\b",
    re.IGNORECASE,
)
_CARRIAGEWAY_RE = re.compile(
    r"\b(\d[\-\s]?[Ll]ane(?:\s+with\s+[Pp]aved\s+[Ss]houlder[s]?)?)\b",
    re.IGNORECASE,
)
_COST_RE = re.compile(
    r"(?:(?:estimated\s+cost|cost|amount|block\s+cost|outlay)\s*[:=\-]?\s*)?"
    r"(?:Rs\.?|INR|₹)\s*(?P<val>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>Cr(?:ore)?s?|Lakhs?|Lacs?)\b",
    re.IGNORECASE,
)
_QTY_RE = re.compile(
    r"(?P<val>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>cum|m3|sqm|m2|MT|tonnes|Rm|nos?\.?|lanes?)\b",
    re.IGNORECASE,
)
_STANDARDS_RE = re.compile(
    r"\b(?:IRC\s*[:\-]?\s*(?:SP\s*[:\-]?\s*)?\d{1,3}(?:\s*[\-:]\s*\d{4})?|MoRTH\s+(?:Clause|Section|Spec\.?)\s*[\d\.]+(?:\([a-z0-9]+\))?|IS\s*[:\-]?\s*\d{3,5}(?:\s*[\-:]\s*\d{4})?)\b",
    re.IGNORECASE,
)
_LOCATION_RE = re.compile(
    r"(?:near|at|village|town|junction\s+at|location\s*[:\-])\s*([A-Z][A-Za-z0-9/\-\s]{2,28}?)(?=[,;.\)\n]|$|\s+(?:Km|Ch|Span|Width|Cost|Rs|INR))",
    re.IGNORECASE,
)

# Known NH-753B corridor anchors for clean location matching
_KNOWN_LOCATIONS = [
    "GJ/MH Border",
    "Gujarat/Maharashtra Border",
    "Sagbara",
    "Dediapada",
    "Netrang",
    "Selamba",
    "Rajpipla",
    "Chikda",
    "Kukarmunda",
    "Narmada",
    "Tapi",
]


def _extract_location(text: str) -> str:
    for loc in _KNOWN_LOCATIONS:
        if re.search(re.escape(loc), text, re.IGNORECASE):
            return loc
    m = _LOCATION_RE.search(text)
    if m:
        candidate = re.sub(r"\s+", " ", m.group(1)).strip(" :-,.")
        if len(candidate) >= 3 and not re.match(r"^(Km|Ch|Rs|INR|IRC)\b", candidate, re.I):
            return candidate
    return ""


def _parse_dimensions_and_spans(text: str) -> Dict[str, object]:
    out: Dict[str, object] = {
        "raw_dimensions": "",
        "raw_span_config": "",
        "span_count": None,
        "span_length_m": None,
        "total_length_m": None,
        "width_m": None,
        "vertical_clearance_m": None,
        "carriageway_config": "",
    }
    dim_parts: List[str] = []

    m3 = _SPAN_3D_RE.search(text)
    if m3:
        cnt = int(m3.group("count"))
        sw = float(m3.group("span_w"))
        sh = float(m3.group("span_h"))
        out["raw_span_config"] = m3.group(0).strip()
        out["span_count"] = cnt
        out["span_length_m"] = sw
        out["vertical_clearance_m"] = sh
        dim_parts.append(m3.group(0).strip())
    else:
        m2 = _SPAN_2D_RE.search(text)
        m_of = _SPANS_OF_RE.search(text)
        chosen = m2 or m_of
        if chosen:
            cnt = int(chosen.group("count"))
            slen = float(chosen.group("span_len"))
            # Avoid confusing "2 x 7.0 m carriageway" with bridge spans unless span/ventway or bridge context
            prefix = text[max(0, chosen.start() - 25) : chosen.start()].lower()
            if "carriageway" not in prefix and "paved shoulder" not in prefix:
                out["raw_span_config"] = chosen.group(0).strip()
                out["span_count"] = cnt
                out["span_length_m"] = slen
                out["total_length_m"] = round(cnt * slen, 2)
                dim_parts.append(chosen.group(0).strip())

    ml = _TOTAL_LEN_RE.search(text)
    if ml:
        val = float(ml.group("len"))
        if ml.group("unit").lower() == "km":
            val = val * 1000.0
        out["total_length_m"] = round(val, 2)
        dim_parts.append(ml.group(0).strip())

    mw = _WIDTH_MULTI_RE.search(text)
    if mw:
        mult = int(mw.group("mult")) if mw.group("mult") else 1
        val = float(mw.group("val"))
        out["width_m"] = round(mult * val, 2)
        dim_parts.append(mw.group(0).strip())

    mvc = _VC_RE.search(text)
    if mvc and out["vertical_clearance_m"] is None:
        out["vertical_clearance_m"] = float(mvc.group("vc"))
        dim_parts.append(mvc.group(0).strip())

    mcw = _CARRIAGEWAY_RE.search(text)
    if mcw:
        out["carriageway_config"] = re.sub(r"\s+", " ", mcw.group(1)).strip()

    out["raw_dimensions"] = "; ".join(dict.fromkeys(dim_parts))
    return out


def _parse_cost(text: str) -> Tuple[str, Optional[float]]:
    m = _COST_RE.search(text)
    if not m:
        return "", None
    raw = m.group(0).strip()
    val = float(m.group("val").replace(",", ""))
    unit = m.group("unit").lower()
    if unit.startswith("cr"):
        cr = val
    else:
        # Lakhs / Lacs -> Crore
        cr = round(val / 100.0, 4)
    return raw, cr


def _parse_quantity(text: str) -> Tuple[str, Optional[float], str]:
    for m in _QTY_RE.finditer(text):
        raw = m.group(0).strip()
        val = float(m.group("val").replace(",", ""))
        unit = m.group("unit")
        return raw, val, unit
    return "", None, ""


def _detect_asset_type(text: str) -> Optional[Tuple[str, str, str]]:
    for canonical, category, pattern in ASSET_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(0).strip(), canonical, category
    return None


def _compute_extraction_confidence(
    has_chainage: bool,
    chainage_conf: float,
    has_dims_or_cost: bool,
    snippet_len: int,
    chainage_system: str,
) -> Tuple[float, List[str]]:
    score = 0.52
    reasons: List[str] = []

    if has_chainage:
        score += 0.22 * chainage_conf
        reasons.append("Valid chainage parsed")
    else:
        score -= 0.15
        reasons.append("No explicit chainage in record")

    if has_dims_or_cost:
        score += 0.16
        reasons.append("Engineering parameter/cost extracted")
    else:
        reasons.append("Asset mentioned without numeric dimensions/cost")

    if chainage_system != "Unspecified":
        score += 0.05
        reasons.append(f"Chainage system tagged ({chainage_system})")

    if snippet_len > 260:
        score -= 0.05
        reasons.append("Long multi-clause snippet; verify boundaries")

    score = max(0.25, min(0.98, round(score, 2)))
    return score, reasons


def extract_entities_from_documents(docs: List[DocumentRecord]) -> List[ExtractedEntity]:
    """Extract engineering entities with page/line provenance from parsed DPR documents."""
    entities: List[ExtractedEntity] = []
    seen_keys = set()

    for doc in docs:
        for page in doc.pages:
            lines = page.lines or page.text.splitlines()
            n_lines = len(lines)
            for idx, line in enumerate(lines):
                asset_match = _detect_asset_type(line)
                if not asset_match:
                    continue

                # Skip TOC/list-of-figures dot-leader lines and pure Nil/summary-count lines without chainage
                if re.search(r"\.{5,}", line):
                    continue
                if re.match(r"^(?:Figure|Table)\s+\d+", line, re.IGNORECASE) and not parse_chainage_mentions(line):
                    continue
                if re.search(r"=\s*Nil\b|\bNil\s*$", line, re.IGNORECASE) and not parse_chainage_mentions(line):
                    continue

                asset_raw, asset_canonical, asset_category = asset_match

                # Build a focused contextual window (current line + immediate continuation if current line lacks params)
                window_lines = [line]
                chainages = parse_chainage_mentions(line)
                if not chainages and idx + 1 < n_lines:
                    # Check next line only if it looks like continuation (no new asset keyword)
                    if not _detect_asset_type(lines[idx + 1]):
                        window_lines.append(lines[idx + 1])
                elif idx + 1 < n_lines and not _detect_asset_type(lines[idx + 1]):
                    # Include next line if it carries dimensions/cost/standards for this asset
                    nxt = lines[idx + 1]
                    if _COST_RE.search(nxt) or _WIDTH_MULTI_RE.search(nxt) or _SPAN_2D_RE.search(nxt):
                        window_lines.append(nxt)

                snippet = " | ".join(window_lines) if len(window_lines) > 1 else window_lines[0]
                if not chainages:
                    chainages = parse_chainage_mentions(snippet)

                # Skip pure table-of-contents / heading lines with no chainage and no dimensions/cost/location
                dims = _parse_dimensions_and_spans(snippet)
                raw_cost, norm_cost = _parse_cost(snippet)
                raw_qty, norm_qty, qty_unit = _parse_quantity(snippet)
                location = _extract_location(snippet)
                standards = list(dict.fromkeys(m.group(0).strip() for m in _STANDARDS_RE.finditer(snippet)))

                has_params = bool(
                    dims["raw_dimensions"] or raw_cost or raw_qty or dims["carriageway_config"] or standards
                )
                if not chainages and not has_params:
                    continue

                # If multiple chainages on one line (rare unless range), attach primary chainage
                primary_ch = chainages[0] if chainages else None
                raw_ch = primary_ch.raw_text if primary_ch else ""
                start_m = primary_ch.start_m if primary_ch else None
                end_m = primary_ch.end_m if primary_ch else None
                norm_ch_label = primary_ch.normalized_label if primary_ch else "Unspecified"
                ch_sys = primary_ch.chainage_system if primary_ch else "Unspecified"
                ch_conf = primary_ch.parse_confidence if primary_ch else 0.0

                dedup_key = (
                    doc.doc_id,
                    page.page_number,
                    asset_canonical,
                    norm_ch_label,
                    dims["raw_dimensions"],
                    raw_cost,
                )
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                conf, conf_reasons = _compute_extraction_confidence(
                    has_chainage=primary_ch is not None,
                    chainage_conf=ch_conf,
                    has_dims_or_cost=has_params,
                    snippet_len=len(snippet),
                    chainage_system=ch_sys,
                )

                eid_raw = f"{doc.doc_id}:{page.page_number}:{idx + 1}:{asset_canonical}:{norm_ch_label}"
                entity_id = "ent_" + hashlib.sha1(eid_raw.encode("utf-8")).hexdigest()[:10]

                entities.append(
                    ExtractedEntity(
                        entity_id=entity_id,
                        doc_id=doc.doc_id,
                        doc_name=doc.doc_name,
                        doc_role=doc.doc_role,
                        page_number=page.page_number,
                        line_number=idx + 1,
                        source_snippet=snippet[:450],
                        asset_type_raw=asset_raw,
                        asset_type_canonical=asset_canonical,
                        asset_category=asset_category,
                        raw_chainage=raw_ch,
                        normalized_start_m=start_m,
                        normalized_end_m=end_m,
                        normalized_chainage_label=norm_ch_label,
                        chainage_system=ch_sys,
                        raw_dimensions=str(dims["raw_dimensions"]),
                        raw_span_config=str(dims["raw_span_config"]),
                        span_count=dims["span_count"],  # type: ignore[arg-type]
                        span_length_m=dims["span_length_m"],  # type: ignore[arg-type]
                        total_length_m=dims["total_length_m"],  # type: ignore[arg-type]
                        width_m=dims["width_m"],  # type: ignore[arg-type]
                        vertical_clearance_m=dims["vertical_clearance_m"],  # type: ignore[arg-type]
                        carriageway_config=str(dims["carriageway_config"]),
                        raw_quantity=raw_qty,
                        normalized_quantity=norm_qty,
                        quantity_unit=qty_unit,
                        raw_cost=raw_cost,
                        normalized_cost_cr=norm_cost,
                        location_name=location,
                        standards_cited=standards,
                        extraction_confidence=conf,
                        confidence_reasons=conf_reasons,
                        needs_human_review=(conf < 0.80 or primary_ch is None),
                        is_demo=doc.is_demo,
                    )
                )

    return entities


def extract_standards_clauses(docs: List[DocumentRecord]) -> List[StandardsClauseEntry]:
    """Extract explicit IRC/MoRTH technical clause statements present in uploaded DPR / Schedule D docs."""
    entries: List[StandardsClauseEntry] = []
    seen = set()
    clause_line_re = re.compile(
        r"(IRC\s*[:\-]?\s*(?:SP\s*[:\-]?\s*)?\d{1,3}(?:\s*[\-:]\s*\d{4})?|MoRTH\s+(?:Clause|Section)\s*[\d\.]+)",
        re.IGNORECASE,
    )

    for doc in docs:
        for page in doc.pages:
            lines = page.lines or page.text.splitlines()
            for line in lines:
                m = clause_line_re.search(line)
                if not m:
                    continue
                # Treat lines from Schedule D / Technical Schedules or substantive requirement lines as verified excerpts
                is_substantive = len(line) >= 35 and any(
                    kw in line.lower()
                    for kw in (
                        "shall",
                        "minimum",
                        "width",
                        "clearance",
                        "span",
                        "design",
                        "standard",
                        "grade",
                        "carriageway",
                        "shoulder",
                        "specification",
                        "morth",
                        "irc",
                    )
                )
                if not is_substantive:
                    continue
                std_code = re.sub(r"\s+", "", m.group(1)).upper()
                key = (doc.doc_id, page.page_number, std_code, line[:80])
                if key in seen:
                    continue
                seen.add(key)
                cid = "std_" + hashlib.sha1(str(key).encode("utf-8")).hexdigest()[:8]
                entries.append(
                    StandardsClauseEntry(
                        clause_id=cid,
                        standard_code=std_code,
                        clause_ref=m.group(1).strip(),
                        topic=doc.doc_role.value,
                        requirement_summary=line[:220],
                        source_doc_name=doc.doc_name,
                        source_page=page.page_number,
                        verified_in_uploaded_docs=True,
                        raw_excerpt=line[:360],
                    )
                )
    return entries
