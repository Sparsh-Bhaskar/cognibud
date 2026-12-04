import type { ReactNode } from "react";

// Minimal, safe Markdown for model output: headings, bullet/numbered lists, paragraphs,
// **bold**, `code`, and citations like [1] or [1, 2] rendered as clickable chips.
// Builds React elements only (never innerHTML), so model output can't inject markup.

type Cite = (n: number) => void;

function inline(text: string, onCite?: Cite, known?: Set<number>): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\*\*([^*]+)\*\*|`([^`]+)`|\[(\d+(?:\s*,\s*\d+)*)\]/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1] != null) out.push(<strong key={k++} className="font-semibold text-slate-900">{m[1]}</strong>);
    else if (m[2] != null) out.push(<code key={k++} className="rounded bg-slate-100 px-1 py-0.5 text-[0.9em]">{m[2]}</code>);
    else {
      const nums = m[3].split(",").map((s) => Number(s.trim()));
      out.push(
        ...nums.map((n) =>
          known && !known.has(n) ? (
            <span key={k++}>[{n}]</span>
          ) : (
            <button
              key={k++}
              type="button"
              onClick={() => onCite?.(n)}
              className="mx-0.5 inline-flex h-4.5 min-w-4.5 items-center justify-center rounded bg-brand-50 px-1 align-text-top text-[11px] font-semibold text-brand-700 hover:bg-brand-100"
              aria-label={`Source ${n}`}
            >
              {n}
            </button>
          ),
        ),
      );
    }
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function delatex(t: string) {
  return t
    .replace(/\$([^$\n]+)\$/g, "$1")
    .replace(/\\times/g, "×").replace(/\\cdot/g, "·").replace(/\\div/g, "÷").replace(/\\,/g, " ")
    .replace(/\\(?:text|mathrm)\{([^}]*)\}/g, "$1").replace(/\^\{?2\}?/g, "²").replace(/\^\{?3\}?/g, "³");
}

export function Markdown({ text, onCite, sources }: { text: string; onCite?: Cite; sources?: number[] }) {
  const known = sources ? new Set(sources) : undefined;
  const lines = delatex(text).replace(/\r/g, "").split("\n");
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: { text: string; depth: number }[] } | null = null;
  let para: string[] = [];

  const flushPara = () => {
    if (para.length) blocks.push(<p key={blocks.length}>{inline(para.join(" "), onCite, known)}</p>);
    para = [];
  };
  const flushList = () => {
    if (!list) return;
    const items = list.items.map((it, i) => (
      <li key={i} style={it.depth ? { marginLeft: `${it.depth * 1.25}rem`, listStyleType: "circle" } : undefined}>
        {inline(it.text, onCite, known)}
      </li>
    ));
    blocks.push(
      list.ordered ? (
        <ol key={blocks.length} className="list-decimal space-y-1 pl-5">{items}</ol>
      ) : (
        <ul key={blocks.length} className="list-disc space-y-1 pl-5">{items}</ul>
      ),
    );
    list = null;
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    const b = /^\s*[-*•]\s+(.*)$/.exec(line);
    const o = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (!line.trim()) {
      flushPara();
      flushList();
    } else if (h) {
      flushPara();
      flushList();
      blocks.push(
        <p key={blocks.length} className="pt-1 font-semibold text-slate-900">
          {inline(h[2].replace(/\*\*/g, ""), onCite, known)}
        </p>,
      );
    } else if (b || o) {
      flushPara();
      const ordered = !!o;
      if (list && list.ordered !== ordered) flushList();
      list ??= { ordered, items: [] };
      const indent = /^\s*/.exec(raw)![0].replace(/\t/g, "    ").length;
      list.items.push({ text: (b ?? o)![1], depth: Math.min(3, Math.floor(indent / 2)) });
    } else if (list && /^\s{2,}/.test(raw)) {
      list.items[list.items.length - 1].text += " " + line.trim();
    } else {
      flushList();
      para.push(line.trim());
    }
  }
  flushPara();
  flushList();
  return <div className="space-y-2 text-sm leading-relaxed text-slate-700">{blocks}</div>;
}
