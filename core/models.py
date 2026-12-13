"""Data models and enumerations for DPR Sentinel AI."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class DocumentRole(str, Enum):
    SCHEDULE_A = "Schedule A – Project Site & Alignment"
    SCHEDULE_B = "Schedule B – Development Requirements"
    SCHEDULE_C = "Schedule C – Project Facilities"
    SCHEDULE_D = "Schedule D – Specifications & Standards"
    MAIN_DPR = "Main DPR Report"
    TECHNICAL_SCHEDULE = "Technical Schedule"
    DRAWING_ADDENDUM = "Drawing / Additional Report"
    UNKNOWN = "Unclassified DPR Document"


class ConflictCategory(str, Enum):
    CONFIRMED_DISCREPANCY = "Confirmed Discrepancy"
    POTENTIAL_INCONSISTENCY = "Potential Inconsistency"
    MISSING_COVERAGE = "Missing Cross-Document Coverage"
    NEEDS_VERIFICATION = "Needs Human Verification"
    EXTRACTION_FAILURE = "Extraction / Matching Failure"


class Severity(str, Enum):
    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"
    INFO = "Info"


class ReviewStatus(str, Enum):
    OPEN = "Open"
    UNDER_REVIEW = "Under Review"
    RESOLVED = "Resolved"
    CLOSED = "Closed"


class HumanVerification(str, Enum):
    PENDING = "Pending Human Review"
    VERIFIED_ISSUE = "Verified Discrepancy"
    SCOPE_EXPLAINED = "Explained by Scope / Phasing"
    FALSE_POSITIVE = "False Positive / Extraction Noise"


@dataclass
class PageText:
    doc_id: str
    doc_name: str
    doc_role: DocumentRole
    page_number: int  # 1-indexed physical PDF page number
    text: str
    lines: List[str] = field(default_factory=list)
    is_demo: bool = False


@dataclass
class DocumentRecord:
    doc_id: str
    doc_name: str
    doc_role: DocumentRole
    page_count: int
    total_chars: int
    pages: List[PageText] = field(default_factory=list)
    is_demo: bool = False
    ingest_notes: str = ""
    doc_sha256: str = ""


@dataclass
class ChainageSpan:
    raw_text: str
    start_m: Optional[float]
    end_m: Optional[float]
    is_range: bool
    chainage_system: str  # "Design", "Existing", "Unspecified"
    normalized_label: str
    parse_confidence: float


@dataclass
class ExtractedEntity:
    entity_id: str
    doc_id: str
    doc_name: str
    doc_role: DocumentRole
    page_number: int
    line_number: int
    source_snippet: str

    # Core asset identity
    asset_type_raw: str
    asset_type_canonical: str
    asset_category: str  # Bridge, Cross-Drainage, Grade Separator, Facility, Pavement, Alignment, Utility/Drain

    # Chainage (raw preserved + normalized)
    raw_chainage: str
    normalized_start_m: Optional[float]
    normalized_end_m: Optional[float]
    normalized_chainage_label: str
    chainage_system: str  # Design / Existing / Unspecified

    # Engineering parameters (raw preserved + normalized)
    raw_dimensions: str = ""
    raw_span_config: str = ""
    span_count: Optional[int] = None
    span_length_m: Optional[float] = None
    total_length_m: Optional[float] = None
    width_m: Optional[float] = None
    vertical_clearance_m: Optional[float] = None
    carriageway_config: str = ""

    raw_quantity: str = ""
    normalized_quantity: Optional[float] = None
    quantity_unit: str = ""

    raw_cost: str = ""
    normalized_cost_cr: Optional[float] = None

    location_name: str = ""
    standards_cited: List[str] = field(default_factory=list)

    # Confidence & provenance flags
    extraction_confidence: float = 0.0
    confidence_reasons: List[str] = field(default_factory=list)
    needs_human_review: bool = True
    is_demo: bool = False


@dataclass
class AssetLinkEdge:
    source_entity_id: str
    target_entity_id: str
    similarity_score: float
    chainage_score: float
    type_score: float
    text_score: float
    rationale: str


@dataclass
class AssetCluster:
    cluster_id: str
    canonical_label: str
    asset_type_canonical: str
    asset_category: str
    representative_chainage_label: str
    start_m: Optional[float]
    end_m: Optional[float]
    location_name: str
    entities: List[ExtractedEntity] = field(default_factory=list)
    edges: List[AssetLinkEdge] = field(default_factory=list)
    link_confidence: float = 0.0
    link_tier: str = "Uncertain"  # High, Medium, Uncertain
    document_roles_present: List[str] = field(default_factory=list)
    is_demo: bool = False


@dataclass
class EvidenceItem:
    doc_id: str
    doc_name: str
    doc_role: str
    page_number: int
    line_number: int
    entity_id: str
    raw_value: str
    normalized_value: str
    source_snippet: str
    extraction_confidence: float


@dataclass
class DiscrepancyFinding:
    finding_id: str
    cluster_id: str
    asset_label: str
    chainage_label: str
    attribute_name: str
    conflict_category: ConflictCategory
    severity: Severity
    priority_score: float  # 0 to 100
    priority_tier: str  # P1 - Immediate, P2 - High, P3 - Moderate, P4 - Advisory
    impact_dimensions: List[str]

    title: str
    observation_text: str
    ai_caveat: str
    confidence: float
    requires_human_verification: bool = True

    classification_reason: str = ""
    suggested_action: str = ""

    evidences: List[EvidenceItem] = field(default_factory=list)
    review_status: ReviewStatus = ReviewStatus.OPEN
    human_verification: HumanVerification = HumanVerification.PENDING
    reviewer_notes: str = ""
    updated_at: str = ""
    review_history: List[Dict[str, str]] = field(default_factory=list)
    is_demo: bool = False

    @property
    def effective_conflict_category(self) -> ConflictCategory:
        """Promote officer-verified findings without erasing AI classification."""
        if self.human_verification == HumanVerification.VERIFIED_ISSUE:
            return ConflictCategory.CONFIRMED_DISCREPANCY
        return self.conflict_category


@dataclass
class StandardsClauseEntry:
    clause_id: str
    standard_code: str
    clause_ref: str
    topic: str
    requirement_summary: str
    source_doc_name: str
    source_page: Optional[int]
    verified_in_uploaded_docs: bool
    raw_excerpt: str


def finding_to_dict(f: DiscrepancyFinding) -> Dict[str, Any]:
    primary_ev = f.evidences[0] if f.evidences else None
    compared_evs = f.evidences[1:] if len(f.evidences) > 1 else []

    source_doc_page = (
        f"{primary_ev.doc_name} (p.{primary_ev.page_number})" if primary_ev else "N/A"
    )
    compared_doc_pages = (
        " | ".join(f"{e.doc_name} (p.{e.page_number})" for e in compared_evs)
        if compared_evs
        else "None"
    )
    original_text = (
        " || ".join(f"[{e.doc_name} p.{e.page_number}] {e.source_snippet}" for e in f.evidences)
        if f.evidences
        else ""
    )
    raw_values = (
        " | ".join(f"{e.doc_name}: {e.raw_value}" for e in f.evidences)
        if f.evidences
        else ""
    )
    normalized_values = (
        " | ".join(f"{e.doc_name}: {e.normalized_value}" for e in f.evidences)
        if f.evidences
        else ""
    )

    return {
        "finding_id": f.finding_id,
        "cluster_id": f.cluster_id,
        "asset_label": f.asset_label,
        "chainage_label": f.chainage_label,
        "attribute_name": f.attribute_name,
        "finding_classification": f.effective_conflict_category.value,
        "ai_finding_classification": f.conflict_category.value,
        "classification_reason": f.classification_reason,
        "suggested_human_action": f.suggested_action,
        "severity": f.severity.value,
        "priority_score": round(f.priority_score, 1),
        "priority_tier": f.priority_tier,
        "impact_dimensions": ", ".join(f.impact_dimensions),
        "title": f.title,
        "observation_text": f.observation_text,
        "ai_caveat": f.ai_caveat,
        "matching_confidence": round(f.confidence, 2),
        "requires_human_verification": f.requires_human_verification,
        "source_document_and_page": source_doc_page,
        "compared_document_and_page": compared_doc_pages,
        "raw_engineering_values": raw_values,
        "normalized_engineering_values": normalized_values,
        "original_extracted_text": original_text,
        "review_status": f.review_status.value,
        "human_verification": f.human_verification.value,
        "reviewer_notes": f.reviewer_notes,
        "last_updated": f.updated_at,
        "review_history_count": len(f.review_history),
        "source_refs": " | ".join(
            f"{e.doc_name} (p.{e.page_number}): {e.raw_value}" for e in f.evidences
        ),
        "is_demo": f.is_demo,
    }
