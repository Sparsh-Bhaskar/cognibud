import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useDocuments, useQuiz, useQuizActions, useQuizzes } from "../api/client";
import type { QuestionView, QuizView } from "../api/types";
import { Button, Card } from "../components/ui";

const LETTERS = ["A", "B", "C", "D"];
const SECONDS_PER_QUESTION = 25; // measured on this laptop (throttled CPU)

function when(iso: string) {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  return `${today ? "Today" : d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}, ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

function Spinner() {
  return <span className="inline-block size-3.5 animate-spin rounded-full border-2 border-brand-200 border-t-brand-600 align-[-2px]" />;
}

// --- new quiz + history ----------------------------------------------------------------------

function NewQuiz({ onCreated }: { onCreated: (id: string) => void }) {
  const docs = useDocuments();
  const quizzes = useQuizzes();
  const { create } = useQuizActions();
  const [selected, setSelected] = useState<string[]>([]);
  const [count, setCount] = useState(5);
  const ready = (docs.data ?? []).filter((d) => d.status === "ready");
  const busy = quizzes.data?.some((z) => z.status === "generating");
  const scope = selected.filter((id) => ready.some((d) => d.id === id));

  if (docs.isSuccess && ready.length === 0) {
    return (
      <Card title="New quiz">
        <p className="text-sm text-slate-500">
          Quizzes are made from your study material. <Link to="/study" className="font-medium text-brand-700 hover:underline">Upload a file</Link> first.
        </p>
      </Card>
    );
  }
  return (
    <Card title="New quiz">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate({ document_ids: scope, count }, { onSuccess: (z) => onCreated(z.id) });
        }}
      >
        <fieldset>
          <legend className="mb-1.5 text-xs font-medium text-slate-500">From {scope.length === 0 ? "all files" : `${scope.length} selected file${scope.length === 1 ? "" : "s"}`}</legend>
          <ul className="max-h-44 space-y-1.5 overflow-y-auto">
            {ready.map((d) => (
              <li key={d.id}>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    className="size-4 accent-brand-600"
                    checked={scope.includes(d.id)}
                    onChange={() => setSelected(scope.includes(d.id) ? scope.filter((x) => x !== d.id) : [...scope, d.id])}
                  />
                  <span className="truncate" title={d.filename}>{d.filename}</span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
        <fieldset>
          <legend className="mb-1.5 text-xs font-medium text-slate-500">Questions</legend>
          <div className="inline-flex rounded-lg border border-slate-200 p-0.5" role="radiogroup">
            {[3, 5, 10].map((n) => (
              <button
                key={n}
                type="button"
                role="radio"
                aria-checked={count === n}
                onClick={() => setCount(n)}
                className={`rounded-md px-3.5 py-1 text-sm font-medium ${count === n ? "bg-brand-600 text-white" : "text-slate-600 hover:bg-slate-50"}`}
              >
                {n}
              </button>
            ))}
          </div>
        </fieldset>
        <p className="text-xs text-slate-500">
          About {Math.round((count * SECONDS_PER_QUESTION) / 60) || 1} min to make on this laptop. You can start as soon as the first question is ready (~{SECONDS_PER_QUESTION} s).
        </p>
        <Button type="submit" disabled={create.isPending || busy}>{create.isPending ? "Starting…" : busy ? "A quiz is being made…" : "Make quiz"}</Button>
        {create.error && <p className="text-sm text-rose-600">{(create.error as Error).message}</p>}
      </form>
    </Card>
  );
}

function History({ current, onOpen }: { current: string | null; onOpen: (id: string) => void }) {
  const quizzes = useQuizzes();
  const list = quizzes.data ?? [];
  if (!list.length) return null;
  return (
    <Card title="Past quizzes">
      <ul className="-mx-2 max-h-[28rem] space-y-1 overflow-y-auto">
        {list.map((z) => (
          <li key={z.id}>
            <button
              type="button"
              onClick={() => onOpen(z.id)}
              className={`w-full rounded-lg px-3 py-2 text-left transition ${current === z.id ? "bg-brand-50" : "hover:bg-slate-50"}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-sm font-medium text-slate-900">{z.title}</span>
                <span className="shrink-0 text-sm font-semibold tabular-nums text-slate-900">
                  {z.status === "generating" ? <Spinner /> : z.answered ? `${z.correct}/${z.answered}` : "–"}
                </span>
              </div>
              <p className="text-xs text-slate-500">
                {when(z.created_at)} · {z.generated} question{z.generated === 1 ? "" : "s"}
                {z.finished ? " · done" : z.answered ? ` · ${z.answered} answered` : ""}
              </p>
            </button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

// --- taking a quiz --------------------------------------------------------------------------------

function Option({ q, i, onPick, disabled }: { q: QuestionView; i: number; onPick: () => void; disabled: boolean }) {
  const answered = q.choice != null;
  const isAnswer = answered && q.answer === i;
  const isWrongPick = answered && q.choice === i && !q.correct;
  const style = isAnswer
    ? "border-emerald-300 bg-emerald-50 text-emerald-900"
    : isWrongPick
      ? "border-rose-300 bg-rose-50 text-rose-900"
      : answered
        ? "border-slate-200 text-slate-500"
        : "border-slate-200 text-slate-800 hover:border-brand-300 hover:bg-brand-50";
  return (
    <button
      type="button"
      disabled={answered || disabled}
      onClick={onPick}
      className={`flex w-full items-start gap-3 rounded-xl border px-4 py-3 text-left text-sm transition disabled:cursor-default ${style}`}
    >
      <span className={`flex size-6 shrink-0 items-center justify-center rounded-md text-xs font-semibold ${isAnswer ? "bg-emerald-600 text-white" : isWrongPick ? "bg-rose-600 text-white" : "bg-slate-100 text-slate-600"}`}>
        {LETTERS[i]}
      </span>
      <span className="flex-1 pt-0.5">{q.options[i]}</span>
      {isAnswer && <span className="shrink-0 pt-0.5 text-xs font-semibold text-emerald-700">✓ Correct answer</span>}
      {isWrongPick && <span className="shrink-0 pt-0.5 text-xs font-semibold text-rose-700">✗ Your answer</span>}
    </button>
  );
}

function Feedback({ q }: { q: QuestionView }) {
  const [open, setOpen] = useState(false);
  if (q.choice == null) return null;
  return (
    <div className={`rounded-xl px-4 py-3 text-sm ${q.correct ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"}`}>
      <p className="font-semibold">{q.correct ? "Correct!" : "Not quite."}</p>
      {q.explanation && <p className="mt-1">{q.explanation}</p>}
      <button type="button" onClick={() => setOpen((v) => !v)} className="mt-2 text-xs font-medium underline-offset-2 hover:underline" aria-expanded={open}>
        From {q.filename} · {q.loc} — {open ? "hide" : "show"} the passage
      </button>
      {open && <blockquote className="mt-2 border-l-2 border-current/30 pl-3 text-xs leading-relaxed whitespace-pre-line opacity-90">{q.source_text}</blockquote>}
    </div>
  );
}

function Results({ z, onReview }: { z: QuizView; onReview: (i: number) => void }) {
  const pct = z.answered ? Math.round((z.correct / z.answered) * 100) : 0;
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-5">
        <div className="text-center">
          <p className="text-5xl font-semibold tabular-nums text-slate-900">{z.correct}/{z.answered}</p>
          <p className="text-sm text-slate-500">{pct}% correct</p>
        </div>
        <p className="text-sm text-slate-600">
          {pct >= 80 ? "Great work — you know this material well." : pct >= 50 ? "Good effort. Review the ones you missed below." : "Worth another read: check the passages for the ones you missed."}
        </p>
      </div>
      <ul className="divide-y divide-slate-100">
        {z.questions.map((q) => (
          <li key={q.index} className="flex items-start gap-3 py-2.5">
            <span className={`mt-0.5 shrink-0 text-xs font-semibold ${q.correct ? "text-emerald-700" : "text-rose-700"}`}>{q.correct ? "✓ Right" : "✗ Wrong"}</span>
            <button type="button" onClick={() => onReview(q.index)} className="text-left text-sm text-slate-700 hover:text-brand-700">
              {q.question}
              <span className="block text-xs text-slate-500">Answer: {q.answer != null ? q.options[q.answer] : "–"}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function TakeQuiz({ id, onClose }: { id: string; onClose: () => void }) {
  const quiz = useQuiz(id);
  const { check, stop, remove } = useQuizActions();
  const z = quiz.data;
  const [pos, setPos] = useState<number | null>(null);
  const [review, setReview] = useState(false);

  // start at the first unanswered question
  const firstOpen = z ? z.questions.findIndex((q) => q.choice == null) : -1;
  const at = pos ?? (firstOpen === -1 ? (z?.questions.length ?? 0) : firstOpen);
  const q = z?.questions[at];
  const generating = z?.status === "generating";
  const showResults = !!z && !review && at >= z.questions.length && !generating && z.answered > 0;

  const pick = (choice: number) => {
    if (!q || q.choice != null) return;
    setPos(at); // stay on this question to show the feedback, until "Next"
    check.mutate({ id, index: q.index, choice });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest("input, textarea")) return;
      const i = "abcd".indexOf(e.key.toLowerCase()) >= 0 ? "abcd".indexOf(e.key.toLowerCase()) : "1234".indexOf(e.key);
      if (i >= 0 && q && q.choice == null) pick(i);
      if ((e.key === "Enter" || e.key === "ArrowRight") && q?.choice != null) setPos(at + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!z) return <Card title="Quiz"><p className="text-sm text-slate-500">{quiz.isError ? "Couldn't load this quiz." : "Loading…"}</p></Card>;

  const total = generating ? z.count : z.questions.length;
  return (
    <Card
      title={z.title}
      action={
        <div className="flex items-center gap-3 text-xs font-medium">
          {generating && (
            <button type="button" onClick={() => stop.mutate(id)} disabled={stop.isPending} className="text-slate-600 hover:underline">
              Stop making questions
            </button>
          )}
          <button
            type="button"
            onClick={() => window.confirm("Delete this quiz?") && remove.mutate(id, { onSuccess: onClose })}
            className="text-slate-500 hover:text-rose-600"
          >
            Delete
          </button>
        </div>
      }
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
        <span>
          {showResults ? `Results · ${z.questions.length} questions` : `Question ${Math.min(at + 1, Math.max(total, 1))} of ${total} · ${z.correct}/${z.answered} correct so far`}
        </span>
        {generating && (
          <span className="flex items-center gap-1.5 text-brand-700"><Spinner /> Making question {z.questions.length + 1} of {z.count}…</span>
        )}
      </div>
      <div className="mb-5 flex gap-1" aria-hidden>
        {Array.from({ length: Math.max(total, 1) }, (_, i) => {
          const x = z.questions[i];
          const c = !x ? "bg-slate-100" : x.choice == null ? (i === at ? "bg-brand-400" : "bg-slate-200") : x.correct ? "bg-emerald-500" : "bg-rose-500";
          return <span key={i} className={`h-1.5 flex-1 rounded-full ${c}`} />;
        })}
      </div>

      {z.status === "error" && z.questions.length === 0 ? (
        <p className="text-sm text-rose-600">Couldn't make questions from this material: {z.error}</p>
      ) : showResults ? (
        <>
          {z.status === "partial" && z.error && <p className="mb-4 text-xs text-amber-700">{z.error}</p>}
          <Results z={z} onReview={(i) => { setReview(true); setPos(i); }} />
        </>
      ) : q ? (
        <div className="space-y-4">
          <p className="text-lg font-medium text-slate-900">{q.question}</p>
          <div className="space-y-2">
            {q.options.map((_, i) => <Option key={i} q={q} i={i} onPick={() => pick(i)} disabled={check.isPending} />)}
          </div>
          {check.error && <p className="text-sm text-rose-600">{(check.error as Error).message}</p>}
          <Feedback q={q} />
          <div className="flex items-center justify-between pt-1">
            <button type="button" disabled={at === 0} onClick={() => setPos(at - 1)} className="text-sm font-medium text-slate-500 hover:text-slate-800 disabled:invisible">
              ← Previous
            </button>
            {q.choice != null && (
              <Button onClick={() => { setPos(at + 1); if (at + 1 >= z.questions.length) setReview(false); }}>
                {at + 1 < z.questions.length ? "Next question →" : generating ? "Next question →" : "See results"}
              </Button>
            )}
            {q.choice == null && <span className="text-xs text-slate-400">Press A–D to answer</span>}
          </div>
        </div>
      ) : generating ? (
        <div className="py-10 text-center text-sm text-slate-500">
          <Spinner />
          <p className="mt-2">{z.questions.length === 0 ? `Reading your material and writing the first question (about ${SECONDS_PER_QUESTION} s)…` : "Writing the next question…"}</p>
        </div>
      ) : (
        <p className="text-sm text-slate-500">No questions.</p>
      )}
    </Card>
  );
}

export default function QuizPage() {
  const quizzes = useQuizzes();
  const [current, setCurrent] = useState<string | null>(null);
  // default: the quiz being made, else the latest unfinished one
  const fallback = quizzes.data?.find((z) => z.status === "generating")?.id ?? quizzes.data?.find((z) => !z.finished && z.generated > 0)?.id ?? null;
  // keep the auto-opened quiz open once it's finished (otherwise the results would disappear)
  useEffect(() => {
    if (!current && fallback) setCurrent(fallback);
  }, [current, fallback]);
  const open = current ?? fallback;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Quiz</h1>
        <p className="mt-1 text-sm text-slate-500">Multiple-choice questions made from your own study material, with the passage each answer comes from.</p>
      </header>
      <div className="grid items-start gap-6 lg:grid-cols-3">
        <div className="space-y-6">
          <NewQuiz onCreated={setCurrent} />
          <History current={open} onOpen={setCurrent} />
        </div>
        <div className="lg:col-span-2">
          {open ? (
            <TakeQuiz key={open} id={open} onClose={() => setCurrent(null)} />
          ) : (
            <Card title="Quiz">
              <p className="py-10 text-center text-sm text-slate-500">Make a quiz to test yourself on your material.</p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
