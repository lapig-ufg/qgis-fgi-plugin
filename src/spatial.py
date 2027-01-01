import hashlib
import math
import re
from collections import deque
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

from .i18n import tr

_SEGMENT_RADIUS = 512
_POLYGONS = (ogr.wkbPolygon, ogr.wkbMultiPolygon)


def check_cancel(cancel):
    if cancel is not None and cancel():
        raise InterruptedError(tr("Operação cancelada."))


def spatial_ref(crs):
    ref = osr.SpatialReference()
    if not isinstance(crs, str) or not crs:
        raise ValueError(tr("O sistema de referência de coordenadas é inválido."))
    try:
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*:[0-9]+", crs):
            error = ref.SetFromUserInput(crs)
        else:
            error = ref.ImportFromWkt(crs)
    except RuntimeError as exc:
        raise ValueError(tr("O sistema de referência de coordenadas é inválido.")) from exc
    if error or not (ref.IsProjected() or ref.IsGeographic()):
        raise ValueError(tr("O sistema de referência de coordenadas é inválido."))
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return ref


def _open(path, flags):
    if not path or (not str(path).startswith("/vsimem/") and not Path(path).is_file()):
        raise ValueError(tr("Selecione um arquivo de entrada local existente."))
    try:
        ds = gdal.OpenEx(str(path), flags | gdal.OF_READONLY)
    except RuntimeError as error:
        raise ValueError(tr("Não foi possível abrir os dados de entrada.")) from error
    if ds is None:
        raise ValueError(tr("Não foi possível abrir os dados de entrada."))
    return ds


def tile_layers(path):
    ds = _open(path, gdal.OF_VECTOR)
    names = []
    for index in range(ds.GetLayerCount()):
        layer = ds.GetLayer(index)
        if ogr.GT_Flatten(layer.GetGeomType()) in (*_POLYGONS, ogr.wkbUnknown):
            names.append(layer.GetName())
    return sorted(names, key=str.casefold)


def _layer(ds, name=None):
    if name:
        layer = ds.GetLayerByName(name)
        if layer is None:
            raise ValueError(tr("Camada de tiles não encontrada."))
        return layer
    if ds.GetLayerCount() != 1:
        raise ValueError(tr("Selecione um arquivo com uma única camada vetorial."))
    return ds.GetLayer(0)


def _reference(obj):
    ref = obj.GetSpatialRef()
    if ref is None or not (ref.IsProjected() or ref.IsGeographic()):
        raise ValueError(tr("A entrada não possui um sistema de referência espacial válido."))
    ref = ref.Clone()
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return ref


def input_crs(path, layer_name=None):
    ds = _open(path, gdal.OF_RASTER | gdal.OF_VECTOR)
    ref = _reference(ds if ds.RasterCount and not layer_name else _layer(ds, layer_name))
    if ref.GetAuthorityName(None) == "EPSG" and ref.GetAuthorityCode(None):
        return "EPSG:" + ref.GetAuthorityCode(None)
    return ref.ExportToWkt()


def raster_input(path, crs=None):
    ds = _open(path, gdal.OF_RASTER)
    ref = _reference(ds)
    if crs is not None and not ref.IsSame(crs):
        raise ValueError(tr("A campanha de segmentação deve usar o SRC do raster."))
    transform = ds.GetGeoTransform(can_return_null=True)
    if not transform or not gdal.InvGeoTransform(transform):
        raise ValueError(tr("O raster não possui georreferenciamento válido."))
    return ds


def metric_size(config, ref):
    size = float(config["cell_size"])
    if not math.isfinite(size) or size <= 0:
        raise ValueError(tr("O tamanho da célula deve ser positivo e finito."))
    if not ref.IsProjected() or not math.isclose(ref.GetLinearUnits(), 1):
        raise ValueError(tr("Selecione um SRC projetado com unidades em metros."))
    return size


def _validated(geom, types):
    if geom is None or geom.IsEmpty() or ogr.GT_Flatten(geom.GetGeometryType()) not in types:
        raise ValueError(tr("Geometria ausente ou incompatível com o tipo de amostra."))
    if not all(map(math.isfinite, geom.GetEnvelope())) or not geom.IsValid():
        raise ValueError(tr("Geometria inválida. Verifique a topologia da entrada."))
    return geom


