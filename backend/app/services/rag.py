"""Phase 4: study material (upload → extract → chunk → embed → Chroma) and Ask mode (retrieve → local LLM → cited answer).

Design rules:

* Answers come **only** from the student's own material. If nothing relevant is
  retrieved, the answer is "not in your material" without calling the LLM; if
  the LLM finds the retrieved passages don't answer it, it says so too.
* Every answer lists its sources (file + page/slide/section) and the passages.
* Everything is local: llama.cpp on 127.0.0.1, Chroma on disk, telemetry off.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import AsyncIterator, Callable, Dict, List, Optional, Protocol

from pydantic import BaseModel
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.models import AskRecord, Document, utcnow
from app.services.extract import SUPPORTED, Chunk, ExtractError, chunk_units, extract

log = logging.getLogger("cognibud.rag")

DOC_PREFIX = "search_document: "  # nomic-embed-text task prefixes
QUERY_PREFIX = "search_query: "
NOT_FOUND = "NOT_IN_MATERIAL"
NOT_FOUND_MESSAGE = "I couldn't find this in your study material. Try rephrasing, or upload the notes that cover it."


class Embedder(Protocol):
    async def embed_texts(self, texts: List[str]) -> List[List[float]]: ...


class Chat(Protocol):
    def stream(self, messages: List[Dict[str, str]], max_tokens: int = ..., temperature: float = ...) -> AsyncIterator[str]: ...
    async def complete(self, messages: List[Dict[str, str]], max_tokens: int = ..., temperature: float = ...) -> str: ...


class RagError(RuntimeError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


# --- views ---------------------------------------------------------------------------


class DocumentView(BaseModel):
    id: str
    filename: str
    kind: str
    size_bytes: int
    status: str
    error: Optional[str]
    progress: float
    units: int
    chunks: int
    chars: int
    created_at: str
    has_summary: bool

    @classmethod
    def of(cls, d: Document) -> "DocumentView":
        return cls(
            id=d.id, filename=d.filename, kind=d.kind, size_bytes=d.size_bytes, status=d.status, error=d.error,
            progress=d.progress, units=d.units, chunks=d.chunks, chars=d.chars,
            created_at=d.created_at.isoformat(), has_summary=bool(d.summary),
        )


class SourceView(BaseModel):
    n: int  # citation number used in the answer: [n]
    document_id: str
    filename: str
    loc: str
    text: str
    similarity: float
    cited: bool = False


class AskRequest(BaseModel):
    question: str
    document_ids: List[str] = []  # empty = all ready documents


class AskView(BaseModel):
    id: int
    created_at: str
    question: str
    answer: str
    not_in_material: bool
    sources: List[SourceView]
    model: Optional[str]
    seconds: Optional[float]

    @classmethod
    def of(cls, r: AskRecord) -> "AskView":
        return cls(
            id=r.id or 0, created_at=r.created_at.isoformat(), question=r.question, answer=r.answer,
            not_in_material=r.not_in_material, sources=[SourceView(**s) for s in json.loads(r.sources_json)],
            model=r.model, seconds=r.seconds,
        )


# --- vector store ----------------------------------------------------------------------


class VectorStore:
    """Thin synchronous wrapper over a persistent Chroma collection (cosine distance)."""

    COLLECTION = "chunks"

    def __init__(self, path: Path) -> None:
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        path.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(path), settings=ChromaSettings(anonymized_telemetry=False, allow_reset=False))
        # embedding_function=None: we always pass our own vectors; Chroma must never download its default model.
        self.col = self.client.get_or_create_collection(self.COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None)

    def add(self, doc_id: str, chunks: List[Chunk], vectors: List[List[float]]) -> None:
        for i in range(0, len(chunks), 500):
            part = chunks[i : i + 500]
            self.col.add(
                ids=[f"{doc_id}:{c.seq}" for c in part],
                embeddings=vectors[i : i + 500],
                documents=[c.text for c in part],
                metadatas=[{"doc": doc_id, "unit": c.unit, "loc": c.loc, "seq": c.seq} for c in part],
            )

    def query(self, vector: List[float], k: int, doc_ids: Optional[List[str]] = None) -> List[dict]:
        if self.col.count() == 0:
            return []
        where = None
        if doc_ids:
            where = {"doc": doc_ids[0]} if len(doc_ids) == 1 else {"doc": {"$in": doc_ids}}
        r = self.col.query(query_embeddings=[vector], n_results=k, where=where, include=["documents", "metadatas", "distances"])
        return [
            {"text": t, **m, "similarity": round(1 - d, 4)}
            for t, m, d in zip(r["documents"][0], r["metadatas"][0], r["distances"][0])
        ]

    def doc_chunks(self, doc_id: str) -> List[dict]:
        r = self.col.get(where={"doc": doc_id}, include=["documents", "metadatas"])
        rows = [{"text": t, **m} for t, m in zip(r["documents"], r["metadatas"])]
        return sorted(rows, key=lambda x: x["seq"])

    def delete(self, doc_id: str) -> None:
        self.col.delete(where={"doc": doc_id})


# --- prompts -----------------------------------------------------------------------------

ASK_SYSTEM = f"""You are Cognibud, a study assistant. Answer the student's question using ONLY the numbered sources from their own study material.

