"""Exercise the log reporter with synthetic Painter and UE samples."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.summarize_sync_logs import read_jsonl, summarize

TOOL = Path(__file__).resolve().parents[1] / "tools" / "summarize_sync_logs.py"
SESSION = "a" * 32


def batch(number=1, publish=102, *, sample="s001", session=SESSION, full=False):
    return {
        "schema": "stou.sync.v2", "kind": "batch", "sample": sample, "outcome": "file_published",
        "session": session, "batch": number, "generation": 1, "trigger": "full" if full else "auto",
        "scope": {"t001": "whole"}, "full": full, "expected_count": 2, "wall": publish + 0.1,
        "published_wall": publish, "last_change_wall": publish - 1.5, "start_wall": publish - 1,
        "export_s": 0.4, "wait_after_last_change_s": 0.5, "list_s": 0.05, "validate_s": 0.01,
        "publish_s": 0.1, "sp_side_s": 1.5, "stall_ms": 30,
        "files": [{"name": "f001", "status": "published", "sha": "1" * 64, "published_at": publish - 0.5},
                  {"name": "f002", "status": "published", "sha": "2" * 64, "published_at": publish}],
    }


def evidence(record, *, visible_s=4):
    common = {"session": record["session"], "batch": record["batch"]}
    edit = record["published_wall"] - 2
    return [
        {"kind": "edit_end", "wall": edit, **common},
        *[{"kind": "reimport", "name": file["name"], "sha": file["sha"],
           "wall": file["published_at"] + 0.25, **common}
          for file in record["files"] if file["status"] == "published"],
        *[{"kind": "baseline", "name": file["name"], "sha": file["sha"],
           "wall": record["published_wall"] + 1, **common}
          for file in record["files"] if file["status"] == "skipped_same"],
        {"kind": "viewport", "wall": edit + visible_s, "verified": True, "reference": "provided", **common},
    ]


def report(record, events):
    return summarize([record], events)["samples"]["s001"]


class SummaryTests(unittest.TestCase):
    def test_shared_measurements_are_public_and_viewports_match_complete_batches(self):
        directory = TOOL.parent / "host" / "measurements"
        sync = read_jsonl(directory / "sync.jsonl")
        events = read_jsonl(directory / "observations.jsonl")
        report = summarize(sync, events)
        self.assertTrue(report["sanitized"])
        self.assertEqual(report["unmatched_events"], 0)
        measured = sum(sample["target"]["measured"] for sample in report["samples"].values())
        self.assertGreater(measured, 0)
        self.assertEqual(measured, sum(row["kind"] == "viewport" for row in events))
        # A notification can arrive before the five-second target while the
        # corresponding viewport is late. These cases must survive replay.
        edits = {(e["session"], e["batch"]): e["wall"] for e in events if e["kind"] == "edit_end"}
        visible = {(e["session"], e["batch"]): e["wall"] for e in events if e["kind"] == "viewport"}
        imports = {(e["session"], e["batch"]): e["wall"] for e in events if e["kind"] == "reimport"}
        self.assertTrue(any(imports[key] <= edits[key] + 5 < stamp for key, stamp in visible.items()))
        self.assertEqual(sum(x["target"]["pass"] for x in report["samples"].values()),
                         sum(stamp - edits[key] <= 5 for key, stamp in visible.items()))

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, name, records, encoding="utf-8"):
        path = self.root / name
        path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding=encoding)
        return path

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)],
                              capture_output=True, encoding="utf-8",
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def test_cli_json_markdown_and_separate_full_sync(self):
        first, second, full = batch(), batch(2, 112), batch(3, 122, full=True)
        second["files"][0].update(status="skipped_same", published_at=None)
        second["export_s"] = 1.1
        sync = self.write("sync.jsonl", [first, second, full], encoding="utf-8-sig")
        ue = self.write("ue.jsonl", evidence(full, visible_s=8) + evidence(second, visible_s=5.25)
                        + evidence(first, visible_s=5))
        idle = self.write("idle.jsonl", [{"schema": "stou.sync.v2", "session": SESSION, "sample": "s001",
                                          "kind": "idle", "wall": 88, "stall_ms": [10, 15, 21, 12]}])
        output = self.root / "summary.json"
        args = ["--sync-log", sync, "--ue-log", ue, "--idle-log", idle, "--strict-sanitize"]
        result = self.run_tool(*args, "--out", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertTrue(data["sanitized"])
        self.assertEqual(data["target_s"], 5.0)
        info = data["samples"]["s001"]
        self.assertEqual(info["outcomes"], {"file_published": 2})
        self.assertEqual(info["timings"]["export_s"], {"n": 2, "median": 0.75, "p95": 1.1, "max": 1.1})
        self.assertEqual(info["idle_stall_ms"], {"n": 4, "median": 13.5, "p95": 21, "max": 21})
        self.assertEqual(info["files"], {"published": 3, "skipped_same": 1, "failed": 0})
        self.assertEqual(info["ue_reimport_s"]["median"], 0.25)
        self.assertEqual(info["event_to_reimport_s"]["median"], 1.75)
        self.assertEqual(info["edit_to_viewport_s"], {"n": 2, "median": 5.125, "p95": 5.25, "max": 5.25})
        self.assertEqual(info["target"], {"pass": 1, "fail": 1, "measured": 2, "excluded": {}})
        self.assertEqual(info["full_sync"]["target"]["fail"], 1)
        result = self.run_tool(*args, "--markdown")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("## s001", result.stdout)
        self.assertIn("| edit_to_viewport_s | 2 | 5.125 | 5.25 | 5.25 |", result.stdout)
        self.assertIn("Within 5 s: 1/2", result.stdout)
        self.assertIn("Full sync", result.stdout)

    def test_partial_failed_missing_duplicate_and_empty_publication_are_not_success(self):
        record = batch()
        events = evidence(record)
        a, b = record["files"]
        failed = {**b, "status": "failed", "published_at": None}
        for changes in (
            dict(outcome="partial_publication", files=[a, failed], published_wall=a["published_at"]),
            dict(outcome="failed"), dict(files=[a, failed]), dict(files=[a]), dict(expected_count=3),
            dict(files=[a, a]), dict(files=[], expected_count=0, published_wall=None),
        ):
            with self.subTest(changes=changes):
                result = report({**record, **changes}, events)
                self.assertEqual(result["target"]["measured"], 0)
                self.assertEqual(result["ue_reimport_s"]["n"], 0)
                self.assertEqual(sum(result["target"]["excluded"].values()), 1)

    def test_unchanged_batch_has_no_ue_or_viewport_claim(self):
        record = batch()
        events = evidence(record)
        record["published_wall"] = None
        for file in record["files"]:
            file.update(status="skipped_same", published_at=None)
        result = report(record, events)
        self.assertEqual(result["target"]["excluded"], {"unchanged": 1})
        self.assertEqual(result["event_to_reimport_s"]["n"], 0)

    def test_skipping_a_failed_previous_import_requires_current_ue_baseline(self):
        missed, current = batch(), batch(2, 112)
        current["files"][0].update(status="skipped_same", published_at=None)
        edit, reimport, baseline, view = evidence(current)
        for proof in ([], [{**baseline, "batch": 1}], [{**baseline, "sha": "f" * 64}],
                      [{**baseline, "wall": 111}], [{**baseline, "name": "f002"}]):
            events = [edit, reimport, *proof, view]
            result = summarize([missed, current], events)["samples"]["s001"]
            self.assertEqual(result["target"]["pass"], 0)
            self.assertEqual(result["target"]["excluded"], {"missing_reimport": 1, "unverified_baseline": 1})
            self.assertEqual(result["edit_to_reimport_s"]["n"], 1)
        result = summarize([missed, current], evidence(current))["samples"]["s001"]
        self.assertEqual(result["target"]["pass"], 1)
        self.assertEqual(result["target"]["excluded"], {"missing_reimport": 1})

    def test_a_settled_frame_alone_is_not_viewport_evidence(self):
        record = batch()
        edit, a, b, view = evidence(record)
        old = {k: v for k, v in view.items() if k != "reference"}
        for invalid in (old, {**view, "reference": "settled_last_frame"}):
            summary = summarize([record], [edit, a, b, invalid])
            self.assertFalse(summary["sanitized"])
            self.assertEqual(summary["samples"]["s001"]["target"]["measured"], 0)

    def test_diagnostic_notifications_cannot_replace_edit_end_or_viewport(self):
        record = batch()
        edit, a, b, view = evidence(record)
        for events in ([edit, a, b], [a, b, view], [edit, a, b, {**view, "verified": False}],
                       [edit, a, b, {**view, "wall": b["wall"] - .1}],
                       [edit, {**edit, "wall": edit["wall"] - .5}, a, b, view],
                       [{**edit, "wall": 101.5}, a, b, view]):
            with self.subTest(events=events):
                info = report(record, events)
                self.assertEqual(info["event_to_reimport_s"]["n"], 1)
                self.assertEqual(info["target"]["measured"], 0)
        self.assertEqual(report(record, [])["target"]["excluded"], {"missing_reimport": 1})

    def test_edit_can_finish_after_its_event_but_not_after_export_starts(self):
        record = batch()
        edit, a, b, view = evidence(record)
        info = report(record, [{**edit, "wall": 100.75}, a, b, view])
        self.assertEqual(info["edit_to_viewport_s"]["max"], 3.25)
        self.assertEqual(info["edit_to_publish_s"]["max"], 1.25)
        self.assertEqual(info["edit_to_reimport_s"]["max"], 1.5)
        self.assertEqual(info["event_to_reimport_s"]["max"], 1.75)
        self.assertEqual(report(record, [edit])["edit_to_publish_s"]["n"], 1)

    def test_only_exact_session_batch_file_and_digest_count(self):
        record = batch()
        edit, a, b, view = evidence(record)
        for changes in ({"session": "b" * 32}, {"batch": 2}, {"name": "f003"}, {"sha": "3" * 64},
                        {"sha": []}, {"sha": ""}, {"wall": 101}, {"batch": True}):
            with self.subTest(changes=changes):
                info = report(record, [edit, a, a, {**b, **changes}, view])
                self.assertEqual(info["target"]["measured"], 0)
                self.assertEqual(info["ue_reimport_s"]["n"], 0)
        for digest in ("", [], "bad"):
            record["files"][1]["sha"] = digest
            self.assertFalse(any(s["target"]["pass"] for s in
                                 summarize([record], [edit, a, {**b, "sha": digest}, view])["samples"].values()))

    def test_duplicate_or_unordered_notifications_count_once_per_file_after_its_own_write(self):
        record = batch()
        edit, a, b, view = evidence(record)
        events = [{**b, "wall": 104.5}, {**b, "wall": 101.9}, view, b, a, edit, a, view, edit]
        summary = summarize([record, edit], events)
        info = summary["samples"]["s001"]
        self.assertEqual(info["target"]["pass"], 1)
        self.assertEqual(info["ue_reimport_s"]["median"], .25)
        self.assertEqual(info["ignored_reimports"], {"duplicate": 2, "early": 1})
        duplicate = summarize([record, record], events)["samples"]["s001"]
        self.assertEqual(duplicate["target"]["measured"], 0)

    def test_late_receipt_or_viewport_cannot_confirm_superseded_batch_even_with_same_bytes(self):
        first, second = batch(), batch(2, 105)
        edit, a, b, view = evidence(first)
        for events in ([edit, a, {**b, "wall": 105.1}, {**view, "wall": 105.2}],
                       [edit, a, b, {**view, "wall": 104.6}]):
            info = summarize([second, first], evidence(second) + events)["samples"]["s001"]
            self.assertEqual(info["target"]["measured"], 1)
            self.assertEqual(info["edit_to_viewport_s"]["max"], 4)

    def test_failed_later_write_also_cuts_off_old_version_evidence(self):
        first, second = batch(), batch(2, 105)
        second.update(outcome="partial_publication", published_wall=104.5)
        second["files"][1].update(status="failed", published_at=None)
        edit, a, b, view = evidence(first)
        events = [edit, {**a, "wall": 105.25}, {**a, "sha": "0" * 64}, b, {**view, "wall": 105.75},
                  {**a, "batch": 3}]
        summary = summarize([second, first], events)
        info = summary["samples"]["s001"]
        self.assertEqual(info["ignored_reimports"], {"superseded": 1, "wrong_version": 1})
        self.assertEqual(summary["unmatched_events"], 1)
        self.assertEqual(info["target"]["excluded"], {"failed": 1, "missing_reimport": 1})

    def test_sessions_are_isolated_even_when_file_and_batch_numbers_repeat(self):
        first, second = batch(), batch(session="b" * 32, sample="s002")
        samples = summarize([first, second], evidence(first))["samples"]
        self.assertEqual(samples["s001"]["target"]["pass"], 1)
        self.assertEqual(samples["s002"]["target"]["measured"], 0)

    def test_legacy_logs_are_diagnostic_only_and_not_safe_to_share(self):
        old = {**batch(), "sample": "privateName", "schema": "stou.sync.v1", "outcome": "secret"}
        summary = summarize([old], evidence(old))
        self.assertFalse(summary["sanitized"])
        self.assertNotIn("privateName", json.dumps(summary))
        self.assertNotIn("secret", json.dumps(summary))
        legacy = summary["samples"]["legacy"]
        self.assertEqual(legacy["timings"]["export_s"]["n"], 1)
        self.assertEqual(legacy["target"]["measured"], 0)

    def test_strict_validation_rejects_private_or_unknown_fields_without_echoing_any(self):
        record = batch()
        events = evidence(record)
        leaks = [
            {**record, "sample": "/Users/Private Name/project", "extra": [{r"C:\secret\file": "../secret"}]},
            {**record, "scope": {"privateAsset": "whole"}},
            {**record, "outcome": "https://example.com/C:/private/file"},
            {**events[1], "name": "privateFile"},
            {**events[1], "error": "//fileserver/secret"},
            {**events[-1], "verified": 1},
        ]
        for leak in leaks:
            with self.subTest(leak=leak):
                summary = summarize([leak])
                self.assertFalse(summary["sanitized"])
                self.assertNotIn("private", json.dumps(summary).lower())
        sync = self.write("sync.jsonl", leaks)
        result = self.run_tool("--sync-log", sync, "--strict-sanitize")
        self.assertEqual(result.returncode, 1)
        self.assertFalse(json.loads(result.stdout)["sanitized"])
        self.assertNotIn("private", result.stdout.lower())
        self.assertNotIn("secret", result.stdout)

    def test_malformed_jsonl_and_output_over_input_are_errors(self):
        path = self.root / "private.jsonl"
        path.write_text('{}\n{broken}\n', encoding="utf-8")
        result = self.run_tool("--sync-log", path)
        self.assertEqual(result.returncode, 2)
        self.assertIn("line 2", result.stderr)
        self.assertNotIn("private", result.stderr)
        result = self.run_tool("--sync-log", path, "--out", path)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), '{}\n{broken}\n')
        path.write_text('{"sample":"private","sample":"s001"}\n', encoding="utf-8")
        result = self.run_tool("--sync-log", path, "--strict-sanitize")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("private", result.stderr)
