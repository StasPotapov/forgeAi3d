"""Cylindrical measurements must survive rigid transforms and STEP exchange."""
import contextlib
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build123d import Axis, Box, BuildPart, BuildSketch, Compound, Cone, Cylinder, GeomType
from build123d import Hole, Locations, Rectangle, chamfer, export_step, extrude, import_step

from tools import measure


def moved(shape):
    return shape.rotate(Axis.X, 45).rotate(Axis.Y, 30).translate((17, -23, 41))


class CylinderMeasurementTests(unittest.TestCase):
    def round_trip(self, shape):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "part.step"
            self.assertTrue(export_step(shape, str(path)))
            return import_step(str(path))

    def feature(self, shape, diameter):
        items = [item for item in measure.cylinders(shape, shape.solids())
                 if item["diameter"] == diameter]
        self.assertEqual(len(items), 1, items)
        return items[0]

    def test_through_hole_and_boss_survive_oblique_rotation(self):
        for shape, kind in [(Box(12, 12, 8) - Cylinder(2, 20), "hole"),
                            (Cylinder(2, 8), "boss")]:
            with self.subTest(kind=kind):
                aligned = self.feature(shape, 4)
                rotated = self.feature(moved(shape), 4)
                for item in (aligned, rotated):
                    self.assertEqual(item["kind"], kind)
                    self.assertEqual(item["length"], 8)
                    self.assertEqual(item["through"], kind == "hole")
                self.assertEqual(aligned["axis"], "Z")
                self.assertEqual(rotated["centre"], [17, -23, 41])
                direction = rotated["axis_direction"]
                expected = (math.sin(math.pi / 6) / math.sqrt(2),
                            -1 / math.sqrt(2), math.cos(math.pi / 6) / math.sqrt(2))
                self.assertAlmostEqual(abs(sum(a * b for a, b in zip(direction, expected))),
                                       1, places=5)

    def test_blind_hole_and_counterbore_ends(self):
        blind = Box(16, 16, 10) - Cylinder(2, 4).translate((0, 0, 3))
        counterbore = (Box(16, 16, 10) - Cylinder(1, 20)
                       - Cylinder(3, 3).translate((0, 0, 3.5)))
        for transform in (lambda shape: shape, moved):
            with self.subTest(transform=transform.__name__):
                item = self.feature(transform(blind), 4)
                self.assertEqual((item["kind"], item["length"], item["through"]),
                                 ("hole", 4, False))
                item = self.feature(transform(counterbore), 6)
                self.assertEqual((item["kind"], item["length"], item["through"]),
                                 ("hole", 3, False))
                self.assertTrue(self.feature(transform(counterbore), 2)["through"])

    def test_partial_cylinders_remain_rounds_and_fillets(self):
        convex = Cylinder(3, 6, arc_size=90)
        almost_full = Cylinder(3, 6, arc_size=340)
        concave = Box(10, 10, 6) - Cylinder(3, 20).translate((5, 5, 0))
        for shape, kind in ((convex, "round"), (almost_full, "round"), (concave, "fillet")):
            for transform in (lambda shape: shape, moved):
                with self.subTest(kind=kind, transform=transform.__name__):
                    item = self.feature(transform(shape), 6)
                    self.assertEqual((item["kind"], item["length"]), (kind, 6))

    def test_small_blind_floor_and_narrow_counterbore_shoulder(self):
        thin_floor = Box(16, 16, 10) - Cylinder(2, 9.98).translate((0, 0, 0.01))
        narrow_shoulder = (Box(16, 16, 10) - Cylinder(2.9, 20)
                           - Cylinder(3, 3).translate((0, 0, 3.5)))
        for shape, diameter in ((thin_floor, 4), (narrow_shoulder, 6)):
            for transform in (lambda part: part, moved):
                with self.subTest(diameter=diameter, transform=transform.__name__):
                    item = self.feature(transform(shape), diameter)
                    self.assertEqual(item["kind"], "hole")
                    self.assertFalse(item["through"])

    def test_drilled_hole_with_conical_tip_is_blind_after_step_import(self):
        radius = 0.25
        tip = radius / math.tan(math.radians(118 / 2))
        # The cylindrical section runs from the top of the plate to Z=0.
        shank = Cylinder(radius, 3).translate((0, 0, 1.5))
        point = Cone(0, radius, tip).translate((0, 0, -tip / 2))
        plate = Box(10, 10, 4) - (shank + point)
        for shape in (plate, moved(plate)):
            with self.subTest(location=shape.location):
                item = self.feature(self.round_trip(shape), 0.5)
                self.assertEqual((item["kind"], item["length"]), ("hole", 2))
                self.assertFalse(item["through"])

    def test_standalone_cylindrical_face_is_not_a_boss(self):
        side = Cylinder(2, 4).faces().filter_by(GeomType.CYLINDER)[0]
        shape = self.round_trip(Compound([Box(5, 5, 4), side.translate((12, 0, 0))]))
        self.assertEqual(len(shape.faces().filter_by(GeomType.CYLINDER)), 1)
        self.assertEqual(len(shape.solids()), 1)
        self.assertEqual(measure.cylinders(shape, shape.solids()), [])

    def test_step_hole_uses_trimmed_axis_midpoint(self):
        # Same through-Hole construction and bottom chamfer as examples/fit_test.py.
        # build123d's cutter origin is far beyond this three-mm plate.
        with BuildPart() as part:
            with BuildSketch():
                Rectangle(124, 26.58)
            extrude(amount=3)
            with Locations((54, 8.34)):
                Hole(radius=1.95)
            chamfer(part.faces().sort_by(Axis.Z)[0].edges(), length=0.5)
        shape = self.round_trip(part.part)
        item = self.feature(shape, 3.9)
        self.assertEqual(item["centre"], [54, 8.34, 1.75])
        self.assertEqual((item["length"], item["kind"], item["through"]),
                         (2.5, "hole", True))
        rotated = self.feature(shape.rotate(Axis.X, 45), 3.9)
        self.assertEqual((rotated["length"], rotated["kind"], rotated["through"]),
                         (2.5, "hole", True))

    def test_group_keeps_different_oblique_directions_separate(self):
        shape = Cylinder(2, 8)
        items = [self.feature(shape.rotate(axis, 30), 4) for axis in (Axis.X, Axis.Y)]
        self.assertEqual(len(measure.group(items)), 2)

    def test_group_combines_opposite_axis_directions(self):
        shape = Cylinder(2, 8)
        items = [self.feature(shape.rotate(Axis.X, angle), 4) for angle in (45, 225)]
        group, = measure.group(items)
        self.assertEqual(group["count"], 2)

    def test_oblique_text_and_json_reports(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "oblique.step"
            self.assertTrue(export_step(moved(Cylinder(2, 8)), str(path)))
            output = io.StringIO()
            with patch("sys.argv", ["measure.py", str(path)]), contextlib.redirect_stdout(output):
                measure.main()
            self.assertIn("axis oblique", output.getvalue())
            self.assertIn("centres (XYZ): (17, -23, 41)", output.getvalue())
            output = io.StringIO()
            with patch("sys.argv", ["measure.py", str(path), "--json"]), contextlib.redirect_stdout(output):
                measure.main()
            feature, = json.loads(output.getvalue())["features"]
            self.assertEqual(feature["axis"], "Y")  # Keep the dominant axis for existing consumers.
            self.assertEqual(feature["centres"], [[17, -23, 41]])
            self.assertEqual(len(feature["axis_direction"]), 3)

    def test_thin_tube_has_both_a_bore_and_an_outer_wall(self):
        tube = Cylinder(2, 8) - Cylinder(1.98, 10)
        self.assertEqual(self.feature(tube, 4)["kind"], "boss")
        self.assertEqual(self.feature(tube, 3.96)["kind"], "hole")
