# Cascade AI

Enterprise document-to-automation platform. Upload a Business Requirements Document and Cascade generates Jira stories, Snowflake DDL, and Power BI specifications — then pushes them live to your connected systems.

---

## What It Does

1. Upload a BRD (PDF, DOCX, or plain text)
2. The platform analyses the document and extracts entities, KPIs, and requirements
3. Three AI agents run in parallel and stream output in real time:
   - **Story Agent** — generates Jira epics and user stories with acceptance criteria, priority, and story points
   - **Snowflake Agent** — generates a star-schema DDL with fact tables, dimension tables, stored procedures, and views
   - **Power BI Agent** — generates a dashboard specification with DAX measures, report pages, and KPI definitions
4. Push directly to Jira Cloud and Snowflake with one click
5. Export as CSV, SQL, or JSON for offline use

---

## Project Structure

```
Cascade/
├── server.py              # FastAPI application — all endpoints and SSE streaming
├── config.py              # Configuration loaded from .env
├── llm.py                 # LLM abstraction — auto-detects Ollama or Anthropic
├── document_parser.py     # PDF / DOCX / TXT extraction and metadata analysis
├── story_agent.py         # Jira story generation agent
├── snowflake_agent.py     # Snowflake DDL generation agent
├── powerbi_agent.py       # Power BI spec generation agent
├── jira_client.py         # Jira Cloud REST API v3 client
├── snowflake_client.py    # Snowflake connector and DDL executor
├── export_agent.py        # CSV, SQL, JSON and traceability matrix exports
├── templates/
│   └── index.html         # Single-page UI with SSE streaming
├── requirements.txt
├── sample_brd_ups.txt     # Sample BRD for testing (UPS supply chain)
└── ARCHITECTURE.md        # System design and data flow diagrams
```

---

## Setup

### Prerequisites

- Python 3.11+
- One of:
  - [Ollama](https://ollama.com) running locally with `llama3` pulled (`ollama pull llama3`)
  - An Anthropic API key (Claude will be used instead of Ollama if configured)
- Jira Cloud account with an API token
- Snowflake account

### Installation

```bash
git clone https://github.com/Raja4562/cascade-ai.git
cd cascade-ai

python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS / Linux

pip install -r requirements.txt
```

### Configuration

Copy `.env.example` to `.env` and fill in your credentials:

```env
# LLM
OLLAMA_HOST=http://localhost:11434
OLLAMA_MODEL=llama3:latest
ANTHROPIC_API_KEY=          # optional — leave blank to use Ollama

# Jira
JIRA_BASE_URL=https://your-org.atlassian.net
JIRA_EMAIL=your@email.com
JIRA_API_TOKEN=your_jira_api_token
JIRA_PROJECT_KEY=SCRUM

# Snowflake
SNOWFLAKE_ACCOUNT=your-account-id
SNOWFLAKE_USER=your_username
SNOWFLAKE_PASSWORD=your_password
SNOWFLAKE_WAREHOUSE=COMPUTE_WH
SNOWFLAKE_DATABASE=CASCADE_DB
SNOWFLAKE_SCHEMA=PUBLIC
SNOWFLAKE_ROLE=ACCOUNTADMIN

# Power BI (optional)
POWERBI_TENANT_ID=
POWERBI_CLIENT_ID=
POWERBI_CLIENT_SECRET=
POWERBI_WORKSPACE_ID=
```

To generate a Jira API token: https://id.atlassian.com/manage-profile/security/api-tokens

### Run

```bash
python -m uvicorn server:app --host 0.0.0.0 --port 8002 --app-dir .
```

Open `http://localhost:8002` in your browser.

---

## Usage

### Option 1 — Upload a document

Drag and drop a PDF, DOCX, or TXT file onto the upload area, or click to browse.

### Option 2 — Paste text

Click "Paste Text" and paste your BRD content directly.

### Option 3 — Use the sample BRD

Click "Use Sample BRD" to load a pre-built UPS supply chain cost intelligence BRD for demo purposes.

After loading a document:

1. Click **Analyse Document** — extracts metadata and prepares the document
2. Click **Generate Everything** — runs all three agents in parallel with live streaming output
3. Review the generated content in the three panels
4. Click **Push to Jira** to create all epics and stories in your Jira project
5. Click **Run in Snowflake** to execute all DDL against your Snowflake account
6. Use the export buttons to download CSV, SQL, or JSON files

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/upload` | Upload a document file |
| POST | `/api/parse-text` | Submit raw text |
| GET | `/api/generate/stories` | SSE stream — story generation |
| GET | `/api/generate/snowflake` | SSE stream — Snowflake DDL generation |
| GET | `/api/generate/powerbi` | SSE stream — Power BI spec generation |
| POST | `/api/push/jira` | Push generated stories to Jira |
| POST | `/api/push/snowflake` | Execute generated DDL in Snowflake |
| GET | `/api/export/jira-csv` | Download Jira import CSV |
| GET | `/api/export/snowflake-sql` | Download Snowflake migration SQL |
| GET | `/api/export/powerbi-json` | Download Power BI spec JSON |
| GET | `/api/export/traceability` | Download traceability matrix CSV |
| GET | `/api/test/jira` | Test Jira connection |
| GET | `/api/test/snowflake` | Test Snowflake connection |
| GET | `/api/status` | Server and integration status |

---

## LLM Backends

Cascade auto-detects which backend to use at startup:

**Ollama (default, local)**
- Runs fully on your machine — no data leaves your network
- Requires Ollama installed and `llama3` pulled
- Free to run, slower on CPU

**Anthropic Claude (cloud)**
- Set `ANTHROPIC_API_KEY` in `.env`
- Uses `claude-opus-4-5` by default
- Higher quality output, especially for complex DDL and multi-story generation

---

## Jira Integration

Stories are pushed via Jira REST API v3. The client supports both classic (company-managed) and next-gen (team-managed) projects:

- Epics are created first, then stories are linked
- Falls back gracefully if custom fields (Epic Name, Story Points) are not available in the project
- Priority values are normalised to match Jira's accepted values
- Labels are applied from the agent output

---

## Snowflake Integration

DDL is executed in the following order: CREATE DATABASE, CREATE SCHEMA, tables, stored procedures, views.

A DDL sanitiser runs before execution to fix common issues with LLM-generated SQL:
- Strips DECLARE blocks and EXCEPTION handlers that are incompatible with Snowflake Scripting
- Fixes escaped `$$` delimiters
- Ensures procedure bodies have a RETURN statement

If a stored procedure still fails after sanitisation, a minimal working stub is created so the object exists in Snowflake and can be replaced with production logic.

---

## Exports

| Export | Format | Use |
|---|---|---|
| Jira CSV | `.csv` | Bulk import via Jira CSV importer |
| Snowflake SQL | `.sql` | Full migration script, runnable directly in a Snowflake worksheet |
| Power BI JSON | `.json` | Dashboard specification for manual build in Power BI Desktop |
| Traceability Matrix | `.csv` | Maps BRD requirements to stories, Snowflake objects, and Power BI elements |

---

## Notes

- Sessions are stored in memory. Restarting the server clears all sessions — regenerate after a restart.
- The Power BI push integration requires a Microsoft work or school account with Power BI Premium. The spec generation works without it.
- File upload limit is 20 MB.

---

## Author

Raja Prabakaran
