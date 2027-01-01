from qgis.core import Qgis, QgsGeometry
from qgis.gui import QgsMapCanvas, QgsMapToolPan, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from .i18n import display_date, tr
from .widgets import apply_theme


class ComparisonDialog(QDialog):
    def __init__(self, parent, view, reference, layers):
        super().__init__(parent)
        self.setWindowTitle(tr("FGI | Comparação temporal"))
        self.resize(960, 530)
        apply_theme(self, parent.property("fgiTheme") or "system")
        layout = QHBoxLayout(self)
        self.maps = []
        self.tools = []
        self.bands = []
        self.syncing = False
        current = view.campaign.current
        sample = QgsGeometry()
        sample.fromWkb(current["wkb"])
        for index, source_id in enumerate((view.source_id, reference)):
            observation = view.campaign.observation(current["id"], source_id) or {}
            metadata = observation.get("metadata", {})
            if index == 0:
                metadata = parent.metadata()
            captured = metadata.get("date")
            stamp = display_date(captured) if captured else tr("Sem data de captura")
            caption = QLabel()
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setText(f"{'AB'[index]} · {view.sources[source_id]['name']}  |  {stamp}")
            caption.setWordWrap(True)
            panel = QVBoxLayout()
            panel.addWidget(caption)
            canvas = QgsMapCanvas(self)
            canvas.setDestinationCrs(view.canvas.mapSettings().destinationCrs())
            canvas.setLayers(layers[index])
            canvas.setExtent(view.canvas.extent())
            tool = QgsMapToolPan(canvas)
            canvas.setMapTool(tool)
            band = QgsRubberBand(canvas, view.type)
            band.setStrokeColor(QColor("#edb268"))
            band.setFillColor(QColor(245, 190, 110, 20))
            band.setWidth(2)
            if view.type == Qgis.GeometryType.Point:
                band.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
                band.setIconSize(16)
            band.setToGeometry(sample, view.crs)
            panel.addWidget(canvas, 1)
            layout.addLayout(panel, 1)
            self.maps.append(canvas)
            self.tools.append(tool)
            self.bands.append(band)
        for i, canvas in enumerate(self.maps):
            canvas.extentsChanged.connect(lambda i=i: self.sync(i))

    def sync(self, index):
        if self.syncing:
            return
        self.syncing = True
        try:
            source, target = self.maps[index], self.maps[1 - index]
            target.setCenter(source.center())
            target.zoomScale(source.scale())
            target.refresh()
        finally:
            self.syncing = False

    def stop(self):
        self.syncing = True
        for canvas in self.maps:
            canvas.stopRendering()
            canvas.setLayers([])
