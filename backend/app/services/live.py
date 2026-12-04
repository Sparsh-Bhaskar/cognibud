"""Live events to the UI (WebSocket fan-out) and optional Ubuntu desktop notifications.

Why a WebSocket and not polling: browsers throttle timers in background tabs
(Chrome: down to once a minute), so a polled alert could arrive a minute late
while the student is reading a PDF in another window. Pushed messages are not
throttled. Desktop notifications (``notify-send``) reach the student even when
the browser is minimised.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Any, Dict, Set

log = logging.getLogger(__name__)


class EventHub:
    def __init__(self) -> None:
        self._subs: Set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def publish(self, event: Dict[str, Any]) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:  # a stuck client must not block the others
                log.debug("dropping event for a slow WebSocket client")


class DesktopNotifier:
    def __init__(self) -> None:
        self.binary = shutil.which("notify-send")
        self._tasks: Set[asyncio.Task] = set()

    @property
    def available(self) -> bool:
        return self.binary is not None

    def notify(self, title: str, body: str, urgent: bool = False) -> None:
        if self.binary is None:
            return
        task = asyncio.create_task(self._run(title, body, urgent))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, title: str, body: str, urgent: bool) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.binary, "--app-name=Cognibud", f"--urgency={'critical' if urgent else 'normal'}",
                "--expire-time=8000", title, body,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            )
            _, err = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode:
                log.warning("notify-send failed (%s): %s", proc.returncode, err.decode(errors="replace").strip())
        except Exception as exc:  # no desktop session, D-Bus missing, ...
            log.warning("desktop notification failed: %s", exc)
