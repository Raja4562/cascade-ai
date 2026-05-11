"""
Cascade — Jira Client
Pushes generated stories to Jira Cloud via REST API v3.
Compatible with modern Jira Cloud (no deprecated customfield_10011 Epic Name).
"""
from __future__ import annotations
import logging
import httpx
import base64

import config

logger = logging.getLogger("cascade.jira")


def _auth_header() -> dict:
    token = base64.b64encode(
        f"{config.JIRA_EMAIL}:{config.JIRA_API_TOKEN}".encode()
    ).decode()
    return {
        "Authorization": f"Basic {token}",
        "Content-Type":  "application/json",
        "Accept":        "application/json",
    }


def _api(path: str) -> str:
    return f"{config.JIRA_BASE_URL.rstrip('/')}/rest/api/3{path}"


async def test_connection() -> dict:
    """Verify credentials by fetching the project."""
    if not config.jira_configured():
        return {"ok": False, "error": "Jira not configured in .env"}
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(
            _api(f"/project/{config.JIRA_PROJECT_KEY}"),
            headers=_auth_header(),
        )
        if r.status_code == 200:
            data = r.json()
            return {"ok": True, "project": data.get("name"), "key": data.get("key")}
        return {"ok": False, "error": r.text[:200], "status": r.status_code}


async def _get_issue_types() -> list[str]:
    """Fetch available issue type names for this project."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                _api(f"/project/{config.JIRA_PROJECT_KEY}"),
                headers=_auth_header(),
            )
            if r.status_code == 200:
                data = r.json()
                issue_types = data.get("issueTypes", [])
                return [it["name"] for it in issue_types]
    except Exception:
        pass
    return []


async def create_epic(name: str, description: str) -> dict:
    """Create an epic — works on both classic and next-gen Jira Cloud."""
    payload = {
        "fields": {
            "project":     {"key": config.JIRA_PROJECT_KEY},
            "summary":     name,
            "description": _adf(description),
            "issuetype":   {"name": "Epic"},
        }
    }
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(_api("/issue"), headers=_auth_header(), json=payload)
        if r.status_code in (200, 201):
            data = r.json()
            return {"ok": True, "key": data["key"], "id": data["id"]}
        # If "Epic" doesn't exist, fall back to "Story" as a top-level item
        error_body = r.text
        if r.status_code == 400 and "issuetype" in error_body.lower():
            payload["fields"]["issuetype"] = {"name": "Story"}
            r2 = await client.post(_api("/issue"), headers=_auth_header(), json=payload)
            if r2.status_code in (200, 201):
                data = r2.json()
                return {"ok": True, "key": data["key"], "id": data["id"]}
        return {"ok": False, "error": error_body[:300]}


async def create_story(
    title: str,
    description: str,
    acceptance_criteria: list[str],
    epic_key: str | None,
    priority: str = "Medium",
    story_points: int = 3,
    labels: list[str] | None = None,
) -> dict:
    """Create a story linked to an epic — handles both old and new Jira link styles."""
    ac_text = "\n".join(f"- {c}" for c in acceptance_criteria)
    full_desc = f"{description}\n\nAcceptance Criteria:\n{ac_text}"

    # Normalise priority — Jira is case-sensitive
    priority_map = {
        "high": "High", "medium": "Medium", "low": "Low",
        "critical": "Highest", "highest": "Highest",
    }
    priority = priority_map.get(priority.lower(), "Medium")

    payload = {
        "fields": {
            "project":          {"key": config.JIRA_PROJECT_KEY},
            "summary":          title,
            "description":      _adf(full_desc),
            "issuetype":        {"name": "Story"},
            "priority":         {"name": priority},
            "customfield_10016": story_points,   # Story Points (standard Jira field)
            "labels":           [lbl for lbl in (labels or []) if lbl],
        }
    }

    # Try modern "parent" link first (Next-gen / Team-managed)
    if epic_key:
        payload["fields"]["parent"] = {"key": epic_key}

    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.post(_api("/issue"), headers=_auth_header(), json=payload)

        if r.status_code in (200, 201):
            data = r.json()
            return {"ok": True, "key": data["key"], "id": data["id"]}

        # If parent field fails, retry with old customfield_10014 (Epic Link)
        if r.status_code == 400 and epic_key:
            payload2 = dict(payload)
            payload2["fields"] = dict(payload["fields"])
            del payload2["fields"]["parent"]
            payload2["fields"]["customfield_10014"] = epic_key

            r2 = await client.post(_api("/issue"), headers=_auth_header(), json=payload2)
            if r2.status_code in (200, 201):
                data = r2.json()
                return {"ok": True, "key": data["key"], "id": data["id"]}

        # Final fallback — no epic link, no story points, bare minimum
        if r.status_code == 400:
            minimal = {
                "fields": {
                    "project":   {"key": config.JIRA_PROJECT_KEY},
                    "summary":   title,
                    "issuetype": {"name": "Story"},
                }
            }
            r3 = await client.post(_api("/issue"), headers=_auth_header(), json=minimal)
            if r3.status_code in (200, 201):
                data = r3.json()
                return {"ok": True, "key": data["key"], "id": data["id"]}

        return {"ok": False, "error": r.text[:300]}


async def push_all_stories(stories_json: dict) -> dict:
    """
    Push all epics and stories from the generated JSON to Jira.
    Returns a summary with created keys.
    """
    results = {"epics": [], "stories": [], "errors": []}
    epic_key_map: dict[str, str] = {}

    for ep in stories_json.get("epics", []):
        epic_result = await create_epic(ep["name"], ep.get("description", ""))
        if epic_result["ok"]:
            jira_epic_key = epic_result["key"]
            epic_key_map[ep.get("id", "")] = jira_epic_key
            results["epics"].append({
                "local_id": ep.get("id", ""),
                "name":     ep["name"],
                "jira_key": jira_epic_key,
            })
            logger.info("Created epic: %s -> %s", ep.get("id"), jira_epic_key)
        else:
            results["errors"].append(f"Epic '{ep['name']}': {epic_result['error']}")
            epic_result_key = None
            jira_epic_key = None

        for st in ep.get("stories", []):
            story_result = await create_story(
                title               = st["title"],
                description         = st.get("description", ""),
                acceptance_criteria = st.get("acceptance_criteria", []),
                epic_key            = jira_epic_key,
                priority            = st.get("priority", "Medium"),
                story_points        = st.get("story_points", 3),
                labels              = st.get("labels", []),
            )
            if story_result["ok"]:
                results["stories"].append({
                    "local_id": st.get("id", ""),
                    "title":    st["title"][:60],
                    "jira_key": story_result["key"],
                })
                logger.info("Created story: %s -> %s", st.get("id"), story_result["key"])
            else:
                results["errors"].append(f"Story '{st['title'][:50]}': {story_result['error']}")

    results["total_created"] = len(results["epics"]) + len(results["stories"])
    return results


def _adf(text: str) -> dict:
    """Convert plain text to Atlassian Document Format."""
    paragraphs = []
    for line in text.split("\n"):
        if line.strip():
            paragraphs.append({
                "type": "paragraph",
                "content": [{"type": "text", "text": line.strip()}],
            })
    if not paragraphs:
        paragraphs = [{"type": "paragraph", "content": [{"type": "text", "text": text or " "}]}]
    return {"type": "doc", "version": 1, "content": paragraphs}
