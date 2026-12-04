"""Phase 4: extraction, chunking, upload → index → ask (streamed, cited), not-in-material, summaries.

The real models are replaced by fakes (topic-keyword embeddings, scripted chat), so
these tests are fast and deterministic. Real-model quality is checked separately
with scripts/rag-eval.py.
"""

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.extract import ExtractError, Unit, chunk_units, extract
from app.services.rag import NOT_FOUND, cited_numbers
from tests.test_foundation import wait_for

TOPICS = {
    "bio": ["photosynthesis", "chloroplast", "glucose", "plants", "light", "chlorophyll"],
    "hist": ["revolution", "bastille", "1789", "france", "french", "king"],
    "phys": ["newton", "force", "mass", "acceleration", "law"],
}


class FakeEmbedder:
    async def embed_texts(self, texts):
        out = []
        for t in texts:
            words = t.lower().replace(".", " ").replace(",", " ").replace("?", " ").split()
            v = [sum(w.startswith(k) for w in words for k in kws) for kws in TOPICS.values()] + [0.05]
            n = math.sqrt(sum(x * x for x in v))
            out.append([x / n for x in v])
        return out


class FakeChat:
    def __init__(self):
        self.reply = "Plants turn light into glucose in the chloroplast [1]."
        self.calls = []

    async def stream(self, messages, max_tokens=700, temperature=0.3):
        self.calls.append(messages)
        for i in range(0, len(self.reply), 7):
            yield self.reply[i : i + 7]

    async def complete(self, messages, max_tokens=512, temperature=0.3):
        self.calls.append(messages)
        return "- part summary"


BIO = """# Photosynthesis

Photosynthesis is how plants make food. Light energy is captured by chlorophyll in the chloroplast.
The products are glucose and oxygen.

# The French Revolution

The French Revolution began in 1789 with the storming of the Bastille. The king lost power.
"""


def sse(resp):
    events = []
    for block in resp.text.strip().split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.split("\n"))
        events.append((lines["event"], json.loads(lines["data"])))
    return events


# --- extraction + chunking --------------------------------------------------------------


