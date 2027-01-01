import json
import re
from copy import deepcopy
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

from .i18n import tr

CATALOG_URL = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
_ESRI_MAP = "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer"
_WAYBACK_TILE = (
    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/"
    "World_Imagery/WMTS/1.0.0/default028mm/MapServer/tile/"
)
ESRI = {
    "id": "esri",
    "name": "Esri World Imagery",
    "kind": "xyz",
    "required": True,
    "uri": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
}
GOOGLE = {
    "id": "google",
    "name": "Google Satellite",
    "kind": "xyz",
    "required": True,
    "uri": "https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}",
}


def default_config():
    return {
        "name": tr("Inspeção"),
        "interpreter": "",
        "mode": "grid",
        "method": "tiles",
        "input": str(Path(__file__).resolve().parents[1] / "datasource" / "default_tiles.gpkg"),
        "cell_size": 10,
        "count": 100,
        "sources": deepcopy([ESRI, GOOGLE]),
        "classes": [
            {"code": "1", "name": tr("Pastagem cultivada"), "color": "#D5AC4D", "shortcut": "1"},
            {
                "code": "2",
                "name": tr("Pastagem natural ou seminatural"),
                "color": "#799978",
                "shortcut": "2",
            },
            {"code": "3", "name": tr("Outros usos"), "color": "#AD7C66", "shortcut": "3"},
        ],
    }


def earth_url(lat, lon):
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(tr("Coordenadas geográficas inválidas."))
    return f"https://earth.google.com/web/@{lat:.8f},{lon:.8f},0a,700d,35y,0h,0t,0r"


def check_url(uri):
    parsed = urlsplit(uri)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
        raise ValueError(tr("Informe um endereço HTTP ou HTTPS sem credenciais."))


def validate_sources(sources, remote=False):
    if not isinstance(sources, list) or not sources:
        raise ValueError(tr("Inclua pelo menos uma fonte."))
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError(tr("Definição de fonte inválida."))
        kind, uri = source.get("kind"), source.get("uri", "")
        if not isinstance(uri, str) or (remote and kind not in ("xyz", "wayback")):
            raise ValueError(tr("O modelo remoto só pode indicar serviços XYZ ou edições do Wayback."))
        if kind in ("xyz", "wms", "arcgismapserver"):
            if re.search(
                r"(?:^|[?&\s])(?:password|passwd|token|access_token|api_?key|key|signature|sig)=|://[^/\s]*@",
                unquote(uri),
                re.I,
            ):
                raise ValueError(tr("Use uma conexão autenticada do QGIS, sem credenciais no endereço."))
        if kind in ("xyz", "wayback") and "max_zoom" in source:
            zoom = source["max_zoom"]
            if type(zoom) is not int or not 1 <= zoom <= 30:
                raise ValueError(tr("O nível máximo de zoom deve estar entre 1 e 30."))
        if kind == "xyz":
            check_url(uri)
            if not all(key in unquote(uri) for key in ("{x}", "{y}", "{z}")):
                raise ValueError(tr("O endereço XYZ precisa conter {x}, {y} e {z}."))
        elif kind == "wayback":
            if not re.fullmatch(r"[1-9][0-9]{0,9}", uri):
                raise ValueError(tr("Informe o identificador numérico da edição do Wayback."))
        elif kind == "project":
            continue
        elif kind not in ("raster", "wms", "arcgismapserver") or not uri.strip():
            raise ValueError(tr("Tipo de fonte ou endereço inválido."))


def layer_spec(source):
    kind, uri = source["kind"], source.get("uri", "")
    if kind == "raster":
        return "gdal", uri
    if kind == "wayback":
        uri = _WAYBACK_TILE + uri + "/{z}/{y}/{x}"
    if kind in ("xyz", "wayback"):
        uri = re.sub(r"%7[Bb]([xyz])%7[Dd]", r"{\1}", uri)
        zoom = int(source.get("max_zoom", 19 if kind == "xyz" else 23))
        return "wms", f"type=xyz&url={quote(uri, safe='/:{}')}&zmin=0&zmax={zoom}"
    return kind, uri


def catalog(data):
    if not isinstance(data, dict):
        raise ValueError(tr("Nenhuma edição do Wayback disponível."))
    result = {}
    for release, item in data.items():
        if not isinstance(item, dict) or not re.fullmatch(r"[1-9][0-9]{0,9}", release):
            continue
        title = item.get("itemTitle")
        layer = item.get("metadataLayerUrl")
        if not isinstance(title, str) or not isinstance(layer, str):
            continue
        stamp = re.search(r"\b\d{4}-\d{2}-\d{2}\b", title)
        if not stamp or not re.fullmatch(
            r"https://metadata\.maptiles\.arcgis\.com/arcgis/rest/services/[a-zA-Z0-9_]+/MapServer",
            layer,
        ):
            continue
        try:
            publication = date.fromisoformat(stamp.group())
        except ValueError:
            continue
        result[release] = {"publication": publication.isoformat(), "layer": layer}
    if not result:
        raise ValueError(tr("Nenhuma edição do Wayback disponível."))
    return result


