import csv as csv_module
import errno
import json
import math
import re
import shutil
import unicodedata
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from osgeo import gdal, ogr

from .i18n import tr
from .spatial import check_cancel, metric_size, raster_input, snap_pixel, spatial_ref

_NODATA = -(2**31)
_OBSERVATION_FIELDS = (
    "date",
    "start_date",
    "end_date",
    "unknown_date",
    "same_image",
    "sensor",
    "resolution",
    "level",
    "classified_at",
    "review",
    "comment",
)
_FIELDS = (
    "campaign",
    "sample_id",
    "block_id",
    "source_id",
    "source_name",
    "source_kind",
    "source_required",
    "release_id",
    "class_code",
    "class_name",
    "raster_value",
    "interpreter",
    "image_source",
    *_OBSERVATION_FIELDS,
    "publication",
    "metadata",
)
_INTEGERS = {"review", "raster_value", "unknown_date", "same_image", "source_required"}


def _slug(name):
    normalized = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]+", "_", normalized.lower()).strip("_")[:60] or "dados"


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _legend(classes):
    by_code = {}
    used = set()
    for item in classes:
        code = item["code"]
        if re.fullmatch(r"-?(?:0|[1-9][0-9]{0,9})", code):
            value = int(code)
            if _NODATA < value < 2**31 and value not in used:
                used.add(value)
                by_code[code] = value
    candidate = 1
    legend = {}
    for item in classes:
        code = item["code"]
        if code not in by_code:
            while candidate in used:
                candidate += 1
            by_code[code] = candidate
            used.add(candidate)
        legend[code] = dict(code=code, name=item["name"], color=item.get("color"), value=by_code[code])
    return legend


def _checked(status):
    if status not in (None, 0):
        raise OSError(tr("Não foi possível gravar a exportação."))


def _metadata(config, source, legend):
    return {
        "CAMPAIGN": config["name"],
        "SOURCE_ID": source["id"],
        "SOURCE_NAME": source["name"],
        "FGI_CLASSES": _json(list(legend.values())),
    }


@contextmanager
def _package(path):
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    if ds is None:
        raise OSError(tr("Não foi possível criar o GeoPackage."))
    try:
        yield ds
    finally:
        if hasattr(ds, "Close"):
            _checked(ds.Close())
        else:
            ds.Destroy()


@contextmanager
def _transaction(ds):
    _checked(ds.SyncToDisk())
    _checked(ds.StartTransaction())
    try:
        yield
    except BaseException:
        ds.RollbackTransaction()
        raise
    _checked(ds.CommitTransaction())


def _layer(ds, name, ref, points):
    layer = ds.CreateLayer(name, ref, ogr.wkbPoint if points else ogr.wkbMultiPolygon)
    if layer is None:
        raise OSError(tr("Não foi possível criar a camada de exportação."))
    for field in _FIELDS:
        kind = ogr.OFTInteger if field in _INTEGERS else ogr.OFTString
        _checked(layer.CreateField(ogr.FieldDefn(field, kind)))
    return layer


def _attributes(config, source, row, legend):
    metadata = row["metadata"]
    code = row["code"]
    item = legend[code] if code is not None else {}
    return {
        "campaign": config["name"],
        "sample_id": row["id"],
        "block_id": row["block"],
        "source_id": source["id"],
        "source_name": source["name"],
        "source_kind": source["kind"],
        "release_id": source.get("uri") if source["kind"] == "wayback" else None,
        "source_required": source.get("required", True),
        "class_code": code,
        "class_name": item.get("name"),
        "raster_value": item.get("value"),
        "interpreter": metadata.get("interpreter", config["interpreter"]),
        "image_source": metadata.get("source"),
        **{field: metadata.get(field) for field in _OBSERVATION_FIELDS},
        "publication": metadata.get("publication", source.get("publication")),
        "metadata": _json(metadata),
    }