def _pdf(path: Path, pages):
    """Write a minimal valid PDF with one line of text per page (no extra dependencies)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objs)} 0 R /Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)


def test_extract_pdf_pages(tmp_path):
    p = tmp_path / "notes.pdf"
    _pdf(p, ["Photosynthesis happens in the chloroplast.", "Newton's second law: force equals mass times acceleration."])
    units = extract(p)
    assert [u.loc for u in units] == ["p. 1", "p. 2"]
    assert "chloroplast" in units[0].text and "acceleration" in units[1].text


def test_extract_docx_and_pptx_with_locations(tmp_path):
    import docx
    from pptx import Presentation

    d = docx.Document()
    d.add_heading("Cell biology", 1)
    d.add_paragraph("The mitochondria produce ATP.")
    d.add_heading("Genetics", 1)
    d.add_paragraph("DNA is a double helix.")
    d.save(tmp_path / "a.docx")
    units = extract(tmp_path / "a.docx")
    assert [u.loc for u in units] == ["Cell biology", "Genetics"] and "ATP" in units[0].text

    prs = Presentation()
    for title in ("Intro to optics", "Snell's law"):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        s.placeholders[1].text = f"Body text about {title}"
        s.notes_slide.notes_text_frame.text = "speaker note"
    prs.save(tmp_path / "b.pptx")
    units = extract(tmp_path / "b.pptx")
    assert [u.loc for u in units] == ["slide 1", "slide 2"]
    assert "Snell" in units[1].text and "Notes: speaker note" in units[1].text


def test_extract_rejects_unreadable(tmp_path):
    (tmp_path / "x.exe").write_bytes(b"MZ")
    with pytest.raises(ExtractError):
        extract(tmp_path / "x.exe")
    _pdf(tmp_path / "scan.pdf", [""])  # no text layer, like a scan
    with pytest.raises(ExtractError, match="scanned"):
        extract(tmp_path / "scan.pdf")


def test_chunking_respects_size_overlap_and_units():
    sentences = " ".join(f"Sentence number {i} is about topic {i % 7}." for i in range(200))
    chunks = chunk_units([Unit(0, "p. 1", sentences), Unit(1, "p. 2", "Short page.")], size=500, overlap=100)
    assert all(len(c.text) <= 500 for c in chunks)
    assert chunks[-1].loc == "p. 2" and chunks[-1].text == "Short page."
    assert [c.seq for c in chunks] == list(range(len(chunks)))
    # consecutive chunks of the same page overlap
    a, b = chunks[0].text, chunks[1].text
    assert a.split(". ")[-1].rstrip(".") in b
    # everything is covered
    joined = " ".join(c.text for c in chunks)
    assert all(f"Sentence number {i} " in joined for i in range(200))


def test_cited_numbers():
    assert cited_numbers("A [1]. B [2][3], again [1].") == [1, 2, 3]


# --- API with fake models ---------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, vision_mode="disabled")
    app = create_app(s)
    with TestClient(app) as c:
        app.state.rag.embedder = FakeEmbedder()
        app.state.rag.chat = FakeChat()
        yield c, app


def upload(c, name, data):
    r = c.post("/api/documents", files={"file": (name, data)})
    assert r.status_code == 201, r.text
    doc = r.json()
    return wait_for(lambda: (d := next(x for x in c.get("/api/documents").json() if x["id"] == doc["id"]))["status"] != "processing" and d)


def test_upload_ask_cite_history_delete(client):
    c, app = client
    doc = upload(c, "biology.md", BIO.encode())
    assert doc["status"] == "ready" and doc["units"] == 2 and doc["chunks"] >= 2 and doc["kind"] == "Markdown"

    r = c.post("/api/ask", json={"question": "How do plants use light in photosynthesis?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = sse(r)
    assert ev[0][0] == "sources" and ev[0][1][0]["loc"] == "Photosynthesis" and ev[0][1][0]["filename"] == "biology.md"
    done = ev[-1]
    assert "".join(d for e, d in ev if e == "token") == done[1]["answer"]
    assert done[0] == "done" and done[1]["not_in_material"] is False
    assert done[1]["answer"].endswith("[1].") and done[1]["sources"][0]["cited"] is True
    # the prompt carried the numbered source and the rules
    msgs = app.state.rag.chat.calls[-1]
    assert "[1] (biology.md, Photosynthesis)" in msgs[1]["content"] and NOT_FOUND in msgs[0]["content"]

    hist = c.get("/api/ask/history").json()
    assert len(hist) == 1 and hist[0]["question"].startswith("How do plants")

    assert c.post("/api/documents", files={"file": ("copy.md", BIO.encode())}).status_code == 409  # duplicate
    assert c.delete(f"/api/documents/{doc['id']}").status_code == 204
    assert c.get("/api/documents").json() == []
    assert c.post("/api/ask", json={"question": "photosynthesis?"}).status_code == 409  # nothing uploaded


def test_not_in_material_two_ways(client):
    c, app = client
    upload(c, "biology.md", BIO.encode())
    chat = app.state.rag.chat

    # 1) nothing relevant retrieved → no LLM call at all
    n = len(chat.calls)
    ev = sse(c.post("/api/ask", json={"question": "Explain Newton's second law of force"}))
    assert ev[0] == ("sources", []) and ev[-1][1]["not_in_material"] is True and len(chat.calls) == n
    assert "couldn't find" in ev[-1][1]["answer"]

    # 2) retrieved, but the model says the passages don't answer it → sentinel never reaches the user
    chat.reply = f"  {NOT_FOUND}"
    ev = sse(c.post("/api/ask", json={"question": "What colour is chlorophyll in plants?"}))
    assert [e for e, _ in ev] == ["sources", "done"]
    assert ev[-1][1]["not_in_material"] is True and not any(s["cited"] for s in ev[-1][1]["sources"])


def test_ask_scope_and_validation(client):
    c, _ = client
    bio = upload(c, "bio.md", BIO.encode())
    other = upload(c, "physics.txt", b"Newton's second law: force equals mass times acceleration.")
    ev = sse(c.post("/api/ask", json={"question": "What did Newton say about force and mass?", "document_ids": [bio["id"]]}))
    assert ev[0][1] == [] and ev[-1][1]["not_in_material"]  # physics file is out of scope
    ev = sse(c.post("/api/ask", json={"question": "What did Newton say about force and mass?", "document_ids": [other["id"]]}))
    assert ev[0][1][0]["filename"] == "physics.txt"
    assert c.post("/api/ask", json={"question": "   "}).status_code == 400
    assert c.post("/api/documents", files={"file": ("virus.exe", b"MZ")}).status_code == 415
    bad = upload(c, "empty.txt", b"   \n  ")
    assert bad["status"] == "error" and "no readable text" in bad["error"]


def test_summary_single_and_multi_part_cached(client):
    c, app = client
    doc = upload(c, "biology.md", BIO.encode())
    app.state.rag.chat.reply = "## Summary\n- Plants make glucose."
    ev = sse(c.post(f"/api/documents/{doc['id']}/summary"))
    assert ev[-1][0] == "done" and ev[-1][1]["summary"] == "## Summary\n- Plants make glucose." and not ev[-1][1]["cached"]
    assert c.get(f"/api/documents/{doc['id']}/summary").json()["summary"].startswith("## Summary")
    ev = sse(c.post(f"/api/documents/{doc['id']}/summary"))
    assert ev == [("done", {"summary": "## Summary\n- Plants make glucose.", "cached": True, "model": ev[0][1]["model"]})]

    app.state.rag.summary_part_chars = 150  # force map → reduce
    calls = len(app.state.rag.chat.calls)
    ev = sse(c.post(f"/api/documents/{doc['id']}/summary?refresh=true"))
    kinds = [e for e, _ in ev]
    assert kinds.count("progress") >= 3 and kinds[-1] == "done"
    assert len(app.state.rag.chat.calls) - calls == kinds.count("progress")  # n parts + 1 combine
    assert "Part summaries" in app.state.rag.chat.calls[-1][1]["content"]


def test_status_reports_llm_and_documents(client):
    c, _ = client
    mods = c.get("/api/status").json()["modules"]
    assert mods["llm"]["state"] == "offline" and "runtime not found" in mods["llm"]["detail"]
    assert mods["documents"]["state"] == "ok"
    # Without a runtime, asking fails cleanly with 503 once retrieval needs a real model
    assert c.post("/api/llm/warmup").status_code == 503


def test_concurrent_uploads_share_one_store(client):
    c, _ = client
    ids = [c.post("/api/documents", files={"file": (f"n{i}.md", (BIO + f"\nExtra {i}.").encode())}).json()["id"] for i in range(3)]
    docs = wait_for(lambda: (d := c.get("/api/documents").json()) and all(x["status"] != "processing" for x in d) and d)
    assert sorted(x["id"] for x in docs) == sorted(ids) and all(x["status"] == "ready" for x in docs), docs
