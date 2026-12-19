"""Check the full Painter listing, the selected batch and the actual exports."""

import tempfile
import unittest
from pathlib import Path

from png_fixture import png_bytes
from plugins.stou_texture_sync.config import parse_config
from plugins.stou_texture_sync.export_plan import build_plan, check_listing, select_batch, validate_export
from plugins.stou_texture_sync.scheduler import Batch


BODY = ("Body", "Base")
COAT = ("Coat", "")


class ExportPlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name).resolve()
        self.config = parse_config({
            "preset": "Demo", "target_dir": str(self.stage / "target"),
            "texture_sets": {
                "Body": {"mode": "body_part", "tile_parts": {"1001": "Face", "1002": "Arm"},
                         "tile_size_log2": {"1002": 11}},
                "Coat": {"size_log2": 11}, "Disabled": {"enabled": False},
            },
        })
        self.tiles = {"Body": [(0, 0), (1, 0)], "Coat": []}
        self.sizes = {("Body", 1001): (4096, 2048), ("Body", 1002): (1024, 2048),
                      ("Coat", None): (4096, 4096)}
        kinds = ("Albedo", "Normal", "Emissive")
        self.templates = [f"TX_$textureSet_{kind}(_$colorSpace)(_$udim)" for kind in kinds]
        self.face = [f"TX_Body_{kind}_1001.png" for kind in kinds]
        self.arm = [f"TX_Body_{kind}_1002.png" for kind in kinds]
        self.coat = [f"TX_Coat_{kind}.png" for kind in kinds]
        self.listing = {BODY: self.face + self.arm, COAT: self.coat}

    def plan(self, listing=None):
        return build_plan(self.config, self.templates, self.stage,
                          self.listing if listing is None else listing, self.tiles,
                          resolutions=self.sizes, optional_outputs={"Body": {2}})

    def test_mixed_sizes_and_names_from_preview_used_by_one_tile_only(self):
        complete = self.plan()
        self.assertEqual(len(complete), 9)
        self.assertEqual(complete[self.stage / self.coat[0], COAT].final_name, self.coat[0])
        self.assertEqual(complete[self.stage / self.coat[0], COAT].size, (2048, 2048))
        self.assertEqual(complete[self.stage / self.arm[1], BODY].size, (1024, 2048))
        selected = select_batch(complete, Batch(1, 1, "demo", {"Body": {(0, 0)}}))
        self.assertEqual(len(selected), 3)
        for key, output in selected.items():
            self.assertIs(output, complete[key])
            self.assertEqual(output.size, (1024, 512))
        check_listing(self.stage, {BODY: self.face}, selected)
        for name in self.face[:2]:
            (self.stage / name).write_bytes(png_bytes(1024, 512))
        result = validate_export(selected, self.stage, "Success", "", {BODY: self.face[:2]})
        self.assertEqual(result.outcome, "ready")
        self.assertEqual(result.not_written, ["T_Face_Emissive.png"])
        self.assertEqual(result.staged, {"T_Face_Albedo.png": str(self.stage / self.face[0]),
                                         "T_Face_Normal.png": str(self.stage / self.face[1])})
        (self.stage / self.face[2]).write_bytes(png_bytes(1024, 512))
        emitted = validate_export(selected, self.stage, "Success", "", {BODY: self.face})
        self.assertEqual(len(emitted.staged), 3)
        self.assertEqual(emitted.not_written, [])

    def test_preflight_rejects_missing_set_tile_or_map_even_outside_batch(self):
        for listing in ({}, {BODY: self.face + self.arm}, {COAT: self.coat, BODY: self.face},
                        {COAT: self.coat, BODY: self.face + self.arm[::2]}):
            with self.subTest(listing=listing), self.assertRaises(ValueError):
                self.plan(listing)

    def test_preflight_requires_project_membership_resolution_and_up_to_date_mapping(self):
        del self.sizes["Body", 1002]
        with self.assertRaisesRegex(ValueError, "1002"):
            self.plan()
        self.sizes["Body", 1002] = (1024, 0)
        with self.assertRaises(ValueError):
            self.plan()
        self.sizes["Body", 1002] = (1024, 2048)
        self.tiles["Body"] = [(0, 0)]
        with self.assertRaises(ValueError):
            self.plan()
        del self.tiles["Body"]
        with self.assertRaisesRegex(ValueError, "Body"):
            self.plan()

    def test_rejects_unsafe_duplicate_and_unlisted_outputs(self):
        for extra in ("../outside.png", "nested/a.png", "a.tga", self.face[0],
                      self.face[0].lower(), "TX_Body_Albedo_sRGB_1001.png", "TX_Body_Albedo_1003.png"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.plan({COAT: self.coat, BODY: self.face + self.arm + [extra]})

    def test_partial_listing_and_actual_outputs_must_have_exact_stack_and_tile(self):
        complete = self.plan()
        chosen = select_batch(complete, Batch(1, 0, "demo", {"Body": {(1, 0)}}))
        for path in self.face + self.arm:
            (self.stage / path).write_bytes(png_bytes())
        for outputs in ({BODY: self.face}, {COAT: self.arm}, {("Body", "Other"): self.arm},
                        {BODY: self.arm + self.arm}, {BODY: self.face + self.arm}):
            with self.subTest(outputs=outputs):
                with self.assertRaises(ValueError):
                    check_listing(self.stage, outputs, chosen)
                result = validate_export(chosen, self.stage, "Success", "", outputs)
                self.assertEqual(result.outcome, "unexpected_outputs")
        for scope in ({"Body": {(0, 0), (2, 0)}}, {"Body": None, "Removed": None}, {}):
            with self.assertRaises(ValueError):
                select_batch(complete, Batch(1, 0, "demo", scope))

    def test_emissive_is_required_where_channel_exists(self):
        selected = select_batch(self.plan(), Batch(1, 0, "demo", {"Coat": None}))
        for path in self.coat[:2]:
            (self.stage / path).write_bytes(png_bytes(2048, 2048))
        result = validate_export(selected, self.stage, "Success", "", {COAT: self.coat[:2]})
        self.assertEqual(result.outcome, "missing_outputs")
        self.assertIn(self.coat[2], result.error)
        self.assertFalse(result.staged)
        self.assertEqual(validate_export(selected, self.stage, "Success", "", {COAT: self.coat}).outcome,
                         "unexpected_outputs")

    def test_malformed_success_cannot_leave_a_batch_running(self):
        plan = self.plan()
        for outputs in (None, {BODY: None}, {BODY: [None]}):
            with self.subTest(outputs=outputs):
                result = validate_export(plan, self.stage, "Success", "", outputs)
                self.assertEqual(result.outcome, "unexpected_outputs")
                self.assertFalse(result.staged)
