import csv
import io
import sys
from importlib import import_module
from unittest.mock import patch
from zipfile import ZipFile

from osgeo import gdal, ogr
from qgis.core import QgsPointXY, QgsProject, QgsRasterLayer
from qgis.PyQt.QtCore import QPoint, Qt
from qgis.PyQt.QtTest import QTest
from test_plugin import PluginCase

from src.spatial import spatial_ref


class InspectionWorkflows(PluginCase):
    def setUp(self):
        super().setUp()
        self.module = sys.modules[type(self.ctrl).__module__]
        self.ref = spatial_ref("EPSG:3857")
        self.raster = str(self.root / "referência.tif")
        ds = gdal.GetDriverByName("GTiff").Create(self.raster, 4, 4, 1, gdal.GDT_Byte)
        ds.SetProjection(self.ref.ExportToWkt())
        ds.SetGeoTransform((0, 1, 0, 4, 0, -1))
        ds.GetRasterBand(1).Fill(7)
        ds = None
        self.config.update(cell_size=2, count=3)
        self.config["sources"][0].update(kind="raster", uri=self.raster)
        self.config["sources"].append(
            {"id": "c", "name": "C", "kind": "project", "uri": "", "required": False}
        )

    def vector(self, points):
        path = str(self.root / "entrada.gpkg")
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(path)
        layer = ds.CreateLayer("amostras", self.ref, ogr.wkbPoint if points else ogr.wkbPolygon)
        shapes = ["POINT (1 1)", "POINT (3 3)"] if points else ["POLYGON ((0 0,4 0,4 4,0 4,0 0))"]
        for wkt in shapes:
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
            self.assertEqual(layer.CreateFeature(feature), 0)
        return path

    def create(self, mode, method):
        source = (
            self.raster
            if method in ("segment", "manual")
            else self.vector(mode == "points" and method == "import")
        )
        self.config.update(mode=mode, method=method, input=source)

        def confirm(dialog):
            dialog.accept()
            return dialog.result()

        with (
            patch.object(self.module.providers, "default_config", return_value=self.config),
            patch.object(self.module.CreationDialog, "exec", confirm),
            patch.object(self.module.QFileDialog, "getSaveFileName", return_value=(self.path[:-4], "")),
        ):
            self.ctrl.dispatch("create")
            self.wait_job()
        self.assertIsNotNone(self.ctrl.campaign, self.iface.messageBar.return_value.mock_calls)
        self.assertEqual(self.ctrl.campaign.config["method"], method)
        self.assertEqual(self.ctrl.campaign.config["mode"], mode)
        if method == "segment":
            self.ctrl.dispatch("segment", {"tolerance": 0, "min_size": 1})
            self.ctrl.dispatch("map", ("segment", [QgsPointXY(1, 1)]))
            self.wait_job()
        elif method == "manual":
            self.ctrl.dispatch("draw")
            points = [QgsPointXY(1, 1)]
            if mode == "areas":
                points.extend([QgsPointXY(3, 1), QgsPointXY(3, 3), QgsPointXY(1, 3)])
            self.ctrl.dispatch("map", (self.ctrl.view.tool.mode, points))

    def inspect(self, count):
        campaign = self.ctrl.campaign
        self.assertEqual(campaign.progress(), (0, 2 * count))
        self.dock.comment.setText("Rever área, água ou pastagem?")
        self.dock.review.setChecked(True)
        for source, key in (("a", Qt.Key.Key_1), ("b", Qt.Key.Key_2)):
            self.assertEqual(campaign.source_id, source)
            if source == "b":
                self.assertTrue(campaign.paused)
                self.ctrl.dispatch("pause")
            for index in range(count):
                self.dock.set_date("2022-03-15")
                QTest.keyClick(self.canvas, key)
                if campaign.tiled:
                    self.ctrl.dispatch("paint_ids", [index])
                    self.dock.review.setChecked(False)
                    self.dock.comment.clear()
        self.assertEqual(campaign.progress(), (2 * count, 2 * count))
        self.assertEqual([row["source"] for row in campaign.review("pending")], ["c"] * count)
        self.assertFalse(campaign.review("undated"))

    def review(self):
        def select(dialog):
            dialog.filter.setCurrentIndex(dialog.filter.findData("flagged"))
            dialog.accept()
            return dialog.result()

        original = self.ctrl.campaign.current
        with patch.object(self.module.ReviewDialog, "exec", select):
            self.ctrl.dispatch("review")
        self.assertTrue(self.ctrl.campaign.searching)
        self.assertEqual(self.ctrl.campaign.source_id, "a")
        self.assertEqual(self.dock.comment.text(), "Rever área, água ou pastagem?")
        self.dock.review.setChecked(False)
        QTest.keyClick(self.canvas, Qt.Key.Key_3)
        if self.ctrl.campaign.tiled:
            self.ctrl.dispatch("paint_ids", [0])
        self.assertFalse(self.ctrl.campaign.review("flagged"))
        self.ctrl.reset()
        self.ctrl.open_campaign(self.path)
        self.assertTrue(self.ctrl.campaign.searching)
        self.ctrl.dispatch("undo")
        self.assertEqual(len(self.ctrl.campaign.review("flagged")), 1)
        self.ctrl.dispatch("return")
        self.assertEqual(self.ctrl.campaign.current, original)
        self.assertFalse(self.ctrl.campaign.searching)

    def check_delivery(self, mode, count):
        def complete(dialog):
            dialog.delivery.setCurrentIndex(1)
            dialog.accept()
            return dialog.result()

        with patch.object(self.module.ExportDialog, "exec", complete):
            self.ctrl.dispatch("export")
            self.wait_job()
        (package,) = self.root.glob("inspecao_*/*.zip")
        with ZipFile(package) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(len(archive.namelist()), 7 if mode == "areas" else 4)
            rows = list(csv.DictReader(io.StringIO(archive.read("inspecao.csv").decode("utf-8-sig"))))
            self.assertEqual(len(rows), 3 * count)
            self.assertEqual(len({(r["source_id"], r["sample_id"]) for r in rows}), len(rows))
            for number, (source, code) in enumerate((("a", "1"), ("b", "2"), ("c", "")), 1):
                stem = f"fonte_{number}_{source}"
                records = [row for row in rows if row["source_id"] == source]
                self.assertEqual([row["class_code"] for row in records], [code] * count)
                self.assertEqual(records[0]["review"], "True" if source == "a" else "")
                self.assertEqual(records[0]["date"], "2022-03-15" if code else "")
                ds = ogr.Open(archive.extract(stem + ".gpkg", self.root))
                layer = ds.GetLayer(0)
                self.assertEqual(layer.GetFeatureCount(), count)
                self.assertTrue(layer.GetSpatialRef().IsSame(self.ref))
                expected_type = ogr.wkbPoint if mode == "points" else ogr.wkbMultiPolygon
                self.assertEqual(layer.GetGeomType(), expected_type)
                for feature in layer:
                    self.assertEqual(feature["class_code"], code or None)
                    self.assertEqual(feature["source_id"], source)
                    self.assertTrue(feature.GetGeometryRef().IsValid())
                if mode == "areas":
                    raster = gdal.Open(archive.extract(stem + ".tif", self.root))
                    band = raster.GetRasterBand(1)
                    expected = int(code) if code else band.GetNoDataValue()
                    self.assertTrue((band.ReadAsArray() == expected).all())

    def run_flow(self, mode, method, count):
        self.create(mode, method)
        self.inspect(count)
        self.review()
        self.check_delivery(mode, count)

    def test_missing_reference_blocks_classification_until_the_map_is_restored(self):
        self.create("points", "import")
        view = self.ctrl.view
        campaign = self.ctrl.campaign
        raster = view.rasters["a"]
        self.assertIn(raster, self.canvas.layers())
        self.canvas.setLayers([view.layer])
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.assertEqual(campaign.progress(), (0, 4))
        self.ctrl.dispatch("zoom")
        self.assertIn(raster, self.canvas.layers())
        QTest.keyClick(self.canvas, Qt.Key.Key_2)
        self.assertEqual(campaign.progress(), (1, 4))

    def test_draw_with_mouse_cancel_finish_and_undo(self):
        self.config.update(mode="areas", method="manual", input=self.raster)
        self.start()
        viewport = self.canvas.viewport()
        center = viewport.rect().center()
        campaign = self.ctrl.campaign

        def draw():
            self.dock.draw.click()
            for delta in (QPoint(-35, -35), QPoint(35, -35), QPoint(0, 35)):
                QTest.mouseClick(
                    viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center + delta
                )

        draw()
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertEqual(campaign.progress(), (0, 0))
        self.assertFalse(campaign.undo())
        draw()
        QTest.keyClick(self.canvas, Qt.Key.Key_Return)
        self.assertEqual(campaign.progress(), (0, 2))
        self.assertTrue(ogr.CreateGeometryFromWkb(campaign.current["wkb"]).IsValid())
        draw()
        QTest.mouseClick(viewport, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, center)
        self.assertEqual(campaign.progress(), (0, 2))
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(campaign.current)
        self.assertFalse(campaign.undo())

    def test_switching_rasters_in_the_layer_tree_releases_the_previous_brush(self):
        self.config["sources"][1].update(kind="raster", uri=self.raster)
        self.create("grid", "tiles")
        self.ctrl.dispatch("classify", "1")
        view = self.ctrl.view
        group = view.sources_group
        group.findLayer(view.rasters["b"].id()).setItemVisibilityChecked(True)
        self.assertEqual(self.ctrl.campaign.source_id, "b")
        self.assertFalse(self.ctrl.armed)
        self.assertNotIn(view.rasters["a"], self.canvas.layers())
        self.assertIn(view.rasters["b"], self.canvas.layers())
        self.ctrl.dispatch("paint_ids", [0])
        self.assertEqual(self.ctrl.campaign.progress(), (0, 8))
        self.ctrl.dispatch("classify", "2")
        self.ctrl.dispatch("paint_ids", [0])
        (record,) = self.ctrl.campaign.review("classified")
        self.assertEqual((record["source"], record["code"]), ("b", "2"))

    def test_failed_source_recovers_without_saving_under_the_wrong_image(self):
        self.config["sources"][1]["uri"] = "Camada ausente"
        self.create("points", "import")
        self.ctrl.dispatch("source", "b")
        self.ctrl.dispatch("classify", "3")
        self.assertEqual(self.ctrl.campaign.progress(), (0, 4))
        self.ctrl.dispatch("source", "a")
        self.ctrl.dispatch("classify", "1")
        (record,) = self.ctrl.campaign.review("classified")
        self.assertEqual((record["source"], record["code"]), ("a", "1"))

    def test_side_by_side_uses_the_named_project_layer_without_replacing_the_original(self):
        project = QgsProject.instance()
        original = project.addMapLayer(QgsRasterLayer(self.raster, "Referência histórica"))
        self.addCleanup(project.removeMapLayer, original.id())
        self.canvas.setLayers([original])
        self.config["sources"][1]["uri"] = original.name()
        self.create("points", "import")
        self.dock.reference.setCurrentIndex(self.dock.reference.findData("b"))
        before = self.ctrl.campaign.current
        comparison = import_module(".comparison", self.module.__package__)
        observed = []

        def inspect(dialog):
            observed.extend(canvas.layers() for canvas in dialog.maps)
            return 0

        with patch.object(comparison.ComparisonDialog, "exec", inspect):
            self.ctrl.dispatch("side_by_side")
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0], [self.ctrl.view.rasters["a"]])
        self.assertEqual(observed[1][0].source(), original.source())
        self.assertNotEqual(observed[1][0].id(), original.id())
        self.assertEqual(self.ctrl.campaign.current, before)
        self.ctrl.reset()
        self.assertEqual(self.canvas.layers(), [original])
        self.assertIs(project.mapLayer(original.id()), original)

    def test_tiles(self):
        self.run_flow("grid", "tiles", 4)

    def test_generated_cells(self):
        self.run_flow("grid", "grid", 4)

    def test_imported_cells(self):
        self.run_flow("grid", "import", 1)

    def test_random_points(self):
        self.run_flow("points", "random", 3)

    def test_regular_points(self):
        self.run_flow("points", "grid", 4)

    def test_imported_points(self):
        self.run_flow("points", "import", 2)

    def test_manual_points(self):
        self.run_flow("points", "manual", 1)

    def test_assisted_segmentation(self):
        self.run_flow("areas", "segment", 1)

    def test_drawn_areas(self):
        self.run_flow("areas", "manual", 1)

    def test_imported_areas(self):
        self.run_flow("areas", "import", 1)
