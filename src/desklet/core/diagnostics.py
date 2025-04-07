"""诊断日志：只记录事件、匿名请求编号、耗时与错误类别。

不记录问题、回答、剪贴板原文与密钥。
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..core.events import AnswerDelta, CoreEvent, RequestFinished, RequestStarted

_FORBIDDEN_KEYS = frozenset(
    {"text", "question", "answer", "content", "clipboard", "api_key", "secret", "key"}
)


@dataclass
class DiagnosticsLogger:
    """结构化事件日志；字段白名单过滤，禁止写入用户内容。"""

    path: Path
    clock: Callable[[], float] = field(default=time.time)
    _started_at: dict[str, float] = field(default_factory=dict)
    _max_bytes: int = 1024 * 1024

    def handle_event(self, event: CoreEvent) -> None:
        if isinstance(event, RequestStarted):
            self._started_at[event.request_id] = self.clock()
            self._write(
                {
                    "event": "request_started",
                    "request_id": event.request_id,
                    "conversation_id": event.conversation_id,
                }
            )
        elif isinstance(event, AnswerDelta):
            return
        elif isinstance(event, RequestFinished):
            started = self._started_at.pop(event.request_id, None)
            elapsed = int((self.clock() - started) * 1000) if started else None
            self._write(
                {
                    "event": "request_finished",
                    "request_id": event.request_id,
                    "conversation_id": event.conversation_id,
                    "status": event.status.value,
                    "failure_kind": event.failure_kind.value
                    if event.failure_kind
                    else None,
                    "elapsed_ms": elapsed,
                }
            )

    def _write(self, payload: dict[str, object]) -> None:
        safe = {
            key: value
            for key, value in payload.items()
            if key.lower() not in _FORBIDDEN_KEYS
        }
        safe["ts"] = self.clock()
        line = json.dumps(safe, ensure_ascii=False)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > self._max_bytes:
                self.path.replace(self.path.with_suffix(".1"))
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as exc:
            # 日志失败不影响主流程，仅提示到标准错误。
            print(f"desklet diagnostics write failed: {exc}", file=sys.stderr)
