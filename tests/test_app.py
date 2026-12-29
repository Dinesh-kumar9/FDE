"""The app from the outside: every must-have in the brief, plus the ways it can fail."""
import io
import json

import pytest
from docx import Document

from app import config

from . import fakes

RESUME = """Asha Example  asha@example.com  +91 98765 43210  linkedin.com/in/asha
Software Engineer, 2021 - 2024. Built payment APIs in Python and FastAPI with PostgreSQL and Docker.
Prototyped a support bot with LangChain. B.Tech in Computer Science. Lives in Hyderabad."""


def docx(text: str) -> bytes:
    document, buffer = Document(), io.BytesIO()
    for line in text.splitlines():
        document.add_paragraph(line)
    document.save(buffer)
    return buffer.getvalue()


def chat(client, text, conversation=None):
    conversation = conversation or client.post("/api/conversations").json()["id"]
    response = client.post(f"/api/conversations/{conversation}/messages", json={"text": text})
    assert response.status_code == 200, response.text
    return conversation, response.json()["reply"]


def upload(client, data, name="resume.docx", conversation=None):
    conversation = conversation or client.post("/api/conversations").json()["id"]
    return conversation, client.post(f"/api/conversations/{conversation}/resume", files={"file": (name, data)})


# ---- Scope 1: knowledge chat, memory, tokens ----

def test_answer_names_its_sections_and_hides_the_marker(guest):
    _, reply = chat(guest, "What are the fees?")
    assert "₹20,060" in reply["content"] and "[[KB" not in reply["content"]
    assert reply["sections"] == [{"number": "3.1", "title": "AI FDE Accelerator"}]  # 9.9 does not exist


def test_unknown_answer_is_admitted_and_logged(guest, admin):
    _, reply = chat(guest, "What is your refund policy?")
    assert "don't have" in reply["content"] and "+91 99490 14298" in reply["content"]
    missing = admin.get("/api/admin/analytics?days=all").json()["missing"]
    [row] = [m for m in missing if m["topic"] == "Refund policy" and not m["resolved"]]
    chat(guest, "Do you give a refund?")
    [again] = [m for m in admin.get("/api/admin/analytics?days=all").json()["missing"] if m["topic"] == "Refund policy"]
    assert again["count"] == row["count"] + 1  # repeats are counted, not listed twice
    admin.patch("/api/admin/missing", json={"ids": again["ids"], "resolved": True})
    [done] = [m for m in admin.get("/api/admin/analytics?days=all").json()["missing"] if m["topic"] == "Refund policy"]
    assert done["resolved"]


def test_invented_price_is_corrected_before_the_user_sees_it(guest):
    conversation, reply = chat(guest, "wrong price please")
    assert "₹20,060" in reply["content"] and "18,500" not in reply["content"]
    stages = [s["stage"] for s in guest.get(f"/api/conversations/{conversation}/usage").json()["stages"]]
    assert "Correction after source check" in stages


def test_reply_that_stays_wrong_is_replaced(guest):
    _, reply = chat(guest, "stubborn")
    assert "couldn't confirm" in reply["content"] and "₹" not in reply["content"]


def test_history_is_sent_to_the_model_and_survives_a_new_login(new_client):
    first = new_client()
    account = {"username": "returning.user", "password": "a-long-password"}
    first.post("/api/auth/register", json=account)
    conversation, _ = chat(first, "What are the fees?")
    chat(first, "And the second plan?", conversation)
    sent = [b for b in fakes.requests if "system_instruction" in b and "tools" in b][-1]["input"]
    assert [s["type"] for s in sent] == ["user_input", "model_output", "user_input"]

    later = new_client()
    assert later.get("/api/conversations").status_code == 401
    later.post("/api/auth/login", json=account)
    assert [c["id"] for c in later.get("/api/conversations").json()] == [conversation]
    assert len(later.get(f"/api/conversations/{conversation}/messages").json()) == 4


