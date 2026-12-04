// Phase 6: microphone recording and spoken answers. Audio is only kept in memory.
import { useCallback, useEffect, useRef, useState } from "react";
import { speak } from "../api/client";

export type RecState = "idle" | "starting" | "recording";

function pickMime(): string | undefined {
  for (const m of ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"]) {
    if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(m)) return m;
  }
  return undefined;
}

function micError(e: unknown): string {
  const name = (e as Error)?.name;
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Microphone access is blocked. Click the icon at the left of the address bar and allow the microphone.";
  if (name === "NotFoundError") return "No microphone found.";
  if (name === "NotReadableError") return "The microphone is busy in another app.";
  return `Could not start the microphone (${name || "unknown error"}).`;
}

/** Records from the mic. `stop()` resolves with the recording; `level` is 0–1 for a meter. */
export function useRecorder(maxSeconds: number) {
  const [state, setState] = useState<RecState>("idle");
  const [seconds, setSeconds] = useState(0);
  const [level, setLevel] = useState(0);
  const rec = useRef<{ mr: MediaRecorder; stream: MediaStream; ctx: AudioContext; chunks: Blob[]; timer: number; raf: number; t0: number; done: Promise<Blob> } | null>(null);

  const cleanup = useCallback(() => {
    const r = rec.current;
    if (!r) return;
    clearInterval(r.timer);
    cancelAnimationFrame(r.raf);
    r.stream.getTracks().forEach((t) => t.stop()); // the browser's "recording" indicator goes away
    r.ctx.close().catch(() => {});
    rec.current = null;
    setState("idle");
    setLevel(0);
  }, []);

  const stop = useCallback(async (): Promise<Blob | null> => {
    const r = rec.current;
    if (!r) return null;
    if (r.mr.state !== "inactive") r.mr.stop();
    const blob = await r.done;
    cleanup();
    return blob;
  }, [cleanup]);

  const start = useCallback(async (onAutoStop: (b: Blob | null) => void) => {
    if (rec.current) return;
    setState("starting");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
    } catch (e) {
      setState("idle");
      throw new Error(micError(e));
    }
    const mime = pickMime();
    const mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];
    const done = new Promise<Blob>((resolve) => {
      mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
      mr.onstop = () => resolve(new Blob(chunks, { type: mr.mimeType || mime || "audio/webm" }));
    });
    // level meter
    const ctx = new AudioContext();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    ctx.createMediaStreamSource(stream).connect(analyser);
    const buf = new Uint8Array(analyser.fftSize);
    const t0 = performance.now();
    const tick = () => {
      analyser.getByteTimeDomainData(buf);
      let peak = 0;
      for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      setLevel(Math.min(1, peak / 64));
      if (rec.current) rec.current.raf = requestAnimationFrame(tick);
    };
    const timer = window.setInterval(() => {
      const s = (performance.now() - t0) / 1000;
      setSeconds(s);
      if (s >= maxSeconds) stop().then(onAutoStop);
    }, 200);
    rec.current = { mr, stream, ctx, chunks, timer, raf: 0, t0, done };
    rec.current.raf = requestAnimationFrame(tick);
    mr.start(250);
    setSeconds(0);
    setState("recording");
  }, [maxSeconds, stop]);

  const cancel = useCallback(() => {
    const r = rec.current;
    if (r && r.mr.state !== "inactive") r.mr.stop();
    cleanup();
  }, [cleanup]);

  useEffect(() => cancel, [cancel]);
  return { state, seconds, level, start, stop, cancel };
}

/**
 * Speaks streamed text sentence by sentence: the first sentence is sent to the voice as soon as it is
 * complete, the next one is prepared while the current one plays.
 */
export class Speaker {
  private spoken = 0; // characters of the text already queued
  private queue: Promise<Blob | null>[] = [];
  private playing = false;
  private audio: HTMLAudioElement | null = null;
  private ctl = new AbortController();
  private urls: string[] = [];

  constructor(private onChange: (speaking: boolean) => void, private speed = 1) {}

  /** Give the full text so far; complete sentences after what was already queued get spoken. */
  feed(text: string, final = false) {
    const rest = text.slice(this.spoken);
    let cut = -1;
    if (final) cut = rest.length;
    else {
      // end of a sentence or line; wait for some length after the first piece, so speech flows
      const re = /[.!?:](?=\s)|\n/g;
      let m: RegExpExecArray | null;
      while ((m = re.exec(rest))) {
        const end = m.index + 1;
        if (end >= (this.spoken === 0 ? 1 : 60)) cut = end;
      }
    }
    if (cut <= 0) return;
    const piece = rest.slice(0, cut);
    this.spoken += cut;
    if (!/[A-Za-z0-9]/.test(piece)) return;
    this.queue.push(speak(piece, this.speed, this.ctl.signal).catch(() => null));
    if (!this.playing) this.play();
  }

  /** Speak a whole text from the start (replay). */
  say(text: string) {
    this.stop();
    this.feed(text, true);
  }

  private async play() {
    this.playing = true;
    this.onChange(true);
    while (this.queue.length) {
      const blob = await this.queue.shift()!;
      if (this.ctl.signal.aborted) break;
      if (!blob) continue;
      const url = URL.createObjectURL(blob);
      this.urls.push(url);
      await new Promise<void>((resolve) => {
        const a = new Audio(url);
        this.audio = a;
        a.onended = a.onerror = () => resolve();
        this.ctl.signal.addEventListener("abort", () => resolve(), { once: true });
        a.play().catch(() => resolve());
      });
      this.audio = null;
    }
    this.playing = false;
    this.onChange(false);
    this.urls.forEach(URL.revokeObjectURL);
    this.urls = [];
  }

  stop() {
    this.ctl.abort();
    this.audio?.pause();
    this.audio = null;
    this.queue = [];
    this.spoken = 0;
    this.ctl = new AbortController();
    if (!this.playing) this.onChange(false);
  }
}
