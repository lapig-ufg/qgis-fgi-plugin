import math
import struct
import zlib
from dataclasses import dataclass

import numpy as np
from osgeo import gdal, ogr, osr

from .i18n import tr
from .spatial import _point, _polygonal, _rectangle, check_cancel, snap_pixel

# A matriz de eventos usa quatro bytes por célula, além das máscaras de seleção e do histórico.
_MAX_PIXELS = 16_777_216
_CELL = struct.Struct("<BIII10d")
PAINT_TOOLS = ("stroke", "freehand", "rectangle", "radius")


def unpack(blob, shape, dtype):
    size = math.prod(shape) * np.dtype(dtype).itemsize
    if math.prod(shape) > _MAX_PIXELS:
        raise ValueError(tr("Grade muito grande. Aumente o lado da célula ou subdivida o tile."))
    if blob is None:
        return np.zeros(shape, dtype=dtype)
    stream = zlib.decompressobj()
    try:
        data = stream.decompress(blob, size + 1)
    except zlib.error as error:
        raise ValueError(tr("Dados de grade inválidos.")) from error
    if len(data) != size or not stream.eof or stream.unused_data:
        raise ValueError(tr("Dados de grade inválidos."))
    return np.frombuffer(data, dtype=dtype).reshape(shape).copy()


