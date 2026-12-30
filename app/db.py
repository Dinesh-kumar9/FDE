"""Database tables. Postgres in production, SQLite for local work and tests."""
import uuid
from datetime import datetime, timezone

from pgvector.sqlalchemy import Vector
from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, create_engine,
                        event, text, types)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import settings
from .gemini import DIMENSIONS


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class UTCDateTime(types.TypeDecorator):
    """SQLite stores no time zone and compares times as text, so always hand it UTC."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(timezone.utc) if value is not None else value

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class Base(DeclarativeBase):
    pass


def _user_fk() -> Mapped[str]:
    return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


def _conversation_fk() -> Mapped[str]:
    return mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))  # None for guests
    role: Mapped[str] = mapped_column(String(10), default="user")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = _user_fk()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = _user_fk()
    title: Mapped[str] = mapped_column(String(80), default="New chat")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = _conversation_fk()
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    # Extras for the chat window: job cards, Knowledge Base sections, file name.
    extras: Mapped[dict] = mapped_column(JSON, default=dict)
    # For replies: the user message that was answered. One "query" = that message.
    query_id: Mapped[int | None] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, index=True)


class ModelCall(Base):
    """The token ledger: one row per Gemini call.

    Rows outlive a deleted chat or user (the ids become NULL), so deleting chats
    cannot hide spending or reset the daily limits. They hold no message text.
    """
    __tablename__ = "model_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("conversations.id", ondelete="SET NULL"), index=True)
    query_id: Mapped[int] = mapped_column(Integer, index=True)
    stage: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(60))
    input_tokens: Mapped[int] = mapped_column(Integer)
    cached_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    thinking_tokens: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[float] = mapped_column(Float)
    latency_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, index=True)


class HumanFeedback(Base):
    """What a person told us. Never written by the AI."""
    __tablename__ = "human_feedback"
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[str] = _conversation_fk()
    rating: Mapped[str] = mapped_column(String(10))  # happy | neutral | not_happy
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class AiEvaluation(Base):
    """What the AI inferred about the same reply. Never shown as human feedback."""
    __tablename__ = "ai_evaluations"
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[str] = _conversation_fk()
    category: Mapped[str] = mapped_column(String(40))
    sentiment: Mapped[str] = mapped_column(String(10))  # happy | neutral | not_happy
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class MissingAnswer(Base):
    """Questions the Knowledge Base could not answer."""
    __tablename__ = "missing_answers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = _conversation_fk()
    question: Mapped[str] = mapped_column(String(300))
    topic: Mapped[str] = mapped_column(String(60))
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class KnowledgeChunk(Base):
    """One passage of the Knowledge Base and its embedding. app/retrieval.py fills and searches this table."""
    __tablename__ = "knowledge_chunks"
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[str] = mapped_column(String(64))  # changes with the document, the chunking or the embedding model
    section: Mapped[str] = mapped_column(String(5))
    title: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    # No index on purpose: with a few dozen rows, comparing all of them is exact and just as fast.
    embedding: Mapped[list[float]] = mapped_column(Vector(DIMENSIONS).with_variant(JSON(), "sqlite"))


class Memory(Base):
    """Short facts a user asked for or that help later chats."""
    __tablename__ = "memories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = _user_fk()
    fact: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ResumeProfile(Base):
    """Structured facts from the latest resume. The file itself is not kept."""
    __tablename__ = "resume_profiles"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    profile: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


Index("ix_calls_conversation_query", ModelCall.conversation_id, ModelCall.query_id)


def make_engine(url: str):
    # Hosts hand out postgres:// or postgresql://; SQLAlchemy needs the driver name.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 15})

        @event.listens_for(engine, "connect")
        def _enforce_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
        return engine
    # Neon and others share connections between clients, which breaks statements prepared on an earlier one.
    return create_engine(url, pool_pre_ping=True, pool_recycle=280, connect_args={"prepare_threshold": None})


engine = make_engine(settings.database_url)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def create_tables() -> None:
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
