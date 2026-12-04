import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  AlertView,
  QuestionView,
  QuizSummary,
  QuizView,
  AskView,
  DocumentView,
  LLMStatus,
  SummaryView,
  AppSettings,
  Calibration,
  CalibrationStep,
  HealthResponse,
  SessionDetail,
  SessionView,
  StartSessionRequest,
  SystemStatus,
  TestSummary,
  TodayStats,
  Transcript,
  VoiceStatus,
  VisionConnection,
  VisionStatus,
} from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
      signal: init?.signal ?? AbortSignal.timeout(5000),
    });
  } catch {
    throw new ApiError(0, "Backend unreachable");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const useHealth = () =>
  useQuery({
    queryKey: ["health"],
    queryFn: () => request<HealthResponse>("/api/health"),
    refetchInterval: 3000,
    retry: false,
  });

export const useSystemStatus = () =>
  useQuery({
    queryKey: ["status"],
    queryFn: () => request<SystemStatus>("/api/status"),
    refetchInterval: 5000,
    retry: false,
  });

export const useVision = () =>
  useQuery({
    queryKey: ["vision"],
    queryFn: () => request<VisionConnection>("/api/vision"),
    refetchInterval: 1000,
    retry: false,
  });

export function useMonitorControl() {
  const qc = useQueryClient();
  const onSettled = () => qc.invalidateQueries({ queryKey: ["vision"] });
  const start = useMutation({
    mutationFn: () =>
      request<VisionStatus>("/api/vision/monitor/start", {
        method: "POST",
        body: JSON.stringify({ session_id: `dev-${Date.now().toString(36)}` }),
      }),
    onSettled,
  });
  const stop = useMutation({
    mutationFn: () => request<VisionStatus>("/api/vision/monitor/stop", { method: "POST" }),
    onSettled,
  });
  const calibrate = useMutation({
    mutationFn: ({ step, seconds }: { step: CalibrationStep; seconds: number }) =>
      request<Calibration>("/api/vision/calibrate", {
        method: "POST",
        body: JSON.stringify({ step, seconds }),
        signal: AbortSignal.timeout((seconds + 15) * 1000),
      }),
    onSettled,
  });
  return { start, stop, calibrate };
}

export const testApi = {
  start: () => request<TestSummary>("/api/vision/test/start", { method: "POST" }),
  label: (label: string) =>
    request<TestSummary>("/api/vision/test/label", { method: "POST", body: JSON.stringify({ label }) }),
  stop: () => request<TestSummary>("/api/vision/test/stop", { method: "POST", signal: AbortSignal.timeout(15000) }),
};

// --- Phase 3: sessions --------------------------------------------------------------------
// The session is pushed over the WebSocket every second (see live.tsx); polling is only the
// fallback while the socket is down.
export const useSession = (pollMs: number | false) =>
  useQuery({
    queryKey: ["session"],
    queryFn: () => request<SessionView | null>("/api/session/current"),
    refetchInterval: pollMs,
    retry: false,
  });

export const useToday = () =>
  useQuery({ queryKey: ["today"], queryFn: () => request<TodayStats>("/api/stats/today"), refetchInterval: 15000 });

export const useHistory = () =>
  useQuery({ queryKey: ["history"], queryFn: () => request<SessionView[]>("/api/session/history?limit=100") });

export const useSessionDetail = (id: string | null, live: boolean) =>
  useQuery({
    queryKey: ["session-detail", id],
    queryFn: () => request<SessionDetail>(`/api/session/${encodeURIComponent(id!)}`),
    enabled: !!id,
    refetchInterval: live ? 5000 : false,
  });

export const useAlerts = () =>
  useQuery({ queryKey: ["alerts"], queryFn: () => request<AlertView[]>("/api/alerts?limit=20") });

export const useAppSettings = () =>
  useQuery({ queryKey: ["settings"], queryFn: () => request<AppSettings>("/api/settings") });

export function useSaveSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (s: AppSettings) => request<AppSettings>("/api/settings", { method: "PUT", body: JSON.stringify(s) }),
    onSuccess: (s) => qc.setQueryData(["settings"], s),
  });
}

