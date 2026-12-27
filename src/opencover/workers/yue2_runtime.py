"""Offline YuE2 worker for a single full-length performance."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

STYLE = (
    "Mandarin Chinese acoustic pop ballad, warm clear young female lead vocal, "
    "soft and intimate, tender bittersweet delivery, natural diction, acoustic "
    "guitar arpeggios, soft piano, restrained drums, warm bass, studio recording"
)
TOKENS_PER_SECOND = 25


def emit(progress: int, message: str) -> None:
    print(json.dumps({"progress": progress, "message": message}, ensure_ascii=False), flush=True)


@dataclass(frozen=True)
class Job:
    backend: Path
    source: Path
    work: Path
    lyrics: str
    duration: float
    output: Path
    cache: Path | None
    onsets: tuple[float, ...] = ()
    seed: int = 777

    @classmethod
    def read(cls, path: Path) -> Job:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if "items" in data:
            raise ValueError("请重新提交整段改词任务，不再支持局部片段生成")

        def absolute(key: str) -> Path:
            value = Path(data[key])
            if not value.is_absolute():
                raise ValueError(f"{key} 需要绝对路径")
            return value.resolve()

        job = cls(
            absolute("backend_dir"),
            absolute("input_path"),
            absolute("work_dir"),
            data["lyrics"],
            float(data["duration"]),
            absolute("output_path"),
            absolute("score_path") if data.get("score_path") else None,
            tuple(float(value) for value in data.get("onsets", ())),
            data.get("seed", 777),
        )
        if type(job.seed) is not int or not 1 <= job.seed <= 2_147_483_647:
            raise ValueError("YuE2 演唱版本无效")
        if not job.backend.is_dir() or not job.source.is_file():
            raise FileNotFoundError("YuE2 本地后端目录或输入音频不存在")
        if not isinstance(job.lyrics, str) or not job.lyrics.strip():
            raise ValueError("改词翻唱需要非空歌词")
        if not math.isfinite(job.duration) or job.duration <= 0:
            raise ValueError("音频时长必须为正数")
        if job.onsets and (
            len(job.onsets) != len(job.lyrics.splitlines())
            or any(not 0 <= t < job.duration for t in job.onsets)
            or any(a >= b for a, b in zip(job.onsets, job.onsets[1:]))
        ):
            raise ValueError("歌词时间轴与全曲不匹配")
        if job.output.suffix.lower() != ".wav" or job.output in {job.source, path}:
            raise ValueError("需要独立的 WAV 输出路径")
        if job.cache in {job.source, job.output, path, job.work / "run.json"}:
            raise ValueError("谱面缓存路径不能与音频或任务文件相同")
        return job

    @property
    def score(self) -> Path:
        return self.work / "score.abc"

    def configure(self, transcription: bool) -> None:
        # SheetSage2 and YuE2 use incompatible Transformers versions. Only import
        # the appropriate stack in each process, and keep all model access local.
        temp = self.work / "tmp"
        temp.mkdir(parents=True, exist_ok=True)
        os.environ.update(
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
            HF_HOME=str(self.backend / "hf"),
            TORCH_HOME=str(self.backend / "torch"),
            XDG_CACHE_HOME=str(self.backend / "xdg"),
            NUMBA_CACHE_DIR=str(self.backend / "numba"),
            TMP=str(temp),
            TEMP=str(temp),
            TMPDIR=str(temp),
            OMP_NUM_THREADS="4",
            MKL_NUM_THREADS="4",
            PYTHONUTF8="1",
        )
        sys.dont_write_bytecode = True
        roots = (
            [self.backend / "sheetdeps", self.backend]
            if transcription
            else [self.backend / "upstream/src"]
        )
        sys.path[:0] = [str(p) for p in (*roots, self.backend / "sheetadd")]


@contextmanager
def atomic_output(destination: Path):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, suffix=destination.suffix, delete=False
    ) as file:
        tmp = Path(file.name)
    try:
        yield tmp
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)


def transcribe(job: Job) -> None:
    import torch
    from models.SheetSage2.modeling_sheetsage2 import SheetSage2Model

    emit(3, "正在加载 SheetSage2 与 MERT")
    torch.set_num_threads(4)
    models = job.backend / "models"
    model = (
        SheetSage2Model.from_pretrained(
            str(models / "SheetSage2"),
            base_model_path=str(models / "mert_pinned"),
            local_files_only=True,
        )
        .eval()
        .to("cuda")
    )

    def report(event: dict) -> None:
        if event["stage"] in {"encoding", "decoding"}:
            i, n = event["window"], event["windows"]
            partial = event.get("tokens", 0) / model.max_output_seq_len
            emit(6 + int(23 * (i - 1 + partial) / n), f"正在提取旋律与和弦，第 {i}/{n} 段")

    result = model.transcribe(job.source, melody_only=False, dtype="bf16", progress=report)
    if result.get("abc_error") or not result.get("abc"):
        raise RuntimeError(result.get("abc_error") or "转谱未返回有效总谱")
    if not result.get("vocal_notes"):
        raise RuntimeError("音频中未识别到可供改词的演唱旋律")
    # Keep the absolute section times. The ABC text contains only bar positions
    # and the leading tempo, which cannot capture pickups and tempo changes.
    with atomic_output(job.work / "structure.lab") as lab:
        lab.write_text(result.get("labs", {}).get("structure", ""), encoding="utf-8")
    with atomic_output(job.score) as tmp:
        tmp.write_bytes(result["abc"].encode("utf-8"))


def prepare_score(job: Job, request: Path) -> str:
    cached = job.cache is not None and job.cache.is_file()
    if not cached:
        # Exiting the transcription process releases its CUDA context before YuE2 loads.
        # Explicitly pipe both channels. Win32 CREATE_NO_WINDOW does not
        # reliably inherit redirected handles from a packaged GUI process.
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-X",
                "utf8",
                "-u",
                str(Path(__file__).resolve()),
                str(request),
                "--transcribe",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            for line in child.stdout:
                channel = sys.stdout if line.startswith('{"progress":') else sys.stderr
                print(line, file=channel, end="", flush=True)
            if child.wait():
                raise SystemExit(child.returncode)
    else:
        emit(5, "正在读取已缓存的原曲总谱")
    score = (job.cache if cached else job.score).read_text(encoding="utf-8-sig")
    if not score.strip() or not re.search(r"(?m)^K:", score):
        raise ValueError("ABC 总谱为空或缺少调号")
    destination = job.score if cached else job.cache
    if destination is not None and job.cache != job.score:
        with atomic_output(destination) as tmp:
            tmp.write_bytes(score.encode("utf-8"))
    return score


def vocal_sections(score: str) -> list[tuple[str, int]]:
    """Read SheetSage2 section comments and count vocal notes, ignoring chords and rests."""
    sections = []
    for block in re.split(r"(?m)^%[ \t]+", score)[1:]:
        name, _, music = block.partition("\n")
        label = name.strip().title()
        vocal = False
        notes = 0
        for row in music.splitlines():
            if row.startswith("V:"):
                vocal = row[2:].strip().split(" ", 1)[0] == "Vocal"
            elif vocal and not re.match(r"^[A-Za-z]:", row):
                pitches = re.sub(r'"[^"]*"|\[[^]]*\]|%.*', "", row)
                notes += len(re.findall(r"[A-Ga-g]", pitches))
        if label in {"Verse", "Chorus", "Bridge", "Pre-Chorus", "Post-Chorus", "Rap"} and notes:
            sections.append((label, notes))
        elif label in {"Intro", "Outro", "Interlude", "Instrumental", "Solo"}:
            # Pickups and held notes across a section boundary need no new lyric line.
            sections.append((label, notes if notes >= 4 else 0))
    return sections


def section_starts(lab: str, sections: list[tuple[str, int]]) -> list[float]:
    """Read the model's tab-separated times only when its labels match the score."""
    boundaries = []
    index = 0
    for row in lab.splitlines():
        fields = row.split()
        if len(fields) != 3 or index >= len(sections):
            continue
        if fields[2].title() != sections[index][0]:
            continue
        try:
            start = float(fields[0])
        except ValueError:
            return []
        if not math.isfinite(start) or start < 0:
            return []
        if sections[index][1]:
            boundaries.append(start)
        index += 1
    if index != len(sections) or any(a >= b for a, b in zip(boundaries, boundaries[1:])):
        return []
    return boundaries


