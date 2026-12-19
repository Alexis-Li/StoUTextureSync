"""Exercise the private Painter-to-UE handoff with the real measurement writer."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from plugins.stou_texture_sync.sync_log import SyncLogWriter
from tools.host.match_observations import last_reimport, match_events
from tools.summarize_sync_logs import read_jsonl, summarize

TOOL = Path(__file__).resolve().parents[1] / "tools" / "host" / "match_observations.py"


class MatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.private = self.root / "private.json"
        self.sync = self.root / "sync.jsonl"
        self.ue = self.root / "raw.jsonl"
        self.view = self.root / "compare.json"
        self.out = self.root / "events.jsonl"
        self.inputs = self.private, self.sync, self.ue
        self.writer = SyncLogWriter(self.sync, "s009")
        self.items, self.receipts = [], []
        self.raw = dict(session=self.writer.session, batch=1, edit_end=98, files=self.items,
                        source_dir=str(self.root / "private"))
        for i, stem in enumerate(("private_Arm", "private_Leg"), 1):
            name = stem + ".png"
            digest = str(i) * 32
            self.items.append(dict(name=self.writer.file_id(name), source=name, sha=digest * 2, md5=digest))
            self.receipts.append(dict(kind="reimport", wall=99.5 + i, source=name, asset=stem,
                                      source_path=str(self.root / "private" / name),
                                      path=f"/Game/StoU/{stem}.{stem}", source_match=True,
                                      source_md5=digest, registry_md5=[digest], **{"class": "Texture2D"}))
        self.writer.write("batch", batch=1, generation=1, trigger="auto", full=False,
                          outcome="file_published", expected_count=2, start_wall=99,
                          published_wall=101, last_change_wall=98.25, stall_ms=20,
                          scope={"private": "whole"}, files=[
                              dict(name=f["source"], sha=f["sha"], status="published", published_at=100 + i)
                              for i, f in enumerate(self.items)])
        self.compare = dict(verified=True, boards=2, sources=[f["source"] for f in self.items],
                            paths={f["source"]: f["path"] for f in self.receipts}, after=101.5,
                            first_wall=96, baseline_wall=97, visible_wall=102, last_wall=104,
                            reference="provided", reference_md5={f["source"]: f["md5"] for f in self.items},
                            source_paths={f["source"]: f["source_path"] for f in self.receipts})
        self.private.write_text(json.dumps(self.raw), encoding="utf-8")
        self.view.write_text(json.dumps(self.compare), encoding="utf-8")
        self.log(self.receipts)

    def log(self, rows):
        self.ue.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_first_verified_import_per_file_and_whole_viewport(self):
        a, b = self.receipts
        self.log([{**b, "wall": 103}, {**a, "wall": 99.5}, b, a, {**b, "kind": "report"}])
        self.assertEqual(last_reimport(*self.inputs), 101.5)
        events = match_events(*self.inputs, viewport=self.view)
        self.assertEqual([(e["kind"], e["wall"]) for e in events],
                         [("edit_end", 98), ("reimport", 100.5), ("reimport", 101.5), ("viewport", 102)])
        self.assertNotIn("private", json.dumps(events))
        result = summarize(read_jsonl(self.sync), events)
        self.assertTrue(result["sanitized"])
        self.assertEqual(result["samples"]["s009"]["target"]["pass"], 1)

    def test_partial_publication_or_inconsistent_file_metadata_never_qualifies(self):
        batch, = read_jsonl(self.sync)
        for change in ({"outcome": "partial_publication"}, {"expected_count": 4},
                       {"files": batch["files"][:-1]}, {"outcome": "stale_during_publish"}):
            self.sync.write_text(json.dumps({**batch, **change}), encoding="utf-8")
            self.assertIsNone(last_reimport(*self.inputs))
        self.sync.write_text(json.dumps(batch), encoding="utf-8")
        for files in (self.items[:1], self.items + self.items,
                      [self.items[0], {**self.items[1], "sha": "f" * 64}],
                      [self.items[0], {**self.items[1], "source": "../private/private_Leg.png"}]):
            self.private.write_text(json.dumps({**self.raw, "files": files}), encoding="utf-8")
            self.assertIsNone(last_reimport(*self.inputs))

    def test_requires_actual_reimport_from_expected_texture_and_source_revision(self):
        a, b = self.receipts
        for change in ({"class": "Material"}, {"kind": "post_import"}, {"wall": 100.9},
                       {"source_path": str(self.root / b["source"])}, {"source_match": False},
                       {"asset": "Other"}, {"path": "/Game/Wrong.Asset"},
                       {"source_md5": "c" * 32}, {"registry_md5": ["c" * 32]}, {"source": a["source"]}):
            with self.subTest(change=change):
                self.log([a, {**b, **change}])
                self.assertIsNone(last_reimport(*self.inputs))
                events = match_events(*self.inputs, viewport=self.view)
                self.assertNotIn("viewport", [e["kind"] for e in events])

    def test_cutoff_and_next_replacement_exclude_late_evidence(self):
        self.assertIsNone(last_reimport(*self.inputs, before=101.5))
        events = match_events(*self.inputs, viewport=self.view, before=103)
        self.assertNotIn("viewport", [e["kind"] for e in events])
        batch, = read_jsonl(self.sync)
        later = {**batch, "batch": 2, "files": [{**batch["files"][0], "published_at": 101.25}]}
        with self.sync.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(later) + "\n")
        self.assertIsNone(last_reimport(*self.inputs))

    def test_manual_recovery_and_later_asset_versions_do_not_count_as_automatic_sync(self):
        a, b = self.receipts
        self.log([a, dict(kind="command", cmd="reimport", wall=101.25), b])
        self.assertIsNone(last_reimport(*self.inputs))
        self.log([a, b, {**a, "wall": 102.5, "source_md5": "f" * 32, "registry_md5": ["f" * 32]}])
        self.assertNotIn("viewport", [e["kind"] for e in match_events(*self.inputs, viewport=self.view)])

    def test_no_inference_from_missing_or_unrelated_frames(self):
        self.assertNotIn("viewport", [e["kind"] for e in match_events(*self.inputs)])
        for change in ({"verified": False}, {"after": 101}, {"boards": 1}, {"paths": {}},
                       {"reference": "settled_last_frame"}, {"reference_md5": {}}, {"source_paths": {}},
                       {"reference_md5": {**self.compare["reference_md5"], "private_Arm.png": "0" * 32}},
                       {"source_paths": {**self.compare["source_paths"], "private_Arm.png": "elsewhere"}},
                       {"visible_wall": 100}, {"baseline_wall": 99}, {"sources": ["a.png", "b.png"]}):
            self.view.write_text(json.dumps({**self.compare, **change}), encoding="utf-8")
            events = match_events(*self.inputs, viewport=self.view)
            self.assertNotIn("viewport", [e["kind"] for e in events])
        self.private.write_text(json.dumps({**self.raw, "edit_end": None}), encoding="utf-8")
        self.assertNotIn("edit_end", [e["kind"] for e in match_events(*self.inputs)])

    def test_all_skipped_sources_need_ue_versions_from_one_current_report(self):
        batch, = read_jsonl(self.sync)
        skipped, textures = [], []
        for i in (3, 4):
            stem = f"private_same{i}"
            sha = str(i) * 64
            batch["files"].append(dict(name=f"f00{i}", sha=sha, status="skipped_same", published_at=None))
            skipped.append(dict(name=f"f00{i}", source=stem + ".png", sha=sha, md5=sha[:32]))
            textures.append(dict(source=stem + ".png", source_path=str(self.root / "private" / (stem + ".png")),
                                 source_md5=sha[:32], registry_md5=[sha[:32]], path=f"/Game/StoU/{stem}.{stem}",
                                 wall=102.7, source_match=True))
        batch["expected_count"] = 4
        self.sync.write_text(json.dumps(batch), encoding="utf-8")
        report = dict(kind="report", wall=103, textures=textures)
        self.log(self.receipts + [report])
        self.assertNotIn("viewport", [e["kind"] for e in match_events(*self.inputs, viewport=self.view)])
        self.private.write_text(json.dumps({**self.raw, "skipped": skipped}), encoding="utf-8")
        events = match_events(*self.inputs, viewport=self.view)
        self.assertEqual([e["name"] for e in events if e["kind"] == "baseline"], ["f003", "f004"])
        self.assertEqual(summarize([batch], events)["samples"]["s009"]["target"]["pass"], 1)
        self.assertNotIn("private", json.dumps(events))
        self.assertEqual(last_reimport(*self.inputs), 101.5)
        for change in (dict(registry_md5=["f" * 32]), dict(wall=101), dict(source_match=False),
                       dict(path="/Game/Other.Asset"), dict(source_path="elsewhere"), dict(source_md5="a" * 32)):
            with self.subTest(change=change):
                self.log(self.receipts + [{**report, "textures": [textures[0], {**textures[1], **change}]}])
                result = match_events(*self.inputs, viewport=self.view)
                self.assertNotIn("viewport", [e["kind"] for e in result])
                self.assertEqual(last_reimport(*self.inputs), 101.5)
        self.log(self.receipts + [{**report, "textures": [t]} for t in textures])
        self.assertNotIn("viewport", [e["kind"] for e in match_events(*self.inputs, viewport=self.view)])
        self.log(self.receipts + [{**textures[0], "kind": "reimport", "wall": 102.2}, report])
        self.assertNotIn("viewport", [e["kind"] for e in match_events(*self.inputs, viewport=self.view)])

    def test_cli_does_not_append_twice_or_echo_local_names(self):
        command = [sys.executable, str(TOOL), "--private", str(self.private), "--sync-log", str(self.sync),
                   "--ue-log", str(self.ue), "--viewport", str(self.view), "--out", str(self.out)]
        first = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = subprocess.run(command, capture_output=True, text=True)
        self.assertNotIn("private", first.stdout + second.stdout + second.stderr)
        self.assertEqual(len(read_jsonl(self.out)), 4)
        self.assertNotIn("private", self.out.read_text(encoding="utf-8"))
