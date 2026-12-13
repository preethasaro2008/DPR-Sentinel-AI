"""Excel (.xlsx) and CSV scrutiny report export for DPR Sentinel AI."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import List

import openpyxl
import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core.models import (
    AssetCluster,
    DiscrepancyFinding,
    DocumentRecord,
    ExtractedEntity,
    StandardsClauseEntry,
    finding_to_dict,
)


def findings_to_csv_bytes(findings: List[DiscrepancyFinding]) -> bytes:
    rows = [finding_to_dict(f) for f in findings]
    df = pd.DataFrame(rows)
    return df.to_csv(index=False).encode("utf-8-sig")


def _style_worksheet(ws, header_fill_hex: str = "134E4A") -> None:
    header_fill = PatternFill(start_color=header_fill_hex, end_color=header_fill_hex, fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    wrap_align = Alignment(vertical="top", wrap_text=True)

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", wrap_text=True)

    ws.freeze_panes = "A2"

    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)
        max_len = 12
        for row_idx in range(1, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if row_idx > 1:
                ws.cell(row=row_idx, column=col_idx).alignment = wrap_align
            if val is not None:
                line_max = max((len(line) for line in str(val).splitlines()), default=0)
                max_len = max(max_len, min(55, line_max + 3))
        ws.column_dimensions[col_letter].width = max_len


def build_excel_report_bytes(
    docs: List[DocumentRecord],
    entities: List[ExtractedEntity],
    clusters: List[AssetCluster],
    findings: List[DiscrepancyFinding],
    standards: List[StandardsClauseEntry],
    data_mode_label: str,
) -> bytes:
    """Create a multi-sheet formatted Excel scrutiny report."""
    wb = openpyxl.Workbook()

    # Sheet 1: Executive Summary
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"
    summary_rows = [
        ("Report Title", "DPR Sentinel AI – Engineering Entity Scrutiny Report"),
        ("Generated At (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")),
        ("Data Provenance Mode", data_mode_label),
        ("Total Documents Analyzed", len(docs)),
        ("Total Extracted Engineering Entities", len(entities)),
        ("Linked Real-World Asset Clusters", len(clusters)),
        ("Total Discrepancy & Verification Findings", len(findings)),
        ("Confirmed Discrepancies", sum(1 for f in findings if f.effective_conflict_category.name == "CONFIRMED_DISCREPANCY")),
        ("Potential Inconsistencies", sum(1 for f in findings if f.effective_conflict_category.name == "POTENTIAL_INCONSISTENCY")),
        ("Missing Cross-Document Coverage", sum(1 for f in findings if f.effective_conflict_category.name == "MISSING_COVERAGE")),
        ("Needs Human Verification", sum(1 for f in findings if f.effective_conflict_category.name == "NEEDS_VERIFICATION")),
        ("Extraction / Matching Failures", sum(1 for f in findings if f.effective_conflict_category.name == "EXTRACTION_FAILURE")),
        ("Open / Under Review Items", sum(1 for f in findings if f.review_status.value in ("Open", "Under Review"))),
        ("Resolved / Closed Items", sum(1 for f in findings if f.review_status.value in ("Resolved", "Closed"))),
        (
            "Governance Disclaimer",
            "AI-generated findings require human officer verification against original PDFs and approved GADs before formal NHAI scrutiny notices.",
        ),
    ]
    ws_sum.append(["Metric", "Value"])
    for k, v in summary_rows:
        ws_sum.append([k, v])
    _style_worksheet(ws_sum, "1E293B")

    # Sheet 2: Discrepancy Observations
    ws_obs = wb.create_sheet("Scrutiny Observations")
    obs_rows = [finding_to_dict(f) for f in findings]
    if obs_rows:
        headers = list(obs_rows[0].keys())
        ws_obs.append(headers)
        for row in obs_rows:
            ws_obs.append([row[h] for h in headers])
    else:
        ws_obs.append(["Info"])
        ws_obs.append(["No discrepancies generated."])
    _style_worksheet(ws_obs, "134E4A")

    # Sheet 3: Linked Asset Clusters
    ws_ast = wb.create_sheet("Linked Assets")
    ws_ast.append(
        [
            "Cluster ID",
            "Asset Label",
            "Canonical Type",
            "Category",
            "Chainage",
            "Location",
            "Records Count",
            "Documents Present",
            "Link Confidence",
            "Link Tier",
            "Is Demo",
        ]
    )
    for c in clusters:
        ws_ast.append(
            [
                c.cluster_id,
                c.canonical_label,
                c.asset_type_canonical,
                c.asset_category,
                c.representative_chainage_label,
                c.location_name,
                len(c.entities),
                ", ".join(c.document_roles_present),
                c.link_confidence,
                c.link_tier,
                c.is_demo,
            ]
        )
    _style_worksheet(ws_ast, "0F766E")

    # Sheet 4: Raw + Normalized Extracted Entities
    ws_ent = wb.create_sheet("Extracted Entities")
    ws_ent.append(
        [
            "Entity ID",
            "Document",
            "Role",
            "Page",
            "Line",
            "Raw Type",
            "Canonical Type",
            "Raw Chainage",
            "Normalized Chainage",
            "Chainage System",
            "Raw Dimensions",
            "Span Count",
            "Span Length (m)",
            "Total Length (m)",
            "Width (m)",
            "VC (m)",
            "Raw Cost",
            "Normalized Cost (Cr)",
            "Location",
            "Standards Cited",
            "Confidence",
            "Needs Human Review",
            "Source Snippet",
            "Is Demo",
        ]
    )
    for e in entities:
        ws_ent.append(
            [
                e.entity_id,
                e.doc_name,
                e.doc_role.value,
                e.page_number,
                e.line_number,
                e.asset_type_raw,
                e.asset_type_canonical,
                e.raw_chainage,
                e.normalized_chainage_label,
                e.chainage_system,
                e.raw_dimensions,
                e.span_count,
                e.span_length_m,
                e.total_length_m,
                e.width_m,
                e.vertical_clearance_m,
                e.raw_cost,
                e.normalized_cost_cr,
                e.location_name,
                ", ".join(e.standards_cited),
                e.extraction_confidence,
                e.needs_human_review,
                e.source_snippet,
                e.is_demo,
            ]
        )
    _style_worksheet(ws_ent, "334155")

    # Sheet 5: Verified Standards Clauses
    ws_std = wb.create_sheet("Standards Excerpts")
    ws_std.append(
        ["Clause ID", "Standard Code", "Reference", "Source Document", "Page", "Verified in Docs", "Excerpt"]
    )
    for s in standards:
        ws_std.append(
            [
                s.clause_id,
                s.standard_code,
                s.clause_ref,
                s.source_doc_name,
                s.source_page,
                s.verified_in_uploaded_docs,
                s.raw_excerpt,
            ]
        )
    _style_worksheet(ws_std, "92400E")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