def test_memory_carries_into_a_new_chat_and_can_be_deleted(guest):
    chat(guest, "I want to become an FDE")
    chat(guest, "What are the fees?")
    latest = [b for b in fakes.requests if "tools" in b][-1]["input"][-1]["content"][0]["text"]
    assert "Wants to become an FDE" in latest
    memory = guest.get("/api/me/data").json()["memories"][0]
    guest.delete(f"/api/me/memories/{memory['id']}")
    assert guest.get("/api/me/data").json()["memories"] == []


def test_usage_adds_up_per_question_stage_and_chat(guest):
    conversation, _ = chat(guest, "What are the fees?")
    chat(guest, "Any AI jobs?", conversation)
    usage = guest.get(f"/api/conversations/{conversation}/usage").json()
    assert len(usage["queries"]) == 2
    assert {s["stage"] for s in usage["stages"]} >= {"Reply", "Reply after using a tool", "Question type and sentiment"}
    for key in ("input_tokens", "output_tokens", "thinking_tokens", "cached_tokens", "cost_usd"):
        assert sum(q["total"][key] for q in usage["queries"]) == pytest.approx(usage["total"][key], abs=1e-5)
        assert sum(s[key] for s in usage["stages"]) == pytest.approx(usage["total"][key], abs=1e-5)
    assert usage["total"]["cost_usd"] > 0


def test_system_prompt_never_changes_so_it_can_be_cached(guest, new_client):
    chat(guest, "What are the fees?")
    chat(guest, "I want to become an FDE")
    other = new_client()
    other.post("/api/auth/guest")
    chat(other, "What are the fees?")
    prompts = {json.dumps([b["system_instruction"], b["tools"]]) for b in fakes.requests if "tools" in b}
    assert len(prompts) == 1


# ---- Scope 2: resume and jobs ----

def test_resume_gives_ranked_jobs_with_portal_links(guest):
    _, response = upload(guest, docx(RESUME))
    jobs = response.json()["reply"]["jobs"]
    # The portal listed Java first. The resume covers 4 of 5 Python skills, 3 of 5 AI skills and no Java.
    assert [j["title"] for j in jobs] == ["Python Backend Engineer", "AI Engineer"]
    assert [j["link"] for j in jobs] == ["https://alumnx.com/jobs/3", "https://alumnx.com/jobs/2"]
    assert jobs[0]["score"] > jobs[1]["score"]
    assert "Python" in jobs[0]["matched"] and jobs[0]["missing"] == ["AWS"] and "RAG" in jobs[1]["missing"]


def test_contact_details_and_stored_requests_never_reach_gemini(guest):
    upload(guest, docx(RESUME))
    sent = json.dumps(fakes.requests)
    for private in ("asha@example.com", "98765", "linkedin.com/in/asha"):
        assert private not in sent
    assert "2021 - 2024" in sent  # dates are needed to work out experience
    assert all(body["store"] is False for body in fakes.requests)


def test_later_chats_can_use_the_saved_resume_until_it_is_deleted(guest):
    upload(guest, docx(RESUME))
    _, reply = chat(guest, "Which openings suit me?")
    assert reply["jobs"]
    guest.delete("/api/me/resume")
    _, reply = chat(guest, "Which openings suit me?")
    assert "jobs" not in reply


@pytest.mark.parametrize("name, data, words", [
    ("photo.png", b"\x89PNG....", "PDF or Word"),
    ("old.doc", b"\xd0\xcf\x11\xe0", ".docx"),
    ("broken.pdf", b"%PDF-1.7 not really", "couldn't open"),
    ("empty.docx", docx("Hi"), "readable text"),
    ("huge.pdf", b"%PDF" + b"0" * (5 * 1024 * 1024), "5 MB"),
])
def test_unusable_files_get_a_helpful_message(guest, name, data, words):
    _, response = upload(guest, data, name)
    assert response.status_code == 422 and words in response.json()["detail"]
    assert fakes.requests == []  # no tokens spent


