from datetime import date
from pathlib import Path

from osgeo import gdal, ogr

from .i18n import tr
from .providers import ESRI, GOOGLE
from .spatial import check_cancel, input_crs


def _dataset(path):
    dataset = gdal.OpenEx(path, gdal.OF_VECTOR | gdal.OF_READONLY, allowed_drivers=["GPKG"])
    if not dataset or dataset.GetLayerCount() != 1:
        raise ValueError(tr("Escolha um GeoPackage de inspeção com uma única camada."))
    return dataset


def _label(value):
    return "" if value is None else str(value).strip()


def legacy_config(path, cancel=None):
    dataset = _dataset(path)
    layer = dataset.GetLayer(0)
    fields = set(
        layer.GetLayerDefn().GetFieldDefn(i).GetName()
        for i in range(layer.GetLayerDefn().GetFieldCount())
    )
    providers = [name for name in ("esri", "bing", "google") if name + "_class" in fields]
    if not providers:
        raise ValueError(tr("Não foram encontradas colunas de classificação Esri, Bing ou Google."))
    if ogr.GT_Flatten(layer.GetGeomType()) not in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
        raise ValueError(tr("A grade original precisa conter polígonos."))
    names = {}
    for feature in layer:
        check_cancel(cancel)
        for provider in providers:
            value = _label(feature.GetField(provider + "_class"))
            if value:
                names.setdefault(value, str(len(names) + 1))
    for name in ("SEEDED GRASS", "NATURAL OR SEMI-NATURAL GRASS", "OTHERS"):
        if not names or set(names).issubset({"SEEDED GRASS", "NATURAL OR SEMI-NATURAL GRASS", "OTHERS"}):
            names.setdefault(name, str(len(names) + 1))
    colors = ("#c6aa53", "#548872", "#c78068", "#778fc1", "#a589bc", "#76aebe")
    stem = Path(path).stem
    fid, _, interpreter = stem.partition("_")
    sources = {
        "esri": ESRI,
        "google": GOOGLE,
        "bing": {
            "id": "bing",
            "name": tr("Bing (camadas do projeto)"),
            "kind": "project",
            "uri": "",
            "required": True,
        },
    }
    return {
        "name": stem,
        "interpreter": interpreter or tr("Importação"),
        "mode": "grid",
        "input": path,
        "crs": input_crs(path),
        "method": "import",
        "block": fid if fid.isdigit() else "1",
        "sources": [dict(sources[name]) for name in providers],
        "classes": [
            {
                "code": code,
                "name": name,
                "color": colors[i % len(colors)],
                "shortcut": code if i < 9 else "",
            }
            for i, (name, code) in enumerate(names.items())
        ],
    }


def _date(value):
    if value and str(value)[:10] not in ("2000-01-01", "2000/01/01"):
        try:
            return date.fromisoformat(str(value)[:10].replace("/", "-")).isoformat()
        except ValueError:
            pass
    return ""


def legacy_samples(config, cancel=None):
    dataset = _dataset(config["input"])
    codes = {item["name"]: item["code"] for item in config["classes"]}
    for feature in dataset.GetLayer(0):
        check_cancel(cancel)
        data = feature.items()
        geometry = feature.GetGeometryRef()
        if not geometry or geometry.IsEmpty() or not geometry.IsValid():
            raise ValueError(tr("Geometria inválida na feição {fid}.", fid=feature.GetFID()))
        observations = {}
        same = any(
            str(v).lower() in ("1", "true", "sim", "yes")
            for k, v in data.items()
            if k.startswith("same_image_")
        )
        for source in config["sources"]:
            prefix = source["id"]
            label = _label(data.get(prefix + "_class"))
            if not label:
                continue
            raw = [data.get(prefix + "_image_" + field + "_date") for field in ("start", "end")]
            start, end = map(_date, raw)
            metadata = {
                "interpreter": config["interpreter"],
                "same_image": same,
                "date": start,
                "start_date": start,
                "end_date": end,
                "unknown_date": not start,
                "legacy_dates": raw,
                "legacy_missing_date": data.get("missing_image_date"),
            }
            for key in ("sensor", "source", "resolution"):
                metadata[key] = data.get(prefix + "_image_" + key)
            observations[prefix] = {"code": codes[label], "metadata": metadata}
        sample_id = _label(data.get("id")) or str(feature.GetFID())
        yield {
            "block": config["block"],
            "id": sample_id,
            "observations": observations,
            "wkb": bytes(geometry.ExportToWkb()),
        }
