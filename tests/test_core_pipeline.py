"""Automated regression tests for DPR Sentinel AI engineering intelligence pipeline."""

from __future__ import annotations

import io
from pathlib import Path

import openpyxl
import pytest

from core.case_store import case_exists, list_saved_cases, load_saved_case, save_uploaded_case
from core.chainage import chainage_distance_m, format_chainage_m, parse_chainage_mentions
from core.demo_data import generate_sample_nh753b_pdfs, load_demo_documents
from core.exporter import build_excel_report_bytes, findings_to_csv_bytes
from core.models import (
    ConflictCategory,
    DocumentRecord,
    DocumentRole,
    HumanVerification,
    PageText,
    ReviewStatus,
)
from core.pdf_extractor import extract_pdf_document
from core.persistence import apply_saved_review_state, save_review_state
from core.pipeline import run_scrutiny_pipeline


def test_chainage_normalization_formats():
    cases = [
        ("Major Bridge at Design Ch. 12+450 near Sagbara", 12450.0, "Design", "Km 12+450"),
        ("Existing Box Culvert at Ch. 24.300 near Dediapada", 24300.0, "Existing", "Km 24+300"),
        ("Culvert at Km 18/600", 18600.0, "Unspecified", "Km 18+600"),
        ("Existing Major Bridge at Existing Ch. 114+200", 114200.0, "Existing", "Km 114+200"),
    ]
    for text, expected_m, expected_sys, expected_lbl in cases:
        parsed = parse_chainage_mentions(text)
        assert len(parsed) >= 1, f"Failed to parse: {text}"
        c = parsed[0]
        assert c.start_m == expected_m
        assert c.chainage_system == expected_sys
        assert c.normalized_label == expected_lbl
        assert c.raw_text

    rng = parse_chainage_mentions("Service Road from Design Ch. 27+500 to Design Ch. 30+200")
    assert len(rng) == 1
    assert rng[0].is_range is True
    assert rng[0].start_m == 27500.0
    assert rng[0].end_m == 30200.0
    assert format_chainage_m(27500.0) == "Km 27+500"


def test_chainage_distance_and_overlap():
    d, rel = chainage_distance_m(12450.0, 12450.0, 12480.0, 12480.0)
    assert d == 30.0 and rel == "within_50m"

    d2, rel2 = chainage_distance_m(27500.0, 30200.0, 28800.0, 28800.0)
    assert d2 == 0.0 and rel2 == "contained"


def test_pdf_generation_and_pymupdf_extraction(tmp_path: Path):
    pdfs = generate_sample_nh753b_pdfs(tmp_path)
    assert len(pdfs) == 5

    docs = []
    for p in pdfs:
        doc = extract_pdf_document(str(p), p.name)
        assert doc.is_demo is False
        assert doc.page_count >= 1
        assert doc.total_chars > 100
        assert len(doc.doc_sha256) == 64
        docs.append(doc)

    roles = {d.doc_role for d in docs}
    assert {
        DocumentRole.SCHEDULE_A,
        DocumentRole.SCHEDULE_B,
        DocumentRole.SCHEDULE_C,
        DocumentRole.SCHEDULE_D,
        DocumentRole.MAIN_DPR,
    } <= roles

    result = run_scrutiny_pipeline(docs)
    assert result.has_real_data is True
    assert result.has_demo_data is False
    assert len(result.entities) >= 15
    assert len(result.clusters) >= 8
    assert len(result.findings) >= 6


