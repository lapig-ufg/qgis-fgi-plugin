import csv
import errno
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from osgeo import gdal, ogr

from src.campaign import Campaign
from src.output import export_campaign
from src.spatial import generate_samples, segment, spatial_ref


def _sample(number, wkt, observations):
    geom = ogr.CreateGeometryFromWkt(wkt)
    return dict(id=str(number), block="8", wkb=bytes(geom.ExportToWkb()), observations=observations)


class OutputTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = self.root / "resultados"
        self.config = dict(
            mode="areas",
            method="import",
            crs="EPSG:3857",
            name="../Inspeção",
            cell_size=1,
            interpreter="Lúcia",
            sources=[
                dict(id="a", name="../Verão", kind="raster", uri="/privado"),
                dict(id="b", name="../Verao", kind="project", required=False),
            ],
            classes=[
                dict(name="Pasto", code="P", color="#008800"),
                dict(name="Lavoura", code="1", color="#aa7744"),
            ],
        )
        metadata = dict(
            date="2020-01-01", comment="=2+3", unknown_date=False, same_image=True, sensor="A"
        )
        self.samples = [
            _sample(1, "POLYGON ((0 0,2 0,2 2,0 2,0 0))", {"a": dict(code="P", metadata=metadata)}),
            _sample(2, "POLYGON ((2 0,4 0,4 2,2 2,2 0))", {"b": dict(code="1")}),
        ]

    def campaign(self):
        result = Campaign.create(str(self.root / "dados.fgi"), self.config, self.samples)
        self.addCleanup(result.close)
        return result

    def test_consolidated_and_csv_round_trip(self):
        campaign = self.campaign()
        package, table = export_campaign(campaign, self.output, per_source=False, csv=True)
        self.assertTrue(Path(package).is_relative_to(self.output))
        ds = ogr.Open(package)
        self.assertEqual(ds.GetLayerCount(), 2)
        layer = ds.GetLayer(0)
        self.assertEqual(layer.GetFeatureCount(), 2)
        self.assertEqual(len(json.loads(layer.GetMetadataItem("FGI_CLASSES"))), 2)
        self.assertEqual(layer.GetSpatialRef().GetAuthorityCode(None), "3857")
        first = layer.GetNextFeature()
        self.assertEqual(first["block_id"], "8")
        self.assertEqual(first["class_code"], "P")
        self.assertEqual(first["class_name"], "Pasto")
        self.assertEqual(first["same_image"], 1)
        self.assertEqual(first["unknown_date"], 0)
        self.assertEqual(first["date"], "2020-01-01")
        self.assertEqual(first["interpreter"], "Lúcia")
        self.assertEqual(first["sensor"], "A")
        self.assertEqual(json.loads(first["metadata"])["sensor"], "A")
        self.assertEqual(first.GetGeometryRef().GetArea(), 4)
        self.assertIsNone(layer.GetNextFeature()["class_code"])
        ds = None
        with open(table, encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["comment"], "'=2+3")
        self.assertNotIn("/privado", str(rows))
        self.assertEqual(rows[0]["crs"], "EPSG:3857")
        self.assertTrue(ogr.CreateGeometryFromWkt(rows[0]["wkt"]).IsValid())
        second = export_campaign(campaign, self.output, per_source=False)
        self.assertNotEqual(package, second[0])
        self.assertTrue(Path(package).is_file())

    def test_separate_sources_geotiff_legend_and_pending(self):
        campaign = self.campaign()
        left, right, left_tif, right_tif = export_campaign(campaign, self.output, geotiff=True)
        for path in (left, right):
            ds = ogr.Open(path)
            self.assertEqual(ds.GetLayerCount(), 1)
            self.assertEqual(ds.GetLayer(0).GetFeatureCount(), 2)
        ds = None
        for path, source in ((left_tif, "a"), (right_tif, "b")):
            ds = gdal.Open(path)
            self.assertEqual(ds.GetMetadataItem("SOURCE_ID"), source)
            legend = json.loads(ds.GetMetadataItem("FGI_CLASSES"))
            self.assertEqual({x["code"]: x["value"] for x in legend}, {"P": 2, "1": 1})
            self.assertEqual(ds.GetGeoTransform(), (0, 1, 0, 2, 0, -1))
            band = ds.GetRasterBand(1)
            blank = band.GetNoDataValue()
            expected = (2, 2, blank, blank) if source == "a" else (blank, blank, 1, 1)
            self.assertEqual(struct.unpack("4i", band.ReadRaster(0, 0, 4, 1)), expected)
            ds = None

    def test_complete_zip_has_only_final_results_and_readable_layers(self):
        campaign = self.campaign()
        options = dict(per_source=True, csv=True, geotiff=True, archive=True)
        (first,) = export_campaign(campaign, self.output, **options)
        (second,) = export_campaign(campaign, self.output, **options)
        self.assertNotEqual(first, second)
        for delivery in (Path(first), Path(second)):
            self.assertEqual(delivery.name, "inspecao_inspecao.zip")
            self.assertEqual(list(delivery.parent.iterdir()), [delivery])
            with ZipFile(delivery) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(
                    sorted(archive.namelist()),
                    [
                        "fonte_1_verao.gpkg",
                        "fonte_1_verao.tif",
                        "fonte_2_verao.gpkg",
                        "fonte_2_verao.tif",
                        "inspecao.csv",
                    ],
                )
                self.assertTrue(all(info.compress_type == ZIP_DEFLATED for info in archive.infolist()))
                table = archive.read("inspecao.csv").decode("utf-8-sig").splitlines()
                self.assertEqual(len(list(csv.DictReader(table))), 4)
                archive.extractall(self.root / "aberto")
            package = ogr.Open(str(self.root / "aberto/fonte_1_verao.gpkg"))
            self.assertEqual(package.GetLayerCount(), 1)
            self.assertEqual(package.GetLayer(0).GetFeatureCount(), 2)
            raster = gdal.Open(str(self.root / "aberto/fonte_2_verao.tif"))
            self.assertEqual(raster.GetMetadataItem("SOURCE_ID"), "b")
            package = raster = None

    def test_custom_zip_can_contain_only_the_combined_geopackage(self):
        (path,) = export_campaign(self.campaign(), self.output, per_source=False, archive=True)
        with ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ["inspecao.gpkg"])
            self.assertIsNone(archive.testzip())

    def test_denied_export_does_not_retry_or_remove_existing_files(self):
        campaign = self.campaign()
        self.output.mkdir()
        original = self.output / "original.csv"
        original.write_bytes(b"data")
        mkdir = Path.mkdir

        def deny_subfolder(path, *args, **kwargs):
            if path == self.output:
                return mkdir(path, *args, **kwargs)
            raise PermissionError(errno.EACCES, "Access denied")

        with patch.object(Path, "mkdir", autospec=True, side_effect=deny_subfolder) as create:
            with self.assertRaises(PermissionError):
                export_campaign(campaign, self.output, archive=True)
            self.assertEqual(len([c for c in create.call_args_list if c.args[0].parent == self.output]), 1)
        self.assertEqual(list(self.output.iterdir()), [original])
        self.assertEqual(original.read_bytes(), b"data")

    def test_full_volume_when_gdal_cannot_create_a_geopackage(self):
        campaign = self.campaign()
        with (
            patch("src.output._package", side_effect=OSError("GeoPackage")),
            patch("shutil.disk_usage") as usage,
            self.assertRaises(OSError) as failure,
        ):
            usage.return_value.free = 0
            export_campaign(campaign, self.output, per_source=False, archive=True)
        self.assertEqual(failure.exception.errno, errno.ENOSPC)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_cancel_during_compression_and_disk_failure_remove_partial_deliveries(self):
        campaign = self.campaign()
        (existing,) = export_campaign(campaign, self.output, per_source=False)
        original = Path(existing).read_bytes()

        def compressing():
            return any(self.output.glob("*/*.part"))

        with self.assertRaises(InterruptedError):
            export_campaign(campaign, self.output, archive=True, cancel=compressing)
        with patch.object(ZipFile, "open", side_effect=OSError("disk full")), self.assertRaises(OSError):
            export_campaign(campaign, self.output, archive=True)
        self.assertEqual(list(self.output.iterdir()), [Path(existing).parent])
        self.assertEqual(Path(existing).read_bytes(), original)

    def test_geotiff_matches_reference_pixels(self):
        path = str(self.root / "grade.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 200, 100, 1, gdal.GDT_Byte)
        ds.SetGeoTransform((-50, 0.5, 0, 25, 0, -0.5))
        ds.SetProjection(spatial_ref("EPSG:3857").ExportToWkt())
        ds = None
        self.config.update(input=path, method="segment")
        _, first, _ = export_campaign(self.campaign(), self.output, per_source=False, geotiff=True)
        ds = gdal.Open(first)
        self.assertEqual(ds.GetGeoTransform(), (0, 0.5, 0, 2, 0, -0.5))
        self.assertEqual((ds.RasterXSize, ds.RasterYSize), (8, 4))

    def test_cancel_and_error_leave_no_output(self):
        campaign = self.campaign()
        flags = iter([False, False, False, False, True])
        with self.assertRaises(InterruptedError):
            export_campaign(campaign, self.output, cancel=lambda: next(flags))
        self.assertEqual(list(self.output.iterdir()), [])
        campaign.config.update(mode="points")
        with self.assertRaises(ValueError):
            export_campaign(campaign, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_sparse_geographic_raster_stays_aligned(self):
        path = str(self.root / "referencia.tif")
        ds = gdal.GetDriverByName("GTiff").Create(
            path,
            180000,
            125000,
            1,
            gdal.GDT_Byte,
            options=["SPARSE_OK=YES", "TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=YES"],
        )
        transform = (-74, 0.000269494585236, 0, 5.25, 0, -0.000269494585236)
        ds.SetGeoTransform(transform)
        ds.SetProjection(spatial_ref("EPSG:4326").ExportToWkt())
        ds.GetRasterBand(1).SetNoDataValue(0)
        ds.GetRasterBand(1).WriteRaster(91000, 64000, 2, 2, bytes([2] * 4))
        ds = None
        x, y = gdal.ApplyGeoTransform(transform, 91000.5, 64000.5)
        self.samples = [
            dict(id="1", block="1", wkb=segment(path, x, y, 0), observations={"a": dict(code="1")})
        ]
        self.config.update(input=path, crs="EPSG:4326", method="segment")
        _, first, blank = export_campaign(self.campaign(), self.output, per_source=False, geotiff=True)
        for tif, classified in ((first, True), (blank, False)):
            ds = gdal.Open(tif)
            self.assertEqual((ds.RasterXSize, ds.RasterYSize), (2, 2))
            origin = gdal.ApplyGeoTransform(transform, 91000, 64000)
            self.assertEqual(ds.GetGeoTransform()[::3], tuple(origin))
            band = ds.GetRasterBand(1)
            pixel = 1 if classified else band.GetNoDataValue()
            self.assertEqual(struct.unpack("4i", band.ReadRaster()), (pixel,) * 4)
            ds = None

    def test_points(self):
        self.samples = [_sample(1, "POINT (2 8)", {})]
        self.config.update(mode="points")
        first, _ = export_campaign(self.campaign(), self.output)
        ds = ogr.Open(first)
        self.assertEqual(ds.GetLayer(0).GetGeomType(), ogr.wkbPoint)

    def test_import_exported_polygons_keeps_the_block(self):
        first, _ = export_campaign(self.campaign(), self.output)
        samples = list(generate_samples(dict(self.config, input=first)))
        self.assertEqual([s["block"] for s in samples], ["8", "8"])

    def test_reimported_points_keep_their_block_for_search(self):
        self.config.update(mode="points", method="import")
        self.samples = [_sample(1, "POINT (2 8)", {}), _sample(2, "POINT (3 9)", {})]
        first, _ = export_campaign(self.campaign(), self.output)
        config = dict(self.config, input=first)
        reopened = Campaign.create(self.root / "pontos.fgi", config, generate_samples(config))
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.find_block("8"))
        self.assertEqual([row["id"] for row in reopened.samples("8")], ["1", "2"])
