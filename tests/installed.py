import os
import sqlite3
import stat
import subprocess
import unicodedata
import unittest
from contextlib import closing, contextmanager
from importlib import import_module
from pathlib import Path
from zipfile import ZipFile

from qgis import utils
from qgis.core import Qgis, QgsApplication, QgsProject, QgsSettings
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtTest import QTest


def set_directory_access(directory, deny):
    if os.name != "nt":
        return
    # O atributo de somente leitura do Windows não impede a criação de arquivos na pasta.
    rule = ("/deny", "*S-1-1-0:(WD,AD)") if deny else ("/remove:d", "*S-1-1-0")
    subprocess.run(
        [Path(os.environ["SystemRoot"]) / "System32/icacls.exe", directory, *rule],
        check=True,
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


@contextmanager
def read_only(directory):
    modes = {}
    set_directory_access(directory, deny=True)
    try:
        for path in [directory, *directory.rglob("*")]:
            if path.is_symlink() or (os.name == "nt" and path.is_dir()):
                continue
            modes[path] = stat.S_IMODE(path.stat().st_mode)
            path.chmod(modes[path] & ~0o222)
        with unittest.TestCase().assertRaises(PermissionError):
            (directory / "probe").touch(exist_ok=False)
        with unittest.TestCase().assertRaises(PermissionError):
            (directory / "subfolder").mkdir()
        yield
    finally:
        set_directory_access(directory, deny=False)
        for path, mode in modes.items():
            path.chmod(mode)


def verify_plugin_files(plugins, name, package):
    with ZipFile(package) as archive:
        installed = {
            path.relative_to(plugins).as_posix()
            for path in (plugins / name).rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
        assert installed == set(archive.namelist()), installed ^ set(archive.namelist())
        for path in installed:
            assert (plugins / path).read_bytes() == archive.read(path), path


def check_installation():
    if not __debug__:
        raise RuntimeError("O teste requer as asserções do Python.")
    import pyplugin_installer

    root = Path(os.environ["FGI_TEST_ROOT"])
    profile = root / "profiles/test"
    name = "qgis-fgi-plugin"
    QgsSettings().setValue("FastGridInspection/seenRedesign", True)
    utils.iface.newProject(False)
    project = QgsProject.instance()
    original = set(project.mapLayers())
    assert not project.isDirty()
    installer = pyplugin_installer.instance()
    package = str(root / "Instalação FGI.zip")
    assert name not in utils.plugins
    plugins = profile / "python/plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    with read_only(plugins):
        assert not installer.installFromZipFile(package)
        assert name not in utils.plugins
        assert not (plugins / name).exists()
    previous = root / "FGI 4.0.2.zip"
    if previous.is_file():
        if Qgis.QGIS_VERSION_INT < 40000:
            QgsSettings().setValue("locale/userLocale", "pt_BR")
            assert installer.installFromZipFile(str(previous))
            assert name in utils.plugins
            print("FGI | Atualização com a versão 4.0.2 ativa", flush=True)
        else:
            # O QGIS 4 pode herdar o perfil do QGIS 3 sem conseguir iniciar o plugin em Qt 5.
            with ZipFile(previous) as archive:
                archive.extractall(plugins)
            utils.updateAvailablePlugins()
            assert name not in utils.plugins
            print("FGI | Atualização de perfil com a versão 4.0.2 inativa", flush=True)
        assert (plugins / name / "resources.py").is_file()
    assert installer.installFromZipFile(package)
    assert name in utils.plugins
    verify_plugin_files(plugins, name, package)
    assert hasattr(utils.plugins[name], "controller")
    assert installer.installFromZipFile(package)
    assert name in utils.plugins
    verify_plugin_files(plugins, name, package)
    assert Path(import_module(name).__file__).resolve().parent == plugins / name
    assert utils.unloadPlugin(name)
    with read_only(plugins / name):
        assert utils.loadPlugin(name) and utils.startPlugin(name)
        exercise_plugin(name, root, project, original)


def exercise_plugin(name, root, project, original):
    jobs = import_module(name + ".src.jobs")
    config = import_module(name + ".src.providers").default_config()
    config.update(interpreter="Maria", cell_size=200)
    config["sources"] = [{"id": "base", "name": "Mapa", "kind": "project", "uri": ""}]
    data = root / unicodedata.normalize("NFD", "Área de inspeção")
    data.mkdir()
    path = str(data / "Revisão #1 & café 50%.fgi")
    jobs.create_campaign(path, config, lambda: False)
    plugin = utils.plugins[name]
    plugin.action.trigger()
    QgsApplication.processEvents()
    assert plugin.dock.isVisible()
    plugin.controller.open_campaign(path)
    QgsApplication.processEvents()
    campaign = plugin.controller.campaign
    first = campaign.current["id"]
    count = campaign.tile_progress()[3]
    assert count > 0 and plugin.controller.view.can_paint()
    QTest.keyClick(utils.iface.mapCanvas(), Qt.Key.Key_1)
    plugin.dock.fill.click()
    assert campaign.progress()[0] == count
    assert campaign.current["id"] != first
    template = root / "Configuração da campanha.json"
    jobs.write_template(template, jobs.encode_template(campaign.config))
    model = jobs.read_template(template)
    assert "interpreter" not in model
    assert model["classes"] == jobs.parse_template(config)["classes"]
    assert utils.unloadPlugin(name)
    QgsApplication.processEvents()
    assert set(project.mapLayers()) == original
    assert not project.isDirty()
    options = dict(directory=str(root / "Exportação"), per_source=False, csv=True, archive=True)
    protected = root / "Sem permissão"
    protected.mkdir()
    with read_only(protected):
        check = unittest.TestCase()
        with check.assertRaises(PermissionError):
            jobs.create_campaign(protected / "Teste.fgi", config, lambda: False)
        with check.assertRaises(PermissionError):
            jobs.write_template(protected / "Modelo.json", b"{}")
        with check.assertRaises(PermissionError):
            jobs.export_results(path, dict(options, directory=str(protected)), lambda: False)
        assert not list(protected.iterdir())
    with read_only(data), closing(jobs.Campaign.open(path)) as reader:
        with unittest.TestCase().assertRaises(sqlite3.OperationalError) as denied:
            reader.undo()
        assert jobs.storage_warning(denied.exception)
        assert reader.progress()[0] == count
        (output,) = jobs.export_results(path, options, lambda: False)
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {"inspecao.gpkg", "inspecao.csv"}
    project.setDirty(True)
    assert utils.loadPlugin(name) and utils.startPlugin(name)
    plugin = utils.plugins[name]
    plugin.run()
    plugin.controller.open_campaign(path)
    plugin.controller.dispatch("undo")
    assert plugin.controller.campaign.progress()[0] == 0
    assert plugin.controller.campaign.current["id"] == first
    assert utils.unloadPlugin(name)
    QgsApplication.processEvents()
    assert set(project.mapLayers()) == original
    assert project.isDirty()
    project.setDirty(False)
    canvas = utils.iface.mapCanvas()
    canvas.freeze(True)
    canvas.waitWhileRendering()


def close_when_idle():
    manager = QgsApplication.taskManager()

    def finished():
        manager.allTasksFinished.disconnect(finished)
        QTimer.singleShot(0, close_when_idle)

    if manager.countActiveTasks():
        print(
            "FGI | Tarefas em andamento",
            [task.description() for task in manager.activeTasks()],
            flush=True,
        )
        manager.allTasksFinished.connect(finished)
    else:
        utils.iface.mainWindow().close()


def run_installation_test():
    suite = unittest.FunctionTestCase(check_installation)
    root = Path(os.environ["FGI_TEST_ROOT"])
    with (root / "test.log").open("w", encoding="utf-8") as log:
        print(f"FGI | QGIS {Qgis.QGIS_VERSION} | {os.name}", file=log)
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    if result.wasSuccessful():
        (root / "verified").touch()
        QTimer.singleShot(0, close_when_idle)
    else:
        QTimer.singleShot(0, lambda: QgsApplication.exit(1))


if "FGI_TEST_ROOT" in os.environ and Path(QgsApplication.qgisSettingsDirPath()).resolve() == (
    Path(os.environ["FGI_TEST_ROOT"]) / "profiles/test"
):
    QTimer.singleShot(0, run_installation_test)
