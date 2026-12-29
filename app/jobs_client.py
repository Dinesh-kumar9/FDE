"""Read-only client for the Alumnx Jobs MCP server.

The personal MCP URL is a secret: it is read from the environment and scrubbed
from any error before it can reach a log or a user.
"""
import asyncio
import json
import logging
import os
import re
from dataclasses import replace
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
        for attempt in range(2):  # the portal sometimes drops one of several searches; a repeat works
            try:
                result = await client.call_tool(tool, arguments)
                if not result.is_error:
                    return result
                problem = JobsPortalError(f"{tool} returned an error")
            except Exception as exc:
                problem = JobsPortalError(_safe(exc))
            if attempt == 0:
                await asyncio.sleep(0.5)
        return problem

    try:
        async with Client(_url(), read_timeout_seconds=TIMEOUT_SECONDS) as client:
            return list(await asyncio.gather(*(one(client, tool, args) for tool, args in calls)))
    except JobsPortalError:
        raise
    except Exception as exc:
        raise JobsPortalError(_safe(exc)) from None


# Words that describe a job in general. The portal matches exact phrases, so
# "Python Developer" finds nothing while "Python" finds plenty.
_GENERAL = {"developer", "engineer", "engineering", "job", "jobs", "role", "roles", "opening", "openings", "position",
            "senior", "junior", "lead", "fresher", "freshers", "intern", "internship", "remote", "hybrid"}


def simpler(keyword: str) -> str:
    """The keyword without general words, or an empty string when nothing would change."""
    core = " ".join(w for w in keyword.split() if w.lower() not in _GENERAL)
    return core if core.lower() != keyword.strip().lower() else ""


class JobsPortal:
    """The two searches our agent needs, returning plain Job objects.

    Keyword results come without company or skills. Resume results have both, so
    when there is a resume we run both searches and fill the gaps by job link.
    """

    def __init__(self) -> None:
        self._schemas: dict[str, dict] = {}

    def by_keyword(self, keyword: str, profile: dict | None = None) -> tuple[list[Job], str]:
        """Jobs for a keyword, and the keyword that worked."""
        searches = [(KEYWORD, keyword, 40)] + ([(RESUME, profile, 50)] if profile else [])
        found, *details = self._search(searches)
        if not found and (shorter := simpler(keyword)):
            keyword = shorter
            [found] = self._search([(KEYWORD, keyword, 40)])
        wanted = {job.link for job in found}
        return [job for job in merge(found, *details) if job.link in wanted], keyword

    def for_profile(self, profile: dict, keywords: list[str]) -> list[Job]:
        """The portal's resume search plus keyword searches, merged."""
        by_resume, *by_keyword = self._search([(RESUME, profile, 50), *((KEYWORD, k, 15) for k in keywords)])
        retry = [s for k, found in zip(keywords, by_keyword) if not found and (s := simpler(k))]
        if retry:
            by_keyword += self._search([(KEYWORD, k, 15) for k in dict.fromkeys(retry)])
        return merge(by_resume, *by_keyword)

    def _search(self, searches: list[tuple[str, Any, int]]) -> list[list[Job]]:
        """One list of jobs per search. Fails only if every search fails."""
        if not self._schemas:
            self._schemas = {t.name: t.input_schema for t in asyncio.run(list_tools()) if t.name in ALLOWED_TOOLS}
        arguments = [tool_arguments(self._schemas.get(tool, {}), value, limit) for tool, value, limit in searches]
        calls = [(tool, args) for (tool, _, _), args in zip(searches, arguments) if args is not None]
        if not calls:
            raise JobsPortalError("The portal's search tools have changed")
        results = iter(asyncio.run(call(calls)))
        out, failures = [], []
        for (tool, _, _), args in zip(searches, arguments):
            result = next(results) if args is not None else JobsPortalError(f"Cannot fill the inputs of {tool}")
            if isinstance(result, JobsPortalError):
                log.warning("Jobs search failed: %s", result)
                failures.append(result)
            out.append([] if isinstance(result, JobsPortalError) else parse_jobs(result))
        if len(failures) == len(searches):
            raise failures[0]
        return out


def merge(*lists: list[Job]) -> list[Job]:
    """One entry per link, each field taken from whichever result has it."""
    merged: dict[str, Job] = {}
    for job in (job for jobs in lists for job in jobs):
        if known := merged.get(job.link):
            for name in ("company", "experience", "skills"):
                setattr(known, name, getattr(known, name) or getattr(job, name))
            known.location = max(known.location, job.location, key=len)  # the longer one also says remote or office
        else:
            merged[job.link] = replace(job)
    return list(merged.values())


