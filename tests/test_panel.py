import ast
import json
import tempfile
import unittest
from pathlib import Path
from string import Formatter
from unittest.mock import patch

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QDate, QEvent, QPoint, Qt
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QGraphicsDropShadowEffect,
    QMainWindow,
    QPushButton,
    QStyle,
    QStyleOptionSpinBox,
    QToolButton,
    QWidget,
)
from qgis.testing import start_app
from test_tiles import input_tiles

from src.dialogs import (
    AboutDialog,
    CreationDialog,
    ExportDialog,
    ImportDialog,
    PreferencesDialog,
    WhatsNewDialog,
)
from src.i18n import display_date, set_language, tr
from src.metadata import INFO, ROOT
from src.providers import default_config
from src.widgets import InspectionDock

APP = start_app()


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(set_language, "pt_BR")
        self.config = dict(default_config(), method="grid")
        self.config.update(name="Grade · Demonstração", interpreter="Maria")
        self.current = {"id": "1:2", "block": "1", "source": "esri"}
        self.events = []
        self.window = QMainWindow()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def open_panel(self, width=440, theme="light"):
        dock = InspectionDock(self.window)
        self.window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.action.connect(lambda action, value: self.events.append((action, value)))
        dock.configure(self.config, {"favorites": ["2"], "theme": theme})
        dock.refresh(self.current, None, (1, 24), False, False)
        self.window.resize(width, 480)
        self.window.show()
        self.window.activateWindow()
        APP.processEvents()
        return dock

    def test_alignment_and_frameless_fields_survive_theme_changes(self):
        dock = self.open_panel(328)
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                dock.configure(self.config, {"theme": theme})
                dock.block.setChecked(True)
                APP.processEvents()
                self.assertEqual(dock.classes.frameWidth(), 0)
                self.assertEqual(dock.classes.viewport().x(), 0)
                self.assertEqual(dock.classes.viewport().y(), 0)
                self.assertEqual(dock.scroll.frameWidth(), 0)
                for child in (dock.title, dock.source, dock.classes, dock.search, dock.advance):
                    self.assertEqual(child.x(), dock.bar.layout().contentsMargins().left())
                for child in (dock.source, dock.search, dock.fid, dock.date, dock.tolerance):
                    self.assertFalse(child.hasFrame())
                shadow = dock.classes.graphicsEffect()
                self.assertIsInstance(shadow, QGraphicsDropShadowEffect)
                self.assertGreater(shadow.yOffset(), 0)
                self.assertEqual(shadow.xOffset(), 0)
                self.assertLess(shadow.color().alpha(), 40)

    def test_map_edge_uses_only_the_native_resize_area(self):
        center = QWidget()
        self.window.setCentralWidget(center)
        sheet = self.window.styleSheet()
        dock = self.open_panel(980)
        for theme, width in (("dark", 320), ("light", 440)):
            with self.subTest(theme=theme):
                dock.configure(self.config, {"theme": theme})
                self.window.resizeDocks([dock], [width], Qt.Orientation.Horizontal)
                APP.processEvents()
                gap = dock.x() - center.geometry().right() - 1
                self.assertGreater(gap, 0)
                self.assertEqual(dock.bar.layout().contentsMargins().left(), 0)
                for control in (dock.title, dock.source, dock.search, dock.classes, dock.advance):
                    self.assertEqual(control.mapTo(self.window, QPoint()).x(), dock.x())
                image = self.window.grab().toImage()
                scale = image.devicePixelRatio()
                for control in (dock.bar, dock.surface, dock.footer):
                    y = control.mapTo(self.window, QPoint(0, 2)).y()
                    reference = image.pixelColor(round(dock.x() * scale), round(y * scale))
                    for x in range(dock.x() - gap, dock.x()):
                        self.assertIsNone(self.window.childAt(x, y))
                        self.assertEqual(image.pixelColor(round(x * scale), round(y * scale)), reference)
                self.assertEqual(self.window.styleSheet(), sheet)

    def test_map_edge_follows_the_dock_and_releases_the_window(self):
        center = QWidget()
        self.window.setCentralWidget(center)
        dock = self.open_panel(1024)
        edge = dock.edge
        dock.setFloating(True)
        APP.processEvents()
        self.assertFalse(edge.isVisible())
        margins = dock.inspection.layout().contentsMargins()
        self.assertGreater(margins.left(), 0)
        self.assertEqual(margins.left(), margins.right())
        dock.setFloating(False)
        self.window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        APP.processEvents()
        self.assertTrue(edge.isVisible())
        self.assertEqual(edge.x(), dock.geometry().right() + 1)
        self.assertEqual(edge.geometry().right() + 1, center.x())
        self.assertEqual(dock.inspection.layout().contentsMargins().right(), 0)
        other = QDockWidget(self.window)
        other.setWidget(QWidget())
        self.window.splitDockWidget(dock, other, Qt.Orientation.Horizontal)
        other.show()
        APP.processEvents()
        self.assertFalse(edge.isVisible())
        other.hide()
        APP.processEvents()
        self.assertTrue(edge.isVisible())
        dock.close()
        APP.processEvents()
        self.assertFalse(edge.isVisible())
        dock.show()
        APP.processEvents()
        self.assertTrue(edge.isVisible())
        self.window.removeDockWidget(dock)
        dock.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.window.resize(800, 500)
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(self.window.findChildren(type(edge)))

    def test_map_edge_handles_resize_before_dock_destruction_notification(self):
        center = QWidget()
        self.window.setCentralWidget(center)
        dock = self.open_panel(1024)
        edge = dock.edge
        dock.destroyed.disconnect(edge.detach)
        sip.delete(dock)
        self.assertTrue(sip.isdeleted(dock))
        APP.sendEvent(center, QEvent(QEvent.Type.StyleChange))
        self.assertIsNone(edge.dock)
        self.assertTrue(edge.isHidden())
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(edge))
        self.window.resize(890, 500)
        APP.processEvents()

    def test_dialog_tables_have_no_perimeter_or_grid(self):
        dock = self.open_panel()
        for theme in ("light", "dark"):
            dock.configure(self.config, {"theme": theme})
            preferences = PreferencesDialog(dock, self.config, {"theme": theme})
            creation = CreationDialog(dock, self.config)
            for dialog, table, tab in (
                (preferences, preferences.table, None),
                (creation, creation.sources, 1),
                (creation, creation.classes, 2),
            ):
                if tab is not None:
                    dialog.tabs.setCurrentIndex(tab)
                dialog.show()
                APP.processEvents()
                self.assertEqual(table.frameWidth(), 0)
                self.assertEqual(table.horizontalHeader().y(), 0)
                self.assertEqual(table.viewport().x(), 0)
                self.assertFalse(table.showGrid())
                self.assertIsInstance(table.graphicsEffect(), QGraphicsDropShadowEffect)
                dialog.close()
            preferences.deleteLater()
            creation.deleteLater()

    def test_focus_on_classes_with_optional_sections_closed(self):
        dock = self.open_panel()
        for section in (dock.finder, dock.details, dock.tools, dock.comparison):
            self.assertFalse(section.isVisible())
        self.assertTrue(dock.footer.isVisible())
        self.assertTrue(dock.classes.isVisible())
        self.assertLess(dock.classes.header().visualIndex(1), dock.classes.header().visualIndex(0))
        self.assertEqual(dock.campaign_name.text(), self.config["name"])
        self.assertTrue(dock.classes.topLevelItem(0).text(0).startswith("Favoritas"))
        for button in dock.findChildren(QPushButton):
            if not button.text():
                self.assertFalse(button.icon().isNull())
                self.assertTrue(button.accessibleName())

    def test_keyboard_find_block_and_dismiss(self):
        dock = self.open_panel()
        QTest.keyClick(dock.surface, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        APP.processEvents()
        self.assertTrue(dock.finder.isVisible())
        self.assertTrue(dock.fid.hasFocus())
        QTest.keyClick(dock.fid, Qt.Key.Key_Escape)
        self.assertFalse(dock.finder.isVisible())
        dock.block.click()
        QTest.keyClicks(dock.fid, "31")
        QTest.keyClick(dock.fid, Qt.Key.Key_Return)
        self.assertFalse(dock.finder.isVisible())
        self.assertEqual(self.events, [("search", 31)])

    def test_keyboard_filter_empty_and_favorite(self):
        dock = self.open_panel()
        dock.search.setText("inexistente")
        self.assertTrue(dock.empty.isVisible())
        QTest.keyClick(dock.search, Qt.Key.Key_Return)
        self.assertEqual(self.events, [])
        dock.search.setText("cultivada")
        QTest.keyClick(dock.search, Qt.Key.Key_Down)
        QTest.keyClick(dock.classes, Qt.Key.Key_Asterisk)
        self.assertEqual(self.events, [("favorite", "1")])
        QTest.keyClick(dock.classes, Qt.Key.Key_Return)
        self.assertEqual(self.events[-1], ("classify", "1"))
        self.assertTrue(dock.search.hint.isVisible())

    def test_details_do_not_discard_unsaved_changes(self):
        dock = self.open_panel()
        dock.details_toggle.click()
        dock.set_date("2025-05-04")
        dock.comment.setText("Controle")
        dock.review.click()
        dock.details_toggle.click()
        self.assertIn("04/05/2025", dock.summary.text())
        self.assertIn("Revisar", dock.summary.text())
        self.assertEqual(dock.metadata()["comment"], "Controle")
        self.assertEqual(dock.metadata()["date"], "2025-05-04")
        self.assertTrue(dock.metadata()["review"])

    def test_capture_date_popup_keyboard_and_unknown_state(self):
        dock = self.open_panel(320)
        dock.details_toggle.click()
        for theme in ("light", "dark"):
            dock.configure(self.config, {"theme": theme})
            dock.set_date("")
            APP.processEvents()
            self.assertFalse(dock.date.isEnabled())
            self.assertEqual(dock.date.text(), "dd/mm/aaaa")
            self.assertEqual(dock.metadata()["date"], "")
            QTest.keyClick(dock.unknown, Qt.Key.Key_Space)
            self.assertTrue(dock.date.isEnabled())
            dock.date.setDate(QDate(2024, 2, 28))
            self.assertEqual(dock.scroll.horizontalScrollBar().maximum(), 0)
            calendar = dock.date.calendarWidget()
            QTest.mouseClick(
                dock.date, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                QPoint(dock.date.width() - 14, dock.date.height() // 2),
            )
            APP.processEvents()
            self.assertTrue(calendar.isVisible())
            header = calendar.headerTextFormat()
            self.assertEqual(header.background().color().lightness() < 128, theme == "dark")
            month = calendar.findChild(QToolButton, "qt_calendar_monthbutton")
            self.assertFalse(month.icon().isNull())
            days = calendar.findChild(QAbstractItemView)
            QTest.keyClick(days, Qt.Key.Key_Right)
            QTest.keyClick(days, Qt.Key.Key_Return)
            APP.processEvents()
            self.assertFalse(calendar.isVisible())
            self.assertEqual(dock.metadata()["date"], "2024-02-29")

    def test_search_clear_and_source_popup_keep_keyboard_navigation(self):
        dock = self.open_panel()
        for theme in ("light", "dark"):
            dock.configure(self.config, {"theme": theme})
            dock.search.setFocus()
            QTest.keyClicks(dock.search, "pasta")
            clear = dock.search.clear_action
            self.assertTrue(clear.isVisible())
            self.assertFalse(clear.icon().isNull())
            clear.trigger()
            APP.processEvents()
            self.assertTrue(dock.search.hasFocus())
            self.assertEqual(dock.search.text(), "")
            self.assertTrue(dock.search.hint.isVisible())
            self.assertFalse(clear.isVisible())
            dock.source.setCurrentIndex(0)
            dock.source.showPopup()
            APP.processEvents()
            view = dock.source.view()
            self.assertTrue(view.isVisible())
            self.assertEqual(view.frameWidth(), 0)
            QTest.keyClick(view, Qt.Key.Key_Down)
            QTest.keyClick(view, Qt.Key.Key_Return)
            self.assertEqual(dock.source.currentIndex(), 1)
            self.assertEqual(dock.source.currentData(), "google")

    def test_form_actions_use_icons_and_update_with_the_interpreter_theme(self):
        dock = self.open_panel()
        prefs = PreferencesDialog(dock, self.config, {"theme": "light"})
        for dialog in (prefs, ExportDialog(dock), CreationDialog(dock, self.config), ImportDialog(dock)):
            dialog.show()
            APP.processEvents()
            for button in dialog.findChildren(QPushButton):
                self.assertFalse(button.icon().isNull(), button.text())
                self.assertIsInstance(button.graphicsEffect(), QGraphicsDropShadowEffect)
            if dialog is prefs:
                primary = prefs.findChild(QPushButton, "fgiPrimary")
                key = primary.icon().cacheKey()
                prefs.theme.setCurrentIndex(prefs.theme.findData("dark"))
                self.assertNotEqual(primary.icon().cacheKey(), key)
            dialog.reject()
            dialog.deleteLater()

    def test_export_modes_preserve_custom_options_without_leaking_into_presets(self):
        dock = self.open_panel()
        with tempfile.TemporaryDirectory() as directory:
            for locale, last in (
                ("pt_BR", "Personalizada"),
                ("en_US", "Custom"),
                ("es_ES", "Personalizada"),
                ("fr_FR", "Personnalisé"),
            ):
                set_language(locale)
                for areas in (False, True):
                    with self.subTest(locale=locale, areas=areas):
                        dialog = ExportDialog(dock, areas=areas, source_count=3)
                        dialog.directory.setText(directory)
                        dialog.show()
                        self.assertFalse(dialog.custom.isVisible())
                        self.assertEqual(dialog.delivery.tabText(2), last)
                        self.assertEqual(dialog.summary.text(), "1 × GeoPackage")
                        dialog.delivery.setCurrentIndex(2)
                        self.assertTrue(dialog.custom.isVisible())
                        self.assertEqual(dialog.geotiff.isVisible(), areas)
                        dialog.csv.setChecked(True)
                        dialog.archive.setChecked(True)
                        dialog.delivery.setCurrentIndex(1)
                        self.assertFalse(dialog.custom.isVisible())
                        self.assertIn("3 × GeoPackage", dialog.summary.text())
                        self.assertIn("ZIP", dialog.summary.text())
                        self.assertEqual("3 × GeoTIFF" in dialog.summary.text(), areas)
                        dialog.delivery.setCurrentIndex(0)
                        self.assertEqual(dialog.summary.text(), "1 × GeoPackage")
                        dialog.delivery.setCurrentIndex(2)
                        self.assertIn("1 × CSV", dialog.summary.text())
                        dialog.accept()
                        self.assertEqual(
                            dialog.options,
                            dict(
                                directory=directory,
                                per_source=False,
                                csv=True,
                                geotiff=False,
                                archive=True,
                            ),
                        )
                        dialog.deleteLater()

    def test_import_dialog_rejects_invalid_urls_and_keeps_file_selection_available(self):
        dialog = ImportDialog(self.open_panel())
        dialog.show()
        self.assertTrue(dialog.address.isHidden())
        dialog.origin.setCurrentIndex(dialog.origin.findData("url"))
        self.assertTrue(dialog.address.isVisible())
        for value in ("", "file:///template.json", "https://user@example.org/a.json"):
            dialog.address.setText(value)
            dialog.accept()
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.error.isVisible())
        dialog.origin.setCurrentIndex(dialog.origin.findData("file"))
        self.assertFalse(dialog.error.isVisible())
        self.assertTrue(dialog.address.isHidden())
        dialog.accept()
        self.assertTrue(dialog.result())
        dialog.deleteLater()

    def test_map_and_campaign_actions(self):
        dock = self.open_panel()
        for action in (
            dock.preferences,
            dock.review_action,
            dock.export,
            dock.pick,
            dock.copy,
            dock.earth,
            dock.skip,
        ):
            action.trigger()
        self.assertEqual(
            [name for name, _ in self.events],
            ["preferences", "review", "export", "pick", "copy", "earth", "skip"],
        )
        dock.set_busy(True)
        self.assertFalse(dock.campaigns.isEnabled())
        dock.set_busy(False)
        self.assertTrue(dock.campaigns.isEnabled())

    def test_manual_and_temporal_controls(self):
        dock = self.open_panel()
        dock.comparison_toggle.click()
        self.assertTrue(dock.reference.isVisible())
        self.assertEqual(dock.reference.currentData(), "google")
        dock.ab.click()
        dock.refresh(self.current, {"code": "2"}, (1, 24), True, False)
        self.assertEqual(dock.pause.accessibleName(), "Retomar avanço automático")
        self.assertTrue(dock._entries["2"].data(1, Qt.ItemDataRole.UserRole))
        dock.pause.click()
        self.assertEqual(self.events, [("side_by_side", None), ("pause", None)])
        dock.configure(dict(self.config, sources=self.config["sources"][:1]), {})
        dock.refresh(self.current, None, (0, 1), False, False)
        self.assertFalse(dock.comparison_toggle.isVisible())
        self.assertFalse(dock.comparison.isVisible())

    def test_geometry_shows_only_for_relevant_modes(self):
        self.config.update(mode="areas", method="segment")
        dock = self.open_panel(320, "dark")
        self.assertFalse(dock.tools.isVisible())
        dock.edit.click()
        APP.processEvents()
        self.assertTrue(dock.segmentation.isVisible())
        self.assertTrue(dock.footer.isVisible())
        dock.edit.click()
        dock.refresh(None, None, (0, 0), False, False)
        self.assertTrue(dock.tools.isVisible())
        dock.configure(dict(self.config, mode="points"), {})
        self.assertTrue(dock.point.isVisible())
        self.assertFalse(dock.tools.isVisible())
        self.assertFalse(dock.edit.isVisible())

    def test_localized_panel_dialogs_and_dates_preserve_campaign_data(self):
        for language, title, next_label, create, export, prefs in (
            (
                "pt_BR",
                "Célula",
                "Próxima",
                "Nova campanha",
                "Exportar resultados",
                "Preferências do intérprete",
            ),
            ("en_US", "Cell", "Next", "New campaign", "Export results", "Interpreter preferences"),
            (
                "es_MX",
                "Celda",
                "Siguiente",
                "Nueva campaña",
                "Exportar resultados",
                "Preferencias del intérprete",
            ),
            (
                "fr_CA",
                "Cellule",
                "Suivant",
                "Nouvelle campagne",
                "Exporter les résultats",
                "Préférences de l’interprète",
            ),
        ):
            with self.subTest(language=language):
                set_language(language)
                dock = self.open_panel(320, "dark")
                self.assertEqual(dock.title.text(), f"{title} 1:2")
                self.assertEqual(dock.next.text(), next_label)
                self.assertEqual(dock.campaign_name.text(), "Grade · Demonstração")
                self.assertEqual(dock._entries["1"].text(1), "Pastagem cultivada")
                dock.details_toggle.click()
                dock.set_date("2024-08-07")
                self.assertEqual(dock.date.text(), display_date("2024-08-07"))
                self.assertEqual(dock.metadata()["date"], "2024-08-07")
                self.assertEqual(dock.scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(CreationDialog(dock, self.config).windowTitle().endswith(create))
                self.assertTrue(ExportDialog(dock).windowTitle().endswith(export))
                self.assertTrue(PreferencesDialog(dock, self.config, {}).windowTitle().endswith(prefs))
                self.window.removeDockWidget(dock)
                dock.deleteLater()
        set_language("de_DE")
        self.assertEqual(tr("Próxima"), "Next")
        self.assertEqual(display_date("2025-04-02"), "02.04.2025")

    def test_export_visibility_follows_campaign_and_work_in_progress(self):
        dock = self.open_panel()
        self.assertTrue(dock.export_config.isVisible())
        dock.set_busy(True)
        self.assertFalse(dock.export_config.isVisible())
        dock.set_busy(False)
        self.assertTrue(dock.export_config.isVisible())
        dock.compare.pressed.emit()
        self.assertFalse(dock.export_config.isVisible())
        dock.end_comparison()
        self.assertTrue(dock.export_config.isVisible())
        dock.configure({}, {})
        self.assertFalse(dock.export_config.isVisible())
        self.assertTrue(dock.export.isVisible())
        self.assertFalse(dock.export.isEnabled())

    def test_news_and_configuration_actions_in_both_themes(self):
        for lang, caption, export_label in (
            ("pt", "Abrir guia completo", "Exportar configuração…"),
            ("en", "Open full guide", "Export configuration…"),
            ("es", "Abrir guía completa", "Exportar configuración…"),
            ("fr", "Ouvrir le guide complet", "Exporter la configuration…"),
        ):
            set_language(lang)
            for theme in ("light", "dark"):
                with self.subTest(language=lang, theme=theme):
                    dock = self.open_panel(theme=theme)
                    actions = dock.campaigns.menu().actions()
                    index = actions.index(dock.export_config)
                    self.assertEqual(actions[index - 1].text(), tr("Importar configuração…"))
                    self.assertEqual(dock.export_config.text(), export_label)
                    self.assertFalse(dock.export_config.icon().isNull())
                    dialog = WhatsNewDialog(dock)
                    self.addCleanup(dialog.deleteLater)
                    dialog.show()
                    APP.processEvents()
                    self.assertEqual(dialog.guide.text(), caption)
                    self.assertEqual(dialog.theme, theme)
                    with patch("src.dialogs.QDesktopServices.openUrl", return_value=True) as launch:
                        dialog.guide.click()
                        url = launch.call_args.args[0]
                        self.assertEqual(Path(url.toLocalFile()), ROOT / "docs" / "index.html")
                        self.assertEqual(url.query(), f"lang={lang}&theme={theme}")
                        self.assertEqual(url.fragment(), "sobre")
                    QTest.keyClick(dialog, Qt.Key.Key_Return)
                    self.assertFalse(dialog.isVisible())
                    self.window.removeDockWidget(dock)
                    dock.deleteLater()

    def test_about_tabs_links_and_release_notes_follow_the_interface(self):
        dock = self.open_panel()
        for locale, lang, labels in (
            ("pt_BR", "pt", ["Sobre", "Aplicações", "Créditos", "Histórico de versões"]),
            ("en_US", "en", ["About", "Applications", "Credits", "Version history"]),
            ("es_MX", "es", ["Acerca de", "Aplicaciones", "Créditos", "Historial de versiones"]),
            ("fr_CA", "fr", ["À propos", "Applications", "Crédits", "Historique des versions"]),
            ("de_DE", "en", ["About", "Applications", "Credits", "Version history"]),
        ):
            set_language(locale)
            for theme in ("light", "dark"):
                with self.subTest(locale=locale, theme=theme):
                    dock.setProperty("fgiTheme", theme)
                    dialog = AboutDialog(dock)
                    self.addCleanup(dialog.deleteLater)
                    dialog.show()
                    APP.processEvents()
                    tabs = dialog.tabs
                    self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], labels)
                    self.assertTrue(all(not tabs.tabIcon(i).isNull() for i in range(4)))
                    self.assertEqual(dialog.property("fgiDark"), theme == "dark")
                    self.assertEqual(tabs.currentIndex(), 0)
                    with patch("src.dialogs.QDesktopServices.openUrl", return_value=True) as launch:
                        dialog.guide.click()
                        dialog.references.click()
                        self.assertEqual(launch.call_count, 2)
                        for call, fragment in zip(launch.call_args_list, ("sobre", "sobre/aplicacoes")):
                            url = call.args[0]
                            self.assertEqual(Path(url.toLocalFile()), ROOT / "docs" / "index.html")
                            self.assertEqual(url.query(), f"lang={lang}&theme={theme}")
                            self.assertEqual(url.fragment(), fragment)
                    tabs.tabBar().setFocus()
                    for index in range(1, 4):
                        QTest.keyClick(tabs.tabBar(), Qt.Key.Key_Right)
                        self.assertEqual(tabs.currentIndex(), index)
                    self.assertTrue(dialog.history.isVisible())
                    self.assertEqual(dialog.history.palette().text().color(), dialog.palette().text().color())
                    self.assertEqual(dialog.history.accessibleName(), labels[-1])
                    text = dialog.history.toPlainText()
                    for line in INFO.get(f"changelog[{lang}]", INFO["changelog"]).splitlines():
                        self.assertIn(line, text)
                    tabs.setCurrentIndex(0)
                    self.assertFalse(dialog.history.isVisible())
                    QTest.keyClick(dialog, Qt.Key.Key_Escape)
                    self.assertFalse(dialog.isVisible())


    def test_tile_panel_controls_in_all_languages(self):
        self.config["method"] = "tiles"
        for lang, label in (
            ("pt_BR", "Tile"),
            ("en_US", "Tile"),
            ("es_MX", "Tesela"),
            ("fr_CA", "Tuile"),
        ):
            set_language(lang)
            for theme in ("dark", "light"):
                with self.subTest(lang=lang, theme=theme):
                    dock = self.open_panel(320, theme)
                    dock.refresh(self.current, None, (1000000, 3000000000), False, False)
                    dock.paint_status((1, 3, 1000000, 1000000), "1", True)
                    self.assertTrue(dock.title.text().startswith(label))
                    self.assertTrue(dock.fill.isEnabled())
                    self.assertTrue(dock.go.accessibleName())
                    self.assertFalse(dock.go.icon().isNull())
                    self.assertTrue(dock.paint_tools.isVisible())
                    self.assertEqual(dock.tool_choice.currentData(), "stroke")
                    self.assertEqual(
                        {dock.tool_choice.itemData(i) for i in range(dock.tool_choice.count())},
                        {"stroke", "freehand", "rectangle", "radius"},
                    )
                    for i in range(dock.tool_choice.count()):
                        self.assertFalse(dock.tool_choice.itemIcon(i).isNull())
                        self.assertTrue(dock.tool_choice.itemData(i, Qt.ItemDataRole.ToolTipRole))
                    dock.block.click()
                    APP.processEvents()
                    self.assertEqual(dock.scroll.horizontalScrollBar().maximum(), 0)
                    self.window.removeDockWidget(dock)
                    dock.deleteLater()

    def test_create_selects_tile_layer_and_uses_icons(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "layers.gpkg"
            input_tiles(path)
            dlg = CreationDialog(
                self.window, dict(default_config(), input=str(path), interpreter="Maria")
            )
            self.assertEqual(dlg.method.currentData(), "tiles")
            self.assertEqual(dlg.input_layer.count(), 2)
            self.assertFalse(dlg.input_layer.isHidden())
            self.assertTrue(all(not dlg.tabs.tabIcon(i).isNull() for i in range(3)))
            dlg.input_layer.setCurrentText("tiles")
            dlg.accept()
            self.assertEqual(dlg.config["input_layer"], "tiles")

    def test_numeric_controls_with_no_frame_and_separate_hit_areas(self):
        self.config.update(mode="areas", method="segment")
        dock = self.open_panel(420, "light")
        dock.edit.setChecked(True)
        dialog = CreationDialog(dock, self.config)
        dialog.mode.setCurrentIndex(0)
        dialog.show()
        APP.processEvents()
        for control in (dock.tolerance, dialog.cell_size):
            self.assertIsInstance(control.graphicsEffect(), QGraphicsDropShadowEffect)
            options = QStyleOptionSpinBox()
            control.initStyleOption(options)
            rects = [
                control.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, options, part, control)
                for part in (QStyle.SubControl.SC_SpinBoxUp, QStyle.SubControl.SC_SpinBoxDown)
            ]
            self.assertFalse(rects[0].intersects(rects[1]))
            self.assertTrue(all(rect.width() >= 22 and control.rect().contains(rect) for rect in rects))
            before = control.value()
            for rect, value in zip(rects, (before + 1, before)):
                QTest.mouseClick(
                    control, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, rect.center()
                )
                self.assertEqual(control.value(), value)
            QTest.keyClick(control, Qt.Key.Key_Up)
            self.assertEqual(control.value(), before + 1)
            QTest.keyClick(control, Qt.Key.Key_Down)
            self.assertEqual(control.value(), before)
        dialog.close()

    def test_check_controls_select_by_cell_space_and_label(self):
        for theme in ("light", "dark"):
            dock = self.open_panel(426, theme)
            dock.details_toggle.setChecked(True)
            QTest.mouseClick(dock.review, Qt.MouseButton.LeftButton)
            self.assertTrue(dock.review.isChecked())
            QTest.keyClick(dock.review, Qt.Key.Key_Space)
            self.assertFalse(dock.review.isChecked())
            creation = CreationDialog(dock, self.config)
            creation.tabs.setCurrentIndex(1)
            prefs = PreferencesDialog(dock, self.config, {"theme": theme})
            for dialog, table, col in ((creation, creation.sources, 3), (prefs, prefs.table, 0)):
                dialog.show()
                APP.processEvents()
                initial = table.checked(0, col)
                target = table.visualItemRect(table.item(0, col))
                QTest.mouseClick(
                    table.viewport(),
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                    target.center(),
                )
                self.assertEqual(table.checked(0, col), not initial)
                self.assertEqual(table.currentColumn(), col)
                QTest.keyClick(table, Qt.Key.Key_Space)
                self.assertEqual(table.checked(0, col), initial)
                dialog.close()
            dock.close()
            self.window.removeDockWidget(dock)
            dock.deleteLater()

    def test_catalog_coverage_and_placeholders(self):
        def fields(text):
            return sorted(key for _, key, _, _ in Formatter().parse(text) if key)

        messages = {INFO["description[pt]"]}
        paths = [ROOT / "qgis_fgi_plugin.py", *(ROOT / "src").glob("*.py")]
        for path in paths:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "tr"
                    and isinstance(node.args[0], ast.Constant)
                ):
                    messages.add(node.args[0].value)
        for language in ("en", "es", "fr"):
            catalog = json.loads((ROOT / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(set(catalog), messages)
            key = "description" if language == "en" else f"description[{language}]"
            self.assertEqual(INFO[key], catalog[INFO["description[pt]"]])
            for source, translation in catalog.items():
                self.assertTrue(translation.strip(), source)
                self.assertEqual(fields(source), fields(translation), source)
