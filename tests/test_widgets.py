import unittest
from tempfile import TemporaryDirectory

from qgis.PyQt.QtCore import QEvent, Qt
from qgis.PyQt.QtGui import QKeyEvent
from qgis.PyQt.QtWidgets import QApplication
from qgis.testing import start_app

from src.dialogs import CreationDialog, ExportDialog, PreferencesDialog
from src.providers import default_config
from src.widgets import InspectionDock

APP = start_app()


def key(code, text="", modifiers=Qt.KeyboardModifier.NoModifier, event=QEvent.Type.KeyPress):
    return QKeyEvent(event, code, modifiers, text)


class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.config = default_config()
        self.config["interpreter"] = "Maria"
        self.config["classes"][0].update(name="Vegetação", opacity=92, selected=True)
        self.config["classes"][1].update(shortcut="F")
        self.preferences = {"favorites": ["2", "1"], "theme": "dark", "advance": False}
        self.current = {"id": "0:12", "block": "0", "source": "esri"}
        self.actions = []
        self.dock = InspectionDock(None)
        self.addCleanup(self.dock.deleteLater)
        self.addCleanup(self.dock.close)
        self.dock.action.connect(lambda name, payload: self.actions.append((name, payload)))
        self.dock.configure(self.config, self.preferences)
        self.dock.refresh(self.current, None, (3, 5), False, False)

    def test_recent_paths_and_navigation(self):
        self.dock.set_recent(["a.fgi", "b.fgi"])
        self.dock.set_recent(["x & y.fgi"])
        self.assertEqual(len(self.dock.recent.actions()), 1)
        self.dock.recent.actions()[0].trigger()
        self.dock.fid.setText("0")
        QApplication.sendEvent(self.dock.fid, key(Qt.Key.Key_Return, "\r"))
        self.dock.refresh(self.current, None, (3, 5), True, True)
        self.dock.restore.click()
        self.dock.prev_block.click()
        self.dock.advance.click()
        self.assertEqual(
            self.actions,
            [
                ("recent", "x & y.fgi"),
                ("search", 0),
                ("return", None),
                ("previous_block", None),
                ("advance", True),
            ],
        )

    def test_filtered_classes_and_shortcuts(self):
        self.dock.search.setText("vegetacao")
        self.assertFalse(self.dock._entries["1"].isHidden())
        self.assertTrue(self.dock._entries["2"].isHidden())
        QApplication.sendEvent(self.dock.search, key(Qt.Key.Key_Return))
        self.dock.classes.itemClicked.emit(self.dock._entries["3"], 2)
        self.assertTrue(self.dock.handle_key(key(Qt.Key.Key_F, "f")))
        self.assertTrue(self.dock.handle_key(key(Qt.Key.Key_F, "f", Qt.KeyboardModifier.ControlModifier)))
        self.assertFalse(self.dock.handle_key(key(Qt.Key.Key_F, "f", Qt.KeyboardModifier.AltModifier)))
        self.dock.set_busy(True)
        self.assertFalse(self.dock.handle_key(key(Qt.Key.Key_1, "1")))
        self.assertEqual(self.actions, [("classify", "1"), ("favorite", "3"), ("classify", "2")])

    def test_shortcuts_do_not_classify_text_input(self):
        self.dock.show()
        APP.processEvents()
        self.dock.comment.setFocus()
        QApplication.sendEvent(self.dock.comment, key(Qt.Key.Key_F, "f"))
        QApplication.sendEvent(self.dock.comment, key(Qt.Key.Key_Return, "\r"))
        QApplication.sendEvent(self.dock.comment, key(Qt.Key.Key_Enter, "\r", Qt.KeyboardModifier.KeypadModifier))
        self.assertEqual(self.dock.comment.text(), "f")
        self.assertEqual(self.actions, [])
        self.assertTrue(self.dock.handle_key(key(Qt.Key.Key_Return)))
        self.assertEqual(self.actions, [("next", None)])

    def test_capture_and_unsaved_comment_survive_preference_changes(self):
        self.dock.set_date("2021-12-15")
        self.dock.comment.setText("Campo")
        self.dock.same_image.setChecked(True)
        self.dock.configure(self.config, dict(self.preferences, theme="light"))
        self.dock.refresh(self.current, None, (3, 5), True, False)
        self.assertEqual(
            self.dock.metadata(),
            {
                "date": "2021-12-15",
                "comment": "Campo",
                "same_image": True,
                "unknown_date": False,
            },
        )
        self.dock.refresh(dict(self.current, source="google"), None, (3, 5), True, False)
        self.assertTrue(self.dock.metadata()["unknown_date"])
        self.assertEqual(self.dock.metadata()["comment"], "")
        self.dock.set_date("2025-02-29")
        self.assertEqual(self.dock.metadata()["date"], "")

    def test_empty_campaign_allows_geometry_without_classification(self):
        self.config = dict(self.config, mode="areas", method="segment")
        self.dock.configure(self.config, self.preferences)
        self.dock.refresh(None, None, (0, 0), False, False)
        self.dock.draw.click()
        self.assertFalse(self.dock.handle_key(key(Qt.Key.Key_F, "f")))
        self.assertFalse(self.dock.split.isEnabled())
        self.assertEqual(self.actions, [("draw", None)])

    def test_comparison_and_cancel(self):
        self.dock.handle_key(key(Qt.Key.Key_Space))
        self.dock.handle_key(key(Qt.Key.Key_Space, event=QEvent.Type.KeyRelease))
        self.dock.compare.pressed.emit()
        self.dock.set_busy(True)
        self.dock.compare.released.emit()
        self.assertEqual(self.actions, [("compare", True), ("compare", False)] * 2)

    def test_preferences_enforce_unique_shortcuts_and_order(self):
        dialog = PreferencesDialog(self.dock, self.config, self.preferences)
        dialog.table.setCurrentCell(1, 1)
        dialog.table.move_row(-1)
        dialog.table.item(0, 3).setText("f")
        dialog.accept()
        self.assertIn("atribuída", dialog.error.text())
        dialog.table.item(0, 3).setText("G")
        dialog.accept()
        self.assertIn("Google Earth", dialog.error.text())
        dialog.table.item(0, 3).setText("v")
        dialog.accept()
        self.assertEqual(dialog.preferences["shortcuts"]["1"], "V")
        self.assertEqual(dialog.preferences["favorites"], ["1", "2"])
        self.assertEqual(self.preferences["favorites"], ["2", "1"])

    def test_creation_retains_class_metadata_and_reorders_sources(self):
        dialog = CreationDialog(self.dock, self.config)
        dialog.set_catalog({"42": "2025-04-01", "40": "2024-12-30"})
        dialog.add_release.click()
        dialog.sources.move_row(-1)
        dialog.crs.setText("31982")
        dialog.classes.item(1, 4).setText("1")
        dialog.accept()
        self.assertIn("atribuída", dialog.error.text())
        dialog.classes.item(1, 4).setText("f")
        dialog.accept()
        self.assertEqual(dialog.config["crs"], "EPSG:31982")
        self.assertEqual(dialog.config["sources"][1]["uri"], "42")
        self.assertEqual(dialog.config["sources"][1]["kind"], "wayback")
        self.assertEqual(dialog.config["sources"][2]["id"], "google")
        self.assertEqual(dialog.config["classes"][0]["opacity"], 92)
        self.assertTrue(dialog.config["classes"][0]["selected"])
        self.assertEqual(len(self.config["sources"]), 2)

    def test_wayback_publication_survives_offline_import_only_for_the_same_release(self):
        self.config["sources"][0].update(kind="wayback", uri="42", publication="2024-02-01")
        for release, expected in (("42", "2024-02-01"), ("43", None)):
            with self.subTest(release=release):
                dialog = CreationDialog(self.dock, self.config)
                dialog.sources.item(0, 2).setText(release)
                dialog.accept()
                self.assertTrue(dialog.result(), dialog.error.text())
                self.assertEqual(dialog.config["sources"][0].get("publication"), expected)

    def test_invalid_sources_and_classes_keep_dialog_open(self):
        dialog = CreationDialog(self.dock, self.config)
        for row in range(dialog.sources.rowCount()):
            dialog.sources.item(row, 3).setCheckState(Qt.CheckState.Unchecked)
        dialog.accept()
        self.assertEqual(dialog.tabs.currentIndex(), 1)
        self.assertIn("obrigatória", dialog.error.text())
        dialog.sources.item(0, 3).setCheckState(Qt.CheckState.Checked)
        for column, invalid, message in ((0, "2", "código"), (2, "#xyz", "cor"), (3, "256", "opacidade")):
            cell = dialog.classes.item(0, column)
            old = cell.text()
            cell.setText(invalid)
            dialog.accept()
            self.assertEqual(dialog.tabs.currentIndex(), 2)
            self.assertIn(message, dialog.error.text())
            cell.setText(old)
        self.assertEqual(dialog.result(), 0)

    def test_sampling_changes_and_raster_reference(self):
        dialog = CreationDialog(self.dock, self.config)
        dialog.mode.setCurrentIndex(dialog.mode.findData("points"))
        self.assertFalse(dialog.count.isHidden())
        self.assertTrue(dialog.cell_size.isHidden())
        dialog.method.setCurrentIndex(dialog.method.findData("grid"))
        self.assertTrue(dialog.count.isHidden())
        self.assertFalse(dialog.cell_size.isHidden())
        dialog.mode.setCurrentIndex(dialog.mode.findData("areas"))
        dialog.input.setText("area.tif")
        dialog.accept()
        raster = dialog.config["sources"][-1]
        self.assertEqual(raster["kind"], "raster")
        self.assertEqual(raster["uri"], "area.tif")
        self.assertFalse(raster["required"])
        self.assertEqual(dialog.config["crs"], "")

    def test_export_validates_directory(self):
        dialog = ExportDialog(self.dock)
        dialog.accept()
        self.assertFalse(dialog.options)
        with TemporaryDirectory() as directory:
            dialog.delivery.setCurrentIndex(2)
            dialog.csv.setChecked(True)
            dialog.directory.setText(directory)
            dialog.accept()
            self.assertEqual(
                dialog.options,
                {
                    "directory": directory,
                    "per_source": False,
                    "csv": True,
                    "geotiff": False,
                    "archive": False,
                },
            )
