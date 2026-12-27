from __future__ import annotations

import sys
import uuid
from pathlib import Path

from opencover.adapters.backends import DDSPAdapter, RVCAdapter
from opencover.core.files import atomic_copy, file_hash, read_json, write_json
from opencover.core.worker_protocol import emit
from opencover.pipelines.conversion import convert_voice
from opencover.pipelines.requests import CoverRequest
from opencover.workers.runner import WorkerJob, run_worker


def _require_conversion(source: Path, generated: Path) -> None:
    """Reject a dry run even when the WAV header, gain or number of channels changed."""
    from math import gcd

    import numpy as np
    import soundfile as sf

    # convert_voice already verifies duration and signal. Compare the decoded
    # recordings as mono at a common rate, one second at a time.
    with sf.SoundFile(source) as ref, sf.SoundFile(generated) as test:
        if test.format not in {"WAV", "WAVEX", "RF64"}:
            raise RuntimeError("试听输出不是 WAV 文件")
        divisor = gcd(ref.samplerate, test.samplerate)
        energy_a = energy_b = product = 0.0
        while True:
            a = ref.read(ref.samplerate, always_2d=True)
            b = test.read(test.samplerate, always_2d=True)
            if not len(a) or not len(b):
                break
            a = a.mean(axis=1)
            b = b.mean(axis=1)
            if ref.samplerate != test.samplerate:
                from scipy.signal import resample_poly

                b = resample_poly(b, ref.samplerate // divisor, test.samplerate // divisor)
            n = min(len(a), len(b))
            energy_a += float(np.sum(a[:n] ** 2))
            energy_b += float(np.sum(b[:n] ** 2))
            product += float(np.sum(a[:n] * b[:n]))
    if energy_a <= 0 or energy_b <= 0 or abs(product) >= 0.99996 * (energy_a * energy_b) ** 0.5:
        raise RuntimeError("试听与输入干声相同或没有有效信号，请检查音色转换后端")


def _publish_preview(generated: Path, model_dir: Path, source_name: str) -> Path:
    """Commit the verified WAV and metadata together, preserving an existing preview on failure."""
    output = model_dir / "preview.wav"
    metadata_path = model_dir / "model.json"
    metadata = read_json(metadata_path)
    metadata.update(preview=output.name, preview_source="generated", preview_source_audio=source_name)
    metadata.setdefault("sha256", {})[output.name] = file_hash(generated)
    previous = generated.with_suffix(".previous.wav") if output.is_file() else None
    if previous is not None:
        atomic_copy(output, previous)
    atomic_copy(generated, output)
    try:
        write_json(metadata_path, metadata)
    except Exception:
        if previous is None:
            output.unlink(missing_ok=True)
        else:
            # If recovery itself fails, leave the previous file in the job directory.
            previous.replace(output)
        raise
    if previous is not None:
        previous.unlink(missing_ok=True)
    return output


def execute(job: WorkerJob) -> Path:
    model = job.voice()
    source = Path(job.payload["input_path"]).resolve()
    if source.parent != (job.root / "assets/preview_sources").resolve() or not source.is_file():
        raise RuntimeError("标准试听干声未安装")
    request = CoverRequest(source, model.engine, model, model.recommended_pitch, "均衡")
    job.report("convert", 15, "正在使用标准干声生成试听")
    generated = job.directory / f".preview-{uuid.uuid4().hex}.wav"
    try:
        convert_voice(
            job.root,
            request,
            source,
            generated,
            RVCAdapter(job.root / "external_backends/rvc"),
            DDSPAdapter(job.root / "external_backends/ddsp"),
            lambda message: job.report("convert", 55, message),
        )
        job.send("progress", stage="validate", value=90)
        _require_conversion(source, generated)
        output = _publish_preview(generated, model.directory(job.root / "weights"), source.name)
    finally:
        generated.unlink(missing_ok=True)
    job.send("progress", stage="export", value=100)
    return output


def main(request_file: str) -> int:
    return run_worker(request_file, "preview", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
