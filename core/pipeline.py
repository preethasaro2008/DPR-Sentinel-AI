"""End-to-end analysis pipeline coordinating extraction, linking, conflict detection, and state restoration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from core.case_store import compute_corpus_key
from core.conflict_detector import detect_discrepancies
from core.entity_extractor import extract_entities_from_documents, extract_standards_clauses
from core.entity_linker import link_entities_into_clusters
from core.models import (
    AssetCluster,
    DiscrepancyFinding,
    DocumentRecord,
    ExtractedEntity,
    StandardsClauseEntry,
)
from core.persistence import apply_saved_review_state


@dataclass
class ScrutinyAnalysisResult:
    docs: List[DocumentRecord]
    entities: List[ExtractedEntity]
    clusters: List[AssetCluster]
    findings: List[DiscrepancyFinding]
    standards_clauses: List[StandardsClauseEntry]
    has_demo_data: bool
    has_real_data: bool
    corpus_key: str = ""
    case_name: str = ""
    orphaned_reviews: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def data_mode_label(self) -> str:
        if self.has_real_data and self.has_demo_data:
            return "MIXED: Uploaded Real DPR PDFs + Synthetic NH-753B Demo"
        if self.has_real_data:
            if self.case_name:
                return f"ACTUAL UPLOADED DPR DATA (Case: {self.case_name})"
            return "ACTUAL UPLOADED DPR DOCUMENT DATA"
        if self.has_demo_data:
            return "SYNTHETIC DEMO SIMULATION (NH-753B PILOT)"
        return "NO DOCUMENTS LOADED"


def run_scrutiny_pipeline(
    docs: List[DocumentRecord],
    case_name: str | None = None,
) -> ScrutinyAnalysisResult:
    entities = extract_entities_from_documents(docs)
    standards = extract_standards_clauses(docs)
    clusters = link_entities_into_clusters(entities)
    findings = detect_discrepancies(docs, clusters, standards)

    corpus_key = compute_corpus_key(docs, case_name=case_name)
    findings, orphaned = apply_saved_review_state(findings, corpus_key=corpus_key)

    return ScrutinyAnalysisResult(
        docs=docs,
        entities=entities,
        clusters=clusters,
        findings=findings,
        standards_clauses=standards,
        has_demo_data=any(d.is_demo for d in docs),
        has_real_data=any(not d.is_demo for d in docs),
        corpus_key=corpus_key,
        case_name=case_name or "",
        orphaned_reviews=orphaned,
    )
