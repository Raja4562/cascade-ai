"""
Cascade — FastAPI Server
Enterprise Document-to-Automation AI Platform
"""
from __future__ import annotations
import json
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import Request

logging.basicConfig(level=logging.INFO, format="%(name)s | %(levelname)s | %(message)s")
logger = logging.getLogger("cascade.server")

# ── App init ─────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Cascade AI",
    version="1.0",
    description="Enterprise Document-to-Automation AI Platform",
)

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

UPLOAD_DIR = Path(__file__).parent / "uploads"
EXPORT_DIR = Path(__file__).parent / "exports"
UPLOAD_DIR.mkdir(exist_ok=True)
EXPORT_DIR.mkdir(exist_ok=True)

# In-memory session store (keyed by session_id)
SESSIONS: dict[str, dict] = {}


# ── Status ────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/status")
async def status():
    import llm
    import config
    return {
        "ready":               True,
        "llm_backend":         llm.BACKEND,
        "jira_configured":     config.jira_configured(),
        "snowflake_configured":config.snowflake_configured(),
        "powerbi_configured":  config.powerbi_configured(),
        "version":             "1.0",
    }


# ── Document upload & parse ───────────────────────────────────────────────────

@app.post("/api/upload")
async def upload_document(file: UploadFile = File(...)):
    """Upload a document (PDF/DOCX/TXT). Returns session_id + metadata."""
    content  = await file.read()
    filename = file.filename or "document.txt"

    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(400, "File too large — max 20 MB")

    from document_parser import extract_text, analyse_document

    text = extract_text(filename, content)
    if not text.strip():
        raise HTTPException(400, "Could not extract text from document")

    meta       = analyse_document(text)
    session_id = str(uuid.uuid4())[:8]

    # Persist session
    SESSIONS[session_id] = {
        "id":         session_id,
        "filename":   filename,
        "text":       text,
        "meta":       meta,
        "created_at": datetime.utcnow().isoformat(),
        "stories":    None,
        "snowflake":  None,
        "powerbi":    None,
    }

    # Save file
    save_path = UPLOAD_DIR / f"{session_id}_{filename}"
    save_path.write_bytes(content)

    logger.info("Uploaded: %s | session=%s | words=%d", filename, session_id, meta["word_count"])

    return {
        "session_id": session_id,
        "filename":   filename,
        "meta":       meta,
        "text_len":   len(text),
    }


@app.post("/api/parse-text")
async def parse_text(body: dict):
    """Accept raw pasted text instead of a file upload."""
    text = body.get("text", "").strip()
    if len(text) < 50:
        raise HTTPException(400, "Text too short — paste your BRD content")

    from document_parser import analyse_document

    meta       = analyse_document(text)
    session_id = str(uuid.uuid4())[:8]

    SESSIONS[session_id] = {
        "id":         session_id,
        "filename":   "pasted_text.txt",
        "text":       text,
        "meta":       meta,
        "created_at": datetime.utcnow().isoformat(),
        "stories":    None,
        "snowflake":  None,
        "powerbi":    None,
    }

    return {"session_id": session_id, "meta": meta, "text_len": len(text)}


# ── Story generation (SSE streaming) ─────────────────────────────────────────

@app.get("/api/generate/stories")
async def generate_stories(session_id: str):
    """Stream Jira story generation as SSE."""
    session = _get_session(session_id)

    async def event_stream():
        from story_agent import generate_stories_stream
        full_json = None
        async for chunk in generate_stories_stream(session["text"], session["meta"]):
            yield chunk
            # Capture final done event to cache result
            if chunk.startswith("data:"):
                try:
                    d = json.loads(chunk[5:])
                    if d.get("type") == "done" and d.get("stories"):
                        full_json = d["stories"]
                except Exception:
                    pass
        if full_json:
            SESSIONS[session_id]["stories"] = full_json

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ── Snowflake DDL generation (SSE streaming) ──────────────────────────────────

@app.get("/api/generate/snowflake")
async def generate_snowflake(session_id: str):
    """Stream Snowflake DDL generation as SSE."""
    session = _get_session(session_id)

    async def event_stream():
        from snowflake_agent import generate_snowflake_stream
        full_json = None
        async for chunk in generate_snowflake_stream(
            session["text"], session["meta"], session.get("stories")
        ):
            yield chunk
            if chunk.startswith("data:"):
                try:
                    d = json.loads(chunk[5:])
                    if d.get("type") == "done" and d.get("snowflake"):
                        full_json = d["snowflake"]
                except Exception:
                    pass
        if full_json:
            SESSIONS[session_id]["snowflake"] = full_json

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ── Power BI spec generation (SSE streaming) ──────────────────────────────────

