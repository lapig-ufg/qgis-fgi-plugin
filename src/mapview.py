import math

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCsException,
    QgsFeature,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsGeometry,
    QgsMarkerSymbol,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsRendererCategory,
    QgsVectorLayer,
)
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor

from .grid import PAINT_TOOLS
from .i18n import tr
from .providers import layer_spec


def geometry(wkb):
    geom = QgsGeometry()
    geom.fromWkb(wkb)
    if geom.isEmpty():
        raise ValueError(tr("Geometria vazia ou inválida."))
    return geom


def _symbol(color, alpha, point):
    fill = QColor(color)
    fill.setAlpha(alpha)
    style = {"outline_color": "84,99,108,150", "outline_width": "0.12"}
    symbol = (
        QgsMarkerSymbol.createSimple(dict(style, size="2.2"))
        if point
        else QgsFillSymbol.createSimple(style)
    )
    symbol.setColor(fill)
    return symbol


class CaptureTool(QgsMapTool):
    radiusChanged = pyqtSignal(float)
    strokeCleared = pyqtSignal()

    def __init__(self, canvas, dispatch, crs):
        super().__init__(canvas)
        self.dispatch = dispatch
        self.crs = crs
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.line = QgsRubberBand(canvas, Qgis.GeometryType.Line)
        self.line.setColor(QColor("#d88c37"))
        self.mode = "pick"
        self.activation = 0
        self.drag_color = QColor("#547e99")
        self.brush_radius = 0.0
        self.brush_center = None
        self.points = []
        self.origin = None

    def _clear(self, mode=None):
        self.points = []
        self.origin = None
        if self.mode == "radius":
            self.radiusChanged.emit(0)
        elif self.mode == "stroke":
            self.brush_center = None
            self.strokeCleared.emit()
        if mode is not None:
            self.mode = mode
        area = self.mode in PAINT_TOOLS
        self.line.reset(Qgis.GeometryType.Polygon if area else Qgis.GeometryType.Line)

    def start(self, mode):
        self.activation += 1
        self._clear(mode)
        if mode in PAINT_TOOLS:
            self.line.setStrokeColor(self.drag_color)
            fill = QColor(self.drag_color)
            fill.setAlpha(22 if mode == "stroke" else 74)
            self.line.setFillColor(fill)
            self.line.setWidth(2)
        self.canvas().setMapTool(self)

    def deactivate(self):
        self._clear()
        super().deactivate()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.mode in PAINT_TOOLS:
                self.dispatch("stop_paint", None)
                return
            self.start("pick")
        elif event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self.points:
            self.finish()
        else:
            super().keyPressEvent(event)

    def canvasPressEvent(self, event):
        if self.mode in PAINT_TOOLS and event.button() == Qt.MouseButton.LeftButton:
            self._clear()
            self.points = [QgsPointXY(event.mapPoint())]
            if self.mode == "stroke":
                self.dispatch("brush_start", self.points[0])
                self.show_brush(self.points[0])
            else:
                self.line.addPoint(self.points[0])
        self.origin = event.pos()

    def canvasMoveEvent(self, event):
        if self.mode == "stroke":
            point = QgsPointXY(event.mapPoint())
            if self.points:
                self.dispatch("brush_move", point)
            self.show_brush(point)
            return
        if not self.points or self.mode not in PAINT_TOOLS:
            return
        point = QgsPointXY(event.mapPoint())
        if self.mode == "radius":
            self._preview_radius(point)
        elif self.mode == "rectangle":
            rect = QgsRectangle(self.points[0], point)
            self.line.setToGeometry(
                QgsGeometry.fromRect(rect), self.canvas().mapSettings().destinationCrs()
            )
        elif point.distance(self.points[-1]) >= self.canvas().mapUnitsPerPixel():
            self.points.append(point)
            self.line.addPoint(point)

    def show_brush(self, point):
        self.brush_center = point
        if point is not None and self.brush_radius:
            self._preview_radius(point)
        else:
            self.line.hide()

    def _preview_radius(self, point):
        source = self.canvas().mapSettings().destinationCrs()
        transform = QgsCoordinateTransform(source, self.crs, QgsProject.instance())
        try:
            if self.mode == "stroke":
                center = transform.transform(point)
                radius = self.brush_radius
            else:
                center = transform.transform(self.points[0])
                radius = center.distance(transform.transform(point))
            if radius > 0:
                circle = QgsGeometry.fromPointXY(center).buffer(radius, 48)
                self.line.setToGeometry(circle, self.crs)
                self.line.show()
            else:
                self.line.reset(Qgis.GeometryType.Polygon)
            if self.mode == "radius":
                self.radiusChanged.emit(radius)
        except QgsCsException:
            self._clear()

    def canvasReleaseEvent(self, event):
        origin, self.origin = self.origin, None
        if origin is None:
            return
        if self.mode == "stroke":
            try:
                if event.button() == Qt.MouseButton.LeftButton and self.points:
                    self.dispatch("brush_end", QgsPointXY(event.mapPoint()))
            finally:
                self._clear()
            return
        if self.mode in PAINT_TOOLS:
            points = self.points
            self._clear()
            if event.button() == Qt.MouseButton.LeftButton and points:
                if (event.pos() - origin).manhattanLength() > 2 or len(points) > 1:
                    point = QgsPointXY(event.mapPoint())
                    if point != points[-1]:
                        points.append(point)
                else:
                    points = points[:1]
                self.dispatch("map", (self.mode, points))
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.finish()
        elif event.button() == Qt.MouseButton.LeftButton:
            point = QgsPointXY(event.mapPoint())
            if self.mode in ("draw", "split", "reshape"):
                self.points.append(point)
                self.line.addPoint(point)
                if self.mode == "reshape" and len(self.points) == 2:
                    self.finish()
            else:
                self.dispatch("map", (self.mode, [point]))

    def finish(self):
        mode, points = self.mode, self.points[:]
        self.start("pick")
        if points:
            self.dispatch("map", (mode, points))


