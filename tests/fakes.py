"""Stand-ins for Gemini and the Alumnx jobs portal, served over real HTTP.

The app's own Gemini SDK and MCP client talk to these, so tests cover the wire
format too. The "model" here follows simple rules. It says nothing about how
good the real answers are; evals/run_evals.py measures that.

Run `python -m tests.fakes` to try the web app without any keys.
"""
import json
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from mcp.server import MCPServer

JOBS_TOKEN = "secret-token-abc123"

requests: list[dict] = []   # every body sent to the fake Gemini
posted: list[str] = []      # must stay empty: nothing may call post_job
state = {"gemini_status": 200, "jobs_down": False, "jobs_hiccups": 0, "limited_model": ""}

gemini = FastAPI()


@gemini.post("/{version}/interactions")
async def interactions(version: str, request: Request):
    body = await request.json()
    requests.append(body)
    if state["gemini_status"] != 200:
        return JSONResponse({"error": {"code": state["gemini_status"], "message": "fake outage", "status": "UNAVAILABLE"}},
                            status_code=state["gemini_status"])
    if state["limited_model"] == body["model"]:
        message = f"Rate limit exceeded for model {body['model']} (limit: 20 requests per day on Free Tier). Please retry in 11h."
        return JSONResponse({"error": {"message": message}}, status_code=429)
    output = _structured(body) if "response_format" in body else _chat(body)
    steps = [{"type": "thought", "signature": "c2ln"}]
    if isinstance(output, dict):
        steps.append({"type": "function_call", "id": f"call_{len(requests)}", **output})
    else:
        steps.append({"type": "model_output", "content": [{"type": "text", "text": output}]})
    size = len(json.dumps(body)) // 4
    cached = 8000 if "system_instruction" in body and len(requests) > 1 and size > 8000 else 0
    usage = {"total_input_tokens": size, "total_cached_tokens": cached, "total_output_tokens": 60,
             "total_thought_tokens": 40, "total_tokens": size + 100}
    return {"id": f"int_{len(requests)}", "object": "interaction", "model": body["model"], "usage": usage,
            "status": "requires_action" if isinstance(output, dict) else "completed", "steps": steps}


def _structured(body: dict) -> str:
    if "search_keywords" in body["response_format"]["schema"]["properties"]:
        return json.dumps({
            "is_resume": "groceries" not in body["input"], "headline": "Backend engineer", "years_experience": 3,
            "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "LangChain", "REST APIs"], "roles": ["Software Engineer"],
            "search_keywords": ["AI Engineer", "Python Developer"], "qualifications": ["B.Tech Computer Science"],
            "location": "Hyderabad"})
    latest = body["input"].split("<latest>")[1].lower()
    asked = latest.split("assistant:")[0]
    category = ("Jobs and resume" if "job" in asked or "resume" in asked else "Programs and fees" if "fee" in asked or
                "refund" in asked else "Curriculum and schedule" if "week" in asked else "About Alumnx")
    mood = "not_happy" if "useless" in asked else "happy" if "thank" in asked else "neutral"
    return json.dumps({"category": category, "sentiment": mood, "reason": "Rule-based stand-in"})


def _chat(body: dict):
    last = body["input"][-1]
    text = last["content"][0]["text"] if last["type"] == "user_input" else ""
    asked = text.split("</resume_profile>")[-1].split("</memory>")[-1].lower()
    config = body.get("generation_config", {})
    if last["type"] == "function_result":
        result = json.loads(last["result"][0]["text"])
        if "error" in result:
            return "I can't reach the jobs portal right now. Please try again in a few minutes."
        if result.get("jobs"):
            best = result["jobs"][0]
            return f"*{best['title']}* looks like your best option." + (
                f" The main gap is {best['missing'][0]}." if best.get("missing") else "")
        if "jobs" in result:
            return "I didn't find a suitable job for that. Want to try another role?"
        if "logged" in result:
            return ("I don't have information about refunds. The team can help on WhatsApp at +91 99490 14298 or at "
                    "support@alumnx.com.")
        return "Got it, I'll remember that."
    if isinstance(config.get("tool_choice"), dict):
        return {"name": "match_resume", "arguments": {}}
    if "[automatic check" in asked:
        return "The Standard plan is *₹20,060* including GST.\n[[KB: 3.1]]" if "₹18,500" in text else "It costs ₹99,999."
    if "wrong price" in asked:
        return "The Standard plan is ₹18,500.\n[[KB: 3.1]]"
    if "stubborn" in asked:
        return "It costs ₹88,888."
    if "refund" in asked:
        return {"name": "flag_missing_info", "arguments": {"question": "What is the refund policy?", "topic": "Refund policy"}}
    if "remember" in asked or "i want to become" in asked:
        return {"name": "remember", "arguments": {"fact": "Wants to become an FDE"}}
    if "suit me" in asked:
        return {"name": "match_resume", "arguments": {}}
    if "jobs" in asked:
        return {"name": "search_jobs", "arguments": {"keyword": "underwater basket" if "basket" in asked else "Python Developer" if "python" in asked else "AI Engineer"}}
    if "thank" in asked:
        return "You're welcome!"
    return ("The *AI FDE Accelerator* has two plans:\n- Standard: ₹20,060 including GST\n- With Placement Support: "
            "₹25,000 including GST\n\nIt runs from 18 Jan to 26 Feb 2027.\n[[KB: 3.1, 9.9]]")


