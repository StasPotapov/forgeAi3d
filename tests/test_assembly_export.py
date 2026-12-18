"""Round-trip selected assembly nodes and nested placements."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from build123d import Axis, Box, Color, Compound, Mesher, Part, Plane, import_step

from forge import export_all


class AssemblyExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_reexport_translated_import_without_detaching_it(self):
        source = export_all(Box(2, 3, 4), "source", out=self.folder)
        leaf = import_step(source["step"]).translate((20, 30, 0))
        parent = leaf.parent
        self.assertIsNotNone(parent)

        paths = export_all(leaf, "translated", out=self.folder)
        result = import_step(paths["step"])
        self.assertIs(leaf.parent, parent)
        self.assertIn(leaf, parent.children)
        self.assertEqual(result.label, leaf.label)
        self.assertAlmostEqual(result.volume, 24)
        np.testing.assert_allclose(tuple(result.bounding_box().center()), (20, 30, 0))

    def test_step_contains_just_the_selected_subassembly(self):
        left = Box(2, 3, 4)
        left.label, left.color = "left", Color("red")
        right = Box(5, 6, 7).translate((10, 0, 0))
        right.label, right.color = "right", Color("blue")
        selected = Compound(label="pair", children=[left, right])
        parent = Compound(children=[selected, Box(2, 2, 2).translate((30, 0, 0))])

        paths = export_all(selected, "pair", out=self.folder)
        result = import_step(paths["step"])
        self.assertIs(selected.parent, parent)
        self.assertEqual(selected.children, (left, right))
        self.assertEqual(result.label, "pair")
        self.assertEqual(len(result.solids()), 2)
        self.assertEqual([c.label for c in result.children], ["left", "right"])
        self.assertEqual([tuple(c.color) for c in result.children],
                         [tuple(left.color), tuple(right.color)])
        self.assertAlmostEqual(result.volume, left.volume + right.volume)

    def test_3mf_labels_each_solid_in_a_multi_body_leaf(self):
        pair = Part([Box(2, 3, 4), Box(1, 2, 3).translate((8, 0, 0))])
        pair.label = "pair"
        root = Compound(children=[pair]).translate((3, 4, 0))
        paths = export_all(root, "group", out=self.folder)
        objects = Mesher().read(paths["3mf"])
        self.assertEqual([obj.label for obj in objects], ["pair", "pair"])
        np.testing.assert_allclose([tuple(obj.bounding_box().center()) for obj in objects],
                                   [(3, 4, 0), (11, 4, 0)])

    def test_3mf_keeps_name_and_colour_when_exporting_a_leaf_directly(self):
        pair = Part([Box(2, 3, 4), Box(1, 2, 3).translate((8, 0, 0))])
        for leaf, count in [(Box(2, 3, 4), 1), (pair, 2)]:
            with self.subTest(bodies=count):
                leaf.label, leaf.color = "left", Color("red")
                parent = Compound(children=[leaf])
                paths = export_all(leaf, "selected", out=self.folder)
                objects = Mesher().read(paths["3mf"])
                self.assertEqual(len(objects), count)
                for obj in objects:
                    self.assertEqual(obj.label, "left")
                    self.assertEqual(tuple(obj.color), tuple(Color("red")))
                self.assertIs(leaf.parent, parent)

    def test_scale_and_mirror_match_stl_in_both_exports(self):
        # These transforms modify the compound geometry but leave child shapes unchanged.
        block = Box(2, 3, 4).translate((5, 1, 0))
        block.label, block.color = "offset", Color("blue")
        root = Compound(children=[block])
        for name, shape, centre, size in [
            ("scaled", root.scale(2), (10, 2, 0), (4, 6, 8)),
            ("mirrored", root.mirror(Plane.YZ), (-5, 1, 0), (2, 3, 4)),
        ]:
            paths = export_all(shape, name, out=self.folder)
            stl = trimesh.load_mesh(paths["stl"])
            np.testing.assert_allclose(stl.bounding_box.centroid, centre, atol=1e-6)
            np.testing.assert_allclose(stl.extents, size)
            mesh, = Mesher().read(paths["3mf"])
            self.assertEqual(mesh.label, "offset")
            self.assertEqual(tuple(mesh.color), tuple(block.color))
            for fmt, obj in [("3mf", mesh), ("step", import_step(paths["step"]))]:
                with self.subTest(transform=name, fmt=fmt):
                    bounds = obj.bounding_box()
                    np.testing.assert_allclose([tuple(bounds.min), tuple(bounds.max)],
                                               stl.bounds, atol=1e-6)
                    self.assertAlmostEqual(obj.volume, stl.volume)

    def test_3mf_keeps_names_and_composes_nested_locations_once(self):
        left = Box(2, 3, 4)
        left.label, left.color = "left", Color("red")
        right = Box(5, 6, 7).solid().translate((10, 0, 0))
        right.label = "right"
        pair = Compound(children=[left, right]).translate((7, 11, 0))
        base = Box(3, 4, 5).solid().translate((30, 0, 0))
        base.label = "base"
        root = Compound(children=[pair, base]).rotate(Axis.Z, 90).translate((50, 60, 0))
        before = [(node.label, node.location) for node in root.descendants]

        paths = export_all(root, "nested", out=self.folder)
        objects = Mesher().read(paths["3mf"])
        self.assertEqual([obj.label for obj in objects], ["left", "right", "base"])
        self.assertEqual(tuple(objects[0].color), tuple(left.color))
        for obj, centre in zip(objects, [(39, 67, 0), (39, 77, 0), (50, 90, 0)]):
            np.testing.assert_allclose(tuple(obj.bounding_box().center()), centre, atol=1e-5)
        self.assertAlmostEqual(sum(obj.volume for obj in objects),
                               trimesh.load_mesh(paths["stl"]).volume)
        self.assertEqual([(node.label, node.location) for node in root.descendants], before)
