import asyncio
import base64
import hashlib
import os
import re
import ssl
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from typing import Optional
from urllib.parse import unquote

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field

try:
    import truststore
except ImportError:  # pragma: no cover
    truststore = None

load_dotenv()

from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent

PEPPOL_SEARCH_URL = "https://directory.peppol.eu/search/1.0/json"
SML_DOH_URL = "https://dns.google/resolve"
SML_PROD_ZONE = "participant.sml.prod.tech.peppol.org"
DEFAULT_SCHEME = "iso6523-actorid-upis"

_PEPPOL_ID_RE = re.compile(r"^(?:([a-z0-9-]+)::)?(\d{4}:.+)$", re.IGNORECASE)
_BARE_ID_RE = re.compile(r"^\d{6,}$")
_NAPTR_URL_RE = re.compile(r"!.*!(https?://[^!]+)!")
_HONORIFICS_RE = re.compile(r"^\s*(ms\.?|mr\.?|mrs\.?|dr\.?)\s+", re.IGNORECASE)
_SUFFIXES_RE = re.compile(
    r"\b(llc|sp|ltd|limited|gmbh|pjsc|se|ag|inc|corp|co|fze|fzc|est|sa|bv|nv|plc)\b\.?",
    re.IGNORECASE,
)


class PeppolAgentOutput(BaseModel):
    input_company_name: str
    matched_company_name: Optional[str] = Field(None, description="Official name found in Peppol Directory or SMP")
    peppol_id: Optional[str] = Field(None, description="Peppol participant ID, e.g. 0235:1049984741")
    country_code: Optional[str] = Field(None, description="2-letter ISO country code")
    confidence: str = Field(..., description="high, medium, low, or not_found")
    notes: str = Field(..., description="Brief explanation of match or why multiple/no results occurred")
    lookup_type: str = Field("company_to_peppol", description="company_to_peppol or peppol_to_company")
    smp_active: Optional[bool] = Field(None, description="Whether participant is active in Peppol SML/SMP")
    smp_url: Optional[str] = Field(None, description="Resolved SMP base URL from SML DNS")
    registration_date: Optional[str] = Field(None, description="Registration date in Peppol Directory/SMP")
    supports_pint_ae: Optional[bool] = Field(None, description="Whether UAE PINT AE document types are supported")


class PeppolMatchResult(PeppolAgentOutput):
    doc_types: list[str] = Field(default_factory=list, description="Supported Peppol document type identifiers")


def _ssl_verify():
    if truststore is not None:
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return True


def parse_peppol_id(raw: str) -> Optional[tuple[str, str]]:
    """Parse a full or short Peppol ID into (scheme, value), or return None."""
    match = _PEPPOL_ID_RE.match(raw.strip())
    if not match:
        return None
    scheme = (match.group(1) or DEFAULT_SCHEME).lower()
    value = match.group(2).strip()
    return scheme, value


def detect_lookup_mode(query: str, requested_mode: str = "auto") -> str:
    """Determine whether to run forward (company->id) or reverse (id->company) lookup."""
    if requested_mode in ("company_to_peppol", "peppol_to_company"):
        return requested_mode
    cleaned = query.strip()
    if parse_peppol_id(cleaned) is not None or _BARE_ID_RE.match(cleaned):
        return "peppol_to_company"
    return "company_to_peppol"


def _extract_doc_type_info(raw_doc_types: list) -> tuple[list[str], bool]:
    values = []
    for item in raw_doc_types:
        val = item.get("value") if isinstance(item, dict) else str(item)
        if val:
            values.append(val)
    supports_pint_ae = any("pint:" in v.lower() and "@ae-" in v.lower() for v in values)
    return values, supports_pint_ae


def _parse_directory_matches(data: dict) -> dict:
    simplified = []
    for m in data.get("matches", [])[:10]:
        pid_obj = m.get("participantID", {})
        pid = pid_obj.get("value")
        scheme = pid_obj.get("scheme") or DEFAULT_SCHEME
        entities = m.get("entities", [])
        names = [n.get("name") for e in entities for n in e.get("name", []) if n.get("name")]
        countries = [e.get("countryCode") for e in entities if e.get("countryCode")]
        reg_dates = [e.get("regDate") for e in entities if e.get("regDate")]
        doc_types, supports_pint_ae = _extract_doc_type_info(m.get("docTypes", []))
        simplified.append({
            "peppol_id": pid,
            "scheme": scheme,
            "names": names,
            "countries": countries,
            "registration_date": reg_dates[0] if reg_dates else None,
            "supports_pint_ae": supports_pint_ae,
            "doc_types": doc_types,
        })
    return {
        "total_matches": data.get("total-result-count", len(simplified)),
        "matches": simplified,
    }


