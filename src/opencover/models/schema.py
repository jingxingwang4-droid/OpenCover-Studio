from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field, field_validator


def valid_model_id(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9_\-]+", value)) and not PureWindowsPath(value).is_reserved()


def local_asset(value: str) -> str:
    path = PureWindowsPath(value)
    if (
        not value
        or path.name != value
        or value in {".", ".."}
        or value.rstrip(" .") != value
        or ":" in value
        or path.is_reserved()
    ):
        raise ValueError("音色清单只能引用同一目录中的文件")
    return value


class ModelImportSchema(BaseModel):
    required_files: list[str]
    optional_files: list[str] = Field(default_factory=list)
    accepted_extensions: list[str]


class VoiceModel(BaseModel):
    id: str
    display_name: str
    description: str = ""
    engine: Literal["rvc", "ddsp"]
    model_files: list[str]
    index_files: list[str] = Field(default_factory=list)
    config_files: list[str] = Field(default_factory=list)
    avatar: str | None = None
    preview: str | None = None
    preview_source: Literal["uploaded", "bundled", "generated", "none"] = "none"
    preview_source_audio: str | None = None
    recommended_pitch: int = Field(0, ge=-12, le=12)
    voice_gender: Literal["male", "female", "unknown"] = "unknown"
    f0_method: Literal["rmvpe", "fcpe", "harvest", "dio", "crepe", "parselmouth", "pm"] | None = None
    f0_min: float | None = Field(None, ge=20, le=2000)
    f0_max: float | None = Field(None, ge=20, le=4000)
    index_rate: float | None = Field(None, ge=0, le=1)
    protect: float | None = Field(None, ge=0, le=0.5)
    rms_mix_rate: float | None = Field(None, ge=0, le=1)
    silence_threshold_db: float | None = Field(None, ge=-100, le=0)
    source_detail_mix: float | None = Field(None, ge=0, le=0.5)
    source_detail_cutoff_hz: int | None = Field(None, ge=2000, le=12000)
    converted_treble_db: float | None = Field(None, ge=-12, le=12)
    converted_gain: float | None = Field(None, ge=0.5, le=1)
    languages: list[str] = Field(default_factory=list)
    source: str = ""
    author: str = ""
    license: str = ""
    redistribution_allowed: bool = False
    sha256: dict[str, str] = Field(default_factory=dict)
    bundled: bool = False
    featured: bool = False
    sort_order: int = 100
    selectable: bool = True
    quality_status: Literal["verified", "experimental", "rejected"] = "experimental"

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not valid_model_id(value):
            raise ValueError("模型 ID 只能包含小写字母、数字、下划线和连字符")
        return value

    @field_validator("model_files", "index_files", "config_files")
    @classmethod
    def local_weight_files(cls, names: list[str]) -> list[str]:
        return [local_asset(name) for name in names]

    @field_validator("avatar", "preview")
    @classmethod
    def local_media(cls, name: str | None) -> str | None:
        return local_asset(name) if name else None

    @property
    def available(self) -> bool:
        return self.selectable and self.quality_status != "rejected"

    def directory(self, weights_root: Path) -> Path:
        group = "bundled" if self.bundled else "user_models"
        return weights_root / self.engine / group / self.id

    def inference_signature(self) -> str:
        """Stable cache identity for settings that materially change generated audio."""
        fields = (
            self.f0_method,
            self.f0_min,
            self.f0_max,
            self.index_rate,
            self.protect,
            self.rms_mix_rate,
            self.silence_threshold_db,
            self.source_detail_mix,
            self.source_detail_cutoff_hz,
            self.converted_treble_db,
            self.converted_gain,
            self.voice_gender,
        )
        return ":".join("" if value is None else str(value) for value in fields)

    def rvc_options(self) -> dict[str, object]:
        return dict(
            f0_method=self.f0_method or "rmvpe",
            index_rate=self.index_rate if self.index_rate is not None else 0.75,
            protect=self.protect if self.protect is not None else 0.33,
            rms_mix_rate=self.rms_mix_rate if self.rms_mix_rate is not None else 0.25,
        )

    def ddsp_options(self) -> dict[str, object]:
        return dict(
            f0_method=self.f0_method or "rmvpe",
            f0_min=self.f0_min or 50,
            f0_max=self.f0_max or 1100,
            threshold_db=self.silence_threshold_db if self.silence_threshold_db is not None else -60,
        )
