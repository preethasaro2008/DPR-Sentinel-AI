"""Intelligent cross-document entity linking for NHAI DPR engineering assets."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Dict, List, Set, Tuple

import networkx as nx
from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from core.chainage import chainage_distance_m
from core.models import AssetCluster, AssetLinkEdge, ExtractedEntity

# Canonical compatibility groups (allows linking MJB<->MNB or VUP<->LVUP when at same location)
_COMPATIBILITY_MAP: Dict[Tuple[str, str], float] = {
    ("Major Bridge", "Minor Bridge"): 0.65,
    ("VUP", "LVUP"): 0.68,
    ("VUP", "SVUP"): 0.65,
    ("LVUP", "SVUP"): 0.72,
    ("VUP", "Flyover"): 0.62,
    ("Box Culvert", "Culvert"): 0.85,
    ("Pipe Culvert", "Culvert"): 0.85,
    ("Slab Culvert", "Culvert"): 0.85,
    ("Box Culvert", "Slab Culvert"): 0.72,
    ("Box Culvert", "Pipe Culvert"): 0.65,
    ("Pipe Culvert", "Slab Culvert"): 0.65,
    ("Major Junction", "Minor Junction"): 0.70,
}


def type_compatibility(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if (a, b) in _COMPATIBILITY_MAP:
        return _COMPATIBILITY_MAP[(a, b)]
    if (b, a) in _COMPATIBILITY_MAP:
        return _COMPATIBILITY_MAP[(b, a)]
    return 0.0


def _tfidf_similarity_matrix(entities: List[ExtractedEntity]):
    if len(entities) < 2:
        return None
    texts = [
        f"{e.asset_type_canonical} {e.location_name} {e.source_snippet}" for e in entities
    ]
    try:
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), min_df=1)
        mat = vec.fit_transform(texts)
        return cosine_similarity(mat)
    except ValueError:
        return None


def _pair_similarity(
    a: ExtractedEntity,
    b: ExtractedEntity,
    tfidf_sim: float,
) -> Tuple[float, float, float, float, str]:
    """Return (overall_sim, chainage_score, type_score, text_score, rationale)."""
    t_score = type_compatibility(a.asset_type_canonical, b.asset_type_canonical)
    if t_score == 0.0:
        return 0.0, 0.0, 0.0, 0.0, "Incompatible asset types"

    dist_m, rel = chainage_distance_m(
        a.normalized_start_m, a.normalized_end_m, b.normalized_start_m, b.normalized_end_m
    )

    loc_match = 0.0
    if a.location_name and b.location_name:
        loc_match = fuzz.token_set_ratio(a.location_name.lower(), b.location_name.lower()) / 100.0

    fuzzy_snip = fuzz.token_set_ratio(a.source_snippet.lower(), b.source_snippet.lower()) / 100.0
    text_score = max(tfidf_sim, 0.6 * loc_match + 0.4 * fuzzy_snip)

    rationale_parts: List[str] = []

    if rel == "exact":
        ch_score = 1.0
        rationale_parts.append(f"Exact chainage match ({a.normalized_chainage_label})")
    elif rel == "within_50m":
        ch_score = 0.88
        rationale_parts.append(f"Chainage within {dist_m:.0f} m")
    elif rel in ("overlap", "contained"):
        ch_score = 0.82
        rationale_parts.append("Overlapping corridor chainage range")
    elif rel == "within_250m":
        ch_score = 0.56
        rationale_parts.append(f"Nearby chainage ({dist_m:.0f} m apart – verify alignment)")
    elif rel == "missing":
        # Allow linking only if location & exact asset type strongly match
        if loc_match >= 0.85 and t_score >= 0.85:
            ch_score = 0.45
            rationale_parts.append(f"Matched via location '{a.location_name}' (missing chainage in one record)")
        else:
            return 0.0, 0.0, t_score, text_score, "Missing chainage without strong location anchor"
    else:
        # Distant chainage: check if Existing vs Design chainage offset at same location & exact asset type
        sys_pair = {a.chainage_system, b.chainage_system}
        different_systems = (
            ("Existing" in sys_pair and "Design" in sys_pair)
            or ("Existing" in sys_pair and "Unspecified" in sys_pair)
        )
        if different_systems and loc_match >= 0.85 and t_score == 1.0:
            ch_score = 0.48
            rationale_parts.append(
                f"Possible Existing vs Design chainage shift at '{a.location_name}' ({a.normalized_chainage_label} vs {b.normalized_chainage_label})"
            )
        else:
            return 0.0, 0.0, t_score, text_score, "Distant chainage"

    if t_score == 1.0:
        rationale_parts.append(f"Same type ({a.asset_type_canonical})")
    else:
        rationale_parts.append(
            f"Related type ({a.asset_type_canonical} ↔ {b.asset_type_canonical})"
        )

    if loc_match >= 0.8:
        rationale_parts.append(f"Location '{a.location_name}'")

    overall = round(0.55 * ch_score + 0.30 * t_score + 0.15 * text_score, 3)
    return overall, ch_score, t_score, round(text_score, 3), "; ".join(rationale_parts)


def link_entities_into_clusters(entities: List[ExtractedEntity]) -> List[AssetCluster]:
    """Cluster extracted engineering entities across documents into real-world AssetClusters."""
    if not entities:
        return []

    sim_mat = _tfidf_similarity_matrix(entities)
    graph = nx.Graph()
    for i, ent in enumerate(entities):
        graph.add_node(i, entity=ent)

    edge_records: Dict[Tuple[int, int], AssetLinkEdge] = {}
    n = len(entities)

    for i in range(n):
        for j in range(i + 1, n):
            a = entities[i]
            b = entities[j]
            tfidf_val = float(sim_mat[i, j]) if sim_mat is not None else 0.0
            overall, ch_s, t_s, txt_s, rationale = _pair_similarity(a, b, tfidf_val)

            # Threshold slightly stricter within same doc to avoid merging adjacent culverts
            threshold = 0.78 if a.doc_id == b.doc_id else 0.64
            if overall >= threshold:
                graph.add_edge(i, j, weight=overall)
                edge_records[(i, j)] = AssetLinkEdge(
                    source_entity_id=a.entity_id,
                    target_entity_id=b.entity_id,
                    similarity_score=overall,
                    chainage_score=ch_s,
                    type_score=t_s,
                    text_score=txt_s,
                    rationale=rationale,
                )

    clusters: List[AssetCluster] = []
    for comp in nx.connected_components(graph):
        idxs = sorted(comp)
        comp_entities = [entities[i] for i in idxs]
        comp_edges: List[AssetLinkEdge] = []
        for u in idxs:
            for v in idxs:
                if u < v and (u, v) in edge_records:
                    comp_edges.append(edge_records[(u, v)])

        # Choose canonical asset type by highest confidence / majority
        type_counts: Dict[str, float] = defaultdict(float)
        for e in comp_entities:
            type_counts[e.asset_type_canonical] += e.extraction_confidence
        rep_type = max(type_counts.items(), key=lambda kv: kv[1])[0]
        rep_entity = max(
            comp_entities,
            key=lambda e: (e.normalized_start_m is not None, e.chainage_system == "Design", e.extraction_confidence),
        )

        # Representative chainage preferring Design chainage
        with_ch = [e for e in comp_entities if e.normalized_start_m is not None]
        if with_ch:
            pref = max(
                with_ch,
                key=lambda e: (e.chainage_system == "Design", e.extraction_confidence),
            )
            rep_ch_label = pref.normalized_chainage_label
            start_m = pref.normalized_start_m
            end_m = pref.normalized_end_m
        else:
            rep_ch_label = "Unspecified"
            start_m = None
            end_m = None

        locs = [e.location_name for e in comp_entities if e.location_name]
        rep_loc = max(set(locs), key=locs.count) if locs else ""

        if comp_edges:
            avg_sim = sum(ed.similarity_score for ed in comp_edges) / len(comp_edges)
            min_ch = min(ed.chainage_score for ed in comp_edges)
            min_type = min(ed.type_score for ed in comp_edges)
            if avg_sim >= 0.85 and min_ch >= 0.85 and min_type == 1.0:
                link_tier = "High"
            elif avg_sim >= 0.72 and min_ch >= 0.55:
                link_tier = "Medium"
            else:
                link_tier = "Uncertain"
            link_conf = round(avg_sim, 2)
        else:
            link_conf = round(comp_entities[0].extraction_confidence, 2)
            link_tier = "Single-Document Record"

        roles_present = sorted({e.doc_role.value for e in comp_entities})
        label_loc = f" ({rep_loc})" if rep_loc else ""
        canonical_label = f"{rep_type} @ {rep_ch_label}{label_loc}"

        cid_seed = "|".join(sorted(e.entity_id for e in comp_entities))
        cluster_id = "ast_" + hashlib.sha1(cid_seed.encode("utf-8")).hexdigest()[:9]

        clusters.append(
            AssetCluster(
                cluster_id=cluster_id,
                canonical_label=canonical_label,
                asset_type_canonical=rep_type,
                asset_category=rep_entity.asset_category,
                representative_chainage_label=rep_ch_label,
                start_m=start_m,
                end_m=end_m,
                location_name=rep_loc,
                entities=comp_entities,
                edges=comp_edges,
                link_confidence=link_conf,
                link_tier=link_tier,
                document_roles_present=roles_present,
                is_demo=any(e.is_demo for e in comp_entities),
            )
        )

    clusters.sort(key=lambda c: (c.start_m is None, c.start_m or 9999999.0, c.canonical_label))
    return clusters