@dataclass
class Grid:
    tile: object
    size: float
    rows: int
    cols: int
    bounds: tuple

    @classmethod
    def from_wkb(cls, wkb, size):
        tile = ogr.CreateGeometryFromWkb(wkb)
        if tile is None or tile.IsEmpty() or not tile.IsValid() or not math.isfinite(size) or size <= 0:
            raise ValueError(tr("Dados de grade inválidos."))
        left, right, bottom, top = tile.GetEnvelope()
        rows = max(1, math.ceil(snap_pixel((top - bottom) / size)))
        cols = max(1, math.ceil(snap_pixel((right - left) / size)))
        if rows * cols > _MAX_PIXELS:
            raise ValueError(tr("Grade muito grande. Aumente o lado da célula ou subdivida o tile."))
        return cls(tile, size, rows, cols, (left, right, bottom, top))

    @property
    def shape(self):
        return self.rows, self.cols

    @property
    def transform(self):
        left, _, _, top = self.bounds
        return left, self.size, 0, top, 0, -self.size

    def cell_bounds(self, index):
        row, col = divmod(index, self.cols)
        left, right, bottom, top = self.bounds
        return (
            left + col * self.size,
            top - row * self.size,
            right if col + 1 == self.cols else left + (col + 1) * self.size,
            bottom if row + 1 == self.rows else top - (row + 1) * self.size,
        )

    def cell_wkb(self, index, clipped=False):
        x, y, r, b = self.cell_bounds(index)
        if clipped:
            cell = _polygonal(self.tile.Intersection(_rectangle(x, y, r, b)))
            if cell is None:
                raise ValueError(tr("Dados de grade inválidos."))
            return bytes(cell.ExportToWkb())
        return _CELL.pack(1, 3, 1, 5, x, y, x, b, r, b, r, y, x, y)

    def _burn(self, geom, include_edges=False):
        rows, cols = self.rows, self.cols
        if include_edges:
            rows += 1
            cols += 1
        ds = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Byte)
        ds.SetGeoTransform(self.transform)
        ref = osr.SpatialReference()
        ref.SetLocalCS("Grid")
        ds.SetProjection(ref.ExportToWkt())
        driver = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
        vector = driver.CreateDataSource("")
        layer = vector.CreateLayer("selection", srs=ref, geom_type=geom.GetGeometryType())
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(geom)
        if layer.CreateFeature(feature) or gdal.RasterizeLayer(
            ds, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"]
        ):
            raise ValueError(tr("Falha na operação espacial."))
        data = np.frombuffer(ds.GetRasterBand(1).ReadRaster(), dtype=np.uint8).reshape(rows, cols)
        mask = data[: self.rows, : self.cols].copy()
        if include_edges:
            # O GDAL atribui os traços nos limites leste e sul ao pixel externo.
            mask[-1, :] |= data[-1, :-1]
            mask[:, -1] |= data[:-1, -1]
            mask[-1, -1] |= data[-1, -1]
        return mask

    def coverage(self, cancel):
        left, right, bottom, top = self.bounds
        if self.tile.Equals(_rectangle(left, top, right, bottom)) or self.tile.Contains(
            _rectangle(left, top, right, bottom)
        ):
            return None, self.rows * self.cols
        # Apenas as células de borda precisam de interseção vetorial exata.
        cover = self._burn(self.tile)
        border = self._burn(self.tile.Boundary())
        for index in np.flatnonzero(border):
            check_cancel(cancel)
            cell = _rectangle(*self.cell_bounds(int(index)))
            part = _polygonal(self.tile.Intersection(cell))
            cover.flat[index] = 2 if part is not None and part.GetArea() > 0 else 0
        count = int(np.count_nonzero(cover))
        if not count:
            raise ValueError(tr("A grade não contém amostras."))
        return zlib.compress(cover, 1), count

    def _click(self, point):
        left, right, bottom, top = self.bounds
        x, y = point
        mask = np.zeros(self.shape, dtype=bool)
        if left <= x <= right and bottom <= y <= top and self.tile.Intersects(_point(x, y)):
            row = min(self.rows - 1, int((top - y) / self.size))
            col = min(self.cols - 1, int((x - left) / self.size))
            mask[row, col] = True
        return mask

    def _stroke(self, points):
        line = ogr.Geometry(ogr.wkbLineString)
        for x, y in points:
            line.AddPoint_2D(x, y)
        if not line.Length():
            return self._click(points[0])
        # O recorte precede a rasterização para excluir as partes vazias das células de borda.
        line = line.Intersection(self.tile)
        if line.IsEmpty():
            return np.zeros(self.shape, dtype=bool)
        return self._burn(line, include_edges=True).astype(bool)

    def _sweep(self, start, end, radius, cover):
        if not radius:
            return self._click(start)
        left, right, bottom, top = self.bounds
        a, b = sorted((start, end), key=lambda p: -p[1])
        x0, y0 = a[0] - left, top - a[1]
        x1, y1 = b[0] - left, top - b[1]
        low = np.arange(self.rows, dtype=np.float64) * self.size
        high = np.minimum(low + self.size, top - bottom)
        xmin = np.full(self.rows, np.inf)
        xmax = np.full(self.rows, -np.inf)

        # A varredura é convexa. Em cada linha, os extremos vêm dos discos nas pontas
        # ou das duas tangentes que os unem. O contato sem área fica de fora.
        for x, y in ((x0, y0), (x1, y1)):
            distance = np.abs(y - np.clip(y, low, high))
            hit = distance < radius
            width = np.sqrt(np.maximum(0, radius**2 - distance**2))
            np.minimum(xmin, x - width, out=xmin, where=hit)
            np.maximum(xmax, x + width, out=xmax, where=hit)
        if y1 > y0:
            dx, dy = x1 - x0, y1 - y0
            scale = radius / math.hypot(dx, dy)
            for side in (-scale, scale):
                y = y0 - side * dx
                x = x0 + side * dy
                hit = (low < y + dy) & (high > y)
                first = x + dx * np.clip((low - y) / dy, 0, 1)
                last = x + dx * np.clip((high - y) / dy, 0, 1)
                np.minimum(xmin, np.minimum(first, last), out=xmin, where=hit)
                np.maximum(xmax, np.maximum(first, last), out=xmax, where=hit)

        west = np.arange(self.cols, dtype=np.float64) * self.size
        east = np.minimum(west + self.size, right - left)
        mask = (east > xmin[:, None]) & (west < xmax[:, None])
        if cover is not None:
            if start == end:
                path = _point(*start)
            else:
                path = ogr.Geometry(ogr.wkbLineString)
                path.AddPoint_2D(*start)
                path.AddPoint_2D(*end)
            for i in np.flatnonzero(mask & (cover == 2)):
                part = ogr.CreateGeometryFromWkb(self.cell_wkb(int(i), True))
                mask.flat[i] = 0 <= part.Distance(path) < radius
        return mask

    def selection(self, points, tool, cover):
        left, right, bottom, top = self.bounds
        if tool == "tile":
            mask = np.ones(self.shape, dtype=bool)
        elif tool == "ids":
            mask = np.zeros(self.shape, dtype=bool)
            ids = np.asarray(points, dtype=np.int64)
            if np.any(ids < 0) or np.any(ids >= mask.size):
                raise ValueError(tr("Dados de grade inválidos."))
            mask.flat[ids] = True
        elif not points:
            raise ValueError(tr("Selecione uma amostra no mapa."))
        elif tool not in PAINT_TOOLS or not all(math.isfinite(v) for point in points for v in point):
            raise ValueError(tr("Dados de grade inválidos."))
        elif len(points) == 1:
            mask = self._click(points[0])
        elif tool == "stroke":
            mask = self._stroke(points)
        elif tool == "radius":
            mask = self._sweep(points[0], points[0], math.dist(points[0], points[-1]), cover)
        else:
            if tool == "rectangle" or len(points) < 3:
                xs, ys = zip(*points)
                xmin, xmax = max(left, min(xs)), min(right, max(xs))
                ymin, ymax = max(bottom, min(ys)), min(top, max(ys))
                mask = np.zeros(self.shape, dtype=bool)
                if xmax <= xmin or ymax <= ymin:
                    return mask
                start = math.floor(snap_pixel((xmin - left) / self.size))
                stop = math.ceil(snap_pixel((xmax - left) / self.size))
                first = math.floor(snap_pixel((top - ymax) / self.size))
                last = math.ceil(snap_pixel((top - ymin) / self.size))
                mask[first:last, start:stop] = True
                polygon = _rectangle(xmin, ymax, xmax, ymin)
            elif tool == "freehand":
                ring = ogr.Geometry(ogr.wkbLinearRing)
                for x, y in points:
                    ring.AddPoint_2D(x, y)
                ring.CloseRings()
                polygon = ogr.Geometry(ogr.wkbPolygon)
                polygon.AddGeometry(ring)
                if not polygon.IsValid():
                    polygon = _polygonal(polygon.MakeValid())
                if polygon is None:
                    raise ValueError(tr("Trace uma área com o mouse."))
                polygon = _polygonal(self.tile.Intersection(polygon))
                if polygon is None:
                    return np.zeros(self.shape, dtype=bool)
                mask = self._burn(polygon).astype(bool)
            else:
                raise ValueError(tr("Ação de navegação inválida."))
            if cover is not None:
                for i in np.flatnonzero(mask & (cover == 2)):
                    part = ogr.CreateGeometryFromWkb(self.cell_wkb(int(i), True))
                    mask.flat[i] = _polygonal(part.Intersection(polygon)) is not None
        if cover is not None:
            mask &= cover != 0
        return mask


