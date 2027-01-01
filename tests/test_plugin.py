import errno
import importlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsProject,
    QgsRasterLayer,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtCore import QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from qgis.PyQt.QtGui import QMouseEvent
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QMainWindow
from qgis.testing import start_app
from test_tiles import input_tiles

from src.jobs import create_campaign
from src.providers import default_config

APP = start_app()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
PLUGIN = importlib.import_module(ROOT.name)


class PluginCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = str(self.root / "sample.fgi")
        self.main = QMainWindow()
        self.canvas = QgsMapCanvas(self.main)
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        self.main.setCentralWidget(self.canvas)
        self.main.resize(1080, 760)
        self.main.show()
        self.iface = Mock()
        self.iface.mainWindow.return_value = self.main
        self.iface.mapCanvas.return_value = self.canvas
        self.iface.addDockWidget.side_effect = self.main.addDockWidget
        self.iface.removeDockWidget.side_effect = self.main.removeDockWidget
        self.plugin = PLUGIN.classFactory(self.iface)
        self.news_key = "FastGridInspection/tests/" + self.root.name
        module = sys.modules[type(self.plugin).__module__]
        news_key = patch.object(module, "_NEWS_SEEN", self.news_key)
        news_key.start()
        self.addCleanup(news_key.stop)
        self.addCleanup(QgsSettings().remove, self.news_key)
        QgsSettings().setValue(self.news_key, True)
        self.addCleanup(self.teardown_plugin)
        self.plugin.initGui()
        self.plugin.run()
        APP.processEvents()
        self.ctrl = self.plugin.controller
        self.dock = self.plugin.dock
        self.config = dict(default_config(), method="grid")
        self.config.update(
            interpreter="Maria",
            cell_size=1000,
            sources=[dict(id=i, name=i, kind="project", uri="", required=True) for i in ("a", "b")],
        )

    def teardown_plugin(self):
        self.plugin.unload()
        self.main.close()
        self.main.deleteLater()
        APP.processEvents()

    def start(self):
        create_campaign(self.path, self.config, lambda: False)
        self.ctrl.open_campaign(self.path)
        APP.processEvents()

    def wait_job(self):
        loop = QEventLoop()
        timer = QTimer()
        timer.timeout.connect(lambda: loop.quit() if self.ctrl.job is None else None)
        timer.start(10)
        QTimer.singleShot(8000, loop.quit)
        loop.exec()
        timer.stop()
        self.assertIsNone(self.ctrl.job)


