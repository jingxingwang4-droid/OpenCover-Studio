from __future__ import annotations

import sys
from pathlib import Path

from opencover.core.worker_protocol import emit
from opencover.pipelines.voice_training import VoiceTrainingPipeline
from opencover.workers.runner import WorkerJob, run_worker


def execute(job: WorkerJob) -> Path:
    return VoiceTrainingPipeline(job.root).run(
        Path(job.payload["input_path"]),
        job.payload["options"],
        job.directory,
        job.report,
    )


def main(request_file: str) -> int:
    return run_worker(request_file, "training", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
