# Cascade AI - Architecture

## System Overview

```
                        CASCADE AI PLATFORM
  ┌─────────────────────────────────────────────────────────────┐
  │                                                             │
  │   Browser (localhost:8002)                                  │
  │   ┌─────────────────────────────────────────────────────┐  │
  │   │  Upload BRD  ->  Analyse  ->  Generate  ->  Push   │  │
  │   │                                                     │  │
  │   │   Jira Stories  |  Snowflake DDL  |  Power BI Spec │  │
  │   └─────────────────────────┬───────────────────────────┘  │
  │                             │ HTTP / SSE                    │
  │   ┌─────────────────────────▼───────────────────────────┐  │
  │   │              FastAPI Server (server.py)              │  │
  │   │                                                     │  │
  │   │  /api/upload          /api/generate/stories         │  │
  │   │  /api/parse-text      /api/generate/snowflake       │  │
  │   │  /api/push/jira       /api/generate/powerbi         │  │
  │   │  /api/push/snowflake  /api/export/*                 │  │
  │   └────┬──────────────┬──────────────┬──────────────────┘  │
  │        │              │              │                       │
  └────────┼──────────────┼──────────────┼───────────────────────┘
           │              │              │
           ▼              ▼              ▼
  ┌──────────────┐ ┌────────────┐ ┌────────────────────┐
  │  LLM Backend │ │ Jira Cloud │ │  Snowflake Cloud   │
  │              │ │            │ │                    │
  │  Ollama      │ │  REST API  │ │  connector-python  │
  │  (local)     │ │  v3        │ │                    │
  │     or       │ │            │ │  CASCADE_DB        │
  │  Anthropic   │ │  Creates:  │ │  SUPPLY_CHAIN      │
  │  Claude API  │ │  Epics     │ │                    │
  │              │ │  Stories   │ │  Tables            │
  │  llama3,     │ │  Labels    │ │  Procedures        │
  │  claude-opus │ │  Points    │ │  Views             │
  └──────────────┘ └────────────┘ └────────────────────┘
```

## Component Breakdown

### Core Modules

| File | Role |
|---|---|
| `server.py` | FastAPI application, all HTTP endpoints, SSE streaming, session store |
| `config.py` | Centralised configuration loaded from `.env` |
| `llm.py` | LLM abstraction layer — auto-detects Ollama or Anthropic, streams tokens |
| `document_parser.py` | Extracts text from PDF, DOCX, TXT; analyses document metadata |

### AI Agents

| File | Output |
|---|---|
| `story_agent.py` | Generates Jira epics and stories in JSON from the BRD |
| `snowflake_agent.py` | Generates star-schema DDL: tables, stored procedures, views |
| `powerbi_agent.py` | Generates Power BI dataset spec: DAX measures, report pages, KPIs |

### Integration Clients

| File | Integration |
|---|---|
| `jira_client.py` | Jira Cloud REST API v3 — creates epics, stories, sets priority and labels |
| `snowflake_client.py` | Snowflake connector — executes DDL, handles `$$` blocks, proc fallbacks |

### Supporting Modules

| File | Role |
|---|---|
| `export_agent.py` | Generates downloadable artefacts: Jira CSV, Snowflake SQL, traceability matrix |
| `templates/index.html` | Full single-page UI with SSE streaming, drag-drop upload, dark enterprise theme |

## Data Flow

```
1. User uploads BRD (PDF / DOCX / TXT) or pastes text
         |
         v
2. document_parser  ->  extract text  ->  analyse metadata
   (word count, entities, doc type, key terms)
         |
         v
3. Three parallel SSE streams triggered by "Generate Everything":
         |
         +---> story_agent    -> LLM -> JSON -> Jira Stories panel
         |
         +---> snowflake_agent -> LLM -> DDL JSON -> Snowflake panel
         |
         +---> powerbi_agent  -> LLM -> Spec JSON -> Power BI panel
         |
         v
4. User clicks "Push to Jira"
   jira_client.push_all_stories()
   -> create epic (with fallback for next-gen projects)
   -> create story x N (tries parent link, then epic link, then bare)
         |
         v
5. User clicks "Run in Snowflake"
   snowflake_client.push_snowflake_objects()
   -> USE DATABASE / USE SCHEMA
   -> CREATE TABLE x N
   -> CREATE PROCEDURE x N  (with DDL sanitiser + stub fallback)
   -> CREATE VIEW x N
         |
         v
6. Exports available at any time:
   - Jira CSV  (importable via Jira CSV importer)
   - Snowflake SQL  (full migration script)
   - Power BI JSON  (dataset spec)
   - Traceability Matrix CSV  (BRD -> Stories -> Snowflake -> Power BI)
```

## LLM Backend Selection

```
On startup, llm.py runs detect_backend():

  ANTHROPIC_API_KEY set?  -->  use Anthropic Claude (cloud, higher quality)
         |
         no
         |
         v
  Ollama running at localhost:11434?  -->  use Ollama (local, private)
         |
         no
         |
         v
  No backend  -->  error message shown in UI
```

## Snowflake DDL Pipeline

```
snowflake_agent generates DDL JSON
         |
         v
snowflake_client.push_snowflake_objects()
         |
         v
_sanitise_ddl() per statement:
  - unescape \$\$ -> $$
  - strip DECLARE blocks
  - strip EXCEPTION / RAISE / ROLLBACK from procedure bodies
  - ensure RETURN statement present
         |
         v
execute against Snowflake
         |
    fail?
    /   \
  yes    no -> success
   |
   v
_make_proc_stub()  ->  create minimal working procedure stub
```

## Tech Stack

- **Backend:** Python 3.11, FastAPI, Uvicorn
- **Frontend:** Vanilla JS, CSS custom properties, SSE streaming (no framework)
- **LLM:** Ollama (llama3) or Anthropic Claude API
- **Document parsing:** pdfplumber, python-docx
- **Jira:** httpx + Jira REST API v3 (Basic Auth)
- **Snowflake:** snowflake-connector-python
- **Deployment:** Single process, runs locally on port 8002
