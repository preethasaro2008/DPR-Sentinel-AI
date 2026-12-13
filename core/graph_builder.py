"""Interactive Engineering Entity Knowledge Graph builder using NetworkX and Plotly."""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Optional

import networkx as nx
import plotly.graph_objects as go

from core.models import AssetCluster, ConflictCategory, DiscrepancyFinding, DocumentRecord

# Charcoal / Deep Teal / Restrained Amber palette
COLOR_DOC = "#0F766E"  # Deep Teal
COLOR_ASSET_CLEAN = "#334155"  # Charcoal Slate
COLOR_ASSET_MISMATCH = "#B45309"  # Restrained Amber / Copper
COLOR_ASSET_CRITICAL = "#991B1B"  # Muted Crimson for Critical
COLOR_ASSET_UNCERTAIN = "#D97706"  # Warm Amber
COLOR_ASSET_MISSING = "#475569"  # Cool Slate
COLOR_RECORD_NODE = "#1E293B"


def _cluster_status_color(
    cluster: AssetCluster, findings_by_cluster: Dict[str, List[DiscrepancyFinding]]
) -> tuple[str, str]:
    c_findings = findings_by_cluster.get(cluster.cluster_id, [])
    if not c_findings:
        return COLOR_ASSET_CLEAN, "Consistent / No Conflict Detected"
    cats = {f.conflict_category for f in c_findings}
    sevs = {f.severity.value for f in c_findings}
    if "Critical" in sevs and ConflictCategory.CONFIRMED_DISCREPANCY in cats:
        return COLOR_ASSET_CRITICAL, "Critical Confirmed Discrepancy"
    if ConflictCategory.CONFIRMED_DISCREPANCY in cats:
        return COLOR_ASSET_MISMATCH, "Confirmed Discrepancy"
    if ConflictCategory.POTENTIAL_INCONSISTENCY in cats or ConflictCategory.NEEDS_VERIFICATION in cats:
        return COLOR_ASSET_UNCERTAIN, "Potential / Needs Human Verification"
    if ConflictCategory.MISSING_COVERAGE in cats:
        return COLOR_ASSET_MISSING, "Missing Cross-Document Coverage"
    return COLOR_ASSET_CLEAN, "Extraction / Matching Note"


