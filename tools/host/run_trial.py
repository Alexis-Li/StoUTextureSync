"""Measure one scripted edit in the marked Painter and StoUProbe test sessions."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from prototypes.m0.painter_remote import run
from tools.host import match_observations, ue_observer


def painter(args, operation):
    # Never modify whichever project happens to be open. Trial rechecks the copy and binding.
    reply = args.out / f"{operation}.json"
    code = f"""import json, os
from pathlib import Path
import stou_texture_sync as sync
trial = sync._trial
if (os.getpid() != {args.painter_pid} or trial.root != Path({str(args.root)!r})
        or Path(trial.idle().config.target_dir) != trial.source):
    raise RuntimeError("Wrong test session")
"""
    if operation == "edit":
        code += f"""trial.change({args.variant == 'b'}, color_only={args.color_only}, burst={args.burst})
result = dict(first_edit=trial.edits[0])
"""
    else:
        code += """result = dict(private=trial.collect().name)
"""
    code += f"with Path({str(reply)!r}).open('x', encoding='utf-8') as handle: json.dump(result, handle)"
    run("exec(" + repr(code) + ", {})", timeout=45)
    if not reply.is_file():
        raise RuntimeError(f"Painter did not confirm {operation}. Check the test panel and console.")
    return json.loads(reply.read_text(encoding="utf-8"))


def measure(args):
    frames = ue_observer.capture(args, lambda: painter(args, "edit"))
    if not (args.out / "edit.json").exists():
        raise RuntimeError("No stable pre-edit capture")
    private = args.root / painter(args, "collect")["private"]
    source = json.loads(private.read_text(encoding="utf-8"))
    names = [f["source"] for f in source["files"]]
    request = args.root / "commands" / f"report-{time.time_ns()}.part"
    if request.parent.resolve() != request.parent:
        raise ValueError("Unexpected command directory")
    with request.open("x", encoding="utf-8") as handle:
        json.dump({"id": request.stem, "cmd": "report"}, handle)
    requested = time.time()
    request.rename(request.with_suffix(".json"))
    while time.time() - requested < 15:
        if any(r["kind"] == "report" and r["wall"] >= requested for r in ue_observer.records(args.log)):
            break
        time.sleep(.2)
    paths = private, args.root / "stage" / "sync_log_v2.jsonl", args.log
    complete = match_observations.last_reimport(*paths)
    view = None
    info = dict(batch=source["batch"], changed=len(names), samples=frames["captured"],
                edits=len(source["edits"]), edit_span_s=source["edit_end"] - source["edits"][0])
    if complete is not None:
        info["edit_to_reimport_s"] = complete - source["edit_end"]
        if args.reference:
            try:
                result = ue_observer.compare(args.out, names, complete, args.reference)
            except ValueError as exc:
                info["unverified"] = str(exc).split(" on ")[0]
            else:
                view = args.out / "comparison.json"
                view.write_text(json.dumps(result), encoding="utf-8")
    events = match_observations.match_events(*paths, viewport=view)
    with (args.out / "events.jsonl").open("x", encoding="utf-8") as handle:
        for event in events:
            if event["kind"] == "viewport":
                info["edit_to_viewport_s"] = event["wall"] - source["edit_end"]
            print(json.dumps(event), file=handle)
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="A new capture folder inside the run")
    parser.add_argument("--pid", type=int, required=True, help="StoUProbe editor PID")
    parser.add_argument("--painter-pid", type=int, required=True)
    parser.add_argument("--seconds", type=float, default=12)
    parser.add_argument("--interval", type=float, default=.14)
    parser.add_argument("--variant", choices=("a", "b"), required=True)
    parser.add_argument("--color-only", action="store_true")
    parser.add_argument("--burst", action="store_true",
                        help="Alternate 21 edits 140 ms apart, timing from the final edit")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--confirm-test-edit", action="store_true",
                        help="Change the prepared fill in sample.spp and replace its test sources")
    args = parser.parse_args()
    args.root = args.root.resolve()
    args.log = args.root / "ue.jsonl"
    if not args.confirm_test_edit:
        parser.error("Pass --confirm-test-edit only for the disposable run")
    print(json.dumps(measure(args), indent=2))


if __name__ == "__main__":
    main()
