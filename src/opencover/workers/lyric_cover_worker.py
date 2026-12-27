from __future__ import annotations

import sys
from pathlib import Path

from opencover.core.worker_protocol import emit
from opencover.pipelines.lyric_cover import LyricCoverPipeline
from opencover.pipelines.requests import LyricCoverRequest
from opencover.workers.runner import WorkerJob, run_worker


def execute(job: WorkerJob) -> Path:
    voice = None if job.payload["engine"] == "native" else job.voice()
    request = LyricCoverRequest.from_payload(job.payload, voice)
    job.send("status", message="正在检查改词组件")
    return LyricCoverPipeline(job.root).run(request, job.directory, job.report)


def main(request_file: str) -> int:
    return run_worker(request_file, "lyric", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
