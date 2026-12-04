#!/usr/bin/env python3
"""Ask-mode quality + speed check against a running backend with the real local models.

Uploads two small sets of study notes (made up for this test: cell division as
Markdown, Newton's laws as Word), asks questions that ARE in them and questions
that are NOT, and reports per question: time, first-token time, whether it said
"not in your material", which sources it cited, and the answer.

    backend/.venv/bin/python scripts/rag-eval.py --url http://127.0.0.1:8002 --out eval.json

Use an isolated backend (its own data/storage dirs) so the test files don't end
up in your real study material. The files are deleted at the end unless --keep.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time

import httpx

BIO = """# Cell division: mitosis

Mitosis is the division of one nucleus into two genetically identical nuclei. It is used for growth, repair of damaged tissue and asexual reproduction. Before mitosis, during interphase, the cell grows and copies its DNA, so each chromosome consists of two identical sister chromatids joined at the centromere.

## Stages of mitosis

1. Prophase: chromosomes condense and become visible, the nuclear envelope breaks down, and spindle fibres start to form from the centrioles.
2. Metaphase: chromosomes line up along the equator of the cell (the metaphase plate), attached to spindle fibres by their centromeres.
3. Anaphase: the centromeres split and sister chromatids are pulled to opposite poles of the cell by the shortening spindle fibres.
4. Telophase: a nuclear envelope reforms around each set of chromosomes and the chromosomes uncoil.

Cytokinesis then divides the cytoplasm. In animal cells the membrane pinches inwards to form a cleavage furrow; in plant cells a cell plate forms between the two new cells.

## The cell cycle and cancer

The cell cycle is controlled by checkpoints. If the genes that control cell division mutate, cells can divide uncontrollably and form a tumour. Benign tumours stay in one place, while malignant tumours invade nearby tissue and can spread to other parts of the body (metastasis).

## Mitotic index