async def _fetch_peppol_directory(params: dict) -> dict:
    async with httpx.AsyncClient(timeout=15.0, verify=_ssl_verify()) as client:
        resp = await client.get(PEPPOL_SEARCH_URL, params=params)
        if resp.status_code == 429:
            await asyncio.sleep(0.6)
            resp = await client.get(PEPPOL_SEARCH_URL, params=params)
        if resp.status_code == 400:
            return {"total_matches": 0, "matches": [], "error": resp.text}
        resp.raise_for_status()
        if not resp.content.strip():
            return {"total_matches": 0, "matches": []}
        return _parse_directory_matches(resp.json())


async def _query_peppol_api(company_name: str, country_code: Optional[str] = None) -> dict:
    cleaned = company_name.strip()
    if len(cleaned) <= 2:
        return {"error": "Company name must be longer than 2 characters.", "matches": []}
    params = {"name": cleaned}
    if country_code:
        params["country"] = country_code.strip().upper()
    return await _fetch_peppol_directory(params)


def _sml_fqdn(scheme: str, value: str) -> str:
    digest = hashlib.sha256(value.lower().encode("utf-8")).digest()
    b32 = base64.b32encode(digest).decode("utf-8").rstrip("=").lower()
    return f"{b32}.{scheme}.{SML_PROD_ZONE}"


async def _lookup_sml_smp(scheme: str, value: str, fetch_smp_details: bool = True) -> dict:
    """Resolve SML NAPTR record via DNS-over-HTTPS and optionally inspect SMP XML."""
    fqdn = _sml_fqdn(scheme, value)
    info: dict = {
        "smp_active": False,
        "smp_url": None,
        "names": [],
        "country_code": None,
        "registration_date": None,
        "doc_types": [],
        "supports_pint_ae": False,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0, verify=_ssl_verify()) as client:
            dns_resp = await client.get(SML_DOH_URL, params={"name": fqdn, "type": "NAPTR"})
            if dns_resp.status_code != 200:
                return info
            answers = dns_resp.json().get("Answer", [])
            smp_url = None
            for ans in answers:
                m = _NAPTR_URL_RE.search(ans.get("data", ""))
                if m:
                    smp_url = m.group(1).rstrip("/")
                    break
            if not smp_url:
                return info

            info["smp_active"] = True
            info["smp_url"] = smp_url
            if not fetch_smp_details:
                return info

            full_id = f"{scheme}::{value}"
            bc_resp, sg_resp = await asyncio.gather(
                client.get(f"{smp_url}/businesscard/{full_id}"),
                client.get(f"{smp_url}/{full_id}"),
                return_exceptions=True,
            )

            if isinstance(bc_resp, httpx.Response) and bc_resp.status_code == 200:
                try:
                    root = ET.fromstring(bc_resp.text)
                    for elem in root.iter():
                        tag = elem.tag.split("}")[-1]
                        if tag == "Name" and elem.text and elem.text.strip():
                            info["names"].append(elem.text.strip())
                        elif tag == "CountryCode" and elem.text and elem.text.strip():
                            info["country_code"] = elem.text.strip().upper()
                        elif tag == "BusinessEntity" and elem.attrib.get("registrationDate"):
                            info["registration_date"] = elem.attrib["registrationDate"]
                except ET.ParseError:
                    pass

            if isinstance(sg_resp, httpx.Response) and sg_resp.status_code == 200:
                try:
                    root = ET.fromstring(sg_resp.text)
                    raw_docs = []
                    for elem in root.iter():
                        tag = elem.tag.split("}")[-1]
                        if tag == "ServiceMetadataReference" and elem.attrib.get("href"):
                            href = unquote(elem.attrib["href"])
                            if "/services/" in href:
                                raw_docs.append(href.split("/services/", 1)[1])
                    doc_types, supports_pint_ae = _extract_doc_type_info(raw_docs)
                    info["doc_types"] = doc_types
                    info["supports_pint_ae"] = supports_pint_ae
                except ET.ParseError:
                    pass
    except Exception:
        pass
    return info