def test_file_that_is_not_a_resume_is_not_saved(guest):
    _, response = upload(guest, docx("Shopping list for groceries: " + "rice, dal, onions, milk. " * 12))
    assert "doesn't look like a resume" in response.json()["reply"]["content"]
    assert guest.get("/api/me/data").json()["resume"] is None


def test_keyword_search_and_no_results(guest):
    _, reply = chat(guest, "Any AI jobs?")
    assert reply["jobs"][0]["link"].startswith("https://alumnx.com/jobs/")
    _, reply = chat(guest, "Any basket jobs?")
    assert "jobs" not in reply and "didn't find" in reply["content"]


def test_keyword_results_are_completed_from_the_resume_search(guest):
    """The portal's keyword results have no company or skills."""
    _, reply = chat(guest, "Any AI jobs?")
    assert (reply["jobs"][0]["title"], reply["jobs"][0]["company"]) == ("AI Engineer", "")
    upload(guest, docx(RESUME))
    _, reply = chat(guest, "Any AI jobs?")
    [job] = reply["jobs"]
    assert (job["company"], job["location"]) == ("Orchard Labs", "Hyderabad, India (hybrid)")
    assert "Python" in job["matched"] and job["missing"] == ["RAG", "Vector databases"]


def test_a_phrase_with_no_results_is_searched_again_in_simpler_words(guest):
    chat(guest, "Any python jobs?")
    [result] = [step for body in fakes.requests if "tools" in body for step in body["input"] if step["type"] == "function_result"]
    note = json.loads(result["result"][0]["text"])["tell_the_user"]
    assert "'Python Developer'" in note and "'Python'" in note


def test_one_failed_search_is_repeated(guest):
    fakes.state["jobs_hiccups"] = 1
    _, reply = chat(guest, "Any AI jobs?")
    assert reply["jobs"]


def test_personal_portal_link_is_never_logged(guest, caplog):
    caplog.set_level("INFO")
    fakes.state["jobs_down"] = True
    chat(guest, "Any AI jobs?")
    assert "Jobs search failed" in caplog.text and fakes.JOBS_TOKEN not in caplog.text


def test_portal_outage_is_explained(guest):
    fakes.state["jobs_down"] = True
    _, reply = chat(guest, "Any AI jobs?")
    assert "can't reach the jobs portal" in reply["content"] and "jobs" not in reply


# ---- Scope 3: feedback, sentiment, dashboard ----

def test_human_and_ai_ratings_stay_apart(guest, admin):
    before = admin.get("/api/admin/analytics?days=all").json()["satisfaction"]
    conversation, reply = chat(guest, "This is useless, what are the fees?")
    middle = admin.get("/api/admin/analytics?days=all").json()
    assert middle["satisfaction"]["ai"]["not_happy"] == before["ai"]["not_happy"] + 1
    row = next(c for c in middle["conversations"] if c["id"] == conversation)
    assert row["satisfaction"] == {"rating": "not_happy", "source": "ai"}

    guest.put(f"/api/messages/{reply['id']}/feedback", json={"rating": "happy"})
    after = admin.get("/api/admin/analytics?days=all").json()
    assert after["satisfaction"]["human"]["happy"] == before["human"]["happy"] + 1
    assert after["satisfaction"]["ai"]["not_happy"] == before["ai"]["not_happy"]  # the person's word replaces the guess
    assert after["satisfaction"]["rated_by_both"] == before["rated_by_both"] + 1
    row = next(c for c in after["conversations"] if c["id"] == conversation)
    assert row["satisfaction"] == {"rating": "happy", "source": "human"}
    detail = admin.get(f"/api/admin/conversations/{conversation}").json()["messages"][-1]
    assert detail["rating"] == "happy" and detail["ai"]["sentiment"] == "not_happy"  # both are kept


