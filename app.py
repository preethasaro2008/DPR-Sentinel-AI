"""DPR Sentinel AI – Engineering Entity Intelligence for NHAI DPR Scrutiny."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd
import plotly.express as px
import streamlit as st

from core.case_store import (
    case_exists,
    list_saved_cases,
    load_saved_case,
    sanitize_case_name,
    save_uploaded_case,
)
from core.demo_data import generate_sample_nh753b_pdfs, load_demo_documents
from core.exporter import build_excel_report_bytes, findings_to_csv_bytes
from core.graph_builder import build_corridor_entity_graph, build_focused_asset_graph
from core.models import (
    ConflictCategory,
    DocumentRecord,
    DocumentRole,
    HumanVerification,
    ReviewStatus,
    Severity,
)
from core.pdf_extractor import infer_document_role
from core.persistence import save_review_state
from core.pipeline import ScrutinyAnalysisResult, run_scrutiny_pipeline

st.set_page_config(
    page_title="DPR Sentinel AI | NHAI Scrutiny Intelligence",
    page_icon="🛣️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --- Refined Government Engineering Dashboard Styling (Charcoal / Deep Teal / Restrained Amber) ---
st.markdown(
    """
<style>
    .stApp {
        background-color: #F8FAFC;
        color: #0F172A;
    }
    section[data-testid="stSidebar"] {
        background-color: #1E293B;
        color: #F8FAFC;
    }
    section[data-testid="stSidebar"] * {
        color: #E2E8F0;
    }
    section[data-testid="stSidebar"] .stSelectbox label,
    section[data-testid="stSidebar"] .stRadio label {
        color: #CBD5E1 !important;
    }
    section[data-testid="stSidebar"] div[data-baseweb="select"] * {
        color: #0F172A !important;
    }
    .sentinel-header {
        background: #1E293B;
        border-left: 6px solid #0F766E;
        padding: 1.05rem 1.4rem;
        border-radius: 6px;
        color: #F8FAFC;
        margin-bottom: 1rem;
    }
    .sentinel-header h1 {
        margin: 0;
        font-size: 1.45rem;
        font-weight: 700;
        letter-spacing: -0.01em;
        color: #FFFFFF;
    }
    .sentinel-header p {
        margin: 0.25rem 0 0 0;
        font-size: 0.88rem;
        color: #CBD5E1;
    }
    .badge-demo {
        display: inline-block;
        background: #FEF3C7;
        color: #92400E;
        border: 1px solid #F59E0B;
        padding: 2px 10px;
        border-radius: 4px;
        font-size: 0.76rem;
        font-weight: 700;
        letter-spacing: 0.03em;
    }
    .badge-real {
        display: inline-block;
        background: #CCFBF1;
        color: #115E59;
        border: 1px solid #0F766E;
        padding: 2px 10px;
        border-radius: 4px;
        font-size: 0.76rem;
        font-weight: 700;
        letter-spacing: 0.03em;
    }
    .badge-human {
        display: inline-block;
        background: #E2E8F0;
        color: #1E293B;
        border: 1px solid #94A3B8;
        padding: 2px 10px;
        border-radius: 4px;
        font-size: 0.76rem;
        font-weight: 600;
        margin-left: 6px;
    }
    .kpi-card {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-top: 3px solid #0F766E;
        border-radius: 6px;
        padding: 0.85rem 1rem;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }
    .kpi-card.amber {
        border-top-color: #B45309;
    }
    .kpi-card.charcoal {
        border-top-color: #334155;
    }
    .kpi-label {
        font-size: 0.76rem;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: #475569;
        font-weight: 600;
    }
    .kpi-value {
        font-size: 1.65rem;
        font-weight: 700;
        color: #0F172A;
        font-variant-numeric: tabular-nums;
        margin-top: 2px;
    }
    .kpi-sub {
        font-size: 0.75rem;
        color: #64748B;
        margin-top: 2px;
    }
    .evidence-card {
        background: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-left: 4px solid #0F766E;
        border-radius: 6px;
        padding: 0.85rem 1rem;
        margin-bottom: 0.7rem;
    }
    .evidence-snippet {
        background: #F1F5F9;
        border: 1px solid #E2E8F0;
        border-radius: 4px;
        padding: 0.55rem 0.75rem;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 0.82rem;
        color: #1E293B;
        margin-top: 0.45rem;
        white-space: pre-wrap;
    }
    .caveat-box {
        background: #FFFBEB;
        border: 1px solid #FDE68A;
        border-left: 4px solid #B45309;
        border-radius: 5px;
        padding: 0.7rem 0.9rem;
        color: #78350F;
        font-size: 0.86rem;
        margin: 0.5rem 0 0.8rem 0;
    }