@tool
async def search_peppol_directory(company_name: str, country_code: Optional[str] = None) -> dict:
    """
    Search the public Peppol Directory by company name (must be > 2 characters)
    and optional 2-letter ISO country code (e.g., 'AE', 'DE', 'BE').
    """
    data = await _query_peppol_api(company_name, country_code)
    for m in data.get("matches", []):
        docs = m.pop("doc_types", [])
        m["doc_types_count"] = len(docs)
    return data


@tool
async def lookup_peppol_participant(peppol_id: str, country_code: Optional[str] = None) -> dict:
    """
    Reverse-lookup a Peppol ID (e.g. '0235:1049984741', 'iso6523-actorid-upis::0235:1049984741',
    or bare registration number '1049984741') via Peppol Directory and live SML/SMP.
    """
    res = await resolve_peppol_to_company_direct(peppol_id, country_code)
    data = res.model_dump()
    docs = data.pop("doc_types", [])
    data["doc_types_count"] = len(docs)
    return data


SYSTEM_PROMPT = """You are a Peppol Directory & SML/SMP lookup specialist supporting both forward and reverse lookups.
- When given a **company name**, call `search_peppol_directory`. If 0 matches return, retry with a cleaner core name (remove LLC, SP, Ltd, GmbH, Ms., city names). Compare returned entities and return the best match.
- When given a **Peppol ID or registration number** (e.g., `0235:1049984741`, `iso6523-actorid-upis::...`, or digits), call `lookup_peppol_participant` and return the resolved company name, Peppol ID, country, SML/SMP status, and PINT AE support.
If nothing matches reliably, set confidence to 'not_found' and peppol_id/matched_company_name accordingly."""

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
            tools=[search_peppol_directory, lookup_peppol_participant],
            prompt=SYSTEM_PROMPT,
            response_format=PeppolAgentOutput,
        )
    return _peppol_agent


