"""Resolve finished mixes and handle historic task records."""

from __future__ import annotations

import json
import shutil
from pathlib import Path


def snapshot_lyric_midi(record: dict[str, object], job_dir: Path) -> dict[str, object]:
    """Preserve score attachments when importing historical task records."""
    if record.get("kind") != "lyric" or not isinstance(record.get("options"), dict):
        return record
    options = dict(record["options"])
    if options.get("midi_path"):
        from opencover.lyrics.midi import load_midi

        source = Path(str(options["midi_path"]))
        load_midi(source)
        target = job_dir / "melody.mid"
        shutil.copy2(source, target)
        options.update(midi_path=str(target), midi_original_name=source.name)
    for key, target_name in (
        ("soulx_prompt_metadata_path", "soulx_prompt.json"),
        ("soulx_target_metadata_path", "soulx_target.json"),
    ):
        value = str(options.get(key, "")).strip()
        if not value:
            continue
        source = Path(value)
        if not source.is_file():
            raise FileNotFoundError(f"SoulX metadata 已被移动或删除：{source.name}")
        if source.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("SoulX metadata 不能超过 2 MiB")
        try:
            json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"SoulX metadata 不是有效的 UTF-8 JSON：{source.name}") from exc
        target = job_dir / target_name
        shutil.copy2(source, target)
        options[key] = str(target)
        options[key.replace("_path", "_original_name")] = source.name
    return {**record, "options": options}


def export_source(jobs_root: Path, record: dict) -> Path:
    """Prefer the uncompressed master even if the user originally chose MP3."""
    base = (jobs_root / record["id"]).resolve()
    if base.parent != jobs_root.resolve():
        raise ValueError("任务目录无效")
    masters = {"original": "mix/final.wav", "lyric": "audition/04_final_mix.wav"}
    master = masters.get(record["kind"])
    if master and (base / master).is_file():
        return base / master
    # Subsequent exports continue to use the first master instead of repeatedly encoding MP3.
    if record["kind"] == "export":
        previous = Path(str(record["input_path"]))
        if previous.is_file():
            return previous
    output = Path(str(record["output_path"] or ""))
    if not output.is_file():
        raise FileNotFoundError("这条任务的混音和导出文件都已移动或删除")
    return output