export function useSessionControl() {
  const qc = useQueryClient();
  const onSuccess = (s: SessionView) => {
    qc.setQueryData(["session"], s.status === "active" ? s : null);
    qc.invalidateQueries({ queryKey: ["today"] });
    qc.invalidateQueries({ queryKey: ["history"] });
    qc.invalidateQueries({ queryKey: ["vision"] });
  };
  // Starting may wait for the camera to open on the Jetson (~3 s, longer after a reboot).
  const cmd = (path: string, body?: unknown) =>
    request<SessionView>(`/api/session/${path}`, {
      method: "POST",
      body: JSON.stringify(body ?? {}),
      signal: AbortSignal.timeout(30000),
    });
  return {
    start: useMutation({ mutationFn: (req: StartSessionRequest) => cmd("start", req), onSuccess }),
    pause: useMutation({ mutationFn: () => cmd("pause"), onSuccess }),
    resume: useMutation({ mutationFn: () => cmd("resume"), onSuccess }),
    skip: useMutation({ mutationFn: () => cmd("skip"), onSuccess }),
    end: useMutation({ mutationFn: () => cmd("end"), onSuccess }),
  };
}

export const ackAlert = (id: number) => request<AlertView>(`/api/alerts/${id}/ack`, { method: "POST" });

// --- Phase 4: study material + Ask -------------------------------------------------------

export const useDocuments = () =>
  useQuery({
    queryKey: ["documents"],
    queryFn: () => request<DocumentView[]>("/api/documents"),
    // poll only while something is being indexed
    refetchInterval: (q) => (q.state.data?.some((d) => d.status === "processing") ? 1000 : false),
  });

export const useAskHistory = () =>
  useQuery({ queryKey: ["ask-history"], queryFn: () => request<AskView[]>("/api/ask/history?limit=50") });

export const useLLM = () =>
  useQuery({ queryKey: ["llm"], queryFn: () => request<LLMStatus>("/api/llm"), refetchInterval: 5000 });

export const useSummary = (id: string | null) =>
  useQuery({ queryKey: ["summary", id], enabled: !!id, queryFn: () => request<SummaryView>(`/api/documents/${id}/summary`) });

export function useDocumentActions() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["documents"] });
  return {
    upload: useMutation({
      mutationFn: async (file: File) => {
        const body = new FormData();
        body.append("file", file);
        let res: Response;
        try {
          res = await fetch("/api/documents", { method: "POST", body });
        } catch {
          throw new ApiError(0, "Backend unreachable");
        }
        if (!res.ok) {
          const detail = await res.json().then((b) => b.detail as string, () => res.statusText);
          throw new ApiError(res.status, `${file.name}: ${detail}`);
        }
        return (await res.json()) as DocumentView;
      },
      onSettled: refresh,
    }),
    remove: useMutation({
      mutationFn: (id: string) =>
        fetch(`/api/documents/${id}`, { method: "DELETE" }).then((r) => {
          if (!r.ok) throw new ApiError(r.status, r.statusText);
        }),
      onSettled: refresh,
    }),
  };
}

export const warmupLLM = () =>
  request<LLMStatus>("/api/llm/warmup", { method: "POST", signal: AbortSignal.timeout(180000) }).catch(() => null);

export const clearAskHistory = () => request<{ deleted: number }>("/api/ask/history", { method: "DELETE" });

/** POST that answers with server-sent events; calls onEvent for each. Throws ApiError for HTTP errors. */
export async function streamEvents(path: string, body: unknown, onEvent: (event: string, data: any) => void, signal?: AbortSignal) {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}), signal });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "Backend unreachable");
  }
  if (!res.ok || !res.body) {
    const detail = await res.json().then((b) => (typeof b.detail === "string" ? b.detail : res.statusText), () => res.statusText);
    throw new ApiError(res.status, detail);
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    let i: number;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i);
      buf = buf.slice(i + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      onEvent(event, data ? JSON.parse(data) : null);
    }
  }
}

