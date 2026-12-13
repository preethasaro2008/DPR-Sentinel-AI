# DPR Sentinel AI — Engineering Entity Intelligence for DPR Scrutiny

Built for **NHAI Innovation Hackathon 8.0** (Pilot Corridor: **NH-753B, Gujarat — GJ/MH Border – Sagbara – Dediapada – Netrang**).

## Core Innovation
DPR Sentinel AI is not a generic PDF chatbot or text diff tool. It:
1. Extracts page-level text from multiple NHAI DPR PDFs (Schedules A, B, C, D, Main DPR, Technical Schedules) via **PyMuPDF**.
2. Parses highway engineering entities (structures, culverts, grade separators, facilities, alignments) and normalizes diverse Indian highway chainage notations (`Km 12+450`, `Ch. 24.300`, `Design Ch. 27+500 to 30+200`, `Existing Ch. 114+200`) while preserving verbatim original values.
3. Links records referring to the same real-world asset across documents using spatial chainage matching, structure taxonomy compatibility, and TF-IDF / fuzzy location similarity.
4. Distinguishes **Confirmed Value Mismatches**, **Potential Inconsistencies / Scope Differences**, **Uncertain Matches**, **Missing Cross-Document Coverage**, and **Standards Reference Verifications**.
5. Ranks findings by an **Impact-Aware Priority Score** and provides a confidence-aware human review workflow (`Open`, `Under Review`, `Resolved`, `Closed`) with side-by-side source page evidence and multi-sheet Excel / CSV export.

## Running Locally
```powershell
pip install -r requirements.txt
pytest
streamlit run app.py
```

## Governance & Engineering Safeguards
- Original extracted values are always preserved alongside normalized values.
- Every finding carries exact document name, role, physical PDF page number, and verbatim snippet.
- Uncertain links and scope differences are never auto-classified as confirmed violations.
- IRC/MoRTH compliance is never claimed unless substantiating Schedule D excerpts are verified; all AI observations require human officer verification.
- Synthetic pilot demo data is explicitly badged `SYNTHETIC DEMO SIMULATION` and kept strictly distinct from uploaded PDF extractions.