def test_local_case_persistence_dedup_overwrite_and_corrupt_pdf(tmp_path: Path):
    pdf_dir = tmp_path / "src_pdfs"
    cases_dir = tmp_path / "cases"
    pdfs = generate_sample_nh753b_pdfs(pdf_dir)

    items = []
    for p in pdfs:
        doc = extract_pdf_document(str(p), p.name)
        items.append((p.read_bytes(), p.name, doc.doc_role))

    # Add an invalid PDF to verify graceful handling
    items_with_bad = items + [(b"NOT_A_PDF_BYTES", "corrupt.pdf", DocumentRole.UNKNOWN)]
    saved_docs, meta, warnings = save_uploaded_case(
        "NH-753B", items_with_bad, allow_update_existing=False, cases_dir=cases_dir
    )
    assert len(saved_docs) == 5
    assert any("corrupt.pdf" in w for w in warnings)
    assert case_exists("NH-753B", cases_dir=cases_dir)
    assert (cases_dir / "NH-753B" / "case_metadata.json").exists()
    assert (cases_dir / "NH-753B" / "Main_DPR.pdf").exists()
    assert (cases_dir / "NH-753B" / "Schedule_A.pdf").exists()

    # Prevent accidental overwrite when allow_update_existing=False
    with pytest.raises(FileExistsError):
        save_uploaded_case("NH-753B", items, allow_update_existing=False, cases_dir=cases_dir)

    # Deduplication when re-uploading identical bytes with allow_update_existing=True
    _, meta2, warnings2 = save_uploaded_case(
        "NH-753B", items, allow_update_existing=True, cases_dir=cases_dir
    )
    assert len(meta2["documents"]) == 5
    assert any("deduplicated" in w for w in warnings2)

    # Reload from disk
    listed = list_saved_cases(cases_dir=cases_dir)
    assert len(listed) == 1
    reloaded, load_warns, _ = load_saved_case("NH-753B", cases_dir=cases_dir)
    assert len(reloaded) == 5
    assert not load_warns


def test_corpus_scoped_review_persistence_and_history(tmp_path: Path):
    state_file = tmp_path / "scrutiny_state.json"
    demo_res = run_scrutiny_pipeline(load_demo_documents())
    real_pdfs = generate_sample_nh753b_pdfs(tmp_path / "real_pdfs")
    real_docs = [extract_pdf_document(str(p), p.name) for p in real_pdfs]
    real_res = run_scrutiny_pipeline(real_docs, case_name="NH-753B")

    assert demo_res.corpus_key == "demo::NH753B_SYNTHETIC"
    assert real_res.corpus_key.startswith("case::NH-753B::")
    assert demo_res.corpus_key != real_res.corpus_key

    # Update review on demo finding 0
    df0 = demo_res.findings[0]
    df0.review_status = ReviewStatus.UNDER_REVIEW
    df0.human_verification = HumanVerification.VERIFIED_ISSUE
    df0.reviewer_notes = "Demo check note"
    df0.updated_at = "2026-12-12 10:00 UTC"
    save_review_state(demo_res.findings, corpus_key=demo_res.corpus_key, path=state_file)

    # Update review on real finding 0 separately
    rf0 = real_res.findings[0]
    rf0.review_status = ReviewStatus.RESOLVED
    rf0.human_verification = HumanVerification.SCOPE_EXPLAINED
    rf0.reviewer_notes = "Real NH-753B officer remark"
    rf0.updated_at = "2026-12-12 10:05 UTC"
    save_review_state(real_res.findings, corpus_key=real_res.corpus_key, path=state_file)

    # Reload real findings -> real review intact, demo review did NOT overwrite real
    fresh_real = run_scrutiny_pipeline(real_docs, case_name="NH-753B")
    restored_real, orphans = apply_saved_review_state(
        fresh_real.findings, corpus_key=real_res.corpus_key, path=state_file
    )
    match = next(f for f in restored_real if f.finding_id == rf0.finding_id)
    assert match.review_status == ReviewStatus.RESOLVED
    assert match.reviewer_notes == "Real NH-753B officer remark"
    assert len(match.review_history) == 1
    assert orphans == []

    # Simulate observation disappearing after reprocessing -> preserved as orphan
    reduced_findings = [f for f in restored_real if f.finding_id != rf0.finding_id]
    _, orphans_after = apply_saved_review_state(
        reduced_findings, corpus_key=real_res.corpus_key, path=state_file
    )
    assert len(orphans_after) == 1
    assert orphans_after[0]["finding_id"] == rf0.finding_id


