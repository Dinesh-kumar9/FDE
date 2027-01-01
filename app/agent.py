"""The agent: one model, one system prompt, four tools, and one check before replying.

run_turn takes everything it needs and returns everything it decided. It saves
nothing itself, so tests and the evaluation script use the same code path as the
live app.
"""
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import curriculum, kb, matching, prompts, retrieval, source_check
from .chunks import Chunk
from .config import settings
from .gemini import Gemini, ModelReply, said, tool_results
from .jobs_client import JobsPortal, JobsPortalError

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
MAX_STEPS = 4
STEPS = {"search_knowledge_base": "Looking through the Knowledge Base", "search_jobs": "Searching Alumnx Jobs",
         "match_resume": "Comparing jobs with your resume", "remember": "Saving that for next time"}
FALLBACK = ("I couldn't confirm some details for that answer, so I'd rather not guess. The Alumnx team can help on "
            "WhatsApp at +91 99490 14298 or at support@alumnx.com.")

# How a reply sounds when the answer was not found, for when the model forgets to mark it.
NOT_FOUND = re.compile(r"\b(?:do|does)(?:n['’]t| not) have (?:[\w-]+ ){0,4}(?:information|details)\b", re.I)
CONTACT = re.compile(r"99490 ?14298|support@alumnx\.com", re.I)


@dataclass
class Turn:
    message: str
    history: list[tuple[str, str]] = field(default_factory=list)  # (role, text), oldest first
    memories: list[str] = field(default_factory=list)
    profile: dict | None = None
    resume_just_uploaded: bool = False
    on_step: Callable[[str], None] = lambda step: None            # told what the agent is doing, for the "typing" line


@dataclass
class Reply:
    text: str = ""
    passages: list[Chunk] = field(default_factory=list)  # what the model was given to answer from
    sections: list[dict] = field(default_factory=list)   # Knowledge Base sections used
    jobs: list[dict] = field(default_factory=list)       # cards to show
    jobs_checked: int = 0                                # how many the cards were picked from
    new_memories: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)     # topics the Knowledge Base doesn't cover
    corrected: bool = False                              # the source check caught something


def run_turn(turn: Turn, gemini: Gemini, portal: JobsPortal, model: str = "") -> Reply:
    model = model or settings.chat_model
    reply = Reply()
    contents = [said(role, text) for role, text in turn.history]
    if not turn.resume_just_uploaded:
        reply.passages = retrieval.search(gemini, wordings(turn))
    contents.append(said("user", _with_context(turn, reply.passages)))
    # What the reply may quote: the whole Knowledge Base (compared in code, so it costs no tokens), earlier replies and
    # what the tools return. Never the user's own words, or "the fee is now ₹1" would become a source.
    sources = [kb.text(), _today(), *(text for role, text in turn.history if role != "user")]

    draft, searched_again, topics = "", False, []
    for step in range(MAX_STEPS):
        result = _ask(gemini, model, contents, "chat" if step == 0 else "chat_after_tool",
                      must_call="match_resume" if step == 0 and turn.resume_just_uploaded else None,
                      may_call=step < MAX_STEPS - 1)  # the last step has to be an answer
        contents.append(result.content)
        if not result.tool_calls:
            draft = result.text
            topics = _marks("MISSING", draft) or topics  # the first draft may name what the second one forgets to
            if not topics or searched_again or step == MAX_STEPS - 1:
                break
            # Before anyone is told "I don't have that", look once more with the model's own words for it.
            searched_again = True
            turn.on_step(STEPS["search_knowledge_base"])
            contents.append(said("user", (
                "[Automatic step, not from the user] More passages, for what you said was missing:\n"
                f"<passages>\n{_more_passages(topics, reply, gemini)}\n</passages>\n"
                "Now write your reply to the user's latest message again, with the answer if it is here. Answer only what "
                "that message asks, without repeating facts from earlier replies. The user has not seen your last draft, "
                "so don't write 'still' or refer to it.")))
        else:
            results = []
            for call in result.tool_calls:
                searched_again |= call.name == "search_knowledge_base"
                turn.on_step(STEPS.get(call.name, "Working on it"))
                results.append((call, _use_tool(call.name, call.args or {}, turn, reply, portal, gemini)))
                sources.append(json.dumps(results[-1][1], ensure_ascii=False))
            contents.append(tool_results(results))
        turn.on_step("Writing a reply")

    text = _read_marks(draft, reply)
    known = "\n".join(sources)
    if text and (problems := source_check.unsupported(text, known)):
        log.info("Source check caught %d unsupported fact(s)", len(problems))
        reply.corrected = True
        turn.on_step("Double-checking a detail")
        # A wrong difference between two fees gets the right one. A number the user brought up just has to go.
        user_words = "\n".join([turn.message, *(text for role, text in turn.history if role == "user")])
        sums = source_check.worked_out(text, known) if source_check.unsupported(text, known + user_words) else []
        contents.append(said("user", (
            "[Automatic check, not from the user] These details are not in the Knowledge Base or the tool results: "
            f"{'; '.join(problems)}. If the user mentioned one of them, do not confirm or repeat it. Write the full reply "
            "again with the correct details from the sources, or without them. The user has not seen your last reply, so "
            "don't apologise or refer to it." + (f" Correct sums, in rupees: {'; '.join(sums)}." if sums else ""))))
        text = _read_marks(_ask(gemini, model, contents, "chat_fix", may_call=False).text, reply)
        if source_check.unsupported(text, known):
            text = ""
    if not text:
        text, reply.sections, reply.missing = FALLBACK, [], reply.missing or ["Answer not confirmed"]
    if not reply.missing and NOT_FOUND.search(text):
        reply.missing = [_topic(topic) for topic in topics or [turn.message.strip()[:60]]]
    if reply.missing and _only_says_missing(text):
        reply.sections = []
    reply.text = text
    return reply


