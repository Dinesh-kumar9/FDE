# Alumnx assistant

A WhatsApp-style AI agent for Alumnx AI Labs, built for the FDE Talent Hunt.

Alumnx tells people who aren't sure where they fit to message on WhatsApp. This agent takes that conversation:

- **Answers questions** about Alumnx from its Knowledge Base, and says so when the answer isn't there.
- **Matches a resume to jobs** on the Alumnx portal, with reasons and missing skills.
- **Shows the team** what people ask, how satisfied they are, what it costs, and which questions the Knowledge Base can't answer yet.

![Architecture](submission/architecture-flowchart.png)

## Run it

You need a Gemini API key and your personal Alumnx MCP link. Copy `.env.example` to `.env` and fill it in.

**With Docker** (includes Postgres):

```sh
docker compose up --build
```

**Without Docker** (Python 3.12, Node 24, SQLite):

```sh
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt      # macOS/Linux: .venv/bin/pip
cd frontend && npm ci && npm run build && cd ..
.venv/Scripts/python -m uvicorn app.main:app           # macOS/Linux: .venv/bin/python
```

Open http://localhost:8000. Start as a guest, or sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD` and press the chart icon for the dashboard.

**Without any keys**, `python -m tests.fakes` runs the app with canned answers and made-up jobs, which is useful for working on the screens.

## How a message is answered

1. The backend checks the login and the spending limits, then loads the last 20 messages, saved memories and the resume profile.
2. The agent ([app/agent.py](app/agent.py)) sends them to Gemini with the whole Knowledge Base and four tools: `search_jobs`, `match_resume`, `remember` and `flag_missing_info`.
3. It runs any tool Gemini asks for and sends back the result, up to three times.
4. The source check ([app/source_check.py](app/source_check.py)) compares every price, date, time, link, email and phone number in the draft with the Knowledge Base, the chat and the tool results. If one doesn't match, the agent gets one chance to correct it. If it is still wrong, the user gets the team's contact details instead.
5. After the reply is sent, a cheaper model labels the question type and the user's likely mood.

Every model call goes through [app/gemini.py](app/gemini.py), which records its tokens and cost. No call can skip the ledger.

## How jobs are ranked

Showing the portal's results unchanged would not tell anyone why a job fits. [app/matching.py](app/matching.py) merges the portal's resume search with keyword searches for the person's likely roles. It fills gaps by job link, because keyword results come without a company or skills. Then it scores each job:

| Part | Weight | How |
|---|---|---|
| Skills | 60% | Skills in the listing that the resume shows. Different spellings count as one ("k8s" and "Kubernetes"), and PostgreSQL proves SQL. |
| Role | 25% | Overlap between the job title and the person's roles or the role they asked for. |
| Experience | 15% | Full marks inside the range asked for. Too little experience costs more than too much. |

If the person asks for a city, a job elsewhere loses 25 points and one that only says "India" loses 5. Remote jobs lose nothing.

The portal matches exact phrases: "Python Developer" finds nothing while "Python" finds plenty. When a phrase finds nothing, the app searches again with the simpler word and tells the person.

The scoring is plain arithmetic, not a model call, so it is free, repeatable and explainable. Weak matches are left out, even if that means showing none. Job links are copied from the portal and never pass through the model.

## Design choices

| Choice | Why | Trade-off |
|---|---|---|
| Whole Knowledge Base in the prompt, no vector database | It is about 4,700 words. Retrieval can miss the right passage; this can't. | More input tokens per question, mostly offset by caching. I would add retrieval if the document grew several times larger. |
| One agent and a short loop, no framework | There is one decision per step: answer or use a tool. The loop is about 30 lines. | I wrote my own token ledger instead of using a framework's tracing. |
| Fixed system prompt | Gemini reuses it from cache at 5% of the input price. The date, memories and resume go in the latest message. | Those details are sent again with each message. |
| Check before sending | A wrong fee or date is the costliest mistake here. | No word-by-word streaming. The chat shows "typing…". |
| Two models | `gemini-helium` answers. `gemini-3.5-flash-lite` reads resumes and labels chats at a fifth of the input price. | Two prices to keep up to date in [app/pricing.py](app/pricing.py). |
| Human and AI ratings in separate tables | A guess can never overwrite what a person said. The dashboard shows both sources and how often they agree. | One small model call after each reply. |

## Cost and security

- **Spending cap:** the app stops calling Gemini after `DAILY_BUDGET_USD` (default $2) and limits messages per person. Deleting chats doesn't reset either.
- **Secrets:** keys and the MCP link are read from environment variables. The link is removed from errors and logs.
- **Jobs portal:** the client refuses every tool except the two searches, so `post_job` cannot run whatever the model asks for.
- **Resumes:** files are read in memory and never saved. Emails, phone numbers and links are removed before the text goes to Gemini. The portal receives only the extracted profile.
- **Storage at Google:** every request sets `store=false`. Otherwise Google keeps requests for up to 55 days.
- **Instructions hidden in a resume or job:** that text is marked as data, and no tool can post, send or delete anything.
- **Privacy:** people see only their own chats, and can delete a chat, a memory, their resume profile or everything. The chat tells users that the Alumnx team may read chats.

## Tests and evaluation

```sh
python -m pytest                      # logic, API and failure cases; no keys needed
python scripts/probe_mcp.py           # checks the real jobs portal
python evals/run_evals.py             # asks the real model 34 questions with known answers
python evals/run_evals.py --model gemini-3.5-flash-lite
```

The tests use the real Gemini SDK and MCP client against local stand-ins. They prove the app behaves correctly, not that the model's answers are good. The evaluation does that. It includes questions the Knowledge Base can't answer (refunds, recordings, EMIs), a false price to agree with, a success story that contradicts the current course length, and an attempt to extract the prompt. It saves every answer to `evals/results-<model>.md`, failures included.

## Deploy

Any host that runs a Dockerfile will do. [render.yaml](render.yaml) is a ready blueprint for Render. Use a hosted Postgres database for `DATABASE_URL`, because most free hosts wipe local files on restart. Set `SECURE_COOKIES=true`.

When Alumnx edits the Knowledge Base, run `python scripts/sync_kb.py` and redeploy.

## Known limits

- The source check catches made-up facts, not a real fact used in the wrong place.
- Scanned resumes aren't supported. The user is asked for one with selectable text.
- Skill matching uses a fixed list in [app/skills.py](app/skills.py). Other skills count only when the listing names them in its own skills field.
- The Knowledge Base and the hunt brief give different hunt dates. The agent follows the Knowledge Base.
- Dashboard totals are added up in Python, which suits tens of thousands of messages, not millions.
