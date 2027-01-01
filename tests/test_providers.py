import unittest
from urllib.parse import parse_qs, urlparse

from src.providers import (
    ESRI,
    GOOGLE,
    capture_metadata,
    catalog,
    default_config,
    earth_url,
    layer_spec,
    metadata_query,
    parse_template,
    validate_sources,
)


class ProviderTests(unittest.TestCase):
    def test_earth_is_a_coordinate_link_only(self):
        url = urlparse(earth_url(-16.01, -49.23))
        self.assertEqual(url.netloc, "earth.google.com")
        self.assertTrue(url.path.startswith("/web/@-16.01000000,-49.23000000,"))
        self.assertNotIn("vt/lyrs", url.path)
        for point in [(91, 0), (0, 181), (float("nan"), 5)]:
            with self.assertRaises(ValueError):
                earth_url(*point)

    def test_xyz_round_trip(self):
        kind, uri = layer_spec(GOOGLE)
        self.assertEqual(kind, "wms")
        self.assertEqual(parse_qs(uri)["url"], ["https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}"])
        self.assertIsNone(metadata_query(GOOGLE, 0, 0, 19))
        self.assertIn("MapServer/9/query", metadata_query(ESRI, 0, 0, 19))

    def test_qgis_service_uris_survive_configuration_round_trip(self):
        import json

        from src.jobs import encode_template

        services = [
            ("wms", "crs=EPSG:3857&layers=map&styles=&url=https://example.org/wms"),
            ("wms", "layers=map&tileMatrixSet=GoogleMapsCompatible&url=https://example.org/wmts"),
            ("arcgismapserver", "url='https://example.org/arcgis/rest/services/Imagery/MapServer'"),
        ]
        config = default_config()
        for number, (provider, uri) in enumerate(services):
            config["sources"].append(
                {"kind": provider, "uri": uri, "id": str(number), "name": f"Cartografia {number}"}
            )
        sources = parse_template(json.loads(encode_template(config)))["sources"]
        self.assertEqual([layer_spec(source) for source in sources[2:]], services)
        for source in sources[2:]:
            self.assertIsNone(metadata_query(source, -16, -49, 18))
        with self.assertRaises(ValueError):
            parse_template(config, remote=True)

    def test_wayback_uses_release_and_actual_metadata_layer(self):
        source = dict(ESRI, kind="wayback", uri="12")
        layer = "https://metadata.maptiles.arcgis.com/arcgis/rest/services/World_Imagery_Metadata_2025_r01/MapServer"
        data = catalog(
            {"12": {"itemTitle": "World Imagery (Wayback 2025-01-23)", "metadataLayerUrl": layer}}
        )
        self.assertIn("/12/{z}/{y}/{x}", parse_qs(layer_spec(source)[1])["url"][0])
        self.assertEqual(data["12"]["publication"], "2025-01-23")
        url = metadata_query(source, -16, -49, 19, data)
        self.assertIn(layer + "/4/query", url)
        self.assertEqual(parse_qs(urlparse(url).query)["geometry"], ["-49,-16"])
        self.assertIsNone(capture_metadata({"features": []}))
        self.assertIsNone(capture_metadata({"features": [{"attributes": {"SRC_DATE": 20250230}}]}))
        meta = capture_metadata({"features": [{"attributes": {"SRC_DATE": 20240710, "SRC_RES": 0.3}}]})
        self.assertEqual(meta["date"], "2024-07-10")
        self.assertEqual(meta["resolution"], 0.3)

    def test_catalog_ignores_invalid_releases_without_losing_valid_imagery(self):
        layer = "https://metadata.maptiles.arcgis.com/arcgis/rest/services/Imagery/MapServer"
        good = {"itemTitle": "Wayback 2021-04-02", "metadataLayerUrl": layer}
        self.assertEqual(
            catalog(
                {
                    "12": good,
                    "13": None,
                    "14": dict(good, itemTitle="Wayback 2021-02-30"),
                    "15": dict(good, metadataLayerUrl="http://example.org/MapServer"),
                    "16": dict(good, itemTitle=None),
                }
            ),
            {"12": {"publication": "2021-04-02", "layer": layer}},
        )
        for value in (None, [], {"42": {}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                catalog(value)

    def test_metadata_rejects_conflicting_dates_and_service_failures(self):
        features = [{"attributes": {"SRC_DATE": value}} for value in (20210101, 20220202)]
        for data in ({"error": {"code": 503}}, {"features": features}, {"features": None}, None):
            with self.subTest(data=data), self.assertRaises(ValueError):
                capture_metadata(data)
        self.assertIsNone(capture_metadata({"features": [{"attributes": {"SRC_DATE": 29990101}}]}))

    def test_credentials_and_malformed_sources(self):
        for uri in [
            "file:///tmp/{z}/{x}/{y}",
            "https://example.com",
            "https://example.org/{x}/{y}/{z}?token=x",
            "https://u:p@example.org/{x}/{y}/{z}",
        ]:
            with self.assertRaises(ValueError):
                validate_sources([dict(GOOGLE, uri=uri)])

    def test_legacy_json(self):
        config = parse_template(
            {
                "inspectionConfig": '{"classes":[{"class":"A","selected":true,"rgba":"255,10,15,77"}],"cell_size":12}'
            }
        )
        self.assertEqual(config["classes"][0]["color"], "#ff0a0f")
        self.assertEqual(config["classes"][0]["opacity"], 77)
        self.assertTrue(config["classes"][0]["selected"])
        self.assertEqual(config["cell_size"], 12)
        with self.assertRaises(ValueError):
            parse_template({"classes": [{"class": "A", "rgba": "0,200,999,100"}]})

    def test_templates_do_not_overwrite_interpreter_or_paths_remotely(self):
        config = dict(default_config(), input="/unsafe", interpreter="outra pessoa")
        parsed = parse_template(config, remote=True)
        self.assertNotEqual(parsed["input"], "/unsafe")
        self.assertFalse(parsed["interpreter"])
        with self.assertRaises(ValueError):
            parse_template(dict(config, sources=[dict(ESRI, kind="raster", uri="/private")]), remote=True)

    def test_legacy_esri_zoom_applies_to_tiles_and_metadata(self):
        model = parse_template({"esriMaxZoom": 17, "inspectionConfig": {"classes": [{"class": "Mata"}]}})
        esri = model["sources"][0]
        self.assertEqual(parse_qs(layer_spec(esri)[1])["zmax"], ["17"])
        self.assertIn("/11/query", metadata_query(esri, -16, -49, 19))
        with self.assertRaises(ValueError):
            validate_sources([dict(esri, max_zoom=100)])