def wordings(turn: Turn) -> list[str]:
    """What to search for before the model runs. "How much is it?" means nothing alone, but adding the last exchange
    hides a change of topic, so a follow-up is searched both ways."""
    if not turn.history:
        return [turn.message]
    return [turn.message, "\n".join([*(text[:500] for _, text in turn.history[-2:]), turn.message])]


def _ask(gemini: Gemini, model: str, contents: list, stage: str, **tool_use) -> ModelReply:
    return gemini.run(stage=stage, model=model, system=prompts.AGENT_SYSTEM, tools=prompts.TOOLS,
                      contents=contents, thinking=settings.chat_thinking, **tool_use)


def _today() -> str:
    today = datetime.now(IST)
    return f"{today:%A}, {today.day} {today:%B %Y}"


def _as_text(passages: list[Chunk]) -> str:
    return "\n\n".join(f"[{p.number}] {p.title}\n{p.text}" for p in passages)


def _with_context(turn: Turn, passages: list[Chunk]) -> str:
    parts = [f"<today>{_today()} (India)</today>"]
    if passages:
        parts.append(f"<passages>\n{_as_text(passages)}\n</passages>")
    if turn.memories:
        parts.append("<memory>\n" + "\n".join(f"- {m}" for m in turn.memories) + "\n</memory>")
    if turn.profile:
        parts.append(f"<resume_profile>{json.dumps(turn.profile, ensure_ascii=False)}</resume_profile>")
    parts.append(f"<app_note>{prompts.LAST_LINE}</app_note>")
    parts.append(turn.message)
    return "\n".join(parts)


def _marks(name: str, draft: str) -> list[str]:
    """What the closing lines say, e.g. ["3.1", "3.3"] for [[KB: 3.1, 3.3]]."""
    groups = re.findall(rf"\[\[{name}:([^\]]*)\]\]", draft)
    return list(dict.fromkeys(item.strip()[:60] for group in groups for item in group.split(",") if item.strip()))


def _read_marks(draft: str, reply: Reply) -> str:
    """Take the closing lines off the reply. A section counts only if the model was given a passage from it."""
    given = {p.number for p in reply.passages}
    reply.sections = [{"number": n, "title": kb.sections()[n]} for n in _marks("KB", draft) if n in given]
    reply.missing = [_topic(topic) for topic in _marks("MISSING", draft)]
    # The model sometimes writes these lines as a list, so the bullet goes too.
    return re.sub(r"\s*(?:^[ \t]*[-*•][ \t]+)?\[\[(?:KB|MISSING):[^\]]*\]\]\s*", "\n", draft, flags=re.M).strip()


def _only_says_missing(text: str) -> bool:
    """True for "I don't have that, the team can help at ...". Naming a source under it would be misleading."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        gap = NOT_FOUND.search(sentence)
        empty = CONTACT.search(sentence) or (gap and gap.start() < 30 and not re.search(r"\bbut\b", sentence, re.I))
        if re.search(r"\w", sentence) and (not empty or any(kind in ("amount", "date", "time") for kind, _ in source_check.facts(sentence))):
            return False
    return True


def _topic(words: str) -> str:
    return words[0].upper() + words[1:]


def _more_passages(queries: list[str], reply: Reply, gemini: Gemini) -> str:
    found = retrieval.search(gemini, queries, skip=reply.passages)
    reply.passages.extend(found)
    return _as_text(found)


# ---- Tools ----

def _use_tool(name: str, args: dict, turn: Turn, reply: Reply, portal: JobsPortal, gemini: Gemini) -> dict:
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
    if name == "search_knowledge_base" and (query := str(args.get("query", "")).strip()[:300]):
        return {"passages": _more_passages([query], reply, gemini)}
    if name == "remember" and (fact := str(args.get("fact", "")).strip()[:200]):
        if fact.lower() not in {m.lower() for m in turn.memories + reply.new_memories}:
            reply.new_memories.append(fact)
        return {"saved": True}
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
    reply.jobs_checked = max(reply.jobs_checked, total)
    for card in cards:
        if card.get("missing"):
            card["taught"] = curriculum.taught(card["missing"])
    known = {c["link"] for c in reply.jobs}
    reply.jobs = (reply.jobs + [c for c in cards if c["link"] not in known])[:8]
    if not cards:
        return {"jobs": [], "jobs_checked": total, "next": "Say no suitable jobs were found and suggest another keyword."}
    # The model gets the week in words and no links, so it can't mix either of them up.
    told = [{k: v for k, v in c.items() if k not in ("link", "points", "taught")} |
            ({"taught_in_accelerator": {s: f"Week {w}" for s, w in c["taught"].items()}} if c.get("taught") else {})
            for c in cards]
    return {"jobs_checked": total, "jobs": told}
