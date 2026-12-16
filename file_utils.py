import io
import json
import pandas as pd
from fastapi import UploadFile, HTTPException
from fastapi.responses import StreamingResponse


async def parse_uploaded_companies(file: UploadFile) -> list[dict]:
    """Extracts a list of company records from .xlsx, .csv, .json, or .txt."""
    filename = (file.filename or "").lower()
    raw = await file.read()

    if filename.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(raw))
        return df.fillna("").to_dict(orient="records")

    if filename.endswith(".csv"):
        df = pd.read_csv(io.BytesIO(raw))
        return df.fillna("").to_dict(orient="records")

    if filename.endswith(".json"):
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and "companies" in data:
            return data["companies"]
        raise HTTPException(400, "JSON must be a list of objects or {'companies': [...]}")

    if filename.endswith(".txt"):
        lines = [line.strip() for line in raw.decode("utf-8").splitlines() if line.strip()]
        return [{"company_name": line} for line in lines]

    raise HTTPException(400, "Unsupported file format. Upload .xlsx, .csv, .json, or .txt")


def build_download_response(rows: list[dict], output_format: str) -> StreamingResponse:
    """Converts enriched results into a downloadable Excel, CSV, JSON, or TXT file."""
    fmt = output_format.lower().strip(".")
    df = pd.DataFrame(rows)

    if fmt == "xlsx":
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Peppol_Results")
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=peppol_results.xlsx"},
        )

    if fmt == "csv":
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=peppol_results.csv"},
        )

    if fmt == "json":
        payload = json.dumps(rows, indent=2, ensure_ascii=False)
        return StreamingResponse(
            iter([payload]),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=peppol_results.json"},
        )

    if fmt == "txt":
        lines = [
            (
                f"{r.get('input_company_name')} | {r.get('peppol_id') or 'NOT_FOUND'} | "
                f"{r.get('matched_company_name') or ''} | {r.get('country_code') or ''} | "
                f"SMP:{r.get('smp_active')} | PINT_AE:{r.get('supports_pint_ae')}"
            )
            for r in rows
        ]
        return StreamingResponse(
            iter(["\n".join(lines)]),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=peppol_results.txt"},
        )

    raise HTTPException(400, "output_format must be one of: xlsx, csv, json, txt")