def _safe_csv(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _write(layer, attributes, wkb, writer, crs):
    geom = ogr.CreateGeometryFromWkb(wkb)
    if geom is None or geom.IsEmpty() or not geom.IsValid():
        raise ValueError(tr("A campanha contém uma geometria inválida."))
    geom.FlattenTo2D()
    if geom.GetGeometryType() == ogr.wkbPolygon:
        geom = ogr.ForceToMultiPolygon(geom)
    if geom.GetGeometryType() != layer.GetGeomType():
        raise ValueError(tr("Geometria incompatível com o modo de inspeção."))
    feature = ogr.Feature(layer.GetLayerDefn())
    _checked(feature.SetGeometry(geom))
    for i, field in enumerate(_FIELDS):
        value = attributes[field]
        if value is not None:
            feature.SetField(i, int(value) if field in _INTEGERS else str(value))
    _checked(layer.CreateFeature(feature))
    if writer:
        writer.writerow([_safe_csv(attributes[field]) for field in _FIELDS] + [crs, geom.ExportToWkt()])


def _raster_grid(config, ref, extent):
    left, right, bottom, top = extent
    if config.get("method") in ("segment", "manual") and config.get("input"):
        reference = raster_input(config["input"], ref)
        transform = reference.GetGeoTransform()
        inverse = gdal.InvGeoTransform(transform)
        corners = [
            tuple(map(snap_pixel, gdal.ApplyGeoTransform(inverse, x, y)))
            for x in (left, right)
            for y in (bottom, top)
        ]
        cols, rows = zip(*corners)
        col, row = math.floor(min(cols)), math.floor(min(rows))
        width, height = math.ceil(max(cols)) - col, math.ceil(max(rows)) - row
        x, y = gdal.ApplyGeoTransform(transform, col, row)
        return width, height, (x, transform[1], transform[2], y, transform[4], transform[5])
    size = metric_size(config, ref)
    width = max(1, math.ceil(snap_pixel((right - left) / size)))
    height = max(1, math.ceil(snap_pixel((top - bottom) / size)))
    return width, height, (left, size, 0, top, 0, -size)


def _geotiff(path, layer, config, source, ref, legend, cancel):
    check_cancel(cancel)
    _checked(layer.SyncToDisk())
    width, height, transform = _raster_grid(config, ref, layer.GetExtent())
    if not (0 < width < 2**31 and 0 < height < 2**31):
        raise ValueError(tr("Extensão ou resolução inválida para o GeoTIFF."))
    ds = gdal.GetDriverByName("GTiff").Create(
        str(path),
        width,
        height,
        1,
        gdal.GDT_Int32,
        options=["TILED=YES", "COMPRESS=DEFLATE", "SPARSE_OK=YES", "BIGTIFF=IF_SAFER"],
    )
    if ds is None:
        raise OSError(tr("Não foi possível criar o GeoTIFF."))
    try:
        _checked(ds.SetProjection(ref.ExportToWkt()))
        _checked(ds.SetGeoTransform(transform))
        _checked(ds.GetRasterBand(1).SetNoDataValue(_NODATA))
        _checked(ds.SetMetadata(_metadata(config, source, legend)))
        _checked(layer.SetAttributeFilter("raster_value IS NOT NULL"))
        layer.ResetReading()
        try:
            status = gdal.RasterizeLayer(
                ds,
                [1],
                layer,
                options=["ATTRIBUTE=raster_value"],
                callback=lambda *_: not (cancel and cancel()),
            )
        finally:
            check_cancel(cancel)
        _checked(status)
        _checked(ds.FlushCache())
    finally:
        if hasattr(ds, "Close"):
            _checked(ds.Close())


def _export(campaign, folder, per_source, csv, geotiff, cancel):
    config = campaign.config
    ref = spatial_ref(config["crs"])
    sources = {s["id"]: s for s in config["sources"]}
    legend = _legend(config["classes"])
    names = {
        key: f"fonte_{index}_{_slug(source['name'])}"
        for index, (key, source) in enumerate(sources.items(), 1)
    }
    layers, paths, packages = {}, [], []
    with ExitStack() as stack:

        def package(name):
            path = folder / (name + ".gpkg")
            paths.append(str(path))
            ds = stack.enter_context(_package(path))
            packages.append(ds)
            return ds

        common = None if per_source else package("inspecao")
        for key, name in names.items():
            check_cancel(cancel)
            ds = package(name) if per_source else common
            layers[key] = _layer(ds, name, ref, config["mode"] == "points")
            _checked(layers[key].SetMetadata(_metadata(config, sources[key], legend)))
        for ds in packages:
            stack.enter_context(_transaction(ds))
        writer = None
        if csv:
            path = folder / "inspecao.csv"
            paths.append(str(path))
            file = stack.enter_context(path.open("x", newline="", encoding="utf-8-sig"))
            writer = csv_module.writer(file)
            writer.writerow([*_FIELDS, "crs", "wkt"])
        found = False
        for row in campaign.rows():
            check_cancel(cancel)
            key = row["source"]
            fields = _attributes(config, sources[key], row, legend)
            _write(layers[key], fields, row["wkb"], writer, config["crs"])
            found = True
        if not found:
            raise ValueError(tr("A campanha não contém amostras para exportar."))
        if geotiff:
            for key, layer in layers.items():
                path = folder / (names[key] + ".tif")
                paths.append(str(path))
                _geotiff(path, layer, config, sources[key], ref, legend, cancel)
        check_cancel(cancel)
    return paths


def _compress(paths, target, cancel):
    with ZipFile(target, "x") as archive:
        for item in paths:
            check_cancel(cancel)
            path = Path(item)
            entry = ZipInfo.from_file(path, path.name)
            entry.compress_type = ZIP_DEFLATED
            with path.open("rb") as source, archive.open(entry, "w") as member:
                while chunk := source.read(1024 * 1024):
                    check_cancel(cancel)
                    member.write(chunk)


def _create_folder(root, prefix):
    # No Windows, mkdtemp pode interpretar uma recusa de escrita como colisão de nomes.
    folder = Path(root) / (prefix + uuid4().hex[:12])
    folder.mkdir(mode=0o700)
    return folder


@contextmanager
def staging_folder(root):
    folder = _create_folder(root, ".fgi-")
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def _volume_full(root):
    try:
        return shutil.disk_usage(root).free == 0
    except OSError:
        return False


def export_campaign(
    campaign, directory: str, per_source=True, csv=False, geotiff=False, cancel=None, *, archive=False
):
    check_cancel(cancel)
    if geotiff and campaign.config["mode"] != "areas":
        raise ValueError(tr("A exportação em GeoTIFF requer uma campanha de áreas."))
    root = Path(directory).absolute()
    root.mkdir(parents=True, exist_ok=True)
    name = "inspecao_" + _slug(campaign.config["name"])
    folder = _create_folder(root, name + "_")
    try:
        if not archive:
            return _export(campaign, folder, per_source, csv, geotiff, cancel)
        output = folder / (name + ".zip")
        pending = output.with_suffix(".part")
        with staging_folder(folder) as work:
            paths = _export(campaign, work, per_source, csv, geotiff, cancel)
            _compress(paths, pending, cancel)
        check_cancel(cancel)
        pending.rename(output)
        return [str(output)]
    except BaseException as error:
        # O GDAL pode omitir o código de erro. A limpeza libera o espaço da exportação parcial.
        missing_errno = type(error) in (OSError, RuntimeError) and getattr(error, "errno", None) is None
        full = missing_errno and _volume_full(root)
        shutil.rmtree(folder)
        if full:
            raise OSError(errno.ENOSPC, str(error), str(root)) from error
        raise
