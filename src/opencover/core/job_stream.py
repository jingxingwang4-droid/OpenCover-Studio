"""UTF-8 framing and diagnostics shared by every type of job."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from opencover.adapters.base import _decode_output

LOG = logging.getLogger(__name__)
MAX_PACKET = 1024 * 1024


def lines(buffers: dict[str, bytes], job: str, chunk: bytes) -> list[str]:
    """Split bytes before decoding. Bound incomplete lines from a misbehaving backend."""
    parts = (buffers.get(job, b"") + chunk).split(b"\n")
    tail = parts.pop()
    if len(tail) > MAX_PACKET:
        parts.append(tail[:MAX_PACKET] + b" [truncated]")
        tail = b""
    buffers[job] = tail
    return [_decode_output(raw[:MAX_PACKET]).rstrip("\r") for raw in parts if raw]


def append_log(path: Path, channel: str, records: list[str]) -> None:
    if not records:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat()
        with path.open("a", encoding="utf-8", newline="") as stream:
            for record in records:
                for line in record.splitlines():
                    stream.write(f"{stamp} [{channel}] {line}\n")
    except OSError:
        LOG.exception("无法写入 worker 日志：%s", path)
