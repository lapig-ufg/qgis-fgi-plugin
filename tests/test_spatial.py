import json
import tempfile
import unittest
from pathlib import Path

from osgeo import gdal, ogr

from src.spatial import generate_samples, input_crs, merge, segment, spatial_ref, split


def wkb(wkt):
    return bytes(ogr.CreateGeometryFromWkt(wkt).ExportToWkb())


class SpatialTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.config = dict(mode="grid", method="grid", cell_size=2, crs="EPSG:3857")

    def vector(self, wkts, crs="EPSG:3857"):
        path = str(self.path / "entrada.gpkg")
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
        layer = ds.CreateLayer("blocos", spatial_ref(crs), ogr.wkbUnknown)
        for wkt in wkts:
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
            self.assertEqual(layer.CreateFeature(feature), 0)
        ds = None
        self.config["input"] = path
        return path

    def raster(self, cols, values, transform=(0, 2, 0, 10, 0, -2)):
        path = str(self.path / "entrada.tif")
        rows = len(values) // cols
        ds = gdal.GetDriverByName("GTiff").Create(path, cols, rows, 1, gdal.GDT_Byte)
        ds.SetProjection(spatial_ref("EPSG:3857").ExportToWkt())
        ds.SetGeoTransform(transform)
        band = ds.GetRasterBand(1)
        band.SetNoDataValue(255)
        band.WriteRaster(0, 0, cols, rows, bytes(values))
        ds = None
        return path

    def test_grid_clips_edges_and_holes(self):
        area = "POLYGON ((0 0,5 0,5 5,0 5,0 0),(1 1, 1 3, 3 3, 3 1, 1 1))"
        path = self.vector([area, "POLYGON ((5 5,6 5,6 6,5 6,5 5))"])
        self.assertEqual(input_crs(path), "EPSG:3857")
        samples = list(generate_samples(self.config))
        self.assertEqual({s["block"] for s in samples}, {"1", "2"})
        self.assertEqual(len(set(s["id"] for s in samples)), len(samples))
        polygons = [ogr.CreateGeometryFromWkb(s["wkb"]) for s in samples]
        self.assertTrue(all(p.IsValid() and 0 < p.GetArea() <= 4 for p in polygons))
        self.assertAlmostEqual(sum(p.GetArea() for p in polygons), 22)
        imported = list(generate_samples(dict(self.config, method="import")))
        self.assertEqual([s["block"] for s in imported], ["1", "1"])
        self.assertEqual([s["id"] for s in imported], ["1", "2"])

    def test_grid_rejects_degrees_and_zero_size(self):
        for changes in ({"crs": "EPSG:4326"}, {"cell_size": 0}):
            with self.assertRaises(ValueError):
                list(generate_samples(dict(self.config, **changes)))

    def test_import_points_reprojects_xy_and_explodes_multipoint(self):
        self.vector(["POINT (-45 0)", "MULTIPOINT ((-45 -2),(-44 -1))"], "EPSG:4326")
        samples = list(generate_samples(dict(self.config, mode="points", method="import")))
        self.assertEqual([s["id"] for s in samples], ["1", "2:1", "2:2"])
        point = ogr.CreateGeometryFromWkb(samples[0]["wkb"])
        self.assertAlmostEqual(point.GetX(), -5009377.09, places=2)
        self.assertAlmostEqual(point.GetY(), 0)

    def test_random_and_systematic_sampling(self):
        shape = "POLYGON ((0 0,4 0,4 4,0 4,0 0))"
        self.vector([shape])
        config = dict(self.config, mode="points", method="random", count=10)
        samples = list(generate_samples(config))
        self.assertEqual(len(samples), 10)
        self.assertEqual(samples, list(generate_samples(config)))
        self.assertNotEqual(samples, list(generate_samples(dict(config, seed=22))))
        samples = list(generate_samples(dict(config, method="grid")))
        coords = [ogr.CreateGeometryFromWkb(s["wkb"]).GetPoint_2D() for s in samples]
        self.assertEqual(coords, [(1, 3), (3, 3), (1, 1), (3, 1)])

    def test_sample_coordinates_match_existing_templates(self):
        import random

        self.vector(["POLYGON ((0 0,4 0,4 4,0 4,0 0))"] * 2)
        for seed in (0, 27, -123, 2**65 + 17, "Goiás", 1.25):
            with self.subTest(seed=seed):
                expected = random.Random(seed)
                config = dict(self.config, mode="points", method="random", count=10, seed=seed)
                points = [ogr.CreateGeometryFromWkb(s["wkb"]).GetPoint_2D() for s in generate_samples(config)]
                self.assertEqual(points, [(expected.uniform(0, 4), expected.uniform(0, 4)) for _ in range(20)])

    def test_template_reproduces_the_random_sample(self):
        from src.jobs import encode_template
        from src.providers import default_config, parse_template

        self.vector(["POLYGON ((0 0,10 0,10 10,0 10,0 0))"])
        config = default_config()
        config.update(self.config, mode="points", method="random", seed=27, count=4)
        model = parse_template(json.loads(encode_template(config)))
        self.assertEqual(list(generate_samples(model)), list(generate_samples(config)))

    def test_manual_and_cancel(self):
        config = dict(self.config, mode="areas", method="manual")
        self.assertEqual(list(generate_samples(config)), [])
        self.assertEqual(list(generate_samples(dict(config, mode="points"))), [])
        with self.assertRaises(InterruptedError):
            list(generate_samples(self.config, lambda: True))
        self.vector(["POLYGON ((0 0,4 0,4 4,0 4,0 0))"])
        stop = False
        samples = generate_samples(self.config, lambda: stop)
        self.assertEqual(next(samples)["id"], "1:1")
        stop = True
        with self.assertRaises(InterruptedError):
            next(samples)

    def test_geometry_type_and_segment_projection(self):
        self.vector(["POINT (0 0)"])
        with self.assertRaisesRegex(ValueError, "Feição 1"):
            list(generate_samples(self.config))
        path = self.raster(3, [0, 0, 0])
        config = dict(self.config, input=path, mode="areas", method="segment", crs="EPSG:4326")
        with self.assertRaisesRegex(ValueError, "SRC"):
            list(generate_samples(config))

    def test_segment_uses_seed_connectivity_nodata_and_minimum_size(self):
        path = self.raster(3, [2, 3, 255, 1, 9, 2, 0, 2, 2])
        self.assertEqual(input_crs(path), "EPSG:3857")
        config = dict(self.config, input=path, mode="areas", method="segment")
        self.assertEqual(list(generate_samples(config)), [])
        result = ogr.CreateGeometryFromWkb(segment(path, 1, 9, 1, 3))
        self.assertEqual(result.GetArea(), 12)
        self.assertEqual(result.GetEnvelope(), (0, 4, 6, 10))
        for x, y, tolerance, minimum in [(1, 9, 1, 4), (5, 9, 255, 1), (-1, 9, 0, 1)]:
            with self.assertRaises(ValueError):
                segment(path, x, y, tolerance, minimum)

    def test_segment_window_offset_and_truncation(self):
        path = self.raster(1500, [1] * 1499 + [2])
        result = ogr.CreateGeometryFromWkb(segment(path, 2999, 9, 0))
        self.assertEqual(result.GetEnvelope(), (2998, 3000, 8, 10))
        with self.assertRaisesRegex(ValueError, "janela"):
            segment(path, 1500, 9, 0)

    def test_segment_rgb_and_cancel(self):
        path = str(self.path / "imagem.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 3, 1, 3, gdal.GDT_Byte)
        ds.SetProjection(spatial_ref("EPSG:3857").ExportToWkt())
        ds.SetGeoTransform((0, 1, 0, 1, 0, -1))
        colors = ([25, 25, 25], [13, 13, 13], [14, 15, 17])
        for band, values in enumerate(colors, 1):
            ds.GetRasterBand(band).WriteRaster(0, 0, 3, 1, bytes(values))
        ds = None
        result = ogr.CreateGeometryFromWkb(segment(path, 0.5, 0.5, 1))
        self.assertEqual(result.GetArea(), 2)
        with self.assertRaises(InterruptedError):
            segment(path, 0.5, 0.5, 1, cancel=lambda: True)

    def test_split_and_merge_preserve_holes(self):
        area = wkb("POLYGON ((0 0,4 0,4 4,0 4,0 0),(1 1, 1 3, 3 3, 3 1, 1 1))")
        parts = split(area, wkb("LINESTRING (2 -1,2 5)"))
        self.assertEqual(len(parts), 2)
        merged = ogr.CreateGeometryFromWkb(merge(parts))
        self.assertTrue(merged.IsValid())
        self.assertEqual(merged.GetArea(), 12)
        self.assertTrue(merged.SymmetricDifference(ogr.CreateGeometryFromWkb(area)).IsEmpty())
        with self.assertRaises(ValueError):
            split(area, wkb("LINESTRING (5 -1,5 5)"))