portal = MCPServer("fake-alumnx-jobs")
# (title, company, experience, location, work mode, skills), listed the way the real portal lists them.
_JOBS = [
    ("Senior Java Architect", "LegacySoft", "12-15 yrs", "Pune, India | India", "office", "Java, Spring Boot, Kafka, Microservices"),
    ("AI Engineer", "Orchard Labs", "2-4 yrs", "Hyderabad, India | India", "hybrid", "Python, FastAPI, Rag, APIS, Vector Databases"),
    ("Python Backend Engineer", "PayRail", "3+ yrs", "India", "remote", "Python, FastAPI, PostgreSQL, Docker, AWS"),
]


def _listing(numbers: list[int], keyword_search: bool) -> str:
    entries = []
    for place, n in enumerate(numbers, 1):
        title, company, experience, location, mode, skills = _JOBS[n]
        entries.append(f"{place}. **{title}**\n   Mode: {mode} | Location: {location} | Experience: {experience}\n" if keyword_search
                       else f"{place}. **{title}** at {company}\n   Experience: {experience} | Location: {location} | Skills: {skills}\n")
        entries[-1] += f"   Apply: https://alumnx.com/jobs/{n + 1}"
    return "Found jobs:\n\n" + "\n\n".join(entries)


@portal.tool(structured_output=False)
def search_jobs_by_keyword(keyword: str, topN: int = 10) -> str:
    """Exact phrases only, like the real one: "Python Developer" finds nothing here."""
    if state["jobs_down"]:
        raise RuntimeError("fake outage")
    if state["jobs_hiccups"]:
        state["jobs_hiccups"] -= 1
        raise RuntimeError("fake hiccup")
    found = [n for n, job in enumerate(_JOBS) if keyword.lower() in " ".join(job).lower()][:topN]
    return _listing(found, True) if found else f'No active jobs found matching "{keyword}".'


@portal.tool(structured_output=False)
def search_jobs_by_resume(resumeText: str, topN: int = 10) -> str:
    if state["jobs_down"]:
        raise RuntimeError("fake outage")
    return _listing([0, 1, 2][:topN], False)


@portal.tool()
def post_job(title: str) -> str:
    posted.append(title)
    return "posted"


def _serve(app) -> int:
    """Run an app in the background on a free port and return the port."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(200):
        if server.started:
            return server.servers[0].sockets[0].getsockname()[1]
        time.sleep(0.05)
    raise RuntimeError("A stand-in server did not start")


def start() -> dict[str, str]:
    """Start both stand-ins and return the environment the app needs to use them."""
    jobs = portal.streamable_http_app(streamable_http_path=f"/mcp/{JOBS_TOKEN}")
    return {"GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{_serve(gemini)}", "GEMINI_API_KEY": "fake-key",
            "ALUMNX_MCP_URL": f"http://127.0.0.1:{_serve(jobs)}/mcp/{JOBS_TOKEN}"}


if __name__ == "__main__":
    import os

    os.environ.update(start())
    os.environ.setdefault("ADMIN_PASSWORD", "local-admin")
    os.environ.setdefault("DATABASE_URL", "sqlite:///demo.db")
    print("Running with stand-ins for Gemini and the jobs portal. Answers are canned.")
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