class InspectionMap:
    def __init__(self, canvas, campaign, dispatch):
        self.canvas = canvas
        self.campaign = campaign
        self.crs = QgsCoordinateReferenceSystem(campaign.config["crs"])
        if not self.crs.isValid():
            raise ValueError(tr("O sistema de referência da campanha é inválido."))
        self.sources = {s["id"]: s for s in campaign.config["sources"]}
        self.source_id = campaign.source_id
        self.points = campaign.config["mode"] == "points"
        self.type = Qgis.GeometryType.Point if self.points else Qgis.GeometryType.Polygon
        self.key = None
        self.fids = {}
        self.layer = None
        self.rasters = {}
        self.original_tool = canvas.mapTool()
        self.tool = CaptureTool(canvas, dispatch, self.crs)
        self.active = QgsRubberBand(canvas, self.type)
        self.active.setStrokeColor(QColor("#F3B664"))
        self.active.setFillColor(QColor(231, 151, 59, 35))
        self.active.setWidth(2)
        if self.points:
            self.active.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
            self.active.setIconSize(14)
        self.visible = False
        self.zoomed = False
        self.closed = False
        self.showing = None

    def _transform(self, source, target):
        return QgsCoordinateTransform(source, target, QgsProject.instance())

    def _canvas_crs(self):
        return self.canvas.mapSettings().destinationCrs()

    def coordinates(self):
        current = self.campaign.current
        if not current:
            raise ValueError(tr("Selecione uma amostra."))
        center = geometry(current["wkb"]).centroid().asPoint()
        point = self._transform(self.crs, QgsCoordinateReferenceSystem("EPSG:4326")).transform(center)
        return point.y(), point.x()

    def level(self):
        transform = self._transform(self._canvas_crs(), QgsCoordinateReferenceSystem("EPSG:3857"))
        center = self.canvas.center()
        delta = QgsPointXY(center.x() + self.canvas.mapUnitsPerPixel(), center.y())
        resolution = transform.transform(center).distance(transform.transform(delta))
        return round(math.log2(156543.033928 / max(0.001, resolution)))

    def local(self, point):
        return self._transform(self._canvas_crs(), self.crs).transform(point)

    def at(self, point):
        if self.layer is None:
            return None
        tolerance = max(
            1e-10,
            self.local(
                QgsPointXY(
                    self.canvas.center().x() + 6 * self.canvas.mapUnitsPerPixel(),
                    self.canvas.center().y(),
                )
            ).distance(self.local(self.canvas.center())),
        )
        rect = QgsRectangle(
            point.x() - tolerance, point.y() - tolerance, point.x() + tolerance, point.y() + tolerance
        )
        target = QgsGeometry.fromPointXY(point)
        hits = (
            (f.geometry().distance(target), f["sample"])
            for f in self.layer.getFeatures(QgsFeatureRequest(rect))
        )
        distance, sample = min(hits, default=(float("inf"), None))
        return sample if distance <= (tolerance if self.points else 1e-10) else None

    def check_area(self, area, exclude=None):
        if area.isEmpty() or not area.isGeosValid() or area.area() <= 0:
            raise ValueError(tr("A área não forma uma geometria válida."))
        if self.layer is None:
            return
        request = QgsFeatureRequest(area.boundingBox())
        for row in self.layer.getFeatures(request):
            if row["sample"] == exclude:
                continue
            other = row.geometry()
            if area.intersects(other) and not area.touches(other):
                raise ValueError(
                    tr("Há sobreposição com outra área. Revise a geometria ou a tolerância.")
                )

    def _build(self, block):
        kind = "Point" if self.points else "MultiPolygon"
        layer = QgsVectorLayer(
            f"{kind}?field=sample:string(128)&field=code:string(128)&index=yes", "FGI", "memory"
        )
        layer.setCrs(self.crs)
        categories = [
            QgsRendererCategory(
                "", _symbol("#f5f6f7", 125 if self.points else 0, self.points), tr("Pendente")
            )
        ]
        for c in self.campaign.config["classes"]:
            opacity = c.get("opacity", 77)
            symbol = _symbol(c["color"], max(185, opacity) if self.points else opacity, self.points)
            categories.append(QgsRendererCategory(c["code"], symbol, c["name"]))
        layer.setRenderer(QgsCategorizedSymbolRenderer("code", categories))
        fids = {}
        batch = []

        def insert():
            ok, records = layer.dataProvider().addFeatures(batch)
            if not ok:
                raise ValueError(tr("Falha ao desenhar as amostras."))
            fids.update((r["sample"], r.id()) for r in records)
            batch.clear()

        for sample in self.campaign.samples(block):
            f = QgsFeature(layer.fields())
            geom = geometry(sample["wkb"])
            if not self.points:
                geom.convertToMultiType()
            f.setGeometry(geom)
            f.setAttributes([sample["id"], sample["code"] or ""])
            batch.append(f)
            if len(batch) >= 1000:
                insert()
        if batch:
            insert()
        layer.updateExtents()
        self.fids = fids
        return layer

    def _raster(self, key):
        if key in self.rasters:
            return self.rasters[key]
        source = self.sources[key]
        provider, uri = layer_spec(source)
        if provider == "project":
            if not uri:
                return None
            for layer in QgsProject.instance().mapLayers().values():
                if isinstance(layer, QgsRasterLayer) and uri in (layer.id(), layer.name()):
                    self.rasters[key] = layer.clone()
                    return self.rasters[key]
            raise ValueError(tr("A camada de referência não está aberta no projeto."))
        raster = QgsRasterLayer(uri, source["name"], provider)
        if not raster.isValid():
            raise ValueError(
                tr(
                    "Não foi possível abrir a fonte {name}. Verifique a configuração.",
                    name=source["name"],
                )
            )
        self.rasters[key] = raster
        return raster

    def _other_layers(self):
        owned = [self.layer, *self.rasters.values()]
        return [layer for layer in self.canvas.layers() if layer not in owned]

    def _set_layers(self, layers):
        # O mapa principal do QGIS sinaliza edição do projeto ao trocar camadas temporárias.
        with QgsProject.blockDirtying(QgsProject.instance()):
            self.canvas.setLayers(layers)

    def _display(self, source_id, layer):
        if self.canvas.theme():
            raise ValueError(tr("Desvincule o tema do mapa antes de inspecionar."))
        raster = self._raster(source_id)
        others = self._other_layers()
        layers = [item for item in (layer, raster) if item is not None]
        # As camadas temporárias pertencem ao painel e não devem ser gravadas no projeto.
        layers.extend(item for item in others if item not in layers)
        self._set_layers(layers)
        self.showing = source_id
        self.layer = layer

    def can_classify(self):
        if not self.visible or self.closed or self.canvas.theme() or self.showing != self.campaign.source_id:
            return False
        raster = self.rasters.get(self.showing)
        source = self.sources[self.showing]
        if raster is None and (source["kind"] != "project" or source.get("uri")):
            return False
        layers = self.canvas.layers()
        return all(
            not sip.isdeleted(layer) and layer in layers
            for layer in (self.layer, raster)
            if layer is not None
        )

    def show(self, changed=None, rebuild=False, zoom=False):
        current = self.campaign.current
        self.source_id = self.campaign.source_id
        key = (current["block"] if current else None, self.source_id)
        if rebuild or key != self.key:
            layer = self._build(key[0]) if current else None
            self._display(self.source_id, layer)
            self.key = key
        elif not self.can_classify():
            self._display(self.source_id, self.layer)
        elif changed and changed["id"] in self.fids:
            result = self.campaign.observation(changed["id"], self.source_id)
            attrs = {1: result["code"] if result else ""}
            self.layer.dataProvider().changeAttributeValues({self.fids[changed["id"]]: attrs})
            self.layer.triggerRepaint()
        if not self.visible:
            self.tool.start("pick")
        self.visible = True
        if not current:
            self.active.reset(self.type)
            reference = self.rasters.get(self.source_id)
            if reference and not self.zoomed:
                self.canvas.setExtent(
                    self._transform(reference.crs(), self._canvas_crs()).transformBoundingBox(
                        reference.extent()
                    )
                )
                self.zoomed = True
            self.canvas.refresh()
            return
        geom = geometry(current["wkb"])
        self.active.setToGeometry(geom, self.crs)
        self.active.show()
        center = self._transform(self.crs, self._canvas_crs()).transform(geom.centroid().asPoint())
        if zoom or not self.zoomed:
            if self.points:
                self.canvas.setCenter(center)
                self.canvas.zoomScale(2000)
            else:
                rect = self._transform(self.crs, self._canvas_crs()).transformBoundingBox(
                    geom.boundingBox()
                )
                rect.scale(4 if zoom else 12)
                self.canvas.setExtent(rect)
            self.zoomed = True
        elif not self.canvas.extent().contains(center):
            self.canvas.setCenter(center)
        self.canvas.refresh()

    def compare(self, enabled, reference=None):
        if enabled:
            keys = list(self.sources)
            if len(keys) < 2:
                raise ValueError(tr("Configure pelo menos duas fontes para comparar."))
            reference = reference or keys[(keys.index(self.source_id) + 1) % len(keys)]
        else:
            reference = self.source_id
        self._display(reference, self.layer)
        self.canvas.refresh()

    def hide(self):
        if self.closed:
            return
        if self.canvas.mapTool() == self.tool:
            if self.original_tool is not None and not sip.isdeleted(self.original_tool):
                self.canvas.setMapTool(self.original_tool)
            else:
                self.canvas.unsetMapTool(self.tool)
        self.active.hide()
        self._set_layers(self._other_layers())
        self.showing = None
        self.visible = False

    def close(self):
        if self.closed:
            return
        self.hide()
        self.closed = True
        for band in (self.active, self.tool.line):
            self.canvas.scene().removeItem(band)
        self.tool.deleteLater()
        self.rasters.clear()
        self.layer = None

    def side_by_side(self, parent, reference):
        from .comparison import ComparisonDialog

        if not self.campaign.current or not reference:
            raise ValueError(tr("Escolha uma amostra e duas fontes para comparar."))
        layers = []
        for key in (self.source_id, reference):
            raster = self._raster(key)
            layers.append([raster] if raster is not None else self._other_layers())
        dialog = ComparisonDialog(parent, self, reference, layers)
        try:
            dialog.exec()
        finally:
            dialog.stop()
            dialog.deleteLater()
