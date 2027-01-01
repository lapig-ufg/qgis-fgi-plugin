import json
import zlib

import numpy as np

from .campaign import Campaign, _json
from .grid import Grid, unpack
from .i18n import tr
from .spatial import check_cancel


class TileCampaign(Campaign):
    tiled = True
    format_version = 2

    def _insert(self, samples, cancel=None, importing=False):
        db = self._db
        db.execute("""CREATE TABLE grids(
            sample INTEGER PRIMARY KEY REFERENCES samples, coverage BLOB, cells INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE classified_grid(
            sample INTEGER NOT NULL, source TEXT NOT NULL, pixels BLOB, done INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(sample,source), FOREIGN KEY(sample,source) REFERENCES observations(sample,source)
            ) WITHOUT ROWID""")
        db.execute("""CREATE TABLE strokes(
            event INTEGER PRIMARY KEY REFERENCES history ON DELETE CASCADE, code TEXT, metadata TEXT NOT NULL,
            previous BLOB, previous_done INTEGER NOT NULL)""")
        db.execute("CREATE INDEX tile_history ON history(sample,source)")
        first = super()._insert(samples, cancel, importing)
        total = 0
        for record in db.execute("SELECT position,wkb FROM samples"):
            check_cancel(cancel)
            grid = Grid.from_wkb(record["wkb"], float(self.config["cell_size"]))
            coverage, count = grid.coverage(cancel)
            total += count
            db.execute("INSERT INTO grids VALUES (?,?,?)", (record["position"], coverage, count))
        db.execute("INSERT INTO classified_grid(sample,source) SELECT sample,source FROM observations")
        db.execute("UPDATE session SET total=?", (total * len(self._required),))
        return first

    def tiles(self):
        for row in self._db.execute("SELECT id,wkb FROM samples ORDER BY position"):
            yield dict(row)

    def tile_progress(self):
        return tuple(
            self._db.execute(
                "SELECT s.position,(SELECT count(*) FROM samples),c.done,g.cells FROM session u "
                "JOIN samples s ON s.position=u.sample JOIN grids g ON g.sample=s.position "
                "JOIN classified_grid c ON c.sample=u.sample AND c.source=u.source"
            ).fetchone()
        )

    def _state(self, tile, source):
        row = self._db.execute(
            "SELECT s.position,s.wkb,g.coverage,g.cells,c.done,c.pixels FROM samples s "
            "JOIN grids g ON g.sample=s.position JOIN classified_grid c ON c.sample=s.position "
            "WHERE s.id=? AND c.source=?",
            (tile, source),
        ).fetchone()
        if row is None:
            raise ValueError(tr("Selecione uma amostra."))
        grid = Grid.from_wkb(row["wkb"], float(self.config["cell_size"]))
        cover = unpack(row["coverage"], grid.shape, "u1") if row["coverage"] else None
        pixels = unpack(row["pixels"], grid.shape, "<u4")
        return row, grid, cover, pixels

    def _legend(self, sample, source, metadata=True):
        records = self._db.execute(
            "SELECT h.event, t.code, CASE WHEN ? THEN t.metadata END "
            "FROM history h JOIN strokes t ON t.event=h.event "
            "WHERE h.sample=? AND h.source=?",
            (metadata, sample, source),
        )
        return {0: (None, {}), **{r[0]: (r[1], json.loads(r[2]) if metadata else {}) for r in records}}

    def display_grid(self):
        current = self.current
        row, grid, cover, pixels = self._state(current["id"], current["source"])
        legend = self._legend(row["position"], current["source"], False)
        return grid, cover, pixels, {key: value[0] for key, value in legend.items()}

    def replace_samples(self, old_ids, new_samples):
        raise ValueError(tr("Ação de navegação inválida."))

    def classify(self, *args, **kwargs):
        raise ValueError(tr("Escolha uma classe e arraste sobre a grade."))

    def paint(self, code, metadata, points, tool, advance=False, pause_on_change=True, cancel=None):
        if code is not None and code not in self._codes:
            raise ValueError(tr("A classe informada não pertence à campanha."))
        check_cancel(cancel)
        with self._write():
            current = self.current
            source = current["source"]
            row, grid, cover, pixels = self._state(current["id"], source)
            selected = grid.selection(points, tool, cover)
            if code is None:
                selected &= pixels != 0
            count = int(np.count_nonzero(selected))
            if not count:
                return 0
            sample = row["position"]
            old_count = row["done"]
            added = count - int(np.count_nonzero(pixels[selected])) if code is not None else -count
            done = old_count + added
            encoded = _json(metadata)
            db = self._db
            event = db.execute(
                "INSERT INTO history (sample,source,code,metadata) "
                "SELECT sample,source,code,metadata FROM observations WHERE sample=? AND source=?",
                (sample, source),
            ).lastrowid
            # Cada célula guarda a referência ao gesto que definiu sua classe e seus metadados.
            db.execute(
                "INSERT INTO strokes VALUES (?,?,?,?,?)", (event, code, encoded, row["pixels"], old_count)
            )
            pixels[selected] = event if code is not None else 0
            data = zlib.compress(pixels, 1) if done else None
            db.execute(
                "UPDATE classified_grid SET pixels=?,done=? WHERE sample=? AND source=?",
                (data, done, sample, source),
            )
            db.execute(
                "UPDATE observations SET code=?,metadata=? WHERE sample=? AND source=?",
                (code if done == row["cells"] else None, encoded, sample, source),
            )
            if source in self._required:
                db.execute("UPDATE session SET classified=classified+?", (added,))
            if advance and done == row["cells"] and added > 0 and not self.paused:
                self._pending(pause_on_change)
            check_cancel(cancel)
            return count

    def undo(self):
        with self._write():
            db = self._db
            event = db.execute(
                "SELECT h.*,t.previous,t.previous_done,c.done FROM history h "
                "JOIN strokes t ON t.event=h.event JOIN classified_grid c ON c.sample=h.sample "
                "AND c.source=h.source ORDER BY h.event DESC LIMIT 1"
            ).fetchone()
            if not event:
                return False
            sample, source = event["sample"], event["source"]
            db.execute(
                "UPDATE classified_grid SET pixels=?,done=? WHERE sample=? AND source=?",
                (event["previous"], event["previous_done"], sample, source),
            )
            db.execute(
                "UPDATE observations SET code=?,metadata=? WHERE sample=? AND source=?",
                (event["code"], event["metadata"], sample, source),
            )
            delta = event["previous_done"] - event["done"] if source in self._required else 0
            db.execute(
                "UPDATE session SET sample=?,source=?,classified=classified+?", (sample, source, delta)
            )
            db.execute("DELETE FROM history WHERE event=?", (event["event"],))
            return True

    def observation(self, sample_id, source_id):
        tile, sep, number = sample_id.partition(":")
        if not sep:
            record = self._db.execute(
                "SELECT o.metadata FROM observations o JOIN samples s ON s.position=o.sample "
                "WHERE s.id=? AND o.source=?",
                (tile, source_id),
            ).fetchone()
            return (
                {"code": None, "metadata": json.loads(record[0])}
                if record and record[0] != "{}"
                else None
            )
        if not number.isdecimal():
            return None
        row, _, _, pixels = self._state(tile, source_id)
        index = int(number) - 1
        if not 0 <= index < pixels.size or not pixels.flat[index]:
            return None
        code, meta = self._legend(row["position"], source_id)[int(pixels.flat[index])]
        return {"code": code, "metadata": meta}

    def select_sample(self, sample_id):
        return super().select_sample(sample_id.partition(":")[0])

    def _cells(self, tile, source, geometry=True, status="all"):
        row, grid, cover, pixels = self._state(tile, source)
        legend = self._legend(row["position"], source)
        if status == "all":
            indexes = range(pixels.size) if cover is None else np.flatnonzero(cover)
        else:
            matches = {
                "pending": lambda code, meta: code is None,
                "classified": lambda code, meta: code is not None,
                "flagged": lambda code, meta: meta.get("review"),
                "undated": lambda code, meta: code is not None and meta.get("unknown_date"),
            }
            if status not in matches:
                raise ValueError(tr("Filtro de revisão inválido."))
            events = [key for key, (code, meta) in legend.items() if matches[status](code, meta)]
            mask = np.isin(pixels, events)
            if cover is not None:
                mask &= cover != 0
            indexes = np.flatnonzero(mask)
        for index in indexes:
            i = int(index)
            code, meta = legend[int(pixels.flat[i])]
            record = {"id": f"{tile}:{i + 1}", "block": tile, "source": source, "code": code}
            if geometry:
                record["wkb"] = grid.cell_wkb(i, cover is not None and cover.flat[i] == 2)
                record["metadata"] = meta
            else:
                record["date"] = meta.get("date", "")
            yield record

    def samples(self, block):
        return self._cells(block, self.source_id)

    def rows(self):
        for tile in self.tiles():
            for source in self._sources:
                yield from self._cells(tile["id"], source)

    def review(self, status, offset=0, limit=100):
        if offset < 0 or not 1 <= limit <= 101:
            raise ValueError(tr("Filtro de revisão inválido."))
        results = []
        for tile in self.tiles():
            for source in self._sources:
                for item in self._cells(tile["id"], source, False, status):
                    if offset:
                        offset -= 1
                        continue
                    results.append(item)
                    if len(results) == limit:
                        return results
        return results