def structure_lyrics(lyrics: str, score: str, onsets: tuple[float, ...] = (), lab: str = "") -> str:
    """Align complete lines to section weights, without duplicating chorus text."""
    lines = [s.strip() for s in lyrics.splitlines() if s.strip()]
    if any(re.fullmatch(r"\[[^\]]+\]", line) for line in lines):
        return lyrics.strip().replace("\r\n", "\n")
    sections = vocal_sections(score)
    total = sum(notes for _, notes in sections)
    if not total:
        sections = [("Chorus" if len(lines) <= 8 else "Verse", 1)]
        total = 1
    # LRC timestamps refer to the original song. Let a lyric pickup lead
    # the first downbeat by up to one bar. Never split or duplicate a line.
    boundaries = section_starts(lab, sections) if len(onsets) == len(lines) else []
    bpm = re.search(r"(?m)^Q:[^\n]*?(\d+)\s*$", score)
    meter = re.search(r"(?m)^M:\s*(\d+)/(\d+)", score)
    quarter_notes = 4 * int(meter[1]) / max(1, int(meter[2])) if meter else 4
    beat = 60 / max(1, int(bpm[1])) if bpm else 0.6
    pickup = min(4.0, quarter_notes * beat)
    lengths = list(
        accumulate(max(1, len(re.findall(r"[\u3400-\u9fff]|[a-zA-Z0-9]+", s))) for s in lines)
    )
    start = assigned = 0
    remaining = sum(weight > 0 for _, weight in sections)
    blocks = []
    for label, weight in sections:
        if not weight:
            blocks.append(f"[{label}]")
            continue
        remaining -= 1
        if start == len(lines):
            continue
        assigned += weight
        limit = max(start + 1, len(lines) - remaining)
        end = (
            min(range(start, limit), key=lambda i: abs(lengths[i] * total - assigned * lengths[-1])) + 1
        )
        if boundaries and remaining:
            boundary = boundaries[-remaining]
            candidates = [
                i
                for i in range(start + 1, min(len(lines), limit + 1))
                if boundary - pickup <= onsets[i] <= boundary + 5
            ]
            if candidates:
                end = min(candidates, key=lambda i: abs(onsets[i] - boundary))
        blocks.append("\n".join([f"[{label}]", *lines[start:end]]))
        start = end
    if sections[-1][0] != "Outro":
        blocks.append("[Outro]")
    return "\n\n".join(blocks)


