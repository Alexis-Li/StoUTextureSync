"""Check the actual exported JSONL, including nested values and unknown fields."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugins.stou_texture_sync.config import ConfigError, parse_config
from plugins.stou_texture_sync.sync_log import SyncLogWriter, valid_record


def batch():
    return dict(
        batch=2, generation=1, trigger="auto", full=False, outcome="partial_publication",
        expected_count=2, first_change_wall=10.1, last_change_wall=10.2, start_wall=11.2,
        published_wall=12.5, wait_after_last_change_s=1, list_s=.1, export_s=1, validate_s=.1,
        publish_s=.1, sp_side_s=2.3, stall_ms=3, not_written=["Private Glow.png"],
        pause_reason="Private material", error="https://example.test/a?q=D:/Private/o.png",
        scope={"Private Coat": "whole", "Private Body": [(0, 0), (1, 1)]},
        files=[
            dict(name="Private Coat.png", status="published", attempts=1, sha="a"*64,
                 size_bytes=100, published_at=12.5, path="../Private"),
            dict(name="Private's normal.png", status="failed", attempts=2, sha="",
                 size_bytes=20, published_at=None, error=r"..\Private\new folder"),
        ])


class SyncLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sync.jsonl"
        self.writer = SyncLogWriter(self.path, "Private's project")

    def assert_path_refused(self, path):
        settings = {"target_dir": str(self.path.parent / "target"), "preset": "Demo"}
        for key in ("log", "log_path"):
            with self.subTest(key=key, path=path.name), self.assertRaises(ConfigError):
                parse_config({**settings, key: str(path)})
        with self.assertRaises(OSError):
            SyncLogWriter(path).write("idle", stall_ms=[1])

    def test_log_never_appends_to_images_projects_settings_or_alternate_streams(self):
        for filename in ("source.png", "other.spp", "settings.json"):
            path = self.path.with_name(filename)
            path.write_bytes(b"original")
            self.assert_path_refused(path)
            self.assertEqual(path.read_bytes(), b"original")
        self.assert_path_refused(self.path.with_name("source.png:trace.jsonl"))

    def test_fresh_and_reused_writers_reject_unrelated_or_incomplete_jsonl(self):
        self.writer.write("idle", stall_ms=[4])
        valid = self.path.read_bytes()
        for data in (b'{"schema": "stou.sync.v1"}\n', b"\xff\n", b"not json\n",
                     valid.rstrip(), valid + b'{"secret": true}\n' + valid):
            self.path.write_bytes(data)
            for writer in (self.writer, SyncLogWriter(self.path)):
                with self.subTest(data=data[:20]), self.assertRaises(OSError):
                    writer.write("idle", stall_ms=[5])
                self.assertEqual(self.path.read_bytes(), data)

    def test_valid_log_reopens_and_does_not_rescan_on_normal_appends(self):
        self.writer.write("idle", stall_ms=[1])
        other = SyncLogWriter(self.path)
        with patch("json.loads", wraps=json.loads) as loads:
            other.write("idle", stall_ms=[2])
            scans = loads.call_count
            other.write("idle", stall_ms=[3])
            self.assertEqual(loads.call_count, scans)
        self.assertEqual([json.loads(line)["stall_ms"] for line in self.path.read_bytes().splitlines()],
                         [[1], [2], [3]])

    def test_even_an_existing_valid_log_cannot_be_a_hard_link(self):
        self.writer.write("idle", stall_ms=[1])
        original = self.path.read_bytes()
        alias = self.path.with_name("alias.jsonl")
        alias.hardlink_to(self.path)
        self.assert_path_refused(alias)
        with self.assertRaises(OSError):
            self.writer.write("idle", stall_ms=[2])
        self.assertEqual(self.path.read_bytes(), original)

    def test_parent_redirected_after_configuration_never_creates_log_in_other_project(self):
        folder = self.path.parent / "logs"
        folder.mkdir()
        settings = parse_config({"target_dir": str(self.path.parent / "target"), "preset": "Demo",
                                 "log_path": str(folder / self.path.name)})
        writer = SyncLogWriter(settings.log_path)
        other = self.path.parent / "other"
        folder.rename(other)
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(other), str(folder))
        else:
            folder.symlink_to(other, target_is_directory=True)
        self.assert_path_refused(folder / self.path.name)
        with self.assertRaises(OSError):
            writer.write("idle", stall_ms=[1])
        self.assertFalse(list(other.iterdir()))

    def test_neutral_ids_and_timing_with_no_arbitrary_text(self):
        self.writer.write("batch", **batch(), preset="../Private", session="Private", wall="Private")
        self.writer.write("batch", **batch())
        text = self.path.read_text(encoding="utf-8")
        for secret in ("Private", "example.test", "D:/", "..", "pause_reason", '"error"'):
            self.assertNotIn(secret, text)
        first, second = map(json.loads, text.splitlines())
        self.assertTrue(valid_record(first))
        self.assertEqual(first["schema"], "stou.sync.v2")
        self.assertEqual(first["sample"], "s000")
        self.assertEqual(first["session"], self.writer.session)
        self.assertEqual(first["files"], second["files"])
        self.assertEqual(first["files"][0]["name"], self.writer.file_id("Private Coat.png"))
        self.assertEqual(first["files"][0]["sha"], "a"*64)
        self.assertEqual(first["files"][1]["attempts"], 2)
        self.assertEqual(first["not_written"], [self.writer.file_id("Private Glow.png")])
        self.assertEqual(first["scope"], {"t001": "whole", "t002": [[0, 0], [1, 1]]})
        self.assertEqual(first["expected_count"], 2)
        self.assertEqual(first["publish_s"], .1)
        self.assertEqual(first["error_code"], "publication")

    def test_idle_is_numeric_and_sessions_are_distinct(self):
        other = SyncLogWriter(self.path, "s009")
        other.write("idle", stall_ms=[0, 8.2], error="private")
        record = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertTrue(valid_record(record))
        self.assertNotIn("error", record)
        self.assertNotEqual(record["session"], self.writer.session)
        self.assertEqual(record["sample"], "s009")
        self.assertEqual(record["stall_ms"], [0, 8.2])
        for value in ("12.3 Private", True, float("nan"), float("inf"), ["Private"]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                other.write("idle", stall_ms=[value])
        self.assertEqual(len(self.path.read_text(encoding="utf-8").splitlines()), 1)

    def test_untrusted_values_in_numeric_fields_and_enums_never_written(self):
        bad = "12.34 Private"
        for field in ("batch", "full", "expected_count", "stall_ms", "list_s", "outcome", "trigger"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.writer.write("batch", **{**batch(), field: bad})
        for field in ("status", "published_at", "size_bytes", "sha", "attempts"):
            data = batch()
            data["files"][0][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.writer.write("batch", **data)
        for tiles in (bad, [[0, bad]], [[0, True]], [[0, 1, bad]]):
            with self.subTest(tiles=tiles), self.assertRaises(ValueError):
                self.writer.write("batch", **{**batch(), "scope": {"coat": tiles}})
        self.assertFalse(self.path.exists())

    def test_invalid_containers_and_fake_enums_fail_before_appending(self):
        class FakeEnum(str):
            def __eq__(self, other):
                return True

        forged = FakeEnum("Private")
        for change in (dict(scope=None), dict(files=[None]), dict(not_written=[None]),
                       dict(trigger=forged), dict(scope={"name": forged}),
                       dict(files=[{**batch()["files"][0], "status": forged}])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.writer.write("batch", **{**batch(), **change})
        self.assertFalse(self.path.exists())

    def test_reader_rejects_extra_keys_and_forged_identifiers(self):
        self.writer.write("batch", **batch())
        data = json.loads(self.path.read_text(encoding="utf-8"))
        for change in (dict(schema="stou.sync.v1"), dict(sample="s1234"), dict(session="Private"),
                       dict(not_written=["Private"]), dict(error="Private"), dict(scope={"body": "whole"}),
                       dict(error_code="Private"), dict(stall_ms=True), dict(expected_count=None),
                       dict(files=[{**data["files"][0], "extra": "Private"}])):
            with self.subTest(change=change):
                self.assertFalse(valid_record({**data, **change}))
        for value in (None, [], {"kind": "batch"}, {**data, "files": [None]}, {**data, "outcome": []}):
            self.assertFalse(valid_record(value))
