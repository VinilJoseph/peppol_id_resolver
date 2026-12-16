import os
import re
from difflib import SequenceMatcher
import httpx
from typing import Optional
from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent

PEPPOL_SEARCH_URL = "https://directory.peppol.eu/search/1.0/json"


class PeppolMatchResult(BaseModel):
    input_company_name: str
    matched_company_name: Optional[str] = Field(None, description="Official name found in Peppol Directory")
    peppol_id: Optional[str] = Field(None, description="Full Peppol participant ID, e.g. iso6523-actorid-upis::0195:12345")
    country_code: Optional[str] = Field(None, description="2-letter ISO country code")
    confidence: str = Field(..., description="high, medium, low, or not_found")
    notes: str = Field(..., description="Brief explanation of match or why multiple/no results occurred")


async def _query_peppol_api(company_name: str, country_code: Optional[str] = None) -> dict:
    cleaned = company_name.strip()
    if len(cleaned) <= 2:
        return {"error": "Company name must be longer than 2 characters.", "matches": []}

    params = {"name": cleaned}
    if country_code:
        params["country"] = country_code.strip().upper()

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(PEPPOL_SEARCH_URL, params=params)
        resp.raise_for_status()
        data = resp.json()

    simplified = []
    for m in data.get("matches", [])[:10]:
        pid = m.get("participantID", {}).get("value")
        entities = m.get("entities", [])
        names = [n.get("name") for e in entities for n in e.get("name", [])]
        countries = [e.get("countryCode") for e in entities if e.get("countryCode")]
        simplified.append({
            "peppol_id": pid,
            "names": names,
            "countries": countries,
        })

    return {"total_matches": data.get("total-result-count", len(simplified)), "matches": simplified}


@tool
async def search_peppol_directory(company_name: str, country_code: Optional[str] = None) -> dict:
    """
    Search the public Peppol Directory by company name (must be > 2 characters)
    and optional 2-letter ISO country code (e.g., 'AE', 'DE', 'BE').
    """
    return await _query_peppol_api(company_name, country_code)


SYSTEM_PROMPT = """You are a Peppol Directory lookup specialist.
Given a company name (and optional country or extra details):
1. Call `search_peppol_directory` with the company name.
2. If 0 matches return, retry with a cleaner core name (e.g., remove legal suffixes like LLC, SP, Ltd, GmbH, Ms., or city names).
3. Compare returned entities against the requested company and country, then return the best match in the structured format.
If nothing matches reliably, set confidence to 'not_found' and peppol_id to null."""

_peppol_agent = None


def _get_peppol_agent():
    global _peppol_agent
    if _peppol_agent is None:
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("openrouter_api_key") or os.getenv("OPENROUTER_API_KEY")
        base_url = os.getenv("LLM_BASE_URL") or None
        model_name = os.getenv("LLM_MODEL") or "gpt-4o-mini"
        temperature = float(os.getenv("LLM_TEMPERATURE", "0"))
        max_tokens = int(os.getenv("LLM_MAX_TOKENS", "512"))

        llm = ChatOpenAI(
            model=model_name,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=api_key,
            base_url=base_url,
        )
        _peppol_agent = create_react_agent(
            model=llm,
            tools=[search_peppol_directory],
            prompt=SYSTEM_PROMPT,
            response_format=PeppolMatchResult,
        )
    return _peppol_agent


_HONORIFICS_RE = re.compile(r"^\s*(ms\.?|mr\.?|mrs\.?|dr\.?)\s+", re.IGNORECASE)
_SUFFIXES_RE = re.compile(
    r"\b(llc|sp|ltd|limited|gmbh|pjsc|se|ag|inc|corp|co|fze|fzc|est|sa|bv|nv|plc)\b\.?",
    re.IGNORECASE,
)


def _clean_company_name(name: str) -> str:
    cleaned = _HONORIFICS_RE.sub("", name.strip())
    cleaned = _SUFFIXES_RE.sub("", cleaned)
    cleaned = re.sub(r"[,.;:]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


async def resolve_company_peppol_direct(
    company_name: str, country: Optional[str] = None, extra_context: str = ""
) -> PeppolMatchResult:
    """Deterministic, LLM-free lookup against the Peppol Directory API."""
    data = await _query_peppol_api(company_name, country)
    matches = data.get("matches", [])
    used_query = company_name.strip()

    if not matches:
        cleaned = _clean_company_name(company_name)
        if cleaned and cleaned.lower() != used_query.lower() and len(cleaned) > 2:
            data = await _query_peppol_api(cleaned, country)
            matches = data.get("matches", [])
            used_query = cleaned

    if not matches:
        return PeppolMatchResult(
            input_company_name=company_name,
            matched_company_name=None,
            peppol_id=None,
            country_code=country.upper() if country else None,
            confidence="not_found",
            notes=f"No Peppol Directory matches found for '{used_query}' (direct lookup).",
        )

    target_norm = _clean_company_name(company_name).lower() or company_name.strip().lower()
    req_country = country.strip().upper() if country else None

    best_score = -1.0
    best_match = matches[0]
    best_name = (best_match.get("names") or [None])[0]

    for m in matches:
        for cand_name in m.get("names") or [""]:
            cand_norm = _clean_company_name(cand_name).lower() or cand_name.strip().lower()
            score = SequenceMatcher(None, target_norm, cand_norm).ratio()
            if req_country and req_country in (m.get("countries") or []):
                score += 0.1
            if score > best_score:
                best_score = score
                best_match = m
                best_name = cand_name

    if best_score >= 0.85:
        confidence = "high"
    elif best_score >= 0.6:
        confidence = "medium"
    else:
        confidence = "low"

    matched_countries = best_match.get("countries") or []
    resolved_country = req_country if (req_country and req_country in matched_countries) else (matched_countries[0] if matched_countries else req_country)

    return PeppolMatchResult(
        input_company_name=company_name,
        matched_company_name=best_name,
        peppol_id=best_match.get("peppol_id"),
        country_code=resolved_country,
        confidence=confidence,
        notes=f"Direct Peppol Directory match using '{used_query}' ({len(matches)} candidate(s)).",
    )


async def resolve_company_peppol(
    company_name: str,
    country: Optional[str] = None,
    extra_context: str = "",
    use_llm: bool = False,
) -> PeppolMatchResult:
    if not use_llm:
        return await resolve_company_peppol_direct(company_name, country, extra_context)

    user_msg = f"Company Name: {company_name}"
    if country:
        user_msg += f"\nCountry: {country}"
    if extra_context:
        user_msg += f"\nAdditional Details: {extra_context}"

    result = await _get_peppol_agent().ainvoke({"messages": [("user", user_msg)]})
    return result["structured_response"]