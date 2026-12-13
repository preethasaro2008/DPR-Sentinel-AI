"""PDF text extraction using PyMuPDF with exact page-level provenance."""

from __future__ import annotations

import hashlib
import re
from typing import BinaryIO, Union

import pymupdf  # PyMuPDF

from core.models import DocumentRecord, DocumentRole, PageText


def _match_role_text(text: str) -> DocumentRole | None:
    low = text.lower()
    if re.search(r"schedule[\s_\-]*a\b|site\s+of\s+the\s+project|existing\s+alignment", low):
        return DocumentRole.SCHEDULE_A
    if re.search(r"schedule[\s_\-]*b\b|development\s+of\s+the\s+project\s+highway", low):
        return DocumentRole.SCHEDULE_B
    if re.search(r"schedule[\s_\-]*c\b|project\s+facilities", low):
        return DocumentRole.SCHEDULE_C
    if re.search(r"schedule[\s_\-]*d\b|specifications\s+and\s+standards", low):
        return DocumentRole.SCHEDULE_D
    if re.search(r"technical\s+schedule", low):
        return DocumentRole.TECHNICAL_SCHEDULE
    if re.search(r"main\s+dpr|detailed\s+project\s+report|executive\s+summary|cost\s+estimate", low):
        return DocumentRole.MAIN_DPR
    if re.search(r"drawing|gad|alignment\s+plan|strip\s+plan|addend", low):
        return DocumentRole.DRAWING_ADDENDUM
    return None


def infer_document_role(filename: str, sample_text: str = "") -> DocumentRole:
    """Infer NHAI DPR document role from filename first, then opening title/header text."""
    for candidate in (filename, sample_text[:350], sample_text[:1500]):
        if candidate:
            matched = _match_role_text(candidate)
            if matched is not None:
                return matched
    return DocumentRole.UNKNOWN


def _clean_page_lines(raw_text: str) -> list[str]:
    lines: list[str] = []
    for raw_line in raw_text.splitlines():
        cleaned = re.sub(r"\s+", " ", raw_line).strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def extract_pdf_document(
    file_source: Union[bytes, str, BinaryIO],
    filename: str,
    explicit_role: DocumentRole | None = None,
) -> DocumentRecord:
    """Extract page-by-page text from a PDF using PyMuPDF, preserving 1-indexed page numbers."""
    if isinstance(file_source, str):
        doc = pymupdf.open(file_source)
        with open(file_source, "rb") as f:
            raw_bytes = f.read()
    elif isinstance(file_source, (bytes, bytearray)):
        raw_bytes = bytes(file_source)
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
    else:
        raw_bytes = file_source.read()
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")

    digest = hashlib.sha1(raw_bytes + filename.encode("utf-8", errors="ignore")).hexdigest()[:10]
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    doc_id = f"doc_{digest}"

    first_pages_text = ""
    for i in range(min(3, len(doc))):
        first_pages_text += "\n" + doc[i].get_text("text")

    role = explicit_role if explicit_role and explicit_role != DocumentRole.UNKNOWN else infer_document_role(
        filename, first_pages_text
    )

    pages: list[PageText] = []
    total_chars = 0
    empty_pages = 0

    for idx in range(len(doc)):
        page = doc[idx]
        # Use block sorting for cleaner reading order on multi-column / table pages
        blocks = page.get_text("blocks")
        blocks_sorted = sorted(blocks, key=lambda b: (round(b[1] / 8.0), b[0]))
        block_texts = [b[4].strip() for b in blocks_sorted if len(b) > 4 and isinstance(b[4], str) and b[4].strip()]
        text = "\n".join(block_texts) if block_texts else page.get_text("text")
        lines = _clean_page_lines(text)
        normalized_text = "\n".join(lines)
        total_chars += len(normalized_text)
        if not normalized_text:
            empty_pages += 1
        pages.append(
            PageText(
                doc_id=doc_id,
                doc_name=filename,
                doc_role=role,
                page_number=idx + 1,
                text=normalized_text,
                lines=lines,
                is_demo=False,
            )
        )

    ingest_notes = ""
    if empty_pages == len(doc) and len(doc) > 0:
        ingest_notes = (
            "No selectable text detected (likely scanned/image-only PDF). OCR is not enabled in local lightweight mode."
        )
    elif empty_pages > 0:
        ingest_notes = f"{empty_pages} of {len(doc)} pages had no extractable text layer."

    page_count = len(doc)
    doc.close()

    return DocumentRecord(
        doc_id=doc_id,
        doc_name=filename,
        doc_role=role,
        page_count=page_count,
        total_chars=total_chars,
        pages=pages,
        is_demo=False,
        ingest_notes=ingest_notes,
        doc_sha256=sha256,
    )
