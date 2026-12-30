"""The parts that are plain logic: matching, source check, prices and portal formats."""
import asyncio
import re
from types import SimpleNamespace

import pytest

from app import chunks, curriculum, jobs_client, kb, matching, resume, retrieval, skills, source_check
from app.matching import Job
from app.pricing import cost_usd

PROFILE = {"headline": "Backend engineer", "years_experience": 3, "skills": ["Python", "fast api", "k8s"],
           "roles": ["Software Engineer"], "search_keywords": ["Python Developer"], "qualifications": [], "location": ""}


@pytest.mark.parametrize("reply", [
    "The Standard plan is ₹20,060, which is ₹4,940 less than ₹25,000.",
    "Classes run 9 PM to 10 PM from 18 January 2027. Demo day is Feb 27.",
    "Mentorship is ₹1.25 lakh. See https://www.alumnx.com/jobs/ or call +91-99490-14298.",
    "Learn Node.js, Python 3.12 and scikit-learn. You may 3 may want.",
])
def test_true_facts_pass(reply):
    assert source_check.unsupported(reply, kb.text()) == []


@pytest.mark.parametrize("reply, caught", [
    ("It costs ₹18,000.", "₹18,000"), ("It starts on January 20th.", "January 20th"),
    ("Join at 8:30 PM.", "8:30 PM"), ("See https://alumnx.com/refunds", "https://alumnx.com/refunds"),
    ("Mail help@alumnx.com", "help@alumnx.com"), ("Call 98765 43210", "98765 43210"), ("Only Rs 20k!", "Rs 20k"),
])
def test_made_up_facts_are_caught(reply, caught):
    assert source_check.unsupported(reply, kb.text()) == [caught]


def test_subtraction_is_done_in_code():
    """The real model once answered ₹4,994 and once ₹4,990."""
    reply = "Standard is ₹20,060 and Placement Support is ₹25,000, so ₹4,994 more."
    assert source_check.unsupported(reply, kb.text()) == ["₹4,994"]
    assert source_check.worked_out(reply, kb.text()) == ["25,000 minus 20,060 is 4,940"]


def test_chunks_cover_the_whole_document_and_never_cut_a_table():
    found = chunks.all_chunks()
    joined = "\n".join(f"{c.title}\n{c.text}" for c in found)
    important = [re.sub(r"^#+ (\d(\.\d)? )?", "", line) for line in kb.text().splitlines() if re.match(r"#|\|", line)]
    assert len(important) > 100 and all(line in joined for line in important)  # every heading and table row
    assert sum(len(c.text) for c in found) > 0.93 * len(kb.text())  # the rest is headings and blank lines
    assert max(len(c.text) for c in found) < 3000
    [weeks] = [c for c in found if "**Week 1**" in c.text]
    assert "**Week 6**" in weeks.text and weeks.title.endswith("AI FDE Accelerator > Curriculum, week by week")
    [plans] = [c for c in found if c.title.endswith("The two plans")]
    assert plans.number == "3.1" and "₹20,060" in plans.text and "We do not guarantee a job" in plans.text
    [mentorship] = [c for c in found if c.number == "3.2"]
    assert mentorship.title.endswith("> Personalised AI Mentorship for Senior Professionals")  # named after all of it


def test_keyword_search_puts_rare_words_first():
    assert retrieval.by_keywords("solar drone", chunks.all_chunks())[0].number == "5.5"
    assert retrieval.by_keywords("ఆఫీసు", chunks.all_chunks()) == []  # nothing in common, so nothing is offered


def test_cost_counts_cached_and_thinking_tokens():
    # 1,000 fresh at $1.50, 9,000 cached at $0.075, and 300 + 100 output at $7.50 per million.
    assert cost_usd("gemini-helium", 10_000, 9_000, 300, 100) == pytest.approx(0.0015 + 0.000675 + 0.003)


def test_skills_are_recognised_under_other_names():
    assert skills.find("K8s, react.js and C++. Use RAG with Pinecone") == ["Kubernetes", "React", "C++", "RAG", "Vector databases"]
    assert skills.find("excel in the rest of the team and express interest") == []
    assert skills.normalise(["excel", "Tally"]) == ["Excel", "Tally"]


@pytest.mark.parametrize("text, expected", [
    ("3-5 years", (3, 5)), ("Minimum 4+ yrs", (4, 9)), ("2 to 4 years", (2, 4)), ("Freshers welcome", (0, 1)), ("", None)])
