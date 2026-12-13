"""Conflict Intelligence, Document-Role-Aware Validation, and Impact-Aware Prioritization."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from core.chainage import chainage_distance_m
from core.models import (
    AssetCluster,
    ConflictCategory,
    DiscrepancyFinding,
    DocumentRecord,
    DocumentRole,
    EvidenceItem,
    ExtractedEntity,
    Severity,
    StandardsClauseEntry,
)

# Narrative/survey context markers where an asset mention cannot be assumed to be a Schedule B table omission
_NARRATIVE_CONTEXT_RE = re.compile(
    r"\b(?:noted\s+during|traffic\s+survey|closed\s+for\s+heavy|note:|chapter|summary|total\s+number|clause\s+no\.|shall\s+be\s+provided|minimum\s+\d+%)\b",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _asset_criticality_bonus(asset_type: str) -> float:
    high_impact = {"Major Bridge", "ROB", "RUB", "Flyover", "VUP", "Bypass / Realignment", "Toll Plaza"}
    med_impact = {"Minor Bridge", "LVUP", "SVUP", "PUP", "Major Junction", "Retaining Wall / RE Wall"}
    if asset_type in high_impact:
        return 18.0
    if asset_type in med_impact:
        return 12.0
    return 6.0


def _compute_priority(
    category: ConflictCategory,
    severity: Severity,
    asset_type: str,
    confidence: float,
    num_docs: int,
) -> Tuple[float, str]:
    sev_base = {
        Severity.CRITICAL: 58.0,
        Severity.HIGH: 46.0,
        Severity.MEDIUM: 32.0,
        Severity.LOW: 18.0,
        Severity.INFO: 10.0,
    }[severity]

    cat_bonus = {
        ConflictCategory.CONFIRMED_DISCREPANCY: 16.0,
        ConflictCategory.POTENTIAL_INCONSISTENCY: 10.0,
        ConflictCategory.MISSING_COVERAGE: 9.0,
        ConflictCategory.NEEDS_VERIFICATION: 5.0,
        ConflictCategory.EXTRACTION_FAILURE: 4.0,
    }[category]

    crit_bonus = _asset_criticality_bonus(asset_type)
    doc_bonus = min(8.0, max(0, num_docs - 1) * 4.0)
    conf_adj = (confidence - 0.5) * 10.0

    score = max(5.0, min(99.0, round(sev_base + cat_bonus + crit_bonus + doc_bonus + conf_adj, 1)))
    if score >= 80.0:
        tier = "P1 – Immediate Scrutiny"
    elif score >= 60.0:
        tier = "P2 – High Priority"
    elif score >= 40.0:
        tier = "P3 – Moderate Review"
    else:
        tier = "P4 – Advisory / Verification"
    return score, tier


def _make_evidence(ent: ExtractedEntity, raw_val: str, norm_val: str) -> EvidenceItem:
    return EvidenceItem(
        doc_id=ent.doc_id,
        doc_name=ent.doc_name,
        doc_role=ent.doc_role.value,
        page_number=ent.page_number,
        line_number=ent.line_number,
        entity_id=ent.entity_id,
        raw_value=raw_val,
        normalized_value=norm_val,
        source_snippet=ent.source_snippet,
        extraction_confidence=ent.extraction_confidence,
    )


def _finding_id(seed: str) -> str:
    return "obs_" + hashlib.sha1(seed.encode("utf-8")).hexdigest()[:9]


def _normalize_std_code(code: str) -> str:
    return re.sub(r"[\s:\-]+", "", code).upper()


def _has_substantive_proposal_params(ent: ExtractedEntity) -> bool:
    return bool(
        ent.span_count is not None
        or ent.width_m is not None
        or ent.vertical_clearance_m is not None
        or ent.normalized_cost_cr is not None
        or ent.total_length_m is not None
    )


def _is_narrative_or_non_tabular(ent: ExtractedEntity) -> bool:
    return bool(_NARRATIVE_CONTEXT_RE.search(ent.source_snippet))


def detect_discrepancies(
    docs: List[DocumentRecord],
    clusters: List[AssetCluster],
    standards_clauses: List[StandardsClauseEntry],
) -> List[DiscrepancyFinding]:
    """Generate evidence-backed, document-role-aware, confidence-calibrated findings."""
    findings: List[DiscrepancyFinding] = []
    loaded_roles = {d.doc_role for d in docs}
    now = _now_iso()

    clause_index: Dict[str, List[StandardsClauseEntry]] = defaultdict(list)
    for cl in standards_clauses:
        norm = _normalize_std_code(cl.standard_code)
        clause_index[norm].append(cl)
        base = re.sub(r"\d{4}$", "", norm)
        if base != norm:
            clause_index[base].append(cl)

    for cluster in clusters:
        ents = cluster.entities
        is_demo = cluster.is_demo
        num_docs = len({e.doc_id for e in ents})

        # 1. Link uncertainty / chainage system checks
        if len(ents) >= 2 and cluster.link_tier == "Uncertain":
            evidences = [
                _make_evidence(
                    e,
                    e.raw_chainage or "No chainage",
                    f"{e.normalized_chainage_label} ({e.chainage_system})",
                )
                for e in ents
            ]
            rationale = "; ".join(dict.fromkeys(ed.rationale for ed in cluster.edges)) or "Low cross-document match score"
            sev = Severity.MEDIUM
            score, tier = _compute_priority(
                ConflictCategory.NEEDS_VERIFICATION, sev, cluster.asset_type_canonical, cluster.link_confidence, num_docs
            )
            findings.append(
                DiscrepancyFinding(
                    finding_id=_finding_id(f"{cluster.cluster_id}:uncertain_link"),
                    cluster_id=cluster.cluster_id,
                    asset_label=cluster.canonical_label,
                    chainage_label=cluster.representative_chainage_label,
                    attribute_name="Asset Linkage / Chainage Alignment",
                    conflict_category=ConflictCategory.NEEDS_VERIFICATION,
                    severity=sev,
                    priority_score=score,
                    priority_tier=tier,
                    impact_dimensions=["Alignment Traceability"],
                    title=f"Uncertain cross-document match for {cluster.asset_type_canonical}",
                    observation_text=(
                        f"Records across {num_docs} document(s) were provisionally linked with confidence {cluster.link_confidence:.2f} "
                        f"({rationale}). Do not treat downstream differences as confirmed discrepancies until equivalence is verified."
                    ),
                    ai_caveat="AI link is uncertain (Existing vs Design offset, missing chainage, or >50 m separation). Human verification required.",
                    confidence=cluster.link_confidence,
                    requires_human_verification=True,
                    classification_reason=(
                        f"Assigned 'Needs Human Verification' because link tier is '{cluster.link_tier}' (confidence {cluster.link_confidence:.2f}: {rationale})."
                    ),
                    suggested_action="Compare source snippets and Schedule A/B chainage equations to confirm whether these records refer to the same physical structure.",
                    evidences=evidences,
                    updated_at=now,
                    is_demo=is_demo,
                )
            )

        # Existing vs Design chainage divergence inside linked clusters
        systems = {e.chainage_system for e in ents if e.normalized_start_m is not None}
        if len(ents) >= 2 and "Existing" in systems and "Design" in systems:
            ex_ents = [e for e in ents if e.chainage_system == "Existing"]
            de_ents = [e for e in ents if e.chainage_system == "Design"]
            dist, _ = chainage_distance_m(
                ex_ents[0].normalized_start_m,
                ex_ents[0].normalized_end_m,
                de_ents[0].normalized_start_m,
                de_ents[0].normalized_end_m,
            )
            if dist is not None and dist > 50.0:
                evidences = [
                    _make_evidence(e, e.raw_chainage, f"{e.normalized_chainage_label} ({e.chainage_system})")
                    for e in (ex_ents[:2] + de_ents[:2])
                ]
                sev = Severity.LOW
                score, tier = _compute_priority(
                    ConflictCategory.POTENTIAL_INCONSISTENCY, sev, cluster.asset_type_canonical, 0.72, num_docs
                )
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:existing_vs_design"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Chainage Reference System",
                        conflict_category=ConflictCategory.POTENTIAL_INCONSISTENCY,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Alignment Traceability"],
                        title=f"Existing vs Design chainage shift ({dist:.0f} m) for {cluster.asset_type_canonical}",
                        observation_text=(
                            f"Records reference both Existing ({ex_ents[0].raw_chainage}) and Design ({de_ents[0].raw_chainage}) chainage systems. "
                            f"This may reflect realignment or chainage equation rather than an error."
                        ),
                        ai_caveat="Chainage systems differ (Existing vs Design). Verify equivalence in Schedule A Chainage Equation.",
                        confidence=0.72,
                        requires_human_verification=True,
                        classification_reason=(
                            f"Assigned 'Potential Inconsistency' because one source uses Existing chainage ({ex_ents[0].raw_chainage}) and another uses Design chainage ({de_ents[0].raw_chainage}), which often reflects valid realignment offsets."
                        ),
                        suggested_action="Verify Existing-to-Design chainage equation in Schedule A / Main DPR alignment tables.",
                        evidences=evidences,
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 2. Asset Classification Mismatch
        distinct_types = sorted({e.asset_type_canonical for e in ents})
        if len(distinct_types) > 1:
            is_certain = cluster.link_tier in ("High", "Medium")
            cat = (
                ConflictCategory.CONFIRMED_DISCREPANCY
                if is_certain
                else ConflictCategory.POTENTIAL_INCONSISTENCY
            )
            sev = Severity.HIGH if {"Major Bridge", "Minor Bridge"} <= set(distinct_types) or "VUP" in distinct_types else Severity.MEDIUM
            conf = round(min(cluster.link_confidence, min(e.extraction_confidence for e in ents)), 2)
            score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
            evidences = [
                _make_evidence(e, e.asset_type_raw, e.asset_type_canonical) for e in ents
            ]
            findings.append(
                DiscrepancyFinding(
                    finding_id=_finding_id(f"{cluster.cluster_id}:type_mismatch"),
                    cluster_id=cluster.cluster_id,
                    asset_label=cluster.canonical_label,
                    chainage_label=cluster.representative_chainage_label,
                    attribute_name="Structure / Asset Classification",
                    conflict_category=cat,
                    severity=sev,
                    priority_score=score,
                    priority_tier=tier,
                    impact_dimensions=["Structural Scope", "Cost & BOQ"],
                    title=f"Asset classification conflict ({' vs '.join(distinct_types)}) at {cluster.representative_chainage_label}",
                    observation_text=(
                        f"Linked records classify the asset differently across documents: {', '.join(distinct_types)}. "
                        f"Classification changes directly affect design live load, geometry, and cost estimates."
                    ),
                    ai_caveat="AI-detected classification difference; verify whether one document reflects an earlier proposal or GAD revision.",
                    confidence=conf,
                    requires_human_verification=True,
                    classification_reason=(
                        f"Assigned '{cat.value}' because linked records (link tier: {cluster.link_tier}, conf {conf:.2f}) assign conflicting structure types ({', '.join(distinct_types)})."
                    ),
                    suggested_action="Confirm authoritative structure type in Schedule B Annexure/GAD and reconcile Main DPR terminology.",
                    evidences=evidences,
                    updated_at=now,
                    is_demo=is_demo,
                )
            )

        # 3. Span Configuration Comparison
        span_ents = [e for e in ents if e.span_count is not None and e.span_length_m is not None]
        if len(span_ents) >= 2:
            span_sigs = {(e.span_count, round(e.span_length_m or 0.0, 2)) for e in span_ents}
            if len(span_sigs) > 1:
                is_certain = cluster.link_tier in ("High", "Medium")
                cat = ConflictCategory.CONFIRMED_DISCREPANCY if is_certain else ConflictCategory.NEEDS_VERIFICATION
                sev = Severity.CRITICAL if cluster.asset_category in ("Bridge", "Grade Separator") else Severity.HIGH
                conf = round(min(cluster.link_confidence, min(e.extraction_confidence for e in span_ents)), 2)
                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                evidences = [
                    _make_evidence(
                        e,
                        e.raw_span_config or e.raw_dimensions,
                        f"{e.span_count} × {e.span_length_m:.2f} m (L={e.total_length_m or (e.span_count * e.span_length_m):.2f} m)",
                    )
                    for e in span_ents
                ]
                summary_vals = "; ".join(f"{e.doc_name}: {e.raw_span_config}" for e in span_ents)
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:span_mismatch"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Span Arrangement / Ventway",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Hydraulic / Structural Adequacy", "Cost & BOQ"],
                        title=f"Span configuration mismatch on {cluster.asset_type_canonical} ({cluster.representative_chainage_label})",
                        observation_text=(
                            f"Conflicting span arrangements extracted across DPR documents ({summary_vals}). "
                            f"Span count or length discrepancy alters waterway/clearance adequacy and substructure cost."
                        ),
                        ai_caveat="Verify against approved GAD / Hydraulic Calculation Sheet before issuing formal observation.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=(
                            f"Assigned '{cat.value}' because explicit span arrangements differ across {len(span_ents)} linked records (link tier: {cluster.link_tier}, conf {conf:.2f})."
                        ),
                        suggested_action="Cross-check proposed span arrangement against approved GAD and hydraulic calculations, then align Schedule B and Main DPR.",
                        evidences=evidences,
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 4. Structure Width / Deck Width Comparison
        width_ents = [e for e in ents if e.width_m is not None]
        if len(width_ents) >= 2:
            widths = sorted({round(e.width_m or 0.0, 2) for e in width_ents})
            if len(widths) > 1 and (max(widths) - min(widths)) >= 0.4:
                ratio = max(widths) / max(0.1, min(widths))
                half_vs_full = 1.85 <= ratio <= 2.15
                if half_vs_full or cluster.link_tier == "Uncertain":
                    cat = ConflictCategory.POTENTIAL_INCONSISTENCY
                    sev = Severity.MEDIUM
                    note = (
                        f"Width values differ by ~2x ({min(widths):.2f} m vs {max(widths):.2f} m), which may reflect "
                        f"single-carriageway/2-lane deck vs twin-deck / overall width rather than a direct error."
                        if half_vs_full
                        else f"Width values differ ({min(widths):.2f} m vs {max(widths):.2f} m) on an uncertain asset link."
                    )
                    reason = (
                        f"Assigned 'Potential Inconsistency' because ~2x width ratio ({min(widths):.2f} m vs {max(widths):.2f} m) commonly indicates half-carriageway vs twin-deck reporting."
                        if half_vs_full
                        else f"Assigned 'Potential Inconsistency' because underlying asset link is '{cluster.link_tier}'."
                    )
                else:
                    cat = ConflictCategory.CONFIRMED_DISCREPANCY
                    sev = Severity.HIGH
                    note = (
                        f"Structure/deck width values conflict across documents ({min(widths):.2f} m vs {max(widths):.2f} m). "
                        f"Verify cross-sectional conformity with Schedule B / Schedule D typical cross-sections."
                    )
                    reason = (
                        f"Assigned 'Confirmed Discrepancy' because deck/structure widths ({min(widths):.2f} m vs {max(widths):.2f} m) disagree on a {cluster.link_tier}-confidence link without a 2x twin-deck ratio."
                    )
                conf = round(min(cluster.link_confidence, min(e.extraction_confidence for e in width_ents)), 2)
                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                evidences = [
                    _make_evidence(e, e.raw_dimensions or f"{e.width_m} m", f"Width = {e.width_m:.2f} m")
                    for e in width_ents
                ]
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:width_mismatch"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Structure / Deck Width",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Traffic Safety & Geometry", "Cost & BOQ"],
                        title=f"Width discrepancy ({min(widths):.1f} m vs {max(widths):.1f} m) on {cluster.asset_type_canonical}",
                        observation_text=note,
                        ai_caveat="Confirm whether both figures measure the same cross-sectional element (carriageway vs overall deck width).",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=reason,
                        suggested_action="Verify whether quoted widths represent single carriageway, twin-deck MCW, or overall formation width against Schedule B TCS drawings.",
                        evidences=evidences,
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 5. Vertical Clearance Comparison
        vc_ents = [e for e in ents if e.vertical_clearance_m is not None]
        if len(vc_ents) >= 2:
            vcs = sorted({round(e.vertical_clearance_m or 0.0, 2) for e in vc_ents})
            if len(vcs) > 1 and (max(vcs) - min(vcs)) >= 0.2:
                cat = ConflictCategory.CONFIRMED_DISCREPANCY if cluster.link_tier != "Uncertain" else ConflictCategory.NEEDS_VERIFICATION
                sev = Severity.CRITICAL if cluster.asset_category == "Grade Separator" else Severity.HIGH
                conf = round(min(cluster.link_confidence, min(e.extraction_confidence for e in vc_ents)), 2)
                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                evidences = [
                    _make_evidence(e, e.raw_dimensions or f"VC {e.vertical_clearance_m} m", f"Vertical Clearance = {e.vertical_clearance_m:.2f} m")
                    for e in vc_ents
                ]
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:vc_mismatch"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Vertical Clearance",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Traffic Safety & Geometry", "Structural Scope"],
                        title=f"Vertical clearance mismatch ({min(vcs):.2f} m vs {max(vcs):.2f} m) at {cluster.canonical_label}",
                        observation_text=(
                            f"Vertical clearance differs across linked documents ({min(vcs):.2f} m vs {max(vcs):.2f} m). "
                            f"Insufficient clearance on underpasses/bridges poses severe freight movement and safety risks."
                        ),
                        ai_caveat="Check against Schedule B minimum clearance requirement and GAD profile.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=(
                            f"Assigned '{cat.value}' because vertical clearance values ({min(vcs):.2f} m vs {max(vcs):.2f} m) conflict on a {cluster.link_tier}-confidence match."
                        ),
                        suggested_action="Verify required vertical clearance in Schedule B Clause 2.6 / Schedule D (IRC:SP:84-2019) and update Main DPR/GAD.",
                        evidences=evidences,
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 6. Cost Estimate Comparison
        cost_ents = [e for e in ents if e.normalized_cost_cr is not None]
        if len(cost_ents) >= 2:
            costs = sorted({round(e.normalized_cost_cr or 0.0, 3) for e in cost_ents})
            min_c, max_c = min(costs), max(costs)
            if min_c > 0 and ((max_c - min_c) / min_c) >= 0.08:
                pct_diff = ((max_c - min_c) / min_c) * 100.0
                cat = ConflictCategory.CONFIRMED_DISCREPANCY if cluster.link_tier == "High" else ConflictCategory.POTENTIAL_INCONSISTENCY
                sev = Severity.CRITICAL if (max_c - min_c) >= 3.0 or pct_diff >= 20.0 else Severity.HIGH
                conf = round(min(cluster.link_confidence, min(e.extraction_confidence for e in cost_ents)), 2)
                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                evidences = [
                    _make_evidence(e, e.raw_cost, f"INR {e.normalized_cost_cr:.2f} Cr") for e in cost_ents
                ]
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:cost_mismatch"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Estimated Block Cost",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Cost & BOQ"],
                        title=f"Cost estimate variance ({pct_diff:.1f}% / ₹{min_c:.2f} Cr vs ₹{max_c:.2f} Cr) for {cluster.asset_type_canonical}",
                        observation_text=(
                            f"Extracted cost estimates diverge by {pct_diff:.1f}% (INR {min_c:.2f} Cr vs INR {max_c:.2f} Cr). "
                            f"Verify whether difference is due to inclusion of approach works/RE walls, escalation, or outdated BOQ rates."
                        ),
                        ai_caveat="Cost figures may cover different cost heads (structure-only vs structure + approaches). Human BOQ reconciliation required.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=(
                            f"Assigned '{cat.value}' because normalized cost estimates vary by {pct_diff:.1f}% across {len(cost_ents)} linked records (link tier: {cluster.link_tier})."
                        ),
                        suggested_action="Reconcile cost abstract against BOQ item breakdown (check approach RE walls, GST/centages, and schedule year).",
                        evidences=evidences,
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 7. Internal Bridge Length vs Classification Consistency Check
        for e in ents:
            if e.asset_type_canonical in ("Major Bridge", "Minor Bridge") and e.total_length_m is not None:
                if e.asset_type_canonical == "Minor Bridge" and e.total_length_m > 60.0:
                    sev = Severity.MEDIUM
                    score, tier = _compute_priority(
                        ConflictCategory.POTENTIAL_INCONSISTENCY, sev, e.asset_type_canonical, e.extraction_confidence, num_docs
                    )
                    findings.append(
                        DiscrepancyFinding(
                            finding_id=_finding_id(f"{cluster.cluster_id}:mnb_len_{e.entity_id}"),
                            cluster_id=cluster.cluster_id,
                            asset_label=cluster.canonical_label,
                            chainage_label=cluster.representative_chainage_label,
                            attribute_name="Bridge Length vs Category",
                            conflict_category=ConflictCategory.POTENTIAL_INCONSISTENCY,
                            severity=sev,
                            priority_score=score,
                            priority_tier=tier,
                            impact_dimensions=["Structural Scope", "Standards Traceability"],
                            title=f"Minor Bridge length ({e.total_length_m:.1f} m) exceeds 60 m threshold",
                            observation_text=(
                                f"Record in {e.doc_name} (p.{e.page_number}) labels this structure as '{e.asset_type_raw}' "
                                f"with derived total length {e.total_length_m:.1f} m ({e.raw_span_config or e.raw_dimensions}). "
                                f"Verify whether this structure should be classified as a Major Bridge under Schedule D / IRC bridge classification."
                            ),
                            ai_caveat="Derived length = span_count × span_length; Schedule D bridge classification clause not auto-applied without officer confirmation.",
                            confidence=round(e.extraction_confidence * 0.9, 2),
                            requires_human_verification=True,
                            classification_reason=(
                                f"Assigned 'Potential Inconsistency' because derived span length ({e.total_length_m:.1f} m) exceeds 60 m while labeled '{e.asset_type_raw}'; total length between abutment faces vs overall span length requires engineering check."
                            ),
                            suggested_action="Verify clear span vs overall length between abutment faces in GAD and confirm Major/Minor Bridge classification with Schedule D.",
                            evidences=[
                                _make_evidence(
                                    e,
                                    f"{e.asset_type_raw} | {e.raw_span_config or e.raw_dimensions}",
                                    f"{e.asset_type_canonical}, L={e.total_length_m:.1f} m",
                                )
                            ],
                            updated_at=now,
                            is_demo=is_demo,
                        )
                    )
                    break

        # 8. Document-Role-Aware Cross-Document Coverage Checks
        # Initial NH-753B context rules (not universal across all DPRs):
        # - Schedule A: project site, alignment & existing structures (referenced by Schedule C for bridge locations).
        # - Schedule B: development requirements, selected proposed/reconstructed structures, service roads & geometry.
        # - Schedule C: project facilities (Toll Plaza, Wayside Amenity, Bus Bay, Truck Lay-by).
        # - Schedule D: technical standards & specifications.
        roles_in_cluster = {e.doc_role for e in ents}
        if len(loaded_roles) >= 2:
            # 8a. Structures in Main DPR / Schedule A not matched in Schedule B
            if (
                DocumentRole.SCHEDULE_B in loaded_roles
                and DocumentRole.SCHEDULE_B not in roles_in_cluster
                and cluster.asset_category in ("Bridge", "Grade Separator")
            ):
                rep_ent = ents[0]
                has_missing_ch = cluster.start_m is None
                has_narrative = any(_is_narrative_or_non_tabular(e) for e in ents)
                has_proposal_specs = any(_has_substantive_proposal_params(e) for e in ents)

                if has_missing_ch and not has_proposal_specs:
                    cat = ConflictCategory.EXTRACTION_FAILURE
                    sev = Severity.LOW
                    title = f"Unanchored {cluster.asset_type_canonical} mention in {rep_ent.doc_name} (p.{rep_ent.page_number})"
                    obs_text = (
                        f"'{rep_ent.asset_type_raw}' was extracted without a chainage or structural parameters, so cross-document matching against Schedule B could not be executed reliably."
                    )
                    reason = (
                        "Assigned 'Extraction / Matching Failure' because no chainage or dimensional parameters were parsed from this record (likely summary table, figure list, or split PDF row)."
                    )
                    action = "Inspect the source page to verify whether this is a summary count/prose mention or an unparsed structure table row."
                    conf = round(max(0.35, rep_ent.extraction_confidence * 0.75), 2)
                elif has_narrative or not has_proposal_specs:
                    # e.g. Major Bridge @ Km 162+850 in Main DPR p.17 traffic survey note!
                    cat = ConflictCategory.NEEDS_VERIFICATION
                    sev = Severity.MEDIUM
                    title = f"{cluster.asset_type_canonical} at {cluster.representative_chainage_label} requires Schedule A/B applicability verification"
                    obs_text = (
                        f"This {cluster.asset_type_canonical} at {cluster.representative_chainage_label} appears in {', '.join(cluster.document_roles_present)} "
                        f"in a narrative/survey context or without Schedule B proposal parameters, and was not automatically matched to a Schedule B entry."
                    )
                    reason = (
                        "Assigned 'Needs Human Verification' (NH-753B initial role rule): Main DPR/narrative mention lacks explicit Schedule B proposal parameters, "
                        "and applicability to Schedule B development scope (e.g., existing retained bridge in Schedule A vs proposed/reconstructed bridge in Schedule B) cannot be confirmed automatically."
                    )
                    action = (
                        "Verify in Schedule A (Existing Structures) and Schedule B Clause 7.3 whether this structure is retained as-is, rehabilitated, bypassed, or listed under a shifted Design/Existing chainage."
                    )
                    conf = round(max(e.extraction_confidence for e in ents) * 0.78, 2)
                else:
                    cat = ConflictCategory.MISSING_COVERAGE
                    sev = Severity.HIGH
                    title = f"{cluster.asset_type_canonical} at {cluster.representative_chainage_label} not matched in Schedule B"
                    obs_text = (
                        f"This {cluster.asset_type_canonical} with explicit engineering parameters was extracted from {', '.join(cluster.document_roles_present)}, "
                        f"but no matching entry was linked in Schedule B (Development Requirements)."
                    )
                    reason = (
                        "Assigned 'Missing Cross-Document Coverage' (NH-753B initial role rule): Record includes both chainage and structural/cost specifications, "
                        "and Schedule B governs selected structures for development, yet no corresponding Schedule B record was matched."
                    )
                    action = "Verify whether this structure was omitted from Schedule B Clause 7.3 tables, excluded from project scope, or listed under an Existing-to-Design chainage shift."
                    conf = round(max(e.extraction_confidence for e in ents) * 0.85, 2)

                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:missing_sched_b"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Cross-Document Coverage (Schedule B)",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Contract Scope Completeness"],
                        title=title,
                        observation_text=obs_text,
                        ai_caveat="Do not classify an unmatched record as a confirmed contractual omission without checking Schedule A/B chainage equations and split PDF tables.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=reason,
                        suggested_action=action,
                        evidences=[
                            _make_evidence(e, e.raw_chainage or e.asset_type_raw, e.normalized_chainage_label)
                            for e in ents
                        ],
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

            # 8b. Facility in Main DPR / Schedule B missing from Schedule C (only Facility category)
            if (
                DocumentRole.SCHEDULE_C in loaded_roles
                and DocumentRole.SCHEDULE_C not in roles_in_cluster
                and cluster.asset_category == "Facility"
            ):
                has_missing_ch = cluster.start_m is None
                cat = ConflictCategory.EXTRACTION_FAILURE if has_missing_ch else ConflictCategory.MISSING_COVERAGE
                sev = Severity.LOW if has_missing_ch else Severity.HIGH
                conf = round(max(e.extraction_confidence for e in ents) * (0.7 if has_missing_ch else 0.85), 2)
                score, tier = _compute_priority(cat, sev, cluster.asset_type_canonical, conf, num_docs)
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:missing_sched_c"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Cross-Document Coverage (Schedule C)",
                        conflict_category=cat,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Contract Scope Completeness", "User Facilities"],
                        title=f"Project facility ({cluster.asset_type_canonical}) not matched in Schedule C",
                        observation_text=(
                            f"{cluster.asset_type_canonical} at {cluster.representative_chainage_label} appears in "
                            f"{', '.join(cluster.document_roles_present)} but was not matched in Schedule C (Project Facilities)."
                        ),
                        ai_caveat="Verify Schedule C annexures/strip plans for any relocation or Existing vs Design chainage shift.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=(
                            "Assigned 'Extraction / Matching Failure' because facility record lacked an extractable chainage."
                            if has_missing_ch
                            else "Assigned 'Missing Cross-Document Coverage' (NH-753B initial role rule): Schedule C governs project facilities, but this facility was not matched in uploaded Schedule C."
                        ),
                        suggested_action="Inspect Schedule C Clauses & Annexures to confirm facility inclusion/relocation.",
                        evidences=[
                            _make_evidence(e, e.raw_chainage or e.asset_type_raw, e.normalized_chainage_label)
                            for e in ents
                        ],
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 8c. Schedule B structural records with chainage where span/width could not be extracted
        for e in ents:
            if (
                e.doc_role == DocumentRole.SCHEDULE_B
                and e.asset_category in ("Bridge", "Grade Separator")
                and e.normalized_start_m is not None
                and not _is_narrative_or_non_tabular(e)
                and e.span_count is None
                and e.width_m is None
            ):
                sev = Severity.LOW
                conf = round(e.extraction_confidence * 0.75, 2)
                score, tier = _compute_priority(
                    ConflictCategory.EXTRACTION_FAILURE, sev, e.asset_type_canonical, conf, num_docs
                )
                findings.append(
                    DiscrepancyFinding(
                        finding_id=_finding_id(f"{cluster.cluster_id}:missing_dims_{e.entity_id}"),
                        cluster_id=cluster.cluster_id,
                        asset_label=cluster.canonical_label,
                        chainage_label=cluster.representative_chainage_label,
                        attribute_name="Tabular Parameter Extraction",
                        conflict_category=ConflictCategory.EXTRACTION_FAILURE,
                        severity=sev,
                        priority_score=score,
                        priority_tier=tier,
                        impact_dimensions=["Technical Completeness"],
                        title=f"Dimensions not extracted for {e.asset_type_canonical} in Schedule B (p.{e.page_number})",
                        observation_text=(
                            f"Schedule B entry ({e.doc_name}, p.{e.page_number}) mentions {e.asset_type_raw} at {e.normalized_chainage_label} "
                            f"without extractable span arrangement or deck width on the same line window."
                        ),
                        ai_caveat="Dimensions may be split across multi-column PDF table cells or continued on adjacent rows.",
                        confidence=conf,
                        requires_human_verification=True,
                        classification_reason=(
                            "Assigned 'Extraction / Matching Failure' because PDF table cell splitting or multi-line formatting prevented automated extraction of span/width parameters."
                        ),
                        suggested_action="Inspect Schedule B physical PDF page to verify table columns and dimensions.",
                        evidences=[_make_evidence(e, e.asset_type_raw, "Dimensions not extracted from row")],
                        updated_at=now,
                        is_demo=is_demo,
                    )
                )

        # 9. Technical Standards Citation & Clause Verification (classified as Needs Human Verification)
        cited_codes: Dict[str, List[ExtractedEntity]] = defaultdict(list)
        for e in ents:
            for std in e.standards_cited:
                cited_codes[std].append(e)

        for std_raw, citing_ents in cited_codes.items():
            norm_code = _normalize_std_code(std_raw)
            base_code = re.sub(r"\d{4}$", "", norm_code)
            matched_clauses = clause_index.get(norm_code) or clause_index.get(base_code) or []

            evidences = [
                _make_evidence(e, std_raw, f"Cited alongside {e.asset_type_canonical}")
                for e in citing_ents
            ]

            if matched_clauses:
                top_cl = matched_clauses[0]
                evidences.append(
                    EvidenceItem(
                        doc_id="std",
                        doc_name=top_cl.source_doc_name,
                        doc_role=top_cl.topic,
                        page_number=top_cl.source_page or 0,
                        line_number=0,
                        entity_id=top_cl.clause_id,
                        raw_value=top_cl.clause_ref,
                        normalized_value="Excerpt present in uploaded documents",
                        source_snippet=top_cl.raw_excerpt,
                        extraction_confidence=0.88,
                    )
                )
                sev = Severity.INFO
                conf = 0.85
                title = f"Standard '{std_raw}' traced to {top_cl.source_doc_name} (p.{top_cl.source_page})"
                obs_text = (
                    f"Citation '{std_raw}' on {cluster.canonical_label} has a matching excerpt in "
                    f"{top_cl.source_doc_name} (p.{top_cl.source_page}): \"{top_cl.requirement_summary}\"."
                )
                reason = (
                    "Assigned 'Needs Human Verification' because an automated excerpt match does not establish technical compliance with the IRC/MoRTH clause."
                )
                action = "Review the cited Schedule D/manual provision against the asset's GAD and geometric design parameters."
            else:
                sev = Severity.LOW
                conf = 0.78
                title = f"Standard '{std_raw}' cited without verified Schedule D clause text"
                obs_text = (
                    f"'{std_raw}' is cited for {cluster.canonical_label}, but no substantiating clause excerpt for this code "
                    f"was extracted from the uploaded Schedule D / Technical Schedules."
                )
                reason = (
                    "Assigned 'Needs Human Verification' because the referenced IRC/MoRTH clause text could not be verified in the uploaded Schedule D."
                )
                action = "Check Schedule D deviations/addenda and the referenced IRC/MoRTH code manually before claiming compliance."

            score, tier = _compute_priority(
                ConflictCategory.NEEDS_VERIFICATION, sev, cluster.asset_type_canonical, conf, num_docs
            )
            findings.append(
                DiscrepancyFinding(
                    finding_id=_finding_id(f"{cluster.cluster_id}:std_check_{norm_code}"),
                    cluster_id=cluster.cluster_id,
                    asset_label=cluster.canonical_label,
                    chainage_label=cluster.representative_chainage_label,
                    attribute_name=f"Standard Reference ({std_raw})",
                    conflict_category=ConflictCategory.NEEDS_VERIFICATION,
                    severity=sev,
                    priority_score=score,
                    priority_tier=tier,
                    impact_dimensions=["Standards Traceability"],
                    title=title,
                    observation_text=obs_text,
                    ai_caveat="Presence or absence of an automated excerpt never certifies IRC/MoRTH compliance. Officer verification required.",
                    confidence=conf,
                    requires_human_verification=True,
                    classification_reason=reason,
                    suggested_action=action,
                    evidences=evidences,
                    updated_at=now,
                    is_demo=is_demo,
                )
            )

    findings.sort(key=lambda f: (-f.priority_score, f.finding_id))
    return findings