class BrushStroke:
    def __init__(self, grid, cover, radius, eligible=None):
        if not math.isfinite(radius) or radius < 0:
            raise ValueError(tr("Dados de grade inválidos."))
        self.grid = grid
        self.cover = cover
        self.radius = radius
        self.eligible = eligible
        self.mask = np.zeros(grid.shape, dtype=bool)
        self.previous = None
        self.count = 0

    def indexes(self):
        return np.flatnonzero(self.mask)

    def _window(self, a, b):
        grid = self.grid
        left, right, bottom, top = grid.bounds

        # Uma célula de folga inclui os traços sobre as divisões da grade.
        def span(start, end, limit):
            first = max(0, math.floor((start - self.radius) / grid.size) - 1)
            last = min(limit, math.ceil((end + self.radius) / grid.size) + 1)
            return first, last

        c0, c1 = span(min(a[0], b[0]) - left, max(a[0], b[0]) - left, grid.cols)
        r0, r1 = span(top - max(a[1], b[1]), top - min(a[1], b[1]), grid.rows)
        if c1 <= c0 or r1 <= r0:
            return None
        bounds = (
            left + c0 * grid.size, min(right, left + c1 * grid.size),
            max(bottom, top - r1 * grid.size), top - r0 * grid.size,
        )
        return Grid(grid.tile, grid.size, r1 - r0, c1 - c0, bounds), (slice(r0, r1), slice(c0, c1))

    def extend(self, point):
        if not all(math.isfinite(v) for v in point):
            raise ValueError(tr("Dados de grade inválidos."))
        if self.previous == point:
            return []
        start = self.previous or point
        self.previous = point
        window = self._window(start, point)
        if window is None:
            return []
        grid, region = window
        cover = self.cover[region] if self.cover is not None else None
        if self.radius:
            added = grid._sweep(start, point, self.radius, cover)
        elif start != point:
            added = grid._stroke((start, point))
        else:
            added = grid._click(point)
        if cover is not None:
            added &= cover != 0
        if self.eligible is not None:
            added &= self.eligible[region]
        added &= ~self.mask[region]
        count = int(np.count_nonzero(added))
        if not count:
            return []
        self.mask[region] |= added
        self.count += count
        # Cada par de transições delimita uma faixa horizontal, sem redesenhar células já pintadas.
        padded = np.pad(added, ((0, 0), (1, 1)))
        rows, cols = np.nonzero(padded[:, 1:] != padded[:, :-1])
        rows += region[0].start
        cols += region[1].start
        first = rows[::2] * self.grid.cols + cols[::2]
        last = rows[::2] * self.grid.cols + cols[1::2] - 1
        return list(zip(first.tolist(), last.tolist()))
