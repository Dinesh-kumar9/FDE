"""HTTP API, and the built web app when it is present."""
import json
import logging
import queue
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Cookie, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import analytics, chat, kb, public, resume
from .auth import (COOKIE, admin_user, check_password, current_user, end_session, ensure_admin, get_db, hash_password,
                   optional_user, start_session)
from .config import ROOT, settings
from .db import (AiEvaluation, Conversation, HumanFeedback, Memory, Message, MissingAnswer, ResumeProfile, SessionLocal,
                 User, create_tables)
from .pricing import PRICES

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

Rating = Literal["happy", "neutral", "not_happy"]


@asynccontextmanager
async def lifespan(_: FastAPI):
    for model in (settings.chat_model, settings.small_model, settings.backup_model):
        if model and model not in PRICES:
            raise RuntimeError(f"Add {model} to app/pricing.py first, or its cost would not be tracked.")
    create_tables()
    ensure_admin()
    chat.prepare()
    if settings.secure_cookies and settings.database_url.startswith("sqlite"):
        log.warning("DATABASE_URL is not set: chats will be lost when this server restarts.")
    yield


app = FastAPI(title="Alumnx assistant", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ---- Accounts ----

_attempts: dict[str, deque] = defaultdict(deque)


def limit_attempts(request: Request) -> None:
    """At most 20 sign-in, sign-up or guest requests per address in 10 minutes."""
    recent = _attempts[request.client.host if request.client else "unknown"]
    while recent and recent[0] < time.monotonic() - 600:
        recent.popleft()
    if len(recent) >= 20:
        raise HTTPException(429, "Too many attempts. Please wait a few minutes.")
    recent.append(time.monotonic())


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=60)
    password: str = Field(min_length=8, max_length=128)


def _me(user: User) -> dict:
    return {"username": user.username if user.password_hash else "Guest", "guest": user.password_hash is None,
            "admin": user.role == "admin"}


@app.post("/api/auth/register", dependencies=[Depends(limit_attempts)])
def register(body: Credentials, response: Response, db: Session = Depends(get_db),
             user: User | None = Depends(optional_user)):
    name = body.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._@+-]{3,60}", name):
        raise HTTPException(422, "Use letters, numbers and . _ - @ + in the username, without spaces.")
    if name == settings.admin_username or name.startswith(public.DEMO) or db.scalar(select(User).where(User.username == name)):
        raise HTTPException(409, "That username is taken. Please choose another.")
    if user and user.password_hash is None:  # a guest who signs up keeps their chats
        user.username, user.password_hash = name, hash_password(body.password)
        db.commit()
        return _me(user)
    user = User(username=name, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    start_session(db, response, user)
    return _me(user)


@app.post("/api/auth/login", dependencies=[Depends(limit_attempts)])
def login(body: Credentials, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username.strip().lower()))
    if not check_password(body.password, user.password_hash if user else None) or user is None:
        raise HTTPException(401, "That username and password don't match.")
    start_session(db, response, user)
    return _me(user)


@app.post("/api/auth/guest", dependencies=[Depends(limit_attempts)])
def guest(response: Response, db: Session = Depends(get_db)):
    user = User(username=f"guest-{secrets.token_hex(6)}")
    db.add(user)
    db.commit()
    start_session(db, response, user)
    return _me(user)


@app.post("/api/auth/logout")
def logout(response: Response, session: str | None = Cookie(default=None, alias=COOKIE), db: Session = Depends(get_db)):
    end_session(db, response, session)
    return {"ok": True}


@app.get("/api/me")
def me(user: User | None = Depends(optional_user)):
    return _me(user) if user else None


