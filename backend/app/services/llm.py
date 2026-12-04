"""Local model runtime: llama.cpp ``llama-server`` processes managed by the backend.

Two servers, both bound to 127.0.0.1 only:

* **chat** – the answer model (Qwen3.5 GGUF), OpenAI-compatible ``/v1/chat/completions``.
* **embed** – the embedding model (nomic-embed-text v1.5), ``/v1/embeddings``.

They start on first use and stop after ``idle_minutes`` without requests, so the
4–6 GB of RAM the chat model needs is only used while you are asking questions.
Nothing leaves the laptop.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Dict, List, Optional

import httpx

log = logging.getLogger("cognibud.llm")
logging.getLogger("httpx").setLevel(logging.WARNING)  # don't log every health poll / embedding call


class LLMUnavailable(RuntimeError):
    """The runtime or a model file is missing, or the server failed to start."""


def find_llama_server(bin_dir: Optional[Path], storage: Path) -> Optional[Path]:
    """Explicit ``bin_dir``, else the newest ``<storage>/runtime/llama.cpp-*/**/llama-server``."""
    if bin_dir:
        p = bin_dir / "llama-server"
        return p if p.is_file() else None
    runtime = storage / "runtime"
    if not runtime.is_dir():
        return None
    found = sorted(runtime.glob("llama.cpp-*/**/llama-server"), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


@dataclass
class ServerSpec:
    name: str  # "chat" | "embed"
    model: Path
    port: int
    args: List[str] = field(default_factory=list)


class LlamaServer:
    """One llama-server child process, started lazily and stopped when idle."""

    def __init__(self, binary: Optional[Path], spec: ServerSpec, log_dir: Path, start_timeout: float = 120.0) -> None:
        self.binary, self.spec, self.log_dir, self.start_timeout = binary, spec, log_dir, start_timeout
        self.url = f"http://127.0.0.1:{spec.port}"
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.last_used = 0.0
        self.active = 0  # in-flight requests; never unload while > 0
        self._lock = asyncio.Lock()
        self._log_file = None
        self.load_seconds: Optional[float] = None
        self.error: Optional[str] = None
        self.ready = False  # answered /health since the last start

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def problem(self) -> Optional[str]:
        if self.binary is None or not self.binary.is_file():
            return "llama.cpp runtime not found (set COGNIBUD_LLAMA_BIN_DIR)"
        if not self.spec.model.is_file():
            return f"model file not found: {self.spec.model}"
        return None

    async def ensure(self) -> str:
        """Start the server if needed and wait until it answers /health. Returns its base URL."""
        self.last_used = time.monotonic()
        if self.running and self.ready:
            return self.url
        async with self._lock:
            if self.running and self.ready:
                return self.url
            if (p := self.problem()) is not None:
                raise LLMUnavailable(p)
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self.log_dir / f"llama-{self.spec.name}.log", "ab")
            cmd = [str(self.binary), "-m", str(self.spec.model), "--host", "127.0.0.1", "--port", str(self.spec.port), *self.spec.args]
            log.info("starting llama-server (%s): %s", self.spec.name, " ".join(cmd))
            t0 = time.monotonic()
            env = {**os.environ, "LD_LIBRARY_PATH": f"{self.binary.parent}:{os.environ.get('LD_LIBRARY_PATH', '')}"}
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=self._log_file, stderr=self._log_file, stdin=asyncio.subprocess.DEVNULL, env=env
            )
            async with httpx.AsyncClient(timeout=2.0) as c:
                while time.monotonic() - t0 < self.start_timeout:
                    if self.proc.returncode is not None:
                        self.error = f"llama-server ({self.spec.name}) exited with code {self.proc.returncode}; see {self.log_dir}/llama-{self.spec.name}.log"
                        self.proc = None
                        raise LLMUnavailable(self.error)
                    try:
                        r = await c.get(self.url + "/health")
                        if r.status_code == 200:
                            self.load_seconds = round(time.monotonic() - t0, 1)
                            self.ready = True
                            self.error = None
                            log.info("llama-server (%s) ready in %.1fs", self.spec.name, self.load_seconds)
                            self.last_used = time.monotonic()
                            return self.url
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.3)
            await self.stop()
            self.error = f"llama-server ({self.spec.name}) did not become ready in {self.start_timeout:.0f}s"
            raise LLMUnavailable(self.error)

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        self.ready = False
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 10)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
            log.info("llama-server (%s) stopped", self.spec.name)
        if self._log_file:
            self._log_file.close()
            self._log_file = None

    def status(self) -> dict:
        return {
            "model": self.spec.model.name,
            "running": self.running and self.ready,
            "loading": self.running and not self.ready,
            "problem": self.problem(),
            "error": self.error,
            "load_seconds": self.load_seconds,
        }


class LocalLLM:
    """Chat + embedding clients over the two managed servers."""

    def __init__(self, chat: LlamaServer, embed: LlamaServer, idle_minutes: float = 15.0) -> None:
        self.chat, self.embed = chat, embed
        self.idle_seconds = idle_minutes * 60
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=5.0))
        self._watch: Optional[asyncio.Task] = None

    def start(self) -> None:
        self._watch = asyncio.create_task(self._idle_loop())

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
        await self.chat.stop()
        await self.embed.stop()
        await self._http.aclose()

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            for s in (self.chat, self.embed):
                if s.running and s.active == 0 and time.monotonic() - s.last_used > self.idle_seconds:
                    log.info("unloading idle %s model", s.spec.name)
                    await s.stop()

    # --- embeddings -------------------------------------------------------------
    async def embed_texts(self, texts: List[str], batch: int = 32) -> List[List[float]]:
        url = await self.embed.ensure()
        out: List[List[float]] = []
        self.embed.active += 1
        try:
            for i in range(0, len(texts), batch):
                r = await self._http.post(url + "/v1/embeddings", json={"input": texts[i : i + batch]})
                r.raise_for_status()
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                out.extend(d["embedding"] for d in data)
        finally:
            self.embed.active -= 1
            self.embed.last_used = time.monotonic()
        return out

    # --- chat -------------------------------------------------------------------
    def _body(self, messages: List[Dict[str, str]], max_tokens: int, temperature: float, stream: bool, schema: Optional[dict] = None) -> dict:
        body = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": 0.8,
            "stream": stream,
            # Qwen3.5 "thinking" would spend minutes of CPU time before answering.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        if schema is not None:  # grammar-constrained JSON output
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}
        return body

    async def complete(
        self, messages: List[Dict[str, str]], max_tokens: int = 512, temperature: float = 0.3, schema: Optional[dict] = None
    ) -> str:
        url = await self.chat.ensure()
        self.chat.active += 1
        try:
            r = await self._http.post(url + "/v1/chat/completions", json=self._body(messages, max_tokens, temperature, False, schema))
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"] or ""
        finally:
            self.chat.active -= 1
            self.chat.last_used = time.monotonic()

    async def stream(self, messages: List[Dict[str, str]], max_tokens: int = 700, temperature: float = 0.3) -> AsyncIterator[str]:
        url = await self.chat.ensure()
        self.chat.active += 1
        try:
            async with self._http.stream("POST", url + "/v1/chat/completions", json=self._body(messages, max_tokens, temperature, True)) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    delta = json.loads(payload)["choices"][0].get("delta", {}).get("content")
                    if delta:
                        yield delta
        finally:
            self.chat.active -= 1
            self.chat.last_used = time.monotonic()

    def status(self) -> dict:
        return {"chat": self.chat.status(), "embed": self.embed.status(), "idle_unload_minutes": self.idle_seconds / 60}
