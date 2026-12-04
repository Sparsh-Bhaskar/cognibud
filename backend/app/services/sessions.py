"""Study sessions with a server-side Pomodoro timer, engagement history and alerts.

* The timer lives here, not in the browser: it keeps running with the tab closed
  and survives a backend restart (state is in SQLite; elapsed time is derived
  from wall-clock timestamps).
* The timer works without the camera. When the session wants attention
  monitoring, the camera runs only during focus phases that are not paused.
* Engagement samples (≈5 Hz) are condensed into 5-second buckets; durations use
  the Jetson's own timestamps (its clock can be wrong, but differences are fine),
  stored times use the laptop clock.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from cognibud_contracts import EngagementSample, MonitorState
from pydantic import BaseModel
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from app.models import AlertRecord, AppSettings, EngagementBucket, SettingsRow, StudySession, utcnow
from app.services.alerts import AlertPolicy
from app.services.live import DesktopNotifier, EventHub
from app.services.vision_client import VisionClient

log = logging.getLogger(__name__)

BUCKET_SECONDS = 5.0
MAX_SAMPLE_GAP = 1.0  # longer gaps between samples (vision hiccup) are not counted
MONITOR_RETRY_SECONDS = 10.0
STATES = ("focused", "decreasing", "low", "distracted", "away")


class SessionError(Exception):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


class StartRequest(BaseModel):
    title: Optional[str] = None
    camera: Optional[bool] = None  # default: settings.camera_during_sessions
    focus_minutes: Optional[float] = None  # defaults from settings.pomodoro
    short_break_minutes: Optional[float] = None
    long_break_minutes: Optional[float] = None
    long_break_every: Optional[int] = None


class LiveAttention(BaseModel):
    score: float
    state: str
    activity: str
    face_present: bool


class SessionView(BaseModel):
    id: str
    title: Optional[str]
    status: str
    started_at: datetime
    ended_at: Optional[datetime]
    camera: bool
    phase: str
    pomodoro_number: int  # 1-based number of the current/last focus phase
    paused: bool
    waiting: bool
    phase_seconds: float
    phase_elapsed: float
    phase_remaining: float
    focus_minutes: float
    short_break_minutes: float
    long_break_minutes: float
    long_break_every: int
    pomodoros_completed: int
    focus_seconds: float
    break_seconds: float
    alerts_count: int
    monitoring: bool  # camera monitoring is running for this session right now
    monitoring_error: Optional[str] = None
    live: Optional[LiveAttention] = None
    avg_score: Optional[float] = None
    monitored_seconds: float
    focused_seconds: float
    decreasing_seconds: float
    low_seconds: float
    distracted_seconds: float
    away_seconds: float


class BucketView(BaseModel):
    start: datetime
    seconds: float
    avg_score: float
    face_ratio: float
    state: str  # state with the most time in the bucket
    activity: str


class AlertView(BaseModel):
    id: int
    session_id: Optional[str]
    created_at: datetime
    kind: str
    reason: str
    message: str
    acknowledged: bool


class SessionDetail(BaseModel):
    session: SessionView
    buckets: List[BucketView]
    alerts: List[AlertView]


class TodayStats(BaseModel):
    date: str
    sessions: int
    focus_seconds: float
    pomodoros_completed: int
    alerts: int
    avg_score: Optional[float]
    monitored_seconds: float
    attentive_seconds: float  # focused + decreasing
    low_seconds: float  # low + distracted
    away_seconds: float


class _Bucket:
    def __init__(self, start: datetime) -> None:
        self.start = start
        self.seconds = 0.0
        self.samples = 0
        self.score_s = 0.0
        self.face_s = 0.0
        self.states: Dict[str, float] = {s: 0.0 for s in STATES}
        self.activities: Counter = Counter()


class SessionService:
    def __init__(
        self,
        engine: Engine,
        vision: Optional[VisionClient],
        hub: Optional[EventHub] = None,
        notifier: Optional[DesktopNotifier] = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.engine = engine
        self.vision = vision
        self.hub = hub or EventHub()
        self.notifier = notifier
        self.clock = clock
        self.lock = asyncio.Lock()
        self.settings = self._load_settings()
        self.active: Optional[StudySession] = self._load_active()
        self.policy = AlertPolicy(self.settings.alerts)
        self.monitoring_error: Optional[str] = None
        self._next_monitor_try = 0.0
        self._feed_key: Optional[tuple] = None
        self._last_seq = -1
        self._last_t: Optional[float] = None
        self._bucket: Optional[_Bucket] = None
        self._task: Optional[asyncio.Task] = None

    # --- lifecycle -------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="session-service")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.active is not None:
            self._flush_bucket()
            self._save(self.active)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("session tick failed")
            await asyncio.sleep(1.0)

    # --- persistence -----------------------------------------------------------------------
    def _db(self) -> Session:
        return Session(self.engine, expire_on_commit=False)

    def _save(self, *objs) -> None:
        with self._db() as db:
            for o in objs:
                db.merge(o)
            db.commit()

    def _load_active(self) -> Optional[StudySession]:
        with self._db() as db:
            return db.exec(select(StudySession).where(StudySession.status == "active")
                           .order_by(col(StudySession.started_at).desc())).first()

    def _load_settings(self) -> AppSettings:
        with self._db() as db:
            row = db.get(SettingsRow, "app")
        if row is None:
            return AppSettings()
        try:
            return AppSettings.model_validate_json(row.value)
        except Exception:
            log.warning("stored settings invalid; using defaults")
            return AppSettings()

    def update_settings(self, new: AppSettings) -> AppSettings:
        self.settings = new
        self.policy.settings = new.alerts
        self._save(SettingsRow(key="app", value=new.model_dump_json()))
        return new

    # --- timer maths -----------------------------------------------------------------------
    @staticmethod
    def phase_seconds(s: StudySession) -> float:
        minutes = {"focus": s.focus_minutes, "short_break": s.short_break_minutes,
                   "long_break": s.long_break_minutes}[s.phase]
        return minutes * 60.0

    def phase_elapsed(self, s: StudySession, now: Optional[datetime] = None) -> float:
        if s.paused or s.status != "active":
            return s.phase_elapsed_s
        now = now or self.clock()
        return s.phase_elapsed_s + max(0.0, (now - _aware(s.phase_started_at)).total_seconds())

    def _live_totals(self, s: StudySession, now: datetime) -> tuple:
        el = self.phase_elapsed(s, now) if s.status == "active" else 0.0
        focus = s.focus_seconds + (el if s.phase == "focus" else 0.0)
        brk = s.break_seconds + (el if s.phase != "focus" else 0.0)
        return focus, brk

    # --- commands ---------------------------------------------------------------------------
    async def start_session(self, req: StartRequest) -> SessionView:
        async with self.lock:
            if self.active is not None:
                raise SessionError("a study session is already running; end it first")
            p = self.settings.pomodoro
            now = self.clock()
            s = StudySession(
                id=f"s-{now.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}",
                title=(req.title or "").strip() or None,
                started_at=now,
                camera=self.settings.camera_during_sessions if req.camera is None else req.camera,
                focus_minutes=req.focus_minutes or p.focus_minutes,
                short_break_minutes=req.short_break_minutes or p.short_break_minutes,
                long_break_minutes=req.long_break_minutes or p.long_break_minutes,
                long_break_every=req.long_break_every or p.long_break_every,
                phase="focus", phase_started_at=now,
            )
            self._save(s)
            self.active = s
            self._reset_feed()
            self.policy.reset()
            log.info("study session %s started", s.id)
            await self._reconcile_monitoring(force=True)
            return self._publish()

    async def pause(self) -> SessionView:
        async with self.lock:
            s = self._require_active()
            if not s.paused:
                now = self.clock()
                s.phase_elapsed_s = self.phase_elapsed(s, now)
                s.paused = True
                self._save(s)
                self.policy.reset()
            await self._reconcile_monitoring(force=True)
            return self._publish()

    async def resume(self) -> SessionView:
        async with self.lock:
            s = self._require_active()
            if s.paused:
                s.paused = s.waiting = False
                s.phase_started_at = self.clock()
                self._save(s)
                self.policy.reset()
            await self._reconcile_monitoring(force=True)
            return self._publish()

    async def skip(self) -> SessionView:
        """End the current phase now (a skipped focus phase does not count as a Pomodoro)."""
        async with self.lock:
            s = self._require_active()
            self._advance(s, self.clock(), completed=False)
            await self._reconcile_monitoring(force=True)
            return self._publish()

    async def end_session(self) -> SessionView:
        async with self.lock:
            s = self._require_active()
            now = self.clock()
            el = self.phase_elapsed(s, now)
            if s.phase == "focus":
                s.focus_seconds += el
            else:
                s.break_seconds += el
            s.phase_elapsed_s = 0.0
            s.status, s.ended_at, s.paused, s.waiting = "ended", now, False, False
            self._flush_bucket()
            self._save(s)
            self.active = None
            await self._stop_monitoring_if_ours(s.id)
            log.info("study session %s ended (focus %.0f s, %d pomodoros)", s.id, s.focus_seconds, s.pomodoros_completed)
            self._publish()
            return self.view(s)

    def _require_active(self) -> StudySession:
        if self.active is None:
            raise SessionError("no study session is running", 404)
        return self.active

    # --- phases -----------------------------------------------------------------------------
    def _advance(self, s: StudySession, now: datetime, completed: bool) -> None:
        el = min(self.phase_elapsed(s, now), self.phase_seconds(s))
        p = self.settings.pomodoro
        if s.phase == "focus":
            s.focus_seconds += el
            if completed:
                s.pomodoros_completed += 1
            long = completed and s.pomodoros_completed % s.long_break_every == 0
            s.phase = "long_break" if long else "short_break"
            auto = p.auto_start_breaks
            mins = s.long_break_minutes if long else s.short_break_minutes
            title = f"Pomodoro {s.pomodoros_completed} done" if completed else "Focus phase skipped"
            body = f"Time for a {mins:g}-minute {'long ' if long else ''}break." + ("" if auto else " Press Start break when ready.")
        else:
            s.break_seconds += el
            s.phase = "focus"
            auto = p.auto_start_focus
            title = "Break's over"
            body = f"Next: focus for {s.focus_minutes:g} minutes." + (" Starting now." if auto else " Press Resume when you're ready.")
        s.phase_elapsed_s = 0.0
        s.phase_started_at = now
        s.paused = s.waiting = not auto
        self._flush_bucket()
        self._save(s)
        self.policy.reset()
        self._reset_feed()
        self.hub.publish({"type": "phase", "data": {"phase": s.phase, "title": title, "message": body}})
        if self.notifier is not None and self.settings.desktop_notifications:
            self.notifier.notify(title, body)
        log.info("session %s → %s (%s)", s.id, s.phase, "running" if auto else "waiting")

    # --- periodic work ----------------------------------------------------------------------
    async def tick(self) -> None:
        async with self.lock:
            s = self.active
            if s is not None and not s.paused:
                now = self.clock()
                if self.phase_elapsed(s, now) >= self.phase_seconds(s):
                    self._advance(s, now, completed=True)
            await self._reconcile_monitoring()
            await self._ingest()
            self._publish()

    def _wants_camera(self, s: Optional[StudySession]) -> bool:
        return (s is not None and s.status == "active" and s.camera and self.settings.camera_during_sessions
                and s.phase == "focus" and not s.paused and self.vision is not None)

    def _monitoring_ours(self, session_id: Optional[str]) -> bool:
        v = self.vision
        return (v is not None and v.connected and v.status is not None and session_id is not None
                and v.status.monitor == MonitorState.running and v.status.session_id == session_id)

    async def _reconcile_monitoring(self, force: bool = False) -> None:
        s = self.active
        if self.vision is None:
            return
        if self._wants_camera(s):
            assert s is not None
            if self._monitoring_ours(s.id):
                self.monitoring_error = None
                return
            if not self.vision.connected:
                self.monitoring_error = "Jetson not connected: the timer runs, attention isn't tracked"
                return
            if not force and time.monotonic() < self._next_monitor_try:
                return
            try:
                await self.vision.start_monitoring(s.id)
                self.monitoring_error = None
            except Exception as exc:
                self.monitoring_error = f"camera could not start: {exc}"
                self._next_monitor_try = time.monotonic() + MONITOR_RETRY_SECONDS
                log.warning("session %s: %s", s.id, self.monitoring_error)
        else:
            self.monitoring_error = None
            if s is not None:
                await self._stop_monitoring_if_ours(s.id)

    async def _stop_monitoring_if_ours(self, session_id: str) -> None:
        if self._monitoring_ours(session_id):
            try:
                await self.vision.stop_monitoring()  # type: ignore[union-attr]
            except Exception as exc:
                log.warning("could not stop monitoring: %s", exc)

    # --- engagement ingestion ------------------------------------------------------------------
    def _reset_feed(self) -> None:
        self._flush_bucket()
        self._feed_key, self._last_seq, self._last_t = None, -1, None

    async def _ingest(self) -> None:
        s = self.active
        if s is None or not self._wants_camera(s) or not self._monitoring_ours(s.id):
            return
        st = self.vision.status  # type: ignore[union-attr]
        key = (st.session_id, st.started_at)
        if key != self._feed_key:
            self._feed_key, self._last_seq, self._last_t = key, -1, None
        try:
            items = await self.vision.recent(self._last_seq)  # type: ignore[union-attr]
        except Exception as exc:
            log.debug("engagement fetch failed: %s", exc)
            return
        offset = self.vision.clock_offset_s or 0.0  # type: ignore[union-attr]
        for raw in items:
            sample = EngagementSample.model_validate(raw)
            self._last_seq = max(self._last_seq, sample.seq)
            if sample.session_id != s.id:
                continue
            self._add_sample(s, sample, offset)

    def _add_sample(self, s: StudySession, sample: EngagementSample, offset: float) -> None:
        t = sample.ts.timestamp()
        dt = 1.0 / 5.0 if self._last_t is None else t - self._last_t
        self._last_t = t
        if dt <= 0:
            return
        dt = min(dt, MAX_SAMPLE_GAP)
        state = sample.state.value
        laptop_time = sample.ts - timedelta(seconds=offset)

        if self._bucket is None:
            self._bucket = _Bucket(laptop_time)
        b = self._bucket
        b.seconds += dt
        b.samples += 1
        b.score_s += sample.score_smoothed * dt
        b.face_s += dt if sample.face_present else 0.0
        b.states[state] = b.states.get(state, 0.0) + dt
        b.activities[sample.activity.value] += 1

        s.monitored_seconds += dt
        s.score_seconds += sample.score_smoothed * dt
        attr = f"{state}_seconds"
        if hasattr(s, attr):
            setattr(s, attr, getattr(s, attr) + dt)

        event = self.policy.feed(t, sample.score_smoothed, state, sample.activity.value)
        if event is not None:
            rec = AlertRecord(session_id=s.id, created_at=self.clock(), kind=event.kind, reason=event.reason,
                              message=event.message)
            with self._db() as db:
                db.add(rec)
                db.commit()
                db.refresh(rec)
            s.alerts_count += 1
            self._save(s)
            self.hub.publish({"type": "alert", "data": _alert_view(rec).model_dump(mode="json")})
            if self.notifier is not None and self.settings.desktop_notifications:
                self.notifier.notify("Cognibud", event.message, urgent=False)
            log.info("alert %s/%s for session %s", event.kind, event.reason, s.id)

        if b.seconds >= BUCKET_SECONDS:
            self._flush_bucket()
            self._save(s)

    def _flush_bucket(self) -> None:
        b, self._bucket = self._bucket, None
        s = self.active
        if b is None or s is None or b.seconds <= 0:
            return
        row = EngagementBucket(
            session_id=s.id, start=b.start, seconds=round(b.seconds, 2), samples=b.samples,
            avg_score=round(b.score_s / b.seconds, 4), face_ratio=round(b.face_s / b.seconds, 3),
            focused_s=round(b.states["focused"], 2), decreasing_s=round(b.states["decreasing"], 2),
            low_s=round(b.states["low"], 2), distracted_s=round(b.states["distracted"], 2),
            away_s=round(b.states["away"], 2),
            activity=b.activities.most_common(1)[0][0] if b.activities else "unknown",
        )
        with self._db() as db:
            db.add(row)
            db.commit()

    # --- views ---------------------------------------------------------------------------------
    def view(self, s: StudySession) -> SessionView:
        now = self.clock()
        total = self.phase_seconds(s)
        el = min(self.phase_elapsed(s, now), total) if s.status == "active" else 0.0
        focus, brk = self._live_totals(s, now)
        live = None
        ours = s.status == "active" and self._monitoring_ours(s.id)
        latest = self.vision.latest if (ours and self.vision is not None) else None
        if latest is not None and latest.session_id == s.id:
            live = LiveAttention(score=latest.score_smoothed, state=latest.state.value,
                                 activity=latest.activity.value, face_present=latest.face_present)
        return SessionView(
            id=s.id, title=s.title, status=s.status, started_at=_aware(s.started_at),
            ended_at=_aware(s.ended_at) if s.ended_at else None, camera=s.camera, phase=s.phase,
            pomodoro_number=s.pomodoros_completed + (1 if s.phase == "focus" else 0) or 1,
            paused=s.paused, waiting=s.waiting, phase_seconds=total, phase_elapsed=round(el, 1),
            phase_remaining=round(max(0.0, total - el), 1), focus_minutes=s.focus_minutes,
            short_break_minutes=s.short_break_minutes, long_break_minutes=s.long_break_minutes,
            long_break_every=s.long_break_every, pomodoros_completed=s.pomodoros_completed,
            focus_seconds=round(focus, 1), break_seconds=round(brk, 1), alerts_count=s.alerts_count,
            monitoring=ours, monitoring_error=self.monitoring_error if s.status == "active" else None, live=live,
            avg_score=round(s.score_seconds / s.monitored_seconds, 3) if s.monitored_seconds > 0 else None,
            monitored_seconds=round(s.monitored_seconds, 1), focused_seconds=round(s.focused_seconds, 1),
            decreasing_seconds=round(s.decreasing_seconds, 1), low_seconds=round(s.low_seconds, 1),
            distracted_seconds=round(s.distracted_seconds, 1), away_seconds=round(s.away_seconds, 1),
        )

    def current(self) -> Optional[SessionView]:
        return self.view(self.active) if self.active is not None else None

    def _publish(self) -> SessionView:
        v = self.current()
        self.hub.publish({"type": "session", "data": v.model_dump(mode="json") if v else None})
        return v  # type: ignore[return-value]

    def history(self, limit: int = 50) -> List[SessionView]:
        with self._db() as db:
            rows = db.exec(select(StudySession).order_by(col(StudySession.started_at).desc()).limit(limit)).all()
        return [self.view(self.active if (self.active and r.id == self.active.id) else r) for r in rows]

    def detail(self, session_id: str) -> SessionDetail:
        with self._db() as db:
            s = db.get(StudySession, session_id)
            if s is None:
                raise SessionError("session not found", 404)
            buckets = db.exec(select(EngagementBucket).where(EngagementBucket.session_id == session_id)
                              .order_by(col(EngagementBucket.start))).all()
            alerts = db.exec(select(AlertRecord).where(AlertRecord.session_id == session_id)
                             .order_by(col(AlertRecord.created_at))).all()
        if self.active is not None and self.active.id == session_id:
            s = self.active
        return SessionDetail(session=self.view(s), buckets=[_bucket_view(b) for b in buckets],
                             alerts=[_alert_view(a) for a in alerts])

    def alerts(self, limit: int = 50) -> List[AlertView]:
        with self._db() as db:
            rows = db.exec(select(AlertRecord).order_by(col(AlertRecord.created_at).desc()).limit(limit)).all()
        return [_alert_view(a) for a in rows]

    def acknowledge(self, alert_id: int) -> AlertView:
        with self._db() as db:
            a = db.get(AlertRecord, alert_id)
            if a is None:
                raise SessionError("alert not found", 404)
            a.acknowledged = True
            db.add(a)
            db.commit()
            db.refresh(a)
        return _alert_view(a)

    def today(self) -> TodayStats:
        local_now = self.clock().astimezone()
        midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        with self._db() as db:
            rows = db.exec(select(StudySession).where(StudySession.started_at >= midnight.astimezone(timezone.utc))).all()
        now = self.clock()
        focus = pomos = alerts = mon = score = att = low = away = 0.0
        for r in rows:
            r = self.active if (self.active and r.id == self.active.id) else r
            focus += self._live_totals(r, now)[0]
            pomos += r.pomodoros_completed
            alerts += r.alerts_count
            mon += r.monitored_seconds
            score += r.score_seconds
            att += r.focused_seconds + r.decreasing_seconds
            low += r.low_seconds + r.distracted_seconds
            away += r.away_seconds
        return TodayStats(date=midnight.date().isoformat(), sessions=len(rows), focus_seconds=round(focus, 1),
                          pomodoros_completed=int(pomos), alerts=int(alerts),
                          avg_score=round(score / mon, 3) if mon > 0 else None, monitored_seconds=round(mon, 1),
                          attentive_seconds=round(att, 1), low_seconds=round(low, 1), away_seconds=round(away, 1))


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; everything stored is UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _bucket_view(b: EngagementBucket) -> BucketView:
    states = {"focused": b.focused_s, "decreasing": b.decreasing_s, "low": b.low_s,
              "distracted": b.distracted_s, "away": b.away_s}
    return BucketView(start=_aware(b.start), seconds=b.seconds, avg_score=b.avg_score, face_ratio=b.face_ratio,
                      state=max(states, key=lambda k: states[k]), activity=b.activity)


def _alert_view(a: AlertRecord) -> AlertView:
    return AlertView(id=a.id or 0, session_id=a.session_id, created_at=_aware(a.created_at), kind=a.kind,
                     reason=a.reason, message=a.message, acknowledged=a.acknowledged)


__all__ = ["SessionService", "SessionError", "StartRequest", "SessionView", "SessionDetail", "AlertView",
           "TodayStats"]
