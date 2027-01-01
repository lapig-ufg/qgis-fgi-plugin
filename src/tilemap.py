from uuid import uuid4

import numpy as np
from osgeo import gdal
from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsPalettedRasterRenderer,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)
from qgis.gui import QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor

from .grid import BrushStroke
from .i18n import tr
from .mapview import InspectionMap, geometry

# Grades densas usam uma prévia matricial. Os polígonos continuam disponíveis na exportação.
_VECTOR_LIMIT = 10000


class TileMap(InspectionMap):
    def __init__(self, iface, campaign, dispatch):
        super().__init__(iface.mapCanvas(), campaign, dispatch)
        self.iface = iface
        self.dispatch = dispatch
        self.group = None
        self.sources_group = None
        self.outlines = None
        self.mesh = None
        self.owned = set()
        self._preview_path = None
        self.syncing = False
        self.native_ids = {}
        self.last_pixels = None
        self.grid = self.cover = self.classified = None
        self.stroke = None
        self.preview = QgsRubberBand(self.canvas, Qgis.GeometryType.Polygon)
        self.preview.setStrokeColor(QColor(0, 0, 0, 0))
        self.tool.strokeCleared.connect(self.clear_stroke)
        self.previous_layer = iface.activeLayer()
        self.active.setFillColor(QColor(0, 0, 0, 0))

    def clear_stroke(self):
        self.stroke = None
        self.preview.reset(Qgis.GeometryType.Polygon)

    def begin_stroke(self, erase):
        if not self.can_paint():
            raise ValueError(tr("Verifique a fonte ativa antes de classificar."))
        self.stroke = BrushStroke(
            self.grid, self.cover, self.tool.brush_radius, self.classified if erase else None
        )
        color = QColor(self.tool.drag_color)
        color.setAlpha(145)
        self.preview.setFillColor(color)

    def extend_stroke(self, point):
        local = self.local(point)
        runs = self.stroke.extend((local.x(), local.y()))
        if not runs:
            return
        for first, last in runs:
            left, top, _, _ = self.grid.cell_bounds(first)
            _, _, right, bottom = self.grid.cell_bounds(last)
            geometry = QgsGeometry.fromRect(QgsRectangle(left, bottom, right, top))
            if self.cover is not None:
                geometry = geometry.intersection(self.clip)
            self.preview.addGeometry(geometry, self.crs, False)
        self.preview.updatePosition()
        self.preview.show()

    def _other_layers(self):
        return [
            layer
            for layer in self.canvas.layers()
            if not sip.isdeleted(layer) and layer.id() not in self.owned
        ]

    def can_paint(self):
        if not self.can_classify():
            return False
        if self.group is None or sip.isdeleted(self.group):
            return False
        raster = self.rasters.get(self.showing)
        for layer in (self.layer, raster):
            if layer is not None:
                node = self.group.findLayer(layer.id())
                if node is None or not node.isVisible():
                    return False
        return True

    def _register(self, layer, group, position=0):
        layer.setCustomProperty("skipMemoryLayersCheck", 1)
        layer.setCustomProperty("FGI/session", True)
        project = QgsProject.instance()
        project.addMapLayer(layer, False)
        self.owned.add(layer.id())
        node = group.insertLayer(position, layer)
        node.setExpanded(False)
        return node

    def _remove(self, layer):
        if layer is None or sip.isdeleted(layer):
            return
        key = layer.id()
        if key in self.owned:
            self.owned.remove(key)
            QgsProject.instance().removeMapLayer(key)

    def _setup(self):
        project = QgsProject.instance()
        self.group = project.layerTreeRoot().insertGroup(0, "FGI · " + self.campaign.config["name"])
        self.sources_group = self.group.addGroup(tr("Fontes de imagem"))
        self.sources_group.setIsMutuallyExclusive(True)
        for key, source in self.sources.items():
            try:
                raster = self._raster(key)
            except ValueError:
                if key == self.source_id:
                    raise
                continue
            if raster is not None:
                raster.setName(source["name"])
                self._register(raster, self.sources_group, len(self.sources_group.children()))
        self.sources_group.visibilityChanged.connect(self._source_visibility)
        layer = QgsVectorLayer("MultiPolygon?field=tile:string&index=yes", tr("Tiles"), "memory")
        layer.setCrs(self.crs)
        layer.renderer().setSymbol(
            QgsFillSymbol.createSimple(
                {"style": "no", "outline_color": "93,128,149,230", "outline_width": "0.42"}
            )
        )
        features = []
        for tile in self.campaign.tiles():
            f = QgsFeature(layer.fields())
            geom = geometry(tile["wkb"])
            geom.convertToMultiType()
            f.setGeometry(geom)
            f.setAttributes([tile["id"]])
            features.append(f)
            if len(features) >= 1000:
                self._add_features(layer, features)
        self._add_features(layer, features)
        layer.updateExtents()
        self.outlines = layer
        self._register(layer, self.group)
        layer.selectionChanged.connect(self._tile_selected)

    def _add_features(self, layer, rows):
        if rows and not layer.dataProvider().addFeatures(rows)[0]:
            raise ValueError(tr("Falha ao desenhar as amostras."))
        rows.clear()

    def _source_visibility(self, node):
        if self.syncing or not self.visible or self.closed or not node.itemVisibilityChecked():
            return
        for key, layer in self.rasters.items():
            if sip.isdeleted(layer) or self.showing == key:
                continue
            if self.sources_group.findLayer(layer.id()) == node:
                self.dispatch("source", key)
                break

    def tile_at(self, point):
        if sip.isdeleted(self.outlines):
            return None
        radius = self.campaign.config["cell_size"] * 0.001
        rect = QgsRectangle(
            point.x() - radius, point.y() - radius, point.x() + radius, point.y() + radius
        )
        for feature in self.outlines.getFeatures(QgsFeatureRequest(rect)):
            if feature.geometry().contains(point):
                return feature["tile"]
        return None

    def _tile_selected(self, selected, removed, clear):
        if len(selected) == 1 and self.visible and not self.syncing:
            tile = self.outlines.getFeature(next(iter(selected)))["tile"]
            self.outlines.removeSelection()
            self.dispatch("search", tile)

    def _native_selection(self, selected, removed, clear):
        if not selected or not self.visible or self.syncing:
            return
        layer, key, activation = self.layer, self.key, self.tool.activation

        def apply_selection():
            if self.visible and not self.closed and self.layer is layer and not sip.isdeleted(layer):
                pending = set(layer.selectedFeatureIds()).intersection(selected)
                if not pending:
                    return
                layer.deselect(list(pending))
                if self.key == key and self.tool.activation == activation:
                    indexes = [self.native_ids[fid] for fid in pending if fid in self.native_ids]
                    self.dispatch("paint_ids", indexes)

        QTimer.singleShot(0, apply_selection)

    def _mesh(self, grid, clip):
        left, right, bottom, top = grid.bounds
        if grid.rows + grid.cols > 100000:
            return None
        vertical = []
        horizontal = []
        for col in range(1, grid.cols):
            x = left + col * grid.size
            vertical.append([QgsPointXY(x, top), QgsPointXY(x, bottom)])
        for row in range(1, grid.rows):
            y = top - row * grid.size
            horizontal.append([QgsPointXY(left, y), QgsPointXY(right, y)])
        if not vertical and not horizontal:
            return None
        layer = QgsVectorLayer("MultiLineString", tr("Linhas da grade"), "memory")
        layer.setCrs(self.crs)
        tile = geometry(self.campaign.current["wkb"]) if clip else None
        # Recortar os dois eixos juntos fragmentaria as linhas em cada cruzamento.
        for lines in (vertical, horizontal):
            if not lines:
                continue
            geom = QgsGeometry.fromMultiPolylineXY(lines)
            if tile is not None:
                geom = geom.intersection(tile)
                if geom.isEmpty():
                    continue
                geom.convertToMultiType()
            f = QgsFeature(layer.fields())
            f.setGeometry(geom)
            self._add_features(layer, [f])
        layer.updateExtents()
        layer.renderer().setSymbol(QgsLineSymbol.createSimple({"color": "84,99,108,120", "width": "0.1"}))
        layer.setScaleBasedVisibility(True)
        # Uma célula ocupa aproximadamente quatro pixels de tela no limite de escala.
        layer.setMinimumScale(grid.size * 1000)
        return layer

    def _preview(self, grid, pixels, codes, name, path):
        entries = self.campaign.config["classes"]
        table = {entry["code"]: i for i, entry in enumerate(entries, 1)}
        values = np.unique(pixels)
        color_ids = np.asarray([table.get(codes[int(v)], 0) for v in values], dtype="<u4")
        image = color_ids[np.searchsorted(values, pixels)]
        ds = gdal.GetDriverByName("GTiff").Create(
            path, grid.cols, grid.rows, 1, gdal.GDT_UInt32, options=["COMPRESS=LZW"]
        )
        if ds is None:
            raise ValueError(tr("Falha ao desenhar as amostras."))
        ds.SetGeoTransform(grid.transform)
        ds.SetProjection(self.crs.toWkt())
        band = ds.GetRasterBand(1)
        if band.WriteRaster(0, 0, grid.cols, grid.rows, image.tobytes()):
            raise ValueError(tr("Falha ao desenhar as amostras."))
        band = ds = None
        layer = QgsRasterLayer(path, name, "gdal")
        if not layer.isValid():
            raise ValueError(tr("Falha ao desenhar as amostras."))
        palette = [QgsPalettedRasterRenderer.Class(0, QColor(0, 0, 0, 0), tr("Pendente"))]
        for item in entries:
            color = QColor(item["color"])
            color.setAlpha(item.get("opacity", 77))
            palette.append(QgsPalettedRasterRenderer.Class(table[item["code"]], color, item["name"]))
        layer.setRenderer(QgsPalettedRasterRenderer(layer.dataProvider(), 1, palette))
        return layer

    def _update_grid(self, block, new_tile):
        grid, cover, pixels, codes = self.campaign.display_grid()
        self.grid, self.cover = grid, cover
        self.classified = pixels != 0
        self.clip = geometry(self.campaign.current["wkb"]) if cover is not None else None
        name = tr("Células · tile {id}", id=block)
        dense = pixels.size > _VECTOR_LIMIT
        if not dense and not new_tile and self.last_pixels is not None:
            changes = {
                fid: {1: codes[int(pixels.flat[i])] or ""}
                for fid, i in self.native_ids.items()
                if pixels.flat[i] != self.last_pixels.flat[i]
            }
            if changes and not self.layer.dataProvider().changeAttributeValues(changes):
                raise ValueError(tr("Falha ao desenhar as amostras."))
            self.last_pixels = pixels
            self.layer.triggerRepaint()
            return
        old = self.layer
        old_path = self._preview_path
        path = None
        if dense:
            # No Windows, o renderizador pode manter a prévia anterior aberta após a troca de camada.
            path = f"/vsimem/fgi-{uuid4().hex}.tif"
            try:
                layer = self._preview(grid, pixels, codes, name, path)
            except Exception:
                self._discard_preview(path)
                raise
        else:
            layer = self._build(block)
            layer.setName(name)
            self.native_ids = {fid: int(key.partition(":")[2]) - 1 for key, fid in self.fids.items()}
            layer.selectionChanged.connect(self._native_selection)
        self.last_pixels = pixels if not dense else None
        checked = True
        if old is not None and not sip.isdeleted(old):
            node = self.group.findLayer(old.id())
            checked = node is None or node.itemVisibilityChecked()
        if new_tile:
            self._remove(self.mesh)
            self.mesh = self._mesh(grid, cover is not None) if dense else None
            if self.mesh is not None:
                self._register(self.mesh, self.group, 1)
        self.layer = layer
        self._preview_path = path
        self._register(layer, self.group, 2 if self.mesh else 1).setItemVisibilityChecked(checked)
        self.iface.setActiveLayer(layer)
        self._remove(old)
        self._discard_preview(old_path)

    @staticmethod
    def _discard_preview(path):
        if path:
            for name in (path, path + ".aux.xml"):
                if gdal.VSIStatL(name) is not None:
                    gdal.Unlink(name)

    def _display(self, source_id, layer):
        if self.canvas.theme():
            raise ValueError(tr("Desvincule o tema do mapa antes de inspecionar."))
        if source_id not in self.rasters:
            raster = self._raster(source_id)
            if raster is not None:
                raster.setName(self.sources[source_id]["name"])
                self._register(raster, self.sources_group, len(self.sources_group.children()))
        self.syncing = True
        try:
            with QgsProject.blockDirtying(QgsProject.instance()):
                for key, raster in self.rasters.items():
                    if sip.isdeleted(raster):
                        continue
                    node = self.sources_group.findLayer(raster.id())
                    if node is not None:
                        node.setItemVisibilityChecked(key == source_id)
            layers = [
                node.layer() for node in self.group.findLayers() if node.isVisible() and node.layer()
            ]
            self._set_layers(layers + self._other_layers())
            self.showing = source_id
        finally:
            self.syncing = False

    def show(self, changed=None, rebuild=False, zoom=False):
        current = self.campaign.current
        self.source_id = self.campaign.source_id
        block = current["block"]
        key = (block, self.source_id)
        if self.group is not None and any(
            obj is None or sip.isdeleted(obj)
            for obj in (self.group, self.sources_group, self.outlines, *self.rasters.values())
        ):
            self._release()
        if self.tool.points and self.key != key:
            self.tool.start(self.tool.mode)
        new_tile = (
            self.key is None or self.key[0] != block or self.layer is None or sip.isdeleted(self.layer)
        )
        with QgsProject.blockDirtying(QgsProject.instance()):
            if self.group is None:
                self._setup()
            if new_tile or rebuild or changed or key != self.key:
                self._update_grid(block, new_tile)
            if self.key is None:
                # A extensão automática da primeira camada deve preceder o enquadramento do tile.
                self.iface.layerTreeCanvasBridge().setCanvasLayers()
            self._display(self.source_id, self.layer)
            self.key = key
        if not self.visible:
            self.tool.start("pick")
        self.visible = True
        geom = geometry(current["wkb"])
        self.active.setToGeometry(geom, self.crs)
        self.active.show()
        if new_tile or zoom:
            extent = self._transform(self.crs, self._canvas_crs()).transformBoundingBox(
                geom.boundingBox()
            )
            extent.scale(1.09)
            self.canvas.setExtent(extent)
        self.canvas.refresh()

    def focus_cell(self, sample):
        tile, _, number = sample.partition(":")
        if tile != self.campaign.current["id"] or not number.isdecimal():
            return
        grid, cover, _, _ = self.campaign.display_grid()
        index = int(number) - 1
        cell = geometry(grid.cell_wkb(index, cover is not None and cover.flat[index] == 2))
        self.active.setToGeometry(cell, self.crs)
        rect = self._transform(self.crs, self._canvas_crs()).transformBoundingBox(cell.boundingBox())
        rect.scale(10)
        self.canvas.setExtent(rect)
        self.canvas.refresh()

    def _release(self):
        self.clear_stroke()
        self.grid = self.cover = self.classified = self.clip = None
        self.syncing = True
        project = QgsProject.instance()
        with QgsProject.blockDirtying(project):
            project.removeMapLayers([k for k in self.owned if project.mapLayer(k)])
            if self.group is not None and not sip.isdeleted(self.group):
                sources = self.sources_group
                if sources is not None and not sip.isdeleted(sources) and not sources.children():
                    self.group.removeChildNode(sources)
                if not self.group.children() and self.group.parent() is not None:
                    self.group.parent().removeChildNode(self.group)
        self.owned.clear()
        self.rasters.clear()
        self.native_ids.clear()
        self.last_pixels = None
        self._discard_preview(self._preview_path)
        self._preview_path = None
        self.group = self.sources_group = self.layer = self.mesh = self.outlines = self.key = None
        self.syncing = False

    def hide(self):
        if self.closed:
            return
        super().hide()
        self._release()
        if isinstance(self.previous_layer, (QgsVectorLayer, QgsRasterLayer)) and not sip.isdeleted(
            self.previous_layer
        ):
            self.iface.setActiveLayer(self.previous_layer)

    def close(self):
        if self.closed:
            return
        super().close()
        self.canvas.scene().removeItem(self.preview)
