"""Which way of splitting and searching the Knowledge Base finds the right passage most often?

Usage: python evals/compare_search.py

Each question in questions.json with a known answer has a "needs" list: exact words from the Knowledge Base that hold
the answer. A search succeeds when one of the passages it returns contains them. Searches use the same wordings as the
app, so a follow-up is searched alone and together with the last exchange. Results go to evals/results-search.md.
"""
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import agent, chunks, kb, retrieval  # noqa: E402
from app.chunks import Chunk  # noqa: E402
from app.gemini import EMBEDDING_MODEL, Gemini, ModelUnavailable  # noqa: E402

LIMITS = (1, 3, 5)


def fixed(size: int, overlap: int) -> tuple[Chunk, ...]:
    """The usual alternative: equal pieces of text, cut at a space, that repeat the end of the one before."""
    text, pieces, start = kb.text(), [], 0
    while start < len(text):
        end = len(text) if start + size >= len(text) else text.rfind(" ", start, start + size)
        pieces.append(Chunk("", "", text[start:end].strip()))
        if end == len(text):
            break
        start = text.find(" ", end - overlap) + 1
    return tuple(pieces)


SPLITS = {
    "By heading (used in the app)": chunks.all_chunks(),
    "Every 1,000 characters, 200 repeated": fixed(1000, 200),
    "Every 500 characters, 100 repeated": fixed(500, 100),
    "Whole numbered sections": tuple(Chunk(n, title, kb.passage(n)) for n, title in kb.sections().items()),
}


def main() -> None:
    cases = [c for c in json.loads((ROOT / "evals" / "questions.json").read_text(encoding="utf-8")) if "needs" in c]
    calls = []
    gemini = Gemini(calls.append)

    def embed(texts: list[str]) -> list[list[float]]:
        out = []
        while len(out) < len(texts):
            try:
                out += gemini.embed(texts[len(out):len(out) + 45], "search")
            except ModelUnavailable as exc:
                if "per minute" not in str(exc):
                    raise
                print("Waiting a minute: the free tier allows 100 texts a minute.", file=sys.stderr)
                time.sleep(61)
        return out
    wordings = [agent.wordings(agent.Turn(c["ask"], [tuple(h) for h in c.get("history", [])])) for c in cases]
    flat = embed([retrieval.as_query(w) for group in wordings for w in group])
    vectors = [[flat.pop(0) for _ in group] for group in wordings]

    rows = []
    for name, pieces in SPLITS.items():
        documents = embed([retrieval.as_document(p) for p in pieces])

        def by_meaning(vector: list[float], pieces=pieces, documents=documents) -> list[Chunk]:
            return [pieces[i] for i in sorted(range(len(pieces)), key=lambda i: -math.sumprod(vector, documents[i]))]
        methods = {
            "meaning": lambda words, vecs: retrieval.take_turns([by_meaning(v) for v in vecs]),
            "keywords": lambda words, vecs, pieces=pieces: retrieval.take_turns([retrieval.by_keywords(w, pieces) for w in words]),
            "both, taking turns": lambda words, vecs, pieces=pieces: retrieval.take_turns(
                [ranking for w, v in zip(words, vecs) for ranking in (by_meaning(v), retrieval.by_keywords(w, pieces))]),
        }
        for method, rank in methods.items():
            found, sent, missed = dict.fromkeys(LIMITS, 0), 0, []
            for case, words, vecs in zip(cases, wordings, vectors):
                ranked = rank(words, vecs)
                place = next((i for i, p in enumerate(ranked, 1) if any(n in p.text for n in case["needs"])), 999)
                for limit in LIMITS:
                    found[limit] += place <= limit
                if place > retrieval.TOP:
                    missed.append(case["id"])
                sent += sum(len(p.title) + len(p.text) for p in ranked[:retrieval.TOP])
            rows.append((name, len(pieces), method, *found.values(), round(sent / len(cases) / 4.1), ", ".join(missed) or "none"))

    lines = [
        "# Finding the right passage", "",
        f"{len(cases)} questions with a known answer, {sum('history' in c for c in cases)} of them follow-ups. Run on "
        f"{time.strftime('%d %B %Y')} with `python evals/compare_search.py`, using {EMBEDDING_MODEL}. The numbers say for how "
        "many questions the words that hold the answer were in the first 1, 3 or 5 passages.", "",
        "| How the document is split | Pieces | Search by | First 1 | First 3 | First 5 | Tokens sent (about) | Not in the first 5 |",
        "| :-- | --: | :-- | --: | --: | --: | --: | :-- |",
        *("| " + " | ".join(map(str, row)) + " |" for row in rows), "",
        f"The comparison cost ${sum(c.cost_usd for c in calls):.4f}.", ""]
    (ROOT / "evals" / "results-search.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
