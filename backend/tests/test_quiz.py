"""Phase 5: quiz generation (validated, grounded, shuffled), answering, scoring, lifecycle. Fake models."""

import asyncio
import json
import random

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.quiz import MCQ_SCHEMA, check_mcq, shuffle_options, tidy_question
from tests.test_foundation import wait_for
from tests.test_rag import BIO, TOPICS, FakeEmbedder, upload

PHYS = b"Newton's second law: force equals mass times acceleration. A larger force gives a larger acceleration for the same mass."


def topic_of(text):
    words = text.lower().split()
    scores = {t: sum(w.startswith(k) for w in words for k in kws) for t, kws in TOPICS.items()}
    return max(scores, key=scores.get)


GOOD = {
    "bio": ("Where in plants does photosynthesis capture light?", ["In the chloroplast", "In the root", "In the stem", "In the soil"]),
    "hist": ("In which year did the French revolution begin?", ["1789", "1815", "1848", "1914"]),
    "phys": ("What does Newton's second law say force equals?", ["mass times acceleration", "mass divided by time", "speed times distance", "energy per second"]),
}


class QuizChat:
    """Answers the MCQ prompt from the topic of the passage. `script` can inject bad outputs first."""

    def __init__(self, delay=0.0):
        self.script = []
        self.delay = delay
        self.calls = 0
        self.schemas = []

    async def complete(self, messages, max_tokens=512, temperature=0.3, schema=None):
        self.calls += 1
        self.schemas.append(schema)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.script:
            return self.script.pop(0)
        text = messages[-1]["content"].split("Text:\n", 1)[1]
        q, opts = GOOD[topic_of(text)]
        return json.dumps({"question": q, "options": opts, "answer": 0, "explanation": "Stated in the notes."})

    async def stream(self, messages, max_tokens=700, temperature=0.3):
        yield "x"


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, vision_mode="disabled"))
    with TestClient(app) as c:
        app.state.rag.embedder = FakeEmbedder()
        app.state.rag.chat = QuizChat()
        app.state.quiz.rng = random.Random(7)
        yield c, app


def make_quiz(c, **body):
    r = c.post("/api/quiz", json=body)
    assert r.status_code == 201, r.text
    qid = r.json()["id"]
    return wait_for(lambda: (z := c.get(f"/api/quiz/{qid}").json())["status"] != "generating" and z, timeout=30)


# --- pure validation -------------------------------------------------------------------------


def test_check_mcq_rejects_bad_questions():
    ok = {"question": "What is the powerhouse of the cell?", "options": ["Mitochondria", "Nucleus", "Ribosome", "Golgi"], "answer": 0, "explanation": "x"}
    assert check_mcq(ok) is None
    assert check_mcq({**ok, "options": ["A", "a", "B", "C"]}) == "duplicate options"
    assert check_mcq({**ok, "options": ["A", "B", "C", "All of the above"]}) == "all/none of the above"
    assert check_mcq({**ok, "options": ["A", "B", "C"]}) == "needs 4 non-empty options"
    assert check_mcq({**ok, "answer": 4}) == "bad answer index"
    assert check_mcq({**ok, "question": "Why?"}) == "question too short"
    assert MCQ_SCHEMA["properties"]["options"]["minItems"] == 4


def test_shuffle_keeps_the_correct_option():
    rng = random.Random(1)
    seen = set()
    for _ in range(40):
        opts, a = shuffle_options(["right", "w1", "w2", "w3"], 0, rng)
        assert opts[a] == "right" and sorted(opts) == sorted(["right", "w1", "w2", "w3"])
        seen.add(a)
    assert seen == {0, 1, 2, 3}  # the model always says 0; students must not learn that


# --- API --------------------------------------------------------------------------------------


