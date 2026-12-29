"""Read-only client for the Alumnx Jobs MCP server.

The personal MCP URL is a secret: it is read from the environment and scrubbed
from any error before it can reach a log or a user.
"""
import asyncio
import json
import logging
import os
import re
from typing import Any

from mcp import Client

from .matching import Job
from .resume import as_text

log = logging.getLogger(__name__)
for _noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "mcp"):  # they log full URLs, and ours is a secret
    logging.getLogger(_noisy).setLevel(logging.WARNING)

KEYWORD, RESUME = "search_jobs_by_keyword", "search_jobs_by_resume"
# The portal also exposes post_job, which creates a real submission.
# Anything outside this set is refused before a connection is opened.
ALLOWED_TOOLS = frozenset({KEYWORD, RESUME})
TIMEOUT_SECONDS = 30


class JobsPortalError(RuntimeError):
    """The portal could not be reached or returned an error. Safe to log."""


class ToolNotAllowed(PermissionError):
    """A tool outside the read-only allowlist was requested."""


def _url() -> str:
    url = os.environ.get("ALUMNX_MCP_URL", "").strip()
    if not url:
        raise JobsPortalError("ALUMNX_MCP_URL is not set")
    return url


def _safe(exc: BaseException) -> str:
    """Describe an error without leaking the MCP URL."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    text = f"{type(exc).__name__}: {exc}"
    url = os.environ.get("ALUMNX_MCP_URL", "").strip()
    if url:
        text = text.replace(url, "[mcp-url]").replace(url.rstrip("/").rsplit("/", 1)[-1], "[mcp-token]")
    return text[:300]


async def list_tools() -> list[Any]:
    try:
        async with Client(_url(), read_timeout_seconds=TIMEOUT_SECONDS) as client:
            return list((await client.list_tools()).tools)
    except JobsPortalError:
        raise
    except Exception as exc:
        raise JobsPortalError(_safe(exc)) from None


async def call(calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    """Run searches over one connection. A failed search returns its error in place."""
    for tool, _ in calls:
        if tool not in ALLOWED_TOOLS:
            raise ToolNotAllowed(f"{tool} is not on the read-only allowlist")

    async def one(client: Client, tool: str, arguments: dict[str, Any]) -> Any:
        try:
            result = await client.call_tool(tool, arguments)
        except Exception as exc:
            return JobsPortalError(_safe(exc))
        return JobsPortalError(f"{tool} returned an error") if result.is_error else result

    try:
        async with Client(_url(), read_timeout_seconds=TIMEOUT_SECONDS) as client:
            return list(await asyncio.gather(*(one(client, tool, args) for tool, args in calls)))
    except JobsPortalError:
        raise
    except Exception as exc:
        raise JobsPortalError(_safe(exc)) from None


class JobsPortal:
    """The two searches our agent needs, returning plain Job objects."""

    def __init__(self) -> None:
        self._schemas: dict[str, dict] = {}

    def by_keyword(self, keyword: str) -> list[Job]:
        return self._search([(KEYWORD, keyword)])

    def for_profile(self, profile: dict, keywords: list[str]) -> list[Job]:
        """The portal's resume search plus keyword searches, merged."""
        return self._search([(RESUME, profile), *((KEYWORD, k) for k in keywords)])

    def _search(self, searches: list[tuple[str, Any]]) -> list[Job]:
        if not self._schemas:
            self._schemas = {t.name: t.input_schema for t in asyncio.run(list_tools()) if t.name in ALLOWED_TOOLS}
        calls = []
        for tool, value in searches:
            arguments = tool_arguments(self._schemas.get(tool, {}), value)
            if arguments is None:
                log.warning("Cannot fill the required inputs of %s", tool)
            else:
                calls.append((tool, arguments))
        if not calls:
            raise JobsPortalError("The portal's search tools have changed")
        results = asyncio.run(call(calls))
        failures = [r for r in results if isinstance(r, JobsPortalError)]
        for failure in failures:
            log.warning("Jobs search failed: %s", failure)
        if len(failures) == len(results):
            raise failures[0]
        return [job for r in results if not isinstance(r, JobsPortalError) for job in parse_jobs(r)]


