# Copyright (C) 2022 Tharles de Sousa Andrade | LAPIG - UFG
# SPDX-License-Identifier: MIT

from qgis.core import QgsApplication, QgsSettings
from qgis.PyQt.QtCore import QLocale, Qt, QTimer

from .src.i18n import set_language, tr

try:
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction

from .src.controller import Controller
from .src.dialogs import WhatsNewDialog
from .src.metadata import DESCRIPTION_PT, INFO, plugin_icon
from .src.widgets import InspectionDock

_NEWS_SEEN = "FastGridInspection/seenRedesign"


class QGISFGIPlugin:
    menu = INFO["name"]

    def __init__(self, iface):
        language = QgsSettings().value("locale/userLocale", "", type=str) or QgsApplication.locale()
        set_language(language if language and language != "C" else QLocale.system().name())
        self.iface = iface
        self.action = None
        self.dock = None
        self.controller = None
        self._news_timer = None

    def initGui(self):
        if self.action:
            return
        self.action = QAction(plugin_icon(), tr("Abrir painel do FGI"), self.iface.mainWindow())
        self.action.setToolTip(self.menu)
        self.action.setStatusTip(tr(DESCRIPTION_PT))
        self.action.setObjectName("FGIInspection")
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToMenu(self.menu, self.action)

    def run(self):
        if self.dock is None:
            self.dock = InspectionDock(self.iface.mainWindow())
            self.dock.setWindowIcon(self.action.icon())
            self.controller = Controller(self.iface, self.dock)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
            if not QgsSettings().value(_NEWS_SEEN, False, type=bool):
                self._news_timer = QTimer(self.dock)
                self._news_timer.setSingleShot(True)
                self._news_timer.timeout.connect(self._show_news)
        self.dock.show()
        self.dock.raise_()
        if self._news_timer:
            self._news_timer.start(0)

    def _show_news(self):
        if not self.dock.isVisible():
            return
        dialog = WhatsNewDialog(self.dock)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        QgsSettings().setValue(_NEWS_SEEN, True)
        self._news_timer.deleteLater()
        self._news_timer = None

    def unload(self):
        if self._news_timer:
            self._news_timer.stop()
            self._news_timer = None
        if self.controller:
            if self.dock.edge is not None:
                self.dock.edge.detach()
            self.controller.close()
            self.controller = None
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.action:
            self.iface.removePluginMenu(self.menu, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None