def test_experience_is_read_from_text(text, expected):
    assert matching.years_required(text) == expected


def test_ranking_prefers_fit_and_drops_poor_matches():
    jobs = [Job("Sales Manager", "https://x.in/1", description="Excel, Salesforce. 10+ years"),
            Job("Python Developer", "https://x.in/2", description="Python, FastAPI, Kubernetes. 2-4 years"),
            Job("Python Developer", "https://x.in/3", description="Python, FastAPI, Kubernetes. 8+ years")]
    ranked = matching.rank(jobs, PROFILE)
    assert [m.link[-1] for m in ranked] == ["2", "3"]
    assert ranked[0].label == "Strong match" and "Asks for 8+ years" in ranked[1].notes[0]


def test_one_listed_skill_is_not_a_perfect_score():
    thin = matching.score_job(Job("Engineer", "https://x.in/1", description="Python"), PROFILE)
    rich = matching.score_job(Job("Engineer", "https://x.in/2", description="Python, FastAPI, Kubernetes"), PROFILE)
    assert rich.score > thin.score


def test_duplicates_are_merged():
    jobs = [Job("A", "https://x.in/1", "Co"), Job("A", "https://x.in/1/", "Co"), Job("A", "https://x.in/9", "Co"), Job("A", "https://x.in/8")]
    assert [j.link for j in matching.unique(jobs)] == ["https://x.in/1", "https://x.in/8"]


@pytest.mark.parametrize("structured, text", [
    ({"result": [{"title": "AI Engineer", "company": {"name": "Acme"}, "url": "https://alumnx.com/jobs/7"}]}, None),
    ({"total": 1, "jobs": [{"Job Title": "AI Engineer", "companyName": "Acme", "job_url": "https://alumnx.com/jobs/7"}]}, None),
    ({"result": '[{"position": "AI Engineer", "employer": "Acme", "link": "https://alumnx.com/jobs/7"}]'}, None),
    (None, '{"jobs": [{"title": "AI Engineer", "company": "Acme", "apply_link": "https://alumnx.com/jobs/7"}]}'),
    (None, "Found 1 job:\n\n1. **AI Engineer**\n   Company: Acme\n   Link: https://alumnx.com/jobs/7"),
    (None, "### [AI Engineer](https://alumnx.com/jobs/7)\n**Company:** Acme"),
])
def test_portal_results_are_read_in_any_likely_shape(structured, text):
    result = SimpleNamespace(structured_content=structured, content=[SimpleNamespace(text=text)] if text else [])
    [job] = jobs_client.parse_jobs(result)
    assert (job.title, job.company, job.link) == ("AI Engineer", "Acme", "https://alumnx.com/jobs/7")


def test_real_portal_format():
    """Copied from the portal's two searches. Locations contain the same "|" that separates the fields."""
    def read(text):
        return jobs_client.parse_jobs(SimpleNamespace(structured_content=None, content=[SimpleNamespace(text=text)]))
    by_resume = read("1. **AI Automation Engineer** at DataBeat\n   Experience: 0-3 yrs | Location: Hyderabad, India | India | "
                     "Skills: Python, SQL, LangChain\n   Apply: https://alumnx.com/jobs/7896e8d9\n\n"
                     "2. **Data Scientist** at Acme\n   Experience: Fresher | Location: Delhi, India | Bengaluru, India\n"
                     "   Apply: https://alumnx.com/jobs/1")
    by_keyword = read("1. **AI Automation Engineer**\n   Mode: office | Location: Hyderabad, India | India | Experience: 0-3 yrs\n"
                      "   Apply: https://alumnx.com/jobs/7896e8d9")
    assert by_resume[1].location == "Delhi, India / Bengaluru, India" and by_resume[1].skills == []
    assert jobs_client.merge(by_keyword, by_resume[:1]) == [
        Job("AI Automation Engineer", "https://alumnx.com/jobs/7896e8d9", "DataBeat", "Hyderabad, India (on-site)", "0-3 yrs",
            skills=["Python", "SQL", "LangChain"])]
    assert read('No active jobs found matching "Python Developer".') == []


def test_simpler_keyword_keeps_what_matters():
    assert jobs_client.simpler("Senior Python Developer") == "Python"
    assert jobs_client.simpler("Data Scientist") == "" and jobs_client.simpler("Engineer") == ""


