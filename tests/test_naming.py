"""Preset names used for both output previews and publication."""

import unittest

from plugins.stou_texture_sync import config, naming


class OutputNameTests(unittest.TestCase):
    def test_keep_preserves_preset_text_except_an_explicit_trailing_tile(self):
        spec = naming.TextureSetNaming("Coat")
        for template, original, expected in (
            ("TX_$textureSet_Albedo", "TX_Coat_Albedo.png", "TX_Coat_Albedo.png"),
            ("TX_$textureSet_Albedo_1001", "TX_Coat_Albedo_1001.png", "TX_Coat_Albedo_1001.png"),
            ("TX_$textureSet_Albedo(_raw_$colorSpace)(_$udim)", "TX_Coat_Albedo_raw_sRGB_1001.PNG",
             "TX_Coat_Albedo_raw_sRGB.PNG"),
            ("$textureSet-ARM(.$udim)", "Coat-ARM.1001.png", "Coat-ARM.png"),
            ("$textureSet-ARM-$udim", "Coat-ARM-1001.png", "Coat-ARM.png"),
            ("X_$textureSet(_$udim)_ARM", "X_Coat_1001_ARM.png", "X_Coat_1001_ARM.png"),
            ("$textureSet", "Coat.png", "Coat.png"),
        ):
            with self.subTest(template=template):
                self.assertEqual(naming.final_name(original, [template], spec), expected)
                spec.strip_tile_suffix = False
                self.assertEqual(naming.final_name(original, [template], spec), original)
                spec.strip_tile_suffix = True

    def test_preview_retains_the_exact_binding_and_preset_output(self):
        specs = {
            "Coat": naming.TextureSetNaming("Coat"),
            "Body": naming.TextureSetNaming("Body", mode="body_part", tile_parts={1002: "Arm"}),
        }
        templates = ["TX_$textureSet_ARM(_$udim)", "TX_$textureSet_Emissive(_$colorSpace)(_$udim)"]
        files = {"Coat": ["stage/TX_Coat_Emissive.png"], "Body": ["stage/TX_Body_ARM_1002.png"]}
        outputs = naming.plan_outputs(files, templates, specs)
        self.assertEqual(outputs, {
            "stage/TX_Coat_Emissive.png": naming.NamedOutput("Coat", "TX_Coat_Emissive.png", None, 1),
            "stage/TX_Body_ARM_1002.png": naming.NamedOutput("Body", "T_Arm_ARM.png", 1002, 0),
        })
        specs["Body"].tile_parts[1002] = "Leg"
        self.assertEqual(naming.plan_outputs(files, templates, specs)["stage/TX_Body_ARM_1002.png"].final_name,
                         "T_Leg_ARM.png")

    def test_precheck_uses_preserved_prefix_and_raw_color_literals(self):
        settings = config.parse_config({
            "preset": "Demo", "target_dir": "t", "stage_dir": "s",
            "texture_sets": {"Coat": {}, "Body": {"mode": "body_part", "tile_parts": {"1001": "Coat"}}},
        })
        available = {"Coat": [], "Body": [(0, 0)]}
        templates = ["TX_$textureSet_Albedo(_raw_$colorSpace)(_$udim)"]
        naming.validate_binding_uniqueness(settings, templates, available)
        templates[0] = "T_$textureSet_Albedo(_raw_$colorSpace)(_$udim)"
        with self.assertRaisesRegex(naming.NamingError, "same final name"):
            naming.validate_binding_uniqueness(settings, templates, available)
        patterns = naming.final_name_patterns(templates[0], settings.texture_sets["Coat"].to_naming(), None)
        self.assertIn(naming.FinalNamePattern("t_coat_albedo_raw_", ""), patterns)

    def test_unsupported_or_unbalanced_templates_block_a_plan(self):
        for template in ("T_$mesh", "T_($textureSet", "T_$textureSet)", "T_$$", "$udim_$udim"):
            with self.subTest(template=template), self.assertRaises(naming.NamingError):
                naming.final_name("T_Coat.png", [template], naming.TextureSetNaming("Coat"))

    def test_invalid_tile_cannot_alias_another_part_or_leave_an_empty_name(self):
        for uv in ((10, 0), (-1, 1), (0, -1), (9, 99)):
            with self.subTest(uv=uv), self.assertRaises(naming.NamingError):
                naming.uv_to_udim(*uv)
        for udim in (1000, 2000):
            with self.subTest(udim=udim), self.assertRaises(naming.NamingError):
                naming.udim_to_uv(udim)
        self.assertEqual(naming.uv_to_udim(8, 99), 1999)
        with self.assertRaises(naming.NamingError):
            naming.final_name("1001.png", ["$udim"], naming.TextureSetNaming("Coat"))
