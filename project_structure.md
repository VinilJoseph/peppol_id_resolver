peppol_service/
├── main.py          # FastAPI endpoints (single lookup + file upload/download)
├── agent.py         # LangGraph agent + Peppol REST API tool + structured output
└── file_utils.py    # Parsers for .xlsx, .csv, .json, .txt and downloadable exporters

### 1. Architecture Overview
[Client / UI / Caller]
   │
   ├──► POST /lookup (JSON: company_name, country)
   │       └──► LangGraph Agent ──► Tool: search_peppol_directory() ──► Structured Pydantic Result
   │
   └──► POST /batch-lookup (Upload: .xlsx, .csv, .json, or .txt + output_format)
           └──► Parser (pandas / json) ──► Async Batch Runner (LangGraph Agent) ──► Downloadable File (.xlsx / .csv / .json / .txt)