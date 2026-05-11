"""
Cascade — Story Agent
Generates Jira-ready epics + user stories + acceptance criteria
from a parsed business document.
"""
from __future__ import annotations
import json
import re
import logging

import llm

logger = logging.getLogger("cascade.story_agent")

SYSTEM_PROMPT = """You are a senior business analyst and Agile coach with 15 years of
enterprise experience in supply chain and logistics. You write precise, actionable
Jira stories that development teams can immediately execute.

Output ONLY valid JSON — no markdown fences, no commentary outside the JSON.
Every story must have: epic, title, type, priority, story_points, description,
acceptance_criteria (array of Given/When/Then strings), labels, and dependencies."""


def _build_prompt(doc_text: str, doc_meta: dict) -> str:
    entities = ", ".join(doc_meta.get("entities", [])) or "supply chain data"
    kpis     = ", ".join(doc_meta.get("kpi_signals", [])) or "cost metrics"
    dtype    = doc_meta.get("doc_type", "document")
    domain   = doc_meta.get("domain", "Supply Chain")

    return f"""Analyse this {dtype} from the {domain} domain and generate a complete
Jira story breakdown.

KEY ENTITIES DETECTED: {entities}
KPI SIGNALS DETECTED: {kpis}

DOCUMENT:
---
{doc_text[:6000]}
---

Generate a JSON object with this exact schema:

{{
  "project_summary": "One sentence describing what this project delivers",
  "epics": [
    {{
      "id": "EP-1",
      "name": "Epic name",
      "description": "What this epic covers",
      "stories": [
        {{
          "id": "ST-1",
          "epic_id": "EP-1",
          "title": "As a [role], I want [goal] so that [benefit]",
          "type": "Story",
          "priority": "High",
          "story_points": 5,
          "description": "Detailed description of what needs to be built",
          "acceptance_criteria": [
            "Given [context], When [action], Then [outcome]",
            "Given [context], When [action], Then [outcome]"
          ],
          "labels": ["data-pipeline", "snowflake"],
          "dependencies": ["ST-0"],
          "snowflake_objects": ["TABLE: FACT_SHIPMENT_COSTS", "PROC: SP_CALC_COST"],
          "powerbi_elements": ["Cost per Unit KPI tile", "Trend chart"]
        }}
      ]
    }}
  ],
  "total_story_points": 42,
  "recommended_sprints": 3,
  "risks": ["Risk 1", "Risk 2"],
  "assumptions": ["Assumption 1"]
}}

Generate 3-5 epics with 2-4 stories each. Make them specific to the document content.
Cover: data ingestion, data modelling, KPI computation, dashboard, governance/testing."""


async def generate_stories_stream(doc_text: str, doc_meta: dict):
    """
    Async generator yielding SSE-formatted events.
    Streams tokens, then emits the parsed JSON at the end.
    """
    prompt   = _build_prompt(doc_text, doc_meta)
    buffer   = []

    async for tok in llm.stream_text(prompt, SYSTEM_PROMPT, max_tokens=4096):
        buffer.append(tok)
        yield f"data: {json.dumps({'type': 'token', 'content': tok})}\n\n"

    raw = "".join(buffer)

    # Try to parse JSON
    parsed = _safe_parse(raw)
    yield f"data: {json.dumps({'type': 'done', 'stories': parsed, 'raw': raw[:200]})}\n\n"


def _safe_parse(raw: str) -> dict | None:
    """Extract JSON from LLM output robustly."""
    # Strip markdown fences if present
    clean = re.sub(r"```json\s*", "", raw)
    clean = re.sub(r"```\s*", "", clean)
    clean = clean.strip()

    # Try direct parse
    try:
        return json.loads(clean)
    except Exception:
        pass

    # Find first { ... } block
    try:
        start = clean.index("{")
        end   = clean.rindex("}") + 1
        return json.loads(clean[start:end])
    except Exception:
        pass

    logger.warning("Could not parse stories JSON from LLM output")
    return None