Rules:
- Use only facts stated in the sources. Do not add outside knowledge.
- Cite the sources you use with their numbers in square brackets, like [1] or [2][3], right after the sentence they support.
- Be clear and concise: a short paragraph, or a few bullet points for lists or steps.
- Write formulas in plain text (for example F = m × a), never LaTeX.
- If the sources do not contain the answer, reply with exactly {NOT_FOUND} and nothing else."""


def ask_messages(question: str, sources: List[SourceView]) -> List[Dict[str, str]]:
    blocks = "\n\n".join(f"[{s.n}] ({s.filename}, {s.loc})\n{s.text}" for s in sources)
    return [
        {"role": "system", "content": ASK_SYSTEM},
        {"role": "user", "content": f"Sources:\n\n{blocks}\n\nQuestion: {question}"},
    ]


SUMMARY_SYSTEM = (
    "You are Cognibud, a study assistant. You write accurate, well-organised study summaries using only the given text. "
    "Write formulas in plain text (for example F = m × a), never LaTeX."
)


def summary_messages(filename: str, text: str, part: Optional[str] = None) -> List[Dict[str, str]]:
    if part:
        ask = f"Summarise this part ({part}) of \"{filename}\" as 3–6 concise bullet points with the key facts, definitions and ideas."
    else:
        ask = (
            f"Write a study summary of \"{filename}\". Start with one sentence on what it covers, then the key points as "
            "bullet points (definitions, facts, formulas, steps). Use Markdown. Only use the text below."
        )
    return [{"role": "system", "content": SUMMARY_SYSTEM}, {"role": "user", "content": f"{ask}\n\nText:\n{text}"}]


def combine_messages(filename: str, partials: List[str]) -> List[Dict[str, str]]:
    joined = "\n\n".join(partials)
    return [
        {"role": "system", "content": SUMMARY_SYSTEM},
        {"role": "user", "content": (
            f"These are summaries of consecutive parts of \"{filename}\". Combine them into one study summary: one sentence on what "
            "the material covers, then the key points as Markdown bullet points grouped under short headings. Remove repetition."
            f"\n\nPart summaries:\n{joined}"
        )},
    ]


_CITE = re.compile(r"\[(\d+)\]")


def cited_numbers(answer: str) -> List[int]:
    return sorted({int(n) for n in _CITE.findall(answer)})


# --- service -------------------------------------------------------------------------------


class RagService:
    def __init__(
        self,
        engine: Engine,
        uploads_dir: Callable[[], Path],
        store: Callable[[], VectorStore],
        embedder: Embedder,
        chat: Chat,
        model_name: Callable[[], str] = lambda: "",
        k: int = 6,
        min_similarity: float = 0.5,
        summary_part_chars: int = 10000,
        chunk_chars: int = 900,
    ) -> None:
        self.engine = engine
        self._uploads, self._store = uploads_dir, store
        self.embedder, self.chat, self.model_name = embedder, chat, model_name
        self.k, self.min_similarity, self.summary_part_chars = k, min_similarity, summary_part_chars
        self.chunk_chars = chunk_chars
        self._tasks: Dict[str, asyncio.Task] = {}

    # --- documents ----------------------------------------------------------------
    def list(self) -> List[DocumentView]:
        with Session(self.engine) as db:
            return [DocumentView.of(d) for d in db.exec(select(Document).order_by(col(Document.created_at).desc()))]

    def get(self, doc_id: str) -> Document:
        with Session(self.engine) as db:
            d = db.get(Document, doc_id)
            if d is None:
                raise RagError("document not found", 404)
            return d

    def resume_pending(self) -> None:
        """Re-queue documents left in 'processing' by a restart."""
        with Session(self.engine) as db:
            ids = [d.id for d in db.exec(select(Document).where(Document.status == "processing"))]
        for i in ids:
            self._tasks[i] = asyncio.create_task(self._ingest(i))

    async def upload(self, filename: str, data: bytes) -> DocumentView:
        name = Path(filename or "upload").name[:200]
        ext = Path(name).suffix.lower()
        if ext not in SUPPORTED:
            raise RagError(f"unsupported file type {ext or '(none)'}; use PDF, Word (.docx), PowerPoint (.pptx), .txt or .md", 415)
        if not data:
            raise RagError("the file is empty")
        sha = hashlib.sha256(data).hexdigest()
        with Session(self.engine) as db:
            dup = db.exec(select(Document).where(Document.sha256 == sha, Document.status != "error")).first()
            if dup is not None:
                raise RagError(f"this file is already uploaded as \"{dup.filename}\"", 409)
        doc_id = uuid.uuid4().hex[:12]
        stored = f"{doc_id}{ext}"
        await asyncio.to_thread((self._uploads() / stored).write_bytes, data)
        doc = Document(id=doc_id, filename=name, kind=SUPPORTED[ext], stored_name=stored, size_bytes=len(data), sha256=sha)
        with Session(self.engine) as db:
            db.add(doc)
            db.commit()
            db.refresh(doc)
            view = DocumentView.of(doc)
        self._tasks[doc_id] = asyncio.create_task(self._ingest(doc_id))
        return view

    def _update(self, doc_id: str, **fields) -> None:
        with Session(self.engine) as db:
            d = db.get(Document, doc_id)
            if d is None:
                return
            for k, v in fields.items():
                setattr(d, k, v)
            db.add(d)
            db.commit()

    async def _ingest(self, doc_id: str) -> None:
        t0 = time.monotonic()
        try:
            doc = self.get(doc_id)
            path = self._uploads() / doc.stored_name
            units = await asyncio.to_thread(extract, path)
            chunks = chunk_units(units, size=self.chunk_chars, overlap=self.chunk_chars // 6)
            self._update(doc_id, units=len(units), chunks=len(chunks), chars=sum(len(u.text) for u in units), progress=0.05)
            store = await asyncio.to_thread(self._store)
            await asyncio.to_thread(store.delete, doc_id)  # in case of a re-run after restart
            vectors: List[List[float]] = []
            step = 16
            for i in range(0, len(chunks), step):
                vectors += await self.embedder.embed_texts([DOC_PREFIX + c.text for c in chunks[i : i + step]])
                self._update(doc_id, progress=round(0.05 + 0.9 * min(1.0, (i + step) / len(chunks)), 3))
            await asyncio.to_thread(store.add, doc_id, chunks, vectors)
            self._update(doc_id, status="ready", progress=1.0, error=None)
            log.info("indexed %s: %d units, %d chunks in %.1fs", doc.filename, len(units), len(chunks), time.monotonic() - t0)
        except ExtractError as exc:
            self._update(doc_id, status="error", error=str(exc))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("indexing %s failed", doc_id)
            self._update(doc_id, status="error", error=f"indexing failed: {exc}")
        finally:
            self._tasks.pop(doc_id, None)

    async def delete(self, doc_id: str) -> None:
        doc = self.get(doc_id)
        task = self._tasks.pop(doc_id, None)
        if task:
            task.cancel()
        try:
            store = await asyncio.to_thread(self._store)
            await asyncio.to_thread(store.delete, doc_id)
        except Exception as exc:  # storage offline: still remove the record
            log.warning("could not remove vectors for %s: %s", doc_id, exc)
        (self._uploads() / doc.stored_name).unlink(missing_ok=True)
        with Session(self.engine) as db:
            d = db.get(Document, doc_id)
            if d:
                db.delete(d)
                db.commit()

    # --- retrieval -----------------------------------------------------------------
    async def retrieve(self, question: str, doc_ids: List[str]) -> List[SourceView]:
        with Session(self.engine) as db:
            ready = {d.id: d.filename for d in db.exec(select(Document).where(Document.status == "ready"))}
        scope = [d for d in doc_ids if d in ready] if doc_ids else list(ready)
        if not scope:
            raise RagError("no study material is ready yet. Upload a file first." if not ready else "none of the selected files are ready yet.", 409)
        [vec] = await self.embedder.embed_texts([QUERY_PREFIX + question])
        store = await asyncio.to_thread(self._store)
        hits = await asyncio.to_thread(store.query, vec, self.k, scope if len(scope) < len(ready) else None)
        hits = [h for h in hits if h["similarity"] >= self.min_similarity]
        return [
            SourceView(n=i + 1, document_id=h["doc"], filename=ready.get(h["doc"], "?"), loc=h["loc"], text=h["text"], similarity=h["similarity"])
            for i, h in enumerate(hits)
        ]

    # --- ask (streamed) -------------------------------------------------------------
    async def ask(self, req: AskRequest) -> AsyncIterator[dict]:
        """Yields events: sources, token, done (with the saved record), or error."""
        q = req.question.strip()
        if not q:
            raise RagError("please type a question")
        t0 = time.monotonic()
        sources = await self.retrieve(q, req.document_ids)
        yield {"event": "sources", "data": [s.model_dump() for s in sources]}

        answer, not_found = "", False
        if not sources:
            not_found = True
        else:
            buf, decided = "", False
            gen = self.chat.stream(ask_messages(q, sources))
            try:
                async for tok in gen:
                    if decided:
                        answer += tok
                        yield {"event": "token", "data": tok}
                        continue
                    buf += tok
                    head = buf.lstrip()
                    if NOT_FOUND.startswith(head[: len(NOT_FOUND)]) and len(head) < len(NOT_FOUND):
                        continue  # might still be the sentinel; hold back
                    decided = True
                    if head.startswith(NOT_FOUND):
                        not_found = True
                        break
                    answer = head
                    yield {"event": "token", "data": head}
            finally:
                await gen.aclose()
            if not decided and buf.strip().startswith(NOT_FOUND[:6]):
                not_found = True
            elif not decided and buf.strip():
                answer = buf.strip()
                yield {"event": "token", "data": answer}
            if not answer.strip():
                not_found = True
        if not_found:
            answer = NOT_FOUND_MESSAGE
            for s in sources:
                s.cited = False
        else:
            cited = set(cited_numbers(answer))
            for s in sources:
                s.cited = s.n in cited
        rec = AskRecord(
            question=q, answer=answer.strip(), not_in_material=not_found,
            sources_json=json.dumps([s.model_dump() for s in sources]), document_ids_json=json.dumps(req.document_ids),
            model=None if not sources else self.model_name(), seconds=round(time.monotonic() - t0, 1),
        )
        with Session(self.engine) as db:
            db.add(rec)
            db.commit()
            db.refresh(rec)
            yield {"event": "done", "data": AskView.of(rec).model_dump()}

    def history(self, limit: int = 50) -> List[AskView]:
        with Session(self.engine) as db:
            rows = db.exec(select(AskRecord).order_by(col(AskRecord.created_at).desc()).limit(limit))
            return [AskView.of(r) for r in rows]

    def clear_history(self) -> int:
        with Session(self.engine) as db:
            rows = list(db.exec(select(AskRecord)))
            for r in rows:
                db.delete(r)
            db.commit()
            return len(rows)

    # --- summaries (streamed, cached) ---------------------------------------------------
    async def summarize(self, doc_id: str, refresh: bool = False) -> AsyncIterator[dict]:
        """Yields: progress {done, total}, token, done {summary}. Long files: summarise parts, then combine."""
        doc = self.get(doc_id)
        if doc.status != "ready":
            raise RagError("this file isn't ready yet", 409)
        if doc.summary and not refresh:
            yield {"event": "done", "data": {"summary": doc.summary, "cached": True, "model": doc.summary_model}}
            return
        store = await asyncio.to_thread(self._store)
        rows = await asyncio.to_thread(store.doc_chunks, doc_id)
        # Rebuild parts from chunks (drop overlap duplicates roughly by skipping repeated leading text).
        parts: List[tuple] = []  # (label, text)
        cur, first_loc, last_loc = "", None, None
        for r in rows:
            if cur and len(cur) + len(r["text"]) > self.summary_part_chars:
                parts.append((f"{first_loc}–{last_loc}" if first_loc != last_loc else first_loc, cur))
                cur, first_loc = "", None
            first_loc = first_loc or r["loc"]
            last_loc = r["loc"]
            cur += r["text"] + "\n"
        if cur:
            parts.append((f"{first_loc}–{last_loc}" if first_loc != last_loc else first_loc, cur))

        if len(parts) == 1:
            messages = summary_messages(doc.filename, parts[0][1])
        else:
            partials = []
            for i, (label, text) in enumerate(parts):
                yield {"event": "progress", "data": {"done": i, "total": len(parts) + 1, "label": label}}
                partials.append(f"({label})\n" + (await self.chat.complete(summary_messages(doc.filename, text, part=label), max_tokens=300)).strip())
            yield {"event": "progress", "data": {"done": len(parts), "total": len(parts) + 1, "label": "combining"}}
            messages = combine_messages(doc.filename, partials)
        summary = ""
        async for tok in self.chat.stream(messages, max_tokens=900):
            summary += tok
            yield {"event": "token", "data": tok}
        summary = summary.strip()
        self._update(doc_id, summary=summary, summary_model=self.model_name(), summary_at=utcnow())
        yield {"event": "done", "data": {"summary": summary, "cached": False, "model": self.model_name()}}

    async def close(self) -> None:
        for t in list(self._tasks.values()):
            t.cancel()