def test_major_bridge_162_850_classified_as_needs_human_verification():
    main_doc = DocumentRecord(
        doc_id="main_1",
        doc_name="NH 753B Draft DPR (Main Report)-R1.pdf",
        doc_role=DocumentRole.MAIN_DPR,
        page_count=1,
        total_chars=120,
        pages=[
            PageText(
                doc_id="main_1",
                doc_name="NH 753B Draft DPR (Main Report)-R1.pdf",
                doc_role=DocumentRole.MAIN_DPR,
                page_number=17,
                text="Note: It is noted during the traffic survey that major bridge at km 162+850 is closed for heavy commercial vehicles.",
                lines=[
                    "Note: It is noted during the traffic survey that major bridge at km 162+850 is closed for heavy commercial vehicles."
                ],
            )
        ],
    )
    sched_b = DocumentRecord(
        doc_id="sb_1",
        doc_name="Schedule B (NH-753B).pdf",
        doc_role=DocumentRole.SCHEDULE_B,
        page_count=1,
        total_chars=90,
        pages=[
            PageText(
                doc_id="sb_1",
                doc_name="Schedule B (NH-753B).pdf",
                doc_role=DocumentRole.SCHEDULE_B,
                page_number=41,
                text="Major Bridge at Design Ch. 133+100: 3 x 30.00 m span, total length 90.00 m, width 25.55 m.",
                lines=[
                    "Major Bridge at Design Ch. 133+100: 3 x 30.00 m span, total length 90.00 m, width 25.55 m."
                ],
            )
        ],
    )
    res = run_scrutiny_pipeline([main_doc, sched_b])
    obs_162 = [f for f in res.findings if "162+850" in f.asset_label or "162+850" in f.title]
    assert len(obs_162) == 1
    assert obs_162[0].conflict_category == ConflictCategory.NEEDS_VERIFICATION
    assert obs_162[0].classification_reason
    assert obs_162[0].suggested_action


def test_demo_pipeline_conflicts_and_provenance():
    demo_docs = load_demo_documents()
    result = run_scrutiny_pipeline(demo_docs)

    assert result.has_demo_data is True
    assert result.has_real_data is False

    categories = {f.conflict_category for f in result.findings}
    assert ConflictCategory.CONFIRMED_DISCREPANCY in categories
    assert ConflictCategory.POTENTIAL_INCONSISTENCY in categories
    assert ConflictCategory.MISSING_COVERAGE in categories
    assert ConflictCategory.NEEDS_VERIFICATION in categories

    for f in result.findings:
        assert f.requires_human_verification is True
        assert f.classification_reason
        assert f.suggested_action
        assert len(f.evidences) >= 1
        for ev in f.evidences:
            assert ev.doc_name
            assert ev.source_snippet


def test_export_excel_and_csv():
    demo_docs = load_demo_documents()
    res = run_scrutiny_pipeline(demo_docs)

    csv_bytes = findings_to_csv_bytes(res.findings)
    for col in (
        b"finding_id",
        b"finding_classification",
        b"classification_reason",
        b"suggested_human_action",
        b"source_document_and_page",
        b"compared_document_and_page",
        b"raw_engineering_values",
        b"normalized_engineering_values",
        b"original_extracted_text",
        b"matching_confidence",
        b"review_status",
    ):
        assert col in csv_bytes

    xlsx_bytes = build_excel_report_bytes(
        res.docs,
        res.entities,
        res.clusters,
        res.findings,
        res.standards_clauses,
        res.data_mode_label,
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    assert "Executive Summary" in wb.sheetnames
    assert "Scrutiny Observations" in wb.sheetnames
    assert "Linked Assets" in wb.sheetnames
    assert "Extracted Entities" in wb.sheetnames
    assert "Standards Excerpts" in wb.sheetnames