def _polygon_parts(geom):
    kind = ogr.GT_Flatten(geom.GetGeometryType())
    if kind == ogr.wkbPolygon and not geom.IsEmpty():
        yield geom
    elif kind in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
        for part in geom:
            yield from _polygon_parts(part)


def _polygonal(geom):
    if geom is None:
        raise ValueError(tr("Falha na operação espacial."))
    if geom.IsEmpty():
        return None
    if ogr.GT_Flatten(geom.GetGeometryType()) in _POLYGONS:
        return geom
    polygons = ogr.Geometry(ogr.wkbMultiPolygon)
    for part in _polygon_parts(geom):
        polygons.AddGeometry(part)
    return None if polygons.IsEmpty() else polygons


def _point(x, y):
    result = ogr.Geometry(ogr.wkbPoint)
    result.AddPoint_2D(x, y)
    return result


def _rectangle(left, top, right, bottom):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((left, top), (left, bottom), (right, bottom), (right, top), (left, top)):
        ring.AddPoint_2D(x, y)
    result = ogr.Geometry(ogr.wkbPolygon)
    result.AddGeometry(ring)
    return result


def snap_pixel(value):
    # A inversão da transformação afim pode deslocar uma borda para a célula vizinha.
    nearest = round(value)
    return nearest if math.isclose(value, nearest, rel_tol=0, abs_tol=1e-7) else value


def _grid(block, size, points, cancel):
    xmin, xmax, ymin, ymax = block.GetEnvelope()
    rows = max(1, math.ceil(snap_pixel((ymax - ymin) / size)))
    cols = max(1, math.ceil(snap_pixel((xmax - xmin) / size)))
    prepared = block.CreatePreparedGeometry()
    for row in range(rows):
        top = ymax - row * size
        bottom = ymin if row == rows - 1 else ymax - (row + 1) * size
        for col in range(cols):
            check_cancel(cancel)
            left = xmin + col * size
            if points:
                center = _point(left + size / 2, top - size / 2)
                if prepared.Contains(center):
                    yield center
                continue
            right = xmax if col == cols - 1 else xmin + (col + 1) * size
            cell = _rectangle(left, top, right, bottom)
            if prepared.Contains(cell):
                yield cell
            elif prepared.Intersects(cell):
                clipped = _polygonal(block.Intersection(cell))
                if clipped is not None:
                    yield clipped


