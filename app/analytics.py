"""Numbers for the dashboard and for the usage panels in the chat.

Rows are added up in Python, which keeps one code path for Postgres and SQLite.
That is fine for tens of thousands of messages; beyond that, move the sums to SQL.
"""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import curriculum
from .agent import IST
from .db import AiEvaluation, Conversation, HumanFeedback, Message, MissingAnswer, ModelCall, User

RATINGS = ("happy", "neutral", "not_happy")
STAGES = {"chat": "Reply", "chat_after_tool": "Reply after using a tool", "chat_fix": "Correction after source check",
          "search": "Finding passages", "index": "Preparing the Knowledge Base",
          "resume_profile": "Reading a resume", "labelling": "Question type and sentiment"}


def totals(calls: list[ModelCall]) -> dict:
    out = {k: sum(getattr(c, k) for c in calls)
           for k in ("input_tokens", "cached_tokens", "output_tokens", "thinking_tokens")}
    out["total_tokens"] = out["input_tokens"] + out["output_tokens"] + out["thinking_tokens"]
    out["cost_usd"] = round(sum(c.cost_usd for c in calls), 6)
    out["calls"] = len(calls)
    return out


def by_stage(calls: list[ModelCall]) -> list[dict]:
    groups: dict[tuple[str, str], list[ModelCall]] = defaultdict(list)
    for call in calls:
        groups[call.stage, call.model].append(call)
    rows = [{"stage": STAGES.get(stage, stage), "model": model, **totals(group)}
            for (stage, model), group in groups.items()]
    return sorted(rows, key=lambda r: -r["cost_usd"])


def conversation_usage(db: Session, conversation_id: str) -> dict:
    """Tokens and cost for a whole chat, and for each question in it."""
    calls = list(db.scalars(select(ModelCall).where(ModelCall.conversation_id == conversation_id).order_by(ModelCall.id)))
    questions = {m.id: m.content for m in db.scalars(
        select(Message).where(Message.conversation_id == conversation_id, Message.role == "user"))}
    grouped: dict[int, list[ModelCall]] = defaultdict(list)
    for call in calls:
        grouped[call.query_id].append(call)
    return {
        "total": totals(calls), "stages": by_stage(calls),
        "queries": [{"query_id": q, "question": questions.get(q, "(message not sent)")[:120],
                     "total": totals(group), "stages": by_stage(group)} for q, group in grouped.items()],
    }


def _satisfaction(human: list[HumanFeedback], ai: list[AiEvaluation]) -> dict | None:
    """One rating per chat. What the person said always wins; the source is always named."""
    if human:
        return {"rating": max(human, key=lambda f: f.created_at).rating, "source": "human"}
    if ai:
        return {"rating": max(ai, key=lambda e: e.message_id).sentiment, "source": "ai"}
    return None


