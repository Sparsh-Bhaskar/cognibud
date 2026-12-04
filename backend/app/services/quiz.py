"""Phase 5: multiple-choice quizzes generated from the student's own material.

* One question per model call, from one passage, with grammar-constrained JSON
  (llama.cpp json_schema) so the output always parses. Small prompts keep each
  question at ~20–30 s on the throttled CPU; questions appear one by one, so
  the student can start answering after the first.
* Every question is validated before it is shown: 4 distinct options, no "all of
  the above", the correct answer grounded in its passage (embedding similarity),
  and not a near-duplicate of another question in the quiz. Failures are retried
  with another passage.
* Options are shuffled on the server (models favour putting the answer first),
  and the correct answer is only revealed after the student answers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import time
import uuid
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field as PField
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.models import Document, Quiz, QuizQuestion, utcnow
from app.services.rag import DOC_PREFIX, QUERY_PREFIX, RagError, RagService

log = logging.getLogger("cognibud.quiz")

MCQ_SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string", "minLength": 10, "maxLength": 300},
        "options": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 160}, "minItems": 4, "maxItems": 4},
        "answer": {"type": "integer", "minimum": 0, "maximum": 3},
        "explanation": {"type": "string", "minLength": 5, "maxLength": 400},
    },
    "required": ["question", "options", "answer", "explanation"],
    "additionalProperties": False,
}

MCQ_SYSTEM = "You write multiple-choice quiz questions for students, using only the given study text."
MCQ_PROMPT = (
    "Write ONE multiple-choice question that tests understanding of an important fact or idea in this text{avoid}.\n"
    "- Give 4 short options. Exactly one is correct according to the text; the other three are plausible but clearly wrong.\n"
    "- Do not use \"all of the above\" or \"none of the above\". Do not mention \"the text\" in the question.\n"
    "- answer is the index (0-3) of the correct option.\n"
    "- explanation: one sentence saying why the answer is correct, based on the text.\n"
    "- Write formulas in plain text, never LaTeX.\n\nText:\n{text}"
)
BANNED = re.compile(r"\b(all|none|both) of the (above|options)\b", re.I)


class QuizError(RagError):
    pass


class CreateQuiz(BaseModel):
    document_ids: List[str] = []  # empty = all ready files
    count: int = PField(5, ge=1, le=20)


class CheckAnswer(BaseModel):
    index: int
    choice: int = PField(ge=0, le=3)


class QuestionView(BaseModel):
    index: int
    question: str
    options: List[str]
    filename: str
    loc: str
    choice: Optional[int] = None
    # revealed only after answering:
    answer: Optional[int] = None
    correct: Optional[bool] = None
    explanation: Optional[str] = None
    source_text: Optional[str] = None

    @classmethod
    def of(cls, q: QuizQuestion) -> "QuestionView":
        done = q.choice is not None
        return cls(
            index=q.idx, question=q.question, options=json.loads(q.options_json), filename=q.filename, loc=q.loc,
            choice=q.choice, answer=q.answer if done else None, correct=(q.choice == q.answer) if done else None,
            explanation=q.explanation if done else None, source_text=q.source_text if done else None,
        )


class QuizView(BaseModel):
    id: str
    created_at: str
    title: str
    count: int
    status: str
    error: Optional[str]
    model: Optional[str]
    generation_seconds: Optional[float]
    finished: bool
    answered: int
    correct: int
    questions: List[QuestionView]


class QuizSummary(BaseModel):
    id: str
    created_at: str
    title: str
    count: int
    generated: int
    status: str
    answered: int
    correct: int
    finished: bool


# --- validation (pure) -------------------------------------------------------------------------


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_META = re.compile(r"^(according to (the|this) (text|passage|notes?|material)|based on (the|this) (text|passage|notes?|material)|in (the|this) (text|passage))\s*,?\s*", re.I)


def tidy_question(q: str) -> str:
    """Drop "According to the text, …" (the student never sees "the text")."""
    q = _META.sub("", q.strip())
    return q[:1].upper() + q[1:]


def check_mcq(d: dict) -> Optional[str]:
    """Return a reason if the generated question is unusable, else None."""
    q = d.get("question", "").strip()
    opts = [str(o).strip() for o in d.get("options", [])]
    if len(q) < 10:
        return "question too short"
    if len(opts) != 4 or any(not o for o in opts):
        return "needs 4 non-empty options"
    if len({_norm(o) for o in opts}) < 4:
        return "duplicate options"
    if BANNED.search(q) or any(BANNED.search(o) for o in opts):
        return "all/none of the above"
    a = d.get("answer")
    if not isinstance(a, int) or not 0 <= a < 4:
        return "bad answer index"
    if _norm(opts[a]) and _norm(opts[a]) == _norm(q):
        return "answer repeats the question"
    return None


def shuffle_options(options: List[str], answer: int, rng: random.Random) -> Tuple[List[str], int]:
    order = list(range(len(options)))
    rng.shuffle(order)
    return [options[i] for i in order], order.index(answer)


def _cos(a: List[float], b: List[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a) * sum(y * y for y in b)) or 1.0)


# --- service -------------------------------------------------------------------------------------


class QuizService:
    def __init__(self, engine: Engine, rag: RagService, min_grounding: float = 0.55, max_duplicate: float = 0.92, seed: Optional[int] = None) -> None:
        self.engine, self.rag = engine, rag
        self.min_grounding, self.max_duplicate = min_grounding, max_duplicate
        self.rng = random.Random(seed)
        self._tasks: Dict[str, asyncio.Task] = {}

    def recover(self) -> None:
        """Quizzes interrupted by a restart keep the questions made so far."""
        with Session(self.engine) as db:
            for z in db.exec(select(Quiz).where(Quiz.status == "generating")):
                n = len(db.exec(select(QuizQuestion).where(QuizQuestion.quiz_id == z.id)).all())
                z.status = "partial" if n else "error"
                z.error = "stopped when the app restarted"
                db.add(z)
            db.commit()

    # --- create + generate -----------------------------------------------------------------
    async def create(self, req: CreateQuiz) -> QuizView:
        with Session(self.engine) as db:
            ready = {d.id: d.filename for d in db.exec(select(Document).where(Document.status == "ready"))}
            busy = db.exec(select(Quiz).where(Quiz.status == "generating")).first()
        if busy is not None:
            raise QuizError("a quiz is still being made; finish or delete it first", 409)
        scope = [d for d in req.document_ids if d in ready] if req.document_ids else list(ready)
        if not scope:
            raise QuizError("no study material is ready yet. Upload a file first." if not ready else "none of the selected files are ready.", 409)
        names = [ready[d] for d in scope]
        title = names[0] if len(names) == 1 else f"{names[0]} + {len(names) - 1} more"
        quiz_id = uuid.uuid4().hex[:12]
        with Session(self.engine) as db:
            db.add(Quiz(id=quiz_id, title=title, document_ids_json=json.dumps(scope), count=req.count, model=self.rag.model_name()))
            db.commit()
        self._tasks[quiz_id] = asyncio.create_task(self._generate(quiz_id, scope, req.count, ready))
        return self.get(quiz_id)

    async def _candidates(self, scope: List[str]) -> List[dict]:
        """Passages to ask about: long enough, spread over the files, unused ones first."""
        store = await asyncio.to_thread(self.rag._store)
        with Session(self.engine) as db:
            used = set(db.exec(select(QuizQuestion.chunk_id).where(col(QuizQuestion.document_id).in_(scope))).all())
        per_doc = []
        for d in scope:
            rows = [r for r in await asyncio.to_thread(store.doc_chunks, d) if len(r["text"]) >= 250]
            if not rows:  # tiny file: use whatever there is
                rows = await asyncio.to_thread(store.doc_chunks, d)
            self.rng.shuffle(rows)
            rows.sort(key=lambda r: f"{d}:{r['seq']}" in used)  # stable: unused first, random within
            per_doc.append(rows)
        out: List[dict] = []
        while any(per_doc):  # round-robin over files
            for rows in per_doc:
                if rows:
                    out.append(rows.pop(0))
        return out

    async def _generate(self, quiz_id: str, scope: List[str], count: int, names: Dict[str, str]) -> None:
        t0 = time.monotonic()
        made: List[Tuple[str, List[float]]] = []  # (question, embedding) for duplicate checks
        try:
            cands = await self._candidates(scope)
            attempts = 0
            while len(made) < count and cands and attempts < count * 2 + 4:
                attempts += 1
                c = cands.pop(0)
                if not cands and len(made) < count:
                    cands = await self._candidates(scope)  # small material: allow reuse
                avoid = ""
                if made:
                    avoid = " (different from these questions already asked: " + "; ".join(q for q, _ in made[-3:]) + ")"
                msgs = [
                    {"role": "system", "content": MCQ_SYSTEM},
                    {"role": "user", "content": MCQ_PROMPT.format(text=c["text"], avoid=avoid)},
                ]
                try:
                    raw = await self.rag.chat.complete(msgs, max_tokens=300, temperature=0.7, schema=MCQ_SCHEMA)
                    d = json.loads(raw)
                except (json.JSONDecodeError, TypeError) as exc:
                    log.info("quiz %s: unparsable output (%s)", quiz_id, exc)
                    continue
                if (reason := check_mcq(d)) is not None:
                    log.info("quiz %s: rejected (%s): %s", quiz_id, reason, d.get("question"))
                    continue
                q, opts, a = tidy_question(d["question"]), [o.strip() for o in d["options"]], d["answer"]
                v_q, v_chunk = await self.rag.embedder.embed_texts([QUERY_PREFIX + f"{q} {opts[a]}", DOC_PREFIX + c["text"]])
                ground = _cos(v_q, v_chunk)
                if ground < self.min_grounding:
                    log.info("quiz %s: rejected (not grounded %.2f): %s", quiz_id, ground, q)
                    continue
                if any(_cos(v_q, v) > self.max_duplicate for _, v in made):
                    log.info("quiz %s: rejected (duplicate): %s", quiz_id, q)
                    continue
                opts, a = shuffle_options(opts, a, self.rng)
                with Session(self.engine) as db:
                    if db.get(Quiz, quiz_id) is None:  # deleted meanwhile
                        return
                    db.add(QuizQuestion(
                        quiz_id=quiz_id, idx=len(made), question=q, options_json=json.dumps(opts), answer=a,
                        explanation=d["explanation"].strip(), document_id=c["doc"], filename=names.get(c["doc"], "?"),
                        loc=c["loc"], chunk_id=f"{c['doc']}:{c['seq']}", source_text=c["text"],
                    ))
                    db.commit()
                made.append((q, v_q))
            status = "ready" if len(made) >= count else "partial" if made else "error"
            err = None if status == "ready" else f"made {len(made)} of {count} questions (the material may be too short)"
            self._finish(quiz_id, status, err, t0)
        except asyncio.CancelledError:
            self._finish(quiz_id, "cancelled" if not made else "partial", "stopped", t0)
            raise
        except Exception as exc:
            log.exception("quiz %s failed", quiz_id)
            self._finish(quiz_id, "partial" if made else "error", f"generation failed: {exc}", t0)
        finally:
            self._tasks.pop(quiz_id, None)

    def _finish(self, quiz_id: str, status: str, error: Optional[str], t0: float) -> None:
        with Session(self.engine) as db:
            z = db.get(Quiz, quiz_id)
            if z is None:
                return
            z.status, z.error, z.generation_seconds = status, error, round(time.monotonic() - t0, 1)
            qs = self._questions(db, quiz_id)
            if qs and all(q.choice is not None for q in qs):  # answered everything while it was being made
                z.finished_at = utcnow()
            db.add(z)
            db.commit()

    # --- read / answer ----------------------------------------------------------------------
    def _questions(self, db: Session, quiz_id: str) -> List[QuizQuestion]:
        return list(db.exec(select(QuizQuestion).where(QuizQuestion.quiz_id == quiz_id).order_by(QuizQuestion.idx)))

    def get(self, quiz_id: str) -> QuizView:
        with Session(self.engine) as db:
            z = db.get(Quiz, quiz_id)
            if z is None:
                raise QuizError("quiz not found", 404)
            qs = self._questions(db, quiz_id)
            answered = [q for q in qs if q.choice is not None]
            return QuizView(
                id=z.id, created_at=z.created_at.isoformat(), title=z.title, count=z.count, status=z.status, error=z.error,
                model=z.model, generation_seconds=z.generation_seconds, finished=z.finished_at is not None,
                answered=len(answered), correct=sum(q.choice == q.answer for q in answered),
                questions=[QuestionView.of(q) for q in qs],
            )

    def list(self, limit: int = 30) -> List[QuizSummary]:
        with Session(self.engine) as db:
            out = []
            for z in db.exec(select(Quiz).order_by(col(Quiz.created_at).desc()).limit(limit)):
                qs = self._questions(db, z.id)
                answered = [q for q in qs if q.choice is not None]
                out.append(QuizSummary(
                    id=z.id, created_at=z.created_at.isoformat(), title=z.title, count=z.count, generated=len(qs), status=z.status,
                    answered=len(answered), correct=sum(q.choice == q.answer for q in answered), finished=z.finished_at is not None,
                ))
            return out

    def check(self, quiz_id: str, body: CheckAnswer) -> QuestionView:
        with Session(self.engine) as db:
            z = db.get(Quiz, quiz_id)
            if z is None:
                raise QuizError("quiz not found", 404)
            q = db.exec(select(QuizQuestion).where(QuizQuestion.quiz_id == quiz_id, QuizQuestion.idx == body.index)).first()
            if q is None:
                raise QuizError("question not found", 404)
            if q.choice is not None:
                raise QuizError("already answered", 409)
            q.choice, q.answered_at = body.choice, utcnow()
            db.add(q)
            db.commit()
            qs = self._questions(db, quiz_id)
            if z.status != "generating" and all(x.choice is not None for x in qs):
                z.finished_at = utcnow()
                db.add(z)
                db.commit()
            db.refresh(q)
            return QuestionView.of(q)

    async def delete(self, quiz_id: str) -> None:
        task = self._tasks.pop(quiz_id, None)
        if task:
            task.cancel()
        with Session(self.engine) as db:
            z = db.get(Quiz, quiz_id)
            if z is None:
                raise QuizError("quiz not found", 404)
            for q in self._questions(db, quiz_id):
                db.delete(q)
            db.delete(z)
            db.commit()

    async def stop(self, quiz_id: str) -> QuizView:
        task = self._tasks.get(quiz_id)
        if task:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        return self.get(quiz_id)

    async def close(self) -> None:
        for t in list(self._tasks.values()):
            t.cancel()