</style>
""",
    unsafe_allow_html=True,
)


def _init_session_state() -> None:
    if "documents" not in st.session_state:
        st.session_state["documents"] = []
    if "analysis" not in st.session_state:
        st.session_state["analysis"] = None
    if "active_case_name" not in st.session_state:
        st.session_state["active_case_name"] = ""
    if "selected_finding_id" not in st.session_state:
        st.session_state["selected_finding_id"] = None
    if "active_view" not in st.session_state:
        st.session_state["active_view"] = "Document Workspace"
    if "last_ingest_warnings" not in st.session_state:
        st.session_state["last_ingest_warnings"] = []


def _recompute_analysis(case_name: str | None = None) -> None:
    docs: List[DocumentRecord] = st.session_state["documents"]
    if not docs:
        st.session_state["analysis"] = None
        return
    cname = case_name if case_name is not None else st.session_state.get("active_case_name", "")
    st.session_state["analysis"] = run_scrutiny_pipeline(docs, case_name=cname or None)


def _render_header(analysis: ScrutinyAnalysisResult | None) -> None:
    if analysis is None:
        badge_html = '<span class="badge-human">READY FOR REAL DPR PDF UPLOAD</span>'
    elif analysis.has_real_data and not analysis.has_demo_data:
        case_suffix = f" ({analysis.case_name})" if analysis.case_name else ""
        badge_html = f'<span class="badge-real">ACTUAL UPLOADED DPR DATA{case_suffix}</span>'
    elif analysis.has_demo_data and not analysis.has_real_data:
        badge_html = '<span class="badge-demo">SYNTHETIC DEMO SIMULATION — NOT ACTUAL NHAI FINDINGS</span>'
    else:
        badge_html = '<span class="badge-demo">MIXED: UPLOADED PDFs + SYNTHETIC DEMO</span>'

    st.markdown(
        f"""
        <div class="sentinel-header">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                <div>
                    <h1>DPR Sentinel AI &mdash; Engineering Entity Intelligence</h1>
                    <p>Cross-Document Highway Asset Linking, Chainage Normalization &amp; Evidence-Backed Scrutiny &bull; Pilot: NH-753B (GJ/MH Border &ndash; Sagbara &ndash; Dediapada &ndash; Netrang)</p>
                </div>
                <div>
                    {badge_html}
                    <span class="badge-human">HUMAN VERIFICATION REQUIRED</span>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _kpi_card(label: str, value: str, sub: str, variant: str = "") -> str:
    cls = f"kpi-card {variant}".strip()
    return (
        f'<div class="{cls}">'
        f'<div class="kpi-label">{label}</div>'
        f'<div class="kpi-value">{value}</div>'
        f'<div class="kpi-sub">{sub}</div>'
        f"</div>"
    )


def _render_sidebar() -> str:
    with st.sidebar:
        st.markdown("### Scrutiny Navigation")
        nav_options = [
            "Executive Dashboard",
            "Document Workspace",
            "Engineering Entity Explorer",
            "Entity Relationship Graph",
            "Discrepancy Review Table",
            "Evidence Inspection Panel",
            "Scrutiny Report Export",
        ]
        current_idx = (
            nav_options.index(st.session_state["active_view"])
            if st.session_state["active_view"] in nav_options
            else 1
        )
        view = st.radio(
            "Workspace Module", nav_options, index=current_idx, label_visibility="collapsed"
        )
        st.session_state["active_view"] = view

        docs: List[DocumentRecord] = st.session_state["documents"]
        st.markdown("---")
        st.markdown(f"**Active Corpus:** {len(docs)} doc(s)")
        if st.session_state.get("active_case_name"):
            st.caption(f"Case: `{st.session_state['active_case_name']}`")
        for d in docs:
            tag = "DEMO" if d.is_demo else "PDF"
            st.caption(f"[{tag}] {d.doc_name} ({d.page_count}p)")

        st.markdown("---")
        confirm_reset = st.checkbox(
            "Confirm session reset",
            key="confirm_sidebar_reset",
            help="Clears only active session memory. Saved PDFs in data/cases/ and saved review history remain intact.",
        )
        if st.button("Reset / Start Fresh", width="stretch", disabled=not confirm_reset):
            st.session_state["documents"] = []
            st.session_state["analysis"] = None
            st.session_state["active_case_name"] = ""
            st.session_state["selected_finding_id"] = None
            st.session_state["last_ingest_warnings"] = []
            st.session_state["active_view"] = "Document Workspace"
            st.rerun()

        with st.expander("Demo / Fallback Corpus", expanded=False):
            st.caption("Synthetic simulation data only — never represents actual NHAI findings.")
            if st.button("Load Synthetic NH-753B Demo", width="stretch", key="sb_load_demo"):
                st.session_state["documents"] = load_demo_documents()
                st.session_state["active_case_name"] = ""
                st.session_state["last_ingest_warnings"] = []
                _recompute_analysis(case_name="")
                st.session_state["active_view"] = "Executive Dashboard"
                st.rerun()

        st.markdown("---")
        st.caption(
            "Governance: Local single-machine storage only (data/cases/). All AI findings require officer verification."
        )
    return view


