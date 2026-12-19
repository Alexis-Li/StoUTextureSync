"""Guard the isolated UE run, observed source revision, and real-viewport evidence."""

import gc
import hashlib
import json
import os
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import Mock, patch

from prototypes.m0.ue_make_project import write_project
from tools.host import ue_observer as observer

try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None


class ObserverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "source"
        self.project = Path(write_project(str(self.root / "project"), str(self.source)))

    def test_wrong_or_unmarked_project_cannot_start_m0_setup(self):
        command = self.root / "commands"
        log = self.root / "ue.jsonl"

        def check(opened, source, commands=command):
            return observer.check_run(self.root, self.project, opened, source, commands, log)

        with self.assertRaises(ValueError):
            check(self.project, self.source)
        (self.root / ".stou-observer").touch()
        self.assertEqual(check(self.project, self.source), (self.project, self.source, command))
        for args in ((self.root / "real.uproject", self.source),
                     (self.project, self.root.parent), (self.project, self.root / "other"),
                     (self.project, self.source, self.source)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                check(*args)

    def test_import_delegates_survive_map_change_and_unregister_on_quit(self):
        class Delegate(list):
            add_callable = list.append
            remove_callable = list.remove
            contains_callable = list.__contains__

            def add_callable_unique(self, callback):
                if callback not in self:
                    self.append(callback)

        # Delegate wrappers, unlike arbitrary Python callback references, keep
        # Unreal's transient callable proxies alive through map collection.
        class Subsystem:
            delegates = weakref.WeakValueDictionary()

            def __getattr__(self, key):
                return self.delegates.setdefault(key, Delegate())

        (self.root / ".stou-observer").touch()
        log = self.root / "ue.jsonl"
        commands = self.root / "commands"
        paths = dict(ROOT=self.root, SOURCE=self.source, PROJECT=self.project, COMMANDS=commands, LOG=log)
        env = {"STOU_PROBE_" + k: str(v) for k, v in paths.items()}
        ue = Mock()
        subsystem = Subsystem()
        ue.get_editor_subsystem.return_value = subsystem
        ue.Paths.convert_relative_path_to_full.return_value = str(self.project)
        ue.EditorAssetLibrary.list_assets.return_value = ["existing"]
        ue.EditorLoadingAndSavingUtils.get_dirty_content_packages.return_value = []
        ue.load_asset.return_value = None
        ue.Texture2D = type("Texture2D", (), {})
        with (patch.dict(os.environ, env), patch.dict(sys.modules, unreal=ue),
              patch.object(observer.time, "monotonic", side_effect=range(1, 50)),
              patch.object(observer, "setup_boards") as setup):
            observer.run_editor(ue)
            tick = ue.register_slate_post_tick_callback.call_args.args[0]
            gc.collect()
            self.assertEqual(len(subsystem.delegates), 2)
            reimport, post = subsystem.on_asset_reimport, subsystem.on_asset_post_import
            setup.side_effect = lambda *_: reimport.clear()
            (commands / "boards.json").write_text('{"cmd":"boards"}')
            tick(0)
            tick(0)
            self.assertEqual((len(reimport), len(post)), (1, 1))
            self.assertFalse(any(row["kind"] == "reimport" for row in observer.records(log)))
            (commands / "quit.json").write_text('{"cmd":"quit"}')
            tick(0)
            self.assertFalse(reimport or post)
            ue.SystemLibrary.quit_editor.assert_called_once()
            hooks = [row for row in observer.records(log) if row["kind"] == "observer_hooks"]
            self.assertEqual([(row["phase"], row["bound"]) for row in hooks],
                             [("start", True), ("boards", True), ("shutdown", False)])
            self.assertEqual(hooks[1]["repaired"], ["on_reimport"])

    def test_revision_checks_imported_asset_independently_of_disk_and_cached_tag(self):
        path = self.source / "A.png"
        path.write_bytes(b"fresh")
        texture = Mock()
        texture.get_editor_property.return_value.get_first_filename.return_value = str(path)
        engine = Mock()
        tag = engine.AssetRegistryHelpers.create_asset_data.return_value.get_tag_value
        fresh = hashlib.md5(b"fresh", usedforsecurity=False).hexdigest()
        for recorded, ok in ((fresh.upper(), True), ("older", False), ("", False)):
            tag.return_value = json.dumps([{"FileMD5": recorded}])
            info = observer.add_revision(engine, texture, {"registry_md5": [fresh]}, self.source)
            self.assertEqual(info["source_match"], ok)
            self.assertEqual(info["source_md5"], fresh)
        texture.get_editor_property.return_value.get_first_filename.return_value = str(self.project)
        bad = observer.add_revision(engine, texture, {}, self.source)
        self.assertFalse(bad["source_match"])
        self.assertNotIn("source_md5", bad)

    def test_native_settings_must_read_back_and_startup_detection_requires_restart(self):
        probe = Mock()
        settings = {"AutoReimportThreshold": 1.0, "bDetectChangesOnStartup": False}
        loading = Mock()
        loading.get_editor_property.side_effect = settings.__getitem__
        probe.settings_objects.return_value = (loading, Mock())
        self.assertFalse(observer.settings(probe)["detect_changes_on_startup"])
        with self.assertRaises(RuntimeError):
            observer.settings(probe, {"auto_reimport_threshold": 0.3})
        with self.assertRaises(ValueError):
            observer.settings(probe, {"detect_changes_on_startup": True})
        loading.set_editor_property.side_effect = settings.__setitem__
        values = observer.settings(probe, {"auto_reimport_threshold": 0.3})
        self.assertEqual(values["auto_reimport_threshold"], 0.3)

    def test_multi_set_is_atomic_even_if_a_setter_raises_after_writing(self):
        values = {"AutoReimportThreshold": 1.0, "bThrottleCPUWhenNotForeground": True}
        loading, perf = Mock(), Mock()
        probe = Mock()
        probe.settings_objects.return_value = (loading, perf)
        loading.get_editor_property.side_effect = perf.get_editor_property.side_effect = values.__getitem__
        loading.set_editor_property.side_effect = values.__setitem__
        change = {"auto_reimport_threshold": 0.3, "throttle_cpu_when_not_foreground": False}
        with self.assertRaises(ValueError):
            observer.settings(probe, dict(change, throttle_cpu_when_not_foreground=1))
        self.assertEqual(values["AutoReimportThreshold"], 1.0)
        loading.set_editor_property.assert_not_called()

        def fail_second(key, value):
            values[key] = value
            if not value:
                raise RuntimeError("readback failure")

        perf.set_editor_property.side_effect = fail_second
        applied = {}
        with self.assertRaises(RuntimeError):
            observer.settings(probe, change, applied)
        self.assertEqual(values, {"AutoReimportThreshold": 1.0, "bThrottleCPUWhenNotForeground": True})
        self.assertFalse(applied)
        observer.settings(probe, {"auto_reimport_threshold": 0.6}, applied)
        with self.assertRaises(RuntimeError):
            observer.settings(probe, change, applied)
        self.assertEqual(values["AutoReimportThreshold"], 0.6)
        values["AutoReimportThreshold"] = 0.9  # Another writer owns this value now.
        observer.restore_settings(probe, applied)
        self.assertEqual(values["AutoReimportThreshold"], 0.9)

        def fail_restore(key, value):
            if value == 0.9:
                raise RuntimeError("not writable")
            values[key] = value

        loading.set_editor_property.side_effect = fail_restore
        with self.assertRaisesRegex(RuntimeError, "Unconfirmed restoration"):
            observer.settings(probe, change, applied)
        self.assertEqual(values["AutoReimportThreshold"], 0.3)
        loading.set_editor_property.side_effect = values.__setitem__
        observer.restore_settings(probe, applied)
        self.assertEqual(values["AutoReimportThreshold"], 0.9)
        self.assertFalse(applied)

    @unittest.skipUnless(Image, "Optional Pillow for local Windows captures")
    def test_unchecked_black_frames_cannot_prove_a_viewport_update(self):
        rows = [dict(rows=1, cols=1, cells=[dict(source="A.png", path="A", row=0, col=0)])]
        for i in range(6):
            name = f"{i}.png"
            Image.new("RGB", (64, 64), "red" if i < 3 else "black").save(self.root / name)
            rows.append(dict(kind="frame", started_wall=i, wall=i + 0.1, name=name))
        (self.root / "frames.jsonl").write_text("\n".join(map(json.dumps, rows)))
        result = observer.compare(self.root, ["A.png"], 2.5)
        self.assertFalse(result["verified"])
        self.assertIsNone(result["visible_wall"])
        self.assertEqual(result["settled_wall"], 3.1)

    @unittest.skipUnless(Image, "Optional Pillow for local Windows captures")
    def test_grid_requires_each_changed_board_and_rejects_flicker_or_ambiguous_frames(self):
        layout = dict(project=str(self.project), wall=-1, rows=1, cols=2, cells=[
            dict(source="A.png", path="A", row=0, col=0),
            dict(source="B.png", path="B", row=0, col=1)])
        frames = [layout]
        for i in range(10):
            image = Image.new("RGB", (360, 240), "black")
            draw = ImageDraw.Draw(image)
            draw.rectangle((50, 40, 70, 60), "magenta")
            draw.rectangle((280, 170, 300, 190), "cyan")
            draw.rectangle((80, 70, 170, 160), "red" if i < 4 else "blue")
            draw.rectangle((180, 70, 270, 160), "green" if i < 5 or i == 6 else "yellow")
            grid = observer.find_grid(image, 1, 2)
            sample = observer.sample_grid(image, grid, layout)
            sample.save(self.root / f"{i}.png")
            frames.append(dict(kind="frame", started_wall=i, wall=i + 0.1, name=f"{i}.png"))

        reference = self.root / "reference"
        reference.mkdir()
        clip = [layout.copy()]
        confirmed = []
        for cell in layout["cells"]:
            confirmed.append(dict(source=cell["source"], path=cell["path"],
                                  source_match=True, source_md5="a" * 32, registry_md5=["a" * 32],
                                  source_path=str(self.source / cell["source"])))
        report = dict(kind="report", wall=11, textures=confirmed)
        for i in range(12, 15):
            sample.save(reference / f"{i}.png")
            clip.append(dict(kind="frame", started_wall=i, wall=i + 0.1, name=f"{i}.png"))

        def compare(sources, ref=reference):
            (self.root / "frames.jsonl").write_text("\n".join(map(json.dumps, frames)))
            (reference / "frames.jsonl").write_text("\n".join(map(json.dumps, clip)))
            (reference / "report.json").write_text(json.dumps(report))
            return observer.compare(self.root, sources, 3.5, ref)

        self.assertEqual(compare(["A.png"])["visible_wall"], 4.1)
        both = compare(["A.png", "B.png"])
        self.assertEqual(both["visible_wall"], 7.1)
        self.assertEqual(both["paths"], {"A.png": "A", "B.png": "B"})
        self.assertEqual(both["reference_md5"], {"A.png": "a" * 32, "B.png": "a" * 32})
        self.assertEqual(both["source_paths"]["A.png"], str(self.source / "A.png"))
        self.assertEqual(both["baseline_wall"], 2.1)
        self.assertEqual(both["after"], 3.5)
        with self.assertRaises(ValueError):
            compare(["A.png"], self.root)
        clip[0]["cells"] = list(reversed(layout["cells"]))
        with self.assertRaises(ValueError):
            compare(["A.png", "B.png"])
        clip[0]["cells"] = layout["cells"]
        confirmed[0]["source_match"] = False
        with self.assertRaises(ValueError):
            compare(["A.png", "B.png"])
        confirmed[0]["source_match"] = True
        confirmed[1]["registry_md5"] = ["b" * 32]
        with self.assertRaises(ValueError):
            compare(["A.png", "B.png"])
        confirmed[1]["registry_md5"] = ["a" * 32]
        with self.assertRaises(ValueError):
            compare(["A.png", "missing.png"])
        frames[-1]["kind"] = "unobserved"
        with self.assertRaises(ValueError):
            compare(["A.png", "B.png"])
        frames[-1]["kind"] = "frame"
        frames[-1]["name"] = "0.png"
        with self.assertRaises(ValueError):
            compare(["A.png", "B.png"])
        with self.assertRaises(ValueError):
            observer.find_grid(Image.new("RGB", (360, 240)), 1, 2)
