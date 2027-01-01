import random
import tempfile
import unittest
import zlib
from pathlib import Path

import numpy as np
from osgeo import ogr, osr

from src.campaign import Campaign
from src.grid import BrushStroke, Grid, unpack
from src.jobs import create_campaign
from src.output import export_campaign
from src.providers import default_config
from src.spatial import _rectangle, tile_layers


def input_tiles(path, size=40):
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(31982)
    ds.CreateLayer("pontos", ref, ogr.wkbPoint)
    ds.CreateLayer("limites", ref, ogr.wkbPolygon)
    layer = ds.CreateLayer("tiles", ref, ogr.wkbPolygon)
    for index, fid in enumerate((13, 364)):
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetFID(fid)
        x = 420000 + index * size
        feature.SetGeometry(_rectangle(x, 8200000, x + size, 8200000 - size))
        if layer.CreateFeature(feature):
            raise RuntimeError("Falha ao criar o GeoPackage de teste.")
    feature = layer = ds = None


class TileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = str(self.folder / "tiles.fgi")
        self.gpkg = str(self.folder / "tiles.gpkg")
        self.config = dict(
            default_config(),
            interpreter="Maria",
            input=self.gpkg,
            input_layer="tiles",
            cell_size=10,
            sources=[dict(id=k, name=k, kind="project", uri="", required=True) for k in ("a", "b")],
        )

    def open(self):
        c = Campaign.open(self.path)
        self.addCleanup(c.close)
        return c

    def create(self, size=40):
        input_tiles(self.gpkg, size)
        create_campaign(self.path, self.config, lambda: False)
        return self.open()

    def test_multiple_layers_and_tile_navigation(self):
        c = self.create()
        self.assertEqual(tile_layers(self.gpkg), ["limites", "tiles"])
        self.assertTrue(c.tiled)
        self.assertEqual(c.tile_progress(), (1, 2, 0, 16))
        self.assertEqual(c.progress(), (0, 64))
        self.assertEqual(c.current["id"], "13")
        self.assertTrue(c.move(1))
        self.assertEqual(c.current["id"], "364")
        self.assertTrue(c.find_block("13"))
        self.assertTrue(c.return_from_search())
        self.assertEqual(c.current["id"], "364")
        self.assertFalse(c.move(1))

    def test_gestures_overwrite_erase_and_restore_on_reopen(self):
        c = self.create()
        area = [(420000, 8200000), (420020, 8199980)]
        self.assertEqual(c.paint("1", {"comment": "A"}, area, "rectangle", True), 4)
        self.assertEqual(c.current["id"], "13")
        self.assertEqual(c.paint("2", {"review": True}, [(420001, 8199999)], "freehand"), 1)
        self.assertEqual(c.progress(), (4, 64))
        self.assertEqual(c.review("flagged")[0]["id"], "13:1")
        self.assertEqual(c.observation("13:1", "a")["code"], "2")
        self.assertEqual(c.observation("13:2", "a")["metadata"]["comment"], "A")
        self.assertEqual(c.paint(None, {}, [0, 1, 4, 5, 15], "ids"), 4)
        self.assertEqual(c.progress(), (0, 64))
        c.close()
        c = self.open()
        self.assertTrue(c.undo())
        self.assertEqual(c.observation("13:1", "a")["code"], "2")
        self.assertTrue(c.undo())
        self.assertEqual(c.observation("13:1", "a")["code"], "1")
        self.assertTrue(c.undo())
        self.assertFalse(c.undo())

    def test_complete_tile_advances_and_source_change_pauses(self):
        c = self.create()
        c.paint("1", {}, [0], "ids", True)
        self.assertEqual(c.tile_progress(), (1, 2, 1, 16))
        c.paint("1", {}, [], "tile", True)
        self.assertEqual(c.tile_progress(), (2, 2, 0, 16))
        c.paint("2", {}, [], "tile", True)
        self.assertTrue(c.paused)
        self.assertEqual(c.source_id, "b")
        self.assertEqual(c.tile_progress(), (1, 2, 0, 16))
        self.assertEqual(c.progress(), (32, 64))
        self.assertIsNone(c.observation("13:1", "b"))
        c.undo()
        self.assertEqual(c.current["id"], "364")
        self.assertEqual(c.source_id, "a")
        self.assertEqual(c.progress(), (16, 64))

    def test_export_one_geometry_per_cell_and_source(self):
        c = self.create()
        c.paint("1", {"comment": "A"}, [0, 5], "ids")
        c.select_source("b")
        c.paint("2", {"comment": "B"}, [0], "ids")
        files = export_campaign(c, str(self.folder), per_source=True)
        self.assertEqual(len(files), 2)
        for index, path in enumerate(files):
            ds = ogr.Open(path)
            layer = ds.GetLayer(0)
            self.assertEqual(layer.GetFeatureCount(), 32)
            first = layer.GetNextFeature()
            self.assertEqual(first["block_id"], "13")
            self.assertEqual(first["sample_id"], "13:1")
            self.assertEqual(first["class_code"], str(index + 1))
            self.assertEqual(first["comment"], "AB"[index])
            self.assertEqual(first.geometry().GetArea(), 100)
            self.assertEqual(len({first["sample_id"], *(f["sample_id"] for f in layer)}), 32)
            first = layer = ds = None

    def test_transaction_cancellation_and_competing_sessions(self):
        c = self.create()
        other = self.open()
        calls = iter([False, True])
        with self.assertRaises(InterruptedError):
            c.paint("1", {}, [], "tile", cancel=lambda: next(calls))
        self.assertFalse(c.undo())
        self.assertEqual(c.progress(), (0, 64))
        c.paint("1", {}, [], "tile")
        with self.assertRaises(RuntimeError):
            other.paint("2", {}, [], "tile")
        self.assertEqual(c.observation("13:1", "a")["code"], "1")

    def test_mixed_paints_erasures_and_undo_across_sources_match_each_cell(self):
        self.config["sources"].append(
            {"id": "extra", "name": "Extra", "kind": "project", "uri": "", "required": False}
        )
        campaign = self.create()
        rng = random.Random(9602)
        expected = {}
        history = []

        def verify():
            actual = {
                (row["id"], row["source"]): (row["code"], row["metadata"]["comment"])
                for row in campaign.rows()
                if row["code"] is not None
            }
            self.assertEqual(actual, expected)
            required = sum(source != "extra" for _, source in expected)
            self.assertEqual(campaign.progress(), (required, 64))
            self.assertEqual(len(campaign.review("pending")), 96 - len(expected))

        for step in range(60):
            with self.subTest(step=step):
                if step in (15, 40):
                    campaign.close()
                    campaign = self.open()
                    verify()
                if history and step % 5 == 0:
                    self.assertTrue(campaign.undo())
                    expected = history.pop()
                else:
                    tile = rng.choice(("13", "364"))
                    source = rng.choice(("a", "b", "extra"))
                    self.assertTrue(campaign.select_sample(tile))
                    self.assertTrue(campaign.select_source(source))
                    code = rng.choice(("1", "2", "3", None))
                    indexes = rng.choices(range(16), k=6)
                    before = expected.copy()
                    for index in indexes:
                        key = (f"{tile}:{index + 1}", source)
                        if code is None:
                            expected.pop(key, None)
                        else:
                            expected[key] = (code, str(step))
                    if before != expected:
                        history.append(before)
                    campaign.paint(code, {"comment": str(step)}, indexes, "ids")
                verify()
        while history:
            self.assertTrue(campaign.undo())
            expected = history.pop()
            verify()
        self.assertFalse(campaign.undo())

    def test_million_cells_without_materializing_individual_features(self):
        c = self.create(10000)
        self.assertEqual(c.paint("1", {}, [(419000, 8200100), (445000, 8180000)], "rectangle"), 1000000)
        self.assertEqual(c.tile_progress(), (1, 2, 1000000, 1000000))
        self.assertEqual(c.observation("13:1000000", "a")["code"], "1")
        self.assertEqual(c.progress(), (1000000, 4000000))
        self.assertLess(Path(self.path).stat().st_size, 1000000)
        c.move(1)
        self.assertEqual(c.tile_progress(), (2, 2, 0, 1000000))
        c.undo()
        self.assertEqual(c.tile_progress(), (1, 2, 0, 1000000))

    def test_stroke_and_radius_overwrite_erase_undo_and_reopen(self):
        c = self.create()
        stroke = [(420005, 8199995), (420035, 8199995), (420035, 8199965)]
        radius = [(420015, 8199985), (420021, 8199985)]
        self.assertEqual(c.paint("1", {"comment": "A"}, stroke, "stroke"), 7)
        self.assertEqual(c.paint("2", {"comment": "B"}, radius, "radius"), 5)
        self.assertEqual(c.tile_progress()[2], 11)
        self.assertEqual(c.observation("13:2", "a")["code"], "2")
        self.assertEqual(c.paint(None, {}, radius, "radius"), 5)
        self.assertEqual(c.tile_progress()[2], 6)
        c.close()
        c = self.open()
        self.assertTrue(c.undo())
        self.assertEqual(c.observation("13:2", "a")["metadata"]["comment"], "B")
        self.assertTrue(c.undo())
        self.assertEqual(c.observation("13:2", "a")["metadata"]["comment"], "A")
        self.assertTrue(c.undo())
        self.assertEqual(c.progress(), (0, 64))

    def test_invalid_layer_creates_no_campaign(self):
        self.config["input_layer"] = "ausente"
        with self.assertRaises(ValueError):
            self.create()
        self.assertFalse(Path(self.path).exists())