def _sampling_rng(seed):
    # O MT19937 do Python inicializa o estado com palavras de 32 bits,
    # a menos significativa primeiro. Uma semente escalar no NumPy muda os pontos.
    if isinstance(seed, str):
        data = seed.encode("utf-8")
        seed = int.from_bytes(data + hashlib.sha512(data).digest(), "big")
    elif isinstance(seed, float):
        seed = hash(seed) % (1 << 64)
    elif seed is None:
        seed = 0
    seed = abs(seed)
    size = max(1, (seed.bit_length() + 31) // 32)
    words = np.frombuffer(seed.to_bytes(4 * size, "little"), dtype="<u4")
    return np.random.RandomState(words.tolist())


def _random_points(block, count, rng, cancel):
    if count < 1:
        raise ValueError(tr("Informe uma quantidade positiva de pontos por bloco."))
    left, right, bottom, top = block.GetEnvelope()
    prepared = block.CreatePreparedGeometry()
    for _ in range(1000 * count):
        check_cancel(cancel)
        point = _point(rng.uniform(left, right), rng.uniform(bottom, top))
        if prepared.Contains(point):
            yield point
            count -= 1
            if count == 0:
                return
    raise ValueError(tr("Não foi possível sortear pontos suficientes. Verifique a extensão do bloco."))


def generate_samples(config, cancel=None):
    check_cancel(cancel)
    mode, method = config["mode"], config["method"]
    ref = spatial_ref(config["crs"])
    if mode in ("areas", "points") and method == "manual":
        if mode == "areas" and config.get("input"):
            raster_input(config["input"], ref)
        return
    if mode == "areas" and method == "segment":
        raster_input(config["input"], ref)
        return
    points = mode == "points"
    if (method == "grid" and mode in ("grid", "points")) or (method == "tiles" and mode == "grid"):
        size = metric_size(config, ref)
    elif method == "random" and points:
        rng = _sampling_rng(config.get("seed", 0))
    elif method != "import" or mode not in ("grid", "points", "areas"):
        raise ValueError(tr("O método de amostragem é incompatível com o modo de inspeção."))

    ds = _open(config["input"], gdal.OF_VECTOR)
    layer = _layer(ds, config.get("input_layer"))
    source = _reference(layer)
    transform = None if source.IsSame(ref) else osr.CoordinateTransformation(source, ref)
    types = (ogr.wkbPoint, ogr.wkbMultiPoint) if points and method == "import" else _POLYGONS
    block_field = layer.GetLayerDefn().GetFieldIndex("block")
    if block_field < 0:
        block_field = layer.GetLayerDefn().GetFieldIndex("block_id")
    found = False
    for feature in layer:
        check_cancel(cancel)
        fid = str(feature.GetFID())
        try:
            geom = _validated(feature.GetGeometryRef(), types).Clone()
            geom.FlattenTo2D()
            if transform is not None:
                if geom.Transform(transform) != 0:
                    raise ValueError(tr("Não foi possível reprojetar a geometria."))
                _validated(geom, types)
        except (ValueError, RuntimeError) as error:
            raise ValueError(tr("Feição {fid} inválida. {error}", fid=fid, error=error)) from error

        multipart = points and geom.GetGeometryType() == ogr.wkbMultiPoint
        block = fid
        if method == "tiles":
            found = True
            yield {"id": fid, "block": fid, "wkb": bytes(geom.ExportToWkb())}
            continue
        if method == "import":
            samples = geom if multipart else (geom,)
            group = feature.GetFieldAsString(block_field).strip() if block_field >= 0 else ""
            block = group or (fid if points else "1")
        elif method == "random":
            samples = _random_points(geom, int(config["count"]), rng, cancel)
        else:
            samples = _grid(geom, size, points, cancel)
        for number, sample in enumerate(samples, 1):
            check_cancel(cancel)
            sample_id = fid if method == "import" and not multipart else f"{fid}:{number}"
            found = True
            yield {"id": sample_id, "block": block, "wkb": bytes(sample.ExportToWkb())}
    if not found:
        raise ValueError(tr("Nenhuma amostra foi gerada. Verifique a camada e o espaçamento."))


def _eligible(ds, window, index, tolerance):
    cols, rows = window[2:]
    eligible = np.ones(cols * rows, dtype=bool)
    for i in range(1, min(3, ds.RasterCount) + 1):
        band = ds.GetRasterBand(i)
        if band.GetColorInterpretation() == gdal.GCI_AlphaBand:
            continue
        data = band.ReadRaster(*window, buf_type=gdal.GDT_Float64)
        if data is None:
            raise ValueError(tr("Não foi possível ler a região selecionada."))
        values = np.frombuffer(data, dtype=np.float64)
        if not (band.GetMaskFlags() & gdal.GMF_ALL_VALID):
            mask = band.GetMaskBand().ReadRaster(*window, buf_type=gdal.GDT_Byte)
            if mask is None:
                raise ValueError(tr("Não foi possível ler a máscara do raster."))
            eligible &= np.frombuffer(mask, dtype=np.uint8) != 0
        if not eligible[index] or not np.isfinite(values[index]):
            raise ValueError(tr("Não há dados válidos na posição selecionada."))
        eligible &= np.isfinite(values) & (np.abs(values - values[index]) <= tolerance)
    return bytearray(eligible.tobytes())


def _region(ds, window, index, tolerance, min_size, cancel):
    left, top, cols, rows = window
    eligible = _eligible(ds, window, index, tolerance)
    region = bytearray(cols * rows)
    queue = deque([index])
    eligible[index] = 0
    count = 0
    while queue:
        if count % 4096 == 0:
            check_cancel(cancel)
        current = queue.popleft()
        region[current] = 1
        count += 1
        row, col = divmod(current, cols)
        clipped_x = (col == 0 and left > 0) or (col == cols - 1 and left + cols < ds.RasterXSize)
        clipped_y = (row == 0 and top > 0) or (row == rows - 1 and top + rows < ds.RasterYSize)
        if clipped_x or clipped_y:
            raise ValueError(tr("A região excede a janela de segmentação. Reduza a tolerância."))
        for neighbor in (
            current - cols,
            current + cols,
            current - 1 if col else -1,
            current + 1 if col + 1 < cols else -1,
        ):
            if 0 <= neighbor < len(region) and eligible[neighbor]:
                queue.append(neighbor)
                eligible[neighbor] = 0
    if count < min_size:
        raise ValueError(tr("A região selecionada é menor que o tamanho mínimo."))
    return bytes(region)


def segment(path, x, y, tolerance, min_size=1, cancel=None):
    check_cancel(cancel)
    if not all(map(math.isfinite, (x, y, tolerance, min_size))) or tolerance < 0 or min_size < 1:
        raise ValueError(tr("Parâmetros de segmentação inválidos."))
    ds = raster_input(path)
    transform = ds.GetGeoTransform()
    pixels = gdal.ApplyGeoTransform(gdal.InvGeoTransform(transform), x, y)
    col, row = (math.floor(snap_pixel(value)) for value in pixels)
    if not (0 <= col < ds.RasterXSize and 0 <= row < ds.RasterYSize):
        raise ValueError(tr("A posição selecionada está fora do raster."))
    left, top = max(0, col - _SEGMENT_RADIUS), max(0, row - _SEGMENT_RADIUS)
    cols = min(ds.RasterXSize, col + _SEGMENT_RADIUS + 1) - left
    rows = min(ds.RasterYSize, row + _SEGMENT_RADIUS + 1) - top
    index = (row - top) * cols + col - left
    region = _region(ds, (left, top, cols, rows), index, tolerance, min_size, cancel)
    check_cancel(cancel)

    mask = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
    tx, ty = gdal.ApplyGeoTransform(transform, left, top)
    mask.SetGeoTransform((tx, transform[1], transform[2], ty, transform[4], transform[5]))
    band = mask.GetRasterBand(1)
    if band.WriteRaster(0, 0, cols, rows, region) != 0:
        raise ValueError(tr("Falha ao preparar a máscara da região."))
    driver = ogr.GetDriverByName("MEM" if int(gdal.VersionInfo()) >= 3110000 else "Memory")
    polygons = driver.CreateDataSource("")
    layer = polygons.CreateLayer("segmento", ds.GetSpatialRef(), ogr.wkbPolygon)
    if gdal.Polygonize(band, band, layer, -1, []) != 0:
        raise ValueError(tr("Não foi possível vetorizar a região."))
    check_cancel(cancel)
    feature = layer.GetNextFeature()
    if feature is None:
        raise ValueError(tr("A região selecionada está vazia."))
    geom = feature.GetGeometryRef()
    if not geom.IsValid():
        geom = _polygonal(geom.MakeValid())
    return bytes(_validated(geom, _POLYGONS).ExportToWkb())


def split(wkb, line_wkb):
    area = _validated(ogr.CreateGeometryFromWkb(wkb), _POLYGONS)
    line = _validated(ogr.CreateGeometryFromWkb(line_wkb), (ogr.wkbLineString,))
    edges = area.Boundary().Union(line)
    faces = edges.Polygonize() if edges is not None else None
    if faces is None:
        raise ValueError(tr("Não foi possível dividir o polígono."))
    pieces = [part for part in faces if area.Contains(part.PointOnSurface())]
    if len(pieces) <= sum(1 for _ in _polygon_parts(area)):
        raise ValueError(tr("A linha deve dividir o polígono em pelo menos duas partes."))
    if not math.isclose(sum(p.GetArea() for p in pieces), area.GetArea(), rel_tol=1e-8):
        raise ValueError(tr("A divisão não preservou a área do polígono."))
    return [bytes(_validated(part, _POLYGONS).ExportToWkb()) for part in pieces]


def merge(wkbs):
    collection = ogr.Geometry(ogr.wkbMultiPolygon)
    count = 0
    for wkb in wkbs:
        area = _validated(ogr.CreateGeometryFromWkb(wkb), _POLYGONS)
        for part in _polygon_parts(area):
            collection.AddGeometry(part)
        count += 1
    if count < 2:
        raise ValueError(tr("Selecione pelo menos dois polígonos para unir."))
    geom = _validated(collection.UnionCascaded(), _POLYGONS)
    return bytes(geom.ExportToWkb())
