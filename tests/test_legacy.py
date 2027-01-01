import tempfile
import unittest
from pathlib import Path

from osgeo import ogr, osr

from src.campaign import Campaign
from src.jobs import import_campaign
from src.legacy import legacy_config, legacy_samples


class LegacyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "0_maria.gpkg")

    def dataset(self, first):
        ds = ogr.GetDriverByName("GPKG").CreateDataSource(self.path)
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(3857)
        layer = ds.CreateLayer("old", crs, ogr.wkbPolygon)
        for key in (
            "id",
            f"{first}_class",
            "google_class",
            f"{first}_image_start_date",
            f"{first}_image_end_date",
            "google_image_start_date",
            f"same_image_{first}_google",
        ):
            layer.CreateField(ogr.FieldDefn(key, ogr.OFTString))
        f = ogr.Feature(layer.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt("POLYGON ((0 0, 1 0, 0 1, 0 0))"))
        for i, value in enumerate(
            ("7", "NATURAL", "OTHERS", "2021-01-15", "2021-04-01", "2000-01-01", "1")
        ):
            f.SetField(i, value)
        layer.CreateFeature(f)
        f.SetFID(-1)
        f.SetField(0, "8")
        f.SetFieldNull(2)
        layer.CreateFeature(f)

    def check_data(self, first):
        self.dataset(first)
        path = Path(self.path)
        before = path.read_bytes()
        config = legacy_config(self.path)
        self.assertEqual(config["interpreter"], "maria")
        c = Campaign.create(str(path.with_suffix(".fgi")), config, legacy_samples(config))
        self.addCleanup(c.close)
        self.assertEqual(c.progress(), (3, 4))
        self.assertEqual(c.current["block"], "0")
        self.assertEqual(c.current["id"], "8")
        self.assertEqual(c.observation("7", first)["metadata"]["end_date"], "2021-04-01")
        self.assertTrue(c.observation("7", "google")["metadata"]["unknown_date"])
        self.assertTrue(c.observation("7", first)["metadata"]["same_image"])
        self.assertEqual(before, path.read_bytes())

    def test_esri(self):
        self.check_data("esri")

    def test_bing(self):
        self.check_data("bing")

    def test_interrupted_import_and_resume_review_without_altering_original(self):
        self.dataset("bing")
        path = Path(self.path)
        before = path.read_bytes()
        destination = path.with_suffix(".fgi")
        with self.assertRaises(InterruptedError):
            import_campaign(destination, self.path, lambda: destination.exists())
        self.assertFalse(destination.exists())
        import_campaign(destination, self.path, lambda: False)
        campaign = Campaign.open(destination)
        self.addCleanup(campaign.close)
        (missing,) = campaign.review("pending")
        self.assertEqual((missing["id"], missing["source"]), ("8", "google"))
        campaign.classify("1", {"unknown_date": True, "review": True})
        self.assertEqual(campaign.progress(), (4, 4))
        self.assertEqual(len(campaign.review("undated")), 2)
        self.assertTrue(campaign.undo())
        self.assertEqual(campaign.review("pending"), [missing])
        self.assertEqual(path.read_bytes(), before)
