"""Presets, rotation and stability, without Bambu Studio."""

import json
import struct
import tempfile
import unittest
from pathlib import Path

from p1s import slicing, stability, stl


class PresetTests(unittest.TestCase):
    def test_flatten_follows_inherits_and_includes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "process").mkdir()
            presets = {
                "base": {"name": "base", "wall_loops": "2", "layer_height": "0.2"},
                "gcode": {"name": "gcode", "type": "x", "start_gcode": "G28"},
                "child": {"name": "child", "inherits": "base", "include": ["gcode"], "wall_loops": "3"},
            }
            for name, preset in presets.items():
                (root / "process" / f"{name}.json").write_text(json.dumps(preset))
            flat = slicing.flatten_preset("process", "child", root)
            self.assertEqual(flat, {
                "name": "child", "wall_loops": "3", "layer_height": "0.2", "start_gcode": "G28"})
            with self.assertRaisesRegex(ValueError, "close"):
                slicing.flatten_preset("process", "chlid", root)

    def test_overrides_use_bambu_encoding(self) -> None:
        result = slicing.apply_overrides(
            {"wall_loops": "2", "fan": ["40", "40"]},
            {"wall_loops": 4, "fan": 20, "enable_support": True},
        )
        self.assertEqual(result, {"wall_loops": "4", "fan": ["20", "20"], "enable_support": "1"})

    def test_overrides_that_did_not_apply_fail(self) -> None:
        slicing.check_applied({"wall_loops": "4"}, {"process": {"wall_loops": 4}})
        with self.assertRaisesRegex(RuntimeError, "not a Bambu Studio setting"):
            slicing.check_applied({"wall_loops": "4"}, {"process": {"wall_loop": 4}})
        with self.assertRaisesRegex(RuntimeError, "instead of"):
            slicing.check_applied({"wall_loops": "2"}, {"process": {"wall_loops": 4}})

    def test_failure_names_the_cause(self) -> None:
        self.assertIn("home folder", slicing.failure("No such file: /tmp/a.stl\nrun found error\n"))
        self.assertEqual(slicing.failure("one\ntwo\n\n"), "two")

    def test_profile_rejects_unknown_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pla.toml"
            text = 'printer = "P"\nprocess = "Q"\nfilament = "F"\n'
            path.write_text(text + "[process_overrides]\nwall_loops = 4\n")
            profile = slicing.SlicerProfile.load(path).with_process({"brim_width": "5"})
            self.assertEqual(profile.overrides["process"], {"wall_loops": 4, "brim_width": "5"})
            path.write_text(text + "[proces_overrides]\nwall_loops = 4\n")
            with self.assertRaisesRegex(ValueError, "unknown keys"):
                slicing.SlicerProfile.load(path)


class RotateTests(unittest.TestCase):
    def test_rotates_in_x_y_z_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "a.stl", Path(tmp) / "b.stl"
            facet = struct.pack("<12fH", 0, 0, 1, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0)
            source.write_bytes(bytes(80) + struct.pack("<I", 1) + facet)
            stl.rotate(source, target, (90, 0, 90))
            values = struct.unpack_from("<12f", target.read_bytes(), 84)
        # About X: y -> z, z -> -y. Then about Z: x -> y, y -> -x.
        expected = [1, 0, 0, 0, 1, 0, 0, 0, 1, 1, 0, 0]
        for value, want in zip(values, expected, strict=True):
            self.assertAlmostEqual(value, want, places=6)

    def test_rejects_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "a.stl"
            source.write_text("solid a\nendsolid a\n")
            with self.assertRaisesRegex(ValueError, "binary STL"):
                stl.rotate(source, Path(tmp) / "b.stl", (90, 0, 0))


def tower(width: float, height: float) -> list[str]:
    """A square tube, one loop per millimetre."""
    lines = ["; FEATURE: Outer wall", "G1 X0 Y0"]
    for z in range(1, int(height) + 1):
        lines.append(f"; Z_HEIGHT: {z}")
        lines += [f"G1 X{x} Y{y} E1" for x, y in ((width, 0), (width, width), (0, width), (0, 0))]
    return lines


class StabilityTests(unittest.TestCase):
    def test_tip_angle(self) -> None:
        wide = stability.measure(tower(40, 39))
        assert wide is not None
        self.assertEqual((wide.height_mm, wide.base_mm), (39, (40, 40)))
        self.assertAlmostEqual(wide.tip_angle, 45, places=1)  # half width 20, centre of mass at 20
        self.assertTrue(wide.steady)
        tall = stability.measure(tower(10, 99))
        assert tall is not None
        self.assertFalse(tall.steady)

    def test_supports_widen_the_base_but_weigh_nothing(self) -> None:
        support = ["; FEATURE: Support", "; Z_HEIGHT: 1", "G1 X-20 Y-20", "G1 X30 Y-20 E9",
                   "G1 X30 Y30 E9", "G1 X-20 Y30 E9"]
        plain, braced = stability.measure(tower(10, 99)), stability.measure(support + tower(10, 99))
        assert plain is not None and braced is not None
        self.assertEqual(braced.base_mm, (50, 50))
        self.assertGreater(braced.tip_angle, plain.tip_angle)

    def test_leaning_outside_the_base_is_negative(self) -> None:
        leaning = ["; FEATURE: Outer wall", "; Z_HEIGHT: 1", "G1 X0 Y0", "G1 X5 Y0 E1", "G1 X5 Y5 E1",
                   "; Z_HEIGHT: 9", "G1 X50 Y0", "G1 X60 Y0 E50"]
        found = stability.measure(leaning)
        assert found is not None
        self.assertLess(found.tip_angle, 0)

    def test_nothing_printed(self) -> None:
        self.assertIsNone(stability.measure(["G1 X0 Y0"]))


if __name__ == "__main__":
    unittest.main()
