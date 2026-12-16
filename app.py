import asyncio
import html
import json
import os
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from agent import resolve_company_peppol
from file_utils import parse_uploaded_companies, build_download_response

st.set_page_config(
    page_title="Peppol Participant Directory & Verification",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --- Light Pastel Enterprise Styling ---
st.markdown(
    """
    <style>
        .stApp {
            background-color: #F7F9FB;
            color: #1F2937;
        }
        [data-testid="stSidebar"] {
            background-color: #FFFFFF;
            border-right: 1px solid #E3E9EF;
        }
        .erp-header {
            background-color: #EDF4F2;
            border: 1px solid #D5E5E0;
            border-left: 4px solid #5C8D80;
            padding: 1.15rem 1.45rem;
            border-radius: 6px;
            color: #1E332D;
            margin-bottom: 1.25rem;
        }
        .erp-badge {
            display: inline-block;
            background-color: #DCECE7;
            color: #2F5C50;
            border: 1px solid #C2DDD5;
            padding: 0.15rem 0.55rem;
            border-radius: 4px;
            font-size: 0.72rem;
            font-weight: 600;
            letter-spacing: 0.04em;
            text-transform: uppercase;
            margin-bottom: 0.4rem;
        }
        .erp-title {
            font-size: 1.4rem;
            font-weight: 600;
            margin: 0;
            color: #1E332D;
        }
        .erp-subtitle {
            font-size: 0.88rem;
            color: #4A635C;
            margin: 0.3rem 0 0 0;
        }
        .result-card {
            background-color: #FFFFFF;
            border: 1px solid #E3E9EF;
            border-left: 4px solid #5C8D80;
            border-radius: 6px;
            padding: 1rem 1.2rem;
            margin-top: 0.75rem;
            color: #1F2937;
            line-height: 1.65;
            font-size: 0.92rem;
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


def extract_row_fields(row: dict, lookup_mode: str = "auto") -> tuple[str, str | None, str]:
    lowered = {str(k).lower().strip(): v for k, v in row.items()}
    if lookup_mode == "peppol_to_company":
        candidates = ["peppol_id", "participant_id", "endpoint_id", "id", "company_name", "company", "name"]
    else:
        candidates = ["company_name", "company", "name", "peppol_id", "participant_id", "endpoint_id", "id"]

    query_val = ""
    for key in candidates:
        val = lowered.get(key)
        if val is not None and str(val).strip():
            query_val = val
            break
    if not str(query_val).strip():
        query_val = next(iter(row.values()), "")

    country = lowered.get("country") or lowered.get("country_code") or None
    extra = json.dumps({k: v for k, v in row.items() if str(v).strip()})
    return str(query_val).strip(), str(country).strip() if country else None, extra


def _format_bool_label(val: bool | None) -> str:
    if val is True:
        return "Verified"
    if val is False:
        return "No"
    return "—"


def _init_analytics():
    if "_tracked" in st.session_state:
        return
    code = os.getenv("GOATCOUNTER_CODE", "").strip()
    if not code:
        try:
            code = str(st.secrets.get("GOATCOUNTER_CODE", "")).strip()
        except Exception:
            code = ""
    if code:
        st.session_state._tracked = True
        safe_code = html.escape(code, quote=True)
        components.html(
            f'<script data-goatcounter="https://{safe_code}.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>',
            height=0,
        )


_init_analytics()


# --- Sidebar ---
with st.sidebar:
    st.markdown("### Lookup Configuration")
    st.caption("Peppol Directory & SML/SMP Verification")
    st.divider()
    default_country = st.text_input("Default Country Filter (ISO-2)", value="AE", max_chars=2)
    lookup_mode_label = st.selectbox(
        "Lookup Direction",
        options=["Auto-detect", "Company Name → Peppol ID", "Peppol ID → Company Name"],
        index=0,
        help="Auto-detect identifies whether each input is a legal entity name or a Peppol participant identifier.",
    )
    lookup_mode_map = {
        "Auto-detect": "auto",
        "Company Name → Peppol ID": "company_to_peppol",
        "Peppol ID → Company Name": "peppol_to_company",
    }
    lookup_mode = lookup_mode_map[lookup_mode_label]
    use_llm = st.toggle(
        "Enable LLM Disambiguation",
        value=False,
        help="Off: deterministic Directory + SML/SMP lookup. On: uses LangGraph agent to normalize ambiguous names.",
    )
    concurrency_limit = st.slider("Batch Concurrency", min_value=1, max_value=5, value=1)
    st.divider()
    st.markdown(
        "**Supported Batch Formats**\n"
        "- Excel (`.xlsx`, `.xls`)\n"
        "- CSV (`.csv`)\n"
        "- JSON (`.json`)\n"
        "- Plain Text (`.txt`)"
    )
    st.caption("Resolution pipeline: Peppol Directory REST API → SML NAPTR (DNS) → SMP XML.")

# --- Header Banner ---
st.markdown(
    """
    <div class="erp-header">
        <div class="erp-badge">UAE PINT AE &amp; PEPPOL E-INVOICING</div>
        <h1 class="erp-title">Peppol Participant Directory &amp; Verification</h1>
        <p class="erp-subtitle">Bidirectional lookup and live SML/SMP verification for counterparty onboarding and ERP master data enrichment.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

tab_single, tab_batch = st.tabs(["Single Lookup", "Batch Enrichment & Export"])

# --- Tab 1: Single Lookup ---
with tab_single:
    col1, col2 = st.columns([2.5, 1])
    with col1:
        company_input = st.text_input(
            "Company Name or Peppol Participant ID",
            placeholder="e.g., AL HAYAT PHARMACEUTICALS LLC SP or 0235:1049984741",
        )
    with col2:
        country_input = st.text_input(
            "Country Code (optional)",
            value=default_country,
            max_chars=2,
        )

    extra_input = st.text_input(
        "Additional Reference Context (optional)",
        placeholder="e.g., Emirate, TRN, or Trade License reference",
    )

    if st.button("Verify & Resolve", type="primary"):
        if not company_input.strip():
            st.warning("Enter a company name or Peppol participant ID to continue.")
        else:
            spinner_msg = (
                "Resolving via LangGraph agent and Peppol Directory..."
                if use_llm
                else "Querying Peppol Directory and verifying SML/SMP..."
            )
            with st.spinner(spinner_msg):
                try:
                    match = run_async(
                        resolve_company_peppol(
                            company_name=company_input.strip(),
                            country=country_input.strip() or None,
                            extra_context=extra_input.strip(),
                            use_llm=use_llm,
                            lookup_mode=lookup_mode,
                        )
                    )
                except Exception as exc:
                    if use_llm:
                        st.warning(
                            f"LLM disambiguation unavailable ({type(exc).__name__}); using deterministic Directory lookup."
                        )
                        match = run_async(
                            resolve_company_peppol(
                                company_name=company_input.strip(),
                                country=country_input.strip() or None,
                                extra_context=extra_input.strip(),
                                use_llm=False,
                                lookup_mode=lookup_mode,
                            )
                        )
                    else:
                        st.error(f"Lookup failed: {exc}")
                        st.stop()

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Peppol ID", match.peppol_id or "Not Found")
            m2.metric("Confidence", match.confidence.upper())
            m3.metric("SML / SMP Active", _format_bool_label(match.smp_active))
            m4.metric("UAE PINT AE", "Supported" if match.supports_pint_ae is True else ("No" if match.supports_pint_ae is False else "—"))

            resolved_country = match.country_code or (country_input.upper() if country_input else "—")
            direction_label = (
                "Peppol ID → Company" if match.lookup_type == "peppol_to_company" else "Company → Peppol ID"
            )
            st.markdown(
                f"""
                <div class="result-card">
                    <strong>Direction:</strong> {html.escape(direction_label)}<br/>
                    <strong>Input Query:</strong> {html.escape(match.input_company_name)}<br/>
                    <strong>Registered Entity Name:</strong> {html.escape(match.matched_company_name or "—")}<br/>
                    <strong>Country:</strong> {html.escape(resolved_country)} &nbsp;|&nbsp; <strong>Registration Date:</strong> {html.escape(match.registration_date or "—")}<br/>
                    <strong>SMP Host:</strong> {html.escape(match.smp_url or "—")}<br/>
                    <strong>Resolution Notes:</strong> {html.escape(match.notes)}
                </div>
                """,
                unsafe_allow_html=True,
            )
            if match.doc_types:
                with st.expander(f"Supported Document Types ({len(match.doc_types)})"):
                    for dt in match.doc_types:
                        st.code(dt, language=None)

# --- Tab 2: Batch Enrichment & Export ---
with tab_batch:
    uploaded_file = st.file_uploader(
        "Upload counterparty file (names, Peppol IDs, or mixed)",
        type=["xlsx", "xls", "csv", "json", "txt"],
    )
    export_format = st.selectbox(
        "Export Format",
        options=["xlsx", "csv", "json", "txt"],
        index=0,
    )

    if uploaded_file is not None:
        if st.button("Run Batch Verification", type="primary"):
            class _UploadAdapter:
                def __init__(self, f):
                    self.filename = f.name
                    self._data = f.getvalue()

                async def read(self):
                    return self._data

            records = run_async(parse_uploaded_companies(_UploadAdapter(uploaded_file)))
            st.info(f"Loaded **{len(records)}** record(s) from `{uploaded_file.name}`.")

            progress_bar = st.progress(0)
            status_text = st.empty()
            semaphore = asyncio.Semaphore(concurrency_limit)

            async def process_all():
                completed = 0
                results = [None] * len(records)

                async def worker(idx: int, row: dict):
                    nonlocal completed
                    name, row_country, extra = extract_row_fields(row, lookup_mode=lookup_mode)
                    effective_country = row_country or (default_country.strip() or None)
                    async with semaphore:
                        try:
                            match = await resolve_company_peppol(
                                name, effective_country, extra, use_llm=use_llm, lookup_mode=lookup_mode
                            )
                            row_data = match.model_dump()
                            row_data["doc_types"] = "; ".join(row_data.get("doc_types") or [])
                            results[idx] = {**row, **row_data}
                        except Exception as exc:
                            if use_llm:
                                try:
                                    fallback = await resolve_company_peppol(
                                        name, effective_country, extra, use_llm=False, lookup_mode=lookup_mode
                                    )
                                    row_data = fallback.model_dump()
                                    row_data["doc_types"] = "; ".join(row_data.get("doc_types") or [])
                                    row_data["notes"] = f"Deterministic fallback ({type(exc).__name__}): {row_data['notes']}"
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
                                        "lookup_type": lookup_mode,
                                        "smp_active": None,
                                        "smp_url": None,
                                        "registration_date": None,
                                        "supports_pint_ae": None,
                                        "doc_types": "",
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
                                    "lookup_type": lookup_mode,
                                    "smp_active": None,
                                    "smp_url": None,
                                    "registration_date": None,
                                    "supports_pint_ae": None,
                                    "doc_types": "",
                                }
                        if concurrency_limit > 1:
                            await asyncio.sleep(0.55)
                        completed += 1
                        progress_bar.progress(min(completed / max(len(records), 1), 1.0))
                        status_text.caption(f"Processed {completed} of {len(records)} records...")

                await asyncio.gather(*(worker(i, r) for i, r in enumerate(records)))
                return results

            enriched_rows = run_async(process_all())
            result_df = pd.DataFrame(enriched_rows)

            total_count = len(enriched_rows)
            resolved_count = sum(1 for r in enriched_rows if r.get("confidence") not in ("not_found", "error"))
            smp_count = sum(1 for r in enriched_rows if r.get("smp_active") is True)
            pint_count = sum(1 for r in enriched_rows if r.get("supports_pint_ae") is True)

            s1, s2, s3, s4 = st.columns(4)
            s1.metric("Records Processed", total_count)
            s2.metric("Resolved", resolved_count)
            s3.metric("SML / SMP Active", smp_count)
            s4.metric("UAE PINT AE Ready", pint_count)

            st.subheader("Verification Results")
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
                label=f"Download Results (.{ext})",
                data=file_bytes,
                file_name=f"peppol_results.{ext}",
                mime=streaming_resp.media_type,
                type="primary",
            )
