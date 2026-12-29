"""Check the Alumnx Jobs connection and how well our code reads its results.

Usage: python scripts/probe_mcp.py [keyword]
Runs one keyword search and one search with a made-up profile, then prints our
ranking. Never calls post_job. Raw results go to probe_output/ (git-ignored).
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, jobs_client, matching  # noqa: E402,F401  (config loads .env)

PROFILE = {"headline": "Backend engineer moving into AI", "years_experience": 3,
           "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "LangChain", "REST APIs"],
           "roles": ["Software Engineer"], "search_keywords": ["AI Engineer", "Python Developer"],
           "qualifications": ["B.Tech Computer Science"], "location": "Hyderabad"}


async def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "AI Engineer"
    try:
        tools = await jobs_client.list_tools()
        print("Connected. Tools on the server:")
        for tool in tools:
            allowed = tool.name in jobs_client.ALLOWED_TOOLS
            print(f"  {tool.name:28} {'allowed' if allowed else 'blocked by our client'}")
        schemas = {t.name: t.input_schema for t in tools}
        searches = [(jobs_client.KEYWORD, keyword), (jobs_client.RESUME, PROFILE)]
        calls = []
        for name, value in searches:
            arguments = jobs_client.tool_arguments(schemas.get(name, {}), value)
            print(f"\n{name} inputs: {json.dumps(schemas.get(name))}")
            if arguments is None:
                print("  We can't fill these inputs yet; tool_arguments needs updating.")
            else:
                calls.append((name, arguments))
        results = await jobs_client.call(calls)
    except jobs_client.JobsPortalError as exc:
        print("Could not use the jobs portal:", exc)
        return 1

    out = ROOT / "probe_output"
    out.mkdir(exist_ok=True)
    jobs = []
    for (name, _), result in zip(calls, results):
        if isinstance(result, jobs_client.JobsPortalError):
            print(f"\n{name} failed: {result}")
            continue
        (out / f"{name}.json").write_text(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
        found = jobs_client.parse_jobs(result)
        jobs += found
        empty = [f for f in ("company", "location", "experience", "description") if found and not any(getattr(j, f) for j in found)]
        print(f"\n{name}: read {len(found)} jobs." + (f" Always empty: {', '.join(empty)}." if empty else ""))
    print("\nOur ranking for the made-up profile:")
    for m in matching.rank(jobs, PROFILE):
        print(f"  {m.score:3}  {m.label:13}  {m.title} | {m.company} | {m.location} | has {', '.join(m.matched) or '-'} | lacks {', '.join(m.missing) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
