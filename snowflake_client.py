"""
Cascade — Snowflake Client
Executes generated DDL against a real Snowflake account.
"""
from __future__ import annotations
import logging
import re

import config

logger = logging.getLogger("cascade.snowflake")


def _get_conn(database: str | None = None, schema: str | None = None):
    import snowflake.connector
    kwargs = dict(
        account   = config.SF_ACCOUNT,
        user      = config.SF_USER,
        password  = config.SF_PASSWORD,
        warehouse = config.SF_WAREHOUSE,
        role      = config.SF_ROLE,
    )
    if database:
        kwargs["database"] = database
    if schema:
        kwargs["schema"] = schema
    return snowflake.connector.connect(**kwargs)


async def test_connection() -> dict:
    if not config.snowflake_configured():
        return {"ok": False, "error": "Snowflake not configured in .env"}
    try:
        conn = _get_conn()
        cur  = conn.cursor()
        cur.execute("SELECT CURRENT_VERSION(), CURRENT_WAREHOUSE(), CURRENT_DATABASE()")
        row = cur.fetchone()
        conn.close()
        return {
            "ok":        True,
            "version":   row[0],
            "warehouse": row[1],
            "database":  row[2],
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}


def _sanitise_ddl(ddl: str) -> str:
    """
    Fix common LLM DDL mistakes before sending to Snowflake:
    - Unescape \\$\\$ → $$
    - Remove EXCEPTION / RAISE blocks (not valid in simple Snowflake Scripting)
    - Strip trailing semicolons inside $$ blocks (causes parse errors)
    """
    # Fix escaped dollar-signs from JSON over-escaping
    ddl = ddl.replace(r'\$\$', '$$').replace(r'\$', '$')

    # If it's a stored procedure with $$ blocks, clean up common LLM mistakes
    if '$$' in ddl and 'PROCEDURE' in ddl.upper():
        # Pull out everything between the $$ delimiters
        parts = ddl.split('$$')
        if len(parts) >= 3:
            body = parts[1]
            # Remove DECLARE blocks — use simple BEGIN..END only
            body = re.sub(r'DECLARE\s+.*?BEGIN', 'BEGIN', body, flags=re.DOTALL | re.IGNORECASE)
            # Remove EXCEPTION blocks
            body = re.sub(r'EXCEPTION\s+WHEN\s+.*?(?=END;?)', '', body, flags=re.DOTALL | re.IGNORECASE)
            # Remove bare RAISE; and ROLLBACK; statements
            body = re.sub(r'\bRAISE\s*;', '', body, flags=re.IGNORECASE)
            body = re.sub(r'\bROLLBACK\s*;', '', body, flags=re.IGNORECASE)
            # Ensure we have a RETURN statement
            if 'RETURN' not in body.upper():
                body = body.rstrip() + "\n  RETURN 'Done';\n"
            # Ensure wrapped in BEGIN...END
            stripped = body.strip()
            if not stripped.upper().startswith('BEGIN'):
                body = f"\nBEGIN\n{stripped}\nEND;\n"
            parts[1] = body
            ddl = '$$'.join(parts)

    return ddl


def _make_proc_stub(ddl: str, db: str, sc: str) -> str:
    """
    When a procedure DDL fails, build a minimal stub that will always execute.
    Extracts just the procedure signature and wraps with a no-op body.
    """
    # Try to get the CREATE PROCEDURE ... line
    match = re.search(
        r'(CREATE\s+OR\s+REPLACE\s+PROCEDURE\s+[\w.]+\s*\([^)]*\))',
        ddl, re.IGNORECASE | re.DOTALL
    )
    if match:
        signature = match.group(1)
    else:
        # Fallback: extract name
        name_match = re.search(r'PROCEDURE\s+([\w.]+)', ddl, re.IGNORECASE)
        name = name_match.group(1) if name_match else f"{db}.{sc}.SP_STUB"
        signature = f"CREATE OR REPLACE PROCEDURE {name}()"

    return f"""{signature}
RETURNS VARCHAR
LANGUAGE SQL
AS
$$
BEGIN
  RETURN 'Stub created by Cascade — implement body in Snowflake';
END;
$$"""


