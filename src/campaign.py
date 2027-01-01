from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .i18n import tr

_APPLICATION_ID = int.from_bytes(b"FGI1", "big")
_VERSION = 1

_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE settings (config TEXT NOT NULL, preferences TEXT NOT NULL DEFAULT '{}');
CREATE TABLE sources (id TEXT PRIMARY KEY NOT NULL);
CREATE TABLE blocks (position INTEGER PRIMARY KEY, fid TEXT NOT NULL UNIQUE);
CREATE TABLE samples (
    position INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    block INTEGER NOT NULL REFERENCES blocks,
    wkb BLOB NOT NULL
);
CREATE INDEX block_samples ON samples(block);
CREATE TABLE observations (
    sample INTEGER NOT NULL REFERENCES samples ON DELETE CASCADE,
    source TEXT NOT NULL REFERENCES sources,
    block INTEGER NOT NULL REFERENCES blocks,
    code TEXT,
    metadata TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (sample, source)
) WITHOUT ROWID;
CREATE INDEX pending ON observations(source, block, sample) WHERE code IS NULL;
CREATE TABLE session (
    sample INTEGER REFERENCES samples ON DELETE SET NULL,
    source TEXT NOT NULL REFERENCES sources,
    paused INTEGER NOT NULL DEFAULT 0,
    saved_sample INTEGER REFERENCES samples,
    saved_source TEXT REFERENCES sources,
    saved_pause INTEGER,
    classified INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    CHECK (classified BETWEEN 0 AND total)
);
CREATE TABLE history (
    event INTEGER PRIMARY KEY,
    sample INTEGER,
    source TEXT NOT NULL,
    code TEXT,
    metadata TEXT,
    boundary INTEGER
);
CREATE TABLE removed (
    event INTEGER NOT NULL REFERENCES history ON DELETE CASCADE,
    position INTEGER NOT NULL,
    id TEXT NOT NULL,
    block INTEGER NOT NULL,
    wkb BLOB NOT NULL,
    PRIMARY KEY (event, position)
);
"""


def _json(value: dict) -> str:
    if not isinstance(value, dict):
        raise ValueError(tr("Os dados devem ser fornecidos em um dicionário."))
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError) as error:
        raise ValueError(tr("Os dados não podem ser representados em JSON.")) from error


def _field(record: dict, key: str) -> str:
    value = record.get(key) if isinstance(record, dict) else None
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(tr("O campo «{key}» deve conter um texto válido.", key=key))
    return value


def _identifiers(config: dict, key: str, field: str) -> tuple[str, ...]:
    records = config.get(key)
    if not isinstance(records, list) or not records:
        raise ValueError(tr("A lista «{key}» é obrigatória.", key=key))
    ids = tuple(_field(item, field) for item in records)
    if len(set(ids)) != len(ids):
        raise ValueError(tr("A lista «{key}» contém identificadores repetidos.", key=key))
    return ids


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema = OFF")
    db.execute("PRAGMA foreign_keys = ON")
    return db


class Campaign:
    tiled = False
    format_version = _VERSION

    def __init__(self, path: Path, db: sqlite3.Connection, config: dict):
        self.path = str(path)
        self._db = db
        self._version = db.execute("PRAGMA data_version").fetchone()[0]
        if not isinstance(config, dict) or config.get("mode") not in ("grid", "points", "areas"):
            raise ValueError(tr("Modo de inspeção inválido."))
        self.config = config
        self._codes = set(_identifiers(config, "classes", "code"))
        self._sources = _identifiers(config, "sources", "id")
        if any(not isinstance(s.get("required", True), bool) for s in config["sources"]):
            raise ValueError(tr("A obrigatoriedade da fonte deve ser um valor lógico."))
        self._required = tuple(s["id"] for s in config["sources"] if s.get("required", True))
        if not self._required:
            raise ValueError(tr("Selecione pelo menos uma fonte obrigatória."))

    @classmethod
    def create(
        cls,
        path: str,
        config: dict,
        samples: Iterable[dict],
        cancel: Callable[[], bool] | None = None,
    ) -> Campaign:
        target = Path(path).absolute()
        encoded = _json(config)
        if config.get("method") == "tiles" and config.get("mode") == "grid":
            from .tiles import TileCampaign

            cls = TileCampaign
        if cancel and cancel():
            raise InterruptedError(tr("Criação da campanha cancelada."))
        try:
            target.touch(exist_ok=False, mode=0o600)
        except FileExistsError as error:
            raise FileExistsError(tr("Já existe um arquivo no destino da campanha.")) from error
        db = None
        try:
            db = _connect(target)
            campaign = cls(target, db, json.loads(encoded))
            with db:
                db.executescript(_SCHEMA)
                db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {campaign.format_version}")
                db.execute("INSERT INTO settings (config) VALUES (?)", (encoded,))
                db.executemany("INSERT INTO sources VALUES (?)", ((s,) for s in campaign._sources))
                db.execute("INSERT INTO session (source) VALUES (?)", (campaign._required[0],))
                first = campaign._insert(samples, cancel, importing=True)
                if first is None and config["mode"] == "grid":
                    raise ValueError(tr("A grade não contém amostras."))
                if not campaign._pending(False):
                    db.execute("UPDATE session SET sample = ?", (first,))
            return campaign
        except BaseException:
            if db is not None:
                db.close()
            target.unlink(missing_ok=True)
            raise

    @classmethod
    def open(cls, path: str) -> Campaign:
        target = Path(path).absolute()
        if not target.is_file():
            raise FileNotFoundError(tr("Arquivo de campanha não encontrado."))
        db = _connect(target)
        try:
            if db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID:
                raise ValueError(tr("O arquivo não contém uma campanha de inspeção."))
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 2:
                from .tiles import TileCampaign

                cls = TileCampaign
            elif version != _VERSION:
                raise ValueError(tr("Versão de campanha incompatível."))
            row = db.execute("SELECT config FROM settings").fetchone()
            if not row or not db.execute("SELECT 1 FROM session").fetchone():
                raise ValueError(tr("Campanha incompleta."))
            config = json.loads(row[0])
            if not isinstance(config, dict):
                raise ValueError(tr("Campanha incompleta."))
            tiled = config.get("mode") == "grid" and config.get("method") == "tiles"
            if tiled != cls.tiled or (tiled and not db.execute("SELECT 1 FROM grids LIMIT 1").fetchone()):
                raise ValueError(tr("Campanha incompleta."))
            return cls(target, db, config)
        except (sqlite3.DatabaseError, json.JSONDecodeError) as error:
            db.close()
            raise ValueError(tr("Não foi possível ler o arquivo de campanha.")) from error
        except BaseException:
            db.close()
            raise

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _write(self) -> Iterator[None]:
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if self._db.execute("PRAGMA data_version").fetchone()[0] != self._version:
                raise RuntimeError(
                    tr("Outra sessão alterou a campanha. Reabra o arquivo antes de continuar.")
                )
            yield

    @property
    def preferences(self) -> dict:
        return json.loads(self._db.execute("SELECT preferences FROM settings").fetchone()[0])

    def set_preferences(self, preferences: dict) -> None:
        with self._write():
            self._db.execute("UPDATE settings SET preferences = ?", (_json(preferences),))

    def _insert(
        self, samples: Iterable[dict], cancel: Callable[[], bool] | None = None, importing: bool = False
    ) -> int | None:
        first = previous = None
        count = classified = 0
        for sample in samples:
            if cancel and cancel():
                raise InterruptedError(tr("Criação da campanha cancelada."))
            fid, sample_id = _field(sample, "block"), _field(sample, "id")
            wkb = sample.get("wkb")
            if not isinstance(wkb, (bytes, bytearray, memoryview)) or not wkb:
                raise ValueError(
                    tr("Geometria ausente ou inválida na amostra {sample_id}.", sample_id=sample_id)
                )
            if fid != previous:
                self._db.execute("INSERT OR IGNORE INTO blocks (fid) VALUES (?)", (fid,))
                block = self._db.execute("SELECT position FROM blocks WHERE fid = ?", (fid,)).fetchone()[
                    0
                ]
                previous = fid
            try:
                position = self._db.execute(
                    "INSERT INTO samples (id, block, wkb) VALUES (?, ?, ?)", (sample_id, block, wkb)
                ).lastrowid
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    tr(
                        "Identificador de amostra repetido ou inválido ({sample_id}).",
                        sample_id=sample_id,
                    )
                ) from error
            first = first or position
            count += 1
            self._db.execute(
                "INSERT INTO observations (sample, block, source) SELECT ?, ?, id FROM sources",
                (position, block),
            )
            observations = sample.get("observations", {})
            if not isinstance(observations, dict) or (observations and not importing):
                raise ValueError(
                    tr("As observações iniciais são permitidas apenas na criação da campanha.")
                )
            for source, observed in observations.items():
                if source not in self._sources or not isinstance(observed, dict):
                    raise ValueError(tr("Fonte ou observação inválida na importação."))
                self._record(
                    position, source, observed.get("code"), observed.get("metadata", {}), importing=True
                )
                classified += source in self._required
        if cancel and cancel():
            raise InterruptedError(tr("Criação da campanha cancelada."))
        self._db.execute(
            "UPDATE session SET total = total + ?, classified = classified + ?",
            (count * len(self._required), classified),
        )
        return first

    @property
    def current(self) -> dict | None:
        row = self._db.execute(
            "SELECT s.id, b.fid AS block, s.wkb, c.source FROM session c "
            "JOIN samples s ON s.position = c.sample JOIN blocks b ON b.position = s.block"
        ).fetchone()
        return dict(row) if row else None

    @property
    def source_id(self) -> str:
        return self._db.execute("SELECT source FROM session").fetchone()[0]

    @property
    def paused(self) -> bool:
        return bool(self._db.execute("SELECT paused FROM session").fetchone()[0])

    def pause(self, paused: bool) -> None:
        with self._write():
            self._db.execute("UPDATE session SET paused = ?", (bool(paused),))

    def progress(self) -> tuple[int, int]:
        row = self._db.execute("SELECT classified, total FROM session").fetchone()
        return row[0], row[1]

    def samples(self, block: str) -> Iterator[dict]:
        rows = self._db.execute(
            "SELECT s.id, b.fid AS block, s.wkb, o.code FROM blocks b "
            "JOIN samples s ON s.block = b.position "
            "JOIN observations o ON o.sample = s.position AND o.source = (SELECT source FROM session) "
            "WHERE b.fid = ? ORDER BY s.position",
            (block,),
        )
        for row in rows:
            yield dict(row)

    def observation(self, sample_id: str, source_id: str) -> dict | None:
        row = self._db.execute(
            "SELECT o.code, o.metadata FROM samples s JOIN observations o ON s.position = o.sample "
            "WHERE s.id = ? AND o.source = ? AND o.code IS NOT NULL",
            (sample_id, source_id),
        ).fetchone()
        return {"code": row[0], "metadata": json.loads(row[1])} if row else None

    def rows(self) -> Iterator[dict]:
        rows = self._db.execute(
            "SELECT s.id, b.fid AS block, s.wkb, f.id AS source, o.code, o.metadata "
            "FROM samples s JOIN blocks b ON s.block = b.position CROSS JOIN sources f "
            "CROSS JOIN observations o WHERE o.sample = s.position AND o.source = f.id "
            "ORDER BY s.block, s.position, f.rowid"
        )
        for row in rows:
            yield dict(row, metadata=json.loads(row["metadata"]))

    def _position(self) -> sqlite3.Row:
        return self._db.execute(
            "SELECT c.*, s.block FROM session c LEFT JOIN samples s ON c.sample = s.position"
        ).fetchone()

    def _record(
        self, sample: int, source: str, code: str, metadata: dict, *, importing: bool = False
    ) -> None:
        if not isinstance(code, str) or code not in self._codes:
            raise ValueError(tr("A classe informada não pertence à campanha."))
        encoded = _json(metadata)
        if not importing:
            previous = self._db.execute(
                "SELECT code, metadata FROM observations WHERE sample = ? AND source = ?",
                (sample, source),
            ).fetchone()
            if previous["code"] == code and previous["metadata"] == encoded:
                return
            self._db.execute(
                "INSERT INTO history (sample, source, code, metadata) VALUES (?, ?, ?, ?)",
                (sample, source, previous["code"], previous["metadata"]),
            )
            if previous["code"] is None and source in self._required:
                self._db.execute("UPDATE session SET classified = classified + 1")
        self._db.execute(
            "UPDATE observations SET code = ?, metadata = ? WHERE sample = ? AND source = ?",
            (code, encoded, sample, source),
        )

    def classify(
        self, code: str, metadata: dict, advance: bool = True, pause_on_change: bool = True
    ) -> None:
        with self._write():
            current = self._position()
            sample, source = current["sample"], current["source"]
            if sample is None:
                raise ValueError(tr("Nenhuma amostra selecionada."))
            self._record(sample, source, code, metadata)
            if advance and not current["paused"]:
                self._pending(pause_on_change)

    def _pending(self, pause_on_change: bool) -> bool:
        current = self._position()
        active = current["source"]
        sources = [active]
        if active in self._required:
            index = self._required.index(active)
            sources.extend(self._required[index + 1:] + self._required[:index])
        else:
            sources.extend(self._required)
        for source in sources:
            candidate = None
            if source == active and current["sample"] is not None:
                candidate = self._db.execute(
                    "SELECT sample FROM observations WHERE source = ? AND code IS NULL "
                    "AND (block, sample) > (?, ?) ORDER BY block, sample LIMIT 1",
                    (source, current["block"], current["sample"]),
                ).fetchone()
            if not candidate:
                candidate = self._db.execute(
                    "SELECT sample FROM observations WHERE source = ? AND code IS NULL "
                    "ORDER BY block, sample LIMIT 1",
                    (source,),
                ).fetchone()
            if candidate:
                self._db.execute(
                    "UPDATE session SET sample = ?, source = ?, paused = paused OR ?",
                    (candidate[0], source, source != active and pause_on_change),
                )
                return True
        return False

    def next_pending(self, pause_on_change: bool = True) -> bool:
        with self._write():
            return self._pending(pause_on_change)

    def _select(self, row: sqlite3.Row | None) -> bool:
        if row is None:
            return False
        self._db.execute("UPDATE session SET sample = ?", (row[0],))
        return True

    def select_source(self, source_id: str) -> bool:
        if source_id not in self._sources:
            return False
        with self._write():
            self._db.execute("UPDATE session SET source = ?", (source_id,))
            return True

    def select_sample(self, sample_id: str) -> bool:
        with self._write():
            return self._select(
                self._db.execute("SELECT position FROM samples WHERE id = ?", (sample_id,)).fetchone()
            )

    def move(self, delta: int) -> bool:
        if not delta:
            return False
        with self._write():
            current = self._position()
            # Na comparação por tupla, o SQLite percorre o bloco desde o início
            # porque a posição da amostra corresponde ao rowid.
            query = (
                "SELECT position, block FROM samples WHERE block = ? AND position > ? "
                "UNION ALL SELECT position, block FROM samples WHERE block > ? "
                "ORDER BY block, position LIMIT 1 OFFSET ?"
                if delta > 0 else
                "SELECT position, block FROM samples WHERE block = ? AND position < ? "
                "UNION ALL SELECT position, block FROM samples WHERE block < ? "
                "ORDER BY block DESC, position DESC LIMIT 1 OFFSET ?"
            )
            params = (current["block"], current["sample"], current["block"], abs(delta) - 1)
            return self._select(self._db.execute(query, params).fetchone())

    def move_block(self, delta: int) -> bool:
        if not delta:
            return False
        with self._write():
            query = (
                "SELECT position FROM samples WHERE block = "
                "(SELECT position FROM blocks WHERE position > ? "
                "AND EXISTS (SELECT 1 FROM samples WHERE block = blocks.position) "
                "ORDER BY position LIMIT 1 OFFSET ?) ORDER BY position LIMIT 1"
                if delta > 0 else
                "SELECT position FROM samples WHERE block = "
                "(SELECT position FROM blocks WHERE position < ? "
                "AND EXISTS (SELECT 1 FROM samples WHERE block = blocks.position) "
                "ORDER BY position DESC LIMIT 1 OFFSET ?) ORDER BY position LIMIT 1"
            )
            params = (self._position()["block"], abs(delta) - 1)
            return self._select(self._db.execute(query, params).fetchone())

    def skip_block(self) -> bool:
        return self.move_block(1)

    @property
    def searching(self) -> bool:
        return self._db.execute("SELECT saved_sample FROM session").fetchone()[0] is not None

    def find_block(self, fid: str) -> bool:
        with self._write():
            row = self._db.execute(
                "SELECT position FROM samples WHERE block = (SELECT position FROM blocks WHERE fid = ?) "
                "ORDER BY position LIMIT 1",
                (fid,),
            ).fetchone()
            if row is None:
                return False
            self._db.execute(
                "UPDATE session SET saved_sample = sample, saved_source = source, saved_pause = paused "
                "WHERE saved_sample IS NULL"
            )
            self._db.execute("UPDATE session SET sample = ?, paused = 1", (row[0],))
            return True

    def return_from_search(self) -> bool:
        with self._write():
            cursor = self._db.execute(
                "UPDATE session SET sample = saved_sample, source = saved_source, paused = saved_pause, "
                "saved_sample = NULL, saved_source = NULL, saved_pause = NULL WHERE saved_sample IS NOT NULL"
            )
            return cursor.rowcount > 0

    def replace_samples(self, old_ids: list[str], new_samples: list[dict]) -> None:
        if not old_ids and not new_samples:
            return
        with self._write():
            event = self._db.execute(
                "INSERT INTO history (sample, source, boundary) "
                "SELECT sample, source, COALESCE((SELECT MAX(position) FROM samples), 0) FROM session"
            ).lastrowid
            for sample_id in old_ids:
                saved = self._db.execute(
                    "INSERT INTO removed SELECT ?, position, id, block, wkb FROM samples WHERE id = ? "
                    "AND position IS NOT (SELECT saved_sample FROM session) "
                    "AND NOT EXISTS (SELECT 1 FROM observations WHERE sample = position AND code IS NOT NULL)",
                    (event, sample_id),
                ).rowcount
                if not saved:
                    raise ValueError(
                        tr("Amostra inexistente, já classificada ou reservada para retorno da busca.")
                    )
                self._db.execute("DELETE FROM samples WHERE id = ?", (sample_id,))
            self._db.execute(
                "UPDATE session SET total = total - ?", (len(old_ids) * len(self._required),)
            )
            first = self._insert(new_samples)
            if first is not None:
                self._db.execute("UPDATE session SET sample = ?", (first,))
            elif self._position()["sample"] is None:
                row = self._db.execute(
                    "SELECT position FROM samples ORDER BY block, position LIMIT 1"
                ).fetchone()
                if not self._select(row) and self.config["mode"] == "grid":
                    raise ValueError(tr("A grade não pode ficar vazia."))

    def _restore_samples(self, event: sqlite3.Row) -> None:
        # A sequência é crescente mesmo após exclusões. Na pilha de desfazer, as posições
        # acima do limite pertencem exclusivamente à edição espacial mais recente.
        if (self._position()["saved_sample"] or 0) > event["boundary"]:
            raise ValueError(tr("Retorne da busca antes de desfazer a edição espacial."))
        deleted = self._db.execute(
            "DELETE FROM samples WHERE position > ?", (event["boundary"],)
        ).rowcount
        restored = self._db.execute(
            "INSERT INTO samples SELECT position, id, block, wkb FROM removed WHERE event = ?",
            (event["event"],),
        ).rowcount
        self._db.execute(
            "INSERT INTO observations (sample, block, source) SELECT r.position, r.block, s.id "
            "FROM removed r CROSS JOIN sources s WHERE event = ?",
            (event["event"],),
        )
        self._db.execute(
            "UPDATE session SET total = total + ?", ((restored - deleted) * len(self._required),)
        )

    def undo(self) -> bool:
        with self._write():
            event = self._db.execute("SELECT * FROM history ORDER BY event DESC LIMIT 1").fetchone()
            if event is None:
                return False
            if event["boundary"] is not None:
                self._restore_samples(event)
            else:
                self._db.execute(
                    "UPDATE observations SET code = ?, metadata = ? WHERE sample = ? AND source = ?",
                    (event["code"], event["metadata"], event["sample"], event["source"]),
                )
                if event["code"] is None and event["source"] in self._required:
                    self._db.execute("UPDATE session SET classified = classified - 1")
            self._db.execute(
                "UPDATE session SET sample = ?, source = ?", (event["sample"], event["source"])
            )
            self._db.execute("DELETE FROM history WHERE event = ?", (event["event"],))
            return True

    def review(self, status, offset=0, limit=100):
        filters = ("pending", "flagged", "undated", "classified", "all")
        if status not in filters or offset < 0 or not 1 <= limit <= 101:
            raise ValueError(tr("Filtro de revisão inválido."))
        return [
            dict(row)
            for row in self._db.execute(
                "SELECT s.id, b.fid AS block, o.source, o.code, json_extract(o.metadata,'$.date') AS date "
                "FROM observations o JOIN samples s ON o.sample = s.position "
                "JOIN blocks b ON o.block = b.position "
                "WHERE CASE ? "
                "WHEN 'pending' THEN o.code IS NULL "
                "WHEN 'flagged' THEN json_extract(o.metadata, '$.review') = 1 "
                "WHEN 'undated' THEN o.code IS NOT NULL AND json_extract(o.metadata, '$.unknown_date') = 1 "
                "WHEN 'classified' THEN o.code IS NOT NULL "
                "WHEN 'all' THEN 1 END "
                "ORDER BY o.sample, o.source LIMIT ? OFFSET ?",
                (status, limit, offset),
            )
        ]