def generation_request(job: Job, score: str) -> dict:
    bpm = re.search(r"(?m)^Q:[^\n]*?(\d+)\s*$", score)
    style = STYLE + (f", {bpm.group(1)} BPM" if bpm else "")
    # Leave room for leading rests and a natural ending. A long mandatory
    # minimum after the written vocal part can make the model restart a verse.
    seconds = job.duration
    minimum = round(seconds) if 20 <= seconds <= 40 else seconds * (0.8 if seconds < 20 else 0.9)
    # A short excerpt can have a long piano release. Leave headroom for the
    # natural end marker. The timing pass works from sung boundaries, not this cap.
    maximum = math.ceil(seconds + 15)
    if seconds < 20:
        style += ", one short passage, no repeats, gentle ending"
    structure = job.work / "structure.lab"
    lab = structure.read_text(encoding="utf-8") if job.onsets and structure.is_file() else ""
    return dict(
        style=style,
        lyrics=structure_lyrics(job.lyrics, score, job.onsets, lab),
        abc=score,
        seed=job.seed,
        cot="full",
        id="yue2_full",
        cfg_scale=1.0,
        semantic_sampling=dict(
            temperature=0.9,
            min_tokens=max(1, round(minimum * TOKENS_PER_SECOND)),
            max_tokens=maximum * TOKENS_PER_SECOND,
        ),
    )


