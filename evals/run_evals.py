"""Ask the real model every question in questions.json and check the answers.

Usage: python evals/run_evals.py [--model gemini-3.1-flash-lite] [--only founder,office]

Checks are plain patterns: words that must appear, words that must not, and
whether the agent flagged a question as missing from the Knowledge Base. They
catch wrong facts, not poor wording, so read the saved answers as well.
Every question goes through the same steps as in the app, including the label
added after the reply, so the cost is what a question really costs.
Results go to evals/results-<model>.md.

The free tier allows 15 calls a minute and a question takes two or three, so 5
questions start per minute. With a paid key, add --per-minute 60.
"""
import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import agent, analytics, config, db, labeller  # noqa: E402
from app.gemini import Gemini, ModelUnavailable, with_backup  # noqa: E402
from app.jobs_client import JobsPortal  # noqa: E402
from app.pricing import PRICES  # noqa: E402


def ask(case: dict) -> dict:
    calls = []
    gemini = Gemini(calls.append)
    turn = agent.Turn(message=case["ask"], history=[tuple(h) for h in case.get("history", [])])

    def answer() -> tuple[agent.Reply, float]:
        started = time.monotonic()
        reply = with_backup(lambda model: agent.run_turn(turn, gemini, JobsPortal(), model), config.settings.chat_model)
        return reply, time.monotonic() - started
    try:
        try:
            reply, seconds = answer()
        except ModelUnavailable as exc:
            if "per minute" not in str(exc):
                raise
            time.sleep(60)
            reply, seconds = answer()
    except ModelUnavailable as exc:
        return {"case": case, "text": "", "problems": [f"no answer: {exc}"], "calls": calls, "seconds": 0, "corrected": False,
                "found": False}
    try:
        labeller.label(gemini, turn.history, turn.message, reply.text)
    except ModelUnavailable as exc:
        print(f"{case['id']}: not labelled: {exc}", file=sys.stderr)
    problems = [f"missing: {p}" for p in case["must"] if not re.search(p, reply.text, re.I)]
    problems += [f"should not say: {p}" for p in case.get("must_not", []) if re.search(p, reply.text, re.I)]
    if "missing" in case and bool(reply.missing) != case["missing"]:
        problems.append("should have flagged a missing answer" if case["missing"] else "should not have flagged a missing answer")
    found = any(quote in p.text for p in reply.passages for quote in case.get("needs", []))
    return {"case": case, "text": reply.text, "problems": problems, "calls": calls, "seconds": seconds,
            "corrected": reply.corrected, "found": found}


_gate = threading.Lock()


def paced(per_minute: float):
    """ask(), but starting at most this many questions a minute. The wait is not part of the measured time."""
    def start(case: dict) -> dict:
        with _gate:
            time.sleep(60 / per_minute)
        return ask(case)
    return start


def per_question(results: list[dict]) -> list[str]:
    """Average tokens and cost of each kind of call, for questions that got a reply."""
    answered = [r for r in results if r["text"]]
    calls = [c for r in answered for c in r["calls"]]
    rows = []
    for stage in sorted({c.stage for c in calls}, key=lambda s: -sum(c.cost_usd for c in calls if c.stage == s)):
        group = [c for c in calls if c.stage == stage]
        numbers = [sum(getattr(c, key) for c in group) / len(answered) for key in ("input_tokens", "output_tokens", "thinking_tokens")]
        rows.append(f"| {analytics.STAGES[stage]} | {len(group)} | " + " | ".join(f"{n:,.0f}" for n in numbers)
                    + f" | ${sum(c.cost_usd for c in group) / len(answered):.5f} |")
    return ["| Call | Times | Input tokens | Output tokens | Thinking tokens | Cost |", "| :-- | --: | --: | --: | --: | --: |", *rows]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=config.settings.chat_model, choices=sorted(PRICES))
    parser.add_argument("--only", default="")
    parser.add_argument("--per-minute", type=float, default=5, help="questions started per minute")
    args = parser.parse_args()
    object.__setattr__(config.settings, "chat_model", args.model)
    object.__setattr__(config.settings, "small_model", args.model)
    db.create_tables()  # the passages are searched in the local database
    cases = json.loads((ROOT / "evals" / "questions.json").read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only.split(",")]
    if not config.settings.gemini_api_key:
        print("Set GEMINI_API_KEY in .env first.")
        return 1

    first = ask(cases[0])  # alone, so a wrong key or model stops here and the Knowledge Base is embedded only once
    with ThreadPoolExecutor(8) as pool:
        results = [first, *pool.map(paced(args.per_minute), cases[1:])]

    if any("per day" in p for r in results for p in r["problems"]):
        print("Stopped: today's usage limit is reached, so this run says nothing about quality. Earlier results are kept.")
        return 1
    calls = [c for r in results for c in r["calls"] if c.stage != "index"]
    passed = sum(not r["problems"] for r in results)
    known = [r for r in results if "needs" in r["case"]]
    cost, tokens_in = sum(c.cost_usd for c in calls), sum(c.input_tokens for c in calls)
    waits = sorted(r["seconds"] for r in results if r["text"]) or [0]
    summary = [
        f"- Passed: **{passed} of {len(results)}**",
        f"- The model was given the right passage: {sum(r['found'] for r in known)} of {len(known)} questions with a known answer",
        f"- Cost: ${cost / len(results):.4f} per question, ${cost:.4f} in total",
        f"- Input tokens per question: {tokens_in / len(results):,.0f}, {sum(c.cached_tokens for c in calls) / max(tokens_in, 1):.0%} of them from cache",
        f"- Time to answer: {waits[len(waits) // 2]:.1f} s for the middle question, {waits[int(len(waits) * 0.9)]:.1f} s or less for 9 in 10",
        f"- Replies the source check stepped in on: {sum(r['corrected'] for r in results)}",
        f"- Questions searched by keywords because embeddings failed: {sum(all(c.stage != 'search' for c in r['calls']) for r in results)}",
    ]
    lines = [f"# Evaluation: {args.model}", "", f"{len(results)} questions, run on {time.strftime('%d %B %Y')} with "
             f"`python evals/run_evals.py --model {args.model}{' --only ' + args.only if args.only else ''}`.",
             "", *summary, "", "## Tokens and cost per question", "", *per_question([r | {"calls": [c for c in r["calls"] if c.stage != "index"]} for r in results]), ""]
    for r in sorted(results, key=lambda r: not r["problems"]):
        lines += [f"## {'PASS' if not r['problems'] else 'FAIL'}: {r['case']['id']}", "", f"**Asked:** {r['case']['ask']}", "",
                  *[f"**Problem:** {p}" for p in r["problems"]], "", *[f"> {line}" for line in r["text"].splitlines()], ""]
    name = f"results-{args.model}{'-part' if args.only else ''}.md"
    (ROOT / "evals" / name).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join([*summary, "", *per_question(results)]))
    for r in results:
        if r["problems"]:
            print(f"FAIL {r['case']['id']}: {'; '.join(r['problems'])}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
