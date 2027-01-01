"""Connects the agent to the database: load context, run the turn, save the result."""
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import agent, kb, labeller, resume, retrieval
from .config import settings
from .db import (AiEvaluation, Conversation, Memory, Message, MissingAnswer, ModelCall, ResumeProfile, SessionLocal,
                 User, now)
from .gemini import CallRecord, Gemini, ModelUnavailable, with_backup
from .jobs_client import JobsPortal

log = logging.getLogger(__name__)
portal = JobsPortal()

HISTORY_MESSAGES = 20
RESUME_TITLE = "Jobs for my resume"
UNAVAILABLE = "The assistant can't answer right now. Please try again in a minute."


def _ledger(user_id: str | None, conversation_id: str | None, query_id: int):
    """A recorder that saves each model call at once, so failed turns are still counted."""
    def record(call: CallRecord) -> None:
        with SessionLocal() as db:
            db.add(ModelCall(user_id=user_id, conversation_id=conversation_id, query_id=query_id, **vars(call)))
            db.commit()
    return record


def prepare() -> None:
    """At start-up: make sure the Knowledge Base can be searched. If Gemini is down, the first question tries again."""
    try:
        retrieval.build_index(Gemini(_ledger(None, None, 0)))
    except ModelUnavailable as exc:
        log.warning("%s. The Knowledge Base is not indexed yet.", exc)


def day_start() -> datetime:
    return datetime.now(agent.IST).replace(hour=0, minute=0, second=0, microsecond=0)


def check_limits(db: Session, user: User) -> None:
    spending = select(func.coalesce(func.sum(ModelCall.cost_usd), 0))
    if db.scalar(spending) >= settings.total_budget_usd:
        raise HTTPException(429, "The assistant has used up its budget and can't answer for now. Please message the team on "
                                 "WhatsApp at +91 99490 14298.")
    if db.scalar(spending.where(ModelCall.created_at >= day_start())) >= settings.daily_budget_usd:
        raise HTTPException(429, "The assistant has reached its daily limit. Please come back tomorrow, or message the "
                                 "team on WhatsApp at +91 99490 14298.")

    def queries_since(moment: datetime) -> int:
        return db.scalar(select(func.count(ModelCall.query_id.distinct()))
                         .where(ModelCall.user_id == user.id, ModelCall.created_at >= moment))
    if queries_since(now() - timedelta(minutes=1)) >= settings.messages_per_minute:
        raise HTTPException(429, "That's a lot of messages at once. Please wait a minute and try again.")
    if queries_since(day_start()) >= settings.messages_per_day:
        raise HTTPException(429, "You've reached today's message limit. Please come back tomorrow.")


def _for_model(message: Message) -> tuple[str, str]:
    """A stored message as the model should see it, including any job cards it showed."""
    text = message.content[:2000]
    if jobs := message.extras.get("jobs"):
        shown = "\n".join(f"{i}. {j['title']} at {j.get('company') or 'unnamed company'} - {j['link']}"
                          + (f" - missing skills: {', '.join(j['missing'])}" if j.get("missing") else "")
                          for i, j in enumerate(jobs, start=1))
        text += f"\n(Job cards shown to the user:\n{shown})"
    return message.role, text


def answer(db: Session, user: User, conversation: Conversation, text: str,
           resume_file: tuple[str, str] | None = None,
           on_step: Callable[[str], None] = lambda step: None) -> tuple[Message, Message]:
    """Answer one message. resume_file is (file name, extracted text) when a resume was attached."""
    past = list(db.scalars(select(Message).where(Message.conversation_id == conversation.id)
                           .order_by(Message.id.desc()).limit(HISTORY_MESSAGES)))[::-1]
    question = Message(conversation_id=conversation.id, role="user", content=text,
                       extras={"file": resume_file[0]} if resume_file else {})
    db.add(question)
    if not past:
        conversation.title = RESUME_TITLE if resume_file else make_title(text)
    db.commit()  # also frees the connection while the model is working

    try:
        gemini = Gemini(_ledger(user.id, conversation.id, question.id))
        profile_row = db.get(ResumeProfile, user.id)
        profile = profile_row.profile if profile_row else None
        not_a_resume = False
        if resume_file:
            on_step("Reading your resume")
            read = with_backup(lambda model: resume.build_profile(gemini, resume_file[1], model), settings.small_model)
            not_a_resume = not read.is_resume
            if read.is_resume:
                profile = read.model_dump(exclude={"is_resume"})
                db.merge(ResumeProfile(user_id=user.id, profile=profile, updated_at=now()))
        memories = list(db.scalars(select(Memory.fact).where(Memory.user_id == user.id).order_by(Memory.id)))
        db.commit()

        if not_a_resume:
            result = agent.Reply(text="That file doesn't look like a resume, so I haven't saved anything from it. "
                                      "Please send your resume as a PDF or Word (.docx) file.")
        else:
            prompt = f"[The user attached a resume; its profile is above.]\n{text}" if resume_file else text
            turn = agent.Turn(message=prompt, history=[_for_model(m) for m in past], memories=memories, profile=profile,
                              resume_just_uploaded=bool(resume_file), on_step=on_step)
            result = with_backup(lambda model: agent.run_turn(turn, gemini, portal, model), settings.chat_model)
    except Exception as exc:
        db.rollback()
        db.delete(question)  # the app keeps the text on screen and offers a retry
        if not past:
            conversation.title = "New chat"
        db.commit()
        if not isinstance(exc, ModelUnavailable):
            raise
        log.warning("Turn failed: %s", exc)
        raise HTTPException(503, UNAVAILABLE) from exc

    extras = {"sections": result.sections, "jobs": result.jobs, "jobs_checked": result.jobs_checked if result.jobs else 0,
              "ask_team": kb.whatsapp_link(text[:300]) if result.missing else ""}
    message = Message(conversation_id=conversation.id, role="assistant", content=result.text, query_id=question.id,
                      extras={k: v for k, v in extras.items() if v})
    db.add(message)
    db.add_all(Memory(user_id=user.id, fact=fact) for fact in result.new_memories)
    db.add_all(MissingAnswer(conversation_id=conversation.id, question=text[:300], topic=topic) for topic in result.missing)
    conversation.updated_at = now()
    db.commit()
    return question, message


def make_title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= 48 else line[:47].rsplit(" ", 1)[0] + "…"


def evaluate(user_id: str, conversation_id: str, query_id: int, reply_id: int) -> None:
    """Runs after the reply is sent, so the user never waits for it."""
    with SessionLocal() as db:
        messages = list(db.scalars(select(Message).where(Message.conversation_id == conversation_id,
                                                         Message.id <= reply_id).order_by(Message.id.desc()).limit(8)))[::-1]
    by_id = {m.id: m for m in messages}
    if query_id not in by_id or reply_id not in by_id:
        return  # deleted in the meantime
    history = [(m.role, m.content) for m in messages if m.id not in (query_id, reply_id)]
    try:
        gemini = Gemini(_ledger(user_id, conversation_id, query_id))
        result = with_backup(lambda model: labeller.label(gemini, history, by_id[query_id].content,
                                                          by_id[reply_id].content, model), settings.small_model)
        with SessionLocal() as db:
            db.merge(AiEvaluation(message_id=reply_id, conversation_id=conversation_id, category=result.category.value,
                                  sentiment=result.sentiment.value, reason=result.reason[:300]))
            db.commit()
    except Exception as exc:  # a missing label must never affect the chat
        log.warning("Labelling failed: %s", type(exc).__name__)
