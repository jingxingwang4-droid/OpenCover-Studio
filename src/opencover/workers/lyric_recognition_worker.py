from __future__ import annotations

import sys
from pathlib import Path

from opencover.core.worker_protocol import emit
from opencover.pipelines.lyric_recognition import LyricRecognitionPipeline, LyricRecognitionRequest
from opencover.workers.runner import WorkerJob, run_worker


def execute(job: WorkerJob) -> Path:
    request = LyricRecognitionRequest(Path(job.payload["input_path"]).resolve())
    return LyricRecognitionPipeline(job.root).run(request, job.directory, job.report)


def main(request_file: str) -> int:
    return run_worker(request_file, "lyric_recognition", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