// --- Phase 5: quizzes ----------------------------------------------------------------------

export const useQuizzes = () =>
  useQuery({
    queryKey: ["quizzes"],
    queryFn: () => request<QuizSummary[]>("/api/quiz"),
    refetchInterval: (q) => (q.state.data?.some((z) => z.status === "generating") ? 2000 : false),
  });

export const useQuiz = (id: string | null) =>
  useQuery({
    queryKey: ["quiz", id],
    enabled: !!id,
    queryFn: () => request<QuizView>(`/api/quiz/${id}`),
    refetchInterval: (q) => (q.state.data?.status === "generating" ? 1500 : false),
  });

export function useQuizActions() {
  const qc = useQueryClient();
  const refresh = (id?: string) => {
    qc.invalidateQueries({ queryKey: ["quizzes"] });
    if (id) qc.invalidateQueries({ queryKey: ["quiz", id] });
  };
  return {
    create: useMutation({
      mutationFn: (body: { document_ids: string[]; count: number }) =>
        request<QuizView>("/api/quiz", { method: "POST", body: JSON.stringify(body), signal: AbortSignal.timeout(30000) }),
      onSuccess: (z) => {
        qc.setQueryData(["quiz", z.id], z);
        refresh();
      },
    }),
    check: useMutation({
      mutationFn: ({ id, index, choice }: { id: string; index: number; choice: number }) =>
        request<QuestionView>(`/api/quiz/${id}/check`, { method: "POST", body: JSON.stringify({ index, choice }) }),
      onSuccess: (q, v) => {
        qc.setQueryData<QuizView>(["quiz", v.id], (z) =>
          z && { ...z, questions: z.questions.map((x) => (x.index === q.index ? q : x)), answered: z.answered + 1, correct: z.correct + (q.correct ? 1 : 0) },
        );
        refresh(v.id);
      },
    }),
    stop: useMutation({
      mutationFn: (id: string) => request<QuizView>(`/api/quiz/${id}/stop`, { method: "POST", signal: AbortSignal.timeout(60000) }),
      onSettled: (_d, _e, id) => refresh(id),
    }),
    remove: useMutation({
      mutationFn: (id: string) =>
        fetch(`/api/quiz/${id}`, { method: "DELETE" }).then((r) => {
          if (!r.ok) throw new ApiError(r.status, r.statusText);
        }),
      onSettled: () => refresh(),
    }),
  };
}

// --- Phase 6: voice ------------------------------------------------------------------------

export const useVoice = () =>
  useQuery({ queryKey: ["voice"], queryFn: () => request<VoiceStatus>("/api/voice"), refetchInterval: 15000 });

export const warmupVoice = () =>
  request<VoiceStatus>("/api/voice/warmup", { method: "POST", signal: AbortSignal.timeout(60000) }).catch(() => null);

async function errorDetail(res: Response) {
  return res.json().then((b) => (typeof b.detail === "string" ? b.detail : res.statusText), () => res.statusText);
}

/** Send a recording (kept in memory on the server, never saved) and get the text back. */
export async function transcribe(audio: Blob): Promise<Transcript> {
  const body = new FormData();
  const ext = audio.type.includes("ogg") ? "ogg" : audio.type.includes("mp4") ? "mp4" : "webm";
  body.append("audio", audio, `question.${ext}`);
  let res: Response;
  try {
    res = await fetch("/api/voice/transcribe", { method: "POST", body, signal: AbortSignal.timeout(120000) });
  } catch {
    throw new ApiError(0, "Backend unreachable");
  }
  if (!res.ok) throw new ApiError(res.status, await errorDetail(res));
  return res.json();
}

/** Text → WAV audio from the local Piper voice. */
export async function speak(text: string, speed = 1, signal?: AbortSignal): Promise<Blob> {
  const res = await fetch("/api/voice/speak", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, speed }),
    signal,
  });
  if (!res.ok) throw new ApiError(res.status, await errorDetail(res));
  return res.blob();
}
