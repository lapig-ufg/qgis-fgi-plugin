import configparser
import hashlib
import io
import json
import re
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from qgis.PyQt.QtGui import QIcon
from qgis.testing import start_app

from scripts import prepare_guide
from scripts.package_plugin import ROOT, build
from src.spatial import generate_samples

APP = start_app()


class GuidePreparationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.guide = self.root / "docs"
        self.index = self.guide / "index.html"
        package = io.BytesIO()
        with ZipFile(package, "w") as archive:
            archive.writestr("index.html", "FGI")
        self.data = package.getvalue()
        digest = patch.object(prepare_guide, "SHA256", hashlib.sha256(self.data).hexdigest())
        digest.start()
        self.addCleanup(digest.stop)

    @patch.object(prepare_guide, "urlopen")
    def test_fresh_checkout_and_existing_guide(self, download):
        download.return_value = io.BytesIO(self.data)
        prepare_guide.prepare(self.root)
        self.assertEqual(self.index.read_bytes(), b"FGI")
        self.index.write_bytes(b"local")
        prepare_guide.prepare(self.root)
        self.assertEqual(self.index.read_bytes(), b"local")
        download.assert_called_once_with(prepare_guide.URL, timeout=60)

    @patch.object(prepare_guide, "urlopen")
    def test_verified_local_archive_works_without_network(self, download):
        cache = self.root / "dist" / prepare_guide.ARCHIVE
        cache.parent.mkdir()
        cache.write_bytes(self.data)
        prepare_guide.prepare(self.root)
        self.assertEqual(self.index.read_bytes(), b"FGI")
        self.assertEqual(cache.read_bytes(), self.data)
        download.assert_not_called()

    @patch.object(prepare_guide, "urlopen")
    def test_invalid_download_is_not_extracted(self, download):
        for size, payload in ((len(self.data), self.data[:-1]), (1, self.data)):
            with self.subTest(size=size), patch.object(prepare_guide, "ARCHIVE_SIZE", size):
                download.return_value = io.BytesIO(payload)
                with self.assertRaises(ValueError):
                    prepare_guide.prepare(self.root)
                self.assertFalse(self.guide.exists())
                self.assertEqual(list((self.root / "dist").iterdir()), [])

    @patch.object(prepare_guide, "urlopen")
    def test_existing_directory_without_index_is_preserved(self, download):
        self.guide.mkdir()
        local = self.guide / "local.js"
        local.write_bytes(b"local")
        with self.assertRaises(FileExistsError):
            prepare_guide.prepare(self.root)
        self.assertEqual(local.read_bytes(), b"local")
        download.assert_not_called()


