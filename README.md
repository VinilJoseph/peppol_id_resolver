# Peppol Participant ID Resolver

Automates the discovery and verification of official **Peppol Participant IDs** via the public [Peppol Directory API](https://directory.peppol.eu/search/1.0/json), with both a **Streamlit Web UI** and a **FastAPI REST API**.

## Features
- **Single & Batch Lookup**: Look up individual companies or upload `.xlsx`, `.xls`, `.csv`, `.json`, or `.txt` files.
- **LLM-Free Direct Mode (Default)**: Fast, zero-cost deterministic lookup with automatic honorific/legal-suffix cleaning and fuzzy scoring.
- **Optional AI Agent Mode (LangGraph)**: Toggle **Use AI Agent (LLM)** in the UI to disambiguate complex company names using an LLM.
- **ERP-Ready Export**: Download enriched results as `.xlsx`, `.csv`, `.json`, or `.txt`.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

If using the optional AI Agent mode, create a `.env` file with your API key:
```env
OPENAI_API_KEY=your_api_key_here
# Optional OpenAI-compatible endpoint:
# LLM_BASE_URL=https://openrouter.ai/api/v1
# LLM_MODEL=gpt-4o-mini
```

## Run

### Streamlit UI
```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

### FastAPI Server
```powershell
.\.venv\Scripts\uvicorn.exe main:app --reload
```