def test_quiz_generate_answer_score(client):
    c, app = client
    upload(c, "bio.md", BIO.encode())
    upload(c, "phys.txt", PHYS)
    z = make_quiz(c, count=3)
    assert z["status"] == "ready" and len(z["questions"]) == 3 and z["title"].endswith("+ 1 more")
    assert {topic_of(q["question"]) for q in z["questions"]} == {"bio", "hist", "phys"}  # spread over files/topics
    assert app.state.rag.chat.schemas and all(s == MCQ_SCHEMA for s in app.state.rag.chat.schemas)  # always grammar-constrained
    q0 = z["questions"][0]
    assert q0["answer"] is None and q0["explanation"] is None and q0["source_text"] is None  # nothing leaked before answering
    assert len(q0["options"]) == 4 and q0["filename"] in ("bio.md", "phys.txt")

    right = next(i for i, o in enumerate(q0["options"]) if o in {g[1][0] for g in GOOD.values()})
    r = c.post(f"/api/quiz/{z['id']}/check", json={"index": 0, "choice": right}).json()
    assert r["correct"] is True and r["answer"] == right and r["explanation"] and r["source_text"]
    assert c.post(f"/api/quiz/{z['id']}/check", json={"index": 0, "choice": 0}).status_code == 409
    wrong = (z["questions"][1]["options"].index(next(o for o in z["questions"][1]["options"] if o not in {g[1][0] for g in GOOD.values()})))
    assert c.post(f"/api/quiz/{z['id']}/check", json={"index": 1, "choice": wrong}).json()["correct"] is False
    c.post(f"/api/quiz/{z['id']}/check", json={"index": 2, "choice": 0})
    z = c.get(f"/api/quiz/{z['id']}").json()
    assert z["finished"] and z["answered"] == 3 and 1 <= z["correct"] <= 2
    summary = c.get("/api/quiz").json()[0]
    assert summary["id"] == z["id"] and summary["answered"] == 3 and summary["generated"] == 3


def test_bad_outputs_are_rejected_and_retried(client):
    c, app = client
    upload(c, "bio.md", BIO.encode())
    chat = app.state.rag.chat
    chat.script = [
        "not json at all",
        json.dumps({"question": "Which is right about plants?", "options": ["A", "B", "C", "All of the above"], "answer": 3, "explanation": "x"}),
        # well-formed but about something the passage doesn't cover → not grounded
        json.dumps({"question": "What does Newton's law say about force and mass?", "options": ["F=ma", "E=mc2", "V=IR", "P=IV"], "answer": 0, "explanation": "x"}),
    ]
    z = make_quiz(c, count=1)
    assert z["status"] == "ready" and len(z["questions"]) == 1 and chat.calls == 4
    assert topic_of(z["questions"][0]["question"]) in ("bio", "hist")


def test_duplicates_rejected_and_partial_when_material_is_short(client):
    c, app = client
    upload(c, "phys.txt", PHYS)  # one topic → every good question is the same
    z = make_quiz(c, count=3)
    assert z["status"] == "partial" and len(z["questions"]) == 1 and "1 of 3" in z["error"]


def test_one_at_a_time_stop_delete_and_errors(client):
    c, app = client
    assert c.post("/api/quiz", json={"count": 2}).status_code == 409  # nothing uploaded
    upload(c, "bio.md", BIO.encode())
    app.state.rag.chat.delay = 0.5
    app.state.quiz.max_duplicate = 1.01
    qid = c.post("/api/quiz", json={"count": 10}).json()["id"]
    assert c.post("/api/quiz", json={"count": 2}).status_code == 409  # already making one
    wait_for(lambda: len(c.get(f"/api/quiz/{qid}").json()["questions"]) >= 1, timeout=30)
    # questions are usable while the rest are still being made
    assert c.post(f"/api/quiz/{qid}/check", json={"index": 0, "choice": 1}).status_code == 200
    z = c.post(f"/api/quiz/{qid}/stop").json()
    assert z["status"] == "partial" and 1 <= len(z["questions"]) < 10
    assert c.delete(f"/api/quiz/{qid}").status_code == 204
    assert c.get(f"/api/quiz/{qid}").status_code == 404 and c.get("/api/quiz").json() == []
    assert c.post("/api/quiz", json={"count": 0}).status_code == 422
    assert c.post("/api/quiz", json={"count": 2, "document_ids": ["nope"]}).status_code == 409


def test_tidy_question_drops_references_to_the_text():
    assert tidy_question("According to the text, what is the gravitational field strength on the Moon?") == "What is the gravitational field strength on the Moon?"
    assert tidy_question("According to the passage what is inertia?") == "What is inertia?"
    assert tidy_question("Based on the notes, which stage comes first?") == "Which stage comes first?"
    assert tidy_question("What does the text editor do?") == "What does the text editor do?"
