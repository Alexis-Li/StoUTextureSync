"""Turn one private, read-back-verified Painter manifest and UE run into neutral events.

Call last_reimport(private, sync_log, ue_log) to obtain compare --after. If
files were skipped, request a fresh UE report after this time. Once capture
is complete, append the batch once using --private, --sync-log, --ue-log,
--out and optionally --viewport (private compare JSON with an independent
reference). Use --before for the next replacement outside this Painter session.
Keep all inputs except the neutral sync log private.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from plugins.stou_texture_sync.sync_log import valid_record, valid_time  # noqa: E402
from tools.summarize_sync_logs import _deadlines, batch_exclusion, read_jsonl, valid_event  # noqa: E402


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _bind(files, items):
    """Bind the log's SHA-256 to UE's MD5 using the same local read-back."""
    expected = {file["name"]: file for file in files}
    if len(items) != len(expected):
        return {}
    versions = {}
    for item in items:
        file = expected.pop(item["name"], None)
        source = item["source"]
        if (not file or file["sha"] != item["sha"] or not re.fullmatch("[0-9a-f]{32}", item["md5"])
                or Path(source).name != source or Path(source).suffix.lower() != ".png"
                or source.casefold() in versions):
            return {}
        versions[source.casefold()] = {**item, "published_at": file["published_at"]}
    return versions


def _matches(row, item, root, *, report=False):
    stem = Path(item["source"]).stem
    # The observer's report already selects Texture2D and only logs its object path.
    return ((report or (row.get("class") == "Texture2D" and row.get("asset") == stem))
            and row.get("path") == f"/Game/StoU/{stem}.{stem}"
            and row.get("source") == item["source"]
            and Path(row.get("source_path", "")) == root / item["source"]
            and row.get("source_match") is True and not row.get("revision_error")
            and row.get("registry_md5") == [item["md5"]] and row.get("source_md5") == item["md5"])


def _baseline(report, skipped, root, complete, deadline, common):
    """Confirm every unchanged Texture in one snapshot, never across partial reports."""
    found = {}
    for texture in report.get("textures", ()):
        item = skipped.get(str(texture.get("source")).casefold())
        if not item:
            continue
        if (item["name"] in found or not _matches(texture, item, root, report=True)
                or not valid_time(texture.get("wall")) or not complete <= texture["wall"] < deadline):
            return []
        found[item["name"]] = dict(kind="baseline", wall=report["wall"], name=item["name"],
                                   sha=item["sha"], **common)
    return list(found.values()) if len(found) == len(skipped) else []


def _visible(view, paths, baseline, complete, deadline, run):
    stamps = ("first_wall", "baseline_wall", "after", "visible_wall", "last_wall")
    digests = {item["source"]: item["md5"] for item in run["files"]}
    expected = {name: Path(run["source_dir"]) / name for name in paths}
    sources = view.get("source_paths")
    return (view.get("verified") is True and type(view.get("boards")) is int and view["boards"] == len(paths)
            and view.get("reference") == "provided" and view.get("reference_md5") == digests
            and isinstance(sources, dict) and {name: Path(p) for name, p in sources.items()} == expected
            and view.get("paths") == paths and sorted(view.get("sources", [])) == sorted(paths)
            and all(valid_time(view.get(key)) for key in stamps)
            and view["first_wall"] <= view["baseline_wall"] < baseline and view["after"] == complete
            and complete <= view["visible_wall"] <= view["last_wall"] < deadline)


def _collect(private, sync_log, ue_log, *, before=None, viewport=None):
    run = _read(private)
    batches = [row for row in read_jsonl(Path(sync_log)) if row["kind"] == "batch"]
    common = {"session": run["session"], "batch": run["batch"]}
    matches = [b for b in batches if all(b[k] == v for k, v in common.items())]
    if (len(matches) != 1 or type(run["batch"]) is not int or not all(map(valid_record, batches))
            or (before is not None and not valid_time(before))):
        return [], None
    batch = matches[0]
    root = Path(run["source_dir"])
    if not root.is_absolute() or batch_exclusion(batch):
        return [], None
    versions = _bind((f for f in batch["files"] if f["status"] == "published"), run["files"])
    if not versions:
        return [], None
    deadline = _deadlines(batches)[run["session"], run["batch"]]
    if before is not None:
        deadline = min(before, deadline)
    events, paths = [], {}
    edit = run["edit_end"]
    if valid_time(edit) and edit <= batch["start_wall"]:
        events.append(dict(kind="edit_end", wall=edit, **common))
    unchanged = [f for f in batch["files"] if f["status"] == "skipped_same"]
    skipped = _bind(unchanged, run.get("skipped", []))
    proof = []
    baseline = edit if valid_time(edit) else batch["start_wall"]
    rows = (r for r in read_jsonl(Path(ue_log))
            if valid_time(r.get("wall")) and baseline <= r["wall"] < deadline)
    complete = None
    for row in sorted(rows, key=lambda r: r["wall"]):
        if row.get("kind") == "command" and row.get("cmd") == "reimport":
            deadline = row["wall"]
            break
        if row.get("kind") == "report" and complete is not None and skipped:
            proof = _baseline(row, skipped, root, complete, deadline, common)
            continue
        if row.get("kind") != "reimport":
            continue
        source = row.get("source")
        if isinstance(source, str) and source.casefold() in skipped:
            # A delayed refresh could make an old Texture look current in a later report.
            skipped = {}
            proof = []
            continue
        item = versions.get(source.casefold()) if isinstance(source, str) else None
        if not item or row["wall"] < item["published_at"]:
            continue
        if source in paths:
            # A later revision of the same Texture invalidates the remaining frames.
            if row.get("path") == paths[source] and not _matches(row, item, root):
                deadline = row["wall"]
                break
            continue
        if not _matches(row, item, root):
            continue
        paths[source] = row["path"]
        events.append(dict(kind="reimport", wall=row["wall"], name=item["name"], sha=item["sha"], **common))
        if len(paths) == len(versions):
            complete = row["wall"]
    events.extend(proof)
    if complete is not None and viewport and len(proof) == len(unchanged):
        view = _read(viewport)
        if _visible(view, paths, baseline, complete, deadline, run):
            events.append(dict(kind="viewport", wall=view["visible_wall"], verified=True,
                               reference="provided", **common))
    return events, complete


def last_reimport(private, sync_log, ue_log, *, before=None):
    """Earliest time all changed files were confirmed, or None if not confirmed."""
    return _collect(private, sync_log, ue_log, before=before)[1]


def match_events(private, sync_log, ue_log, *, before=None, viewport=None):
    return _collect(private, sync_log, ue_log, before=before, viewport=viewport)[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("private", "sync-log", "ue-log", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--viewport", type=Path)
    parser.add_argument("--before", type=float)
    args = parser.parse_args(argv)
    try:
        events = match_events(args.private, args.sync_log, args.ue_log, before=args.before, viewport=args.viewport)
        if not events or not all(map(valid_event, events)):
            parser.exit(1, "No confirmed observations for this batch.\n")
        out = args.out
        if out.is_symlink() or out.suffix.lower() != ".jsonl":
            parser.exit(2, "Use a separate JSONL event file.\n")
        separator = ""
        if out.exists():
            if any(out.samefile(path) for path in (args.private, args.sync_log, args.ue_log, args.viewport) if path):
                parser.exit(2, "Output would change an input file.\n")
            prior = read_jsonl(out)
            if not all(map(valid_event, prior)):
                parser.exit(2, "Output contains unexpected records.\n")
            if any(e["session"] == events[0]["session"] and e["batch"] == events[0]["batch"] for e in prior):
                parser.exit(1, "Batch already recorded.\n")
            if prior:
                with out.open("rb") as stream:
                    stream.seek(-1, 2)
                    if stream.read() != b"\n":
                        separator = "\n"
        with out.open("a", encoding="utf-8") as stream:
            stream.write(separator + "".join(json.dumps(e, allow_nan=False) + "\n" for e in events))
        print(json.dumps({"appended": len(events), "viewport": events[-1]["kind"] == "viewport"}))
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        parser.exit(2, "Invalid or unreadable observation files.\n")


if __name__ == "__main__":
    main()
