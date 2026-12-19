"""Shareable sync measurements. Host names and error text stay in memory."""

import json
import math
import os
import re
import stat
import time
import uuid
from pathlib import Path

from .naming import validate_basename

SCHEMA = "stou.sync.v2"
_COMMON = {"schema", "kind", "sample", "session", "wall"}
_BATCH = ("batch", "generation", "trigger", "full", "outcome", "expected_count",
          "start_wall", "published_wall", "last_change_wall", "stall_ms")
_TIMINGS = ("first_change_wall", "wait_after_last_change_s", "list_s", "export_s",
            "validate_s", "publish_s", "sp_side_s")
_FILE = ("status", "sha", "published_at")
_COUNTS = ("attempts", "size_bytes", "width", "height")
_ERROR_CODES = {
    "export_not_success": "export", "naming_error": "validation",
    "missing_outputs": "validation", "unexpected_outputs": "validation",
    "invalid_images": "validation", "target_locked": "lock", "failed": "publication",
    "partial_publication": "publication", "stale_before_publish": "cancelled",
    "stale_during_publish": "cancelled",
}


def _matches(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def valid_file_id(value):
    return _matches(value, r"f[0-9]{3}")


def valid_sha(value):
    return _matches(value, r"[0-9a-f]{64}")


def valid_session(value):
    return _matches(value, r"[0-9a-f]{32}")


def _count(value):
    return type(value) is int and 0 <= value < 2**63


def valid_time(value):
    return _count(value) or (type(value) is float and math.isfinite(value) and value >= 0)


def _valid_scope(scope):
    if type(scope) is not dict:
        return False
    for key, tiles in scope.items():
        if not _matches(key, r"t[0-9]{3}"):
            return False
        if type(tiles) is str and tiles == "whole":
            continue
        if type(tiles) is not list or not all(
                type(tile) in (list, tuple) and len(tile) == 2 and all(map(_count, tile))
                for tile in tiles):
            return False
    return True


def _valid_file(item):
    return (type(item) is dict
            and {"name", *_FILE} <= item.keys() <= {"name", *_FILE, *_COUNTS}
            and valid_file_id(item["name"])
            and type(item["status"]) is str and item["status"] in ("published", "skipped_same", "failed")
            and (type(item["sha"]) is str and (not item["sha"] or valid_sha(item["sha"])))
            and (item["published_at"] is None or valid_time(item["published_at"]))
            and all(_count(item[key]) for key in _COUNTS if key in item))


def valid_record(record: dict) -> bool:
    """Accept only the exact measurement fields, including nested file and tile data."""
    if (type(record) is not dict or not _COMMON <= record.keys() or type(record["kind"]) is not str
            or record["schema"] != SCHEMA or not valid_time(record["wall"])
            or not valid_session(record["session"]) or not _matches(record["sample"], r"s[0-9]{3}")):
        return False
    if record["kind"] == "idle":
        return (record.keys() == _COMMON | {"stall_ms"} and type(record["stall_ms"]) is list
                and all(map(valid_time, record["stall_ms"])))
    required = _COMMON | {*_BATCH, "files", "scope"}
    if (record["kind"] != "batch"
            or not required <= record.keys() <= required | {*_TIMINGS, "not_written", "error_code"}):
        return False
    outcome = record["outcome"]
    missing = record.get("not_written", [])
    return (type(outcome) is str and (outcome == "file_published" or outcome in _ERROR_CODES)
            and ("error_code" not in record or record["error_code"] == _ERROR_CODES.get(outcome))
            and _count(record["batch"]) and record["batch"] > 0
            and _count(record["generation"]) and _count(record["expected_count"])
            and type(record["trigger"]) is str and record["trigger"] in ("auto", "immediate", "full")
            and type(record["full"]) is bool
            and valid_time(record["start_wall"])
            and all(record.get(key) is None or valid_time(record[key])
                    for key in ("published_wall", "last_change_wall", "stall_ms", *_TIMINGS))
            and _valid_scope(record["scope"])
            and type(record["files"]) is list and all(map(_valid_file, record["files"]))
            and type(missing) is list and all(map(valid_file_id, missing)))


def checked_log_path(path):
    """Check the configured spelling before resolving any link or Windows junction."""
    try:
        path = Path(os.path.abspath(Path(path).expanduser()))
        validate_basename(path.name)
        if path.suffix.lower() != ".jsonl" or path.resolve() != path:
            raise OSError("choose a direct .jsonl log path")
        try:
            info = path.lstat()
        except FileNotFoundError:
            return path
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("log must be a regular file with no links")
        return path
    except (ValueError, RuntimeError) as exc:
        raise OSError("invalid log path") from exc


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _check_existing(path):
    try:
        with path.open("rb") as stream:
            for line in stream:
                if not line.endswith(b"\n") or not valid_record(json.loads(line.decode("utf-8"))):
                    raise OSError("log contains unrelated or incomplete records")
    except (ValueError, RecursionError) as exc:
        raise OSError("not a StoUTextureSync log") from exc


class SyncLogWriter:
    def __init__(self, path, sample_name=""):
        self.path = Path(path).expanduser().absolute()
        self._checked = None
        self.session = uuid.uuid4().hex
        self.sample_name = sample_name if _matches(sample_name, r"s[0-9]{3}") else "s000"
        self._files = {}
        self._sets = {}

    @staticmethod
    def _number(lookup, name, prefix):
        if type(name) is not str or not name:
            raise ValueError("missing output or texture set name")
        if name not in lookup:
            if len(lookup) >= 999:
                raise ValueError("too many distinct names in this session")
            lookup[name] = f"{prefix}{len(lookup) + 1:03d}"
        return lookup[name]

    def file_id(self, filename):
        return self._number(self._files, filename, "f")

    def write(self, kind, **fields):
        record = dict(schema=SCHEMA, kind=kind, sample=self.sample_name,
                      session=self.session, wall=time.time())
        if kind == "idle":
            record["stall_ms"] = fields.get("stall_ms")
        elif kind == "batch":
            if (type(fields.get("scope")) is not dict or type(fields.get("files")) is not list
                    or not all(type(item) is dict and "name" in item for item in fields["files"])
                    or type(fields.get("not_written", [])) is not list):
                raise ValueError("invalid measurement scope or outputs")
            record.update((key, fields[key]) for key in _BATCH + _TIMINGS if key in fields)
            if type(fields.get("outcome")) is str and fields["outcome"] in _ERROR_CODES:
                record["error_code"] = _ERROR_CODES[fields["outcome"]]
            record["scope"] = {self._number(self._sets, name, "t"): tiles
                               for name, tiles in fields["scope"].items()}
            record["files"] = [
                {"name": self.file_id(item["name"]),
                 **{key: item[key] for key in _FILE + _COUNTS if key in item}}
                for item in fields["files"]]
            record["not_written"] = [self.file_id(name) for name in fields.get("not_written", [])]
        if not valid_record(record):
            raise ValueError("invalid sync measurement")
        path = checked_log_path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            info = os.fstat(handle.fileno())
            if info.st_size and _signature(info) != self._checked:
                _check_existing(path)
            # The name may have been redirected between the path check and open.
            current = path.lstat()
            if (current.st_nlink != 1 or _signature(current) != _signature(info)
                    or path.resolve() != path):
                raise OSError("log changed while checking its destination")
            line = (json.dumps(record, allow_nan=False) + "\n").encode("utf-8")
            handle.write(line)
            handle.flush()
            updated = os.fstat(handle.fileno())
            self._checked = _signature(updated) if updated.st_size == info.st_size + len(line) else None
