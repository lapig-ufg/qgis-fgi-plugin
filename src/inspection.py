from datetime import datetime, timezone
from uuid import uuid4

from qgis.core import QgsGeometry

from .i18n import tr
from .mapview import geometry
from .spatial import check_cancel, merge, segment, split


def make_segment(path, x, y, options, cancel):
    check_cancel(cancel)
    wkb = segment(path, x, y, cancel=cancel, **options)
    check_cancel(cancel)
    return wkb


def settings(campaign, action, value):
    prefs = campaign.preferences
    if action == "favorite":
        favorites = prefs.setdefault("favorites", [])
        if value in favorites:
            favorites.remove(value)
        else:
            favorites.append(value)
    elif action == "advance":
        prefs["advance"] = value
    else:
        prefs.update(value)
    campaign.set_preferences(prefs)


def classification_metadata(campaign, values, lookup, *, cell_id=None):
    current = campaign.current
    if not current:
        raise ValueError(tr("Selecione uma amostra."))
    observation = campaign.observation(cell_id or current["id"], current["source"])
    metadata = dict(observation["metadata"] if observation else {})
    if values["date"] != metadata.get("date"):
        for key in ("start_date", "end_date", "sensor", "source", "resolution", "level"):
            metadata.pop(key, None)
        if values["date"]:
            metadata.update(start_date=values["date"], end_date=values["date"])
    if lookup and values["date"] == lookup["date"]:
        metadata.update(lookup)
    metadata.pop("review", None)
    metadata.update(values)
    metadata["interpreter"] = campaign.config["interpreter"]
    metadata["classified_at"] = datetime.now(timezone.utc).isoformat()
    return metadata


def classify(campaign, code, values, lookup):
    current = campaign.current
    prefs = campaign.preferences
    metadata = classification_metadata(campaign, values, lookup)
    campaign.classify(code, metadata, prefs.get("advance", True), prefs.get("pause_on_change", True))
    return current


def navigate(campaign, action, value):
    if action == "visit":
        if not campaign.find_block(value["block"]):
            raise ValueError(tr("Bloco de revisão não encontrado."))
        campaign.select_source(value["source"])
        campaign.select_sample(value["id"])
    elif action == "search":
        if not campaign.find_block(str(value)):
            if campaign.tiled:
                raise ValueError(tr("Tile de FID {value} não encontrado.", value=value))
            raise ValueError(tr("Bloco de FID {value} não encontrado.", value=value))
    elif action == "return":
        campaign.return_from_search()
    elif action == "pause":
        campaign.pause(not campaign.paused)
    elif action == "source":
        campaign.select_source(value)
    elif action in ("previous", "next"):
        return campaign.move(1 if action == "next" else -1)
    elif action in ("previous_block", "next_block"):
        return campaign.move_block(1 if action == "next_block" else -1)
    elif action == "skip":
        return campaign.skip_block()
    elif action == "undo":
        if not campaign.undo():
            raise ValueError(tr("Não há alterações para desfazer."))
    else:
        raise ValueError(tr("Ação de navegação inválida."))
    return True


def edit_geometry(campaign, view, mode, points):
    current = campaign.current
    if mode in ("pick", "merge"):
        target = view.at(points[0])
        if not target:
            raise ValueError(tr("Selecione uma amostra no mapa."))
        if mode == "pick":
            campaign.select_sample(target)
            return
        if not current or target == current["id"]:
            raise ValueError(tr("Selecione outra área para unir."))
        other = view.layer.getFeature(view.fids[target]).geometry()
        wkbs = [merge([current["wkb"], bytes(other.asWkb())])]
        replace(campaign, wkbs, [current["id"], target])
    elif mode == "point":
        replace(campaign, [bytes(QgsGeometry.fromPointXY(points[0]).asWkb())])
    elif mode == "draw":
        if len(points) < 3:
            raise ValueError(tr("O desenho exige pelo menos três vértices."))
        polygon = QgsGeometry.fromPolygonXY([points + [points[0]]])
        view.check_area(polygon)
        replace(campaign, [bytes(polygon.asWkb())])
    elif mode == "reshape":
        if not current or len(points) != 2:
            raise ValueError(tr("Selecione o vértice e a nova posição."))
        area = geometry(current["wkb"])
        _, index, *_ = area.closestVertex(points[0])
        if index < 0 or not area.moveVertex(points[1].x(), points[1].y(), index):
            raise ValueError(tr("Não foi possível mover o vértice."))
        view.check_area(area, current["id"])
        replace(campaign, [bytes(area.asWkb())], [current["id"]])
    elif mode == "split":
        if len(points) < 2 or not current:
            raise ValueError(tr("Trace uma linha que atravesse a área selecionada."))
        line = QgsGeometry.fromPolylineXY(points)
        parts = split(current["wkb"], bytes(line.asWkb()))
        replace(campaign, parts, [current["id"]])


def replace(campaign, wkbs, previous=()):
    current = campaign.current
    block = current["block"] if current else "1"
    samples = [{"id": uuid4().hex[:12], "block": block, "wkb": wkb} for wkb in wkbs]
    campaign.replace_samples(list(previous), samples)
