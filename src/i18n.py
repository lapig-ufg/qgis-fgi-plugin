import json
from pathlib import Path

_CATALOGS = Path(__file__).resolve().parents[1] / "i18n"
_messages = {}
_locale = "pt_BR"


def language_code():
    language = _locale.replace("-", "_").split("_")[0].lower()
    return language if language in ("pt", "es", "en", "fr") else "en"


def set_language(locale):
    global _messages, _locale
    _locale = locale if locale and locale != "C" else "en_US"
    language = language_code()
    catalog = _CATALOGS / f"{language}.json"
    _messages = {} if language == "pt" else json.loads(catalog.read_text(encoding="utf-8"))


def tr(message, **values):
    text = _messages.get(message, message)
    return text.format(**values) if values else text


def ui_locale():
    from qgis.PyQt.QtCore import QLocale

    return QLocale(_locale)


def date_format():
    from qgis.PyQt.QtCore import QLocale

    pattern = ui_locale().dateFormat(QLocale.FormatType.ShortFormat)
    return pattern if "yyyy" in pattern else pattern.replace("yy", "yyyy")


def display_date(value):
    from qgis.PyQt.QtCore import QDate, Qt

    date = QDate.fromString(value or "", Qt.DateFormat.ISODate)
    return ui_locale().toString(date, date_format()) if date.isValid() else value or ""