class GridTests(unittest.TestCase):
    def grid(self, wkt):
        return Grid.from_wkb(bytes(ogr.CreateGeometryFromWkt(wkt).ExportToWkb()), 1)

    def test_holes_boundary_and_clipped_area(self):
        g = self.grid("POLYGON ((0 4,4 4,4 0,0 0,0 4),(1 3,1 1,3 1,3 3,1 3))")
        encoded, count = g.coverage(None)
        cover = unpack(encoded, g.shape, "u1")
        self.assertEqual(count, 12)
        self.assertFalse(g.selection([(1, 3), (3, 1)], "rectangle", cover).any())
        self.assertFalse(g.selection([(1.1, 2.9)], "freehand", cover).any())
        g = self.grid("POLYGON ((0 4,4 0,0 0,0 4))")
        encoded, count = g.coverage(None)
        cover = unpack(encoded, g.shape, "u1")
        self.assertEqual(count, 10)
        area = sum(
            ogr.CreateGeometryFromWkb(g.cell_wkb(int(i), cover.flat[i] == 2)).GetArea()
            for i in np.flatnonzero(cover)
        )
        self.assertEqual(area, 8)
        self.assertFalse(g.selection([(0.7, 3.9), (0.9, 3.7)], "rectangle", cover).any())

    def test_freehand_is_not_the_bounding_box(self):
        g = self.grid("POLYGON ((0 4,4 4,4 0,0 0,0 4))")
        mask = g.selection([(0, 4), (4, 0), (0, 0)], "freehand", None)
        self.assertEqual(mask.sum(), 10)
        self.assertFalse(mask[0, 3])
        self.assertEqual(g.selection([(0, 4), (2, 4), (2, 2), (0, 2)], "freehand", None).sum(), 4)

    def test_stroke_is_continuous_without_closing_or_filling_the_path(self):
        g = self.grid("POLYGON ((0 4,4 4,4 0,0 0,0 4))")
        path = [(0.5, 3.5), (3.5, 3.5), (3.5, 0.5)]
        for points in (path, path[::-1], path + path[::-1]):
            mask = g.selection(points, "stroke", None)
            self.assertEqual(np.flatnonzero(mask).tolist(), [0, 1, 2, 3, 7, 11, 15])
        self.assertEqual(g.selection([path[0], path[-1]], "stroke", None).sum(), 4)
        self.assertEqual(g.selection([(0, 0), (4, 0)], "stroke", None).sum(), 4)
        self.assertEqual(g.selection([(4, 0), (4, 4)], "stroke", None).sum(), 4)
        self.assertFalse(g.selection([(4.1, 0), (4.1, 4)], "stroke", None).any())

    def test_radius_uses_the_disk_and_skips_cells_touching_only_at_a_tangent(self):
        g = self.grid("POLYGON ((0 5,5 5,5 0,0 0,0 5))")
        center = (2.5, 2.5)
        for edge in [(3.1, 2.5), (1.9, 2.5), (2.5, 1.9)]:
            mask = g.selection([center, edge], "radius", None)
            self.assertEqual(np.flatnonzero(mask).tolist(), [7, 11, 12, 13, 17])
        for mode in ("radius", "stroke"):
            for points in ([center], [center, center]):
                self.assertEqual(np.flatnonzero(g.selection(points, mode, None)).tolist(), [12])
        self.assertEqual(g.selection([center, (3, 2.5)], "radius", None).sum(), 1)
        self.assertEqual(g.selection([center, (6, 6)], "radius", None).sum(), 25)

    def test_brush_adds_only_new_spans_and_excludes_tangent_cells(self):
        grid = self.grid("POLYGON ((0 9,9 9,9 0,0 0,0 9))")
        a, b = (2.5, 4.5), (6.5, 4.5)
        for radius, count in ((0, 5), (0.5, 5), (0.6, 17), (1, 21), (1.5, 21)):
            for start, end in ((a, b), (b, a)):
                with self.subTest(radius=radius, start=start):
                    stroke = BrushStroke(grid, None, radius)
                    runs = stroke.extend(start)
                    self.assertEqual(stroke.extend(start), [])
                    runs += stroke.extend(end)
                    self.assertEqual(stroke.extend(start), [])
                    ids = [i for first, last in runs for i in range(first, last + 1)]
                    self.assertEqual(sorted(ids), stroke.indexes().tolist())
                    self.assertEqual(stroke.count, count)
                    self.assertEqual(len(ids), count)

    def test_brush_matches_distance_to_clipped_cells_and_limits_eraser(self):
        grid = self.grid("POLYGON ((0 8,9 8,6 0,0 0,0 8),(2 5,2 2,5 2,5 5,2 5))")
        cover = unpack(grid.coverage(None)[0], grid.shape, "u1")
        cells = {
            int(i): ogr.CreateGeometryFromWkb(grid.cell_wkb(int(i), True))
            for i in np.flatnonzero(cover)
        }
        eligible = np.zeros(grid.shape, dtype=bool)
        eligible[::2, :] = True
        for start, end in (((-2, 1), (8.7, 6.3)), ((3, 10), (3, -1)), ((9, 1), (6, 6))):
            line = ogr.Geometry(ogr.wkbLineString)
            line.AddPoint_2D(*start)
            line.AddPoint_2D(*end)
            expected = [i for i, cell in cells.items() if cell.Distance(line) < 0.7]
            for allowed in (None, eligible):
                stroke = BrushStroke(grid, cover, 0.7, allowed)
                stroke.extend(start)
                stroke.extend(end)
                self.assertEqual(
                    stroke.indexes().tolist(),
                    [i for i in expected if allowed is None or allowed.flat[i]],
                )

    def test_brush_rejects_invalid_radius_and_coordinates(self):
        grid = self.grid("POLYGON ((0 4,4 4,4 0,0 0,0 4))")
        for value in (-1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                BrushStroke(grid, None, value)
        stroke = BrushStroke(grid, None, 1)
        with self.assertRaises(ValueError):
            stroke.extend((float("nan"), 1))
        self.assertEqual(stroke.count, 0)

    def test_stroke_and_radius_respect_holes_and_partially_clipped_cells(self):
        g = self.grid("POLYGON ((0 4,4 4,4 0,0 0,0 4),(1 3,1 1,3 1,3 3,1 3))")
        cover = unpack(g.coverage(None)[0], g.shape, "u1")
        self.assertFalse(g.selection([(2, 2), (2.8, 2)], "radius", cover).any())
        across = g.selection([(-1, 2.5), (5, 2.5)], "stroke", cover)
        self.assertEqual(np.flatnonzero(across).tolist(), [4, 7])
        g = self.grid("POLYGON ((0 4,4 0,0 0,0 4))")
        cover = unpack(g.coverage(None)[0], g.shape, "u1")
        for tool in ("stroke", "radius"):
            self.assertFalse(g.selection([(0.8, 3.9), (0.9, 3.9)], tool, cover).any())
            self.assertEqual(g.selection([(0.55, 3.55), (0.45, 3.45)], tool, cover).sum(), 1)

    def test_rejects_invalid_data_and_excessive_grid_size(self):
        for raw in (
            b"invalid",
            zlib.compress(b"abc"),
            zlib.compress(bytes(200)),
            zlib.compress(bytes(4)) + b"abc",
        ):
            with self.assertRaises(ValueError):
                unpack(raw, (2, 2), "u1")
        with self.assertRaises(ValueError):
            self.grid("POLYGON ((0 5000,5000 5000,5000 0,0 0,0 5000))")