def generate(job: Job, score: str) -> None:
    emit(30, "正在加载 YuE2 全谱翻唱模型")
    from yue2 import YuE2Pipeline

    models = job.backend / "models"
    with YuE2Pipeline.from_pretrained(
        str(models / "YuE2-3B"),
        vae=str(models / "YuE2-Vae"),
        device="cuda",
        local_files_only=True,
        backend="torch",
        low_vram=True,
        memory_budget_gib=9.0,
        quantization="none",
        vae_core_frames=256,
        progress=False,
    ) as pipe:
        render_performance(pipe, job, score)
    emit(100, "YuE2 整段重唱已完成")


def render_performance(pipe, job: Job, score: str) -> None:
    import numpy as np
    import torch
    from yue2.protocol import CONTEXT, preflight, token_prefixes

    params = generation_request(job, score)
    progress_value = 30

    def report(percent: int, message: str) -> None:
        nonlocal progress_value
        if percent > progress_value:
            progress_value = percent
            emit(percent, message)

    def render():
        sampling = params["semantic_sampling"]
        available = CONTEXT - len(token_prefixes(preflight(params), pipe.tokenizer))
        expected = math.ceil(job.duration * TOKENS_PER_SECOND)
        if available <= max(expected, sampling["min_tokens"]):
            raise ValueError("歌曲长度、谱面和歌词超出 YuE2 单次上下文，请缩短输入")
        sampling["max_tokens"] = min(sampling["max_tokens"], available)
        count = 0

        def token(phase: str, value: int) -> None:
            nonlocal count
            count += 1
            if count == 1 or count % 100 == 0:
                report(
                    35 + min(40, 40 * count // expected),
                    f"正在按谱演唱，已生成 {count // TOKENS_PER_SECOND} 秒",
                )

        def progress(stage: str, done: int, total: int) -> None:
            if stage == "nar":
                report(75 + 17 * done // total, f"正在合成人声和伴奏 {done}/{total}")
            else:
                report(92 + 6 * done // total, f"正在解码立体声 {done}/{total}")

        return pipe(**params, on_token=token, on_progress=progress)

    song = render()
    seconds = len(song.audio) / song.sample_rate
    if song.sample_rate != 48000 or not np.isfinite(song.audio).all() or not song.audio.size:
        raise RuntimeError("YuE2 返回的音频格式或采样值异常")
    rms = float(np.sqrt(np.mean(np.square(song.audio))))
    receipt = dict(
        seconds=seconds,
        truncated=song.truncated,
        sample_rate=song.sample_rate,
        duration=job.duration,
        rms=rms,
        gpu_max_allocated_mib=torch.cuda.max_memory_allocated() / 2**20,
        parameters={k: v for k, v in params.items() if k != "abc"},
        config=song.config,
        weights=song.weights,
        timing=song.timing,
    )
    with atomic_output(job.work / "run.json") as tmp:
        tmp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    if any(song.truncated.values()):
        raise RuntimeError("YuE2 达到生成长度上限，演唱未完整结束")
    if rms < 1e-5:
        raise RuntimeError("YuE2 返回了静音音频")
    with atomic_output(job.output) as tmp:
        song.save(tmp)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    request = Path(sys.argv[1]).resolve()
    job = Job.read(request)
    transcription = sys.argv[2:] == ["--transcribe"]
    job.configure(transcription)
    if transcription:
        transcribe(job)
    else:
        generate(job, prepare_score(job, request))


if __name__ == "__main__":
    main()