def metadata_query(source, lat, lon, zoom, releases=None):
    if source["kind"] == "wayback":
        release = (releases or {}).get(source["uri"])
        if not release:
            raise ValueError(tr("A edição indicada não foi encontrada no catálogo do Wayback."))
        service = release["layer"]
        offset = 0
    elif source["kind"] == "xyz" and unquote(source["uri"]).lower() == ESRI["uri"].lower():
        service = _ESRI_MAP
        offset = 5
    else:
        return None
    # O nível 23 é o mais detalhado. As subcamadas de metadados do World Imagery começam em 5.
    level = min(zoom, int(source.get("max_zoom", 23 if offset == 0 else 19)))
    layer = offset + max(0, min(13, 23 - level))
    query = urlencode(
        {
            "geometry": f"{lon},{lat}",
            "inSR": 4326,
            "geometryType": "esriGeometryPoint",
            "spatialRel": "esriSpatialRelIntersects",
            "returnGeometry": "false",
            "outFields": "SRC_DATE,SRC_DESC,NICE_NAME,SRC_RES",
            "f": "json",
        }
    )
    return f"{service}/{layer}/query?{query}"


def capture_metadata(data):
    if not isinstance(data, dict) or "error" in data or not isinstance(data.get("features"), list):
        raise ValueError(tr("O serviço não conseguiu consultar a data neste ponto."))
    results = []
    for feature in data["features"]:
        if not isinstance(feature, dict) or not isinstance(feature.get("attributes"), dict):
            raise ValueError(tr("O serviço não conseguiu consultar a data neste ponto."))
        attrs = feature["attributes"]
        value = str(attrs.get("SRC_DATE", ""))
        if len(value) != 8 or not value.isdigit():
            continue
        try:
            captured = datetime.strptime(value, "%Y%m%d").date()
        except ValueError:
            continue
        if captured > date.today():
            continue
        results.append(
            {
                "date": captured.isoformat(),
                "sensor": attrs.get("SRC_DESC"),
                "source": attrs.get("NICE_NAME"),
                "resolution": attrs.get("SRC_RES"),
            }
        )
    if len({item["date"] for item in results}) > 1:
        raise ValueError(tr("Há mais de uma data de captura no ponto. Verifique a data manualmente."))
    return results[0] if results else None


def parse_template(data, remote=False):
    config = default_config()
    if not isinstance(data, dict):
        raise ValueError(tr("Modelo de campanha inválido."))
    details = data.get("inspectionConfig", data)
    if isinstance(details, str):
        details = json.loads(details)
    entries = details.get("classes") if isinstance(details, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError(tr("O modelo precisa conter uma lista de classes."))
    if not remote:
        config["crs"] = data.get("crs") or data.get("gridCrs", "")
        config["input"] = data.get("filePath") or data.get("input") or config["input"]
        if data.get("input_layer"):
            config["input_layer"] = data["input_layer"]
        config["interpreter"] = data.get("interpreterName") or data.get("interpreter", "")
    for field in ("name", "mode", "method", "cell_size", "count", "seed", "sources"):
        if field in details and not (field == "mode" and details[field] == "INSPECT"):
            config[field] = details[field]
    if "esriMaxZoom" in data and "sources" not in details:
        config["sources"][0]["max_zoom"] = int(data["esriMaxZoom"])
    validate_sources(config["sources"], remote)
    classes = []
    for number, item in enumerate(entries, 1):
        if not isinstance(item, dict):
            raise ValueError(tr("Classe inválida."))
        name = str(item.get("name", item.get("class", ""))).strip()
        opacity = int(item.get("opacity", 77))
        color = item.get("color", "#8599A3")
        if "rgba" in item:
            rgba = [int(v) for v in item["rgba"].split(",")]
            if len(rgba) != 4 or any(not 0 <= v <= 255 for v in rgba):
                raise ValueError(tr("Cor RGBA fora do intervalo de 0 a 255."))
            color = "#%02x%02x%02x" % tuple(rgba[:3])
            opacity = rgba[3]
        if not name or not re.fullmatch("#[0-9a-fA-F]{6}", color) or not 0 <= opacity <= 255:
            raise ValueError(tr("Nome, cor ou opacidade da classe inválidos."))
        classes.append(
            {
                "name": name,
                "code": str(item.get("code", number)),
                "color": color,
                "opacity": opacity,
                "selected": bool(item.get("selected")),
                "shortcut": item.get("shortcut", str(number) if number <= 9 else ""),
            }
        )
    config["classes"] = classes
    return config
