from configparser import ConfigParser
from pathlib import Path

from qgis.PyQt.QtGui import QIcon

from .i18n import language_code

ROOT = Path(__file__).resolve().parents[1]


def _read():
    config = ConfigParser(interpolation=None)
    with (ROOT / "metadata.txt").open(encoding="utf-8") as source:
        config.read_file(source)
    return config["general"]


INFO = _read()
DESCRIPTION_PT = INFO["description[pt]"]


def changelog():
    return INFO.get(f"changelog[{language_code()}]", INFO["changelog"])


def plugin_icon():
    return QIcon(str(ROOT / INFO["icon"]))
