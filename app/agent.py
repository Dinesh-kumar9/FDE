"""The agent: one model, four tools, one loop, one check before replying.

run_turn takes everything it needs and returns everything it decided. It never
touches the database, so tests and the evaluation script use the same code path
as the live app.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import kb, matching, prompts, source_check
from .config import settings
from .gemini import Gemini, ModelReply
from .jobs_client import JobsPortal, JobsPortalError

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
MAX_STEPS = 4
FALLBACK = ("I couldn't confirm some details for that answer, so I'd rather not guess. The Alumnx team can help on "
            "WhatsApp at +91 99490 14298 or at support@alumnx.com.")


@dataclass
class Turn:
    message: str
    history: list[tuple[str, str]] = field(default_factory=list)  # (role, text), oldest first
    memories: list[str] = field(default_factory=list)
    profile: dict | None = None
    resume_just_uploaded: bool = False


@dataclass
class Reply:
    text: str = ""
    sections: list[dict] = field(default_factory=list)   # Knowledge Base sections used
    jobs: list[dict] = field(default_factory=list)       # cards to show
    new_memories: list[str] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)    # questions the Knowledge Base can't answer
    corrected: bool = False                              # the source check caught something


def run_turn(turn: Turn, gemini: Gemini, portal: JobsPortal, model: str = "") -> Reply:
    model = model or settings.chat_model
    reply = Reply()
    steps = [_text_step(role, text) for role, text in turn.history]
    steps.append(_text_step("user", _with_context(turn)))
    # What the reply may quote: the Knowledge Base, this chat, and what the tools return.
    sources = [kb.text(), _today(), turn.message, *(text for _, text in turn.history), *turn.memories]

    draft = ""
    for step in range(MAX_STEPS):
        choice = None
        if step == 0 and turn.resume_just_uploaded:
            choice = {"allowed_tools": {"mode": "any", "tools": ["match_resume"]}}
        elif step == MAX_STEPS - 1:
            choice = "none"  # stop using tools and answer
        result = _ask(gemini, model, steps, "chat" if step == 0 else "chat_after_tool", choice)
        steps.extend(result.steps)
        if not result.tool_calls:
            draft = result.text
            break
        for call in result.tool_calls:
            output = _use_tool(call["name"], call["arguments"], turn, reply, portal)
            text = json.dumps(output, ensure_ascii=False)
            sources.append(text)
            steps.append({"type": "function_result", "name": call["name"], "call_id": call["id"],
                          "result": [{"type": "text", "text": text}]})

    text, reply.sections = _split_sections(draft)
    known = "\n".join(sources)
    if text and (problems := source_check.unsupported(text, known)):
        log.info("Source check caught %d unsupported fact(s)", len(problems))
        reply.corrected = True
        steps.append(_text_step("user", (
            "[Automatic check, not from the user] These details are not in the Knowledge Base, the chat or the tool "
            f"results: {'; '.join(problems)}. Rewrite your last reply for the user with the correct details from the "
            "sources, or without them. Do not mention this check.")))
        text, reply.sections = _split_sections(_ask(gemini, model, steps, "chat_fix", "none").text)
        if source_check.unsupported(text, known):
            text = ""
    if not text:
        text, reply.sections = FALLBACK, []
        if not reply.missing:
            reply.missing.append({"question": turn.message[:300], "topic": "Answer not confirmed"})
    reply.text = text
    return reply


def _ask(gemini: Gemini, model: str, steps: list[dict], stage: str, tool_choice) -> ModelReply:
    return gemini.run(stage=stage, model=model, system=prompts.agent_system(), tools=prompts.TOOLS,
                      input=steps, tool_choice=tool_choice, thinking=settings.chat_thinking)


def _text_step(role: str, text: str) -> dict:
    return {"type": "user_input" if role == "user" else "model_output", "content": [{"type": "text", "text": text}]}


def _today() -> str:
    today = datetime.now(IST)
    return f"{today:%A}, {today.day} {today:%B %Y}"


def _with_context(turn: Turn) -> str:
    parts = [f"<today>{_today()} (India)</today>"]
    if turn.memories:
        parts.append("<memory>\n" + "\n".join(f"- {m}" for m in turn.memories) + "\n</memory>")
    if turn.profile:
        parts.append(f"<resume_profile>{json.dumps(turn.profile, ensure_ascii=False)}</resume_profile>")
    parts.append(turn.message)
    return "\n".join(parts)


def _split_sections(draft: str) -> tuple[str, list[dict]]:
    """Separate the reply from its [[KB: ...]] line, keeping only sections that exist."""
    titles = kb.sections()
    numbers = [n for group in re.findall(r"\[\[KB:([^\]]*)\]\]", draft) for n in re.findall(r"\d(?:\.\d)?", group)]
    text = re.sub(r"\s*\[\[KB:[^\]]*\]\]\s*", "\n", draft).strip()
    return text, [{"number": n, "title": titles[n]} for n in dict.fromkeys(numbers) if n in titles]


# ---- Tools ----

def _use_tool(name: str, args: dict, turn: Turn, reply: Reply, portal: JobsPortal) -> dict:
    try:
        if name == "search_jobs":
            return _search_jobs(str(args.get("keyword", "")).strip()[:80], str(args.get("location") or "")[:60],
                                turn, reply, portal)
        if name == "match_resume":
            return _match_resume(str(args.get("target_role") or "")[:80], str(args.get("location") or "")[:60],
                                 turn, reply, portal)
    except JobsPortalError as exc:
        log.warning("Jobs portal problem: %s", exc)
        return {"error": "The jobs portal can't be reached right now. Tell the user, and suggest trying again in a "
                         "few minutes or browsing alumnx.com/jobs."}
    if name == "remember" and (fact := str(args.get("fact", "")).strip()[:200]):
        if fact.lower() not in {m.lower() for m in turn.memories + reply.new_memories}:
            reply.new_memories.append(fact)
        return {"saved": True}
    if name == "flag_missing_info" and (question := str(args.get("question", "")).strip()[:300]):
        reply.missing.append({"question": question, "topic": str(args.get("topic") or "Other").strip()[:60]})
        return {"logged": True, "next": "Tell the user you don't have this and give the team's contact details."}
    return {"error": "Unknown tool or missing input."}


def _search_jobs(keyword: str, location: str, turn: Turn, reply: Reply, portal: JobsPortal) -> dict:
    if not keyword:
        return {"error": "A keyword is needed."}
    found, used = portal.by_keyword(keyword, turn.profile)
    found = matching.unique(found)
    if turn.profile:
        ranked = [matching.score_job(job, turn.profile, keyword, location) for job in found]
        cards = [m.as_dict() for m in sorted(ranked, key=lambda m: -m.score)[:5]]
    else:
        cards = [{"title": j.title, "link": j.link, "company": j.company, "location": j.location,
                  "experience": j.experience}
                 for j in sorted(found, key=lambda j: bool(location) and not matching.place_fits(location, j.location))[:5]]
    result = _show(cards, reply, total=len(found))
    notes = []
    if used != keyword:
        notes.append(f"No listing contains the exact phrase '{keyword}', so these are for '{used}'.")
    if location and not any(matching.place_fits(location, j.location) for j in found):
        notes.append(f"None of them name {location} or are remote.")
    if notes and cards:
        result["tell_the_user"] = " ".join(notes)
    return result


def _match_resume(role: str, location: str, turn: Turn, reply: Reply, portal: JobsPortal) -> dict:
    if not turn.profile:
        return {"error": "No resume on file. Ask the user to attach one with the paperclip button (PDF or Word)."}
    keywords = ([role] if role else turn.profile["search_keywords"]) + ([location] if location else [])
    found = matching.unique(portal.for_profile(turn.profile, keywords))
    cards = [m.as_dict() for m in matching.rank(found, turn.profile, role, location)]
    return _show(cards, reply, total=len(found))


def _show(cards: list[dict], reply: Reply, total: int) -> dict:
    known = {c["link"] for c in reply.jobs}
    reply.jobs = (reply.jobs + [c for c in cards if c["link"] not in known])[:8]
    if not cards:
        return {"jobs": [], "jobs_checked": total, "next": "Say no suitable jobs were found and suggest another keyword."}
    return {"jobs_checked": total, "jobs": [{k: v for k, v in c.items() if k != "link"} for c in cards]}
