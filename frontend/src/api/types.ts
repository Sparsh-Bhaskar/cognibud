// Mirrors contracts/cognibud_contracts (Pydantic). Keep in sync; later this can
// be generated from the backend's OpenAPI schema.

export type ModuleState = "ok" | "degraded" | "offline" | "disabled" | "planned" | "error";

export interface ModuleStatus {
  name: string;
  state: ModuleState;
  detail: string | null;
  info: Record<string, unknown>;
}

export interface SystemStatus {
  service: string;
  version: string;
  time: string;
  modules: Record<string, ModuleStatus>;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  time: string;
}

export type AttentionState = "focused" | "decreasing" | "low" | "distracted" | "away" | "unknown";
export type Activity = "screen" | "notes" | "looking_away" | "phone" | "eyes_closed" | "absent" | "unknown";
export type MonitorState = "idle" | "running" | "error";

export interface EngagementSample {
  ts: string;
  seq: number;
  session_id: string | null;
  face_present: boolean;
  eye_openness: number | null;
  gaze_on_screen: number | null;
  presence_ratio: number;
  blink_count: number;
  ear: number | null;
  head_yaw_deg: number | null;
  head_pitch_deg: number | null;
  score_raw: number;
  score_smoothed: number;
  state: AttentionState;
  away_seconds: number;
  activity: Activity;
  activity_seconds: number;
  phone_visible: boolean | null;
  eyes_closed_seconds: number;
  looking_away_seconds: number;
  debug: Record<string, number>;
}

export interface VisionHealth {
  status: string;
  service: string;
  version: string;
  api_version: string;
  time: string;
  uptime_seconds: number;
  source: string;
}

export interface VisionStatus {
  api_version: string;
  source: string;
  source_ready: boolean;
  source_detail: string | null;
  monitor: MonitorState;
  session_id: string | null;
  started_at: string | null;
  samples_emitted: number;
  effective_hz: number | null;
  last_error: string | null;
  calibration: Calibration | null;
  calibrated: boolean;
  source_stats: Record<string, unknown>;
}

export type CalibrationStep = "screen" | "closed" | "notes";

export interface EyeRefs {
  ear: number;
  pitch_deg: number | null;
  yaw_deg: number | null;
  samples: number;
}

export interface Calibration {
  ear_open: number;
  yaw_deg: number;
  pitch_deg: number;
  samples: number;
  created_at: string | null;
  source: "default" | "calibrated" | "mock";
  screen: EyeRefs | null;
  closed: EyeRefs | null;
  notes: EyeRefs | null;
  steps_done: CalibrationStep[];
  warnings: string[];
  version: number;
  eye_model_accuracy: number | null;
}

export interface PhaseSummary {
  label: string;
  samples: number;
  seconds: number;
  states: Record<string, number>;
  activities: Record<string, number>;
  mean_score: number | null;
}

export interface TestSummary {
  file: string;
  running: boolean;
  started_at: string | null;
  current_label: string | null;
  samples: number;
  phases: PhaseSummary[];
}

export interface VisionConnection {
  mode: "remote" | "disabled";
  url: string | null;
  connected: boolean;
  last_ok: string | null;
  last_error: string | null;
  latency_ms: number | null;
  health: VisionHealth | null;
  status: VisionStatus | null;
  latest: EngagementSample | null;
  clock_offset_s: number | null;
}

// --- Phase 3: sessions, Pomodoro, alerts --------------------------------------------------
export type Phase = "focus" | "short_break" | "long_break";

export interface LiveAttention {
  score: number;
  state: AttentionState;
  activity: Activity;
  face_present: boolean;
}

export interface SessionView {
  id: string;
  title: string | null;
  status: "active" | "ended";
  started_at: string;
  ended_at: string | null;
  camera: boolean;
  phase: Phase;
  pomodoro_number: number;
  paused: boolean;
  waiting: boolean;
  phase_seconds: number;
  phase_elapsed: number;
  phase_remaining: number;
  focus_minutes: number;
  short_break_minutes: number;
  long_break_minutes: number;
  long_break_every: number;
  pomodoros_completed: number;
  focus_seconds: number;
  break_seconds: number;
  alerts_count: number;
  monitoring: boolean;
  monitoring_error: string | null;
  live: LiveAttention | null;
  avg_score: number | null;
  monitored_seconds: number;
  focused_seconds: number;
  decreasing_seconds: number;
  low_seconds: number;
  distracted_seconds: number;
  away_seconds: number;
}

