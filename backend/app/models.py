"""SQLite tables (SQLModel) for Phase 3: study sessions, engagement history, alerts, settings.

Privacy: only numbers derived on the Jetson are stored (score, state durations),
aggregated into 5-second buckets. Never images.
Times are stored as UTC.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field as PField
from sqlmodel import Field, SQLModel

from app.services.alerts import AlertSettings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StudySession(SQLModel, table=True):
    id: str = Field(primary_key=True)
    title: Optional[str] = None
    status: str = Field(default="active", index=True)  # active | ended
    started_at: datetime = Field(default_factory=utcnow, index=True)
    ended_at: Optional[datetime] = None
    camera: bool = True  # attention monitoring requested for this session

    # Pomodoro configuration, frozen at start
    focus_minutes: float = 25
    short_break_minutes: float = 5
    long_break_minutes: float = 15
    long_break_every: int = 4

    # Timer state (server-side; survives a backend restart)
    phase: str = "focus"  # focus | short_break | long_break
    phase_started_at: datetime = Field(default_factory=utcnow)  # wall time the current run of the phase began
    phase_elapsed_s: float = 0.0  # elapsed before the last pause
    paused: bool = False
    waiting: bool = False  # paused automatically at a phase boundary (auto-start off)
    pomodoros_completed: int = 0

    # Totals (focus/break include only finished phase runs; live values are added by the service)
    focus_seconds: float = 0.0
    break_seconds: float = 0.0
    alerts_count: int = 0

    # Attention totals over monitored focus time
    monitored_seconds: float = 0.0
    score_seconds: float = 0.0  # ∑ score × dt → average = score_seconds / monitored_seconds
    focused_seconds: float = 0.0
    decreasing_seconds: float = 0.0
    low_seconds: float = 0.0
    distracted_seconds: float = 0.0
    away_seconds: float = 0.0


class EngagementBucket(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, foreign_key="studysession.id")
    start: datetime = Field(index=True)
    seconds: float
    samples: int
    avg_score: float
    face_ratio: float
    focused_s: float = 0.0
    decreasing_s: float = 0.0
    low_s: float = 0.0
    distracted_s: float = 0.0
    away_s: float = 0.0
    activity: str = "unknown"  # most frequent activity in the bucket


class AlertRecord(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: Optional[str] = Field(default=None, index=True, foreign_key="studysession.id")
    created_at: datetime = Field(default_factory=utcnow, index=True)
    kind: str  # low_attention | distracted | away | phase
    reason: str = ""
    message: str
    acknowledged: bool = False


class SettingsRow(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str  # JSON


# --- settings (API + storage) -----------------------------------------------------------


class PomodoroSettings(BaseModel):
    focus_minutes: float = PField(default=25, ge=1, le=180)
    short_break_minutes: float = PField(default=5, ge=1, le=60)
    long_break_minutes: float = PField(default=15, ge=1, le=120)
    long_break_every: int = PField(default=4, ge=1, le=12)
    auto_start_breaks: bool = True
    auto_start_focus: bool = False  # after a break, wait for the student to press Resume


class AppSettings(BaseModel):
    pomodoro: PomodoroSettings = PomodoroSettings()
    alerts: AlertSettings = AlertSettings()
    camera_during_sessions: bool = True
    desktop_notifications: bool = PField(default=True, description="Also show alerts as Ubuntu desktop notifications (notify-send)")


# --- Phase 4: study material + Ask mode ------------------------------------------------


class Document(SQLModel, table=True):
    """An uploaded file. The file itself is on the Data partition; chunks + vectors are in Chroma."""

    id: str = Field(primary_key=True)
    filename: str
    kind: str  # PDF | Word | PowerPoint | Text | Markdown
    stored_name: str  # file name inside the uploads folder
    size_bytes: int
    sha256: str = Field(index=True)
    status: str = Field(default="processing", index=True)  # processing | ready | error
    error: Optional[str] = None
    progress: float = 0.0  # 0–1 while processing
    units: int = 0  # pages / slides / sections
    chunks: int = 0
    chars: int = 0
    created_at: datetime = Field(default_factory=utcnow, index=True)
    summary: Optional[str] = None
    summary_model: Optional[str] = None
    summary_at: Optional[datetime] = None


class AskRecord(SQLModel, table=True):
    """One question and its answer (Ask history)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    question: str
    answer: str = ""
    not_in_material: bool = False
    sources_json: str = "[]"  # list of SourceView dicts
    document_ids_json: str = "[]"  # scope the question was asked in ([] = all)
    model: Optional[str] = None
    seconds: Optional[float] = None


# --- Phase 5: quizzes -----------------------------------------------------------------------


class Quiz(SQLModel, table=True):
    id: str = Field(primary_key=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    title: str
    document_ids_json: str = "[]"
    count: int  # questions requested
    status: str = Field(default="generating", index=True)  # generating | ready | partial | error | cancelled
    error: Optional[str] = None
    model: Optional[str] = None
    generation_seconds: Optional[float] = None
    finished_at: Optional[datetime] = None  # all generated questions answered


class QuizQuestion(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    quiz_id: str = Field(index=True, foreign_key="quiz.id")
    idx: int
    question: str
    options_json: str  # 4 options, already shuffled
    answer: int  # index of the correct option (never sent before the user answers)
    explanation: str
    document_id: str
    filename: str
    loc: str
    chunk_id: str = Field(index=True)  # "<doc>:<seq>", to vary chunks between quizzes
    source_text: str
    choice: Optional[int] = None
    answered_at: Optional[datetime] = None
