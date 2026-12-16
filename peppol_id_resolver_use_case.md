# Peppol Participant ID Resolver — Project Use Case

## Overview
The **Peppol Participant ID Resolver** automates the discovery and verification of official **Peppol IDs** for businesses preparing for **UAE E-Invoicing** and ERP integration. Instead of manually searching the public Peppol Directory one vendor at a time, finance and IT teams can resolve individual company names or enrich entire customer/vendor master lists in seconds.

---

## Core Business Problem
* **Manual Lookup Bottlenecks:** Searching hundreds of supplier or customer records manually on the Peppol Directory is slow and error-prone.
* **Messy Company Names:** ERP records often contain legal suffixes, honorifics, or branch variations (e.g., *"Ms. AL HAYAT PHARMACEUTICALS LLC SP"* vs. *"Al Hayat Pharmaceuticals"*) that cause strict keyword searches to fail.
* **E-Invoicing Readiness:** Accurate Peppol Participant IDs are required to route structured electronic invoices (such as PINT AE) to trading partners.

---

## How the Solution Works
1. **Flexible Input (Single or Batch):**
   * **Single Lookup:** Enter a company name (and optional country code/context) via the FastAPI endpoint or Streamlit web UI.
   * **Batch Upload:** Upload vendor/customer lists in **Excel (`.xlsx`, `.xls`)**, **CSV (`.csv`)**, **JSON (`.json`)**, or **Text (`.txt`)** formats.
2. **AI-Assisted Resolution (LangGraph Agent):**
   * Queries the official **Peppol Directory REST API** (`directory.peppol.eu`).
   * Automatically cleans company names, retries broader variations when exact matches fail, and disambiguates multiple results using country and entity context.
3. **ERP-Ready Export:**
   * Returns structured results containing the matched legal name, **Peppol ID**, country code, confidence score, and audit notes.
   * Exports batch results directly into a downloadable **`.xlsx`**, **`.csv`**, **`.json`**, or **`.txt`** file for ERP import.

---

## Target Users & Scenarios
* **Finance & AP/AR Teams:** Bulk-enriching vendor and customer master data ahead of UAE e-invoicing go-live deadlines.
* **ERP & IT Consultants:** Automating Peppol ID validation inside onboarding workflows via REST API.
* **Compliance & Onboarding Officers:** Quickly verifying counterparty e-invoicing readiness during KYC/supplier registration.