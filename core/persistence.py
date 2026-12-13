"""Corpus-scoped JSON persistence for officer review statuses, remarks, and review history."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.models import DiscrepancyFinding, HumanVerification, ReviewStatus

DEFAULT_STATE_PATH = Path("data/scrutiny_state.json")


def _read_store(path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    if not path.exists():
        return {"schema_version": 2, "corpora": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"schema_version": 2, "corpora": {}}

    if not isinstance(data, dict):
        return {"schema_version": 2, "corpora": {}}

    if "corpora" in data and isinstance(data["corpora"], dict):
        return data

    # Migrate legacy flat v1 state safely without discarding old entries
    legacy_findings = {
        k: v for k, v in data.items() if isinstance(v, dict) and "review_status" in v
    }
    return {
        "schema_version": 2,
        "corpora": {"legacy_unscoped": {"findings": legacy_findings}} if legacy_findings else {},
    }


def _write_store(store: Dict[str, Any], path: Path = DEFAULT_STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(store, fp, indent=2)


def load_review_state(
    corpus_key: str, path: Path = DEFAULT_STATE_PATH
) -> Dict[str, Dict[str, Any]]:
    store = _read_store(path)
    corpus_bucket = store.get("corpora", {}).get(corpus_key, {})
    findings_map = corpus_bucket.get("findings", {})
    return findings_map if isinstance(findings_map, dict) else {}


def save_review_state(
    findings: List[DiscrepancyFinding],
    corpus_key: str,
    path: Path = DEFAULT_STATE_PATH,
) -> None:
    """Persist review decisions scoped to corpus_key while preserving history and orphaned records."""
    if not corpus_key:
        corpus_key = "default_unscoped"

    store = _read_store(path)
    corpora = store.setdefault("corpora", {})
    bucket = corpora.setdefault(corpus_key, {"findings": {}})
    saved_map: Dict[str, Dict[str, Any]] = bucket.setdefault("findings", {})

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    bucket["updated_at"] = now_iso

    for f in findings:
        prev = saved_map.get(f.finding_id, {})
        prev_history = list(prev.get("history", [])) if isinstance(prev.get("history"), list) else []

        has_human_input = (
            f.review_status != ReviewStatus.OPEN
            or f.human_verification != HumanVerification.PENDING
            or bool(f.reviewer_notes.strip())
        )
        changed = (
            prev.get("review_status") != f.review_status.value
            or prev.get("human_verification") != f.human_verification.value
            or prev.get("reviewer_notes", "") != f.reviewer_notes
        )

        # Only record/update if already persisted or officer changed something
        if not prev and not has_human_input:
            continue

        if changed:
            snap = {
                "timestamp": f.updated_at or now_iso,
                "review_status": f.review_status.value,
                "human_verification": f.human_verification.value,
                "reviewer_notes": f.reviewer_notes,
            }
            prev_history.append(snap)
            f.review_history = prev_history

        saved_map[f.finding_id] = {
            "finding_id": f.finding_id,
            "asset_label": f.asset_label,
            "title": f.title,
            "review_status": f.review_status.value,
            "human_verification": f.human_verification.value,
            "reviewer_notes": f.reviewer_notes,
            "updated_at": f.updated_at or now_iso,
            "history": prev_history,
        }

    _write_store(store, path)


def apply_saved_review_state(
    findings: List[DiscrepancyFinding],
    corpus_key: str,
    path: Path = DEFAULT_STATE_PATH,
) -> Tuple[List[DiscrepancyFinding], List[Dict[str, Any]]]:
    """
    Re-apply saved review decisions for corpus_key and return (findings, orphaned_reviews).

    Orphaned reviews (observations that no longer exist after reprocessing) are preserved on disk
    and returned separately so no human decision is silently lost.
    """
    saved = load_review_state(corpus_key, path)
    status_map = {s.value: s for s in ReviewStatus}
    verif_map = {v.value: v for v in HumanVerification}

    active_ids = {f.finding_id for f in findings}
    for f in findings:
        if f.finding_id in saved:
            rec = saved[f.finding_id]
            if rec.get("review_status") in status_map:
                f.review_status = status_map[rec["review_status"]]
            if rec.get("human_verification") in verif_map:
                f.human_verification = verif_map[rec["human_verification"]]
            f.reviewer_notes = rec.get("reviewer_notes", f.reviewer_notes)
            f.updated_at = rec.get("updated_at", f.updated_at)
            hist = rec.get("history", [])
            if isinstance(hist, list):
                f.review_history = list(hist)

    orphaned = [
        rec
        for fid, rec in saved.items()
        if fid not in active_ids and isinstance(rec, dict)
    ]
    return findings, orphaned
