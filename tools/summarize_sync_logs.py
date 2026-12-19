"""Summarize Painter sync batches and verified UE measurements from JSONL logs."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.stou_texture_sync.sync_log import (  # noqa: E402
    valid_file_id, valid_record, valid_session, valid_sha, valid_time,
)

TIMINGS = ("wait_after_last_change_s", "list_s", "export_s", "validate_s",
           "publish_s", "sp_side_s", "stall_ms")
FILE_STATUSES = ("published", "skipped_same", "failed")
MEASUREMENTS = ("edit_to_publish_s", "ue_reimport_s", "event_to_reimport_s",
                "edit_to_reimport_s", "edit_to_viewport_s")


def _unique_fields(pairs):
    # A repeated JSON key could conceal private data before schema validation.
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def read_jsonl(path: Path) -> list[dict]:
    records = []
    with path.open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line, object_pairs_hook=_unique_fields)
            except ValueError:
                raise ValueError(f"invalid JSON on line {number}") from None
            if not isinstance(record, dict):
                raise ValueError(f"expected a JSON object on line {number}")
            records.append(record)
    return records


def valid_event(event) -> bool:
    common = {"kind", "wall", "session", "batch"}
    if (type(event) is not dict or not common <= event.keys() or not valid_session(event["session"])
            or type(event["batch"]) is not int or event["batch"] <= 0 or not valid_time(event["wall"])):
        return False
    if event["kind"] in ("reimport", "baseline"):
        return (event.keys() == common | {"name", "sha"} and valid_file_id(event["name"])
                and valid_sha(event["sha"]))
    if event["kind"] == "viewport":
        return (event.keys() == common | {"verified", "reference"} and type(event["verified"]) is bool
                and event["reference"] == "provided")
    return event["kind"] == "edit_end" and event.keys() == common


def _stats(values) -> dict:
    values = sorted(value for value in values if valid_time(value))
    n = len(values)
    if not n:
        return dict(n=0, median=None, p95=None, max=None)
    return dict(n=n, median=statistics.median(values),
                p95=values[math.ceil(n * 0.95) - 1], max=values[-1])


def _key(record):
    return record["session"], record["batch"]


def _deadlines(batches):
    """After any file is replaced again, the old batch cannot be confirmed as a whole."""
    next_write, deadlines = {}, {}
    for batch in sorted(batches, key=_key, reverse=True):
        session = batch["session"]
        files = batch["files"]
        deadlines[_key(batch)] = min((next_write.get((session, file["name"]), math.inf)
                                      for file in files), default=math.inf)
        for file in files:
            if file["status"] == "published" and valid_time(file["published_at"]):
                next_write[session, file["name"]] = file["published_at"]
    return deadlines


def batch_exclusion(batch):
    """Only complete, time-consistent publications can be matched to UE evidence."""
    files = batch["files"]
    if batch["outcome"] != "file_published" or any(f["status"] == "failed" for f in files):
        return "failed"
    if (not files or len(files) != batch["expected_count"] or len({f["name"] for f in files}) != len(files)
            or not all(valid_sha(f["sha"]) for f in files)
            or batch["full"] != (batch["trigger"] == "full")):
        return "incomplete"
    if any(f["published_at"] is not None for f in files if f["status"] == "skipped_same"):
        return "invalid_time"
    writes = [f["published_at"] for f in files if f["status"] == "published"]
    if not writes:
        return "unchanged" if batch["published_wall"] is None else "invalid_time"
    start, last = batch["start_wall"], batch["last_change_wall"]
    if (not all(valid_time(t) and start <= t <= batch["wall"] for t in writes)
            or batch["published_wall"] != max(writes) or (last is not None and last > start)):
        return "invalid_time"
    return None


def _measure(batch, events, deadline, times, ignored):
    """Append only proven intervals. Return the reason a batch missed viewport measurement."""
    excluded = batch_exclusion(batch)
    if excluded:
        return excluded
    start, last = batch["start_wall"], batch["last_change_wall"]
    files = batch["files"]
    published = {f["name"]: f for f in files if f["status"] == "published"}
    edits = {event["wall"] for event in events if event["kind"] == "edit_end"}
    edit = edits.pop() if len(edits) == 1 else None
    if edit is not None and edit <= start:
        times["edit_to_publish_s"].append(batch["published_wall"] - edit)
    receipts = {}
    for event in events:
        if event["kind"] != "reimport":
            continue
        file = published.get(event["name"])
        if not file or file["sha"] != event["sha"]:
            ignored["wrong_version"] += 1
        elif event["wall"] < file["published_at"]:
            ignored["early"] += 1
        elif event["wall"] >= deadline:
            ignored["superseded"] += 1
        elif file["name"] in receipts:
            ignored["duplicate"] += 1
        else:
            receipts[file["name"]] = event["wall"]
    if receipts.keys() != published.keys():
        return "missing_reimport"
    complete = max(receipts.values())
    times["ue_reimport_s"].append(complete - batch["published_wall"])
    if last is not None:
        times["event_to_reimport_s"].append(complete - last)

    if edit is None or edit > start:
        return "unverified_edit"
    times["edit_to_reimport_s"].append(complete - edit)
    skipped = {(f["name"], f["sha"]) for f in files if f["status"] == "skipped_same"}
    if skipped:
        snapshots = defaultdict(set)
        for event in events:
            if event["kind"] == "baseline" and complete <= event["wall"] < deadline:
                snapshots[event["wall"]].add((event["name"], event["sha"]))
        if skipped not in snapshots.values():
            return "unverified_baseline"
    visible = next((event["wall"] for event in events if event["kind"] == "viewport"
                    and event["verified"] and complete <= event["wall"] < deadline), None)
    if visible is None:
        return "unverified_viewport"
    times["edit_to_viewport_s"].append(visible - edit)
    return None


def _group_summary(records, events, deadlines, counts, target_s):
    excluded, ignored, times = Counter(), Counter(), defaultdict(list)
    for record in records:
        if record.get("schema") == "stou.sync.v1":
            reason = "legacy"
        elif counts[_key(record)] != 1:
            reason = "ambiguous_batch"
        else:
            key = _key(record)
            reason = _measure(record, events.get(key, ()), deadlines[key], times, ignored)
        if reason:
            excluded[reason] += 1
    durations = times["edit_to_viewport_s"]
    passed = sum(value <= target_s for value in durations)
    files = Counter(file["status"] for record in records for file in record["files"])
    return {
        "batches": len(records),
        "outcomes": dict(sorted(Counter(record["outcome"] for record in records).items())),
        "timings": {key: _stats(record.get(key) for record in records) for key in TIMINGS},
        "files": {key: files[key] for key in FILE_STATUSES},
        "ignored_reimports": dict(sorted(ignored.items())),
        **{key: _stats(times[key]) for key in MEASUREMENTS},
        "target": {"pass": passed, "fail": len(durations) - passed, "measured": len(durations),
                   "excluded": dict(sorted(excluded.items()))},
    }


def summarize(sync_records, ue_records=None, idle_records=None, target_s: float = 5.0) -> dict:
    if not valid_time(target_s):
        raise ValueError("target must be finite and non-negative")
    batches, rejected = [], 0
    groups, events, idle = defaultdict(list), defaultdict(list), defaultdict(list)
    for source in (sync_records, ue_records, idle_records):
        for record in source or ():
            if valid_event(record):
                events[_key(record)].append(record)
            elif valid_record(record):
                if record["kind"] == "batch":
                    groups[record["sample"], record["full"]].append(record)
                    batches.append(record)
                elif idle_records is None or source is idle_records:
                    idle[record["sample"]].extend(record["stall_ms"])
            else:
                rejected += 1
                # Legacy labels and file names can be private. Only aggregate numeric timings.
                if (type(record) is dict and record.get("kind") == "batch"
                        and record.get("schema") == "stou.sync.v1"):
                    groups["legacy", False].append({"schema": "stou.sync.v1", "outcome": "legacy",
                                                    "files": [], **{k: record.get(k) for k in TIMINGS}})

    for notifications in events.values():
        notifications.sort(key=lambda event: event["wall"])
    counts = Counter(map(_key, batches))
    deadlines = _deadlines(batches)
    result = {"sanitized": rejected == 0, "rejected_records": rejected,
              "unmatched_events": sum(len(values) for key, values in events.items() if counts[key] != 1),
              "target_s": target_s, "samples": {}}
    for sample in sorted({name for name, _ in groups} | idle.keys()):
        info = _group_summary(groups[sample, False], events, deadlines, counts, target_s)
        if (sample, True) in groups:
            info["full_sync"] = _group_summary(groups[sample, True], events, deadlines, counts, target_s)
        if sample in idle:
            info["idle_stall_ms"] = _stats(idle[sample])
        result["samples"][sample] = info
    return result


def _rows(info, target_s):
    outcomes = ", ".join(f"{key} {count}" for key, count in info["outcomes"].items())
    files = ", ".join(f"{key} {count}" for key, count in info["files"].items())
    lines = [f"Batches: {info['batches']}", f"Outcomes: {outcomes or 'none'}", f"Files: {files}", "",
             "| Metric | n | Median | P95 | Max |", "| --- | ---: | ---: | ---: | ---: |"]
    timings = info["timings"].copy()
    for key in ("idle_stall_ms", *MEASUREMENTS):
        if key in info:
            timings[key] = info[key]
    for key, values in timings.items():
        row = ["—" if value is None else f"{value:.4g}" for value in values.values()]
        lines.append(f"| {key} | {' | '.join(row)} |")
    target = info["target"]
    reasons = ", ".join(f"{key} {count}" for key, count in target["excluded"].items())
    ignored = ", ".join(f"{key} {count}" for key, count in info["ignored_reimports"].items())
    lines.extend(["", f"Edit end to verified viewport · Within {target_s:g} s: "
                  f"{target['pass']}/{target['measured']} ({target['fail']} above target)",
                  f"Excluded batches: {reasons or 'none'}", f"Ignored reimports: {ignored or 'none'}"])
    return lines


def render_markdown(summary: dict) -> str:
    lines = ["# Texture sync summary", "", f"Rejected input records: {summary['rejected_records']}",
             f"Unmatched events: {summary['unmatched_events']}"]
    for sample, info in summary["samples"].items():
        lines.extend(["", f"## {sample}", "", *_rows(info, summary["target_s"])])
        if "full_sync" in info:
            lines.extend(["", "### Full sync", "", *_rows(info["full_sync"], summary["target_s"])])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync-log", required=True, type=Path, help="Painter sync JSONL file")
    parser.add_argument("--ue-log", type=Path, help="optional edit_end, reimport, baseline and viewport JSONL file")
    parser.add_argument("--idle-log", type=Path, help="optional idle heartbeat JSONL file")
    parser.add_argument("--target-s", type=float, default=5.0, help="edit end to verified viewport in seconds")
    parser.add_argument("--out", type=Path, help="output file (default: stdout)")
    parser.add_argument("--markdown", action="store_true", help="write Markdown instead of JSON")
    parser.add_argument("--strict-sanitize", action="store_true",
                        help="exit with status 1 for legacy or nonconforming input records")
    args = parser.parse_args(argv)
    try:
        inputs = [args.sync_log, args.ue_log, args.idle_log]
        if args.out and any(args.out.resolve() == path.resolve() or
                            (args.out.exists() and args.out.samefile(path)) for path in inputs if path):
            raise ValueError("--out must be separate from the input logs")
        records = [read_jsonl(path) if path is not None else None for path in inputs]
        summary = summarize(*records, target_s=args.target_s)
        output = (render_markdown(summary) if args.markdown
                  else json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        if args.out is not None:
            args.out.write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
    except (OSError, UnicodeError) as exc:
        parser.exit(2, f"could not read logs or write summary ({type(exc).__name__})\n")
    except ValueError as exc:
        parser.exit(2, f"error: {exc}\n")
    return int(args.strict_sanitize and not summary["sanitized"])


if __name__ == "__main__":
    raise SystemExit(main())
