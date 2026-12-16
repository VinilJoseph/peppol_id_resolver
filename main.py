import asyncio
import json
from typing import Optional
from fastapi import FastAPI, HTTPException, UploadFile, File, Query
from pydantic import BaseModel
from agent import resolve_company_peppol, PeppolMatchResult
from file_utils import parse_uploaded_companies, build_download_response

app = FastAPI(
    title="Peppol Participant Directory & Verification API",
    description="Bidirectional Peppol ID lookup, SML/SMP verification, and batch enrichment service.",
    version="1.0.0",
)


@app.get("/health")
async def health_check():
    """Service health endpoint."""
    return {"status": "ok"}


class SingleLookupRequest(BaseModel):
    query: Optional[str] = None
    company_name: Optional[str] = None
    peppol_id: Optional[str] = None
    country: Optional[str] = None
    extra_context: Optional[str] = ""
    lookup_mode: str = "auto"
    use_llm: bool = False


class ReverseLookupRequest(BaseModel):
    peppol_id: str
    country: Optional[str] = None
    use_llm: bool = False


@app.post("/lookup", response_model=PeppolMatchResult)
async def lookup_single(req: SingleLookupRequest):
    """Auto-detecting single lookup: Company Name <-> Peppol ID."""
    target = (req.query or req.peppol_id or req.company_name or "").strip()
    if not target:
        raise HTTPException(400, "Provide 'query', 'company_name', or 'peppol_id'.")
    mode = "peppol_to_company" if (req.peppol_id and not req.query and not req.company_name) else req.lookup_mode
    return await resolve_company_peppol(
        company_name=target,
        country=req.country,
        extra_context=req.extra_context or "",
        use_llm=req.use_llm,
        lookup_mode=mode,
    )


@app.post("/reverse-lookup", response_model=PeppolMatchResult)
async def reverse_lookup(req: ReverseLookupRequest):
    """Explicit reverse lookup: Peppol ID -> Company Name + SML/SMP check."""
    return await resolve_company_peppol(
        company_name=req.peppol_id.strip(),
        country=req.country,
        use_llm=req.use_llm,
        lookup_mode="peppol_to_company",
    )


@app.post("/batch-lookup")
async def lookup_batch_file(
    file: UploadFile = File(...),
    output_format: str = Query("xlsx", description="xlsx, csv, json, or txt"),
    lookup_mode: str = Query("auto", description="auto, company_to_peppol, or peppol_to_company"),
    use_llm: bool = Query(False, description="Enable LangGraph LLM agent"),
):
    """Upload .xlsx/.csv/.json/.txt -> resolve all rows -> download enriched file."""
    records = await parse_uploaded_companies(file)
    semaphore = asyncio.Semaphore(2)

    async def process_row(row: dict) -> dict:
        lowered = {str(k).lower().strip(): v for k, v in row.items()}
        if lookup_mode == "peppol_to_company":
            keys = ["peppol_id", "participant_id", "endpoint_id", "id", "company_name", "company", "name"]
        else:
            keys = ["company_name", "company", "name", "peppol_id", "participant_id", "endpoint_id", "id"]

        target = ""
        for k in keys:
            val = lowered.get(k)
            if val is not None and str(val).strip():
                target = str(val).strip()
                break
        if not target:
            target = str(next(iter(row.values()), "")).strip()

        country = lowered.get("country") or lowered.get("country_code") or None
        extra = json.dumps({k: v for k, v in row.items() if str(v).strip()})

        async with semaphore:
            match = await resolve_company_peppol(
                target,
                str(country).strip() if country else None,
                extra,
                use_llm=use_llm,
                lookup_mode=lookup_mode,
            )
            data = match.model_dump()
            data["doc_types"] = "; ".join(data.get("doc_types") or [])
            return {**row, **data}

    enriched_rows = await asyncio.gather(*(process_row(r) for r in records))
    return build_download_response(enriched_rows, output_format)
