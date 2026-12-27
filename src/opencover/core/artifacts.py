"""Publish immutable stages and validate the exact bytes used by the next stage."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from pathlib import Path

from .files import file_hash, read_json, staged_file, write_json

Validator = Callable[[Path], object]
CACHE_ERRORS = (OSError, TypeError, ValueError, KeyError, AttributeError, RuntimeError)


def _copy_digest(source: Path, dest: Path) -> str:
    sha = hashlib.sha256()
    with source.open("rb") as src, dest.open("wb") as dst:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            sha.update(block)
            dst.write(block)
    return sha.hexdigest()


def publish(folder: Path, files: Mapping[str, Path]) -> None:
    """Publish the manifest last. A killed worker can only leave a cache miss."""
    hashes = {}
    for name, src in files.items():
        with staged_file(folder / name) as part:
            hashes[name] = _copy_digest(src, part)
    write_json(folder / "complete.json", hashes)


def restore(folder: Path, destinations: Mapping[str, Path], validate: Validator | None = None) -> bool:
    """Verify the copied bytes before making any destination visible."""
    try:
        hashes = read_json(folder / "complete.json")
        if validate is not None:
            validate(folder)
        with ExitStack() as stack:
            for name, destination in destinations.items():
                part = stack.enter_context(staged_file(destination))
                if _copy_digest(folder / name, part) != hashes[name]:
                    # A normal return here would commit the context managers.
                    raise ValueError("缓存文件校验失败")
    except CACHE_ERRORS:
        return False
    return True


def is_current(folder: Path, names: tuple[str, ...]) -> bool:
    """For large intermediate files read in place, check the producer's receipt."""
    try:
        hashes = read_json(folder / "complete.json")
        return all(file_hash(folder / name) == hashes[name] for name in names)
    except CACHE_ERRORS:
        return False


def publish_artifacts(source: Path, folder: Path, names: tuple[str, ...]) -> None:
    publish(folder, {name: source / name for name in names})
