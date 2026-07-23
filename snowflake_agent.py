"""
Cascade — Snowflake Agent
Generates enterprise-grade Snowflake DDL:
  - Fact & dimension tables (Kimball star schema)
  - Stored procedures with error handling
  - Views for common queries
  - Row access policies
  - Clustering recommendations
"""
from __future__ import annotations
import json
import re
import logging

import llm

logger = logging.getLogger("cascade.snowflake_agent")

SYSTEM_PROMPT = """You are a Snowflake architect with deep expertise in enterprise data
warehousing, Kimball dimensional modelling, and supply chain analytics.

You write production-grade Snowflake SQL following these conventions:
- ALL object names in UPPER_SNAKE_CASE
- Fact tables prefixed FACT_, dimension tables prefixed DIM_
- Stored procedures prefixed SP_
- Views prefixed VW_
- Always include COMMENT ON for documentation
- Use TIMESTAMP_NTZ for timestamps, NUMBER(38,4) for monetary values
- Include clustering keys on large fact tables
- Procedures use EXCEPTION handling with ROLLBACK

Output ONLY valid JSON — no markdown, no commentary outside JSON."""


def _build_prompt(doc_text: str, doc_meta: dict, stories: dict | None) -> str:
    entities = ", ".join(doc_meta.get("entities", [])) or "shipments, costs, warehouses"
    story_titles = ""
    if stories and stories.get("epics"):
        titles = []
        for ep in stories["epics"]:
            for st in ep.get("stories", []):
                so = st.get("snowflake_objects", [])
                if so:
                    titles.append(f"  - {st['title']}: {', '.join(so)}")
        story_titles = "\n".join(titles[:20])

    return f"""Based on this business document, generate complete Snowflake DDL.

DOMAIN ENTITIES: {entities}
RELATED STORIES REQUIRING SNOWFLAKE OBJECTS:
{story_titles or "  - General supply chain data model"}

DOCUMENT EXCERPT:
---
{doc_text[:5000]}
---

Return a JSON object with this exact schema.

CRITICAL DDL RULES — follow exactly or execution will fail:
1. Tables: use CREATE OR REPLACE TABLE DB.SCHEMA.NAME (...); with real columns, end with );
2. Procedures: use EXACTLY this format — no DECLARE, no EXCEPTION blocks, no RAISE:
   CREATE OR REPLACE PROCEDURE DB.SCHEMA.SP_NAME()
   RETURNS VARCHAR
   LANGUAGE SQL
   AS
   $$
   BEGIN
     -- one or two SQL UPDATE/INSERT/MERGE statements only
     RETURN 'Done';
   END;
   $$
3. Views: use CREATE OR REPLACE VIEW DB.SCHEMA.NAME AS SELECT ...;
4. No escaping of $$ — use literal $$ in the JSON string as $$
5. Column types: use VARCHAR(n), NUMBER(38,0), NUMBER(38,4), DATE, TIMESTAMP_NTZ, BOOLEAN only
6. Do NOT use EXECUTE IMMEDIATE, ROLLBACK, RAISE, VARIANT type in procedures

{{
  "database":   "CASCADE_DB",
  "schema":     "SUPPLY_CHAIN",
  "tables": [
    {{
      "name":        "FACT_SHIPMENT_COSTS",
      "type":        "fact",
      "story_id":    "ST-1",
      "ddl":         "CREATE OR REPLACE TABLE CASCADE_DB.SUPPLY_CHAIN.FACT_SHIPMENT_COSTS (\\n  SHIPMENT_SK    NUMBER(38,0) AUTOINCREMENT PRIMARY KEY,\\n  CARRIER_CODE   VARCHAR(20) NOT NULL,\\n  SHIP_DATE      DATE NOT NULL,\\n  FREIGHT_COST   NUMBER(38,4),\\n  UNITS_SHIPPED  NUMBER(38,0),\\n  COST_PER_UNIT  NUMBER(38,4),\\n  CREATED_AT     TIMESTAMP_NTZ DEFAULT CURRENT_TIMESTAMP()\\n);",
      "clustering":  "",
      "row_count_estimate": "50M/year",
      "description": "Central fact table for all shipment cost events"
    }}
  ],
  "procedures": [
    {{
      "name":      "SP_CALC_COST_PER_UNIT",
      "story_id":  "ST-2",
      "ddl":       "CREATE OR REPLACE PROCEDURE CASCADE_DB.SUPPLY_CHAIN.SP_CALC_COST_PER_UNIT()\\nRETURNS VARCHAR\\nLANGUAGE SQL\\nAS\\n$$\\nBEGIN\\n  UPDATE CASCADE_DB.SUPPLY_CHAIN.FACT_SHIPMENT_COSTS\\n  SET COST_PER_UNIT = FREIGHT_COST / NULLIF(UNITS_SHIPPED, 0)\\n  WHERE COST_PER_UNIT IS NULL;\\n  RETURN 'Done';\\nEND;\\n$$",
      "schedule":  "Daily at 02:00 UTC",
      "description": "Computes cost per unit for all shipments"
    }}
  ],
  "views": [
    {{
      "name":       "VW_COST_PER_UNIT_DAILY",
      "story_id":   "ST-3",
      "ddl":        "CREATE OR REPLACE VIEW CASCADE_DB.SUPPLY_CHAIN.VW_COST_PER_UNIT_DAILY AS\\nSELECT SHIP_DATE, CARRIER_CODE, AVG(COST_PER_UNIT) AS AVG_CPU\\nFROM CASCADE_DB.SUPPLY_CHAIN.FACT_SHIPMENT_COSTS\\nGROUP BY 1, 2;",
      "description": "Daily aggregated cost per unit for Power BI consumption"
    }}
  ],
  "execution_order": ["tables first", "then procedures", "then views"],
  "estimated_setup_minutes": 15
}}

Generate a realistic star schema for the document's domain. Include 2-4 tables,
1-2 stored procedures, 1-2 views. Keep procedure bodies SIMPLE — just UPDATE or INSERT statements inside BEGIN...END."""


