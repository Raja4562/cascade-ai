"""
Cascade — Export Agent
Generates downloadable artefacts:
  - Jira CSV (importable via Jira CSV importer)
  - Snowflake SQL file (runnable migration script)
  - Power BI JSON spec
  - Full BRD → Stories traceability matrix (CSV)
"""
from __future__ import annotations
import csv
import io
import json
import textwrap
from datetime import datetime


def export_jira_csv(stories_json: dict) -> str:
    """Generate Jira-compatible CSV for bulk import."""
    fieldnames = [
        "Issue Type", "Summary", "Description", "Acceptance Criteria",
        "Priority", "Story Points", "Epic Name", "Labels", "Reporter",
    ]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()

    for ep in stories_json.get("epics", []):
        # Epic row
        writer.writerow({
            "Issue Type":          "Epic",
            "Summary":             ep["name"],
            "Description":         ep.get("description", ""),
            "Acceptance Criteria": "",
            "Priority":            "High",
            "Story Points":        "",
            "Epic Name":           ep["name"],
            "Labels":              "cascade-generated",
            "Reporter":            "",
        })
        for st in ep.get("stories", []):
            ac = "\n".join(st.get("acceptance_criteria", []))
            writer.writerow({
                "Issue Type":          st.get("type", "Story"),
                "Summary":             st["title"],
                "Description":         st.get("description", ""),
                "Acceptance Criteria": ac,
                "Priority":            st.get("priority", "Medium"),
                "Story Points":        st.get("story_points", 3),
                "Epic Name":           ep["name"],
                "Labels":              ";".join(st.get("labels", [])),
                "Reporter":            "",
            })
    return buf.getvalue()


def export_snowflake_sql(sf_json: dict) -> str:
    """Generate a single executable SQL migration script."""
    ts   = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    db   = sf_json.get("database", "CASCADE_DB")
    sc   = sf_json.get("schema", "SUPPLY_CHAIN")

    lines = [
        f"-- ============================================================",
        f"-- CASCADE AI  |  Snowflake Migration Script",
        f"-- Generated:  {ts}",
        f"-- Database:   {db}",
        f"-- Schema:     {sc}",
        f"-- ============================================================",
        "",
        f"USE ROLE SYSADMIN;",
        f"CREATE DATABASE IF NOT EXISTS {db};",
        f"USE DATABASE {db};",
        f"CREATE SCHEMA IF NOT EXISTS {sc};",
        f"USE SCHEMA {sc};",
        "",
        "-- ── TABLES ─────────────────────────────────────────────────",
        "",
    ]

    for tbl in sf_json.get("tables", []):
        lines.append(f"-- {tbl.get('description', tbl['name'])}")
        lines.append(tbl.get("ddl", f"-- DDL missing for {tbl['name']}"))
        if tbl.get("clustering"):
            lines.append(f"ALTER TABLE {tbl['name']} {tbl['clustering']};")
        lines.append("")

    lines += ["", "-- ── STORED PROCEDURES ──────────────────────────────────────", ""]
    for proc in sf_json.get("procedures", []):
        lines.append(f"-- {proc.get('description', proc['name'])}")
        lines.append(proc.get("ddl", f"-- DDL missing for {proc['name']}"))
        lines.append("")

    lines += ["", "-- ── VIEWS ──────────────────────────────────────────────────", ""]
    for view in sf_json.get("views", []):
        lines.append(f"-- {view.get('description', view['name'])}")
        lines.append(view.get("ddl", f"-- DDL missing for {view['name']}"))
        lines.append("")

    lines.append("-- ── END OF MIGRATION ──────────────────────────────────────")
    return "\n".join(lines)


def export_traceability_matrix(stories_json: dict, sf_json: dict | None, pbi_json: dict | None) -> str:
    """BRD → Stories → Snowflake → Power BI traceability matrix."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Story ID", "Epic", "Story Title", "Priority", "Points",
        "Snowflake Objects", "Power BI Elements", "Labels",
    ])
    for ep in stories_json.get("epics", []):
        for st in ep.get("stories", []):
            writer.writerow([
                st.get("id", ""),
                ep.get("name", ""),
                st.get("title", ""),
                st.get("priority", ""),
                st.get("story_points", ""),
                "; ".join(st.get("snowflake_objects", [])),
                "; ".join(st.get("powerbi_elements", [])),
                "; ".join(st.get("labels", [])),
            ])
    return buf.getvalue()