def tool_arguments(schema: dict, value: Any) -> dict[str, Any] | None:
    """Fill a search tool's inputs from its own schema. None if a required input is unknown."""
    properties: dict[str, dict] = schema.get("properties") or {}
    required = schema.get("required") or []
    if isinstance(value, str):
        name = next((p for p in properties if re.search("keyword|query|search|term|text|title", p, re.I)), None)
        filled = {name: value} if name else {}
    else:
        filled = {}
        for name, spec in properties.items():
            kind = spec.get("type")
            if re.search("skill", name, re.I):
                filled[name] = value["skills"] if kind == "array" else ", ".join(value["skills"])
            elif re.search("year|experience", name, re.I) and kind in ("number", "integer"):
                filled[name] = int(value["years_experience"]) if kind == "integer" else value["years_experience"]
            elif re.search("resume|cv|text|content|profile", name, re.I) and kind in ("string", None) \
                    and not re.search("url|file|path|base64|name", name, re.I):
                filled[name] = as_text(value)
            elif re.search("location|city", name, re.I) and name in required:
                filled[name] = value.get("location", "")
    return filled if filled and all(r in filled for r in required) else None


# ---- Reading results. Field names are matched loosely because MCP does not fix them. ----

_FIELDS = {
    "title": ("title", "job_title", "jobtitle", "position", "role", "name", "designation"),
    "link": ("link", "job_link", "joblink", "url", "job_url", "joburl", "apply_link", "apply_url", "applyurl", "href"),
    "company": ("company", "company_name", "companyname", "organisation", "organization", "employer"),
    "location": ("location", "job_location", "city", "locations"),
    "experience": ("experience", "experience_required", "years_of_experience", "experience_level", "exp"),
    "description": ("description", "job_description", "jobdescription", "summary", "details", "snippet"),
    "skills": ("skills", "required_skills", "requiredskills", "key_skills", "tags", "matched_skills", "tech_stack"),
}


def parse_jobs(result: Any) -> list[Job]:
    sources = [getattr(result, "structured_content", None)]
    for block in getattr(result, "content", None) or []:
        if text := getattr(block, "text", None):
            sources.append(text)
    # Structured data, when present, repeats the text blocks, so use one or the other.
    return _from_data(sources[0]) or _from_data(sources[1:])


def _from_data(data: Any) -> list[Job]:
    if isinstance(data, list):
        return [job for item in data for job in _from_data(item)]
    if isinstance(data, str):
        try:
            return _from_data(json.loads(data))
        except ValueError:
            return _from_text(data)
    if not isinstance(data, dict):
        return []
    lowered = {re.sub(r"[\s-]+", "_", str(k)).lower(): v for k, v in data.items()}
    values = {f: next((lowered[n] for n in names if lowered.get(n) not in (None, "", [])), "") for f, names in _FIELDS.items()}
    link = str(values["link"]).strip()
    if values["title"] and link.startswith(("https://", "http://")):
        raw = values["skills"]
        listed = [str(s) for s in raw] if isinstance(raw, list) else re.split(r"[,;|]", str(raw))
        return [Job(title=_flat(values["title"])[:150], link=link, company=_flat(values["company"])[:100],
                    location=_flat(values["location"])[:100], experience=_flat(values["experience"])[:60],
                    description=_flat(values["description"])[:6000], skills=[s.strip() for s in listed if s.strip()][:30])]
    return [job for v in data.values() if isinstance(v, (list, dict)) or (isinstance(v, str) and "http" in v)
            for job in _from_data(v)]


def _flat(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("display_name") or list(value.values())
    if isinstance(value, list):
        return ", ".join(_flat(v) for v in value)
    return re.sub(r"<[^>]+>", " ", str(value)).strip()


def _from_text(text: str) -> list[Job]:
    """Jobs written as prose or Markdown: one block of lines per link."""
    jobs = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|#+|[-*])\s+\S)", text):
        link = re.search(r"https?://[^\s<>()\[\]\"']+", block)
        if not link:
            continue
        found = dict.fromkeys(_FIELDS, "")
        for key, value in re.findall(r"^\W*([A-Za-z ]{2,25}?)\W*:\s*(.+)$", block, flags=re.M):
            for name, options in _FIELDS.items():
                if key.strip().lower().replace(" ", "_") in options and not found[name]:
                    found[name] = value.strip(" *")
        if not found["title"]:
            markdown = re.search(r"\[([^\]]+)\]\(http", block)
            first = next((line for line in block.splitlines() if re.search(r"[A-Za-z]{3}", re.sub(r"https?://\S+", "", line))), "")
            found["title"] = markdown.group(1) if markdown else re.sub(r"https?://\S+", "", first)
        title = re.sub(r"^\W*\d*[.)]?\s*", "", found["title"]).strip(" *#:-–|()[]")
        if title:
            jobs.append(Job(title=title[:150], link=link.group(0).rstrip(".,;"), company=found["company"][:100],
                            location=found["location"][:100], experience=found["experience"][:60],
                            description=block[:6000], skills=[s.strip() for s in found["skills"].split(",") if s.strip()]))
    return jobs