async def generate_snowflake_stream(doc_text: str, doc_meta: dict, stories: dict | None = None):
    """Async generator yielding SSE events."""
    prompt  = _build_prompt(doc_text, doc_meta, stories)
    buffer  = []

    async for tok in llm.stream_text(prompt, SYSTEM_PROMPT, max_tokens=5000):
        buffer.append(tok)
        yield f"data: {json.dumps({'type': 'token', 'content': tok})}\n\n"

    raw    = "".join(buffer)
    parsed = _safe_parse(raw)
    yield f"data: {json.dumps({'type': 'done', 'snowflake': parsed, 'raw': raw[:200]})}\n\n"


def _strip_trailing_commas(text: str) -> str:
    """Remove commas that directly precede a closing brace or bracket."""
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _close_truncated(text: str) -> str:
    """
    Local models often stop mid-payload when they hit the token cap. Walk the
    text tracking string state and nesting, drop any half-written trailing
    fragment, then close whatever is still open so the result is parseable.
    """
    depth_stack = []
    in_string = False
    escaped = False
    last_safe = -1  # index just after the last completed top-level-ish value

    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth_stack.append(ch)
        elif ch in "}]":
            if depth_stack:
                depth_stack.pop()
        if not in_string and ch in "}]," and depth_stack:
            last_safe = i

    if not depth_stack and not in_string:
        return text

    # Cut back to the last completed element, then close open containers.
    cut = text[: last_safe + 1] if last_safe > 0 else text
    cut = cut.rstrip().rstrip(",")
    # Recompute what remains open after the cut.
    depth_stack = []
    in_string = False
    escaped = False
    for ch in cut:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth_stack.append(ch)
        elif ch in "}]":
            if depth_stack:
                depth_stack.pop()
    if in_string:
        cut += '"'
    closers = {"{": "}", "[": "]"}
    for opener in reversed(depth_stack):
        cut += closers[opener]
    return cut


def _escape_raw_newlines(text: str) -> str:
    """
    DDL values span multiple lines. Models sometimes emit literal newlines
    inside JSON strings, which is invalid. Escape control chars while inside
    a string literal only.
    """
    out = []
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
                out.append(ch)
                continue
            if ch == "\\":
                escaped = True
                out.append(ch)
                continue
            if ch == '"':
                in_string = False
                out.append(ch)
                continue
            if ch == "\n":
                out.append("\\n")
                continue
            if ch == "\r":
                out.append("\\r")
                continue
            if ch == "\t":
                out.append("\\t")
                continue
            out.append(ch)
            continue
        if ch == '"':
            in_string = True
        out.append(ch)
    return "".join(out)


def _safe_parse(raw: str) -> dict | None:
    """
    Tolerant JSON extraction. Local models wrap payloads in prose, add markdown
    fences, leave trailing commas, emit literal newlines inside SQL strings, and
    truncate at the token cap. Try progressively more aggressive repairs.
    """
    clean = re.sub(r"```(?:json|sql)?\s*", "", raw)
    clean = re.sub(r"```\s*", "", clean).strip()

    candidates = [clean]
    # Narrow to the outermost JSON object if the model added commentary.
    try:
        candidates.append(clean[clean.index("{") : clean.rindex("}") + 1])
    except ValueError:
        pass
    # Truncated payload: no closing brace at all.
    if "{" in clean and "}" not in clean:
        candidates.append(clean[clean.index("{") :])

    repairs = (
        lambda t: t,
        _strip_trailing_commas,
        _escape_raw_newlines,
        lambda t: _strip_trailing_commas(_escape_raw_newlines(t)),
        _close_truncated,
        lambda t: _strip_trailing_commas(_close_truncated(t)),
        lambda t: _strip_trailing_commas(_close_truncated(_escape_raw_newlines(t))),
    )

    for candidate in candidates:
        for repair in repairs:
            try:
                result = json.loads(repair(candidate))
            except Exception:
                continue
            if isinstance(result, dict) and (
                result.get("tables") or result.get("procedures") or result.get("views")
            ):
                return result

    logger.warning("Snowflake DDL parse failed; raw head: %s", raw[:200])
    return None
