"""Integrity and atomic publication of project artifacts."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import types
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


@contextmanager
def staged_file(target: Path) -> Iterator[Path]:
    """Publish only completed writes, even with concurrent worker processes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.part{target.suffix}")
    try:
        yield partial
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def atomic_copy(source: Path, target: Path) -> None:
    with staged_file(target) as partial:
        shutil.copy2(source, partial)


def write_json(path: Path, value: object) -> None:
    with staged_file(path) as partial:
        partial.write_text(
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(*parts: object) -> str:
    payload = json.dumps(
        parts, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def file_identity(path: Path) -> str:
    """Cheap change detector for installed models and large local recordings."""
    stat = path.stat()
    return f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def module_hash(name: str) -> str:
    """Use the same implementation fingerprint for a source build and its packaged worker."""
    spec = importlib.util.find_spec(name)
    loader = spec.loader if spec else None
    code = loader.get_code(name) if hasattr(loader, "get_code") else None
    if not isinstance(code, types.CodeType):
        raise ImportError(f"无法读取缓存依赖的模块 {name}")

    # marshal serializes frozensets in hash-seed order, changing cache keys
    # between worker processes. Ignore line numbers and absolute build paths.
    def stable(value):
        if isinstance(value, types.CodeType):
            return [
                value.co_code.hex(),
                stable(value.co_consts),
                value.co_names,
                value.co_varnames,
                value.co_freevars,
                value.co_cellvars,
                value.co_argcount,
                value.co_posonlyargcount,
                value.co_kwonlyargcount,
                value.co_flags,
                getattr(value, "co_exceptiontable", b"").hex(),
            ]
        if isinstance(value, tuple):
            return ["tuple", [stable(item) for item in value]]
        if isinstance(value, frozenset):
            return ["frozenset", sorted([stable(item) for item in value], key=repr)]
        return [type(value).__name__, repr(value)]

    return hashlib.sha256(json.dumps(stable(code), ensure_ascii=True).encode()).hexdigest()
