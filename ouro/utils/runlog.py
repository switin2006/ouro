"""
Run logs: one JSONL file per agent session.

Each line is one event (a model call, a tool call, an answer...) with a
timestamp. These files are how you find out why a run failed, what it cost,
and later what the self-improvement loop learns from.
"""
import json
import os
import threading
import time
import uuid
from typing import Optional

from ouro.utils.config import Config

_OFF = {"", "off", "none", "0", "false", "no"}


class RunLog:
    def __init__(self, path: Optional[str]):
        self.path = path
        self._lock = threading.Lock()

    @classmethod
    def create(cls, label: str) -> "RunLog":
        """A new log file in Config.RUN_LOG_DIR, or a disabled log if logging is off."""
        directory = (Config.RUN_LOG_DIR or "").strip()
        if directory.lower() in _OFF:
            return cls(None)
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            return cls(None)
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{label}-{uuid.uuid4().hex[:6]}.jsonl"
        return cls(os.path.join(directory, name))

    @classmethod
    def disabled(cls) -> "RunLog":
        return cls(None)

    def event(self, kind: str, **data) -> None:
        """Append one event. Logging problems never interrupt the agent."""
        if not self.path:
            return
        record = {"t": round(time.time(), 3), "event": kind, **data}
        line = json.dumps(record, ensure_ascii=False, default=str)
        try:
            with self._lock, open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