def build_corridor_entity_graph(
    docs: List[DocumentRecord],
    clusters: List[AssetCluster],
    findings: List[DiscrepancyFinding],
    max_assets: int = 35,
    only_flagged: bool = False,
) -> go.Figure:
    """Build an interactive bipartite Asset-to-Document knowledge graph."""
    findings_by_cluster: Dict[str, List[DiscrepancyFinding]] = defaultdict(list)
    for f in findings:
        findings_by_cluster[f.cluster_id].append(f)

    selected_clusters = clusters
    if only_flagged:
        selected_clusters = [c for c in clusters if findings_by_cluster.get(c.cluster_id)]
    selected_clusters = selected_clusters[:max_assets]

    G = nx.Graph()
    doc_nodes: Dict[str, str] = {}
    for d in docs:
        node_id = f"DOC::{d.doc_id}"
        doc_nodes[d.doc_id] = node_id
        short_role = d.doc_role.value.split("–")[0].strip()
        G.add_node(
            node_id,
            kind="document",
            label=short_role,
            hover=f"<b>{d.doc_name}</b><br>Role: {d.doc_role.value}<br>Pages: {d.page_count}",
        )

    for c in selected_clusters:
        node_id = f"AST::{c.cluster_id}"
        color, status_lbl = _cluster_status_color(c, findings_by_cluster)
        f_count = len(findings_by_cluster.get(c.cluster_id, []))
        G.add_node(
            node_id,
            kind="asset",
            label=c.canonical_label if len(c.canonical_label) <= 34 else c.canonical_label[:31] + "...",
            color=color,
            status_lbl=status_lbl,
            hover=(
                f"<b>{c.canonical_label}</b><br>"
                f"Category: {c.asset_category}<br>"
                f"Link Tier: {c.link_tier} (conf {c.link_confidence:.2f})<br>"
                f"Records: {len(c.entities)} | Findings: {f_count}<br>"
                f"Status: {status_lbl}"
            ),
        )
        for ent in c.entities:
            d_node = doc_nodes.get(ent.doc_id)
            if not d_node:
                continue
            edge_hover = (
                f"{ent.doc_name} (p.{ent.page_number}) → {c.canonical_label}<br>"
                f"Raw Chainage: {ent.raw_chainage or 'N/A'}<br>"
                f"Dimensions: {ent.raw_dimensions or 'N/A'} | Cost: {ent.raw_cost or 'N/A'}"
            )
            if G.has_edge(node_id, d_node):
                G[node_id][d_node]["count"] += 1
            else:
                G.add_edge(node_id, d_node, count=1, hover=edge_hover)

    # Deterministic layout: Documents arranged cleanly on top/left, Assets in curved layout
    pos: Dict[str, tuple[float, float]] = {}
    doc_ids = [n for n, d in G.nodes(data=True) if d.get("kind") == "document"]
    ast_ids = [n for n, d in G.nodes(data=True) if d.get("kind") == "asset"]

    if doc_ids:
        for i, dn in enumerate(doc_ids):
            x = -1.0 + (2.0 * i / max(1, len(doc_ids) - 1)) if len(doc_ids) > 1 else 0.0
            pos[dn] = (x * 1.15, 1.0)
    if ast_ids:
        for i, an in enumerate(ast_ids):
            x = -1.0 + (2.0 * i / max(1, len(ast_ids) - 1)) if len(ast_ids) > 1 else 0.0
            y = -0.35 - 0.35 * (i % 3)
            pos[an] = (x * 1.25, y)

    edge_x, edge_y = [], []
    for u, v in G.edges():
        x0, y0 = pos[u]
        x1, y1 = pos[v]
        edge_x.extend([x0, x1, None])
        edge_y.extend([y0, y1, None])

    edge_trace = go.Scatter(
        x=edge_x,
        y=edge_y,
        line=dict(width=1.3, color="#CBD5E1"),
        hoverinfo="none",
        mode="lines",
    )

    doc_trace = go.Scatter(
        x=[pos[n][0] for n in doc_ids],
        y=[pos[n][1] for n in doc_ids],
        mode="markers+text",
        text=[G.nodes[n]["label"] for n in doc_ids],
        textposition="top center",
        textfont=dict(size=11, color="#0F172A", family="Inter, Segoe UI, sans-serif"),
        hovertext=[G.nodes[n]["hover"] for n in doc_ids],
        hoverinfo="text",
        marker=dict(size=26, color=COLOR_DOC, symbol="square", line=dict(width=2, color="#FFFFFF")),
        name="DPR Documents",
    )

    ast_trace = go.Scatter(
        x=[pos[n][0] for n in ast_ids],
        y=[pos[n][1] for n in ast_ids],
        mode="markers+text",
        text=[G.nodes[n]["label"] for n in ast_ids],
        textposition="bottom center",
        textfont=dict(size=9.5, color="#1E293B", family="Inter, Segoe UI, sans-serif"),
        hovertext=[G.nodes[n]["hover"] for n in ast_ids],
        hoverinfo="text",
        marker=dict(
            size=18,
            color=[G.nodes[n]["color"] for n in ast_ids],
            symbol="circle",
            line=dict(width=1.8, color="#FFFFFF"),
        ),
        name="Engineering Assets",
    )

    fig = go.Figure(data=[edge_trace, doc_trace, ast_trace])
    fig.update_layout(
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hovermode="closest",
        margin=dict(b=40, l=20, r=20, t=40),
        height=490,
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#F8FAFC",
        xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
        yaxis=dict(showgrid=False, zeroline=False, showticklabels=False, range=[-1.35, 1.35]),
    )
    return fig


