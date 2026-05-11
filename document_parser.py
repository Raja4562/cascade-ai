"""
Cascade — Document Parser
Extracts clean text from PDF, DOCX, or plain text.
Also runs a first-pass structural analysis to identify:
  - Document type (BRD, PRD, SOW, SRS, etc.)
  - Key entities (systems, data sources, cost drivers)
  - KPIs mentioned
  - Integration points
"""
from __future__ import annotations
import io
import re
import logging
from pathlib import Path

logger = logging.getLogger("cascade.parser")


# ── Text extraction ──────────────────────────────────────────────────────────

def extract_text_from_pdf(content: bytes) -> str:
    try:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            pages = []
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    pages.append(text.strip())
            return "\n\n".join(pages)
    except Exception as e:
        logger.error("PDF extraction failed: %s", e)
        return ""


def extract_text_from_docx(content: bytes) -> str:
    try:
        from docx import Document
        doc = Document(io.BytesIO(content))
        parts = []
        for para in doc.paragraphs:
            if para.text.strip():
                parts.append(para.text.strip())
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        return "\n".join(parts)
    except Exception as e:
        logger.error("DOCX extraction failed: %s", e)
        return ""


def extract_text(filename: str, content: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        return extract_text_from_pdf(content)
    elif ext in (".docx", ".doc"):
        return extract_text_from_docx(content)
    else:
        # Treat as plain text
        try:
            return content.decode("utf-8", errors="ignore")
        except Exception:
            return ""


# ── Structural analysis ──────────────────────────────────────────────────────

_DOC_TYPE_HINTS = {
    "BRD":  ["business requirements", "brd", "business requirement document"],
    "PRD":  ["product requirements", "prd", "product requirement"],
    "SOW":  ["statement of work", "sow", "scope of work"],
    "SRS":  ["software requirements", "srs", "system requirements specification"],
    "SOW":  ["statement of work"],
    "RFC":  ["request for change", "change request"],
    "GENERIC": [],
}

_SUPPLY_CHAIN_ENTITIES = [
    "shipment", "shipping", "carrier", "warehouse", "inventory", "sku",
    "unit cost", "cost per unit", "freight", "logistics", "supplier",
    "purchase order", "fulfillment", "last mile", "route", "lane",
    "delivery", "tracking", "manifest", "bill of lading", "3pl",
    "ups", "fedex", "dhl", "usps", "amazon", "storage", "handling",
    "distribution center", "dc", "cross dock", "inbound", "outbound",
]

_KPI_HINTS = [
    "cost per", "rate", "percentage", "%, throughput", "on-time",
    "fill rate", "accuracy", "velocity", "utilisation", "utilization",
    "revenue", "margin", "lead time", "cycle time", "otd", "otif",
    "units", "volume", "capacity", "forecast", "actual vs",
]


def analyse_document(text: str) -> dict:
    """
    Quick structural pass over the extracted text.
    Returns metadata that enriches the LLM prompt.
    """
    lower = text.lower()

    # Doc type
    doc_type = "GENERIC"
    for dtype, hints in _DOC_TYPE_HINTS.items():
        if any(h in lower for h in hints):
            doc_type = dtype
            break

    # Supply chain entities found
    entities_found = [e for e in _SUPPLY_CHAIN_ENTITIES if e in lower]

    # KPI signals
    kpis_found = [k for k in _KPI_HINTS if k in lower]

    # Rough section detection
    sections = []
    for line in text.splitlines():
        stripped = line.strip()
        if len(stripped) < 80 and stripped.isupper() and len(stripped) > 3:
            sections.append(stripped)
        elif re.match(r"^\d+[\.\)]\s+[A-Z]", stripped):
            sections.append(stripped[:60])

    # Word / sentence count
    word_count = len(text.split())

    return {
        "doc_type":       doc_type,
        "word_count":     word_count,
        "entities":       entities_found[:15],
        "kpi_signals":    kpis_found[:10],
        "sections":       sections[:20],
        "domain":         "Supply Chain / Logistics" if entities_found else "General Business",
        "text_preview":   text[:500],
    }
