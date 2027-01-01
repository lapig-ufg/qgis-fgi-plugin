import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer
from qgis.gui import QgsMapCanvas
from qgis.testing import start_app

from src.campaign import Campaign
from src.mapview import InspectionMap, geometry
from src.providers import default_config
from src.spatial import generate_samples, input_crs

APP = start_app()


class MapTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.canvas = QgsMapCanvas()
        self.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        self.base = QgsVectorLayer("Point?crs=EPSG:3857", "other", "memory")
        self.canvas.setLayers([self.base])
        self.config = config = dict(default_config(), method="grid")
        config.update(crs=input_crs(config["input"]), cell_size=500)
        config["sources"] = [dict(id="ref", name="Projeto", kind="project", uri="", required=True)]
        self.campaign = Campaign.create(
            os.path.join(root.name, "a.fgi"), config, generate_samples(config)
        )
        self.addCleanup(self.campaign.close)
        self.view = InspectionMap(self.canvas, self.campaign, Mock())
        self.addCleanup(self.view.close)

    def test_centroid_selection_and_reprojection(self):
        before = QgsProject.instance().count()
        self.view.show()
        lat, lon = self.view.coordinates()
        self.assertTrue(45 < lat < 46)
        self.assertTrue(-124 < lon < -123)
        self.assertEqual(self.canvas.layers()[-1], self.base)
        self.assertEqual(self.canvas.layers()[0].featureCount(), 4)
        first = self.campaign.current
        self.assertEqual(self.view.at(geometry(first["wkb"]).centroid().asPoint()), first["id"])
        self.campaign.classify("1", {})
        self.view.show(changed=first)
        self.assertEqual(self.view.layer.getFeature(self.view.fids[first["id"]])["code"], "1")
        self.assertEqual(QgsProject.instance().count(), before)
        self.view.close()
        self.assertEqual(self.canvas.layers(), [self.base])

    def test_invalid_wkb_rejected(self):
        with self.assertRaises(ValueError):
            geometry(b"invalid")
