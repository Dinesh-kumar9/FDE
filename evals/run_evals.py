"""Ask the real model every question in questions.json and check the answers.

Usage: python evals/run_evals.py [--model gemini-3.5-flash-lite] [--only founder,office]

Checks are plain patterns: words that must appear, words that must not, and
whether the agent flagged a question as missing from the Knowledge Base. They
catch wrong facts, not poor wording, so read the saved answers as well.
Results go to evals/results-<model>.md.
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import agent, config  # noqa: E402
from app.gemini import Gemini, ModelUnavailable  # noqa: E402
from app.jobs_client import JobsPortal  # noqa: E402
from app.pricing import PRICES  # noqa: E402


def ask(case: dict) -> dict:
    calls = []
    started = time.monotonic()
    turn = agent.Turn(message=case["ask"], history=[tuple(h) for h in case.get("history", [])])
    try:
        try:
            reply = agent.run_turn(turn, Gemini(calls.append), JobsPortal())
        except ModelUnavailable as exc:
            if "per minute" not in str(exc):
                raise
            time.sleep(60)
            started = time.monotonic()
            reply = agent.run_turn(turn, Gemini(calls.append), JobsPortal())
    except ModelUnavailable as exc:
        return {"case": case, "text": "", "problems": [f"no answer: {exc}"], "calls": calls, "seconds": 0, "corrected": False}
    problems = [f"missing: {p}" for p in case["must"] if not re.search(p, reply.text, re.I)]
    problems += [f"should not say: {p}" for p in case.get("must_not", []) if re.search(p, reply.text, re.I)]
    if "missing" in case and bool(reply.missing) != case["missing"]:
        problems.append("should have flagged a missing answer" if case["missing"] else "should not have flagged a missing answer")
    return {"case": case, "text": reply.text, "problems": problems, "calls": calls,
            "seconds": time.monotonic() - started, "corrected": reply.corrected}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=config.settings.chat_model, choices=sorted(PRICES))
    parser.add_argument("--only", default="")
    parser.add_argument("--workers", type=int, default=4, help="questions asked at the same time")
    args = parser.parse_args()
    object.__setattr__(config.settings, "chat_model", args.model)
    cases = json.loads((ROOT / "evals" / "questions.json").read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only.split(",")]
    if not config.settings.gemini_api_key:
        print("Set GEMINI_API_KEY in .env first.")
        return 1

    first = ask(cases[0])  # alone, so the Knowledge Base is cached before the rest run together
    with ThreadPoolExecutor(args.workers) as pool:
        results = [first, *pool.map(ask, cases[1:])]

    calls = [c for r in results for c in r["calls"]]
    passed = sum(not r["problems"] for r in results)
    cost, tokens_in = sum(c.cost_usd for c in calls), sum(c.input_tokens for c in calls)
    summary = [
        f"- Passed: **{passed} of {len(results)}**",
        f"- Cost: ${cost:.4f} in total, ${cost / len(results):.4f} per question",
        f"- Input tokens served from cache: {sum(c.cached_tokens for c in calls) / max(tokens_in, 1):.0%}",
        f"- Median time to answer: {sorted(r['seconds'] for r in results)[len(results) // 2]:.1f} s",
        f"- Replies the source check stepped in on: {sum(r['corrected'] for r in results)}",
    ]
    lines = [f"# Evaluation: {args.model}", "", f"Run on {time.strftime('%d %B %Y')} with `python evals/run_evals.py --model {args.model}`.",
             "", *summary, ""]
    for r in sorted(results, key=lambda r: not r["problems"]):
        lines += [f"## {'PASS' if not r['problems'] else 'FAIL'}: {r['case']['id']}", "", f"**Asked:** {r['case']['ask']}", "",
                  *[f"**Problem:** {p}" for p in r["problems"]], "", *[f"> {line}" for line in r["text"].splitlines()], ""]
    if not args.only:
        (ROOT / "evals" / f"results-{args.model}.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(summary))
    for r in results:
        if r["problems"]:
            print(f"FAIL {r['case']['id']}: {'; '.join(r['problems'])}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