export interface BucketView {
  start: string;
  seconds: number;
  avg_score: number;
  face_ratio: number;
  state: AttentionState;
  activity: Activity;
}

export interface AlertView {
  id: number;
  session_id: string | null;
  created_at: string;
  kind: "low_attention" | "distracted" | "away";
  reason: string;
  message: string;
  acknowledged: boolean;
}

export interface SessionDetail {
  session: SessionView;
  buckets: BucketView[];
  alerts: AlertView[];
}

export interface TodayStats {
  date: string;
  sessions: number;
  focus_seconds: number;
  pomodoros_completed: number;
  alerts: number;
  avg_score: number | null;
  monitored_seconds: number;
  attentive_seconds: number;
  low_seconds: number;
  away_seconds: number;
}

export interface PomodoroSettings {
  focus_minutes: number;
  short_break_minutes: number;
  long_break_minutes: number;
  long_break_every: number;
  auto_start_breaks: boolean;
  auto_start_focus: boolean;
}

export interface AlertSettings {
  enabled: boolean;
  low_score_threshold: number;
  low_seconds: number;
  distracted_alerts: boolean;
  away_alert_seconds: number;
  cooldown_seconds: number;
  repeat_seconds: number;
  recovery_seconds: number;
}

export interface AppSettings {
  pomodoro: PomodoroSettings;
  alerts: AlertSettings;
  camera_during_sessions: boolean;
  desktop_notifications: boolean;
}

export interface StartSessionRequest {
  title?: string;
  camera?: boolean;
  focus_minutes?: number;
  short_break_minutes?: number;
  long_break_minutes?: number;
  long_break_every?: number;
}

export type LiveEvent =
  | { type: "session"; data: SessionView | null }
  | { type: "alert"; data: AlertView }
  | { type: "phase"; data: { phase: Phase; title: string; message: string } };

// --- Phase 4: study material + Ask -------------------------------------------------------

export type DocStatus = "processing" | "ready" | "error";

export interface DocumentView {
  id: string;
  filename: string;
  kind: string;
  size_bytes: number;
  status: DocStatus;
  error: string | null;
  progress: number;
  units: number;
  chunks: number;
  chars: number;
  created_at: string;
  has_summary: boolean;
}

export interface SourceView {
  n: number;
  document_id: string;
  filename: string;
  loc: string;
  text: string;
  similarity: number;
  cited: boolean;
}

export interface AskView {
  id: number;
  created_at: string;
  question: string;
  answer: string;
  not_in_material: boolean;
  sources: SourceView[];
  model: string | null;
  seconds: number | null;
}

export interface ServerState {
  model: string;
  running: boolean;
  loading: boolean;
  problem: string | null;
  error: string | null;
  load_seconds: number | null;
}

export interface LLMStatus {
  chat: ServerState;
  embed: ServerState;
  idle_unload_minutes: number;
}

// --- Phase 6: voice ---
export interface VoiceModelState {
  model: string;
  loaded: boolean;
  problem: string | null;
  error: string | null;
  load_seconds: number | null;
}

export interface VoiceStatus {
  stt: VoiceModelState;
  tts: VoiceModelState;
  max_seconds: number;
  idle_unload_minutes: number;
}

export interface Transcript {
  text: string;
  audio_seconds: number;
  seconds: number;
}

export interface SummaryView {
  summary: string | null;
  model: string | null;
  created_at: string | null;
}

// --- Phase 5: quizzes ----------------------------------------------------------------------

export type QuizStatus = "generating" | "ready" | "partial" | "error" | "cancelled";

export interface QuestionView {
  index: number;
  question: string;
  options: string[];
  filename: string;
  loc: string;
  choice: number | null;
  answer: number | null;
  correct: boolean | null;
  explanation: string | null;
  source_text: string | null;
}

export interface QuizView {
  id: string;
  created_at: string;
  title: string;
  count: number;
  status: QuizStatus;
  error: string | null;
  model: string | null;
  generation_seconds: number | null;
  finished: boolean;
  answered: number;
  correct: number;
  questions: QuestionView[];
}

export interface QuizSummary {
  id: string;
  created_at: string;
  title: string;
  count: number;
  generated: number;
  status: QuizStatus;
  answered: number;
  correct: number;
  finished: boolean;
}
