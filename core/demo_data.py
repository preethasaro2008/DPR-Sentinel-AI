"""Synthetic NH-753B Pilot Simulation & Sample PDF Generator (clearly tagged as Demo Data)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pymupdf

from core.models import DocumentRecord, DocumentRole, PageText

# Clearly labeled synthetic pilot corpus modeled on NH-753B (GJ/MH Border - Sagbara - Dediapada - Netrang)
DEMO_DOCUMENTS_TEXT: Dict[str, Dict[str, object]] = {
    "DEMO_NH753B_Schedule_A_Site_Alignment.pdf": {
        "role": DocumentRole.SCHEDULE_A,
        "pages": [
            (
                "SCHEDULE A – SITE OF THE PROJECT (SYNTHETIC DEMO SIMULATION)\n"
                "Project: Rehabilitation and Upgradation of NH-753B from GJ/MH Border – Sagbara – Dediapada – Netrang (Gujarat)\n"
                "1. Alignment Overview: Total design length 54.200 km from Design Ch. 0+000 (GJ/MH Border) to Design Ch. 54+200 (Netrang).\n"
                "2. Existing Major Bridge at Existing Ch. 114+200 (Design Ch. 12+450) near Sagbara over Tapi Tributary: 2 x 25.0 m span, width 7.5 m, distressed deck.\n"
                "3. Existing Minor Bridge at Km 18+600 near Selamba: 2 x 12.0 m span, width 7.5 m.\n"
                "4. Existing Box Culvert at Ch. 24.300 near Dediapada: 1 x 3.0 m x 2.0 m, silted ventway.\n"
                "5. Existing Pipe Culvert at Km 31+150: 2 x 1.2 m dia HPC."
            ),
            (
                "SCHEDULE A – ANNEXURE II: EXISTING JUNCTIONS & RIGHT OF WAY (SYNTHETIC DEMO)\n"
                "6. Major Junction at Design Ch. 13+100 near Sagbara Town (SH-165 crossing), ROW 45 m.\n"
                "7. Existing ROB at Km 42+700 near Netrang Railway Crossing (Level Crossing LC-18).\n"
                "8. Minor Junction at Ch. 36+500 near Dediapada Bypass junction.\n"
                "9. Existing Retaining Wall / RE Wall along ghat section from Design Ch. 20+100 to Design Ch. 21+400 (L = 1300 m)."
            ),
        ],
    },
    "DEMO_NH753B_Schedule_B_Development_Requirements.pdf": {
        "role": DocumentRole.SCHEDULE_B,
        "pages": [
            (
                "SCHEDULE B – DEVELOPMENT OF THE PROJECT HIGHWAY (SYNTHETIC DEMO SIMULATION)\n"
                "Corridor: NH-753B (GJ/MH Border – Sagbara – Dediapada – Netrang), 4-Lane with Paved Shoulders.\n"
                "1. Major Bridge at Design Ch. 12+450 near Sagbara: Proposed 3 x 25.0 m span, overall deck width 16.0 m, IRC:6-2017 Class 70R loading.\n"
                "2. Minor Bridge at Km 18+600 near Selamba: Proposed 2 x 15.0 m span, deck width 12.0 m, MoRTH Clause 2200.\n"
                "3. Box Culvert at Km 24+300 near Dediapada: Proposed reconstruction 2 x 4.0 m x 3.0 m, overall width 24.0 m.\n"
                "4. VUP (Vehicular Underpass) at Design Ch. 28+800 near Dediapada: 1 x 20.0 m span, vertical clearance 5.5 m, width 24.0 m, IRC:SP:84-2019."
            ),
            (
                "SCHEDULE B – STRUCTURES & GRADE SEPARATORS (SYNTHETIC DEMO)\n"
                "5. Minor Bridge at Km 34+900 near Chikda: Proposed 4 x 18.0 m span (L = 72.0 m), deck width 12.5 m.\n"
                "6. ROB at Km 42+700 near Netrang: Proposed 1 x 36.0 m bow-string span + 2 x 24.0 m approach spans, vertical clearance 6.5 m, width 16.0 m.\n"
                "7. Service Road from Design Ch. 27+500 to Design Ch. 30+200 near Dediapada: 2-lane width 7.0 m both sides, IRC:SP:84-2019.\n"
                "8. Toll Plaza at Design Ch. 38+400 near Netrang: 8-lane fee plaza with WIM and ETC."
            ),
        ],
    },
    "DEMO_NH753B_Schedule_C_Project_Facilities.pdf": {
        "role": DocumentRole.SCHEDULE_C,
        "pages": [
            (
                "SCHEDULE C – PROJECT FACILITIES (SYNTHETIC DEMO SIMULATION)\n"
                "Project: NH-753B GJ/MH Border – Sagbara – Dediapada – Netrang.\n"
                "1. Toll Plaza at Design Ch. 38+400 near Netrang: 8-lane toll plaza, administrative block, Rs. 14.20 Cr.\n"
                "2. Wayside Amenity at Km 22+500 near Dediapada: Parking, EV charging, trauma aid post, Rs. 6.50 Cr.\n"
                "3. Bus Bay at Design Ch. 13+250 near Sagbara (both sides), IRC:SP:84-2019.\n"
                "4. Truck Lay-by at Km 46+100 near Netrang: 15-truck capacity both sides.\n"
                "Note: Pipe Culvert and bridge details are governed by Schedule B."
            )
        ],
    },
    "DEMO_NH753B_Schedule_D_Specifications_Standards.pdf": {
        "role": DocumentRole.SCHEDULE_D,
        "pages": [
            (
                "SCHEDULE D – SPECIFICATIONS AND STANDARDS (SYNTHETIC DEMO SIMULATION)\n"
                "1. Manual of Specifications and Standards for Four Laning of Highways: IRC:SP:84-2019 shall govern geometric design, service roads (minimum width 7.0 m), and VUP vertical clearance (minimum 5.5 m).\n"
                "2. Bridge Loadings & Substructure: IRC:6-2017 shall apply for Class A and Class 70R live loads on all Major and Minor Bridges.\n"
                "3. Concrete & Bridge Works: MoRTH Clause 2200 and IRC:112-2020 shall govern structural concrete, deck slabs, and bearings.\n"
                "4. Bridge Classification: Structures with total length > 60 m between abutment faces shall be classified as Major Bridges."
            )
        ],
    },
    "DEMO_NH753B_Main_DPR_Report_Excerpts.pdf": {
        "role": DocumentRole.MAIN_DPR,
        "pages": [
            (
                "MAIN DPR REPORT – CHAPTER 4: STRUCTURES & ENGINEERING PROPOSAL (SYNTHETIC DEMO)\n"
                "NH-753B Gujarat (GJ/MH Border – Sagbara – Dediapada – Netrang)\n"
                "1. Major Bridge at Design Ch. 12+450 near Sagbara: Proposed 2 x 30.0 m span, deck width 16.0 m, Estimated Cost Rs. 18.40 Cr, IRC:6-2017.\n"
                "2. Minor Bridge at Km 18+600 near Selamba: Proposed 2 x 15.0 m span, deck width 16.0 m, Cost Rs. 7.80 Cr.\n"
                "3. Box Culvert at Km 24+300 near Dediapada: Proposed 2 x 4.0 m x 3.0 m, width 12.0 m, Cost Rs. 1.45 Cr.\n"
                "4. LVUP (Light Vehicular Underpass) at Design Ch. 28+800 near Dediapada: 1 x 12.0 m span, vertical clearance 4.0 m, width 24.0 m, Cost Rs. 11.20 Cr."
            ),
            (
                "MAIN DPR REPORT – CHAPTER 7: COST ABSTRACT & FACILITIES (SYNTHETIC DEMO)\n"
                "5. Major Bridge at Existing Ch. 114+200 near Sagbara: Block Cost Rs. 24.10 Cr (includes approach RE wall).\n"
                "6. ROB at Km 42+700 near Netrang: 1 x 36.0 m span, vertical clearance 6.5 m, width 16.0 m, Cost Rs. 34.60 Cr, IRC:SP:87-2019.\n"
                "7. Major Bridge at Km 49+800 near Netrang (Karjan Nala): 3 x 25.0 m span, width 16.0 m, Cost Rs. 21.50 Cr.\n"
                "8. Toll Plaza at Design Ch. 38+400 near Netrang: Estimated Cost Rs. 19.80 Cr.\n"
                "9. Wayside Amenity at Km 06+200 near GJ/MH Border: Proposed Rest Area, Cost Rs. 5.90 Cr.\n"
                "10. Pipe Culvert at Km 31+180: Proposed reconstruction 2 x 1.2 m HPC, Cost Rs. 0.42 Cr."
            ),
        ],
    },
}


def load_demo_documents() -> List[DocumentRecord]:
    """Build in-memory synthetic NH-753B DPR DocumentRecords clearly tagged is_demo=True."""
    docs: List[DocumentRecord] = []
    for idx, (fname, spec) in enumerate(DEMO_DOCUMENTS_TEXT.items(), start=1):
        role = spec["role"]
        raw_pages: List[str] = spec["pages"]  # type: ignore[assignment]
        doc_id = f"demo_doc_{idx}"
        pages: List[PageText] = []
        total_chars = 0
        for p_num, p_text in enumerate(raw_pages, start=1):
            lines = [ln.strip() for ln in p_text.splitlines() if ln.strip()]
            total_chars += len(p_text)
            pages.append(
                PageText(
                    doc_id=doc_id,
                    doc_name=fname,
                    doc_role=role,  # type: ignore[arg-type]
                    page_number=p_num,
                    text=p_text,
                    lines=lines,
                    is_demo=True,
                )
            )
        docs.append(
            DocumentRecord(
                doc_id=doc_id,
                doc_name=fname,
                doc_role=role,  # type: ignore[arg-type]
                page_count=len(pages),
                total_chars=total_chars,
                pages=pages,
                is_demo=True,
                ingest_notes="SYNTHETIC DEMO DATA — Simulated NH-753B excerpts for prototype demonstration.",
            )
        )
    return docs


def generate_sample_nh753b_pdfs(output_dir: str | Path) -> List[Path]:
    """Render genuine multi-page PDF files into output_dir so PyMuPDF upload can be tested end-to-end."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    generated: List[Path] = []

    for fname, spec in DEMO_DOCUMENTS_TEXT.items():
        pdf_path = out_path / fname
        pdf = pymupdf.open()
        raw_pages: List[str] = spec["pages"]  # type: ignore[assignment]
        for p_idx, page_text in enumerate(raw_pages, start=1):
            page = pdf.new_page(width=595, height=842)
            header = f"NH-753B Pilot Sample PDF | {fname} | Page {p_idx}"
            page.insert_text((45, 42), header, fontsize=9, color=(0.35, 0.35, 0.35))
            y = 75
            for line in page_text.splitlines():
                # Simple word wrap at ~82 chars
                words = line.split()
                cur = ""
                for w in words:
                    if len(cur) + len(w) + 1 > 82:
                        page.insert_text((45, y), cur, fontsize=10.5, color=(0.1, 0.1, 0.1))
                        y += 16
                        cur = w
                    else:
                        cur = f"{cur} {w}".strip()
                if cur:
                    page.insert_text((45, y), cur, fontsize=10.5, color=(0.1, 0.1, 0.1))
                    y += 20
        pdf.save(str(pdf_path))
        pdf.close()
        generated.append(pdf_path)

    return generated