class PluginTests(PluginCase):
    def test_news_once_across_repeated_open_and_reload(self):
        plugin_module = sys.modules[type(self.plugin).__module__]
        self.plugin.unload()
        QgsSettings().remove(self.news_key)
        self.plugin.initGui()
        APP.processEvents()
        self.assertFalse(QgsSettings().contains(self.news_key))
        self.plugin.run()
        self.plugin.run()
        APP.processEvents()
        dialogs = self.plugin.dock.findChildren(plugin_module.WhatsNewDialog)
        self.assertEqual(len(dialogs), 1)
        self.assertTrue(dialogs[0].isVisible())
        self.assertTrue(QgsSettings().value(self.news_key, False, type=bool))
        QTest.keyClick(dialogs[0], Qt.Key.Key_Escape)
        self.plugin.dock.hide()
        self.plugin.run()
        APP.processEvents()
        self.assertFalse(
            any(d.isVisible() for d in self.plugin.dock.findChildren(plugin_module.WhatsNewDialog))
        )
        self.plugin.unload()
        self.plugin.initGui()
        self.plugin.run()
        APP.processEvents()
        self.assertFalse(self.plugin.dock.findChildren(plugin_module.WhatsNewDialog))

    def test_unload_before_first_display_preserves_news_for_next_launch(self):
        self.plugin.unload()
        QgsSettings().remove(self.news_key)
        self.plugin.initGui()
        self.plugin.run()
        self.plugin.unload()
        APP.processEvents()
        self.assertFalse(QgsSettings().contains(self.news_key))

    def test_exported_configuration_can_start_another_campaign(self):
        module = sys.modules[type(self.ctrl).__module__]
        self.assertFalse(self.dock.export_config.isVisible())
        self.config["classes"][0].update(name="Água", shortcut="8", opacity=133)
        self.start()
        self.ctrl.campaign.set_preferences({"theme": "dark", "favorites": ["3"]})
        path = self.root / "configuração"
        with (
            patch.object(module.QFileDialog, "getSaveFileName", return_value=(str(path), "")),
            patch.object(self.ctrl, "notify") as notify,
        ):
            self.dock.export_config.trigger()
            path = path.with_suffix(".json")
            self.assertTrue(path.is_file())
            self.assertIn(str(path), notify.call_args.args[0])
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("interpreter", data)
            self.assertNotIn("preferences", data)
            self.assertNotIn("observations", data)
            self.assertEqual(self.ctrl.campaign.config["interpreter"], "Maria")
        with (
            patch.object(module.ImportDialog, "exec", return_value=1),
            patch.object(module.QFileDialog, "getOpenFileName", return_value=(str(path), "")),
            patch.object(self.ctrl, "_create") as create,
        ):
            self.ctrl.dispatch("import")
            model = create.call_args.args[0]
            self.assertEqual(model["interpreter"], "")
            for field in ("sources", "mode", "method", "cell_size", "input", "count", "name"):
                self.assertEqual(model[field], self.config[field])
            for key, value in self.config["classes"][0].items():
                self.assertEqual(model["classes"][0][key], value)
            model["interpreter"] = "João"
            target = self.root / "nova.fgi"
            create_campaign(str(target), model, lambda: False)
            self.ctrl.open_campaign(str(target))
            self.assertEqual(self.ctrl.campaign.config["interpreter"], "João")
        self.ctrl.reset()
        self.assertFalse(self.dock.export_config.isVisible())

    def test_export_configuration_cancel_existing_file_and_campaign_change(self):
        module = sys.modules[type(self.ctrl).__module__]
        self.start()
        path = self.root / "existing.JSON"
        path.write_text("preservar", encoding="utf-8")
        with (
            patch.object(module.QFileDialog, "getSaveFileName", return_value=("", "")) as browse,
            patch.object(self.ctrl, "notify") as notify,
        ):
            self.dock.export_config.trigger()
            notify.assert_not_called()
            browse.return_value = (str(path), "")
            self.dock.export_config.trigger()
            self.assertEqual(path.read_text(encoding="utf-8"), "preservar")
            self.assertFalse(path.with_suffix(".JSON.json").exists())
            self.assertTrue(notify.call_args.args[1])

            def close_campaign(*args):
                self.ctrl.reset()
                return str(self.root / "late.json"), ""

            browse.side_effect = close_campaign
            self.dock.export_config.trigger()
            self.assertFalse((self.root / "late.json").exists())

    def test_oversize_configuration_is_not_offered_for_export(self):
        module = sys.modules[type(self.ctrl).__module__]
        with patch.object(module.jobs, "MAX_JSON_SIZE", 64):
            self.start()
            self.assertFalse(self.dock.export_config.isVisible())
            self.ctrl.dispatch("advance", False)
            self.assertFalse(self.dock.export_config.isVisible())

    def test_template_import_routes_local_remote_and_cancelled_requests(self):
        module = sys.modules[type(self.ctrl).__module__]
        path = self.root / "modelo.json"
        data = {"classes": [{"name": "Pastagem"}], "interpreter": "Maria"}
        path.write_text(json.dumps(data), encoding="utf-8")
        url = "https://example.org/modelo.json"
        with (
            patch.object(module.ImportDialog, "exec", return_value=0) as dialog,
            patch.object(module.QFileDialog, "getOpenFileName", return_value=(str(path), "")) as browse,
            patch.object(self.ctrl, "_fetch") as fetch,
            patch.object(self.ctrl, "_create") as create,
        ):
            self.ctrl.dispatch("import")
            browse.assert_not_called()
            fetch.assert_not_called()
            create.assert_not_called()
            dialog.return_value = 1
            self.ctrl.dispatch("import")
            self.assertEqual(create.call_args.args[0]["interpreter"], "Maria")

            def select_url():
                form = self.dock.findChildren(module.ImportDialog)[-1]
                form.origin.setCurrentIndex(form.origin.findData("url"))
                form.address.setText(f" {url} ")
                return 1

            dialog.side_effect = select_url
            self.ctrl.dispatch("import")
            browse.assert_called_once()
            self.assertEqual(fetch.call_args.args[0], url)
            fetch.call_args.args[1](data)
            self.assertEqual(create.call_count, 2)
            self.assertEqual(create.call_args.args[0]["interpreter"], "")

    def drag(self, start, end):
        canvas = self.canvas.viewport()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(canvas, end)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        APP.processEvents()

    def test_tile_keyboard_drag_undo_and_layers(self):
        project = QgsProject.instance()
        original = project.addMapLayer(QgsVectorLayer("Point", "Original", "memory"))
        self.addCleanup(project.removeMapLayer, original.id())
        self.config.update(method="tiles", cell_size=100)
        self.start()
        view = self.ctrl.view
        c = self.ctrl.campaign
        self.assertIsInstance(view.layer, QgsVectorLayer)
        self.assertEqual(view.outlines.featureCount(), 5)
        self.assertTrue(self.dock.paint_tools.isVisible())
        self.assertGreater(view.layer.featureCount(), 1)
        self.dock.tool_choice.setCurrentIndex(self.dock.tool_choice.findData("rectangle"))
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.assertEqual(view.tool.mode, "rectangle")
        center = self.canvas.viewport().rect().center()
        self.drag(center - QPoint(40, 40), center + QPoint(40, 40))
        done = c.progress()[0]
        self.assertGreater(done, 0)
        self.assertLess(done, c.tile_progress()[3])
        self.assertEqual(c.current["id"], "1")
        self.assertEqual(sum(bool(f["code"]) for f in view.layer.getFeatures()), done)
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(c.progress()[0], 0)
        view.layer.selectByIds(list(view.native_ids)[:2])
        APP.processEvents()
        self.assertEqual(c.progress()[0], 2)
        self.dock.fill.click()
        self.assertEqual(c.current["id"], "2")
        self.dock.previous.click()
        self.assertEqual(c.current["id"], "1")
        self.assertEqual(c.progress()[0], c.tile_progress()[3])
        self.dock.close()
        APP.processEvents()
        self.assertIsNotNone(project.mapLayer(original.id()))
        self.assertFalse(view.owned)
        self.assertIsNone(project.layerTreeRoot().findGroup("FGI · " + c.config["name"]))

    def test_delayed_native_selection_cannot_use_a_different_brush_or_source(self):
        self.config.update(method="tiles", cell_size=100)
        self.start()
        layer = self.ctrl.view.layer
        first = next(iter(self.ctrl.view.native_ids))
        self.ctrl.dispatch("classify", "1")
        layer.selectByIds([first])
        self.ctrl.dispatch("classify", "2")
        APP.processEvents()
        campaign = self.ctrl.campaign
        self.assertEqual(campaign.progress()[0], 0)
        layer.selectByIds([first])
        self.ctrl.dispatch("source", "b")
        self.ctrl.dispatch("classify", "3")
        APP.processEvents()
        self.assertEqual(campaign.progress()[0], 0)
        self.ctrl.view.layer.selectByIds([first])
        APP.processEvents()
        (item,) = campaign.review("classified")
        self.assertEqual((item["source"], item["code"]), ("b", "3"))

    def test_dense_grid_layer_preview_and_cancel(self):
        from osgeo import gdal

        path = self.root / "tiles.gpkg"
        input_tiles(path, 10000)
        self.config.update(method="tiles", cell_size=10, input=str(path), input_layer="tiles")
        self.start()
        view = self.ctrl.view
        self.assertIsInstance(view.layer, QgsRasterLayer)
        self.assertIsNotNone(view.mesh)
        self.assertEqual(sum(len(f.geometry().asMultiPolyline()) for f in view.mesh.getFeatures()), 1998)
        first = view.layer.source()
        self.dock.tool_choice.setCurrentIndex(self.dock.tool_choice.findData("rectangle"))
        self.ctrl.dispatch("advance", False)
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.drag(QPoint(2, 2), self.canvas.viewport().rect().bottomRight() - QPoint(2, 2))
        self.assertEqual(self.ctrl.campaign.progress(), (1000000, 4000000))
        self.assertIsNone(gdal.VSIStatL(first))
        old = view.layer.source()
        reader = gdal.Open(old)
        self.assertIsNotNone(reader)
        with patch.object(self.ctrl, "_error") as error:
            self.ctrl.dispatch("undo")
            error.assert_not_called()
        current = view.layer.source()
        self.assertNotEqual(old, current)
        self.assertTrue(view.layer.isValid())
        self.assertIsNone(gdal.VSIStatL(old))
        self.assertIsNotNone(gdal.VSIStatL(current))
        self.assertEqual(reader.GetRasterBand(1).ReadRaster(0, 0, 1, 1, buf_type=gdal.GDT_Byte), b"\x01")
        reader = None
        self.assertEqual(self.ctrl.campaign.progress()[0], 0)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertFalse(self.ctrl.armed)
        self.ctrl.reset()
        self.assertIsNone(gdal.VSIStatL(current))

    def move_pressed(self, end):
        canvas = self.canvas.viewport()
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(end),
            QPointF(canvas.mapToGlobal(end)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        APP.sendEvent(canvas, move)
        APP.processEvents()

    def test_brush_live_preview_one_undo_and_cancel(self):
        path = self.root / "tiles.gpkg"
        input_tiles(path, 1000)
        self.config.update(method="tiles", cell_size=50, input=str(path), input_layer="tiles")
        self.start()
        view = self.ctrl.view
        campaign = self.ctrl.campaign
        canvas = self.canvas.viewport()
        center = canvas.rect().center()
        end = center + QPoint(120, 50)
        self.assertTrue(self.dock.brush_controls.isVisible())
        self.assertEqual(self.dock.brush_radius.value(), 0)
        QTest.keyClick(self.canvas, Qt.Key.Key_3)
        QTest.keyClick(self.canvas, Qt.Key.Key_BracketRight)
        self.assertEqual(view.tool.brush_radius, 25)
        self.dock.brush_radius.setValue(52)
        for cancel in (True, False):
            QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
            initial = view.stroke.count
            self.assertGreater(initial, 1)
            self.move_pressed(end)
            count = view.stroke.count
            self.assertGreater(count, initial)
            self.assertTrue(view.preview.isVisible())
            self.assertGreater(view.preview.asGeometry().area(), 0)
            self.assertTrue(view.tool.line.isVisible())
            self.assertEqual(campaign.progress()[0], 0)
            self.assertTrue(self.dock.radius_label.text().endswith(str(count)))
            self.move_pressed(center)
            self.assertEqual(view.stroke.count, count)
            if cancel:
                QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
            QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
            APP.processEvents()
            self.assertIsNone(view.stroke)
            self.assertTrue(self.dock.radius_label.isHidden())
            self.assertFalse(view.preview.isVisible())
            self.assertEqual(campaign.progress()[0], 0 if cancel else count)
            if cancel:
                QTest.keyClick(self.canvas, Qt.Key.Key_3)
        self.assertEqual(sum(f["code"] == "3" for f in view.layer.getFeatures()), count)
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(campaign.progress()[0], 0)
        QTest.keyClick(self.canvas, Qt.Key.Key_BracketLeft)
        self.assertEqual(view.tool.brush_radius, 27)
        self.ctrl.open_campaign(self.path)
        self.assertEqual(self.dock.brush_radius.value(), 0)

    def test_stroke_default_radius_preview_cancel_and_campaign_switch(self):
        tiles = self.root / "tiles.gpkg"
        input_tiles(tiles, 10000)
        self.config.update(method="tiles", cell_size=10, input=str(tiles), input_layer="tiles")
        self.start()
        choice = self.dock.tool_choice
        self.assertEqual(choice.currentData(), "stroke")
        canvas = self.canvas.viewport()
        center = canvas.rect().center()
        begin, end = center - QPoint(40, 40), center + QPoint(40, 40)
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.assertEqual(self.ctrl.view.tool.mode, "stroke")
        self.drag(begin, end)
        count = self.ctrl.campaign.progress()[0]
        self.assertGreater(count, 1)
        self.assertLess(count, 2000)
        self.ctrl.dispatch("undo")
        choice.setCurrentIndex(choice.findData("radius"))
        choice.activated.emit(choice.currentIndex())
        self.assertEqual(self.ctrl.view.tool.mode, "radius")
        self.assertFalse(self.dock.brush_controls.isVisible())
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
        self.move_pressed(end)
        self.assertTrue(self.dock.radius_label.isVisible())
        self.assertTrue(self.dock.radius_label.text().endswith(" m"))
        self.assertGreater(self.ctrl.view.tool.line.asGeometry().area(), 0)
        self.assertEqual(self.ctrl.campaign.progress()[0], 0)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
        self.assertFalse(self.ctrl.armed)
        self.assertTrue(self.dock.radius_label.isHidden())
        self.assertEqual(self.ctrl.campaign.progress()[0], 0)
        QTest.keyClick(self.canvas, Qt.Key.Key_2)
        self.drag(center, end)
        self.assertGreater(self.ctrl.campaign.progress()[0], count)
        self.assertTrue(self.dock.radius_label.isHidden())
        self.ctrl.dispatch("undo")
        self.assertEqual(self.ctrl.campaign.progress()[0], 0)
        self.ctrl.open_campaign(self.path)
        self.assertEqual(choice.currentData(), "stroke")

    def test_review_reclassification_keeps_the_sensor_of_the_visited_cell(self):
        self.config.update(method="tiles", cell_size=100)
        self.start()
        campaign = self.ctrl.campaign
        date = "2023-06-15"
        campaign.paint("1", dict(date=date, sensor="A", review=True), [0], "ids")
        campaign.paint("2", dict(date=date, sensor="B"), [1], "ids")
        self.ctrl.refresh(rebuild=True)
        (item,) = campaign.review("flagged")
        self.ctrl.dispatch("visit", item)
        self.dock.review.setChecked(False)
        self.ctrl.dispatch("classify", "3")
        self.ctrl.dispatch("paint_ids", [0])
        record = campaign.observation(item["id"], "a")
        self.assertEqual(record["code"], "3")
        self.assertEqual(record["metadata"]["sensor"], "A")
        self.assertEqual(campaign.review("flagged"), [])
        self.assertEqual(campaign.observation("1:2", "a")["metadata"]["sensor"], "B")

    def test_tile_hiding_and_replacing_layers_and_visiting_cell(self):
        self.config.update(method="tiles", cell_size=100)
        self.start()
        view = self.ctrl.view
        c = self.ctrl.campaign
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        view.group.findLayer(view.layer.id()).setItemVisibilityChecked(False)
        self.ctrl.dispatch("fill")
        self.assertEqual(c.progress()[0], 0)
        QgsProject.instance().removeMapLayer(view.layer.id())
        self.ctrl.dispatch("zoom")
        self.assertTrue(view.can_paint())
        self.dock.comment.setText("Comentário")
        self.ctrl.dispatch("paint_ids", [0])
        item = c.review("classified")[0]
        self.ctrl.dispatch("visit", item)
        self.assertIn(item["id"], self.dock.paint_hint.text())
        self.assertEqual(self.dock.comment.text(), "Comentário")
        self.assertFalse(self.ctrl.armed)
        self.ctrl.dispatch("return")
        QgsProject.instance().removeMapLayer(view.outlines.id())
        self.ctrl.dispatch("zoom")
        self.assertTrue(view.can_paint())
        self.assertEqual(view.outlines.featureCount(), 5)
        self.dock.close()
        APP.processEvents()
        self.plugin.run()
        APP.processEvents()
        self.assertTrue(view.can_paint())
        self.assertEqual(c.progress()[0], 1)

    def test_init_reopen_and_unload(self):
        self.start()
        self.plugin.initGui()
        self.plugin.run()
        self.iface.addDockWidget.assert_called_once()
        self.iface.addToolBarIcon.assert_called_once()
        self.assertEqual(self.ctrl.campaign.progress(), (0, 10))
        self.dock.close()
        APP.processEvents()
        self.assertFalse(self.canvas.layers())
        self.plugin.run()
        APP.processEvents()
        self.assertTrue(self.canvas.layers())
        edge = self.dock.edge
        self.plugin.unload()
        self.assertIsNone(edge.dock)
        self.assertIsNone(self.dock.edge)
        self.main.resize(900, 600)
        APP.processEvents()
        self.assertFalse(self.canvas.layers())
        self.iface.removePluginMenu.assert_called_once()
        self.iface.removeToolBarIcon.assert_called_once()

    def test_export_starts_in_campaign_directory_and_explains_denied_access(self):
        self.start()
        module = sys.modules[type(self.ctrl).__module__]

        def inspect(dialog):
            self.assertEqual(dialog.directory.text(), str(self.root))
            with patch.object(Path, "mkdir", side_effect=PermissionError) as create:
                dialog.accept()
                create.assert_called_once()
            self.assertFalse(dialog.options)
            self.assertTrue(dialog.error.text())
            with patch.object(Path, "touch", side_effect=PermissionError):
                dialog.accept()
            self.assertFalse(dialog.options)
            self.assertFalse(list(self.root.glob(".fgi-*")))
            dialog.accept()
            self.assertFalse(list(self.root.glob(".fgi-*")))
            self.assertEqual(dialog.options["directory"], str(self.root))
            return 0

        with patch.object(module.ExportDialog, "exec", inspect):
            self.ctrl._export()

    def test_storage_failures_explain_how_to_resume(self):
        i18n = importlib.import_module(ROOT.name + ".src.i18n")
        self.addCleanup(i18n.set_language, i18n.language_code())
        i18n.set_language("pt_BR")
        sharing_violation = PermissionError(errno.EACCES, "Sharing violation")
        sharing_violation.winerror = 32
        for failure, hint in (
            (sharing_violation, "bloqueado"),
            (PermissionError(errno.EACCES, "Access denied"), "permiss"),
            (OSError(errno.EROFS, "Read-only file system"), "escrita"),
            (OSError(errno.ENOSPC, "No space"), "espaço"),
            (sqlite3.OperationalError("attempt to write a readonly database"), "escrita"),
            (sqlite3.OperationalError("database is locked"), "bloqueado"),
            (sqlite3.OperationalError("database or disk is full"), "espaço"),
            (sqlite3.OperationalError("unable to open database file"), "permiss"),
        ):
            with self.subTest(failure=failure), patch.object(self.ctrl, "notify") as notify:
                self.ctrl._error(failure)
                message, warning = notify.call_args.args
                self.assertTrue(warning)
                self.assertIn(hint, message.lower())

    def test_export_modes_through_the_background_job(self):
        self.start()
        module = sys.modules[type(self.ctrl).__module__]

        def accept(dialog):
            dialog.delivery.setCurrentIndex(mode)
            dialog.csv.setChecked(True)
            dialog.accept()
            return dialog.result()

        for mode in (0, 1, 2):
            with self.subTest(mode=mode), patch.object(module.ExportDialog, "exec", accept):
                before = set(self.root.iterdir())
                self.ctrl.dispatch("export")
                self.wait_job()
                (folder,) = [path for path in self.root.iterdir() if path.is_dir() and path not in before]
                names = sorted(path.name for path in folder.iterdir())
                if mode == 1:
                    self.assertEqual(len(names), 1)
                    with ZipFile(folder / names[0]) as archive:
                        self.assertEqual(
                            sorted(archive.namelist()),
                            ["fonte_1_a.gpkg", "fonte_2_b.gpkg", "inspecao.csv"],
                        )
                elif mode == 0:
                    self.assertEqual(names, ["inspecao.gpkg"])
                else:
                    self.assertEqual(names, ["inspecao.csv", "inspecao.gpkg"])

    def test_keys_search_advance_and_undo(self):
        self.start()
        self.canvas.setFocus()
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.assertEqual(self.ctrl.campaign.progress(), (1, 10))
        self.ctrl.dispatch("search", 1)
        self.assertTrue(self.ctrl.campaign.paused)
        self.ctrl.dispatch("return")
        self.assertEqual(self.ctrl.campaign.current["block"], "2")
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.ctrl.campaign.progress(), (0, 10))
        for _ in range(5):
            QTest.keyClick(self.canvas, Qt.Key.Key_2)
        self.assertEqual(self.ctrl.campaign.progress(), (5, 10))
        self.assertTrue(self.ctrl.campaign.paused)
        self.assertEqual(self.ctrl.campaign.source_id, "b")
        self.ctrl.dispatch("pause")
        self.ctrl.dispatch("classify", "3")
        self.ctrl.open_campaign(self.path)
        self.assertEqual(self.ctrl.campaign.progress(), (6, 10))
        self.assertEqual(self.ctrl.campaign.current["block"], "2")

    def test_earth_and_comparison(self):
        self.start()
        before = self.ctrl.campaign.current
        self.ctrl.dispatch("compare", True)
        self.assertEqual(self.ctrl.view.showing, "b")
        self.ctrl.dispatch("classify", "1")
        self.assertEqual(self.ctrl.campaign.progress(), (0, 10))
        self.ctrl.dispatch("compare", False)
        self.assertEqual(self.ctrl.view.showing, "a")
        with patch.object(
            sys.modules[type(self.ctrl).__module__].QDesktopServices, "openUrl", return_value=True
        ) as browser:
            self.ctrl.dispatch("earth")
            self.assertTrue(
                browser.call_args.args[0].toString().startswith("https://earth.google.com/web/@45.")
            )
        self.assertEqual(before, self.ctrl.campaign.current)

    def test_async_close_keeps_complete_campaign(self):
        self.ctrl.submit("FGI", create_campaign, (self.path, self.config), self.ctrl.open_campaign)
        self.dock.hide()
        self.wait_job()
        self.assertTrue(Path(self.path).exists())
        self.assertFalse(self.canvas.layers())
        self.plugin.run()
        APP.processEvents()
        self.assertEqual(self.ctrl.campaign.progress(), (0, 10))

    def test_review_uses_sample_and_source_and_returns_to_origin(self):
        self.start()
        self.dock.review.setChecked(True)
        self.ctrl.dispatch("classify", "1")
        previous = self.ctrl.campaign.current
        flagged = self.ctrl.campaign.review("flagged")
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["code"], "1")
        self.assertEqual(len(self.ctrl.campaign.review("pending")), 9)
        self.ctrl.dispatch("visit", flagged[0])
        self.assertTrue(self.ctrl.campaign.searching)
        self.assertEqual(self.ctrl.campaign.current["block"], "1")
        self.assertTrue(self.dock.review.isChecked())
        self.ctrl.dispatch("return")
        self.assertEqual(self.ctrl.campaign.current, previous)

    def test_unsaved_dates_and_comments_survive_search(self):
        self.start()
        self.dock.set_date("2020-05-11")
        self.dock.comment.setText("Cobertura parcial")
        self.ctrl.dispatch("search", 2)
        self.assertEqual(self.dock.metadata()["comment"], "")
        self.ctrl.dispatch("return")
        self.assertEqual(self.dock.metadata()["date"], "2020-05-11")
        self.assertEqual(self.dock.metadata()["comment"], "Cobertura parcial")
        self.ctrl.dispatch("classify", "2")
        self.ctrl.dispatch("undo")
        self.assertTrue(self.dock.metadata()["unknown_date"])

    def test_comparison_with_third_source(self):
        self.config["sources"].append(dict(id="c", name="c", kind="project", uri="", required=False))
        self.start()
        self.dock.reference.setCurrentIndex(self.dock.reference.findData("c"))
        self.ctrl.dispatch("compare", True)
        self.assertEqual(self.ctrl.view.showing, "c")
        self.ctrl.dispatch("compare", False)
        self.assertEqual(self.ctrl.view.showing, "a")
        self.assertEqual(self.ctrl.campaign.progress(), (0, 10))

    def test_synchronized_comparison_does_not_move_original_map(self):
        from qgis.core import QgsPointXY

        from src.comparison import ComparisonDialog

        self.start()
        before = self.canvas.center()
        dialog = ComparisonDialog(self.dock, self.ctrl.view, "b", [[], []])
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.stop)
        dialog.show()
        APP.processEvents()
        left, right = dialog.maps
        left.setCenter(QgsPointXY(-5421010, -1813050))
        self.assertAlmostEqual(left.center().x(), right.center().x(), places=3)
        right.zoomScale(12000)
        self.assertAlmostEqual(left.scale(), right.scale(), delta=5)
        self.assertEqual(before, self.canvas.center())

    def test_points_coordinates_and_persistence(self):
        from qgis.core import QgsPointXY

        self.config.update(mode="points", method="manual")
        self.start()
        self.ctrl.dispatch("draw")
        self.ctrl.dispatch("map", ("point", [QgsPointXY(0, 0)]))
        self.assertEqual(self.ctrl.view.coordinates(), (0, 0))
        self.ctrl.dispatch("classify", "1")
        self.ctrl.open_campaign(self.path)
        self.assertEqual(self.ctrl.campaign.progress(), (1, 2))
        self.assertEqual(self.ctrl.view.source_id, "b")
        self.assertTrue(self.ctrl.campaign.paused)

    def test_raster_click_segment_split_merge_and_export(self):
        from osgeo import gdal, osr
        from qgis.core import QgsPointXY

        from src.jobs import export_results
        from src.mapview import geometry

        raster = str(self.root / "area.tif")
        ds = gdal.GetDriverByName("GTiff").Create(raster, 10, 10, 1, gdal.GDT_Byte)
        ref = osr.SpatialReference()
        ref.ImportFromEPSG(3857)
        ds.SetProjection(ref.ExportToWkt())
        ds.SetGeoTransform((0, 1, 0, 10, 0, -1))
        ds.GetRasterBand(1).WriteRaster(0, 0, 10, 10, bytes([3, 3, 3, 3, 3, 4, 4, 4, 4, 4] * 10))
        ds = None
        self.config.update(
            mode="areas",
            method="segment",
            input=raster,
            sources=[dict(id="local", name="Raster", kind="raster", uri=raster, required=True)],
        )
        self.start()
        self.ctrl.dispatch("segment", {"tolerance": 0, "min_size": 1})
        self.ctrl.dispatch("map", ("segment", [QgsPointXY(2, 4)]))
        self.wait_job()
        c = self.ctrl.campaign
        self.assertIsNone(self.ctrl.job)
        self.assertEqual(c.progress(), (0, 1), self.iface.messageBar.return_value.mock_calls)
        self.assertAlmostEqual(geometry(c.current["wkb"]).area(), 50)
        self.assertTrue(self.dock.refine.isEnabled())
        self.ctrl.dispatch("refine", {"tolerance": 1, "min_size": 1})
        self.wait_job()
        self.assertEqual(c.progress(), (0, 1))
        self.assertAlmostEqual(geometry(c.current["wkb"]).area(), 100)
        self.ctrl.dispatch("undo")
        self.assertAlmostEqual(geometry(c.current["wkb"]).area(), 50)
        self.ctrl.dispatch("map", ("split", [QgsPointXY(-1, 5), QgsPointXY(6, 5)]))
        self.assertEqual(c.progress(), (0, 2))
        other = next(row for row in c.samples("1") if row["id"] != c.current["id"])
        self.ctrl.dispatch("map", ("merge", [geometry(other["wkb"]).centroid().asPoint()]))
        self.assertEqual(c.progress(), (0, 1))
        self.ctrl.dispatch("classify", "2")
        self.assertEqual(c.progress(), (1, 1))
        files = export_results(
            self.path,
            dict(directory=str(self.root), per_source=True, geotiff=True, csv=True),
            lambda: False,
        )
        self.assertEqual({Path(f).suffix for f in files}, {".gpkg", ".tif", ".csv"})
        out = gdal.Open(next(f for f in files if f.endswith(".tif")))
        self.assertEqual(out.GetRasterBand(1).ComputeRasterMinMax(), (2, 2))
        self.assertEqual((out.RasterXSize, out.RasterYSize), (5, 10))

    def test_provider_decodes_public_xyz_without_changing_query(self):
        from qgis.core import QgsProviderRegistry, QgsRasterLayer

        from src.providers import ESRI, GOOGLE, layer_spec

        for source in (GOOGLE, ESRI, dict(kind="wayback", uri="12718")):
            provider, url = layer_spec(source)
            layer = QgsRasterLayer(url, "FGI", provider)
            self.assertTrue(layer.isValid())
            parsed = QgsProviderRegistry.instance().decodeUri(provider, layer.source())
            self.assertEqual(parsed["type"], "xyz")
            if source["kind"] == "xyz":
                self.assertEqual(parsed["url"], source["uri"])

    def test_review_pagination_crosses_tiles_and_sources_and_resets_on_filter_change(self):
        from src.dialogs import ReviewDialog

        tiles = self.root / "tiles.gpkg"
        input_tiles(tiles, size=100)
        self.config.update(method="tiles", cell_size=10, input=str(tiles), input_layer="tiles")
        self.start()
        campaign = self.ctrl.campaign
        campaign.paint("1", {"review": True}, [0], "ids")
        dialog = ReviewDialog(self.dock, campaign)
        self.addCleanup(dialog.deleteLater)
        pages = []
        while True:
            pages.append([(r["id"], r["source"]) for r in dialog.records[: dialog.rows.rowCount()]])
            if not dialog.next.isEnabled():
                break
            self.assertLess(len(pages), 4)
            dialog.next.click()
        self.assertEqual(list(map(len, pages)), [100, 100, 100, 99])
        self.assertEqual(len({key for page in pages for key in page}), 399)
        self.assertEqual(pages[0][-1], ("13:1", "b"))
        self.assertEqual(pages[-1][-1], ("364:100", "b"))
        dialog.previous.click()
        self.assertEqual(dialog.records[0]["id"], "364:2")
        dialog.filter.setCurrentIndex(dialog.filter.findData("flagged"))
        self.assertFalse(dialog.previous.isEnabled())
        self.assertFalse(dialog.next.isEnabled())
        self.assertEqual(dialog.rows.rowCount(), 1)
        dialog.accept()
        self.assertEqual((dialog.selection["id"], dialog.selection["source"]), ("13:1", "a"))

    def test_review_dialog_displays_records(self):
        from src.dialogs import ReviewDialog

        self.start()
        dialog = ReviewDialog(self.dock, self.ctrl.campaign)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.rows.rowCount(), 10)
        dialog.accept()
        self.assertEqual(dialog.selection["id"], self.ctrl.campaign.current["id"])

    def test_move_vertex_rejects_overlap_and_preserves_undo(self):
        from qgis.core import QgsPointXY

        from src.mapview import geometry

        self.config.update(mode="areas", method="import")
        self.start()
        c = self.ctrl.campaign
        polygon = [QgsPointXY(x, y) for x, y in [(0, 0), (10, 0), (10, 10), (0, 10)]]
        self.ctrl.dispatch("map", ("draw", polygon))
        before = c.current
        count = c.progress()
        self.ctrl.dispatch("map", ("draw", polygon))
        translate = importlib.import_module(f"{ROOT.name}.src.i18n").tr
        self.assertEqual(
            translate("Há sobreposição com outra área. Revise a geometria ou a tolerância."),
            self.iface.messageBar.return_value.pushMessage.call_args.args[1],
        )
        self.assertEqual(c.progress(), count)
        self.ctrl.dispatch("map", ("reshape", [QgsPointXY(10, 10), QgsPointXY(10, 12)]))
        self.assertAlmostEqual(geometry(c.current["wkb"]).area(), 110)
        self.ctrl.dispatch("undo")
        self.assertEqual(c.current, before)

    def test_cancelled_job_unload_ignores_stale_callback(self):
        done = Mock()
        self.ctrl.submit("FGI", create_campaign, (self.path, self.config), done)
        self.plugin.unload()
        from qgis.core import QgsApplication

        tasks = QgsApplication.taskManager()
        loop = QEventLoop()
        tasks.allTasksFinished.connect(loop.quit)
        QTimer.singleShot(5000, loop.quit)
        if tasks.countActiveTasks():
            loop.exec()
        APP.processEvents()
        self.assertEqual(tasks.countActiveTasks(), 0)
        self.assertIsNone(self.ctrl.job)
        done.assert_not_called()
        self.assertFalse(self.canvas.layers())

    def test_wayback_lookup_distinguishes_capture_and_release_and_resets_on_unload(self):
        self.canvas.setRenderFlag(False)
        self.config["sources"][0].update(kind="wayback", uri="42")
        self.start()
        module = sys.modules[type(self.ctrl).__module__]
        layer = "https://metadata.maptiles.arcgis.com/arcgis/rest/services/Imagery/MapServer"
        catalog = {"42": {"itemTitle": "Wayback 2023-12-07", "metadataLayerUrl": layer}}
        with patch.object(module.jobs, "JsonRequest") as request:
            self.ctrl.dispatch("date_lookup")
            self.assertEqual(request.call_args.args[0], module.providers.CATALOG_URL)
            self.assertFalse(self.dock.surface.isEnabled())
            self.ctrl.dispatch("next")
            self.assertEqual(self.ctrl.campaign.current["block"], "1")
            request.call_args.args[1](catalog, None)
            url, finish = request.call_args.args
            self.assertTrue(url.startswith(layer + "/"))
            self.assertIn("/query?", url)
            finish({"features": [{"attributes": {"SRC_DATE": 20221013, "SRC_DESC": "GE01"}}]}, None)
            self.assertTrue(self.dock.surface.isEnabled())
            self.ctrl.dispatch("classify", "1")
            recorded = self.ctrl.campaign.review("classified")[0]
            meta = self.ctrl.campaign.observation(recorded["id"], "a")["metadata"]
            self.assertEqual(meta["date"], "2022-10-13")
            self.assertEqual(meta["publication"], "2023-12-07")
            self.assertEqual(meta["sensor"], "GE01")
            self.ctrl.dispatch("date_lookup")
            self.assertEqual(request.call_count, 3)
            self.plugin.unload()
            request.return_value.cancel.assert_called_once()

    def test_preferences_favorites_and_custom_keyboard_persist_after_reopen(self):
        self.start()
        module = sys.modules[type(self.ctrl).__module__]
        self.ctrl.dispatch("favorite", "3")
        self.ctrl.dispatch("favorite", "1")
        self.ctrl.dispatch("favorite", "3")

        def confirm(dialog):
            dialog.advance.setChecked(False)
            dialog.theme.setCurrentIndex(dialog.theme.findData("dark"))
            dialog.table.item(0, 3).setText("F")
            dialog.accept()
            return dialog.result()

        with patch.object(module.PreferencesDialog, "exec", confirm):
            self.ctrl.dispatch("preferences")
        self.ctrl.open_campaign(self.path)
        c = self.ctrl.campaign
        self.assertEqual(c.preferences["favorites"], ["1"])
        self.assertEqual(self.dock.surface.property("fgiTheme"), "dark")
        before = c.current
        QTest.keyClick(self.canvas, Qt.Key.Key_1)
        self.assertEqual(c.progress(), (0, 10))
        QTest.keyClick(self.canvas, Qt.Key.Key_F)
        self.assertEqual(c.observation(before["id"], "a")["code"], "1")
        self.assertEqual(c.current, before)
        self.ctrl.dispatch("advance", True)
        QTest.keyClick(self.canvas, Qt.Key.Key_2)
        self.assertNotEqual(c.current, before)

    def test_lookup_attaches_capture_metadata_and_manual_change_clears_sensor(self):
        from src.providers import ESRI

        self.canvas.setRenderFlag(False)
        self.config["sources"][0] = dict(ESRI, id="a")
        self.start()
        self.assertIn(self.ctrl.view.rasters["a"], self.canvas.layers())

        def get(url, callback):
            self.assertIn("/query?", url)
            callback({"features": [{"attributes": {"SRC_DATE": 20200111, "SRC_DESC": "Sensor A"}}]})

        self.ctrl._fetch = get
        self.ctrl.dispatch("date_lookup")
        c = self.ctrl.campaign
        self.ctrl.dispatch("pause")
        self.ctrl.dispatch("classify", "2")
        self.assertEqual(c.observation(c.current["id"], "a")["metadata"]["sensor"], "Sensor A")
        self.dock.set_date("2021-01-11")
        self.ctrl.dispatch("classify", "1")
        self.assertNotIn("sensor", c.observation(c.current["id"], "a")["metadata"])

    def test_about_and_toolbar_share_the_installed_metadata(self):
        import configparser

        from qgis.PyQt.QtWidgets import QLabel

        from src.dialogs import AboutDialog

        config = configparser.ConfigParser(interpolation=None)
        config.read(ROOT / "metadata.txt", encoding="utf-8")
        info = config["general"]
        dialog = AboutDialog(self.dock)
        self.addCleanup(dialog.deleteLater)
        labels = " ".join(item.text() for item in dialog.findChildren(QLabel))
        for field in ("description[pt]", "version", "author", "email"):
            self.assertIn(info[field], labels)
        self.assertIn("Fast Grid Inspection", labels)
        self.assertNotIn("Experimental", labels)
        self.assertEqual(self.plugin.menu, info["name"])
        self.assertEqual(self.plugin.action.toolTip(), info["name"])
        expected = self.plugin.action.icon().pixmap(32, 32).toImage()
        self.assertFalse(expected.isNull())
        for widget in (self.dock, dialog):
            self.assertEqual(widget.windowIcon().pixmap(32, 32).toImage(), expected)

    def test_about_credits_lapig_projects_without_opaque_logos(self):
        from qgis.PyQt.QtWidgets import QLabel

        from src.dialogs import AboutDialog

        for theme in ("light", "dark"):
            self.dock.setProperty("fgiTheme", theme)
            dialog = AboutDialog(self.dock)
            self.addCleanup(dialog.deleteLater)
            labels = dialog.findChildren(QLabel)
            credits = " ".join(label.text() for label in labels)
            self.assertIn("LAPIG/UFG", credits)
            self.assertIn("Global Pasture Watch", credits)
            self.assertIn("em parceria com o WRI", credits)
            self.assertIn("Atlas dos Remanescentes de Vegetação do Estado de Goiás", credits)
            marks = [label for label in labels if label.accessibleName()]
            self.assertEqual(len(marks), 4)
            for mark in marks:
                self.assertFalse(mark.pixmap().isNull())
                self.assertTrue(mark.pixmap().hasAlphaChannel())
                self.assertNotIn("background-color: white", mark.parentWidget().styleSheet())