def build_focused_asset_graph(
    cluster: AssetCluster, findings: List[DiscrepancyFinding]
) -> go.Figure:
    """Build a focused star graph for one selected AssetCluster showing every linked document record."""
    c_findings = [f for f in findings if f.cluster_id == cluster.cluster_id]
    has_confirmed = any(f.conflict_category == ConflictCategory.CONFIRMED_DISCREPANCY for f in c_findings)
    center_color = COLOR_ASSET_CRITICAL if has_confirmed else (COLOR_ASSET_UNCERTAIN if c_findings else COLOR_ASSET_CLEAN)

    G = nx.Graph()
    center_id = "CENTER"
    G.add_node(center_id, label=cluster.canonical_label)

    pos: Dict[str, tuple[float, float]] = {center_id: (0.0, 0.0)}
    n = len(cluster.entities)

    import math

    rec_nodes: List[str] = []
    rec_labels: List[str] = []
    rec_hovers: List[str] = []
    rec_colors: List[str] = []

    for idx, ent in enumerate(cluster.entities):
        angle = (2 * math.pi * idx / max(1, n)) - math.pi / 2
        x = 1.25 * math.cos(angle)
        y = 0.95 * math.sin(angle)
        nid = f"ENT_{idx}"
        pos[nid] = (x, y)
        rec_nodes.append(nid)
        short_role = ent.doc_role.value.split("–")[0].strip()
        summary = ent.raw_span_config or ent.raw_dimensions or ent.raw_cost or ent.raw_chainage or ent.asset_type_raw
        rec_labels.append(f"{short_role} (p.{ent.page_number})<br>{summary[:28]}")
        rec_hovers.append(
            f"<b>{ent.doc_name}</b> (Page {ent.page_number}, Line {ent.line_number})<br>"
            f"Role: {ent.doc_role.value}<br>"
            f"Type: {ent.asset_type_raw} → {ent.asset_type_canonical}<br>"
            f"Chainage: {ent.raw_chainage or 'N/A'} → {ent.normalized_chainage_label} ({ent.chainage_system})<br>"
            f"Dimensions: {ent.raw_dimensions or 'N/A'}<br>"
            f"Cost: {ent.raw_cost or 'N/A'}<br>"
            f"Extraction Conf: {ent.extraction_confidence:.2f}"
        )
        rec_colors.append(COLOR_DOC)

    edge_x, edge_y = [], []
    for nid in rec_nodes:
        x0, y0 = pos[center_id]
        x1, y1 = pos[nid]
        edge_x.extend([x0, x1, None])
        edge_y.extend([y0, y1, None])

    edge_trace = go.Scatter(
        x=edge_x,
        y=edge_y,
        line=dict(width=2.0, color="#94A3B8"),
        hoverinfo="none",
        mode="lines",
    )

    center_trace = go.Scatter(
        x=[0.0],
        y=[0.0],
        mode="markers+text",
        text=[f"<b>{cluster.canonical_label}</b><br>Link Tier: {cluster.link_tier} ({cluster.link_confidence:.2f})"],
        textposition="bottom center",
        textfont=dict(size=11, color="#0F172A"),
        hovertext=[f"{cluster.canonical_label}<br>Findings: {len(c_findings)}"],
        hoverinfo="text",
        marker=dict(size=32, color=center_color, line=dict(width=2.5, color="#FFFFFF")),
        name="Real-World Asset",
    )

    rec_trace = go.Scatter(
        x=[pos[nid][0] for nid in rec_nodes],
        y=[pos[nid][1] for nid in rec_nodes],
        mode="markers+text",
        text=rec_labels,
        textposition="top center",
        textfont=dict(size=10, color="#1E293B"),
        hovertext=rec_hovers,
        hoverinfo="text",
        marker=dict(size=22, color=rec_colors, symbol="square", line=dict(width=2, color="#FFFFFF")),
        name="Document Records",
    )

    fig = go.Figure(data=[edge_trace, center_trace, rec_trace])
    fig.update_layout(
        showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hovermode="closest",
        margin=dict(b=35, l=25, r=25, t=35),
        height=410,
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#F8FAFC",
        xaxis=dict(showgrid=False, zeroline=False, showticklabels=False, range=[-1.9, 1.9]),
        yaxis=dict(showgrid=False, zeroline=False, showticklabels=False, range=[-1.45, 1.45]),
    )
    return fig