@app.get("/api/generate/powerbi")
async def generate_powerbi(session_id: str):
    """Stream Power BI spec generation as SSE."""
    session = _get_session(session_id)

    async def event_stream():
        from powerbi_agent import generate_powerbi_stream
        full_json = None
        async for chunk in generate_powerbi_stream(
            session["text"], session["meta"],
            session.get("stories"), session.get("snowflake")
        ):
            yield chunk
            if chunk.startswith("data:"):
                try:
                    d = json.loads(chunk[5:])
                    if d.get("type") == "done" and d.get("powerbi"):
                        full_json = d["powerbi"]
                except Exception:
                    pass
        if full_json:
            SESSIONS[session_id]["powerbi"] = full_json

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ── Push to integrations ──────────────────────────────────────────────────────

@app.post("/api/push/jira")
async def push_jira(body: dict):
    session_id = body.get("session_id")
    session    = _get_session(session_id)
    stories    = session.get("stories")
    if not stories:
        raise HTTPException(400, "No stories generated yet for this session")

    from jira_client import push_all_stories, test_connection
    conn = await test_connection()
    if not conn["ok"]:
        raise HTTPException(503, f"Jira connection failed: {conn['error']}")

    result = await push_all_stories(stories)
    return result


@app.post("/api/push/snowflake")
async def push_snowflake(body: dict):
    session_id = body.get("session_id")
    session    = _get_session(session_id)
    sf         = session.get("snowflake")
    if not sf:
        raise HTTPException(400, "No Snowflake objects generated yet")

    from snowflake_client import push_snowflake_objects
    result = await push_snowflake_objects(sf)
    return result


@app.get("/api/test/jira")
async def test_jira():
    from jira_client import test_connection
    return await test_connection()


@app.get("/api/test/snowflake")
async def test_snowflake():
    from snowflake_client import test_connection
    return await test_connection()


# ── Exports ───────────────────────────────────────────────────────────────────

@app.get("/api/export/jira-csv")
async def export_jira_csv(session_id: str):
    session = _get_session(session_id)
    stories = session.get("stories")
    if not stories:
        raise HTTPException(400, "No stories to export")

    from export_agent import export_jira_csv as _csv
    csv_data = _csv(stories)
    path = EXPORT_DIR / f"{session_id}_jira.csv"
    path.write_text(csv_data, encoding="utf-8")
    return FileResponse(path, media_type="text/csv", filename=f"cascade_stories_{session_id}.csv")


@app.get("/api/export/snowflake-sql")
async def export_snowflake_sql(session_id: str):
    session = _get_session(session_id)
    sf      = session.get("snowflake")
    if not sf:
        raise HTTPException(400, "No Snowflake objects to export")

    from export_agent import export_snowflake_sql as _sql
    sql_data = _sql(sf)
    path = EXPORT_DIR / f"{session_id}_snowflake.sql"
    path.write_text(sql_data, encoding="utf-8")
    return FileResponse(path, media_type="text/plain", filename=f"cascade_migration_{session_id}.sql")


@app.get("/api/export/traceability")
async def export_traceability(session_id: str):
    session = _get_session(session_id)
    stories = session.get("stories")
    if not stories:
        raise HTTPException(400, "No stories to export")

    from export_agent import export_traceability_matrix
    csv_data = export_traceability_matrix(
        stories, session.get("snowflake"), session.get("powerbi")
    )
    path = EXPORT_DIR / f"{session_id}_traceability.csv"
    path.write_text(csv_data, encoding="utf-8")
    return FileResponse(path, media_type="text/csv", filename=f"cascade_traceability_{session_id}.csv")


@app.get("/api/export/powerbi-json")
async def export_powerbi_json(session_id: str):
    session = _get_session(session_id)
    pbi     = session.get("powerbi")
    if not pbi:
        raise HTTPException(400, "No Power BI spec to export")

    path = EXPORT_DIR / f"{session_id}_powerbi.json"
    path.write_text(json.dumps(pbi, indent=2), encoding="utf-8")
    return FileResponse(path, media_type="application/json", filename=f"cascade_powerbi_{session_id}.json")


@app.get("/api/session/{session_id}")
async def get_session(session_id: str):
    session = _get_session(session_id)
    # Return without full text to keep payload small
    return {k: v for k, v in session.items() if k != "text"}


# ── Sample BRD ────────────────────────────────────────────────────────────────

@app.get("/api/sample-brd")
async def sample_brd():
    """Return a realistic supply chain BRD for demo purposes."""
    return {"text": _SAMPLE_BRD}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_session(session_id: str) -> dict:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(404, f"Session '{session_id}' not found — please upload a document first")
    return session


# ── Sample BRD text ───────────────────────────────────────────────────────────