def tool_arguments(schema: dict, value: Any, limit: int = 10) -> dict[str, Any] | None:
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
            elif re.search("resume|cv|text|content|profile", name, re.I) and kind in ("string", None) \
                    and not re.search("url|file|path|base64|name", name, re.I):
                filled[name] = as_text(value)
    if not filled or not all(r in filled for r in required):
        return None
    if name := next((p for p in properties if re.fullmatch("top_?n|limit|max_?results|count", p, re.I)), None):
        filled[name] = limit
    return filled


# ---- Reading results. Field names are matched loosely because MCP does not fix them. ----

_FIELDS = {
    "title": ("title", "job_title", "jobtitle", "position", "role", "name", "designation"),
    "link": ("link", "job_link", "joblink", "url", "job_url", "joburl", "apply_link", "apply_url", "applyurl", "href"),
    "company": ("company", "company_name", "companyname", "organisation", "organization", "employer"),
    "location": ("location", "job_location", "city", "locations"),
    "mode": ("mode", "work_mode", "workmode", "workplace_type"),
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
                    location=_place(_flat(values["location"]), _flat(values["mode"])), experience=_flat(values["experience"])[:60],
                    description=_flat(values["description"])[:6000], skills=[s.strip() for s in listed if s.strip()][:30])]
    return [job for v in data.values() if isinstance(v, (list, dict)) or (isinstance(v, str) and "http" in v)
            for job in _from_data(v)]


def _flat(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("name") or value.get("display_name") or list(value.values())
    if isinstance(value, list):
        return ", ".join(_flat(v) for v in value)
    return re.sub(r"<[^>]+>", " ", str(value)).strip()


def _place(location: str, mode: str) -> str:
    """'Hyderabad, India | India' and 'office' become 'Hyderabad, India (on-site)'."""
    parts = list(dict.fromkeys(p.strip() for p in location.split("|") if p.strip()))
    parts = [p for p in parts if not any(p != other and p in other for other in parts)]
    mode = {"office": "on-site", "onsite": "on-site"}.get(mode.strip().lower(), mode.strip().lower())
    return (" / ".join(parts) + (f" ({mode})" if mode else "")).strip()[:100]


def _from_text(text: str) -> list[Job]:
    """The portal's own format, and similar ones:

    1. **AI Engineer** at Acme
       Experience: 2-5 yrs | Location: Pune, India | India | Skills: Python, RAG
       Apply: https://alumnx.com/jobs/57937cd2
    """
    jobs = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:\d+[.)]|#+)\s+\S)", text):
        link = re.search(r"https?://[^\s<>()\[\]\"']+", block)
        if not link:
            continue
        found = dict.fromkeys(_FIELDS, "")
        # A "|" starts a new field only when a "Name:" follows; places contain it too.
        for part in re.split(r"\n|\s\|\s(?=[A-Z][A-Za-z ]{1,24}:)", block):
            if pair := re.match(r"\W*([A-Za-z ]{2,25}?)\W*:\s*(.+)$", part.strip()):
                key = pair.group(1).strip().lower().replace(" ", "_")
                for name, options in _FIELDS.items():
                    if key in options and not found[name]:
                        found[name] = pair.group(2).strip(" *")
        heading = re.search(r"\*\*(.+?)\*\*(?:\s+at\s+(.+))?", block)
        markdown = re.search(r"\[([^\]]+)\]\(http", block)
        if not found["title"]:
            first = next((line for line in block.splitlines() if re.search(r"[A-Za-z]{3}", line)), "")
            found["title"] = (markdown or heading).group(1) if markdown or heading else re.sub(r"https?://\S+", "", first)
        if heading and heading.group(2) and not found["company"]:
            found["company"] = heading.group(2).strip()
        title = re.sub(r"^\W*\d*[.)]?\s*", "", found["title"]).strip(" *#:-–|[]")
        if title:
            jobs.append(Job(title=title[:150], link=link.group(0).rstrip(".,;"), company=found["company"][:100],
                            location=_place(found["location"], found["mode"]), experience=found["experience"][:60],
                            description=found["description"][:6000],
                            skills=[s.strip() for s in found["skills"].split(",") if s.strip()][:30]))
    return jobs
