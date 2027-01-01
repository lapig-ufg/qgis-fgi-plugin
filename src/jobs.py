import errno
import json
import sqlite3
from pathlib import Path

from qgis.core import QgsNetworkAccessManager, QgsTask
from qgis.PyQt.QtCore import QTimer, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from .campaign import Campaign
from .i18n import tr
from .legacy import legacy_config, legacy_samples
from .output import export_campaign
from .providers import check_url, parse_template, validate_sources
from .spatial import generate_samples, input_crs

MAX_JSON_SIZE = 2 * 1024 * 1024


def storage_warning(error):
    if isinstance(error.__cause__, sqlite3.Error):
        error = error.__cause__
    if isinstance(error, sqlite3.Error):
        # O Python 3.10 não expõe o nome do erro do SQLite.
        name = getattr(error, "sqlite_errorname", "") or {
            "attempt to write a readonly database": "SQLITE_READONLY",
            "database is locked": "SQLITE_BUSY",
            "database table is locked": "SQLITE_LOCKED",
            "database or disk is full": "SQLITE_FULL",
            "unable to open database file": "SQLITE_CANTOPEN",
        }.get(str(error), "")
        if name.startswith("SQLITE_READONLY"):
            return tr(
                "Campanha somente para leitura. Verifique a permissão de escrita no arquivo e na pasta."
            )
        if name.startswith("SQLITE_CANTOPEN"):
            return tr(
                "Não foi possível abrir a campanha. Verifique o caminho e as permissões de acesso."
            )
        if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
            return tr("O arquivo está bloqueado. Feche-o em outros programas e tente novamente.")
        if name == "SQLITE_FULL":
            return tr("Espaço insuficiente. Libere espaço em disco e tente novamente.")
    if isinstance(error, OSError):
        if getattr(error, "winerror", None) in (32, 33):
            return tr("O arquivo está bloqueado. Feche-o em outros programas e tente novamente.")
        if error.errno == errno.ENOSPC:
            return tr("Espaço insuficiente. Libere espaço em disco e tente novamente.")
        if isinstance(error, PermissionError) or error.errno == errno.EROFS:
            return tr(
                "Acesso negado. Verifique as permissões de leitura e escrita do arquivo e da pasta."
            )
    return None


def create_campaign(path, config, cancel):
    validate_sources(config["sources"])
    config = dict(config, crs=config.get("crs") or input_crs(config["input"], config.get("input_layer")))
    samples = generate_samples(config, cancel)
    campaign = Campaign.create(path, config, samples, cancel)
    try:
        if not campaign.current:
            for source in config["sources"]:
                if source["kind"] == "raster" and source["uri"] == config["input"]:
                    campaign.select_source(source["id"])
                    break
    finally:
        campaign.close()
    return path


def import_campaign(path, original, cancel):
    config = legacy_config(original, cancel)
    Campaign.create(path, config, legacy_samples(config, cancel), cancel).close()
    return path


def export_results(path, options, cancel):
    campaign = Campaign.open(path)
    try:
        return export_campaign(campaign, **options, cancel=cancel)
    finally:
        campaign.close()


def read_template(path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_JSON_SIZE + 1)
    if len(data) > MAX_JSON_SIZE:
        raise ValueError(tr("O modelo excede o limite de 2 MiB."))
    return json.loads(data)


def encode_template(config):
    model = parse_template(config)
    model.pop("interpreter", None)
    data = json.dumps(model, ensure_ascii=False, indent=2).encode("utf-8")
    if len(data) > MAX_JSON_SIZE:
        data = json.dumps(model, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return data if len(data) <= MAX_JSON_SIZE else None


def write_template(path, data):
    target = Path(path)
    stream = target.open("xb")
    try:
        with stream:
            stream.write(data)
    except OSError:
        target.unlink(missing_ok=True)
        raise


class Job(QgsTask):
    def __init__(self, title, work, args, done):
        super().__init__(title, QgsTask.Flag.CanCancel)
        self.work = work
        self.args = args
        self.done = done
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.work(*self.args, cancel=self.isCanceled)
            return True
        except Exception as error:
            self.error = error
            return False

    def finished(self, success):
        if self.done:
            error = self.error if success or self.error else InterruptedError()
            self.done(self.result, error)


class JsonRequest:
    def __init__(self, url, done):
        check_url(url)
        self.done = done
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b"Accept", b"application/json")
        self.reply = QgsNetworkAccessManager.instance().get(request)
        self.reply.setReadBufferSize(MAX_JSON_SIZE + 1)
        self.reply.readyRead.connect(self._check_size)
        self.reply.finished.connect(self._finish)
        self.timer = QTimer(self.reply)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.reply.abort)
        self.timer.start(15000)

    def _check_size(self):
        if self.reply.bytesAvailable() > MAX_JSON_SIZE:
            self.reply.abort()

    def _finish(self):
        self.timer.stop()
        reply = self.reply
        reply.deleteLater()
        if not self.done:
            return
        if reply.error() != QNetworkReply.NetworkError.NoError or reply.bytesAvailable() > MAX_JSON_SIZE:
            self.done(None, ValueError(tr("A consulta falhou ou excedeu o limite de tempo ou tamanho.")))
            return
        try:
            data = json.loads(bytes(reply.readAll()))
        except (ValueError, RecursionError):
            self.done(None, ValueError(tr("O serviço não forneceu um JSON válido.")))
            return
        self.done(data, None)

    def cancel(self):
        self.done = None
        self.reply.abort()