_SAMPLE_BRD = """
BUSINESS REQUIREMENTS DOCUMENT
Project: Supply Chain Cost Intelligence Platform
Client: UPS Enterprise Logistics Division
Version: 2.1 | Date: 2025-01-15
Prepared by: Strategy & Innovation Team

1. EXECUTIVE SUMMARY
UPS processes 24 million packages daily across 220 countries. Current cost tracking
is siloed across 14 legacy systems with no unified view of cost-per-unit by carrier,
region, product line, or warehouse. Manual reporting takes 3 weeks and is error-prone.
This project will deliver a real-time cost intelligence platform powered by Snowflake,
with automated KPI dashboards in Power BI and full Jira story management.

2. BUSINESS PROBLEM
Current state:
- Cost per unit data lives in 14 disconnected systems (SAP, Oracle TMS, WMS, Carrier APIs)
- Finance team spends 120 hours/month manually reconciling shipping costs
- No visibility into cost breakdown: shipping ($2.10/unit avg), storage ($0.85/unit avg),
  handling ($0.45/unit avg), total = $3.40/unit average
- On-time delivery rate unknown at unit level — only tracked at shipment level
- No carrier performance benchmarking

Target state:
- Unified cost per unit view: shipping + storage + handling + returns
- Real-time Power BI dashboard updated every 4 hours
- Automated anomaly alerts when cost per unit exceeds threshold
- Carrier benchmarking: UPS Ground vs UPS Air vs 3PL partners
- Regional cost breakdown: Northeast, Southeast, Midwest, West, International

3. DATA SOURCES & INTEGRATIONS
3.1 Carrier Data
- UPS API: shipment tracking, weight, dimensions, service level, actual cost
- FedEx API: competitive benchmarking data
- Internal TMS (Oracle): planned vs actual freight cost per shipment

3.2 Warehouse / Storage Data
- WMS (Manhattan Associates): inventory days, storage cost per SKU per day
- Distribution Center data: 12 DCs across North America
- Storage cost: $0.85/cubic foot/month, variable by DC location

3.3 Order / Product Data
- SAP ERP: purchase orders, product master, SKU hierarchy, unit of measure
- Returns management system: reverse logistics cost per unit

4. KEY PERFORMANCE INDICATORS
4.1 Primary KPIs
- Cost Per Unit (CPU): target $3.00, current $3.40, threshold alert at $3.75
- On-Time Delivery (OTD): target 98.5%, current 96.2%
- Freight Cost as % of Revenue: target <8%, current 9.1%
- Fill Rate: target 99%, current 97.3%
- Carrier Utilisation: target 85%, current 78%

4.2 Secondary KPIs
- Average transit days by lane
- Damage rate per carrier per lane
- Returns processing cost per unit

5. SNOWFLAKE DATA WAREHOUSE REQUIREMENTS
5.1 Data Model
The solution requires a star schema in Snowflake:
- FACT_SHIPMENT_COSTS: one row per shipment leg with all cost components
- DIM_CARRIER: carrier master (UPS, FedEx, DHL, 3PL partners)
- DIM_WAREHOUSE: 12 distribution centers with cost rates
- DIM_PRODUCT: SKU hierarchy, weight class, hazmat flag
- DIM_DATE: standard date dimension with fiscal calendar
- DIM_REGION: geographic hierarchy (country > state > metro > zip)

5.2 Stored Procedures Required
- SP_INGEST_CARRIER_API: daily pull from carrier APIs, deduplicate, load
- SP_CALC_COST_PER_UNIT: aggregate shipping + storage + handling by SKU/date/region
- SP_CARRIER_BENCHMARK: compute carrier performance scores vs SLA
- SP_ANOMALY_DETECTION: flag cost outliers using statistical thresholds
- SP_REFRESH_POWERBI: trigger Power BI dataset refresh after data load

6. POWER BI DASHBOARD REQUIREMENTS
6.1 Executive Dashboard (Page 1)
- Cost Per Unit KPI card with trend arrow and threshold indicator
- On-Time Delivery gauge
- Total freight spend vs budget waterfall chart
- Regional cost heatmap (US geographic map visual)
- Top 10 highest-cost lanes table

6.2 Carrier Performance (Page 2)
- Carrier comparison matrix: CPU, OTD, damage rate, utilisation
- SLA adherence trend by carrier (12-month rolling)
- Cost per carrier per lane scatter plot

6.3 Cost Breakdown (Page 3)
- Stacked bar: shipping vs storage vs handling vs returns per month
- SKU-level cost analysis with drill-through
- DC cost comparison bar chart

7. JIRA PROJECT STRUCTURE
Project Key: SUP
Epics required:
- EP-1: Data Ingestion Pipeline (carrier APIs + WMS + SAP)
- EP-2: Snowflake Data Model & Stored Procedures
- EP-3: Power BI Dashboard Development
- EP-4: Automated Alerting & Anomaly Detection
- EP-5: Testing, UAT & Go-Live

8. BUDGET & TIMELINE
Total budget: $2.4M
Timeline: 6 months (3 sprints x 2 months)
Sprint 1: Data ingestion + Snowflake model
Sprint 2: Stored procedures + Power BI MVP
Sprint 3: Alerting + UAT + production go-live

9. ASSUMPTIONS
- Snowflake Enterprise tier already procured
- Power BI Premium capacity available
- Carrier API credentials obtainable within 2 weeks
- IT security approval for cloud data transfer completed

10. RISKS
- Carrier API rate limits may restrict real-time data freshness
- SAP integration complexity may extend Sprint 1 by 2 weeks
- Data quality issues in legacy TMS may require additional cleansing effort
"""