@app.get("/api/me/data")
def my_data(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Everything the assistant remembers about this person."""
    row = db.get(ResumeProfile, user.id)
    memories = db.scalars(select(Memory).where(Memory.user_id == user.id).order_by(Memory.id))
    return {"memories": [{"id": m.id, "fact": m.fact} for m in memories], "resume": row.profile if row else None}


@app.delete("/api/me/memories/{memory_id}")
def forget(memory_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(delete(Memory).where(Memory.id == memory_id, Memory.user_id == user.id))
    db.commit()
    return {"ok": True}


@app.delete("/api/me/resume")
def delete_resume(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(delete(ResumeProfile).where(ResumeProfile.user_id == user.id))
    db.commit()
    return {"ok": True}


@app.delete("/api/me")
def delete_account(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "admin":
        raise HTTPException(403, "The dashboard account is managed from the server settings.")
    db.execute(delete(User).where(User.id == user.id))  # chats, resume and memories go with it
    db.commit()
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ---- Chats ----

def own_conversation(conversation_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Conversation:
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(404, "That chat doesn't exist.")
    return conversation


def _messages(db: Session, conversation_id: str) -> list[dict]:
    rows = db.execute(select(Message, HumanFeedback.rating)
                      .outerjoin(HumanFeedback, HumanFeedback.message_id == Message.id)
                      .where(Message.conversation_id == conversation_id).order_by(Message.id))
    return [_message(m, rating) for m, rating in rows]


def _message(m: Message, rating: str | None = None) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "query_id": m.query_id, "rating": rating,
            "created_at": m.created_at.isoformat(), **m.extras}


def _conversation(c: Conversation, preview: str = "") -> dict:
    return {"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat(), "preview": preview}


@app.get("/api/conversations")
def list_conversations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Conversation).where(Conversation.user_id == user.id)
                           .order_by(Conversation.updated_at.desc()).limit(100)))
    latest: dict[str, str] = {}
    for conversation_id, content in db.execute(
            select(Message.conversation_id, Message.content).where(Message.conversation_id.in_([c.id for c in rows]))
            .order_by(Message.id)):
        latest[conversation_id] = content[:90]
    return [_conversation(c, latest[c.id]) for c in rows if c.id in latest]


@app.post("/api/conversations")
def new_conversation(user: User = Depends(current_user), db: Session = Depends(get_db)):
    conversation = Conversation(user_id=user.id)
    db.add(conversation)
    db.commit()
    return _conversation(conversation)


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation: Conversation = Depends(own_conversation), db: Session = Depends(get_db)):
    db.execute(delete(Conversation).where(Conversation.id == conversation.id))
    db.commit()
    return {"ok": True}


@app.get("/api/conversations/{conversation_id}/messages")
def read_messages(conversation: Conversation = Depends(own_conversation), db: Session = Depends(get_db)):
    return _messages(db, conversation.id)


@app.get("/api/conversations/{conversation_id}/usage")
def read_usage(conversation: Conversation = Depends(own_conversation), db: Session = Depends(get_db)):
    return analytics.conversation_usage(db, conversation.id)


class NewMessage(BaseModel):
    text: str = Field(min_length=1, max_length=settings.max_message_chars)


def _answer(db: Session, user: User, conversation: Conversation, text: str,
            resume_file: tuple[str, str] | None = None) -> StreamingResponse:
    """Send one JSON object per line: each step the agent takes, then the result or an error.

    The work runs in its own thread, so a reply is still saved if the person closes the page.
    """
    user_id, conversation_id = user.id, conversation.id
    db.close()  # don't hold a connection while the model works
    lines: queue.Queue[dict] = queue.Queue()

    def work() -> None:
        try:
            with SessionLocal() as db:
                conversation = db.get(Conversation, conversation_id)
                question, reply = chat.answer(db, db.get(User, user_id), conversation, text, resume_file,
                                              on_step=lambda step: lines.put({"step": step}))
                ids = question.id, reply.id
                lines.put({"result": {"question": _message(question), "reply": _message(reply),
                                      "conversation": _conversation(conversation, reply.content[:90])}})
        except HTTPException as exc:
            lines.put({"error": exc.detail, "status": exc.status_code})
        except Exception:
            log.exception("Turn failed")
            lines.put({"error": "Something went wrong. Please try again.", "status": 500})
        else:
            chat.evaluate(user_id, conversation_id, *ids)  # after the reply, so nobody waits for it

    threading.Thread(target=work, name="turn", daemon=True).start()
    first = lines.get()
    if "error" in first:
        raise HTTPException(first["status"], first["error"])

    def stream():
        line = first
        while "step" in line:
            yield json.dumps(line) + "\n"
            line = lines.get()
        yield json.dumps(line) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@app.post("/api/conversations/{conversation_id}/messages")
def send_message(body: NewMessage, conversation: Conversation = Depends(own_conversation),
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Please type a message.")
    chat.check_limits(db, user)
    return _answer(db, user, conversation, text)


@app.post("/api/conversations/{conversation_id}/resume")
def send_resume(file: UploadFile = File(), text: str = Form(default="", max_length=settings.max_message_chars),
                conversation: Conversation = Depends(own_conversation), user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    chat.check_limits(db, user)
    name = re.sub(r"[^\w. ()-]", "_", file.filename or "resume")[-80:]
    try:
        content = resume.extract_text(name, file.file.read(settings.max_resume_bytes + 1))
    except resume.ResumeError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _answer(db, user, conversation, text.strip() or "Here is my resume. Which jobs suit me?", (name, content))


class Feedback(BaseModel):
    rating: Rating | None  # None takes the rating back


@app.put("/api/messages/{message_id}/feedback")
def give_feedback(message_id: int, body: Feedback, user: User = Depends(current_user), db: Session = Depends(get_db)):
    message = db.scalar(select(Message).join(Conversation).where(
        Message.id == message_id, Message.role == "assistant", Conversation.user_id == user.id))
    if message is None:
        raise HTTPException(404, "That message doesn't exist.")
    db.execute(delete(HumanFeedback).where(HumanFeedback.message_id == message_id))
    if body.rating:
        db.add(HumanFeedback(message_id=message_id, conversation_id=message.conversation_id, rating=body.rating))
    db.commit()
    return {"rating": body.rating}


@app.get("/api/kb/{number}", dependencies=[Depends(current_user)])
def read_source(number: str):
    """A Knowledge Base section, so people can check an answer against the original."""
    if number not in kb.sections():
        raise HTTPException(404, "That section doesn't exist.")
    return {"title": kb.sections()[number], "text": kb.passage(number)}


# ---- Dashboard. Open to everyone at Alumnx's request; public.py decides what visitors see. ----

def is_admin(user: User | None = Depends(optional_user)) -> bool:
    return user is not None and user.role == "admin"


@app.get("/api/admin/analytics")
def read_analytics(days: Literal["1", "7", "30", "all"] = "7", admin: bool = Depends(is_admin), db: Session = Depends(get_db)):
    data = analytics.dashboard(db, None if days == "all" else int(days))
    return {"admin": admin, **(data if admin else public.dashboard(db, data))}


@app.get("/api/admin/conversations/{conversation_id}")
def read_any_conversation(conversation_id: str, admin: bool = Depends(is_admin), db: Session = Depends(get_db)):
    conversation = db.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(404, "That chat doesn't exist.")
    if not admin and not public.is_open(conversation, db.get(User, conversation.user_id).username):
        raise HTTPException(403, "This chat is private. It began before chats were shown on the dashboard.")
    labels = {e.message_id: {"category": e.category, "sentiment": e.sentiment, "reason": e.reason} for e in db.scalars(
        select(AiEvaluation).where(AiEvaluation.conversation_id == conversation_id))}
    data = {"title": conversation.title, "usage": analytics.conversation_usage(db, conversation_id),
            "messages": [{**m, "ai": labels.get(m["id"])} for m in _messages(db, conversation_id)]}
    return data if admin else public.transcript(conversation, data)


class MissingUpdate(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)
    resolved: bool


@app.patch("/api/admin/missing", dependencies=[Depends(admin_user)])
def update_missing(body: MissingUpdate, db: Session = Depends(get_db)):
    db.execute(update(MissingAnswer).where(MissingAnswer.id.in_(body.ids)).values(resolved=body.resolved))
    db.commit()
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True}


# ---- Web app ----

DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def web_app(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        file = (DIST / path).resolve()
        return FileResponse(file if path and file.is_file() and file.is_relative_to(DIST.resolve()) else DIST / "index.html",
                            headers={"Cache-Control": "no-cache"})
