# Peppol Participant Directory & Verification Service

Bidirectional Peppol Participant ID discovery, live SML/SMP network verification, and UAE PINT AE capability inspection for ERP master data enrichment and counterparty onboarding.

## Architecture

- **`agent.py`** — Core resolution engine combining:
  - **Peppol Directory REST API** (`directory.peppol.eu/search/1.0/json`) for forward (`?name=`) and reverse (`?participant=` / `?q=`) queries.
  - **Live SML / SMP Verification** — SHA-256 Base32 SML NAPTR lookup via DNS-over-HTTPS (`dns.google`) and SMP `/businesscard` + `ServiceGroup` XML inspection.
  - **Optional LangGraph Disambiguation** — Lazy-initialized `ChatOpenAI` agent for cleaning ambiguous legal names or retrying variations when enabled.
- **`app.py`** — Streamlit web console supporting single-entity lookup and concurrent batch enrichment.
- **`main.py`** — FastAPI REST service (`/health`, `/lookup`, `/reverse-lookup`, `/batch-lookup`).
- **`file_utils.py`** — Parsers and exporters for `.xlsx`, `.xls`, `.csv`, `.json`, and `.txt`.

## Resolution Flow

```text
Input Query (Auto-detected)
  ├── Company Name ──► Peppol Directory (?name=) ──► Fuzzy/Country Scoring ──► SML Active Check
  └── Peppol ID / Bare ID
        ├── Layer 1: Directory Exact (?participant=iso6523-actorid-upis::...)
        ├── Layer 2: Directory Generic (?q=...)
        └── Layer 3: SML NAPTR (DNS) ──► SMP XML (/businesscard & ServiceGroup)
```

## Local Setup

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

If using optional LLM disambiguation, copy `.env.example` to `.env` and configure your credentials:

```powershell
Copy-Item .env.example .env
```

## Running the Services

### Streamlit Web Console
```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

### FastAPI REST API
```powershell
.\.venv\Scripts\uvicorn.exe main:app --reload
```

Sample batch inputs containing both company names and Peppol IDs are available under `samples/`.

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Service health check |
| `POST` | `/lookup` | Auto-detecting single lookup (company name or Peppol ID) |
| `POST` | `/reverse-lookup` | Explicit Peppol ID → legal entity name + SML/SMP status |
| `POST` | `/batch-lookup` | Batch enrichment for `.xlsx`, `.csv`, `.json`, or `.txt` uploads |
