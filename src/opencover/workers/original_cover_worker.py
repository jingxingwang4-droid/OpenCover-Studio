from __future__ import annotations

import sys
from pathlib import Path

from opencover.core.worker_protocol import emit
from opencover.pipelines.original_cover import OriginalCoverPipeline
from opencover.pipelines.requests import CoverRequest
from opencover.workers.runner import WorkerJob, run_worker


def execute(job: WorkerJob) -> Path:
    request = CoverRequest.from_payload(job.payload, job.voice())
    job.send("status", message="正在检查组件")
    return OriginalCoverPipeline(job.root).run(request, job.directory, job.report)


def main(request_file: str) -> int:
    return run_worker(request_file, "original", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