def dashboard(db: Session, days: int | None) -> dict:
    today = datetime.now(IST).date()
    since = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), IST) if days else None

    def rows(model):
        query = select(model)
        return list(db.scalars(query.where(model.created_at >= since) if since else query))

    calls, messages = rows(ModelCall), rows(Message)
    questions = [m for m in messages if m.role == "user"]
    # A deleted chat takes its messages with it but not its cost, so its questions are counted from the ledger.
    deleted = {c.query_id: c.created_at for c in calls if c.query_id and c.conversation_id is None}
    asked = len(questions) + len(deleted)
    replies = {m.id for m in messages if m.role == "assistant"}
    human = {f.message_id: f for f in db.scalars(select(HumanFeedback)) if f.message_id in replies}
    ai = {e.message_id: e for e in db.scalars(select(AiEvaluation)) if e.message_id in replies}
    both = [i for i in human if i in ai]

    per_day: dict = defaultdict(lambda: {"questions": 0, "cost_usd": 0.0, "tokens": 0})
    for moment in [*(m.created_at for m in questions), *deleted.values()]:
        per_day[moment.astimezone(IST).date()]["questions"] += 1
    for c in calls:
        day = per_day[c.created_at.astimezone(IST).date()]
        day["cost_usd"] += c.cost_usd
        day["tokens"] += c.input_tokens + c.output_tokens + c.thinking_tokens
    first = since.date() if since else min(per_day, default=today)
    span = [first + timedelta(days=i) for i in range((today - first).days + 1)]

    waits: dict[int, int] = defaultdict(int)
    for c in calls:
        if c.stage not in ("labelling", "index"):  # run after the reply or at start-up, so nobody waits for them
            waits[c.query_id] += c.latency_ms

    categories: dict[str, Counter] = defaultdict(Counter)
    for e in ai.values():
        categories[e.category][e.sentiment] += 1

    missing = rows(MissingAnswer)
    answering = totals([c for c in calls if c.query_id])  # without preparing the Knowledge Base, which happens once
    return {
        "totals": {
            **totals(calls), "questions": asked, "deleted_questions": len(deleted),
            "conversations": len({m.conversation_id for m in messages}),
            "cost_per_question": round(answering["cost_usd"] / asked, 6) if asked else 0,
            "tokens_per_question": round(answering["total_tokens"] / asked) if asked else 0,
            "median_wait_ms": int(median(waits.values())) if waits else 0,
            "not_answered": len(missing),
            "corrected": len({c.query_id for c in calls if c.stage == "chat_fix"}),
        },
        "daily": [{"date": d.isoformat(), **{k: round(v, 6) for k, v in per_day[d].items()}} for d in span],
        "categories": sorted(({"name": n, "count": c.total(), **{r: c[r] for r in RATINGS}}
                              for n, c in categories.items()), key=lambda x: -x["count"]),
        "satisfaction": {
            "human": {r: sum(f.rating == r for f in human.values()) for r in RATINGS},
            "ai": {r: sum(e.sentiment == r for i, e in ai.items() if i not in human) for r in RATINGS},
            "rated_by_both": len(both),
            "agree": sum(human[i].rating == ai[i].sentiment for i in both),
        },
        "stages": by_stage(calls),
        "missing": _missing(missing),
        "skill_gaps": _skill_gaps(messages, dict(db.execute(select(Conversation.id, Conversation.user_id)).all())),
        "conversations": _conversations(db, messages, calls, human, ai),
    }


def _missing(rows: list[MissingAnswer]) -> list[dict]:
    """Unanswered questions grouped by topic, most asked first, so the team knows what to write next."""
    groups: dict[tuple[bool, str], list[MissingAnswer]] = defaultdict(list)
    for row in sorted(rows, key=lambda m: -m.id):
        groups[row.resolved, row.topic.strip().lower()].append(row)
    out = [{"ids": [m.id for m in group], "topic": group[0].topic, "question": group[0].question, "count": len(group),
            "resolved": resolved, "created_at": group[0].created_at.isoformat()} for (resolved, _), group in groups.items()]
    return sorted(out, key=lambda g: (g["resolved"], -g["count"]))


def _skill_gaps(messages: list[Message], owners: dict[str, str]) -> dict:
    """What matched jobs ask for that the people they were matched to don't have, and whether Alumnx teaches it."""
    people: dict[str, set] = defaultdict(set)
    jobs: dict[str, set] = defaultdict(set)
    everyone = set()
    for m in messages:
        for job in m.extras.get("jobs", []):
            if "score" in job:  # ranked against a resume
                everyone.add(owners[m.conversation_id])
                for skill in job["missing"]:
                    people[skill].add(owners[m.conversation_id])
                    jobs[skill].add(job["link"])
    rows = [{"skill": s, "people": len(people[s]), "jobs": len(jobs[s]), "week": curriculum.weeks().get(s)} for s in jobs]
    return {"people": len(everyone), "skills": sorted(rows, key=lambda r: (-r["people"], -r["jobs"], r["skill"]))[:10]}


def _conversations(db: Session, messages, calls, human, ai) -> list[dict]:
    grouped: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for name, items in (("messages", messages), ("calls", calls), ("human", human.values()), ("ai", ai.values())):
        for item in items:
            if item.conversation_id:
                grouped[item.conversation_id][name].append(item)
    out = []
    for conversation, username, password in db.execute(
            select(Conversation, User.username, User.password_hash).join(User, User.id == Conversation.user_id)
            .where(Conversation.id.in_(list(grouped))).order_by(Conversation.updated_at.desc()).limit(100)):
        g = grouped[conversation.id]
        topics = Counter(e.category for e in g["ai"])
        out.append({
            "id": conversation.id, "title": conversation.title, "user": username if password else "Guest",
            "updated_at": conversation.updated_at.isoformat(), "messages": len(g["messages"]),
            "topic": topics.most_common(1)[0][0] if topics else None,
            "satisfaction": _satisfaction(g["human"], g["ai"]), "tokens": totals(g["calls"])["total_tokens"],
            "cost_usd": totals(g["calls"])["cost_usd"],
        })
    return out
