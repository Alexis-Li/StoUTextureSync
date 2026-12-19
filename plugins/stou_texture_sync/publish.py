"""Publish staged images with atomic replacement and target deduplication."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .naming import validate_basename
from .target_lock import LOCK_NAME, LockBusy

TEMP_SUFFIX = ".stou-tmp"
STAGE_MARKER = ".stou_stage_dir"
STALE_ERROR = "batch no longer current"
CHUNK_SIZE = 1 << 20


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class FileResult:
    name: str
    status: str
    sha: str = ""
    error: str = ""
    attempts: int = 0
    published_at: float = 0.0
    size_bytes: int = 0


@dataclass
class BatchResult:
    batch: int
    files: list[FileResult] = field(default_factory=list)
    target_locked: bool = False
    error: str = ""
    recovery_required: bool = False

    @property
    def state(self) -> str:
        if self.target_locked:
            return "target_locked"
        if (self.files and not self.error
                and all(file.status in ("published", "skipped_same") for file in self.files)):
            return "file_published"
        if any(file.status == "published" for file in self.files):
            return "partial_publication"
        return "failed"


def clear_stage_dir(stage_root: str) -> Path:
    """Remove only the marked export, never its siblings or a redirected directory."""
    current = Path(stage_root).absolute() / "current"
    marker = current / STAGE_MARKER
    if current.resolve() != current:
        raise RuntimeError("Refusing to clear a redirected staging directory")
    if current.exists() or current.is_symlink():
        if marker.is_symlink() or not marker.is_file():
            raise RuntimeError("Refusing to clear an unowned staging directory")
        shutil.rmtree(current)
    return current


def prepare_stage_dir(stage_root: str) -> str:
    current = clear_stage_dir(stage_root)
    current.mkdir(parents=True)
    (current / STAGE_MARKER).touch(exist_ok=False)
    return str(current)


def _target_path(target, target_dir) -> Path:
    target = Path(target)
    validate_basename(target.name)
    if target.name.casefold() == LOCK_NAME or target.name.casefold().endswith(TEMP_SUFFIX):
        raise ValueError("reserved target file name")
    resolved = target.resolve()
    if target.is_symlink() or (target_dir is not None
                              and resolved.parent != Path(target_dir).absolute()):
        raise ValueError("target must be a file directly inside target_dir")
    return resolved


def publish_file(staged, target, *, target_dir=None, retries=5, delay=0.2,
                 replace=os.replace, staged_sha=None, is_current=None, wait_fn=None) -> FileResult:
    """Write a complete sibling temp file, then replace the target while current."""
    result = FileResult(Path(target).name, "failed")
    current = is_current if is_current is not None else lambda: True
    wait = wait_fn if wait_fn is not None else time.sleep
    if not current():
        result.error = STALE_ERROR
        return result
    temp = None
    try:
        target = _target_path(target, target_dir)
        temp_path = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}{TEMP_SUFFIX}")
        digest = hashlib.sha256()
        with open(staged, "rb") as src, temp_path.open("xb") as dst:
            owned = os.fstat(dst.fileno())
            temp = temp_path
            for chunk in iter(lambda: src.read(CHUNK_SIZE), b""):
                if not current():
                    result.error = STALE_ERROR
                    return result
                dst.write(chunk)
                result.size_bytes += len(chunk)
                digest.update(chunk)
            result.sha = digest.hexdigest()
            if staged_sha is not None and result.sha != staged_sha:
                result.error = "staged file changed after validation"
                return result
            dst.flush()
            os.fsync(dst.fileno())
        for attempt in range(1, retries + 1):
            try:
                # While waiting for a reader the directory or our temp may have changed.
                _target_path(target, target_dir)
                if (not os.path.samestat(owned, temp.lstat())
                        or (attempt > 1 and sha256(temp) != result.sha)):
                    result.error = "temporary file changed before replacement"
                    break
                if not current():
                    result.error = STALE_ERROR
                    break
                result.attempts = attempt
                replace(str(temp), str(target))
            except PermissionError as exc:
                result.error = f"replace: {exc}"
                if attempt < retries:
                    wait(delay)
            except OSError as exc:
                result.error = f"replace: {exc}"
                break
            else:
                temp = None
                result.status = "published"
                result.error = ""
                result.published_at = time.time()
                break
    except (OSError, ValueError, RuntimeError) as exc:
        result.error = str(exc)
    finally:
        if temp is not None:
            try:
                if os.path.samestat(owned, temp.lstat()):
                    temp.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                result.error = f"{result.error}; temp cleanup: {exc}"
    return result


def recovery_path(config, project_id) -> Path:
    """A copied project can have the same UUID. Keep failure state local to this binding."""
    key = str(project_id) + "\0" + os.path.normcase(config.project_path or "")
    token = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return Path(config.target_dir) / f".stou-{token}.incomplete"


def publish_batch(batch, staged, target_dir, *, dedup=True, is_current=lambda: True,
                  lock=None, lock_owner=None, validated_shas=None, recovery=None, full=False,
                  **kwargs) -> BatchResult:
    """Publish final basenames under one writer lock."""
    result = BatchResult(batch)
    try:
        if validated_shas is not None and validated_shas.keys() != staged.keys():
            raise ValueError("validated files do not match the publication plan")
        if len({name.casefold() for name in staged}) != len(staged):
            raise ValueError("duplicate publication target")
        for name in staged:
            validate_basename(name)
            target = _target_path(Path(target_dir) / name, target_dir)
            if target.exists() and not target.is_file():
                raise ValueError(f"target is not a file: {name}")
    except (OSError, ValueError, RuntimeError) as exc:
        return BatchResult(batch, error=str(exc))
    if lock is not None:
        try:
            lock.acquire(lock_owner or f"batch-{batch}")
        except LockBusy as exc:
            return BatchResult(batch, target_locked=True, error=str(exc))
    try:
        # Opening a project, a reload or a process exit must not forget a partial batch.
        # The target lock serializes the marker and file changes from different writers.
        if recovery is not None:
            previous = recovery.exists()
            if previous and not full:
                return BatchResult(batch, error="上次发布未完成", recovery_required=True)
            if previous:
                if recovery.is_symlink() or not recovery.is_file() or recovery.stat().st_size:
                    return BatchResult(batch, error="无法确认恢复标记", recovery_required=True)
            else:
                recovery.touch(exist_ok=False)
            marker = recovery.lstat()
        for name in sorted(staged):
            if not is_current():
                result.files.append(FileResult(name, "failed", error=STALE_ERROR))
                continue
            try:
                target = _target_path(Path(target_dir) / name, target_dir)
                source = staged[name]
                size = os.path.getsize(source)
                staged_sha = validated_shas[name] if validated_shas is not None else sha256(source)
                try:
                    same = dedup and target.is_file() and sha256(str(target)) == staged_sha
                except OSError:
                    same = False
                if same and is_current():
                    file = FileResult(name, "skipped_same", sha=staged_sha, size_bytes=size)
                else:
                    file = publish_file(source, target, target_dir=target_dir, staged_sha=staged_sha,
                                        is_current=is_current, **kwargs)
            except (OSError, ValueError, RuntimeError) as exc:
                file = FileResult(name, "failed", error=str(exc))
            result.files.append(file)
        if recovery is not None:
            complete = result.state == "file_published" and is_current()
            untouched = not previous and not any(f.status == "published" for f in result.files)
            if complete or untouched:
                try:
                    if not os.path.samestat(marker, recovery.lstat()):
                        raise OSError("恢复标记已改变")
                    recovery.unlink()
                except OSError as exc:
                    result.error = str(exc)
                    result.recovery_required = True
            else:
                result.recovery_required = True
    finally:
        if lock is not None:
            try:
                lock.release()
            except OSError as exc:
                result.error = f"target lock release: {exc}"
    return result
