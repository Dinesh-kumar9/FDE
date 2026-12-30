"""Find the few Knowledge Base passages that fit a question.

Each chunk is stored once with its embedding, in the same database as the chats:
pgvector in Postgres. With SQLite, for local work and tests, the vectors are
compared in Python. If embeddings are unavailable, a plain keyword search takes
over, so the assistant can still answer.
"""
import logging
import math
import re
import threading
import time
from collections import Counter
from functools import lru_cache
from hashlib import sha256
from itertools import zip_longest

from sqlalchemy import delete, select

from .chunks import Chunk, all_chunks
from .db import KnowledgeChunk, SessionLocal, engine
from .gemini import DIMENSIONS, EMBEDDING_MODEL, Gemini, ModelUnavailable

log = logging.getLogger(__name__)

TOP = 5     # passages per search; evals/compare_search.py shows how often the right one is among them
PAUSE = 60  # seconds of keyword search after embeddings fail, so an outage doesn't slow every question down

_building = threading.Lock()
_state = {"indexed": False, "paused_until": 0.0}


def search(gemini: Gemini, queries: list[str], skip: list[Chunk] = ()) -> list[Chunk]:
    """The best passages for one or more wordings of a question, taking turns between the wordings."""
    rankings = None
    if time.monotonic() >= _state["paused_until"]:
        try:
            build_index(gemini)
            vectors = gemini.embed([as_query(q) for q in queries], "search")
            rankings = [nearest(v, TOP + len(skip)) for v in vectors]
        except ModelUnavailable as exc:
            log.warning("%s. Searching by keywords for now.", exc)
            _state["paused_until"] = time.monotonic() + PAUSE
    if rankings is None:
        rankings = [by_keywords(q, all_chunks()) for q in queries]
    return [c for c in take_turns(rankings) if c not in skip][:TOP]


def take_turns(rankings: list[list[Chunk]]) -> list[Chunk]:
    """The best of each list, then the second best of each, and so on, without repeats."""
    return list(dict.fromkeys(c for turn in zip_longest(*rankings) for c in turn if c))


def as_query(text: str) -> str:
    """The embedding model expects these prefixes, so that questions land near their answers."""
    return f"task: search result | query: {text}"


def as_document(chunk: Chunk) -> str:
    return f"title: {chunk.title} | text: {chunk.text}"


def build_index(gemini: Gemini) -> None:
    """Embed the Knowledge Base, unless this version of it is already stored."""
    with _building:
        if _state["indexed"]:
            return
        chunks = all_chunks()
        version = sha256(repr((EMBEDDING_MODEL, DIMENSIONS, chunks)).encode()).hexdigest()
        with SessionLocal() as db:
            stored = list(db.scalars(select(KnowledgeChunk.version)))
        if stored != [version] * len(chunks):
            vectors = gemini.embed([as_document(c) for c in chunks], "index")
            with SessionLocal.begin() as db:
                db.execute(delete(KnowledgeChunk))
                db.add_all(KnowledgeChunk(position=i, version=version, section=c.number, title=c.title, text=c.text,
                                          embedding=v) for i, (c, v) in enumerate(zip(chunks, vectors, strict=True)))
            log.info("Indexed the Knowledge Base: %d chunks", len(chunks))
        _state["indexed"] = True


def nearest(vector: list[float], limit: int) -> list[Chunk]:
    everything = select(KnowledgeChunk)
    with SessionLocal() as db:
        if engine.dialect.name == "postgresql":
            rows = db.scalars(everything.order_by(KnowledgeChunk.embedding.cosine_distance(vector)).limit(limit))
        else:
            rows = sorted(db.scalars(everything), key=lambda row: -math.sumprod(vector, row.embedding))[:limit]
        return [Chunk(row.section, row.title, row.text) for row in rows]


# ---- Without embeddings ----

def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


@lru_cache
def _pages(chunks: tuple[Chunk, ...]) -> list[Counter]:
    return [Counter(_words(f"{c.title} {c.text}")) for c in chunks]


def by_keywords(query: str, chunks: tuple[Chunk, ...]) -> list[Chunk]:
    """BM25 ranking: rare words count more, and long passages get no head start. Passages without a match are left out."""
    pages = _pages(chunks)
    average = sum(page.total() for page in pages) / len(pages)
    scores = [0.0] * len(pages)
    for word in set(_words(query)):
        having = sum(word in page for page in pages)
        rarity = math.log(1 + (len(pages) - having + 0.5) / (having + 0.5))
        for i, page in enumerate(pages):
            if count := page[word]:
                scores[i] += rarity * count * 2.2 / (count + 1.2 * (0.25 + 0.75 * page.total() / average))
    best_first = sorted(range(len(pages)), key=lambda i: -scores[i])
    return [chunks[i] for i in best_first if scores[i] > 0]