class PackageTests(unittest.TestCase):
    def test_portable_paths_and_permissions(self):
        reserved = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(\.|$)", re.I)
        with tempfile.TemporaryDirectory() as root, ZipFile(build(root)) as archive:
            names = set()
            for item in archive.infolist():
                name = unicodedata.normalize("NFD", item.filename).casefold()
                self.assertNotIn(name, names)
                names.add(name)
                self.assertEqual(item.external_attr >> 16, 0o100644)
                for part in item.filename.split("/"):
                    self.assertTrue(part)
                    self.assertNotRegex(part, r'[<>:"\\|?*\x00-\x1f]|[. ]$')
                    self.assertNotRegex(part, reserved)
                    self.assertLessEqual(len(part.encode("utf-8")), 255)

    def test_offline_guide_matches_installed_version_and_catalogs(self):
        prefix = "qgis-fgi-plugin/docs/"
        with tempfile.TemporaryDirectory() as root, ZipFile(build(root)) as archive:
            config = configparser.ConfigParser(interpolation=None)
            config.read_string(archive.read("qgis-fgi-plugin/metadata.txt").decode())
            info = config["general"]
            index = archive.read(prefix + "index.html").decode()
            self.assertNotIn(" data-video ", index)
            self.assertFalse(any(name.startswith(prefix + "videos/") for name in archive.namelist()))
            data = archive.read(prefix + "data.js").decode()
            script = archive.read(prefix + "guide.js").decode()
            self.assertIn(f'const version = "{info["version"]}"', data)
            for asset in re.findall(r'(?:src|href)="([^"#]+)"', index):
                self.assertIn(prefix + asset, archive.namelist())
            for asset in re.findall(r'"(assets/[^"]+)"', data):
                self.assertIn(prefix + asset, archive.namelist())
            names = data.split("const screenNames = [", 1)[1].split("]", 1)[0]
            screens = set(re.findall(r'"([a-z0-9-]+)"', names))
            self.assertTrue(screens)
            overview_keys = None
            for lang in ("pt", "en", "es", "fr"):
                with self.subTest(lang=lang):
                    source = archive.read(prefix + f"i18n/{lang}.js").decode()
                    self.assertNotRegex(source, r"(?i)exp[eé]rimental|prot[oó]t(ipo|ype)")
                    catalog = json.loads(source.split("=", 1)[1].strip().removesuffix(";"))
                    self.assertEqual(catalog["history"], info.get(f"changelog[{lang}]", info["changelog"]))
                    self.assertEqual(set(catalog["guide"]), set(re.findall(r"\bwords\.(\w+)", script)))
                    overview_keys = overview_keys or set(catalog["overview"])
                    self.assertEqual(set(catalog["overview"]), overview_keys)
                    for name in screens:
                        image = archive.read(prefix + f"assets/screens/{lang}/{name}.webp")
                        self.assertEqual(image[8:12], b"WEBP")

    def test_video_guide_chapters_and_local_files(self):
        directory = ROOT / "docs" / "videos"
        index = (directory.parent / "index.html").read_text(encoding="utf-8")
        self.assertIn("videos/player.js", index)
        self.assertNotIn("/serie.js", index)
        player = (directory / "player.js").read_text(encoding="utf-8")
        self.assertIn('preload="none"', player)
        self.assertLess(player.index('src="${file}.webm"'), player.index('src="${file}.mp4"'))
        series = {}
        for lang in ("pt", "en", "es", "fr"):
            source = (directory / lang / "serie.js").read_text(encoding="utf-8")
            self.assertTrue(source.startswith(f"window.fgiVideos.{lang} = "))
            series[lang] = json.loads(source.split("=", 1)[1].strip().removesuffix(";"))
            self.assertIn(f"?lang={lang}#videos/tiles", (directory / lang / "index.html").read_text(encoding="utf-8"))
        methods = {"tiles", "grid", "cells", "random", "regular", "pin", "points", "segment", "draw", "areas"}
        expected = methods | {"review", "start", "sources", "keys"}
        for lang, data in series.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(data["films"]), expected)
                self.assertEqual(data["labels"].keys(), series["pt"]["labels"].keys())
                self.assertTrue(all(value.strip() for value in data["labels"].values()))
        stages = {
            "pt": ["Início", "Campanha", "Fontes", "Classes", "Inspeção", "Revisão", "Exportação"],
            "en": ["Overview", "Campaign", "Sources", "Classes", "Inspection", "Review", "Export"],
            "es": ["Inicio", "Campaña", "Fuentes", "Clases", "Inspección", "Revisión", "Exportación"],
            "fr": ["Aperçu", "Campagne", "Sources", "Classes", "Inspection", "Révision", "Exportation"],
        }
        for key, original in series["pt"]["films"].items():
            for lang, data in series.items():
                with self.subTest(lang=lang, film=key):
                    film = data["films"][key]
                    self.assertTrue(film["title"].strip())
                    self.assertEqual(film["duration"], original["duration"])
                    for part in ("steps", "chapters"):
                        self.assertEqual([s["time"] for s in film[part]], [s["time"] for s in original[part]])
                    for step, translation in zip(original["steps"], film["steps"]):
                        self.assertTrue(translation["title"].strip())
                        self.assertTrue(translation["text"].strip())
                        if lang != "pt":
                            self.assertNotEqual(step["text"], translation["text"])
                    with (directory / lang / f"{key}.mp4").open("rb") as stream:
                        header = stream.read(1024)
                    self.assertEqual(header[4:8], b"ftyp")
                    self.assertIn(b"moov", header)
                    with (directory / lang / f"{key}.webm").open("rb") as stream:
                        header = stream.read(4096)
                    self.assertTrue(header.startswith(bytes.fromhex("1a45dfa3")))
                    self.assertIn(b"V_VP9", header)
                    self.assertIn(b"A_OPUS", header)
                    self.assertEqual((directory / lang / f"{key}.webp").read_bytes()[8:12], b"WEBP")
                    if key in methods:
                        self.assertEqual([chapter["name"] for chapter in film["chapters"]], stages[lang])
            with self.subTest(film=key):
                steps = [step["time"] for step in original["steps"]]
                chapters = [chapter["time"] for chapter in original["chapters"]]
                for times in (steps, chapters):
                    self.assertEqual(times[0], 0)
                    self.assertEqual(times, sorted(set(times)))
                    self.assertLess(times[-1], original["duration"])
                self.assertTrue(set(chapters).issubset(steps))

    def test_offline_examples_import_with_their_feature_ids(self):
        examples = (
            ("gpw-wri", "points", list(range(1, 11))),
            ("atlas-goiania", "areas", [80458, 81287, 82270]),
        )
        with tempfile.TemporaryDirectory() as root, ZipFile(build(root)) as archive:
            script = archive.read("qgis-fgi-plugin/docs/examples.js").decode()
            collections = json.loads(script.split("=", 1)[1].strip().removesuffix(";"))
            for name, mode, expected in examples:
                with self.subTest(name=name):
                    data = collections[mode]
                    self.assertEqual(data["name"], name)
                    path = Path(root, data["name"] + ".geojson")
                    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                    self.assertTrue(data["attribution"])
                    self.assertTrue(data["source"].startswith("https://"))
                    config = {"crs": "EPSG:4326", "mode": mode, "method": "import", "input": str(path)}
                    ids = [sample["id"] for sample in generate_samples(config)]
                    self.assertEqual(ids, list(map(str, expected)))
                    for feature in data["features"]:
                        fields = feature["properties"]
                        if mode == "points":
                            self.assertEqual(feature["geometry"]["coordinates"], [fields["x"], fields["y"]])
                            self.assertTrue(fields["sample_id"])
                            self.assertEqual(fields["class_label"], "Other land cover")
                        else:
                            self.assertEqual(feature["id"], fields["source_fid"])
                            self.assertTrue(fields["CLASSES"])

    def test_packaged_changelogs_keep_the_same_releases_and_entries(self):
        with tempfile.TemporaryDirectory() as root, ZipFile(build(root)) as archive:
            config = configparser.ConfigParser(interpolation=None)
            config.read_string(archive.read("qgis-fgi-plugin/metadata.txt").decode("utf-8"))
        info = config["general"]
        original = info["changelog"].splitlines()
        self.assertEqual(original[0], info["version"])
        self.assertIn("4.0.2", original)
        for language in ("pt", "es", "fr"):
            with self.subTest(language=language):
                entries = info[f"changelog[{language}]"].splitlines()
                self.assertEqual(len(entries), len(original))
                for source, localized in zip(original, entries):
                    if re.fullmatch(r"\d+(?:\.\d+)+", source):
                        self.assertEqual(localized, source)
                    else:
                        self.assertTrue(localized.strip())
                        self.assertNotEqual(localized, source)

    def test_clean_installable_package(self):
        with tempfile.TemporaryDirectory() as root:
            package = build(root)
            self.assertLessEqual(package.stat().st_size, 25_000_000)
            with ZipFile(package) as archive:
                self.assertIsNone(archive.testzip())
                self.assertEqual(len(archive.namelist()), len(set(archive.namelist())))
                self.assertIn("qgis-fgi-plugin/__init__.py", archive.namelist())
                self.assertEqual(archive.read("qgis-fgi-plugin/LICENSE").splitlines()[0], b"MIT License")
                for module in ("__init__.py", "qgis_fgi_plugin.py"):
                    header = archive.read(f"qgis-fgi-plugin/{module}").splitlines()[:2]
                    self.assertIn(b"# SPDX-License-Identifier: MIT", header)
                for path in archive.namelist():
                    self.assertTrue(path.startswith("qgis-fgi-plugin/"))
                    self.assertNotIn("..", path)
                    self.assertNotIn(".pyc", path)
                    self.assertFalse(set(Path(path).parts) & {"__pycache__", "__MACOSX", ".git"})
                    self.assertFalse(any(part.startswith(".") for part in Path(path).parts))
                    if path.endswith(".py"):
                        data = archive.read(path)
                        compile(data, path, "exec")
                        self.assertNotIn(b"from PyQt5", data)
                        self.assertNotIn(b"from PyQt6", data)
                    elif path.startswith("qgis-fgi-plugin/img/lucide/"):
                        self.assertRegex(path, r"^qgis-fgi-plugin/img/lucide/(LICENSE|[a-z0-9-]+\.svg)$")
                        if path.endswith(".svg"):
                            self.assertIn(b"<svg", archive.read(path))
                    elif path.startswith("qgis-fgi-plugin/i18n/"):
                        self.assertIn(Path(path).name, ("en.json", "es.json", "fr.json"))
                    elif path.startswith("qgis-fgi-plugin/docs/"):
                        self.assertRegex(
                            path,
                            r"^qgis-fgi-plugin/docs/(index\.html|guide\.css|(guide|data|examples)\.js|"
                            r"i18n/(pt|en|es|fr)\.js|assets/[a-z0-9-]+\.(png|webp)|"
                            r"assets/screens/(pt|en|es|fr)/[a-z0-9-]+\.webp)$",
                        )
                    else:
                        self.assertIn(
                            Path(path).name,
                            (
                                "icon.png",
                                "metadata.txt",
                                "LICENSE",
                                "default_tiles.gpkg",
                                "wri.png",
                                "lapig.png",
                                "ogh.png",
                                "atlas.png",
                            ),
                        )
                self.assertIn("qgis-fgi-plugin/img/lucide/LICENSE", archive.namelist())
                for lang in ("en", "es", "fr"):
                    self.assertIn(f"qgis-fgi-plugin/i18n/{lang}.json", archive.namelist())
                config = configparser.ConfigParser()
                config.optionxform = str
                config.read_string(archive.read("qgis-fgi-plugin/metadata.txt").decode("utf-8"))
                section = config["general"]
                self.assertTrue(
                    all(
                        section.get(k)
                        for k in (
                            "name",
                            "version",
                            "email",
                            "author",
                            "description",
                            "about",
                            "repository",
                            "tracker",
                            "qgisMinimumVersion",
                        )
                    )
                )
                self.assertNotIn("/", section["author"])
                self.assertNotIn("supportsQt6", section)
                self.assertEqual(section["qgisMinimumVersion"], "3.44")
                self.assertEqual(section["qgisMaximumVersion"], "4.99")
                self.assertIn("qgis-fgi-plugin/" + section["icon"], archive.namelist())
                self.assertFalse(QIcon(str(ROOT / section["icon"])).isNull())
                self.assertIn(section["version"], package.name)
            before = package.read_bytes()
            self.assertEqual(before, build(root).read_bytes())

    def test_qgis_runtime_and_reference_layer(self):
        from qgis.core import QgsProviderRegistry, QgsRasterLayer

        providers = QgsProviderRegistry.instance().providerList()
        for provider in ("ogr", "gdal", "wms"):
            self.assertIn(provider, providers)
        reference = QgsRasterLayer(str(ROOT / "test" / "tenbytenraster.asc"), "Referência")
        self.assertTrue(reference.isValid())
        self.assertIn(reference.crs().authid(), ("EPSG:4326", "OGC:CRS84"))

    def test_metadata_and_plugin_identity(self):
        config = configparser.ConfigParser(interpolation=None)
        config.read(ROOT / "metadata.txt", encoding="utf-8")
        metadata = config["general"]
        self.assertEqual(metadata["name"], "QGIS Fast Grid Inspection (FGI)")
        self.assertIn(metadata["version"], metadata["changelog"])
        self.assertIn("Wayback", metadata["about"])
        self.assertIn("Atlas dos Remanescentes de Vegetação do Estado de Goiás", metadata["about"])
        self.assertFalse(metadata.getboolean("experimental"))
        self.assertFalse(metadata.getboolean("deprecated"))
        self.assertEqual(metadata["icon"], "icon.png")
        self.assertEqual(metadata["tracker"], metadata["repository"] + "/issues")
        self.assertEqual(metadata["homepage"], "https://lapig-ufg.github.io/qgis-fgi-plugin/")
        for suffix in ("", "[pt]", "[es]", "[fr]"):
            self.assertTrue(metadata["description" + suffix])
            self.assertTrue(metadata["tags" + suffix])
            self.assertIn("GDAL", metadata["about" + suffix])
            self.assertIn("NumPy", metadata["about" + suffix])
        icon = QIcon(str(ROOT / metadata["icon"]))
        for size in (16, 22, 24, 32, 64):
            rendered = icon.pixmap(size, size)
            self.assertFalse(rendered.isNull())
            self.assertEqual(rendered.width(), rendered.height())
            image = rendered.toImage()
            self.assertGreater(image.pixelColor(image.width() // 2, image.height() // 2).alpha(), 220)
            self.assertLess(image.pixelColor(0, 0).alpha(), 100)
