"""
Cascade — Configuration
Reads from .env; all secrets centralised here.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Try absolute path first, fallback to relative — handles uvicorn --app-dir CWD mismatch
_env_path = Path(__file__).resolve().parent / ".env"
if not _env_path.exists():
    _env_path = Path("D:/project/Cascade/.env")
load_dotenv(_env_path, override=True)

# LLM
OLLAMA_HOST   = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL  = os.getenv("OLLAMA_MODEL", "llama3:latest")
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# Jira
JIRA_BASE_URL    = os.getenv("JIRA_BASE_URL", "")
JIRA_EMAIL       = os.getenv("JIRA_EMAIL", "")
JIRA_API_TOKEN   = os.getenv("JIRA_API_TOKEN", "")
JIRA_PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY", "SUP")

# Snowflake
SF_ACCOUNT    = os.getenv("SNOWFLAKE_ACCOUNT", "")
SF_USER       = os.getenv("SNOWFLAKE_USER", "")
SF_PASSWORD   = os.getenv("SNOWFLAKE_PASSWORD", "")
SF_WAREHOUSE  = os.getenv("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH")
SF_DATABASE   = os.getenv("SNOWFLAKE_DATABASE", "CASCADE_DB")
SF_SCHEMA     = os.getenv("SNOWFLAKE_SCHEMA", "PUBLIC")
SF_ROLE       = os.getenv("SNOWFLAKE_ROLE", "SYSADMIN")

# Power BI
PBI_TENANT_ID     = os.getenv("POWERBI_TENANT_ID", "")
PBI_CLIENT_ID     = os.getenv("POWERBI_CLIENT_ID", "")
PBI_CLIENT_SECRET = os.getenv("POWERBI_CLIENT_SECRET", "")
PBI_WORKSPACE_ID  = os.getenv("POWERBI_WORKSPACE_ID", "")

def jira_configured()      -> bool: return bool(JIRA_API_TOKEN and JIRA_BASE_URL)
def snowflake_configured() -> bool: return bool(SF_ACCOUNT and SF_USER and SF_PASSWORD)
def powerbi_configured()   -> bool: return bool(PBI_CLIENT_ID and PBI_CLIENT_SECRET and PBI_TENANT_ID)
def anthropic_configured() -> bool: return bool(ANTHROPIC_KEY)
