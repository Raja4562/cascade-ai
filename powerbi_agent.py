"""
Cascade — Power BI Agent
Generates complete Power BI report specification:
  - Dataset / data model definition
  - DAX measures
  - Report pages with visuals
  - Filter pane configuration
  - KPI definitions
  - Row-level security rules
"""
from __future__ import annotations
import json
import re
import logging

import llm

logger = logging.getLogger("cascade.powerbi_agent")

SYSTEM_PROMPT = """You are a Power BI architect specialising in supply chain and
logistics analytics dashboards. You write production-ready Power BI specifications
including DAX measures, data model relationships, and visual layouts.

Your dashboards follow Microsoft's best practice: star schema in Power BI,
proper DAX with CALCULATE/FILTER, bookmarks for navigation, and mobile-optimised
card visuals for KPIs.

Output ONLY valid JSON — no markdown fences, no commentary outside JSON."""


def _build_prompt(doc_text: str, doc_meta: dict, stories: dict | None, sf_objects: dict | None) -> str:
    kpis    = ", ".join(doc_meta.get("kpi_signals", [])) or "cost per unit, on-time delivery"
    entities = ", ".join(doc_meta.get("entities", [])) or "shipments, carriers, warehouses"

    sf_views = ""
    if sf_objects and sf_objects.get("views"):
        sf_views = "\n".join(f"  - {v['name']}: {v['description']}" for v in sf_objects["views"])

    pbi_hints = ""
    if stories and stories.get("epics"):
        hints = []
        for ep in stories["epics"]:
            for st in ep.get("stories", []):
                elems = st.get("powerbi_elements", [])
                if elems:
                    hints.append(f"  - {st['title']}: {', '.join(elems)}")
        pbi_hints = "\n".join(hints[:15])

    return f"""Generate a complete Power BI report specification for this business document.

DOMAIN: {doc_meta.get('domain', 'Supply Chain')}
KEY KPI SIGNALS: {kpis}
KEY ENTITIES: {entities}

SNOWFLAKE VIEWS TO CONNECT:
{sf_views or "  - VW_COST_PER_UNIT_DAILY"}

STORY REQUIREMENTS:
{pbi_hints or "  - Cost per unit dashboard, carrier performance, trend analysis"}

DOCUMENT EXCERPT:
---
{doc_text[:4000]}
---

Return a JSON object:

{{
  "report_name": "Supply Chain Cost Intelligence Dashboard",
  "dataset": {{
    "name": "CASCADE_SUPPLY_CHAIN",
    "tables": [
      {{
        "name": "Fact_Shipment_Costs",
        "source": "VW_COST_PER_UNIT_DAILY",
        "columns": [
          {{"name": "ShipmentDate", "type": "DateTime"}},
          {{"name": "CostPerUnit",  "type": "Decimal"}},
          {{"name": "CarrierName",  "type": "Text"}},
          {{"name": "Region",       "type": "Text"}}
        ]
      }}
    ],
    "relationships": [
      {{"from": "Fact_Shipment_Costs[CarrierKey]", "to": "Dim_Carrier[CarrierKey]", "cardinality": "many-to-one"}}
    ],
    "dax_measures": [
      {{
        "name": "Avg Cost Per Unit",
        "table": "Fact_Shipment_Costs",
        "expression": "AVERAGE(Fact_Shipment_Costs[CostPerUnit])",
        "format": "$#,##0.00",
        "description": "Average cost per shipped unit"
      }}
    ]
  }},
  "pages": [
    {{
      "name": "Executive Overview",
      "layout": "16:9",
      "visuals": [
        {{
          "type": "card",
          "title": "Avg Cost Per Unit",
          "measure": "Avg Cost Per Unit",
          "position": {{"x": 0, "y": 0, "w": 2, "h": 1}},
          "conditional_formatting": {{"red_above": 3.50, "green_below": 2.80}}
        }},
        {{
          "type": "line_chart",
          "title": "Cost Per Unit Trend",
          "x_axis": "ShipmentDate",
          "y_axis": "Avg Cost Per Unit",
          "position": {{"x": 0, "y": 1, "w": 6, "h": 3}}
        }}
      ],
      "filters": ["DateRange", "Carrier", "Region"]
    }}
  ],
  "row_level_security": [
    {{
      "role": "RegionManager",
      "table": "Dim_Region",
      "dax_filter": "[RegionManager] = USERPRINCIPALNAME()"
    }}
  ],
  "refresh_schedule": "Daily at 06:00 UTC",
  "kpi_definitions": [
    {{
      "name": "Cost Per Unit",
      "target": 2.80,
      "unit": "USD",
      "direction": "lower_is_better",
      "source": "Total freight + storage + handling / total units shipped"
    }}
  ]
}}

Generate 3-4 report pages (Executive Overview, Carrier Performance, Cost Breakdown,
Trend Analysis). Include 5-8 DAX measures. Make KPIs specific to the document."""


async def generate_powerbi_stream(
    doc_text: str,
    doc_meta: dict,
    stories: dict | None = None,
    sf_objects: dict | None = None,
):
    """Async generator yielding SSE events."""
    prompt  = _build_prompt(doc_text, doc_meta, stories, sf_objects)
    buffer  = []

    async for tok in llm.stream_text(prompt, SYSTEM_PROMPT, max_tokens=4096):
        buffer.append(tok)
        yield f"data: {json.dumps({'type': 'token', 'content': tok})}\n\n"

    raw    = "".join(buffer)
    parsed = _safe_parse(raw)
    yield f"data: {json.dumps({'type': 'done', 'powerbi': parsed, 'raw': raw[:200]})}\n\n"


def _safe_parse(raw: str) -> dict | None:
    clean = re.sub(r"```json\s*", "", raw)
    clean = re.sub(r"```\s*", "", clean).strip()
    try:
        return json.loads(clean)
    except Exception:
        pass
    try:
        start = clean.index("{")
        end   = clean.rindex("}") + 1
        return json.loads(clean[start:end])
    except Exception:
        pass
    return None
