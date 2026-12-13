"""Local case persistence for uploaded DPR PDFs under data/cases/<case_name>/."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pymupdf

from core.models import DocumentRecord, DocumentRole
from core.pdf_extractor import extract_pdf_document

DEFAULT_CASES_DIR = Path("data/cases")

_ROLE_CANONICAL_FILENAMES: Dict[DocumentRole, str] = {
    DocumentRole.MAIN_DPR: "Main_DPR.pdf",
    DocumentRole.SCHEDULE_A: "Schedule_A.pdf",
    DocumentRole.SCHEDULE_B: "Schedule_B.pdf",
    DocumentRole.SCHEDULE_C: "Schedule_C.pdf",
    DocumentRole.SCHEDULE_D: "Schedule_D.pdf",
}


def sanitize_case_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", (name or "").strip())
    cleaned = cleaned.strip("_-")
    return cleaned or "NHAI_DPR_Case"


def _sanitize_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._\-]+", "_", base)
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned


def validate_pdf_bytes(raw_bytes: bytes, filename: str) -> Tuple[bool, str, int]:
    """Validate that uploaded bytes represent a readable non-empty PDF."""
    if not raw_bytes:
        return False, f"'{filename}' is empty (0 bytes).", 0
    if not raw_bytes.lstrip()[:8].startswith(b"%PDF"):
        return False, f"'{filename}' does not have a valid %PDF header.", 0
    try:
        doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
        page_count = len(doc)
        doc.close()
        if page_count <= 0:
            return False, f"'{filename}' contains 0 pages.", 0
        return True, "OK", page_count
    except Exception as exc:
        return False, f"'{filename}' could not be parsed as a valid PDF ({exc}).", 0


def compute_corpus_key(docs: List[DocumentRecord], case_name: str | None = None) -> str:
    """Compute deterministic corpus key separating synthetic demo and real cases."""
    if docs and all(d.is_demo for d in docs):
        return "demo::NH753B_SYNTHETIC"

    parts = sorted(
        f"{d.doc_sha256 or d.doc_id}:{d.doc_role.name}:{d.doc_name}"
        for d in docs
        if not d.is_demo
    )
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
    if case_name:
        return f"case::{sanitize_case_name(case_name)}::{digest}"
    return f"corpus::{digest}"


def list_saved_cases(cases_dir: Path = DEFAULT_CASES_DIR) -> List[Dict[str, Any]]:
    if not cases_dir.exists():
        return []
    cases: List[Dict[str, Any]] = []
    for child in sorted(cases_dir.iterdir()):
        if not child.is_dir():
            continue
        meta_path = child / "case_metadata.json"
        if meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                if isinstance(meta, dict):
                    cases.append(meta)
                    continue
            except (OSError, json.JSONDecodeError):
                pass
        pdfs = sorted(p.name for p in child.glob("*.pdf"))
        if pdfs:
            cases.append(
                {
                    "case_name": child.name,
                    "documents": [{"stored_filename": p, "original_filename": p} for p in pdfs],
                    "updated_at": "",
                }
            )
    return cases


def case_exists(case_name: str, cases_dir: Path = DEFAULT_CASES_DIR) -> bool:
    case_path = cases_dir / sanitize_case_name(case_name)
    return case_path.exists() and (
        (case_path / "case_metadata.json").exists() or any(case_path.glob("*.pdf"))
    )


def save_uploaded_case(
    case_name: str,
    uploaded_items: List[Tuple[bytes, str, DocumentRole]],
    allow_update_existing: bool = False,
    cases_dir: Path = DEFAULT_CASES_DIR,
) -> Tuple[List[DocumentRecord], Dict[str, Any], List[str]]:
    """
    Validate, store original PDF bytes under data/cases/<case_name>/, and extract DocumentRecords.

    - Deduplicates by SHA-256 so re-uploading identical PDFs does not create duplicate files.
    - Prevents accidental overwriting of an existing case unless allow_update_existing=True.
    - Handles invalid PDFs gracefully per-file without corrupting valid files.
    """
    safe_name = sanitize_case_name(case_name)
    case_dir = cases_dir / safe_name
    meta_path = case_dir / "case_metadata.json"

    if case_exists(safe_name, cases_dir) and not allow_update_existing:
        raise FileExistsError(
            f"Saved case '{safe_name}' already exists. Enable 'Allow updating existing case' or choose a new case name."
        )

    case_dir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    existing_meta: Dict[str, Any] = {}
    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    existing_meta = loaded
        except (OSError, json.JSONDecodeError):
            existing_meta = {}

    existing_docs_by_sha: Dict[str, Dict[str, Any]] = {}
    for entry in existing_meta.get("documents", []):
        if isinstance(entry, dict) and entry.get("sha256"):
            existing_docs_by_sha[entry["sha256"]] = entry

    role_counts: Dict[DocumentRole, int] = {}
    for _, _, role in uploaded_items:
        role_counts[role] = role_counts.get(role, 0) + 1

    docs: List[DocumentRecord] = []
    stored_entries: List[Dict[str, Any]] = list(existing_meta.get("documents", []))
    known_stored_files = {e.get("stored_filename") for e in stored_entries if isinstance(e, dict)}
    warnings: List[str] = []

    for raw_bytes, orig_filename, role in uploaded_items:
        ok, msg, _ = validate_pdf_bytes(raw_bytes, orig_filename)
        if not ok:
            warnings.append(msg)
            continue

        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        # Deduplicate identical PDF bytes in the same case
        if sha256 in existing_docs_by_sha:
            prev = existing_docs_by_sha[sha256]
            prev_path = case_dir / prev["stored_filename"]
            if prev_path.exists():
                rec = extract_pdf_document(raw_bytes, orig_filename, explicit_role=role)
                docs.append(rec)
                # Update role/timestamp in metadata if changed, without duplicating file
                prev["doc_role"] = role.value
                prev["doc_role_name"] = role.name
                prev["last_seen_at"] = now_iso
                warnings.append(
                    f"'{orig_filename}' matches existing stored file '{prev['stored_filename']}' (deduplicated; no duplicate created)."
                )
                continue

        # Choose target stored filename without silently overwriting a different PDF
        canonical = _ROLE_CANONICAL_FILENAMES.get(role) if role_counts.get(role, 0) == 1 else None
        candidate_name = canonical or _sanitize_filename(orig_filename)
        target_path = case_dir / candidate_name

        if target_path.exists():
            existing_bytes_sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
            if existing_bytes_sha != sha256:
                stem = target_path.stem
                suffix = target_path.suffix or ".pdf"
                candidate_name = f"{stem}_{sha256[:6]}{suffix}"
                target_path = case_dir / candidate_name
                warnings.append(
                    f"Preserved existing file at '{canonical or orig_filename}'; saved new upload as '{candidate_name}'."
                )

        target_path.write_bytes(raw_bytes)
        rec = extract_pdf_document(raw_bytes, orig_filename, explicit_role=role)
        docs.append(rec)

        entry_record = {
            "doc_id": rec.doc_id,
            "original_filename": orig_filename,
            "stored_filename": candidate_name,
            "doc_role": role.value,
            "doc_role_name": role.name,
            "sha256": sha256,
            "size_bytes": len(raw_bytes),
            "page_count": rec.page_count,
            "total_chars": rec.total_chars,
            "uploaded_at": now_iso,
        }
        if candidate_name not in known_stored_files:
            stored_entries.append(entry_record)
            known_stored_files.add(candidate_name)
        else:
            stored_entries = [
                entry_record if e.get("stored_filename") == candidate_name else e
                for e in stored_entries
            ]
        existing_docs_by_sha[sha256] = entry_record

    if not docs and not existing_meta.get("documents"):
        raise ValueError("No valid PDF documents could be ingested from this upload.")

    corpus_key = compute_corpus_key(docs, case_name=safe_name) if docs else existing_meta.get("corpus_key", "")
    metadata: Dict[str, Any] = {
        "case_name": safe_name,
        "created_at": existing_meta.get("created_at", now_iso),
        "updated_at": now_iso,
        "corpus_key": corpus_key,
        "storage_note": "Single-machine local file storage only (not cloud backup or multi-user sync).",
        "documents": stored_entries,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    return docs, metadata, warnings


def load_saved_case(
    case_name: str, cases_dir: Path = DEFAULT_CASES_DIR
) -> Tuple[List[DocumentRecord], List[str], Dict[str, Any]]:
    """Reload saved PDFs from data/cases/<case_name>/ through the PyMuPDF extractor."""
    safe_name = sanitize_case_name(case_name)
    case_dir = cases_dir / safe_name
    meta_path = case_dir / "case_metadata.json"

    if not case_dir.exists():
        raise FileNotFoundError(f"Saved case directory '{case_dir}' does not exist.")

    metadata: Dict[str, Any] = {}
    if meta_path.exists():
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    metadata = loaded
        except (OSError, json.JSONDecodeError) as exc:
            metadata = {}
            warnings = [f"Could not read case_metadata.json ({exc}); scanning PDF files directly."]
        else:
            warnings = []
    else:
        warnings = ["case_metadata.json missing; scanning PDF files directly."]

    role_by_name = {r.name: r for r in DocumentRole}
    role_by_val = {r.value: r for r in DocumentRole}

    doc_entries = metadata.get("documents", [])
    if not doc_entries:
        doc_entries = [
            {"stored_filename": p.name, "original_filename": p.name}
            for p in sorted(case_dir.glob("*.pdf"))
        ]

    docs: List[DocumentRecord] = []
    for entry in doc_entries:
        stored_name = entry.get("stored_filename", "")
        orig_name = entry.get("original_filename") or stored_name
        pdf_path = case_dir / stored_name
        if not pdf_path.exists():
            warnings.append(f"Stored PDF '{stored_name}' is missing from '{case_dir}'.")
            continue
        raw_bytes = pdf_path.read_bytes()
        ok, msg, _ = validate_pdf_bytes(raw_bytes, orig_name)
        if not ok:
            warnings.append(msg)
            continue

        explicit_role = None
        if entry.get("doc_role_name") in role_by_name:
            explicit_role = role_by_name[entry["doc_role_name"]]
        elif entry.get("doc_role") in role_by_val:
            explicit_role = role_by_val[entry["doc_role"]]

        rec = extract_pdf_document(raw_bytes, orig_name, explicit_role=explicit_role)
        docs.append(rec)

    return docs, warnings, metadata
