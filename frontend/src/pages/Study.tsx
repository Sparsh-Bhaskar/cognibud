import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { clearAskHistory, streamEvents, transcribe, useAskHistory, useDocumentActions, useDocuments, useLLM, useSummary, useVoice, warmupLLM, warmupVoice } from "../api/client";
import type { AskView, DocumentView, SourceView } from "../api/types";
import { Markdown } from "../components/Markdown";
import { Button, Card } from "../components/ui";
import { Speaker, useRecorder } from "../components/voice";

const ACCEPT = ".pdf,.docx,.pptx,.txt,.md";

function fmtSize(b: number) {
  return b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`;
}

function unitLabel(d: DocumentView) {
  const n = d.units;
  const word = d.kind === "PDF" ? "page" : d.kind === "PowerPoint" ? "slide" : "section";
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

const modelName = (m: string | null | undefined) => (m ?? "").replace(/\.gguf$/, "").replace(/-Q\d.*$/, "");

// --- study material ------------------------------------------------------------------------

function Material({ selected, setSelected, onSummary }: {
  selected: string[];
  setSelected: (ids: string[]) => void;
  onSummary: (id: string) => void;
}) {
  const docs = useDocuments();
  const { upload, remove } = useDocumentActions();
  const [errors, setErrors] = useState<string[]>([]);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const list = docs.data ?? [];

  const send = async (files: FileList | null) => {
    if (!files?.length) return;
    setErrors([]);
    for (const f of Array.from(files)) {
      try {
        await upload.mutateAsync(f);
      } catch (e) {
        setErrors((x) => [...x, (e as Error).message]);
      }
    }
  };

  const toggle = (id: string) => setSelected(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);
  const ready = list.filter((d) => d.status === "ready");

  return (
    <Card title="Study material" action={<span className="text-xs text-slate-500">{ready.length} ready</span>}>
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          send(e.dataTransfer.files);
        }}
        className={`rounded-xl border-2 border-dashed px-4 py-5 text-center transition ${drag ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}
      >
        <p className="text-sm text-slate-600">
          Drop files here or{" "}
          <button type="button" onClick={() => input.current?.click()} className="font-medium text-brand-700 hover:underline">
            choose files
          </button>
        </p>
        <p className="mt-1 text-xs text-slate-500">PDF, Word, PowerPoint, .txt, .md · stays on this laptop</p>
        <input ref={input} type="file" accept={ACCEPT} multiple hidden onChange={(e) => { send(e.target.files); e.target.value = ""; }} />
        {upload.isPending && <p className="mt-2 text-xs text-brand-700">Uploading…</p>}
      </div>
      {errors.length > 0 && (
        <ul className="mt-3 space-y-1 text-xs text-rose-600">
          {errors.map((e, i) => <li key={i}>{e}</li>)}
        </ul>
      )}

      {docs.isError && <p className="mt-4 text-sm text-slate-500">Couldn't load files.</p>}
      {list.length === 0 && docs.isSuccess && (
        <p className="mt-4 text-sm text-slate-500">No files yet. Upload your notes, slides or textbook chapters to ask questions about them.</p>
      )}
      <ul className="mt-4 divide-y divide-slate-100">
        {list.map((d) => (
          <li key={d.id} className="py-3">
            <div className="flex items-start gap-2.5">
              <input
                type="checkbox"
                className="mt-1 size-4 accent-brand-600"
                disabled={d.status !== "ready"}
                checked={selected.includes(d.id)}
                onChange={() => toggle(d.id)}
                aria-label={`Ask only about ${d.filename}`}
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium text-slate-900" title={d.filename}>{d.filename}</p>
                <p className="text-xs text-slate-500">
                  {d.kind} · {fmtSize(d.size_bytes)}
                  {d.status === "ready" && ` · ${unitLabel(d)}`}
                </p>
                {d.status === "processing" && (
                  <div className="mt-1.5">
                    <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                      <div className="h-full rounded-full bg-brand-500 transition-all" style={{ width: `${Math.round(d.progress * 100)}%` }} />
                    </div>
                    <p className="mt-1 text-xs text-slate-500">Reading and indexing… {Math.round(d.progress * 100)}%</p>
                  </div>
                )}
                {d.status === "error" && <p className="mt-1 text-xs text-rose-600">{d.error}</p>}
                {d.status === "ready" && (
                  <button type="button" onClick={() => onSummary(d.id)} className="mt-1 text-xs font-medium text-brand-700 hover:underline">
                    {d.has_summary ? "View summary" : "Summarise"}
                  </button>
                )}
              </div>
              <button
                type="button"
                onClick={() => window.confirm(`Delete "${d.filename}" from Cognibud?`) && remove.mutate(d.id)}
                className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                aria-label={`Delete ${d.filename}`}
                title="Delete"
              >
                <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>
              </button>
            </div>
          </li>
        ))}
      </ul>
      {ready.length > 0 && (
        <p className="mt-2 text-xs text-slate-500">
          {selected.length === 0 ? "Questions search all ready files. Tick files to narrow it down." : `Questions search ${selected.length} selected file${selected.length === 1 ? "" : "s"}.`}
          {selected.length > 0 && (
            <button type="button" onClick={() => setSelected([])} className="ml-1 font-medium text-brand-700 hover:underline">Use all</button>
          )}
        </p>
      )}
    </Card>
  );
}

