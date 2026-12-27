"""One index of installed voices. Only changed manifests need parsing."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from opencover.core.files import read_json

from .schema import VoiceModel, valid_model_id

LOG = logging.getLogger(__name__)
ENGINES = ("rvc", "ddsp")
GROUPS = ("bundled", "user_models")
# An inference preset cannot redirect a model to another folder or change its provenance.
PRESETS = {
    "voice_gender",
    "f0_method",
    "f0_min",
    "f0_max",
    "protect",
    "index_rate",
    "rms_mix_rate",
    "silence_threshold_db",
    "recommended_pitch",
    "source_detail_mix",
    "source_detail_cutoff_hz",
    "converted_treble_db",
    "converted_gain",
    "quality_status",
    "selectable",
    "featured",
    "sort_order",
}


def _stamp(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


class ModelRegistry:
    """Cache per registry, not globally. New imports and removed weights are visible immediately."""

    def __init__(self, weights_root: Path):
        self.weights_root = weights_root
        self._presets_path = weights_root.parent / "config/model_inference_overrides.yaml"
        self._preset_stamp = None
        self._presets: dict[str, dict] = {}
        self._known: dict[Path, tuple[tuple[int, int, int], VoiceModel]] = {}

    def _load_presets(self) -> None:
        try:
            stamp = _stamp(self._presets_path)
        except OSError:
            stamp = None
        if self._preset_stamp == stamp:
            return
        self._known.clear()
        self._preset_stamp = stamp
        self._presets = {}
        if stamp is not None:
            try:
                data = yaml.safe_load(self._presets_path.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    self._presets = {
                        key: {k: v for k, v in options.items() if k in PRESETS}
                        for key, options in data.items()
                        if isinstance(options, dict)
                    }
            except (OSError, ValueError, yaml.YAMLError) as exc:
                LOG.warning("忽略损坏的模型推理配置 %s: %s", self._presets_path, exc)

    def _load(self, meta: Path) -> VoiceModel | None:
        try:
            stamp = _stamp(meta)
            cached = self._known.get(meta)
            if not cached or cached[0] != stamp:
                folder = meta.parent
                data = read_json(meta)
                if not isinstance(data, dict):
                    raise ValueError("音色清单需要 JSON 对象")
                if data.get("id") != folder.name or data.get("engine") != folder.parent.parent.name:
                    raise ValueError("音色 ID 或引擎与安装目录不符")
                data["bundled"] = folder.parent.name == "bundled"
                data.update(self._presets.get(folder.name, {}))
                model = VoiceModel.model_validate(data)
                self._known[meta] = stamp, model
            else:
                model = cached[1]
            if model.model_files and all((meta.parent / name).is_file() for name in model.model_files):
                # Caller-side edits must not change subsequent reads or another widget's model.
                return model.model_copy(deep=True)
        except FileNotFoundError:
            self._known.pop(meta, None)
        except (OSError, ValueError) as exc:
            LOG.warning("忽略损坏的模型元数据 %s: %s", meta, exc)
        return None

    def scan(self, engine: str | None = None) -> list[VoiceModel]:
        self._load_presets()
        models = []
        seen = set()
        for current in [engine] if engine in ENGINES else ENGINES:
            for group in GROUPS:
                for meta in (self.weights_root / current / group).glob("*/model.json"):
                    model = self._load(meta)
                    if model and model.id not in seen:
                        seen.add(model.id)
                        models.append(model)
        return sorted(
            models, key=lambda m: (not m.featured, m.sort_order, m.display_name.casefold(), m.id)
        )

    def selectable(self, engine: str | None = None) -> list[VoiceModel]:
        """Return only voices allowed in new conversion jobs."""
        return [model for model in self.scan(engine) if model.available]

    def get(self, model_id: str) -> VoiceModel | None:
        if not valid_model_id(model_id):
            return None
        self._load_presets()
        for engine in ENGINES:
            for group in GROUPS:
                model = self._load(self.weights_root / engine / group / model_id / "model.json")
                if model is not None:
                    return model
        return None

    def hashes(self) -> set[str]:
        return {digest for model in self.scan() for digest in model.sha256.values()}
