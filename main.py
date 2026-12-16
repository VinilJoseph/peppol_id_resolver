import asyncio
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Query
from pydantic import BaseModel
from agent import resolve_company_peppol, PeppolMatchResult
from file_utils import parse_uploaded_companies, build_download_response

app = FastAPI(title="Peppol ID Lookup API with LangGraph")


class SingleLookupRequest(BaseModel):
    company_name: str
    country: Optional[str] = None
    extra_context: Optional[str] = ""


@app.post("/lookup", response_model=PeppolMatchResult)
async def lookup_single_company(req: SingleLookupRequest):
    """Single company name -> LangGraph agent -> Peppol ID."""
    return await resolve_company_peppol(
        company_name=req.company_name,
        country=req.country,
        extra_context=req.extra_context or "",
    )


@app.post("/batch-lookup")
async def lookup_batch_file(
    file: UploadFile = File(...),
    output_format: str = Query("xlsx", description="xlsx, csv, json, or txt"),
):
    """Upload .xlsx/.csv/.json/.txt -> resolve all rows concurrently -> download file."""
    records = await parse_uploaded_companies(file)
    semaphore = asyncio.Semaphore(5)  # Limit to 5 concurrent agent runs

    async def process_row(row: dict) -> dict:
        # Flexibly detect company name and country columns regardless of casing
        lowered = {str(k).lower().strip(): v for k, v in row.items()}
        name = (
            lowered.get("company_name")
            or lowered.get("company")
            or lowered.get("name")
            or next(iter(row.values()), "")
        )
        country = lowered.get("country") or lowered.get("country_code") or None
        extra = json.dumps({k: v for k, v in row.items() if str(v).strip()})

        async with semaphore:
            match = await resolve_company_peppol(str(name), str(country) if country else None, extra)
            return {**row, **match.model_dump()}

    enriched_rows = await asyncio.gather(*(process_row(r) for r in records))
    return build_download_response(enriched_rows, output_format)