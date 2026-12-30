# Finding the right passage

42 questions with a known answer, 12 of them follow-ups. Run on 30 December 2026 with `python evals/compare_search.py`, using gemini-embedding-2. The numbers say for how many questions the words that hold the answer were in the first 1, 3 or 5 passages.

| How the document is split | Pieces | Search by | First 1 | First 3 | First 5 | Tokens sent (about) | Not in the first 5 |
| :-- | --: | :-- | --: | --: | --: | --: | :-- |
| By heading (used in the app) | 34 | meaning | 27 | 41 | 42 | 1124 | none |
| By heading (used in the app) | 34 | keywords | 13 | 28 | 33 | 1205 | founder-background, programs, start-date, mcp-week, fresher-advice, telugu, follow-up-start, new-topic-fees, new-topic-syllabus |
| By heading (used in the app) | 34 | both, taking turns | 27 | 37 | 41 | 1245 | new-topic-syllabus |
| Every 1,000 characters, 200 repeated | 39 | meaning | 15 | 36 | 41 | 1200 | length-trap |
| Every 1,000 characters, 200 repeated | 39 | keywords | 12 | 24 | 30 | 1165 | founder-background, programs, length-trap, mcp-week, eligibility, fresher-advice, false-premise, telugu, senior-fit, follow-up-next-week, new-topic-fees, new-topic-syllabus |
| Every 1,000 characters, 200 repeated | 39 | both, taking turns | 15 | 33 | 36 | 1208 | programs, start-date, length-trap, eligibility, follow-up-others, new-topic-syllabus |
| Every 500 characters, 100 repeated | 78 | meaning | 23 | 35 | 37 | 588 | length-trap, guarantee-trap, follow-up-start, follow-up-others, new-topic-syllabus |
| Every 500 characters, 100 repeated | 78 | keywords | 10 | 17 | 20 | 585 | founder-background, contact, programs, start-date, length-trap, daily-hours, mcp-week, eligibility, fresher-advice, hunt, false-premise, telugu, senior-fit, two-part, follow-up-start, follow-up-weekend, follow-up-next-week, follow-up-person, follow-up-prize, follow-up-others, new-topic-fees, new-topic-syllabus |
| Every 500 characters, 100 repeated | 78 | both, taking turns | 23 | 32 | 37 | 590 | start-date, length-trap, follow-up-start, follow-up-others, new-topic-syllabus |
| Whole numbered sections | 23 | meaning | 30 | 39 | 40 | 2306 | daily-hours, new-topic-syllabus |
| Whole numbered sections | 23 | keywords | 13 | 29 | 35 | 2241 | programs, start-date, length-trap, eligibility, telugu, new-topic-fees, new-topic-syllabus |
| Whole numbered sections | 23 | both, taking turns | 30 | 39 | 41 | 2313 | new-topic-syllabus |

The comparison cost $0.0070.
