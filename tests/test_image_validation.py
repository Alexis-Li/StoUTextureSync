"""Use real PNG bytes and target files at the validation/publication boundary."""

import hashlib
import os
import tempfile
import unittest
import zlib
from pathlib import Path

from plugins.stou_texture_sync.image_validation import validate_images
from plugins.stou_texture_sync.publish import publish_batch
from png_fixture import chunk, png_bytes


class ImageValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name)
        self.target = self.stage / "target"
        self.target.mkdir()

    def stage_file(self, name, data):
        path = self.stage / name
        path.write_bytes(data)
        return str(path)

    def test_mixed_resolutions_depths_channels_and_dedup(self):
        sizes = {"a.png": (1024, 512), "b.PNG": (1024, 2048),
                 "c.png": (2048, 2048), "d.png": (1024, 1024)}
        exports = {}
        for name, color, depth in zip(sizes, (0, 2, 4, 6), (8, 16, 16, 8)):
            image = png_bytes(*sizes[name], color=color, depth=depth, value=127)
            exports[name] = self.stage_file(name, image)
        checked = validate_images(exports, sizes)
        for name, source in exports.items():
            self.assertEqual(checked[name], hashlib.sha256(Path(source).read_bytes()).hexdigest())
        first = publish_batch(1, exports, self.target, validated_shas=checked)
        second = publish_batch(2, exports, self.target, validated_shas=checked)
        self.assertEqual([f.status for f in first.files], ["published"] * 4)
        self.assertEqual([f.status for f in second.files], ["skipped_same"] * 4)
        self.assertEqual(second.state, "file_published")

    def test_bad_second_output_keeps_both_originals(self):
        sizes = {"a.png": (1024, 1024), "b.png": (1024, 1024)}
        for name in sizes:
            (self.target / name).write_bytes(b"original")
        source = self.stage_file("first.png", png_bytes())
        image = png_bytes()
        for damaged in (b"", image[:50], image[:-5], image + b"junk",
                        png_bytes(1024, 512), png_bytes(2049, 1024)):
            with self.subTest(length=len(damaged)):
                outputs = {"a.png": source, "b.png": self.stage_file("second.png", damaged)}
                with self.assertRaisesRegex(ValueError, "b.png"):
                    checked = validate_images(outputs, sizes)
                    publish_batch(1, outputs, self.target, validated_shas=checked)
                for name in sizes:
                    self.assertEqual((self.target / name).read_bytes(), b"original")

    def test_over_limit_even_if_expected_and_missing_or_wrong_format(self):
        for name, size in (("a.png", (2049, 10)), ("b.png", (10, 2049)), ("c.jpg", (8, 8))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_images({name: self.stage_file(name, png_bytes(*size))}, {name: size})
        with self.assertRaises(ValueError):
            validate_images({"a.png": str(self.stage / "missing.png")}, {"a.png": (8, 8)})

    def test_corrupt_payload_and_crc_in_otherwise_valid_chunks(self):
        png = png_bytes(2, 2)
        header, end = png[:33], png[-12:]
        rows = b"\0ab\4cd"
        stream = zlib.compress(rows)
        bad_crc = bytearray(png)
        bad_crc[-13] ^= 1
        damaged = [
            bad_crc, header + end, header + header[8:] + png[33:],
            *(header + chunk(b"IDAT", data) + end for data in (
                b"garbage", stream[:-1], stream + b"junk", zlib.compress(rows[:-1]),
                zlib.compress(rows + b"\0"), zlib.compress(rows[:3] + b"\5cd"),
            )),
        ]
        for index, data in enumerate(damaged):
            with self.subTest(index=index), self.assertRaises(ValueError):
                validate_images({"a.png": self.stage_file("a.png", data)}, {"a.png": (2, 2)})
        split = (header + chunk(b"sRGB", b"\0") + chunk(b"IDAT", stream[:3])
                 + chunk(b"IDAT", stream[3:]) + end)
        validate_images({"a.png": self.stage_file("a.png", split)}, {"a.png": (2, 2)})

    def test_empty_incomplete_and_cancelled_batches(self):
        with self.assertRaises(ValueError):
            validate_images({}, {})
        self.assertEqual(publish_batch(1, {}, self.target).state, "failed")
        staged = {"a.png": self.stage_file("a.png", png_bytes())}
        with self.assertRaises(ValueError):
            validate_images(staged, {"a.png": (1024, 1024), "b.png": (1024, 1024)})
        with self.assertRaises(ValueError):
            validate_images(staged, {"a.png": (1024, 1024)}, is_current=lambda: False)
        self.assertEqual(publish_batch(1, staged, self.target, validated_shas={}).state, "failed")
        self.assertFalse(list(self.target.iterdir()))

    def test_staged_file_changed_after_validation(self):
        staged = {"a.png": self.stage_file("a.png", png_bytes())}
        checked = validate_images(staged, {"a.png": (1024, 1024)})
        original = self.target / "a.png"
        original.write_bytes(b"original")
        Path(staged["a.png"]).write_bytes(b"bad")
        result = publish_batch(1, staged, self.target, validated_shas=checked)
        self.assertEqual(result.state, "failed")
        self.assertEqual(original.read_bytes(), b"original")
        self.assertEqual(list(self.target.iterdir()), [original])

    def test_unsafe_second_target_cannot_cause_partial_publication(self):
        path = self.stage_file("source.png", png_bytes())
        for name in ("subdir/b.png", "A.png", "z/../b.png"):
            result = publish_batch(1, {"a.png": path, name: path}, self.target)
            self.assertEqual(result.state, "failed")
            self.assertFalse(list(self.target.iterdir()))

    def test_directory_swapped_during_retry_keeps_unrelated_files(self):
        source = self.stage_file("source.png", png_bytes())
        previous = self.stage / "previous"

        def swapped(temp, target):
            if not previous.exists():
                self.target.rename(previous)
                self.target.mkdir()
                Path(temp).write_bytes(b"other temp")
                Path(target).write_bytes(b"other project")
                raise PermissionError("busy")
            os.replace(temp, target)

        result = publish_batch(1, {"a.png": source}, self.target, replace=swapped, retries=2, delay=0)
        self.assertEqual(result.state, "failed")
        self.assertEqual((self.target / "a.png").read_bytes(), b"other project")
        self.assertEqual([p.read_bytes() for p in self.target.glob("*.stou-tmp")], [b"other temp"])