def test_the_city_asked_for_comes_first():
    jobs = [Job("Python Developer", f"https://x.in/{i}", location=place, experience="2-4 yrs", skills=["Python", "FastAPI"])
            for i, place in enumerate(["Hyderabad, India (hybrid)", "India (on-site)", "Bengaluru, India (hybrid)", "India (remote)"])]
    ranked = matching.rank(jobs, PROFILE, target_location="Bangalore")
    assert [m.link[-1] for m in ranked] == ["2", "3", "1", "0"]
    assert "not Bangalore" in ranked[3].notes[-1] and "doesn't name a city" in ranked[2].notes[-1]


def test_a_skill_proves_the_broader_one():
    job = Job("Engineer", "https://x.in/1", skills=["SQL", "Python", "Kafka"])
    match = matching.score_job(job, {**PROFILE, "skills": ["PostgreSQL", "FastAPI"]})
    assert (match.matched, match.missing) == (["SQL", "Python"], ["Kafka"])


def test_score_is_the_sum_of_its_parts():
    for place in ("", "Pune"):
        for skills_listed in (["Python"], ["Python", "FastAPI", "Kafka"], []):
            match = matching.score_job(Job("Python Developer", "https://x.in/1", location="Hyderabad, India", experience="4+ yrs",
                                           skills=skills_listed), PROFILE, target_location=place)
            assert match.score == sum(match.points.values()) and ("location" in match.points) == bool(place)


def test_curriculum_weeks_come_from_the_knowledge_base():
    weeks = curriculum.weeks()
    assert (weeks["LLM APIs"], weeks["LangGraph"], weeks["Guardrails"], weeks["RAG"], weeks["MCP"]) == (1, 2, 3, 4, 6)
    assert "Python" not in weeks and "Kubernetes" not in weeks


def test_unsafe_links_are_dropped():
    result = SimpleNamespace(structured_content=[{"title": "X", "link": "javascript:alert(1)"}], content=[])
    assert jobs_client.parse_jobs(result) == []


def test_search_inputs_follow_the_portal_schema():
    def schema(required, **properties):
        return {"properties": {k: {"type": v} for k, v in properties.items()}, "required": required}
    args = jobs_client.tool_arguments
    assert args(schema(["keyword"], keyword="string", topN="number"), "AI", 40) == {"keyword": "AI", "topN": 40}
    assert args(schema(["skills"], skills="array"), PROFILE) == {"skills": PROFILE["skills"]}
    assert "Python" in args(schema(["resume_text"], resume_text="string"), PROFILE)["resume_text"]
    assert args(schema(["resume_url"], resume_url="string"), PROFILE) is None  # unknown input: do not guess


def test_only_the_two_search_tools_can_be_called():
    with pytest.raises(jobs_client.ToolNotAllowed):
        asyncio.run(jobs_client.call([("post_job", {"title": "x"})]))


def test_errors_never_contain_the_personal_link(monkeypatch):
    monkeypatch.setenv("ALUMNX_MCP_URL", "http://127.0.0.1:9/mcp/top-secret")
    with pytest.raises(jobs_client.JobsPortalError) as error:
        asyncio.run(jobs_client.list_tools())
    assert "top-secret" not in str(error.value)
    assert "top-secret" not in jobs_client._safe(RuntimeError("GET http://127.0.0.1:9/mcp/top-secret failed"))


def test_redaction_removes_contacts_and_keeps_dates():
    text = resume.redact("a@b.co +91 98765 43210 (040) 2345-6789 9876543210 +1 (415) 555-0132 555-123-4567 github.com/me "
                         "2019 - 2023, 01/2020 - 05/2023, 2021-2024 2018-2020, 98% of 1500000 users")
    assert text == ("[email] [phone] [phone] [phone] [phone] [phone] [link] "
                    "2019 - 2023, 01/2020 - 05/2023, 2021-2024 2018-2020, 98% of 1500000 users")


def test_times_are_compared_in_utc():
    """00:30 in India is still the previous day in UTC. SQLite used to get this wrong."""
    from datetime import datetime, timezone

    from app.agent import IST
    from app.db import UTCDateTime
    stored = UTCDateTime().process_bind_param(datetime(2026, 12, 30, 0, 30, tzinfo=IST), None)
    assert stored.replace(tzinfo=None) == datetime(2026, 12, 29, 19, 0) and stored.tzinfo == timezone.utc