def _view_executive_dashboard(res: ScrutinyAnalysisResult) -> None:
    confirmed_cnt = sum(
        1 for f in res.findings if f.effective_conflict_category == ConflictCategory.CONFIRMED_DISCREPANCY
    )
    potential_cnt = sum(
        1
        for f in res.findings
        if f.effective_conflict_category in (ConflictCategory.POTENTIAL_INCONSISTENCY, ConflictCategory.NEEDS_VERIFICATION)
    )
    missing_cnt = sum(
        1 for f in res.findings if f.effective_conflict_category == ConflictCategory.MISSING_COVERAGE
    )
    open_cnt = sum(
        1 for f in res.findings if f.review_status in (ReviewStatus.OPEN, ReviewStatus.UNDER_REVIEW)
    )
    resolved_cnt = sum(
        1 for f in res.findings if f.review_status in (ReviewStatus.RESOLVED, ReviewStatus.CLOSED)
    )

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.markdown(
        _kpi_card("Documents Loaded", str(len(res.docs)), f"{sum(d.page_count for d in res.docs)} total pages", "charcoal"),
        unsafe_allow_html=True,
    )
    c2.markdown(
        _kpi_card("Extracted Entities", str(len(res.entities)), f"{len(res.clusters)} linked asset clusters"),
        unsafe_allow_html=True,
    )
    c3.markdown(
        _kpi_card("Confirmed Discrepancies", str(confirmed_cnt), "High-confidence value conflicts", "amber"),
        unsafe_allow_html=True,
    )
    c4.markdown(
        _kpi_card("Verify / Scope / Missing", str(potential_cnt + missing_cnt), f"{missing_cnt} cross-doc gaps", "amber"),
        unsafe_allow_html=True,
    )
    c5.markdown(
        _kpi_card("Review Progress", f"{resolved_cnt}/{len(res.findings)}", f"{open_cnt} open / under review", "charcoal"),
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:14px'></div>", unsafe_allow_html=True)

    col_left, col_right = st.columns([1.15, 1.0])
    with col_left:
        st.subheader("Conflict Intelligence Breakdown")
        if res.findings:
            cat_df = pd.DataFrame(
                [{"Category": f.effective_conflict_category.value, "Severity": f.severity.value} for f in res.findings]
            )
            agg = cat_df.groupby(["Category", "Severity"]).size().reset_index(name="Count")
            fig = px.bar(
                agg,
                x="Count",
                y="Category",
                color="Severity",
                orientation="h",
                color_discrete_map={
                    "Critical": "#991B1B",
                    "High": "#B45309",
                    "Medium": "#D97706",
                    "Low": "#0F766E",
                    "Info": "#475569",
                },
            )
            fig.update_layout(
                height=310,
                margin=dict(l=10, r=15, t=15, b=15),
                paper_bgcolor="#FFFFFF",
                plot_bgcolor="#F8FAFC",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
                yaxis_title="",
            )
            st.plotly_chart(fig, width="stretch")
        else:
            st.success("No cross-document discrepancies detected for the loaded documents.")

    with col_right:
        st.subheader("Document Role Coverage Matrix")
        if res.entities:
            cov_rows = [
                {
                    "Asset Category": e.asset_category,
                    "Document Role": e.doc_role.value.split("–")[0].strip(),
                }
                for e in res.entities
            ]
            cov_df = pd.DataFrame(cov_rows)
            pivot = pd.crosstab(cov_df["Asset Category"], cov_df["Document Role"])
            st.dataframe(pivot, width="stretch", height=295)
        else:
            st.info("No engineering entities extracted yet.")

    st.subheader("Top Priority Scrutiny Queue (Impact-Ranked)")
    top_findings = res.findings[:6]
    if top_findings:
        for f in top_findings:
            with st.container(border=True):
                r1, r2, r3 = st.columns([4.2, 1.3, 1.1])
                r1.markdown(
                    f"**[{f.priority_tier} | Score {f.priority_score:.0f}]** {f.title}  \n"
                    f"<span style='color:#475569; font-size:0.84rem;'>{f.effective_conflict_category.value} &bull; {f.asset_label} &bull; Status: <b>{f.review_status.value}</b></span>",
                    unsafe_allow_html=True,
                )
                r2.caption(f"Confidence: {f.confidence:.2f}\n\nSeverity: {f.severity.value}")
                if r3.button("Inspect Evidence", key=f"dash_open_{f.finding_id}", width="stretch"):
                    st.session_state["selected_finding_id"] = f.finding_id
                    st.session_state["active_view"] = "Evidence Inspection Panel"
                    st.rerun()


def _view_document_workspace() -> None:
    st.subheader("Real DPR PDF Ingestion & Local Case Workspace")
    st.markdown(
        "Upload the **Main DPR Report** and **Schedules A, B, C, D** as PDFs. "
        "Original PDFs are stored locally under `data/cases/<case_name>/` (single-machine storage only, not cloud backup or multi-user sync) and parsed via **PyMuPDF** preserving exact physical page numbers."
    )

    for warn in st.session_state.get("last_ingest_warnings", []):
        st.warning(warn)

    # Saved Case Loader (Priority 2)
    saved_cases = list_saved_cases()
    if saved_cases:
        with st.container(border=True):
            st.markdown("#### Load Saved Local Case")
            case_labels = {}
            for cm in saved_cases:
                cname = cm.get("case_name", "Unknown")
                dcnt = len(cm.get("documents", []))
                upd = cm.get("updated_at", "")
                lbl = f"{cname} ({dcnt} PDF(s){f' — updated {upd}' if upd else ''})"
                case_labels[lbl] = cname

            lc1, lc2 = st.columns([2.6, 1.2])
            chosen_case_lbl = lc1.selectbox("Saved Local Cases (`data/cases/`)", list(case_labels.keys()))
            if lc2.button("Load Saved Case", type="primary", width="stretch"):
                target_case = case_labels[chosen_case_lbl]
                try:
                    loaded_docs, warnings, _ = load_saved_case(target_case)
                    if not loaded_docs:
                        st.error(f"No readable PDFs found in saved case '{target_case}'.")
                    else:
                        st.session_state["documents"] = loaded_docs
                        st.session_state["active_case_name"] = sanitize_case_name(target_case)
                        st.session_state["last_ingest_warnings"] = warnings
                        _recompute_analysis(case_name=sanitize_case_name(target_case))
                        st.session_state["active_view"] = "Executive Dashboard"
                        st.rerun()
                except Exception as exc:
                    st.error(f"Could not load case '{target_case}': {exc}")

    # Primary Real PDF Upload Experience (Priority 1 & 2)
    st.markdown("#### Upload Real DPR PDFs (Main DPR, Schedule A, Schedule B, Schedule C, Schedule D)")
    uploaded_files = st.file_uploader(
        "Upload DPR PDF Documents",
        type=["pdf"],
        accept_multiple_files=True,
        help="Upload Main DPR Report and Schedules A–D to save locally and cross-link engineering assets.",
    )

    role_options = [r.value for r in DocumentRole]
    role_by_val = {r.value: r for r in DocumentRole}

    if uploaded_files:
        st.markdown("##### Confirm Case Name & Document Roles")
        c_case1, c_case2 = st.columns([2.0, 2.0])
        case_name_input = c_case1.text_input(
            "Case Identifier (stored in data/cases/<case_name>/)",
            value=st.session_state.get("active_case_name") or "NH-753B",
        )
        safe_case = sanitize_case_name(case_name_input)
        exists_flag = case_exists(safe_case)
        allow_update = c_case2.checkbox(
            f"Allow adding/updating files in existing case '{safe_case}'"
            if exists_flag
            else "Replace demo/previous session documents on ingest",
            value=not exists_flag,
            help="Protects existing saved cases from accidental modification unless explicitly enabled.",
        )

        selected_roles: Dict[str, DocumentRole] = {}
        for uf in uploaded_files:
            inferred = infer_document_role(uf.name)
            c1, c2 = st.columns([2.2, 1.8])
            c1.write(f"📄 **{uf.name}** ({len(uf.getvalue()) / 1024:.1f} KB)")
            chosen_lbl = c2.selectbox(
                f"Role for {uf.name}",
                role_options,
                index=role_options.index(inferred.value),
                key=f"role_sel_{uf.name}",
                label_visibility="collapsed",
            )
            selected_roles[uf.name] = role_by_val[chosen_lbl]

        if st.button("Save Case PDFs & Run Engineering Scrutiny", type="primary", width="stretch"):
            if exists_flag and not allow_update:
                st.error(
                    f"Case '{safe_case}' already exists under data/cases/{safe_case}/. "
                    "Choose a new case name or check 'Allow adding/updating files in existing case'."
                )
            else:
                items: List[Tuple[bytes, str, DocumentRole]] = [
                    (uf.getvalue(), uf.name, selected_roles[uf.name]) for uf in uploaded_files
                ]
                try:
                    with st.spinner("Validating PDFs, saving case files, extracting text, linking assets, and detecting observations..."):
                        saved_docs, _, warnings = save_uploaded_case(
                            safe_case,
                            items,
                            allow_update_existing=True,
                        )
                        # Reload full case so previously saved files + newly added files are analyzed together
                        full_docs, load_warnings, _ = load_saved_case(safe_case)
                    st.session_state["documents"] = full_docs if full_docs else saved_docs
                    st.session_state["active_case_name"] = safe_case
                    st.session_state["last_ingest_warnings"] = warnings + load_warnings
                    _recompute_analysis(case_name=safe_case)
                    st.session_state["active_view"] = "Executive Dashboard"
                    st.rerun()
                except Exception as exc:
                    st.error(f"Ingestion failed safely without overwriting valid files: {exc}")

    st.markdown("---")
    with st.expander("Demo / Fallback Corpus", expanded=False):
        st.warning(
            "Synthetic Demonstration Mode: Loads simulated NH-753B excerpts for offline testing. "
            "Synthetic records are explicitly labeled DEMO and are kept strictly separate from real uploaded cases."
        )
        c_demo, c_gen = st.columns(2)
        with c_demo:
            st.markdown("##### Synthetic Pilot Simulation (In-Memory)")
            if st.button("Load Synthetic NH-753B Demo Data", width="stretch"):
                st.session_state["documents"] = load_demo_documents()
                st.session_state["active_case_name"] = ""
                st.session_state["last_ingest_warnings"] = []
                _recompute_analysis(case_name="")
                st.session_state["active_view"] = "Executive Dashboard"
                st.rerun()

        with c_gen:
            st.markdown("##### Generate Sample NH-753B PDFs")
            if st.button("Generate Sample PDFs in sample_pdfs/", width="stretch"):
                paths = generate_sample_nh753b_pdfs(Path("sample_pdfs"))
                st.success(f"Generated {len(paths)} sample PDFs in `sample_pdfs/`.")

    docs: List[DocumentRecord] = st.session_state["documents"]
    if docs:
        st.markdown("---")
        st.subheader("Active Document Registry & Page-Level Text Inspector")
        reg_df = pd.DataFrame(
            [
                {
                    "Document Name": d.doc_name,
                    "Assigned Role": d.doc_role.value,
                    "Pages": d.page_count,
                    "Extracted Chars": d.total_chars,
                    "Source Type": "SYNTHETIC DEMO" if d.is_demo else "UPLOADED PDF",
                    "Notes": d.ingest_notes or "OK",
                }
                for d in docs
            ]
        )
        st.dataframe(reg_df, width="stretch", hide_index=True)

        doc_map = {d.doc_name: d for d in docs}
        p_col1, p_col2 = st.columns([2.2, 1.0])
        sel_doc_name = p_col1.selectbox("Inspect Document Text", list(doc_map.keys()))
        sel_doc = doc_map[sel_doc_name]
        sel_page_num = p_col2.number_input(
            "Page Number",
            min_value=1,
            max_value=max(1, sel_doc.page_count),
            value=1,
            step=1,
        )
        page_obj = next((p for p in sel_doc.pages if p.page_number == int(sel_page_num)), None)
        if page_obj:
            st.text_area(
                f"Extracted Text — {sel_doc.doc_name} (Page {page_obj.page_number})",
                value=page_obj.text,
                height=230,
                disabled=True,
            )


def _view_entity_explorer(res: ScrutinyAnalysisResult) -> None:
    st.subheader("Engineering Entity Explorer (Original vs. Normalized Values)")
    st.caption(
        "Every extracted entity retains its verbatim source text alongside normalized chainage (Km/m), dimensions, and INR Crore cost."
    )

    f1, f2, f3, f4 = st.columns(4)
    roles = ["All"] + sorted({e.doc_role.value for e in res.entities})
    cats = ["All"] + sorted({e.asset_category for e in res.entities})
    systems = ["All", "Design", "Existing", "Unspecified"]

    sel_role = f1.selectbox("Document Role", roles)
    sel_cat = f2.selectbox("Asset Category", cats)
    sel_sys = f3.selectbox("Chainage System", systems)
    search_q = f4.text_input("Search location / snippet / standard", "")

    only_review = st.checkbox("Show only entities flagged for human verification (low confidence or missing chainage)")

    filtered = []
    for e in res.entities:
        if sel_role != "All" and e.doc_role.value != sel_role:
            continue
        if sel_cat != "All" and e.asset_category != sel_cat:
            continue
        if sel_sys != "All" and e.chainage_system != sel_sys:
            continue
        if only_review and not e.needs_human_review:
            continue
        if search_q.strip():
            q = search_q.strip().lower()
            blob = f"{e.asset_type_canonical} {e.location_name} {e.source_snippet} {' '.join(e.standards_cited)}".lower()
            if q not in blob:
                continue
        filtered.append(e)

    st.write(f"Showing **{len(filtered)}** of {len(res.entities)} extracted engineering records.")

    if not filtered:
        st.info("No entities match the selected filters.")
        return

    df = pd.DataFrame(
        [
            {
                "ID": e.entity_id,
                "Document": e.doc_name,
                "Page": e.page_number,
                "Asset Type (Normalized)": e.asset_type_canonical,
                "Asset Type (Raw)": e.asset_type_raw,
                "Raw Chainage": e.raw_chainage or "—",
                "Normalized Chainage": e.normalized_chainage_label,
                "Chainage System": e.chainage_system,
                "Raw Dimensions": e.raw_dimensions or "—",
                "Span": f"{e.span_count}x{e.span_length_m}m" if e.span_count and e.span_length_m else "—",
                "Width (m)": e.width_m,
                "VC (m)": e.vertical_clearance_m,
                "Raw Cost": e.raw_cost or "—",
                "Cost (Cr)": e.normalized_cost_cr,
                "Location": e.location_name or "—",
                "Standards Cited": ", ".join(e.standards_cited) or "—",
                "Conf": e.extraction_confidence,
                "Review?": "Yes" if e.needs_human_review else "No",
            }
            for e in filtered
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True, height=370)

    ent_options = {
        f"{e.entity_id} | {e.asset_type_canonical} @ {e.normalized_chainage_label} ({e.doc_name}, p.{e.page_number})": e
        for e in filtered
    }
    chosen_key = st.selectbox("Inspect Verbatim Source Context for Entity", list(ent_options.keys()))
    ent = ent_options[chosen_key]
    st.markdown(
        f"""
        <div class="evidence-card">
            <b>{ent.asset_type_canonical}</b> (raw: <code>{ent.asset_type_raw}</code>) &bull;
            <b>{ent.doc_name}</b>, Page {ent.page_number}, Line {ent.line_number} &bull;
            Confidence: <b>{ent.extraction_confidence:.2f}</b> ({', '.join(ent.confidence_reasons)})
            <div class="evidence-snippet">{ent.source_snippet}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _view_entity_graph(res: ScrutinyAnalysisResult) -> None:
    st.subheader("Engineering Entity Relationship Graph")
    st.caption(
        "Visualize how real-world engineering assets connect across Schedule A, B, C, D, and Main DPR documents."
    )

    if not res.clusters:
        st.info("No linked asset clusters available.")
        return

    mode = st.radio(
        "Graph Perspective",
        ["Corridor Asset-to-Document Graph", "Focused Single-Asset Evidence Graph"],
        horizontal=True,
    )

    if mode == "Corridor Asset-to-Document Graph":
        g1, g2 = st.columns([1.2, 2.0])
        only_flagged = g1.checkbox("Show only assets with findings", value=False)
        max_assets = g2.slider("Maximum assets displayed", min_value=5, max_value=60, value=30, step=5)
        fig = build_corridor_entity_graph(
            res.docs,
            res.clusters,
            res.findings,
            max_assets=max_assets,
            only_flagged=only_flagged,
        )
        st.plotly_chart(fig, width="stretch")
        st.caption(
            "Legend: Teal squares = DPR Documents | Slate circles = Consistent / Extraction Notes | Amber circles = Potential / Needs Verification | Copper/Crimson circles = Confirmed Discrepancy."
        )
    else:
        cluster_map = {
            f"{c.canonical_label} [{len(c.entities)} rec(s) | {c.link_tier}]": c for c in res.clusters
        }
        sel_lbl = st.selectbox("Select Real-World Asset Cluster", list(cluster_map.keys()))
        cluster = cluster_map[sel_lbl]
        fig = build_focused_asset_graph(cluster, res.findings)
        st.plotly_chart(fig, width="stretch")

        st.markdown("##### Cross-Document Link Rationale")
        if cluster.edges:
            edge_df = pd.DataFrame(
                [
                    {
                        "Overall Score": ed.similarity_score,
                        "Chainage Score": ed.chainage_score,
                        "Type Score": ed.type_score,
                        "Text Score": ed.text_score,
                        "Linking Rationale": ed.rationale,
                    }
                    for ed in cluster.edges
                ]
            )
            st.dataframe(edge_df, width="stretch", hide_index=True)
        else:
            st.info("Single-document record (no cross-document links formed yet).")


def _view_discrepancy_table(res: ScrutinyAnalysisResult) -> None:
    st.subheader("Prioritized Discrepancy & Verification Queue")
    st.caption(
        "Issues are ranked by Impact-Aware Priority Score (0–100). Finding Classification is kept separate from Officer Review Status."
    )

    if not res.findings:
        st.success("No discrepancies detected in the current corpus.")
        return

    c1, c2, c3, c4 = st.columns(4)
    cats = ["All"] + [c.value for c in ConflictCategory]
    sevs = ["All"] + [s.value for s in Severity]
    statuses = ["All"] + [s.value for s in ReviewStatus]

    sel_cat = c1.selectbox("Finding Classification", cats)
    sel_sev = c2.selectbox("Severity", sevs)
    sel_status = c3.selectbox("Review Status", statuses)
    query = c4.text_input("Filter asset / text", "")

    filtered = []
    for f in res.findings:
        if sel_cat != "All" and f.effective_conflict_category.value != sel_cat:
            continue
        if sel_sev != "All" and f.severity.value != sel_sev:
            continue
        if sel_status != "All" and f.review_status.value != sel_status:
            continue
        if query.strip():
            q = query.strip().lower()
            if q not in f"{f.asset_label} {f.title} {f.observation_text} {f.classification_reason}".lower():
                continue
        filtered.append(f)

    st.write(f"Displaying **{len(filtered)}** observation(s).")
    if not filtered:
        return

    rows = [
        {
            "Finding ID": f.finding_id,
            "Priority": f"{f.priority_score:.0f} ({f.priority_tier.split('–')[0].strip()})",
            "Severity": f.severity.value,
            "Classification": f.effective_conflict_category.value,
            "Asset": f.asset_label,
            "Source Doc & Page": f"{f.evidences[0].doc_name} (p.{f.evidences[0].page_number})" if f.evidences else "N/A",
            "Compared Doc(s)": (
                ", ".join(f"{e.doc_name} (p.{e.page_number})" for e in f.evidences[1:])
                if len(f.evidences) > 1
                else "None"
            ),
            "Title": f.title,
            "Conf": f.confidence,
            "Review Status": f.review_status.value,
            "Human Verification": f.human_verification.value,
        }
        for f in filtered
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True, height=340)

    st.markdown("#### Select Observation for Evidence Inspection & Officer Review")
    opt_map = {f"{f.finding_id} | [{f.priority_score:.0f}] {f.title}": f.finding_id for f in filtered}
    chosen_opt = st.selectbox("Observation", list(opt_map.keys()))
    col_b1, _ = st.columns([1.4, 3.0])
    if col_b1.button("Open in Evidence Inspector", type="primary", width="stretch"):
        st.session_state["selected_finding_id"] = opt_map[chosen_opt]
        st.session_state["active_view"] = "Evidence Inspection Panel"
        st.rerun()


def _view_evidence_inspector(res: ScrutinyAnalysisResult) -> None:
    st.subheader("Evidence Inspection & Officer Review Panel")
    if not res.findings:
        st.info("No findings available to inspect.")
        return

    finding_map = {f.finding_id: f for f in res.findings}
    labels = {f"{f.finding_id} | [{f.priority_tier}] {f.title}": f.finding_id for f in res.findings}
    label_keys = list(labels.keys())

    default_idx = 0
    sel_id = st.session_state.get("selected_finding_id")
    if sel_id and sel_id in finding_map:
        for i, k in enumerate(label_keys):
            if labels[k] == sel_id:
                default_idx = i
                break

    chosen_lbl = st.selectbox("Active Observation", label_keys, index=default_idx)
    f = finding_map[labels[chosen_lbl]]
    st.session_state["selected_finding_id"] = f.finding_id

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Priority Score", f"{f.priority_score:.1f} / 100", f.priority_tier)
    m2.metric("Finding Classification", f.effective_conflict_category.value)
    m3.metric("Severity / Confidence", f.severity.value, f"Conf: {f.confidence:.2f}")
    m4.metric("Review Status", f.review_status.value, f.human_verification.value)

    st.markdown(f"#### {f.title}")
    st.write(f.observation_text)

    with st.expander("AI Engineering Explanation", expanded=True):

        st.markdown("**1. What was flagged?**")
        st.write(f.observation_text)

        st.markdown("**2. Documents contributing to this finding**")

        if f.evidences:
            for ev in f.evidences:
                st.markdown(
                    f"- **{ev.doc_name}** — Page {ev.page_number}"
                    f" | Extracted value: `{ev.raw_value}`"
                )
        else:
            st.warning("No source evidence is available for this finding.")

        st.markdown("**3. Why does it matter?**")

        if f.impact_dimensions:
            st.write(
                "This finding is associated with the following "
                "engineering impact dimensions: "
                + ", ".join(f.impact_dimensions)
                + ". These indicate areas requiring scrutiny, "
                  "not confirmed real-world impacts."
            )
        else:
            st.write("No impact dimensions have been assigned.")

        st.markdown("**4. Recommended engineering verification**")

        st.write(
            f.suggested_action
            if f.suggested_action
            else "Manual engineering verification is required."
        )

        st.markdown("**5. Classification and verification status**")

        st.write(
            f"AI classification: **{f.conflict_category.value}**"
        )
        st.write(
            f"Human verification: **{f.human_verification.value}**"
        )

        if len(f.evidences) < 2:
            st.warning(
                "Comparison evidence is limited. "
                "Do not treat this finding as a confirmed discrepancy."
            )

    if f.classification_reason:
        st.markdown(f"**Reason for Classification:** {f.classification_reason}")
    if f.suggested_action:
        st.markdown(f"**Suggested Human-Review Action:** {f.suggested_action}")
    st.caption(f"**Impact Dimensions:** {', '.join(f.impact_dimensions)} | **Asset:** {f.asset_label} | **Corpus Key:** `{res.corpus_key}`")

    st.markdown(
        f"""
        <div class="caveat-box">
            <b>AI Verification Notice (Human Review Mandatory):</b> {f.ai_caveat}
        </div>
        """,
        unsafe_allow_html=True,
    )

    left_col, right_col = st.columns([1.45, 1.0])

    with left_col:
        st.markdown("##### Traceable Source & Compared Evidence")
        for idx, ev in enumerate(f.evidences, start=1):
            role_tag = "Primary Source" if idx == 1 else f"Compared Source {idx - 1}"
            st.markdown(
                f"""
                <div class="evidence-card">
                    <div><b>{role_tag}:</b> {ev.doc_name} &mdash; <b>Page {ev.page_number}</b>{f', Line {ev.line_number}' if ev.line_number else ''}</div>
                    <div style="font-size:0.82rem; color:#475569; margin-top:2px;">
                        Role: {ev.doc_role} &bull; Matching/Extraction Conf: {ev.extraction_confidence:.2f}
                    </div>
                    <div style="font-size:0.86rem; margin-top:6px;">
                        <b>Raw Value:</b> <code>{ev.raw_value}</code> &rarr;
                        <b>Normalized Value:</b> <code>{ev.normalized_value}</code>
                    </div>
                    <div class="evidence-snippet">{ev.source_snippet}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with right_col:
        st.markdown("##### Officer Scrutiny Decision & Workflow")
        with st.form(key=f"review_form_{f.finding_id}"):
            status_vals = [s.value for s in ReviewStatus]
            verif_vals = [v.value for v in HumanVerification]

            new_status = st.selectbox(
                "Review Workflow Status",
                status_vals,
                index=status_vals.index(f.review_status.value),
            )
            new_verif = st.selectbox(
                "Human Verification Outcome",
                verif_vals,
                index=verif_vals.index(f.human_verification.value),
            )
            new_notes = st.text_area(
                "Scrutinizing Officer Remarks / DPR Query Note",
                value=f.reviewer_notes,
                height=140,
                placeholder="Record justification, GAD reference, or consultant clarification request...",
            )
            submitted = st.form_submit_button("Save Scrutiny Update", type="primary", width="stretch")
            if submitted:
                f.review_status = ReviewStatus(new_status)
                f.human_verification = HumanVerification(new_verif)
                f.reviewer_notes = new_notes.strip()
                f.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                save_review_state(res.findings, corpus_key=res.corpus_key)
                st.success(f"Review decision saved under corpus '{res.corpus_key}'.")
                st.rerun()

        if f.review_history:
            with st.expander(f"Review History ({len(f.review_history)} entry/entries)", expanded=False):
                hist_df = pd.DataFrame(list(reversed(f.review_history)))
                st.dataframe(hist_df, width="stretch", hide_index=True)

    if res.orphaned_reviews:
        with st.expander(
            f"Preserved Prior Reviews Not Active After Reprocessing ({len(res.orphaned_reviews)})",
            expanded=False,
        ):
            st.caption(
                "These human review decisions from earlier runs of this corpus are preserved safely in data/scrutiny_state.json."
            )
            st.dataframe(pd.DataFrame(res.orphaned_reviews), width="stretch", hide_index=True)


def _view_export_report(res: ScrutinyAnalysisResult) -> None:
    st.subheader("Scrutiny Report Export & Standards Traceability")
    st.markdown(
        f"**Active Data Mode:** `{res.data_mode_label}` &bull; "
        f"**Observations:** {len(res.findings)} &bull; "
        f"**Linked Assets:** {len(res.clusters)} &bull; "
        f"**Extracted Entities:** {len(res.entities)}"
    )

    xlsx_bytes = build_excel_report_bytes(
        res.docs,
        res.entities,
        res.clusters,
        res.findings,
        res.standards_clauses,
        res.data_mode_label,
    )
    csv_bytes = findings_to_csv_bytes(res.findings)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    prefix = "NH753B_DEMO" if (res.has_demo_data and not res.has_real_data) else (res.case_name or "NHAI_DPR_Scrutiny")

    c1, c2 = st.columns(2)
    c1.download_button(
        label="Download Multi-Sheet Excel Scrutiny Report (.xlsx)",
        data=xlsx_bytes,
        file_name=f"{prefix}_Scrutiny_Report_{stamp}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        width="stretch",
    )
    c2.download_button(
        label="Download Observations Table (.csv)",
        data=csv_bytes,
        file_name=f"{prefix}_Observations_{stamp}.csv",
        mime="text/csv",
        width="stretch",
    )

    st.markdown("---")
    st.subheader("Extracted Technical Standards & Schedule D Clause Excerpts")
    if res.standards_clauses:
        std_df = pd.DataFrame(
            [
                {
                    "Standard Code": s.standard_code,
                    "Reference": s.clause_ref,
                    "Source Document": s.source_doc_name,
                    "Page": s.source_page,
                    "Verified in Uploaded Docs": "Yes (Excerpt Extracted)" if s.verified_in_uploaded_docs else "No",
                    "Excerpt": s.raw_excerpt,
                }
                for s in res.standards_clauses
            ]
        )
        st.dataframe(std_df, width="stretch", hide_index=True)
    else:
        st.info(
            "No substantive IRC/MoRTH requirement excerpts were extracted from Schedule D in the current corpus. "
            "Cited standards remain marked as Needs Human Verification."
        )


def main() -> None:
    _init_session_state()
    view = _render_sidebar()
    analysis: ScrutinyAnalysisResult | None = st.session_state["analysis"]
    _render_header(analysis)

    # Priority 1: When no documents are loaded, land directly on Real DPR PDF Ingestion
    if view == "Document Workspace" or analysis is None:
        _view_document_workspace()
        return

    if view == "Executive Dashboard":
        _view_executive_dashboard(analysis)
    elif view == "Engineering Entity Explorer":
        _view_entity_explorer(analysis)
    elif view == "Entity Relationship Graph":
        _view_entity_graph(analysis)
    elif view == "Discrepancy Review Table":
        _view_discrepancy_table(analysis)
    elif view == "Evidence Inspection Panel":
        _view_evidence_inspector(analysis)
    elif view == "Scrutiny Report Export":
        _view_export_report(analysis)


if __name__ == "__main__":
    main()
