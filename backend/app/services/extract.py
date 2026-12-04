"""Text extraction and chunking for uploaded study material (pure functions, no I/O beyond reading the file).

Each format is turned into ordered *units* with a human-readable location label,
used in citations: PDF → "p. 3", PowerPoint → "slide 4", Word/Markdown → the
nearest heading, plain text → "part 2".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

SUPPORTED = {".pdf": "PDF", ".docx": "Word", ".pptx": "PowerPoint", ".txt": "Text", ".md": "Markdown"}


class ExtractError(ValueError):
    pass


@dataclass
class Unit:
    index: int  # order within the document
    loc: str  # "p. 3", "slide 2", "Introduction", …
    text: str


@dataclass
class Chunk:
    unit: int
    loc: str
    seq: int  # order within the whole document
    text: str


def _clean(s: str) -> str:
    s = s.replace("\x00", "").replace("­", "")
    s = re.sub(r"-\n(?=[a-z])", "", s)  # re-join words hyphenated across lines
    s = re.sub(r"[ \t\f\v]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _pdf(path: Path) -> List[Unit]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            reader.decrypt("")
        return [Unit(i, f"p. {i + 1}", _clean(page.extract_text() or "")) for i, page in enumerate(reader.pages)]
    except Exception as exc:  # pypdf raises many types for damaged files
        raise ExtractError(f"could not read this PDF ({exc.__class__.__name__}: {exc})") from exc


def _pptx(path: Path) -> List[Unit]:
    from pptx import Presentation

    units = []
    for i, slide in enumerate(Presentation(str(path)).slides):
        parts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                parts.append(shape.text_frame.text)
            elif getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    parts.append(" | ".join(c.text for c in row.cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append("Notes: " + notes)
        units.append(Unit(i, f"slide {i + 1}", _clean("\n".join(parts))))
    return units


def _sections(lines: List[tuple]) -> List[Unit]:
    """Group (is_heading, text) lines into sections labelled by their heading."""
    units: List[Unit] = []
    label, buf = None, []

    def flush():
        text = _clean("\n".join(buf))
        if text:
            units.append(Unit(len(units), label or f"part {len(units) + 1}", text))

    for is_heading, text in lines:
        if is_heading:
            flush()
            label, buf = text.strip()[:80], [text]
        else:
            buf.append(text)
    flush()
    return units


def _docx(path: Path) -> List[Unit]:
    import docx

    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise ExtractError(f"could not read this Word file ({exc})") from exc
    lines = []
    for p in d.paragraphs:
        style = (p.style.name or "").lower() if p.style is not None else ""
        lines.append((style.startswith("heading") or style == "title", p.text))
    for t in d.tables:
        for row in t.rows:
            lines.append((False, " | ".join(c.text for c in row.cells)))
    return _sections(lines)


def _text(path: Path, markdown: bool) -> List[Unit]:
    raw = path.read_bytes().decode("utf-8", errors="replace")
    if markdown:
        units = _sections([(bool(re.match(r"^#{1,3} ", ln)), ln.lstrip("# ") if re.match(r"^#{1,3} ", ln) else ln) for ln in raw.splitlines()])
        if units:
            return units
    # plain text: ~4000-character parts on paragraph boundaries
    units, buf = [], ""
    for para in re.split(r"\n\s*\n", raw):
        if buf and len(buf) + len(para) > 4000:
            units.append(Unit(len(units), f"part {len(units) + 1}", _clean(buf)))
            buf = ""
        buf += para + "\n\n"
    if buf.strip():
        units.append(Unit(len(units), f"part {len(units) + 1}", _clean(buf)))
    return units


def extract(path: Path) -> List[Unit]:
    ext = path.suffix.lower()
    if ext not in SUPPORTED:
        raise ExtractError(f"unsupported file type {ext or '(none)'}; use PDF, Word (.docx), PowerPoint (.pptx), .txt or .md")
    if ext == ".pdf":
        units = _pdf(path)
    elif ext == ".pptx":
        units = _pptx(path)
    elif ext == ".docx":
        units = _docx(path)
    else:
        units = _text(path, markdown=ext == ".md")
    if sum(len(u.text) for u in units) < 20:
        hint = " It may be a scanned document (images of text); text recognition (OCR) isn't supported yet." if ext == ".pdf" else ""
        raise ExtractError("no readable text found." + hint)
    return units


_SENT = re.compile(r"(?<=[.!?])\s+|\n+")


def chunk_units(units: List[Unit], size: int = 1200, overlap: int = 200) -> List[Chunk]:
    """Split each unit into ~``size``-character chunks on sentence boundaries, with overlap.

    Chunks never span two units, so every chunk has exactly one citation location.
    """
    chunks: List[Chunk] = []
    for u in units:
        if not u.text.strip():
            continue
        pieces = [p.strip() for p in _SENT.split(u.text) if p.strip()]
        # hard-split very long "sentences" (tables, code)
        flat: List[str] = []
        for p in pieces:
            while len(p) > size:
                flat.append(p[:size])
                p = p[size - overlap :]
            flat.append(p)
        cur: List[str] = []
        cur_len = 0
        for p in flat:
            if cur and cur_len + len(p) + 1 > size:
                chunks.append(Chunk(u.index, u.loc, len(chunks), " ".join(cur)))
                # carry trailing sentences as overlap
                keep: List[str] = []
                k = 0
                for s in reversed(cur):
                    if k + len(s) > overlap:
                        break
                    keep.insert(0, s)
                    k += len(s) + 1
                cur, cur_len = keep, k
            cur.append(p)
            cur_len += len(p) + 1
        if cur:
            text = " ".join(cur)
            # skip a tail that is only overlap already present in the previous chunk
            if not (chunks and chunks[-1].unit == u.index and text in chunks[-1].text):
                chunks.append(Chunk(u.index, u.loc, len(chunks), text))
    return chunks