The mitotic index is the proportion of cells in a tissue that are undergoing mitosis. It is calculated as the number of cells in mitosis divided by the total number of cells observed. A high mitotic index suggests rapid growth, for example at a root tip.
"""

PHYS = [
    ("Newton's laws of motion", [
        "Newton's first law: an object stays at rest or keeps moving at a constant velocity unless a resultant force acts on it. This tendency to resist changes in motion is called inertia.",
        "Newton's second law: the resultant force on an object equals its mass multiplied by its acceleration, F = m × a. Force is measured in newtons (N), mass in kilograms and acceleration in metres per second squared.",
        "Newton's third law: when object A exerts a force on object B, object B exerts an equal and opposite force on object A. The two forces act on different objects and are of the same type.",
    ]),
    ("Weight and mass", [
        "Mass is the amount of matter in an object and does not change with location. Weight is the force of gravity on an object: W = m × g.",
        "On Earth the gravitational field strength g is about 9.8 N/kg. On the Moon it is about 1.6 N/kg, so objects weigh roughly one sixth as much there.",
    ]),
    ("Terminal velocity", [
        "When an object falls, air resistance increases with speed. Terminal velocity is reached when air resistance equals weight, so the resultant force is zero and the object stops accelerating.",
    ]),
]

QUESTIONS = [
    # (question, expected: "answer" | "not_found", keywords that a correct answer should contain (any))
    ("What happens during anaphase?", "answer", ["chromatid", "pole"]),
    ("List the stages of mitosis in order.", "answer", ["prophase", "telophase"]),
    ("How is the mitotic index calculated?", "answer", ["divided", "total"]),
    ("How does cytokinesis differ between plant and animal cells?", "answer", ["cell plate", "furrow"]),
    ("What is the difference between a benign and a malignant tumour?", "answer", ["spread", "invade"]),
    ("State Newton's second law.", "answer", ["mass", "acceleration"]),
    ("Why do objects weigh less on the Moon?", "answer", ["1.6", "gravitational field"]),
    ("What is terminal velocity?", "answer", ["air resistance", "weight"]),
    ("What is inertia?", "answer", ["resist", "inertia"]),
    # not in the material (some close to the topics, to test that it doesn't make things up)
    ("What happens during meiosis and how many cells does it produce?", "not_found", []),
    ("Who discovered penicillin?", "not_found", []),
    ("What is the formula for kinetic energy?", "not_found", []),
    ("Explain how photosynthesis works.", "not_found", []),
]


def make_docx() -> bytes:
    import docx

    d = docx.Document()
    for heading, paras in PHYS:
        d.add_heading(heading, 1)
        for p in paras:
            d.add_paragraph(p)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def sse(resp: httpx.Response):
    buf = ""
    for chunk in resp.iter_text():
        buf += chunk
        while "\n\n" in buf:
            block, buf = buf.split("\n\n", 1)
            ev = dict(l.split(": ", 1) for l in block.split("\n"))
            yield ev["event"], json.loads(ev["data"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8002")
    ap.add_argument("--out")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--summary", action="store_true", help="also time a summary of each file")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.url, timeout=httpx.Timeout(900.0, connect=5.0))

    ids = []
    for name, data in (("cell-division-notes.md", BIO.encode()), ("newtons-laws.docx", make_docx())):
        r = c.post("/api/documents", files={"file": (name, data)})
        r.raise_for_status()
        ids.append(r.json()["id"])
    t0 = time.time()
    while True:
        docs = {d["id"]: d for d in c.get("/api/documents").json()}
        if all(docs[i]["status"] != "processing" for i in ids):
            break
        time.sleep(0.3)
    print(f"indexed in {time.time() - t0:.1f}s:", [(docs[i]["filename"], docs[i]["status"], docs[i]["chunks"]) for i in ids])

    t = time.time()
    c.post("/api/llm/warmup").raise_for_status()
    load = time.time() - t
    print(f"model load: {load:.1f}s  ({c.get('/api/llm').json()['chat']['model']})\n")

    results = []
    for q, expect, keys in QUESTIONS:
        t = time.time()
        first = None
        sources, done = [], None
        with c.stream("POST", "/api/ask", json={"question": q}) as resp:
            resp.raise_for_status()
            for ev, data in sse(resp):
                if ev == "sources":
                    sources = data
                elif ev == "token" and first is None:
                    first = time.time() - t
                elif ev == "done":
                    done = data
                elif ev == "error":
                    print("ERROR", data)
        total = time.time() - t
        nf = done["not_in_material"]
        ans = done["answer"]
        ok_kind = (expect == "not_found") == nf
        ok_keys = expect == "not_found" or any(k.lower() in ans.lower() for k in keys)
        cited = [f"{s['filename']} {s['loc']}" for s in done["sources"] if s["cited"]]
        words = len(ans.split())
        r = {
            "question": q, "expect": expect, "not_in_material": nf, "pass": ok_kind and ok_keys,
            "seconds": round(total, 1), "first_token_s": round(first, 1) if first else None, "words": words,
            "top_similarity": sources[0]["similarity"] if sources else None, "n_sources": len(sources),
            "cited": cited, "answer": ans,
        }
        results.append(r)
        mark = "PASS" if r["pass"] else "FAIL"
        print(f"[{mark}] {q}\n   {total:.1f}s (first token {r['first_token_s']}s, {words} words) · top sim {r['top_similarity']} · cited {cited}")
        print("   " + ans.replace("\n", "\n   ")[:700] + "\n")

    summaries = []
    if a.summary:
        for i in ids:
            t = time.time()
            text = ""
            with c.stream("POST", f"/api/documents/{i}/summary", params={"refresh": "true"}) as resp:
                for ev, data in sse(resp):
                    if ev == "done":
                        text = data["summary"]
            summaries.append({"file": docs[i]["filename"], "seconds": round(time.time() - t, 1), "summary": text})
            print(f"summary of {docs[i]['filename']} in {time.time() - t:.1f}s:\n{text}\n")

    passed = sum(r["pass"] for r in results)
    ans_t = [r["seconds"] for r in results if not r["not_in_material"]]
    print(f"{passed}/{len(results)} passed · avg answer time {sum(ans_t) / max(1, len(ans_t)):.1f}s · model load {load:.1f}s")
    if a.out:
        json.dump({"model_load_s": round(load, 1), "results": results, "summaries": summaries}, open(a.out, "w"), indent=2)
    if not a.keep:
        for i in ids:
            c.delete(f"/api/documents/{i}")
        c.delete("/api/ask/history")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