def _clean_company_name(name: str) -> str:
    cleaned = _HONORIFICS_RE.sub("", name.strip())
    cleaned = _SUFFIXES_RE.sub("", cleaned)
    cleaned = re.sub(r"[,.;:]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


async def resolve_peppol_to_company_direct(
    raw_id: str, country: Optional[str] = None
) -> PeppolMatchResult:
    """Reverse lookup: Peppol ID or bare identifier -> Company Name + SML/SMP verification."""
    cleaned = raw_id.strip()
    parsed = parse_peppol_id(cleaned)
    req_country = country.strip().upper() if country else None

    if parsed:
        scheme, value = parsed
        full_id = f"{scheme}::{value}"
        dir_data = await _fetch_peppol_directory({"participant": full_id})
        matches = dir_data.get("matches", [])
        source_note = f"Exact participant lookup for '{full_id}'"

        if not matches:
            q_data = await _fetch_peppol_directory({"q": value})
            matches = q_data.get("matches", [])
            source_note = f"Generic Directory query for '{value}'"

        sml_info = await _lookup_sml_smp(scheme, value, fetch_smp_details=(len(matches) == 0))

        if matches:
            best = matches[0]
            matched_countries = best.get("countries") or []
            resolved_country = (
                req_country
                if (req_country and req_country in matched_countries)
                else (matched_countries[0] if matched_countries else req_country)
            )
            return PeppolMatchResult(
                input_company_name=raw_id,
                matched_company_name=(best.get("names") or [None])[0],
                peppol_id=best.get("peppol_id") or value,
                country_code=resolved_country,
                confidence="high" if best.get("peppol_id") == value else "medium",
                notes=f"{source_note} found {len(matches)} match(es) in Peppol Directory.",
                lookup_type="peppol_to_company",
                smp_active=sml_info["smp_active"],
                smp_url=sml_info["smp_url"],
                registration_date=best.get("registration_date"),
                supports_pint_ae=best.get("supports_pint_ae"),
                doc_types=best.get("doc_types", []),
            )

        if sml_info["smp_active"]:
            has_name = bool(sml_info["names"])
            note = (
                f"Resolved from live SMP BusinessCard ({sml_info['smp_url']}); participant not indexed in public Directory."
                if has_name
                else f"Active on Peppol SML/SMP ({sml_info['smp_url']}), but participant opted out of publishing a public BusinessCard name."
            )
            return PeppolMatchResult(
                input_company_name=raw_id,
                matched_company_name=sml_info["names"][0] if has_name else None,
                peppol_id=value,
                country_code=sml_info["country_code"] or req_country,
                confidence="high" if has_name else "medium",
                notes=note,
                lookup_type="peppol_to_company",
                smp_active=True,
                smp_url=sml_info["smp_url"],
                registration_date=sml_info["registration_date"],
                supports_pint_ae=sml_info["supports_pint_ae"],
                doc_types=sml_info["doc_types"],
            )

        return PeppolMatchResult(
            input_company_name=raw_id,
            matched_company_name=None,
            peppol_id=value,
            country_code=req_country,
            confidence="not_found",
            notes=f"No match in Peppol Directory or live SML/SMP for '{full_id}'.",
            lookup_type="peppol_to_company",
            smp_active=False,
        )

    # Bare identifier (e.g., 1049984741 without 0235: prefix) -> Directory ?q= search
    q_params = {"q": cleaned}
    if req_country:
        q_params["country"] = req_country
    q_data = await _fetch_peppol_directory(q_params)
    matches = q_data.get("matches", [])

    if not matches and req_country:
        q_data = await _fetch_peppol_directory({"q": cleaned})
        matches = q_data.get("matches", [])

    if matches:
        best = matches[0]
        pid = best.get("peppol_id")
        scheme = best.get("scheme") or DEFAULT_SCHEME
        sml_info = await _lookup_sml_smp(scheme, pid, fetch_smp_details=False) if pid else {"smp_active": None, "smp_url": None}
        matched_countries = best.get("countries") or []
        return PeppolMatchResult(
            input_company_name=raw_id,
            matched_company_name=(best.get("names") or [None])[0],
            peppol_id=pid,
            country_code=matched_countries[0] if matched_countries else req_country,
            confidence="high" if len(matches) == 1 else "medium",
            notes=f"Generic Directory query (?q={cleaned}) returned {len(matches)} match(es).",
            lookup_type="peppol_to_company",
            smp_active=sml_info["smp_active"],
            smp_url=sml_info["smp_url"],
            registration_date=best.get("registration_date"),
            supports_pint_ae=best.get("supports_pint_ae"),
            doc_types=best.get("doc_types", []),
        )

    return PeppolMatchResult(
        input_company_name=raw_id,
        matched_company_name=None,
        peppol_id=None,
        country_code=req_country,
        confidence="not_found",
        notes=f"No Peppol Directory matches found for identifier '{cleaned}' (tried ?q= search).",
        lookup_type="peppol_to_company",
        smp_active=False,
    )


async def resolve_company_peppol_direct(
    company_name: str, country: Optional[str] = None, extra_context: str = ""
) -> PeppolMatchResult:
    """Deterministic, LLM-free forward lookup against the Peppol Directory API."""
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
            lookup_type="company_to_peppol",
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
    resolved_country = (
        req_country
        if (req_country and req_country in matched_countries)
        else (matched_countries[0] if matched_countries else req_country)
    )
    pid = best_match.get("peppol_id")
    scheme = best_match.get("scheme") or DEFAULT_SCHEME
    sml_info = await _lookup_sml_smp(scheme, pid, fetch_smp_details=False) if pid else {"smp_active": None, "smp_url": None}

    return PeppolMatchResult(
        input_company_name=company_name,
        matched_company_name=best_name,
        peppol_id=pid,
        country_code=resolved_country,
        confidence=confidence,
        notes=f"Direct Peppol Directory match using '{used_query}' ({len(matches)} candidate(s)).",
        lookup_type="company_to_peppol",
        smp_active=sml_info["smp_active"],
        smp_url=sml_info["smp_url"],
        registration_date=best_match.get("registration_date"),
        supports_pint_ae=best_match.get("supports_pint_ae"),
        doc_types=best_match.get("doc_types", []),
    )


async def resolve_company_peppol(
    company_name: str,
    country: Optional[str] = None,
    extra_context: str = "",
    use_llm: bool = False,
    lookup_mode: str = "auto",
) -> PeppolMatchResult:
    mode = detect_lookup_mode(company_name, lookup_mode)
    if not use_llm:
        if mode == "peppol_to_company":
            return await resolve_peppol_to_company_direct(company_name, country)
        return await resolve_company_peppol_direct(company_name, country, extra_context)

    user_msg = f"Input Query: {company_name}\nLookup Mode: {mode}"
    if country:
        user_msg += f"\nCountry: {country}"
    if extra_context:
        user_msg += f"\nAdditional Details: {extra_context}"

    result = await _get_peppol_agent().ainvoke({"messages": [("user", user_msg)]})
    structured: PeppolAgentOutput = result["structured_response"]
    payload = structured.model_dump()
    payload["lookup_type"] = mode
    return PeppolMatchResult(**payload)