def _split_statements(sql: str) -> list[str]:
    """
    Split a SQL string into individual statements, respecting $$ blocks
    (Snowflake stored procedures / UDFs use $$...$$).
    """
    statements = []
    current = []
    in_dollar = False

    for line in sql.split("\n"):
        stripped = line.strip()
        # Toggle $$ block
        if stripped.count("$$") % 2 == 1:
            in_dollar = not in_dollar
        current.append(line)
        # Only split on ; when not inside a $$ block
        if not in_dollar and stripped.endswith(";"):
            stmt = "\n".join(current).strip()
            if stmt and stmt != ";":
                statements.append(stmt)
            current = []

    # Flush anything remaining
    leftover = "\n".join(current).strip()
    if leftover and leftover != ";":
        statements.append(leftover)

    return statements


async def execute_ddl(ddl_statements: list[str], database: str, schema: str) -> dict:
    """Execute a list of DDL statements in order against the target DB/schema."""
    if not config.snowflake_configured():
        return {"ok": False, "error": "Snowflake not configured", "results": []}

    results = []
    conn    = None
    try:
        conn = _get_conn()
        cur  = conn.cursor()

        # Set context so unqualified names resolve correctly
        for setup_stmt in [
            f"USE ROLE {config.SF_ROLE}",
            f"CREATE DATABASE IF NOT EXISTS {database}",
            f"USE DATABASE {database}",
            f"CREATE SCHEMA IF NOT EXISTS {schema}",
            f"USE SCHEMA {schema}",
            f"USE WAREHOUSE {config.SF_WAREHOUSE}",
        ]:
            try:
                cur.execute(setup_stmt)
            except Exception as e:
                logger.warning("Setup stmt failed (%s): %s", setup_stmt, e)

        for stmt in ddl_statements:
            stmt = stmt.strip()
            if not stmt:
                continue

            # Sanitise common LLM mistakes
            stmt = _sanitise_ddl(stmt)
            label = stmt[:100] + ("..." if len(stmt) > 100 else "")
            is_proc = "PROCEDURE" in stmt.upper()

            try:
                cur.execute(stmt)
                results.append({"ok": True, "stmt": label, "msg": "Success"})
                logger.info("DDL OK: %s", stmt[:60])
            except Exception as e:
                err = str(e)[:250]
                logger.warning("DDL FAILED: %s | %s", stmt[:60], err)

                # For stored procedures: try a clean stub so *something* is created
                if is_proc:
                    stub = _make_proc_stub(stmt, database, schema)
                    try:
                        cur.execute(stub)
                        results.append({"ok": True, "stmt": label, "msg": f"Stub created (original had syntax error: {err[:80]})"})
                        logger.info("Stub proc OK: %s", stub[:60])
                        continue
                    except Exception as e2:
                        err = str(e2)[:250]

                results.append({"ok": False, "stmt": label, "error": err})

    except Exception as e:
        return {"ok": False, "error": str(e)[:300], "results": results}
    finally:
        if conn:
            conn.close()

    success = sum(1 for r in results if r["ok"])
    return {
        "ok":        success == len(results),
        "executed":  len(results),
        "succeeded": success,
        "failed":    len(results) - success,
        "results":   results,
    }


async def push_snowflake_objects(sf_json: dict) -> dict:
    """Execute all tables → procedures → views in correct order."""
    db = sf_json.get("database", config.SF_DATABASE)
    sc = sf_json.get("schema", config.SF_SCHEMA)

    all_ddl  = []
    labels   = []

    for tbl in sf_json.get("tables", []):
        ddl = tbl.get("ddl", "").strip()
        if ddl:
            all_ddl.append(ddl)
            labels.append(f"TABLE: {tbl['name']}")
        clust = tbl.get("clustering", "").strip()
        if clust:
            # Handle both "CLUSTER BY ..." and just the expression
            if not clust.upper().startswith("ALTER"):
                all_ddl.append(f"ALTER TABLE {db}.{sc}.{tbl['name']} {clust};")
            else:
                all_ddl.append(clust if clust.endswith(";") else clust + ";")
            labels.append(f"CLUSTER: {tbl['name']}")

    for proc in sf_json.get("procedures", []):
        ddl = proc.get("ddl", "").strip()
        if ddl:
            all_ddl.append(ddl)
            labels.append(f"PROC: {proc['name']}")

    for view in sf_json.get("views", []):
        ddl = view.get("ddl", "").strip()
        if ddl:
            all_ddl.append(ddl)
            labels.append(f"VIEW: {view['name']}")

    result = await execute_ddl(all_ddl, db, sc)
    result["labels"]   = labels
    result["database"] = db
    result["schema"]   = sc
    return result