def test_dashboard_has_every_required_number(guest, admin):
    chat(guest, "What are the fees?")
    data = admin.get("/api/admin/analytics?days=7").json()
    assert data["categories"][0]["count"] >= 1 and len(data["daily"]) == 7
    assert data["totals"]["cost_usd"] > 0 and data["totals"]["questions"] >= 1
    assert sum(d["questions"] for d in data["daily"]) == data["totals"]["questions"]
    assert sum(s["cost_usd"] for s in data["stages"]) == pytest.approx(data["totals"]["cost_usd"], abs=1e-5)


# ---- Safety ----

def test_only_the_team_sees_the_dashboard(guest, new_client):
    for path in ("/api/admin/analytics", "/api/admin/conversations/x"):
        assert guest.get(path).status_code == 403
        assert new_client().get(path).status_code == 401


def test_people_cannot_reach_each_others_chats(guest, new_client):
    conversation, reply = chat(guest, "What are the fees?")
    other = new_client()
    other.post("/api/auth/guest")
    base = f"/api/conversations/{conversation}"
    assert other.get(f"{base}/messages").status_code == 404
    assert other.get(f"{base}/usage").status_code == 404
    assert other.post(f"{base}/messages", json={"text": "hi"}).status_code == 404
    assert other.delete(base).status_code == 404
    assert other.put(f"/api/messages/{reply['id']}/feedback", json={"rating": "happy"}).status_code == 404


def test_nobody_can_register_as_the_admin(new_client):
    response = new_client().post("/api/auth/register", json={"username": "ADMIN", "password": "a-long-password"})
    assert response.status_code == 409


def test_guest_keeps_chats_when_signing_up(guest):
    conversation, _ = chat(guest, "What are the fees?")
    guest.post("/api/auth/register", json={"username": "was.guest", "password": "a-long-password"})
    assert guest.get("/api/me").json() == {"username": "was.guest", "guest": False, "admin": False}
    assert [c["id"] for c in guest.get("/api/conversations").json()] == [conversation]


def test_gemini_outage_keeps_no_half_finished_message(guest):
    fakes.state["gemini_status"] = 503
    conversation = guest.post("/api/conversations").json()["id"]
    response = guest.post(f"/api/conversations/{conversation}/messages", json={"text": "What are the fees?"})
    assert response.status_code == 503 and "try again" in response.json()["detail"]
    assert guest.get(f"/api/conversations/{conversation}/messages").json() == []


def test_smaller_model_answers_when_the_main_one_reaches_its_limit(guest, caplog):
    fakes.state["limited_model"] = "gemini-helium"
    conversation, reply = chat(guest, "What are the fees?")
    assert "20,060" in reply["content"]
    assert len(guest.get(f"/api/conversations/{conversation}/messages").json()) == 2
    assert [b["model"] for b in fakes.requests if "tools" in b] == ["gemini-helium"] * 2 + ["gemini-3.5-flash-lite"]
    assert "20 requests per day on Free Tier" in caplog.text  # the owner can see why


def test_budget_stops_spending_even_after_chats_are_deleted(guest, monkeypatch):
    conversation, _ = chat(guest, "What are the fees?")
    guest.delete(f"/api/conversations/{conversation}")
    monkeypatch.setattr("app.chat.settings", config.Settings(daily_budget_usd=0.000001))
    conversation = guest.post("/api/conversations").json()["id"]
    response = guest.post(f"/api/conversations/{conversation}/messages", json={"text": "Hi"})
    assert response.status_code == 429 and "daily limit" in response.json()["detail"]


def test_deleting_the_account_removes_the_data(guest, admin):
    conversation, _ = chat(guest, "What are the fees?")
    assert guest.delete("/api/me").status_code == 200
    assert guest.get("/api/me").json() is None
    assert guest.get("/api/conversations").status_code == 401
    assert admin.get(f"/api/admin/conversations/{conversation}").status_code == 404
