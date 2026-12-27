from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from opencover.core.files import file_hash as sha256

from .registry import ModelRegistry
from .schema import ModelImportSchema, VoiceModel, valid_model_id

RVC_SCHEMA = ModelImportSchema(
    required_files=[".pth", ".pt"],
    optional_files=[".index"],
    accepted_extensions=[".pth", ".pt", ".index"],
)
DDSP_SCHEMA = ModelImportSchema(
    required_files=[".pt"],
    optional_files=[".yaml", ".yml"],
    accepted_extensions=[".pt", ".ckpt", ".yaml", ".yml"],
)
MAX_WEIGHT_BYTES = 8 * 1024**3
MAX_IMAGE_BYTES = 20 * 1024**2
MAX_PREVIEW_BYTES = 200 * 1024**2


def _slug(name: str) -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return (ascii_part or "voice")[:40] + "_" + uuid.uuid4().hex[:8]


def _copy_exclusive(source: Path, target: Path) -> str:
    # Fingerprint the bytes actually copied, without a second read of a large index.
    digest = hashlib.sha256()
    with source.open("rb") as src, target.open("xb") as dst:
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(chunk)
            dst.write(chunk)
    return digest.hexdigest()


class ModelImporter:
    def __init__(self, weights_root: Path, ffmpeg: Path | None = None):
        self.weights_root = weights_root
        self.ffmpeg = ffmpeg
        self.registry = ModelRegistry(weights_root)

    def import_model(
        self,
        *,
        engine: str,
        weight: Path,
        display_name: str,
        description: str = "",
        index_or_config: Path | None = None,
        avatar: Path | None = None,
        preview: Path | None = None,
        model_id: str | None = None,
        voice_gender: str = "unknown",
    ) -> VoiceModel:
        if engine not in {"rvc", "ddsp"}:
            raise ValueError("不支持的引擎")
        weight = weight.resolve(strict=True)
        schema = RVC_SCHEMA if engine == "rvc" else DDSP_SCHEMA
        if weight.suffix.lower() not in schema.accepted_extensions or weight.suffix.lower() in {
            ".json",
            ".yaml",
            ".yml",
            ".index",
        }:
            raise ValueError(f"{engine.upper()} 权重扩展名不正确")
        if not 1024 <= weight.stat().st_size <= MAX_WEIGHT_BYTES:
            raise ValueError("权重文件大小异常")
        identity = model_id or _slug(display_name)
        if not valid_model_id(identity):
            raise ValueError("无效的模型 ID")
        if self.registry.get(identity):
            raise ValueError("模型 ID 已存在")
        destination = self.weights_root / engine / "user_models" / identity
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            raise FileExistsError(f"该目录已存在：{destination.name}")
        # Keep a partial import out of all registry scans. Publish on the same volume.
        with tempfile.TemporaryDirectory(dir=self.weights_root, prefix=".import-") as stage:
            target = Path(stage) / identity
            target.mkdir()
            model_name = "model" + weight.suffix.lower()
            digest = _copy_exclusive(weight, target / model_name)
            if digest in self.registry.hashes():
                raise ValueError("此权重已经导入")
            indexes: list[str] = []
            configs: list[str] = []
            hashes = {model_name: digest}
            if index_or_config:
                extra = index_or_config.resolve(strict=True)
                expected = {".index"} if engine == "rvc" else {".yaml", ".yml"}
                if extra.suffix.lower() not in expected:
                    raise ValueError("索引/配置文件类型与引擎不匹配")
                extra_name = "model.index" if engine == "rvc" else "config.yaml"
                hashes[extra_name] = _copy_exclusive(extra, target / extra_name)
                (indexes if engine == "rvc" else configs).append(extra_name)
            avatar_name = self._avatar(avatar, target, display_name)
            preview_name = self._preview(preview, target) if preview else None
            for asset in target.glob("avatar*"):
                hashes[asset.name] = sha256(asset)
            for asset in target.glob("preview*"):
                hashes[asset.name] = sha256(asset)
            model = VoiceModel(
                id=identity,
                display_name=display_name.strip() or identity,
                description=description.strip(),
                engine=engine,
                model_files=[model_name],
                index_files=indexes,
                config_files=configs,
                avatar=avatar_name,
                preview=preview_name,
                preview_source="uploaded" if preview_name else "none",
                sha256=hashes,
                voice_gender=voice_gender,
            )
            (target / "model.json").write_text(model.model_dump_json(indent=2), encoding="utf-8")
            target.rename(destination)
            return model

    def _avatar(self, source: Path | None, target: Path, label: str) -> str:
        output = target / "avatar.webp"
        if source:
            source = source.resolve(strict=True)
            if source.stat().st_size > MAX_IMAGE_BYTES:
                raise ValueError("头像不能超过 20 MB")
            if source.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                raise ValueError("头像仅支持 PNG、JPG 或 WebP")
            try:
                with Image.open(source) as image:
                    if (
                        image.format not in {"JPEG", "PNG", "WEBP"}
                        or image.width * image.height > 40_000_000
                    ):
                        raise ValueError("头像图片格式或尺寸异常")
                    image.verify()
                with Image.open(source) as image:
                    image = ImageOps.exif_transpose(image).convert("RGB")
                    image = ImageOps.fit(image, (512, 512), method=Image.Resampling.LANCZOS)
                    image.save(output, "WEBP", quality=90)
                _copy_exclusive(source, target / f"avatar_original{source.suffix.lower()}")
            except (UnidentifiedImageError, OSError) as exc:
                raise ValueError("头像不是有效图片") from exc
        else:
            from PIL import ImageDraw, ImageFont

            image = Image.new("RGB", (512, 512), "#536B78")
            draw = ImageDraw.Draw(image)
            letter = (label.strip() or "V")[0].upper()
            try:
                font = ImageFont.truetype(
                    str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyhbd.ttc"), 216
                )
            except OSError:
                font = ImageFont.load_default(size=216)
            draw.text((256, 240), letter, fill="white", anchor="mm", font=font)
            image.save(output, "WEBP", quality=90)
        return output.name

    def _preview(self, source: Path, target: Path) -> str:
        source = source.resolve(strict=True)
        if source.suffix.lower() not in {".wav", ".flac", ".mp3", ".m4a"}:
            raise ValueError("试听仅支持 WAV、FLAC、MP3 或 M4A")
        if not 1 <= source.stat().st_size <= MAX_PREVIEW_BYTES:
            raise ValueError("试听文件大小异常")
        original = target / f"preview_original{source.suffix.lower()}"
        _copy_exclusive(source, original)
        output = target / "preview.wav"
        if self.ffmpeg and self.ffmpeg.is_file():
            result = subprocess.run(
                [
                    str(self.ffmpeg),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(source),
                    "-t",
                    "15",
                    "-ar",
                    "44100",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(output),
                ],
                capture_output=True,
                text=True,
                encoding="utf8",
                errors="replace",
                timeout=90,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode:
                raise ValueError(result.stderr.strip() or "FFmpeg 无法解析试听音频")
        else:
            if source.suffix.lower() != ".wav":
                raise ValueError("未安装 FFmpeg 时仅支持上传 WAV 试听")
            try:
                with wave.open(str(source), "rb") as wav:
                    if (
                        wav.getnchannels() not in {1, 2}
                        or wav.getframerate() < 8000
                        or wav.getnframes() <= 0
                    ):
                        raise ValueError("试听 WAV 参数异常")
            except (wave.Error, EOFError) as exc:
                raise ValueError("试听不是有效 WAV") from exc
            # WAV-only fallback keeps the upload intact and limits the listening copy.
            with wave.open(str(original), "rb") as wav, wave.open(str(output), "wb") as sample:
                sample.setparams(wav.getparams())
                sample.writeframes(wav.readframes(15 * wav.getframerate()))
        from opencover.audio.processing import validate_audio

        validate_audio(output, require_signal=True)
        return "preview.wav"

    def update_model(
        self,
        model_id: str,
        *,
        display_name: str,
        description: str,
        recommended_pitch: int,
        languages: list[str],
        voice_gender: str = "unknown",
        avatar: Path | None = None,
        preview: Path | None = None,
        remove_preview: bool = False,
        featured: bool | None = None,
    ) -> VoiceModel:
        model = self.registry.get(model_id)
        if model is None:
            raise ValueError("找不到音色")
        directory = model.directory(self.weights_root)
        metadata_path = directory / "model.json"
        temporary = directory / f".asset-update-{uuid.uuid4().hex}"
        temporary.mkdir()
        updates: dict[str, object] = {
            "display_name": display_name.strip() or model.display_name,
            "description": description.strip(),
            "recommended_pitch": recommended_pitch,
            "voice_gender": voice_gender,
            "languages": [item.strip() for item in languages if item.strip()],
        }
        if featured is not None:
            updates["featured"] = featured
        preserve_recovery = False
        try:
            # Validate every replacement before touching the installed assets.
            replaced_patterns = []
            if avatar is not None:
                avatar_name = self._avatar(avatar, temporary, display_name)
                replaced_patterns.append("avatar*")
                updates["avatar"] = avatar_name
            if remove_preview:
                updates.update(
                    {"preview": None, "preview_source": "none", "preview_source_audio": None}
                )
            if preview is not None:
                preview_name = self._preview(preview, temporary)
                updates.update(
                    {
                        "preview": preview_name,
                        "preview_source": "uploaded",
                        "preview_source_audio": preview.name,
                    }
                )
            if preview is not None or remove_preview:
                replaced_patterns.append("preview*")
            changed = VoiceModel.model_validate({**model.model_dump(), **updates})
            removed = {
                p.name for pattern in replaced_patterns for p in directory.glob(pattern) if p.is_file()
            }
            staged = {p.name: p for p in temporary.iterdir() if p.is_file()}
            hashes = {
                key: value
                for key, value in changed.sha256.items()
                if not key.startswith(("avatar", "preview"))
            }
            for pattern in ("avatar*", "preview*"):
                for asset in directory.glob(pattern):
                    if asset.is_file() and asset.name not in removed:
                        hashes[asset.name] = sha256(asset)
            hashes.update({name: sha256(asset) for name, asset in staged.items()})
            changed = changed.model_copy(update={"sha256": hashes})
            partial = temporary / "model.json"
            partial.write_text(changed.model_dump_json(indent=2), encoding="utf-8")
            staged["model.json"] = partial
            affected = removed | set(staged)
            backup = temporary / "previous"
            backup.mkdir()
            originals = {name for name in affected if (directory / name).is_file()}
            for name in originals:
                shutil.copy2(directory / name, backup / name)
            try:
                for name, asset in staged.items():
                    if name != "model.json":
                        os.replace(asset, directory / name)
                for name in removed - set(staged):
                    (directory / name).unlink()
                os.replace(partial, metadata_path)
            except Exception:
                try:
                    for name in affected:
                        if name in originals:
                            shutil.copy2(backup / name, directory / name)
                        else:
                            (directory / name).unlink(missing_ok=True)
                except OSError as exc:
                    preserve_recovery = True
                    raise RuntimeError(f"保存及回滚失败，原文件备份保留在：{backup}") from exc
                raise
            return changed
        finally:
            if not preserve_recovery:
                shutil.rmtree(temporary, ignore_errors=True)

    def delete_user_model(self, model_id: str) -> None:
        model = self.registry.get(model_id)
        if model is None:
            raise ValueError("找不到音色")
        if model.bundled:
            raise ValueError("内置音色不能从音色管理页删除")
        directory = model.directory(self.weights_root).resolve()
        expected_parent = (self.weights_root / model.engine / "user_models").resolve()
        if directory.parent != expected_parent or not directory.is_relative_to(
            self.weights_root.resolve()
        ):
            raise ValueError("模型目录越界")
        shutil.rmtree(directory)
