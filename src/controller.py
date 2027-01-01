from pathlib import Path

from qgis.core import Qgis, QgsApplication, QgsProject, QgsSettings
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices
from qgis.PyQt.QtWidgets import QApplication, QFileDialog

from . import inspection, jobs, providers
from .campaign import Campaign
from .dialogs import (
    AboutDialog,
    CreationDialog,
    ExportDialog,
    ImportDialog,
    PreferencesDialog,
    ReviewDialog,
)
from .grid import PAINT_TOOLS
from .i18n import tr
from .mapview import InspectionMap, geometry
from .tilemap import TileMap

_RECENT = "FastGridInspection/recent"


def _campaign_filter():
    return tr("Campanha do FGI (*.fgi)")


class Controller(QObject):
    def __init__(self, iface, dock):
        super().__init__(dock)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.dock = dock
        self.campaign = None
        self._template = None
        self.brush = None
        self.armed = False
        self.view = None
        self.job = None
        self.request = None
        self.releases = {}
        self.lookup = None
        self.review_cell_id = None
        self.draft = None
        self.comparing = False
        self.ready = False
        self.segment_options = {}
        self.seed = None
        self.recent = [
            str(p) for p in (QgsSettings().value(_RECENT, [], type=list) or []) if Path(p).is_file()
        ]
        dock.set_recent(self.recent)
        dock.action.connect(self.dispatch)
        dock.visibilityChanged.connect(self._visibility)
        self.canvas.installEventFilter(self)
        QgsProject.instance().cleared.connect(self.reset)

    def notify(self, text, warning=False):
        level = Qgis.MessageLevel.Warning if warning else Qgis.MessageLevel.Info
        self.iface.messageBar().pushMessage("FGI", str(text), level=level, duration=6)

    def _error(self, error):
        if isinstance(error, InterruptedError):
            self.notify(tr("Operação cancelada."))
        elif isinstance(error, FileExistsError):
            self.notify(tr("O arquivo já existe. Escolha outro nome para preservar os dados."), True)
        elif warning := jobs.storage_warning(error):
            self.notify(warning, True)
        elif isinstance(error, (ValueError, OSError, RuntimeError)):
            self.notify(str(error), True)
        else:
            self.notify(
                tr(
                    "Falha na operação ({error_type}). Confira o arquivo e os parâmetros.",
                    error_type=type(error).__name__,
                ),
                True,
            )

    def _visibility(self, visible):
        if not self.view:
            return
        try:
            if visible:
                self.refresh()
            else:
                self.comparing = False
                self.view.hide()
        except Exception as error:
            self._error(error)

    def _cancel_request(self):
        if self.request:
            self.request.cancel()
            self.request = None
            self.dock.set_busy(False)

    def reset(self):
        self._cancel_request()
        if self.job:
            self.job.done = None
            self.job.cancel()
            self.job = None
        if self.view:
            self.view.close()
            self.view = None
        if self.campaign:
            self.campaign.close()
            self.campaign = None
        self._template = None
        self.comparing = self.ready = False
        self.draft = None
        self.lookup = None
        self.review_cell_id = None
        self.dock.set_busy(False)
        self.seed = None
        self.dock.configure({}, {})

    def close(self):
        self.canvas.removeEventFilter(self)
        QgsProject.instance().cleared.disconnect(self.reset)
        self.dock.action.disconnect(self.dispatch)
        self.dock.visibilityChanged.disconnect(self._visibility)
        self.reset()

    def eventFilter(self, obj, event):
        if not self.view or not self.view.visible or self.canvas.mapTool() is not self.view.tool:
            return False
        if event.type() == QEvent.Type.Leave and self.view.tool.mode == "stroke":
            self.view.tool.show_brush(None)
        if event.type() == QEvent.Type.FocusOut:
            self.dock.end_comparison()
        if event.type() == QEvent.Type.ShortcutOverride:
            bracket = event.key() in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight)
            if bracket and event.modifiers() == Qt.KeyboardModifier.NoModifier and self.dock.brush_controls.isVisible():
                event.accept()
                return True
            if event.modifiers() == Qt.KeyboardModifier.ControlModifier and event.key() in (
                Qt.Key.Key_F,
                Qt.Key.Key_Z,
            ):
                event.accept()
                return True
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if self.view.tool.mode in PAINT_TOOLS:
                if event.key() == Qt.Key.Key_Escape:
                    if event.type() == QEvent.Type.KeyPress:
                        self.dispatch("stop_paint")
                    return True
                if self.view.tool.points:
                    return True
            elif self.view.tool.mode != "pick" and event.key() in (
                Qt.Key.Key_Escape,
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            ):
                return False
            return self.dock.handle_key(event)
        return False

    def _finish(self, callback, result, error):
        self.dock.set_busy(False)
        try:
            if error:
                self._error(error)
            else:
                callback(result)
        except Exception as exc:
            self._error(exc)

    def submit(self, title, work, args, callback):
        if self.job or self.request:
            raise ValueError(tr("Aguarde a conclusão da operação em andamento."))

        def finished(result, error):
            self.job = None
            self._finish(callback, result, error)

        self.job = jobs.Job(title, work, args, finished)
        self.dock.set_busy(True)
        QgsApplication.taskManager().addTask(self.job)

    def _fetch(self, url, callback):
        def received(data, error):
            self.request = None
            self._finish(callback, data, error)

        self._cancel_request()
        self.request = jobs.JsonRequest(url, received)
        self.dock.set_busy(True)

    def _catalog(self, callback):
        def received(data):
            self.releases = providers.catalog(data)
            callback()

        if self.releases:
            callback()
        else:
            self._fetch(providers.CATALOG_URL, received)

    def _lookup(self):
        key = self.campaign.source_id
        source = self.view.sources[key]
        if source["kind"] == "wayback" and not self.releases:
            self._catalog(self._lookup)
            return
        level = self.view.level()
        url = providers.metadata_query(source, *self.view.coordinates(), level, self.releases)
        if not url:
            self.notify(tr("Esta fonte não fornece data pelo FGI. Informe a data ou marque “Sem data”."))
            return

        def received(data):
            meta = providers.capture_metadata(data)
            if not meta:
                self.notify(tr("Não foi encontrada uma data de captura para este ponto e escala."))
                return
            meta["level"] = level
            if source["kind"] == "wayback":
                meta["publication"] = self.releases[source["uri"]]["publication"]
            self.dock.set_date(meta["date"])
            self.lookup = meta

        self._fetch(url, received)

    def _destination(self):
        path, _ = QFileDialog.getSaveFileName(
            self.dock, tr("Criar arquivo de campanha"), "", _campaign_filter()
        )
        return path + ".fgi" if path and not path.lower().endswith(".fgi") else path

    def _create(self, config):
        dialog = CreationDialog(self.dock, config)

        def load():
            self._catalog(
                lambda: dialog.set_catalog({k: v["publication"] for k, v in self.releases.items()})
            )

        dialog.catalog_requested.connect(load)
        try:
            accepted = dialog.exec()
        finally:
            self._cancel_request()
            dialog.deleteLater()
        if accepted:
            providers.validate_sources(dialog.config["sources"])
            path = self._destination()
            if path:
                self.submit(
                    tr("FGI | Criar campanha"),
                    jobs.create_campaign,
                    (path, dialog.config),
                    self.open_campaign,
                )

    def _import(self):
        dialog = ImportDialog(self.dock)
        try:
            if not dialog.exec():
                return
            url = dialog.address.text().strip() if dialog.origin.currentData() == "url" else None
        finally:
            dialog.deleteLater()
        if url:
            self._fetch(url, lambda data: self._create(providers.parse_template(data, remote=True)))
        else:
            path, _ = QFileDialog.getOpenFileName(
                self.dock, tr("Importar configuração"), "", tr("Modelo JSON (*.json)")
            )
            if path:
                self._create(providers.parse_template(jobs.read_template(path)))

    def _export_config(self):
        campaign = self.campaign
        if self._template is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self.dock,
            tr("Exportar configuração"),
            str(Path(campaign.path).with_suffix(".json")),
            tr("Modelo JSON (*.json)"),
        )
        if not path or campaign is not self.campaign:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        jobs.write_template(path, self._template)
        self.notify(tr("Configuração exportada para {path}.", path=path))

    def _configure_dock(self):
        self.dock.configure(
            self.campaign.config, self.campaign.preferences, can_export_config=self._template is not None
        )

    def open_campaign(self, path):
        if not path:
            return
        campaign = Campaign.open(path)
        try:
            template = jobs.encode_template(campaign.config)
            if not campaign.config.get("name") or not campaign.config.get("interpreter"):
                raise ValueError(tr("Campanha sem nome ou intérprete."))
        except Exception:
            campaign.close()
            raise
        self.reset()
        self.campaign = campaign
        self._template = template
        self.brush = None
        self.armed = False
        self.view = (
            TileMap(self.iface, campaign, self.dispatch)
            if campaign.tiled
            else InspectionMap(self.canvas, campaign, self.dispatch)
        )
        if campaign.tiled:
            self.view.tool.radiusChanged.connect(self.dock.show_radius)
            self.view.tool.strokeCleared.connect(self.dock.clear_brush_count)
            self.dock.tool_choice.setCurrentIndex(0)
            self.dock.brush_radius.setValue(0)
        self.recent = [campaign.path] + [p for p in self.recent if p != campaign.path][:7]
        QgsSettings().setValue(_RECENT, self.recent)
        self.dock.set_recent(self.recent)
        self._configure_dock()
        self.refresh()

    def refresh(self, *, review=None, **options):
        campaign = self.campaign
        current = campaign.current
        entry = None
        if current:
            entry = campaign.observation(self.review_cell_id or current["id"], current["source"])
        self.dock.refresh(current, entry, campaign.progress(), campaign.paused, campaign.searching)
        if campaign.tiled:
            self.dock.paint_status(campaign.tile_progress(), self.brush, self.armed)
            if review:
                self.dock.review_cell(review, entry["metadata"] if entry else {})
        same_seed = current and self.seed and self.seed[:2] == (current["id"], current["source"])
        self.dock.refine.setEnabled(bool(same_seed and entry is None))
        if not current:
            self.dock.source.setCurrentIndex(self.dock.source.findData(campaign.source_id))
        self.ready = False
        if self.dock.isVisible():
            self.view.show(**options)
            if campaign.tiled and self.armed and self.view.tool.mode == "pick":
                self.view.tool.start(self.dock.tool_choice.currentData())
            self.ready = True

    def _export(self):
        campaign = self.campaign
        dialog = ExportDialog(
            self.dock, areas=campaign.config["mode"] == "areas", source_count=len(campaign.config["sources"])
        )
        dialog.directory.setText(str(Path(campaign.path).parent))
        try:
            if not dialog.exec() or campaign is not self.campaign:
                return
            self.submit(
                tr("FGI | Exportar campanha"),
                jobs.export_results,
                (campaign.path, dialog.options),
                self._exported,
            )
        finally:
            dialog.deleteLater()

    def _exported(self, files):
        if len(files) == 1:
            self.notify(tr("Resultado salvo em {path}.", path=files[0]))
        else:
            self.notify(tr("{count} arquivos em {folder}", count=len(files), folder=Path(files[0]).parent))

    def _preferences(self, action, value):
        if action == "preferences":
            dialog = PreferencesDialog(self.dock, self.campaign.config, self.campaign.preferences)
            accepted = dialog.exec()
            dialog.deleteLater()
            if not accepted:
                return
            value = dialog.preferences
        inspection.settings(self.campaign, action, value)
        self._configure_dock()
        self.refresh()

    def _tool(self, mode, options):
        if mode == "draw" and self.view.points:
            mode = "point"
        if mode == "segment":
            self.segment_options = options
            raster = self.campaign.config["input"]
            source = next(
                (s for s in self.view.sources.values() if s["kind"] == "raster" and s["uri"] == raster),
                None,
            )
            if not source:
                raise ValueError(tr("Inclua o raster da campanha entre as fontes."))
            self.campaign.select_source(source["id"])
            self.refresh()
        self.view.tool.start(mode)
        self.canvas.setFocus()
        if mode == "reshape":
            self.notify(tr("Clique próximo ao vértice da área selecionada e indique a nova posição."))
        if mode in ("draw", "split"):
            self.notify(
                tr("Clique para definir os vértices. Conclua com o botão direito ou Enter. Esc cancela.")
            )
        elif mode == "merge":
            self.notify(tr("Clique na área que deseja unir à seleção."))
        elif mode == "segment":
            self.notify(tr("Clique na região de interesse do raster."))

    def _segment(self, point, options, previous=None):
        def completed(wkb):
            self.view.check_area(geometry(wkb), previous)
            inspection.replace(self.campaign, [wkb], [previous] if previous else [])
            self.seed = (self.campaign.current["id"], self.campaign.source_id, point)
            self.refresh(rebuild=True)

        self.submit(
            tr("FGI | Segmentar área"),
            inspection.make_segment,
            (self.campaign.config["input"], point.x(), point.y(), options),
            completed,
        )

    def _arm(self, code):
        self.armed = True
        self.brush = code
        color = next(
            (item["color"] for item in self.campaign.config["classes"] if item["code"] == code), "#b55d4d"
        )
        self.view.tool.drag_color = QColor(color)
        self.view.tool.start(self.dock.tool_choice.currentData())
        self.dock.paint_status(self.campaign.tile_progress(), code, True)
        self.canvas.setFocus()

    def _paint(self, tool, points):
        if not self.armed:
            raise ValueError(tr("Escolha uma classe e arraste sobre a grade."))
        campaign = self.campaign
        if not self.ready or not self.view.can_paint():
            raise ValueError(tr("Verifique a fonte ativa antes de classificar."))
        before = campaign.current
        metadata = inspection.classification_metadata(
            campaign, self.dock.metadata(), self.lookup, cell_id=self.review_cell_id
        )
        preferences = campaign.preferences
        count = campaign.paint(
            self.brush,
            metadata,
            points,
            tool,
            preferences.get("advance", True),
            preferences.get("pause_on_change", True),
        )
        if not count:
            self.notify(tr("Nenhuma célula atingida."))
            return
        self.lookup = None
        self.review_cell_id = None
        switched = campaign.source_id != before["source"]
        if switched:
            self.armed = False
            self.brush = None
            self.view.tool.start("pick")
        self.refresh(changed=before)
        if switched and campaign.paused:
            self.notify(tr("A fonte mudou. Confira a imagem e retome o avanço automático."))
        elif not switched and campaign.current["id"] == before["id"]:
            self.dock.paint_status(campaign.tile_progress(), self.brush, self.armed, count)

    def _brush_event(self, action, point):
        view = self.view
        if not self.armed or not self.ready or view.tool.mode != "stroke":
            return
        try:
            if action == "brush_start":
                view.begin_stroke(self.brush is None)
            if view.stroke is None:
                return
            view.extend_stroke(point)
            if action == "brush_end":
                self._paint("ids", view.stroke.indexes())
            else:
                self.dock.show_brush_count(view.stroke.count)
        except Exception:
            view.clear_stroke()
            self.dock.clear_brush_count()
            raise

    def _map(self, mode, clicks):
        points = [self.view.local(p) for p in clicks]
        if self.campaign.tiled:
            if mode == "pick":
                tile = self.view.tile_at(points[0])
                if tile and tile != self.campaign.current["id"]:
                    self._handle("search", tile)
            elif mode in PAINT_TOOLS:
                self._paint(mode, [(p.x(), p.y()) for p in points])
            return
        if mode == "segment":
            self._segment(points[0], self.segment_options)
        else:
            inspection.edit_geometry(self.campaign, self.view, mode, points)
            self.refresh(rebuild=mode != "pick")
        if mode not in ("pick", "point"):
            self.view.tool.start("pick")

    def _classify(self, code):
        if not self.ready or not self.view.can_classify():
            raise ValueError(tr("Verifique a fonte ativa antes de classificar."))
        first = inspection.classify(self.campaign, code, self.dock.metadata(), self.lookup)
        self.lookup = None
        self.refresh(changed=first)
        if first["source"] != self.campaign.source_id and self.campaign.paused:
            self.notify(tr("A fonte mudou. Confira a imagem e retome o avanço automático."))
        elif self.campaign.progress()[0] == self.campaign.progress()[1]:
            self.notify(tr("Todas as amostras obrigatórias foram classificadas."))

    def dispatch(self, action, value=None):
        if self.job or self.request or (self.comparing and action != "compare"):
            return
        try:
            self._handle(action, value)
        except Exception as error:
            self._error(error)

    def _handle(self, action, value):
        if action == "about":
            self._about()
        elif action == "create":
            self._create(providers.default_config())
        elif action == "open":
            self.open_campaign(
                QFileDialog.getOpenFileName(self.dock, tr("Abrir campanha"), "", _campaign_filter())[0]
            )
        elif action == "recent":
            self.open_campaign(value)
        elif action == "import":
            self._import()
        elif action == "legacy":
            original, _ = QFileDialog.getOpenFileName(
                self.dock, tr("Importar inspeção"), "", tr("GeoPackage (*.gpkg)")
            )
            path = self._destination() if original else ""
            if path:
                self.submit(
                    tr("FGI | Importar inspeção"),
                    jobs.import_campaign,
                    (path, original),
                    self.open_campaign,
                )
        elif not self.campaign:
            return
        elif action == "export_config":
            self._export_config()
        elif action == "export":
            self._export()
        elif action in ("preferences", "advance", "favorite"):
            self._preferences(action, value)
        elif action == "review":
            dialog = ReviewDialog(self.dock, self.campaign)
            if dialog.exec():
                self._handle("visit", dialog.selection)
            dialog.deleteLater()
        elif action == "side_by_side":
            self.view.side_by_side(self.dock, self.dock.reference.currentData())
        elif action == "date_lookup":
            self._lookup()
        elif action == "earth":
            if not QDesktopServices.openUrl(QUrl(providers.earth_url(*self.view.coordinates()))):
                raise ValueError(tr("Não foi possível abrir o navegador."))
        elif action == "copy":
            lat, lon = self.view.coordinates()
            QApplication.clipboard().setText(f"{lat:.8f}, {lon:.8f}")
        elif action == "compare":
            self.view.compare(value, self.dock.reference.currentData())
            self.comparing = value
        elif self.campaign.tiled and action in ("classify", "erase"):
            self._arm(value)
        elif self.campaign.tiled and action == "brush_radius":
            tool = self.view.tool
            tool.brush_radius = value
            if tool.mode == "stroke":
                tool.show_brush(tool.brush_center)
        elif self.campaign.tiled and action in ("brush_start", "brush_move", "brush_end"):
            self._brush_event(action, value)
        elif self.campaign.tiled and action == "paint_tool":
            if self.armed:
                self._arm(self.brush)
        elif self.campaign.tiled and action in ("pick", "stop_paint"):
            self.armed = False
            self.brush = None
            self._tool("pick", None)
            self.dock.paint_status(self.campaign.tile_progress(), None, False)
        elif self.campaign.tiled and action == "paint_ids":
            self._paint("ids", value)
        elif self.campaign.tiled and action == "fill":
            self._paint("tile", [])
        elif action == "classify":
            self._classify(value)
        elif action == "refine":
            if self.seed and self.dock.refine.isEnabled():
                self._segment(self.seed[2], value, self.seed[0])
        elif action in ("draw", "pick", "split", "merge", "segment", "reshape"):
            self._tool(action, value)
        elif action == "map":
            if not self.campaign.tiled:
                self.lookup = None
            self._map(*value)
        elif action == "zoom":
            self.refresh(zoom=True)
        else:
            draft = None
            if action in ("search", "visit") and not self.campaign.searching:
                sample = self.campaign.current
                if sample:
                    draft = (
                        self.dock.metadata(),
                        self.lookup,
                        self.campaign.observation(sample["id"], sample["source"]),
                    )
            if not inspection.navigate(self.campaign, action, value):
                self.notify(
                    tr("Não há outro tile nessa direção.")
                    if self.campaign.tiled
                    else tr("Não há outra amostra nessa direção.")
                )
                return
            if self.campaign.tiled and (
                action == "visit" or self.view.key and self.view.key[1] != self.campaign.source_id
            ):
                self.armed = False
                self.brush = None
                self.view.tool.start("pick")
            if action != "pause":
                self.lookup = None
                self.review_cell_id = value["id"] if self.campaign.tiled and action == "visit" else None
            if draft:
                self.draft = draft
            self.refresh(
                rebuild=action == "undo",
                zoom=self.campaign.tiled and action == "return",
                review=value if action == "visit" else None,
            )
            if self.campaign.tiled and action == "visit":
                self.view.focus_cell(value["id"])
            if action == "return" and self.draft:
                sample = self.campaign.current
                meta, lookup, saved = self.draft
                self.draft = None
                if self.campaign.observation(sample["id"], sample["source"]) == saved:
                    self.dock.restore_metadata(meta)
                    self.lookup = lookup

    def _about(self):
        dialog = AboutDialog(self.dock)
        dialog.exec()
        dialog.deleteLater()
