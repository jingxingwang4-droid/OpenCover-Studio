from __future__ import annotations

import json
import sys
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class WorkerEvent(BaseModel):
    """One UTF-8 JSON line, validated identically by the sender and the manager."""

    type: Literal["status", "progress", "result", "error"]
    message: str | None = None
    stage: str | None = None
    value: int | None = Field(None, ge=0, le=100, strict=True)
    path: str | None = None
    code: str | None = None

    @model_validator(mode="after")
    def require_payload(self) -> "WorkerEvent":
        if self.type == "progress" and self.value is None:
            raise ValueError("进度事件缺少进度值")
        if self.type == "result" and not (self.path or "").strip():
            raise ValueError("结果事件缺少输出路径")
        if self.type in {"status", "error"} and not (self.message or "").strip():
            raise ValueError("状态或错误事件缺少消息")
        return self

    @classmethod
    def parse_line(cls, line: str) -> "WorkerEvent":
        return cls.model_validate_json(line)

    def job_update(self) -> dict[str, object]:
        if self.type == "progress":
            return {"progress": self.value, "stage": self.stage}
        if self.type == "result":
            return {"status": "completed", "progress": 100, "output_path": self.path}
        if self.type == "error":
            return {"status": "failed", "error": self.message}
        return {}


def emit(kind: str, **data: object) -> None:
    event = WorkerEvent.model_validate({"type": kind, **data})
    line = json.dumps(event.model_dump(exclude_none=True), ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()
