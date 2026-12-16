import asyncio
import json
import pandas as pd
import streamlit as st

from agent import resolve_company_peppol
from file_utils import parse_uploaded_companies, build_download_response

st.set_page_config(
    page_title="UAE Peppol ID Lookup | FACTS ERP",
    page_icon="🇦🇪",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --- Light Pastel Enterprise UI Styling ---
st.markdown(
    """
    <style>
        .stApp {
            background-color: #F7F9FB;
            color: #2C3E50;
        }
        [data-testid="stSidebar"] {
            background-color: #FFFFFF;
            border-right: 1px solid #E3E9EF;
        }
        .erp-header {
            background-color: #EDF4F2;
            border: 1px solid #D5E5E0;
            border-left: 5px solid #6B9E8F;
            padding: 1.2rem 1.5rem;
            border-radius: 8px;
            color: #243B35;
            margin-bottom: 1.25rem;
        }
        .erp-badge {
            display: inline-block;
            background-color: #DCECE7;
            color: #356356;
            border: 1px solid #C2DDD5;
            padding: 0.15rem 0.6rem;
            border-radius: 4px;
            font-size: 0.72rem;
            font-weight: 600;
            letter-spacing: 0.03em;
            margin-bottom: 0.45rem;
        }
        .erp-title {
            font-size: 1.45rem;
            font-weight: 600;
            margin: 0;
            color: #1E332D;
        }
        .erp-subtitle {
            font-size: 0.88rem;
            color: #4D665F;
            margin: 0.3rem 0 0 0;
        }
        .result-card {
            background-color: #FFFFFF;
            border: 1px solid #E3E9EF;
            border-left: 4px solid #7BA79A;
            border-radius: 6px;
            padding: 1rem 1.2rem;
            margin-top: 0.75rem;
            color: #2C3E50;
        }
        .stButton > button[kind="primary"] {
            background-color: #5C8D80;
            border: 1px solid #5C8D80;
            color: #FFFFFF;
            font-weight: 500;
        }
        .stButton > button[kind="primary"]:hover {
            background-color: #4B786C;
            border-color: #4B786C;
        }
    </style>
    """,
    unsafe_allow_html=True,
)


def run_async(coro):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        import nest_asyncio
        nest_asyncio.apply()
        return loop.run_until_complete(coro)

    if "_event_loop" not in st.session_state or st.session_state._event_loop.is_closed():
        st.session_state._event_loop = asyncio.new_event_loop()
    return st.session_state._event_loop.run_until_complete(coro)


def extract_row_fields(row: dict) -> tuple[str, str | None, str]:
    lowered = {str(k).lower().strip(): v for k, v in row.items()}
    name = (
        lowered.get("company_name")
        or lowered.get("company")
        or lowered.get("name")
        or next(iter(row.values()), "")
    )
    country = lowered.get("country") or lowered.get("country_code") or None
    extra = json.dumps({k: v for k, v in row.items() if str(v).strip()})
    return str(name).strip(), str(country).strip() if country else None, extra


# --- Sidebar ---
with st.sidebar:
    st.markdown("### 🇦🇪 UAE E-Invoicing & ERP")
    st.caption("Peppol Directory Lookup Console")
    st.divider()
    default_country = st.text_input("Default Country Filter (ISO-2)", value="AE")
    use_llm = st.toggle(
        "Use AI Agent (LLM)",
        value=False,
        help="Off: fast direct Peppol Directory lookup (no LLM cost). On: use LangGraph AI agent.",
    )
    concurrency_limit = st.slider("Batch Concurrency", min_value=1, max_value=5, value=1)
    st.divider()
    st.markdown(
        "**Supported Batch Inputs:**\n"
        "- Excel (`.xlsx`, `.xls`)\n"
        "- CSV (`.csv`)\n"
        "- JSON (`.json`)\n"
        "- Text list (`.txt`)"
    )

# --- Header Banner ---
st.markdown(
    """
    <div class="erp-header">
        <div class="erp-badge">UAE PEPPOL &amp; ERP DIRECTORY WORKBENCH</div>
        <h1 class="erp-title">Peppol Participant ID Resolver</h1>
        <p class="erp-subtitle">Look up single companies or batch-enrich vendor/customer files for export into ERP &amp; e-invoicing workflows.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

tab_single, tab_batch = st.tabs(["Single Company Lookup", "Batch File Upload & Export"])

# --- Tab 1: Single Company Lookup ---
with tab_single:
    col1, col2 = st.columns([2.5, 1])
    with col1:
        company_input = st.text_input(
            "Company / Legal Entity Name",
            placeholder="e.g., Ms. AL HAYAT PHARMACEUTICALS LLC SP",
        )
    with col2:
        country_input = st.text_input(
            "Country Code (optional)",
            value=default_country,
            max_chars=2,
        )

    extra_input = st.text_input(
        "Additional Entity Context (optional)",
        placeholder="e.g., Sharjah, UAE / TRN or Trade License details",
    )

    if st.button("Resolve Peppol ID", type="primary"):
        if not company_input.strip():
            st.warning("Please enter a company name first.")
        else:
            spinner_msg = (
                "Querying Peppol Directory via LangGraph AI agent..."
                if use_llm
                else "Querying Peppol Directory directly..."
            )
            with st.spinner(spinner_msg):
                try:
                    match = run_async(
                        resolve_company_peppol(
                            company_name=company_input.strip(),
                            country=country_input.strip() or None,
                            extra_context=extra_input.strip(),
                            use_llm=use_llm,
                        )
                    )
                except Exception as exc:
                    if use_llm:
                        st.warning(f"AI Agent unavailable ({type(exc).__name__}). Falling back to direct Peppol Directory lookup.")
                        match = run_async(
                            resolve_company_peppol(
                                company_name=company_input.strip(),
                                country=country_input.strip() or None,
                                extra_context=extra_input.strip(),
                                use_llm=False,
                            )
                        )
                    else:
                        st.error(f"Lookup failed: {exc}")
                        st.stop()

            m1, m2, m3 = st.columns(3)
            m1.metric("Peppol ID", match.peppol_id or "Not Found")
            m2.metric("Confidence", match.confidence.upper())
            m3.metric("Country", match.country_code or (country_input.upper() if country_input else "—"))

            st.markdown(
                f"""
                <div class="result-card">
                    <strong>Input Name:</strong> {match.input_company_name}<br/>
                    <strong>Matched Directory Name:</strong> {match.matched_company_name or "—"}<br/>
                    <strong>Agent Notes:</strong> {match.notes}
                </div>
                """,
                unsafe_allow_html=True,
            )

# --- Tab 2: Batch File Upload & Download ---
with tab_batch:
    uploaded_file = st.file_uploader(
        "Upload a file containing company details",
        type=["xlsx", "xls", "csv", "json", "txt"],
    )
    export_format = st.selectbox(
        "Downloadable Output Format",
        options=["xlsx", "csv", "json", "txt"],
        index=0,
    )

    if uploaded_file is not None:
        if st.button("Process Batch & Prepare Download", type="primary"):
            class _UploadAdapter:
                def __init__(self, f):
                    self.filename = f.name
                    self._data = f.getvalue()
                async def read(self):
                    return self._data

            records = run_async(parse_uploaded_companies(_UploadAdapter(uploaded_file)))
            st.info(f"Parsed **{len(records)}** record(s) from `{uploaded_file.name}`.")

            progress_bar = st.progress(0)
            status_text = st.empty()
            semaphore = asyncio.Semaphore(concurrency_limit)

            async def process_all():
                completed = 0
                results = [None] * len(records)

                async def worker(idx: int, row: dict):
                    nonlocal completed
                    name, row_country, extra = extract_row_fields(row)
                    effective_country = row_country or (default_country.strip() or None)
                    async with semaphore:
                        try:
                            match = await resolve_company_peppol(
                                name, effective_country, extra, use_llm=use_llm
                            )
                            results[idx] = {**row, **match.model_dump()}
                        except Exception as exc:
                            if use_llm:
                                try:
                                    fallback = await resolve_company_peppol(
                                        name, effective_country, extra, use_llm=False
                                    )
                                    row_data = fallback.model_dump()
                                    row_data["notes"] = f"LLM fallback ({type(exc).__name__}): {row_data['notes']}"
                                    results[idx] = {**row, **row_data}
                                except Exception as fb_exc:
                                    results[idx] = {
                                        **row,
                                        "input_company_name": name,
                                        "matched_company_name": None,
                                        "peppol_id": None,
                                        "country_code": effective_country,
                                        "confidence": "error",
                                        "notes": str(fb_exc),
                                    }
                            else:
                                results[idx] = {
                                    **row,
                                    "input_company_name": name,
                                    "matched_company_name": None,
                                    "peppol_id": None,
                                    "country_code": effective_country,
                                    "confidence": "error",
                                    "notes": str(exc),
                                }
                        completed += 1
                        progress_bar.progress(min(completed / max(len(records), 1), 1.0))
                        status_text.caption(f"Resolved {completed} of {len(records)} companies...")

                await asyncio.gather(*(worker(i, r) for i, r in enumerate(records)))
                return results

            enriched_rows = run_async(process_all())
            result_df = pd.DataFrame(enriched_rows)

            st.subheader("Preview Results")
            st.dataframe(result_df, use_container_width=True)

            streaming_resp = build_download_response(enriched_rows, export_format)

            async def collect_bytes():
                chunks = []
                if hasattr(streaming_resp.body_iterator, "__aiter__"):
                    async for chunk in streaming_resp.body_iterator:
                        chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
                else:
                    for chunk in streaming_resp.body_iterator:
                        chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
                return b"".join(chunks)

            file_bytes = run_async(collect_bytes())
            ext = export_format.lstrip(".")
            st.download_button(
                label=f"⬇️ Download peppol_results.{ext}",
                data=file_bytes,
                file_name=f"peppol_results.{ext}",
                mime=streaming_resp.media_type,
                type="primary",
            )