// --- summary ----------------------------------------------------------------------------------

function SummaryCard({ doc, onClose }: { doc: DocumentView; onClose: () => void }) {
  const cached = useSummary(doc.id);
  const qc = useQueryClient();
  const [text, setText] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ done: number; total: number; label: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const run = async (refresh: boolean) => {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    setBusy(true);
    setError(null);
    setText("");
    setProgress(null);
    try {
      await streamEvents(`/api/documents/${doc.id}/summary${refresh ? "?refresh=true" : ""}`, {}, (ev, data) => {
        if (ev === "progress") setProgress(data);
        else if (ev === "token") setText((t) => (t ?? "") + data);
        else if (ev === "done") setText(data.summary);
        else if (ev === "error") setError(data.detail);
      }, ctl.signal);
      qc.invalidateQueries({ queryKey: ["summary", doc.id] });
      qc.invalidateQueries({ queryKey: ["documents"] });
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    } finally {
      setBusy(false);
      setProgress(null);
    }
  };

  useEffect(() => {
    setText(null);
    if (cached.isSuccess && !cached.data.summary) run(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.id, cached.isSuccess]);
  useEffect(() => () => abort.current?.abort(), []);

  const shown = text ?? cached.data?.summary ?? null;
  return (
    <Card
      title={`Summary · ${doc.filename}`}
      action={
        <div className="flex gap-3 text-xs font-medium">
          {!busy && shown && <button type="button" onClick={() => run(true)} className="text-brand-700 hover:underline">Regenerate</button>}
          {busy && <button type="button" onClick={() => abort.current?.abort()} className="text-slate-600 hover:underline">Stop</button>}
          <button type="button" onClick={onClose} className="text-slate-600 hover:underline">Close</button>
        </div>
      }
    >
      {error && <p className="mb-2 text-sm text-rose-600">{error}</p>}
      {busy && !shown && (
        <p className="text-sm text-slate-500">
          {progress
            ? `Long file: summarising part ${Math.min(progress.done + 1, progress.total)} of ${progress.total} (${progress.label})…`
            : "Loading the model and reading the file…"}
        </p>
      )}
      {shown ? <Markdown text={shown} /> : !busy && cached.isLoading && <p className="text-sm text-slate-500">Loading…</p>}
      {!busy && cached.data?.model && shown === cached.data.summary && (
        <p className="mt-3 text-xs text-slate-400">Made by {modelName(cached.data.model)} from this file only. Check important details against the original.</p>
      )}
    </Card>
  );
}

// --- ask ------------------------------------------------------------------------------------------

function Sources({ sources, open, setOpen }: { sources: SourceView[]; open: number | null; setOpen: (n: number | null) => void }) {
  const [more, setMore] = useState(false);
  const cited = sources.filter((s) => s.cited);
  const rest = sources.filter((s) => !s.cited);
  const row = (s: SourceView) => (
    <li key={s.n}>
      <button
        type="button"
        onClick={() => setOpen(open === s.n ? null : s.n)}
        className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-slate-50 ${open === s.n ? "bg-slate-50" : ""}`}
        aria-expanded={open === s.n}
      >
        <span className={`inline-flex size-4.5 shrink-0 items-center justify-center rounded text-[11px] font-semibold ${s.cited ? "bg-brand-50 text-brand-700" : "bg-slate-100 text-slate-500"}`}>{s.n}</span>
        <span className="truncate font-medium text-slate-700">{s.filename}</span>
        <span className="shrink-0 text-slate-500">· {s.loc}</span>
      </button>
      {open === s.n && (
        <blockquote className="mx-2 mb-2 border-l-2 border-brand-200 pl-3 text-xs leading-relaxed whitespace-pre-line text-slate-600">{s.text}</blockquote>
      )}
    </li>
  );
  if (!sources.length) return null;
  return (
    <div className="mt-3">
      {cited.length > 0 && (
        <>
          <p className="mb-1 text-xs font-medium text-slate-500">Sources</p>
          <ul>{cited.map(row)}</ul>
        </>
      )}
      {rest.length > 0 && (
        <>
          <button type="button" onClick={() => setMore((v) => !v)} className="mt-1 text-xs text-slate-500 hover:text-slate-700">
            {more ? "Hide" : "Show"} {cited.length ? "other passages searched" : "passages searched"} ({rest.length})
          </button>
          {more && <ul className="mt-1">{rest.map(row)}</ul>}
        </>
      )}
    </div>
  );
}

function Answer({ a, streaming, onListen }: { a: AskView; streaming?: boolean; onListen?: () => void }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl rounded-br-md bg-brand-600 px-4 py-2 text-sm whitespace-pre-wrap text-white">{a.question}</p>
      </div>
      <div className="max-w-[95%]">
        {a.not_in_material ? (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
            <p className="font-medium">Not in your study material</p>
            <p className="mt-0.5 text-amber-700">{a.answer}</p>
          </div>
        ) : (
          <div className="rounded-2xl rounded-bl-md border border-slate-200 bg-white px-4 py-3">
            {a.answer ? (
              <Markdown text={a.answer + (streaming ? " ▍" : "")} onCite={(n) => setOpen(n)} sources={a.sources.map((s) => s.n)} />
            ) : (
              <p className="text-sm text-slate-500">{a.sources.length ? "Thinking…" : "Searching your material…"}</p>
            )}
          </div>
        )}
        <Sources sources={a.sources} open={open} setOpen={setOpen} />
        {!streaming && a.seconds != null && (
          <p className="mt-1 flex items-center gap-2 px-2 text-[11px] text-slate-400">
            <span>{a.seconds.toFixed(1)} s{a.model ? ` · ${modelName(a.model)}` : ""}</span>
            {onListen && a.answer && (
              <button type="button" onClick={onListen} className="font-medium text-slate-500 hover:text-brand-700" title="Read this answer aloud">
                🔊 Listen
              </button>
            )}
          </p>
        )}
      </div>
    </div>
  );
}

function Ask({ scope }: { scope: string[] }) {
  const history = useAskHistory();
  const llm = useLLM();
  const docs = useDocuments();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [live, setLive] = useState<AskView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const warmed = useRef(false);
  const voice = useVoice();
  const maxSeconds = voice.data?.max_seconds ?? 120;
  const voiceProblem = voice.data ? voice.data.stt.problem || voice.data.tts.problem : null;
  const recorder = useRecorder(maxSeconds);
  const [transcribing, setTranscribing] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [readAll, setReadAll] = useState(() => localStorage.getItem("cognibud.readAloud") === "1");
  const speaker = useRef<Speaker | null>(null);
  if (!speaker.current) speaker.current = new Speaker(setSpeaking);
  const pressAt = useRef(0);
  const items = [...(history.data ?? [])].reverse();
  const anyReady = (docs.data ?? []).some((d) => d.status === "ready");
  const chat = llm.data?.chat;

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [items.length, live?.answer]);
  useEffect(() => () => {
    abort.current?.abort();
    speaker.current?.stop();
  }, []);

  const warm = () => {
    if (!warmed.current && anyReady && chat && !chat.running && !chat.problem) {
      warmed.current = true;
      warmupLLM().then(() => qc.invalidateQueries({ queryKey: ["llm"] }));
      setTimeout(() => qc.invalidateQueries({ queryKey: ["llm"] }), 300);
    }
  };

  const ask = async (spoken?: string) => {
    const question = (spoken ?? q).trim();
    if (!question || live) return;
    const aloud = spoken !== undefined || readAll; // voice questions are always answered aloud
    let acc = "";
    const ctl = new AbortController();
    abort.current = ctl;
    setError(null);
    setQ("");
    const draft: AskView = { id: -1, created_at: new Date().toISOString(), question, answer: "", not_in_material: false, sources: [], model: null, seconds: null };
    setLive(draft);
    try {
      await streamEvents("/api/ask", { question, document_ids: scope }, (ev, data) => {
        if (ev === "sources") setLive((l) => l && { ...l, sources: data });
        else if (ev === "token") {
          acc += data;
          setLive((l) => l && { ...l, answer: l.answer + data });
          if (aloud) speaker.current?.feed(acc);
        } else if (ev === "done") {
          qc.setQueryData<AskView[]>(["ask-history"], (h) => [data, ...(h ?? [])]);
          if (aloud) {
            if (data.not_in_material || !acc) speaker.current?.say(data.answer);
            else speaker.current?.feed(acc, true);
          }
        }
        else if (ev === "error") setError(data.detail);
      }, ctl.signal);
    } catch (e) {
      if ((e as Error).name !== "AbortError") {
        setError((e as Error).message);
        setQ(question);
      }
      speaker.current?.stop();
    } finally {
      setLive(null);
      abort.current = null;
      qc.invalidateQueries({ queryKey: ["llm"] });
    }
  };

  const finishRecording = async (blob?: Blob | null) => {
    const audio = blob === undefined ? await recorder.stop() : blob;
    if (!audio || audio.size < 1000) {
      setError("That recording was too short. Click the mic, speak, then click again.");
      return;
    }
    setTranscribing(true);
    try {
      const t = await transcribe(audio);
      if (!t.text) setError("I didn't catch any speech. Try again a little closer to the microphone.");
      else ask(t.text);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setTranscribing(false);
    }
  };

  const startRecording = async () => {
    setError(null);
    speaker.current?.stop(); // don't record the answer being read out
    warm();
    warmupVoice();
    try {
      await recorder.start((b) => finishRecording(b));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const micBusy = !!live || transcribing;
  const micDown = (e: React.PointerEvent) => {
    if (e.button !== 0 || micBusy || voiceProblem || !anyReady) return;
    e.preventDefault();
    pressAt.current = performance.now();
    if (recorder.state === "idle") startRecording();
    else if (recorder.state === "recording") {
      pressAt.current = 0;
      finishRecording();
    }
  };
  const micUp = () => {
    // held down for a while = push-to-talk: releasing sends it
    if (pressAt.current && performance.now() - pressAt.current > 700 && recorder.state === "recording") finishRecording();
    pressAt.current = 0;
  };
  const micKey = (e: React.KeyboardEvent) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    if (micBusy || voiceProblem || !anyReady) return;
    if (recorder.state === "idle") startRecording();
    else if (recorder.state === "recording") finishRecording();
  };
  const recording = recorder.state !== "idle";
  const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

  return (
    <Card
      title="Ask about your material"
      action={
        items.length > 0 && !live ? (
          <button
            type="button"
            className="text-xs font-medium text-slate-500 hover:text-slate-700"
            onClick={() => window.confirm("Clear all questions and answers?") && clearAskHistory().then(() => qc.invalidateQueries({ queryKey: ["ask-history"] }))}
          >
            Clear history
          </button>
        ) : undefined
      }
    >
      <div className="max-h-[60vh] min-h-48 space-y-6 overflow-y-auto pr-1">
        {items.length === 0 && !live && (
          <div className="py-10 text-center text-sm text-slate-500">
            <p className="font-medium text-slate-700">Ask anything about your uploaded files</p>
            <p className="mt-1">Answers use only your material and show where each fact comes from. If it isn't in your files, Cognibud says so.</p>
          </div>
        )}
        {items.map((a) => <Answer key={a.id} a={a} onListen={() => speaker.current?.say(a.answer)} />)}
        {live && <Answer a={live} streaming />}
        <div ref={bottom} />
      </div>

      <form
        className="mt-4 border-t border-slate-100 pt-4"
        onSubmit={(e) => {
          e.preventDefault();
          ask();
        }}
      >
        <label htmlFor="question" className="sr-only">Your question</label>
        <textarea
          id="question"
          rows={2}
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onFocus={warm}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              ask();
            }
          }}
          disabled={!anyReady || recording || transcribing}
          placeholder={
            !anyReady ? "Upload a file first"
              : recording ? "Listening… click the mic again when you're done"
                : transcribing ? "Turning your speech into text…"
                  : "e.g. What are the stages of mitosis? Or click the mic and ask out loud."
          }
          className="w-full resize-none rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100 disabled:bg-slate-50"
        />
        <div className="mt-2 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-slate-500">
            {chat?.problem
              ? <span className="text-rose-600">Local model unavailable: {chat.problem}</span>
              : chat
                ? <>Local model {modelName(chat.model)} · {chat.running ? "loaded" : chat.loading ? "loading…" : "loads when you ask (takes a few seconds)"}</>
                : "Checking the local model…"}
          </p>
          <div className="flex items-center gap-2">
            {speaking && (
              <Button type="button" variant="secondary" onClick={() => speaker.current?.stop()}>Stop speaking</Button>
            )}
            {recording && (
              <span className="flex items-center gap-2 text-xs tabular-nums text-rose-600" aria-live="polite">
                <span className="h-2 w-16 overflow-hidden rounded-full bg-rose-100" aria-hidden>
                  <span className="block h-full rounded-full bg-rose-500 transition-[width] duration-75" style={{ width: `${Math.round(recorder.level * 100)}%` }} />
                </span>
                {fmt(recorder.seconds)} / {fmt(maxSeconds)}
              </span>
            )}
            <button
              type="button"
              onPointerDown={micDown}
              onPointerUp={micUp}
              onKeyDown={micKey}
              disabled={micBusy || !!voiceProblem || !anyReady}
              aria-pressed={recording}
              aria-label={recording ? "Stop recording and ask" : "Ask by voice"}
              title={voiceProblem ? `Voice unavailable: ${voiceProblem}` : recording ? "Click to finish (or release if holding)" : "Click to talk, click again to send. Or hold while you talk."}
              className={`flex h-9 w-9 items-center justify-center rounded-full border text-base transition disabled:cursor-not-allowed disabled:opacity-40 ${
                recording ? "animate-pulse border-rose-500 bg-rose-500 text-white" : "border-slate-200 bg-white text-slate-600 hover:border-brand-500 hover:text-brand-700"
              }`}
            >
              {transcribing ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-brand-600" /> : recording ? "■" : "🎤"}
            </button>
            {live ? (
              <Button type="button" variant="secondary" onClick={() => { abort.current?.abort(); speaker.current?.stop(); }}>Stop</Button>
            ) : (
              <Button type="submit" disabled={!q.trim() || !anyReady || recording || transcribing}>Ask</Button>
            )}
          </div>
        </div>
        <label className="mt-2 flex w-fit cursor-pointer items-center gap-2 text-xs text-slate-500">
          <input
            type="checkbox"
            checked={readAll}
            onChange={(e) => {
              setReadAll(e.target.checked);
              localStorage.setItem("cognibud.readAloud", e.target.checked ? "1" : "0");
              if (!e.target.checked) speaker.current?.stop();
            }}
            className="accent-brand-600"
          />
          Read typed answers aloud too (questions asked by voice are always answered aloud)
        </label>
        {error && <p className="mt-2 text-sm text-rose-600">{error}</p>}
      </form>
    </Card>
  );
}

export default function Study() {
  const docs = useDocuments();
  const [selected, setSelected] = useState<string[]>([]);
  const [summaryId, setSummaryId] = useState<string | null>(null);
  const summaryDoc = docs.data?.find((d) => d.id === summaryId) ?? null;
  // drop selections of files that were deleted
  const valid = selected.filter((id) => docs.data?.some((d) => d.id === id && d.status === "ready"));

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Study Assistant</h1>
        <p className="mt-1 text-sm text-slate-500">Ask questions about your own notes and get answers with sources. Everything runs on this laptop.</p>
      </header>
      <div className="grid items-start gap-6 lg:grid-cols-3">
        <Material selected={valid} setSelected={setSelected} onSummary={setSummaryId} />
        <div className="space-y-6 lg:col-span-2">
          {summaryDoc && <SummaryCard key={summaryDoc.id} doc={summaryDoc} onClose={() => setSummaryId(null)} />}
          <Ask scope={valid} />
        </div>
      </div>
    </div>
  );
}
