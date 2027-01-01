"""What a visitor without the admin login sees on the dashboard: every number, and chats without names or contact details.

Everything the dashboard sends to visitors passes through here. A name typed inside a message can't be found reliably,
so the notice at the top of every chat says that chats are public.
"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import kb
from .chat import RESUME_TITLE, make_title
from .db import Conversation, Message, MissingAnswer, User
from .resume import redact

# When the notice in the chat began to say that chats are public. Older chats stay closed, because nobody was told.
SINCE = datetime(2027, 1, 1, 13, 30, tzinfo=timezone.utc)
DEMO = "demo-"  # test accounts, whose chats and names can always be shown. Nobody can register such a name.


def is_open(conversation: Conversation, username: str | None) -> bool:
    return conversation.created_at >= SINCE or (username or "").startswith(DEMO)


def dashboard(db: Session, data: dict) -> dict:
    """The same numbers as the team sees, with the text that people typed cleaned or left out."""
    people = {c.id: (c, name, password) for c, name, password in db.execute(
        select(Conversation, User.username, User.password_hash).join(User, User.id == Conversation.user_id))}
    open_ids = {i for i, (c, name, _) in people.items() if is_open(c, name)}
    first = {m.conversation_id: m.content for m in db.scalars(
        select(Message).where(Message.role == "user", Message.conversation_id.in_(open_ids)).order_by(Message.id.desc()))}

    chats = []
    for row in data["conversations"]:
        conversation, name, password = people[row["id"]]
        can_open = row["id"] in open_ids
        shown = name if (name or "").startswith(DEMO) else "Member" if password else "Guest"
        chats.append({**row, "user": shown, "open": can_open,
                      "title": _title(conversation, first.get(row["id"], "")) if can_open else "Private chat"})

    asked = {m.id: m for m in db.scalars(select(MissingAnswer))}
    missing = []
    for group in data["missing"]:
        rows = [asked[i] for i in group["ids"] if i in asked and asked[i].conversation_id in open_ids]
        topic, question = _unanswered(rows[0]) if rows else ("Asked in a private chat", "")
        missing.append({**group, "topic": topic, "question": question})
    return {**data, "conversations": chats, "missing": missing}


def transcript(conversation: Conversation, data: dict) -> dict:
    questions = {m["id"]: redact(m["content"]) for m in data["messages"] if m["role"] == "user"}
    messages = []
    for m in data["messages"]:
        m = {**m, "content": questions.get(m["id"], m["content"])}
        if "file" in m:
            m["file"] = "Resume"  # file names often hold the person's name
        if "ask_team" in m:
            m["ask_team"] = kb.whatsapp_link(questions.get(m["query_id"], "")[:300])
        if m.get("ai"):
            m["ai"] = {**m["ai"], "reason": redact(m["ai"]["reason"])}
        messages.append(m)
    queries = [{**q, "question": questions.get(q["query_id"], "(message not sent)")[:120]} for q in data["usage"]["queries"]]
    return {"title": _title(conversation, next(iter(questions.values()), "")), "messages": messages,
            "usage": {**data["usage"], "queries": queries}}


def _title(conversation: Conversation, first_message: str) -> str:
    """Made again from the whole cleaned message: a stored title can end in the middle of a phone number."""
    return conversation.title if conversation.title == RESUME_TITLE else make_title(redact(first_message))


def _unanswered(row: MissingAnswer) -> tuple[str, str]:
    question = redact(row.question)
    if len(row.question) >= 300:  # cut when it was stored, perhaps in the middle of an email address
        question = redact(row.question[:-20].rsplit(" ", 1)[0]) + "…"
    copied = row.topic.lower() == row.question[:60].lower()  # no topic from the model, so it is the question itself
    return question[:60] if copied else redact(row.topic), question
