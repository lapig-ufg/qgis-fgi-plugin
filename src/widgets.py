import unicodedata
from html import escape

from qgis.PyQt import sip
from qgis.PyQt.QtCore import (
    QDate,
    QEvent,
    QPoint,
    QRegularExpression,
    QSize,
    Qt,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QColor, QPainter, QPalette, QRegularExpressionValidator
from qgis.PyQt.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOption,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .grid import PAINT_TOOLS
from .i18n import tr, ui_locale
from .metadata import plugin_icon
from .panel import (
    AutoSwitch,
    CheckField,
    ClassDelegate,
    DateField,
    DecimalField,
    ElidedLabel,
    IntegerField,
    SearchField,
    SourceBox,
    field_style,
    icon,
    panel_style,
    soft_shadow,
)


def apply_theme(widget, theme="system", panel=False):
    widget.setLocale(ui_locale())
    widget.setProperty("fgiTheme", theme)
    palette = QApplication.palette()
    dark = theme == "dark" or (theme == "system" and palette.window().color().lightness() < 128)
    if dark:
        top, bottom, base, surface, border = "#1c2730", "#131d25", "#1d2a34", "#24333f", "#435969"
        text, hover, accent, contrast, error = "#f2f6fb", "#314958", "#a5c7e3", "#0e1a24", "#ffa499"
    else:
        top, bottom, base, surface, border = "#f5f7fb", "#e9edf4", "#ffffff", "#f0f3f8", "#bccbd9"
        text, hover, accent, contrast, error = "#192735", "#dce7f2", "#405d75", "#ffffff", "#a02d20"
    widget.setProperty("fgiDark", dark)
    role = QPalette.ColorRole
    for group, color in (
        (role.Window, top),
        (role.WindowText, text),
        (role.Base, base),
        (role.AlternateBase, surface),
        (role.Text, text),
        (role.Button, surface),
        (role.ButtonText, text),
        (role.Highlight, accent),
        (role.HighlightedText, contrast),
        (role.PlaceholderText, "#91a7b8" if dark else "#637787"),
    ):
        palette.setColor(group, QColor(color))
    widget.setPalette(palette)
    widget.setObjectName("fgiSurface")
    font_size = QApplication.font().pointSize()
    compact = f"QWidget {{ font-size: {round(font_size * 0.88)}pt; }}" if font_size > 10 else ""
    if panel:
        widget.setStyleSheet(compact + panel_style(dark))
        return dark
    widget.setStyleSheet(f"""
        {compact}
        {field_style(dark)}
        QWidget#fgiSurface {{
            background: qlineargradient(x1:0, y1:0, x2:0.25, y2:1, stop:0 {top}, stop:1 {bottom});
        }}
        QLabel, QCheckBox, QPushButton, QMenu, QAbstractItemView, QLineEdit, QComboBox,
        QAbstractSpinBox, QHeaderView::section, QTabBar::tab {{ color: {text}; }}
        QLabel#fgiHeading {{ font-size: 13pt; font-weight: bold; }}
        QLabel#fgiExportSummary {{ background: {base}; padding: 9px 10px; border-radius: 5px; }}
        QLabel#fgiError {{ color: {error}; }}
        QLineEdit, QComboBox, QAbstractSpinBox, QTreeWidget, QTableWidget, QPushButton, QMenu {{
            border-radius: 5px; background-color: {base};
        }}
        QMenu {{ padding: 5px; }}
        QTableWidget QComboBox {{ background: transparent; }}
        QTableWidget::item {{ padding: 0 4px; }}
        QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus,
        QPushButton:focus, QTreeWidget:focus, QCheckBox:focus {{
            background-color: {hover};
        }}
        QPushButton, QHeaderView::section, QTabBar::tab {{
            background-color: {surface}; padding: 5px 7px; border: none;
        }}
        QPushButton {{ min-height: 20px; }}
        QHeaderView::section {{ padding: 8px 6px; }}
        QTabBar::tab:selected, QPushButton:hover, QMenu::item:selected, QTreeWidget::item:hover {{
            background: {hover};
        }}
        QPushButton#fgiPrimary, QPushButton:pressed, QTreeWidget::item:selected {{
            background-color: {accent}; color: {contrast};
        }}
        QPushButton#fgiPrimary {{ padding: 5px 11px; font-weight: bold; }}
        QPushButton#fgiPrimary:hover, QPushButton#fgiPrimary:focus {{
            background-color: {"#bfdced" if dark else "#314e65"};
        }}
        QPushButton:disabled, QComboBox:disabled, QAbstractSpinBox:disabled, QLineEdit:disabled {{
            color: {"#8397a6" if dark else "#708191"}; background: {surface};
        }}
        QTabWidget::pane, QTabBar, QHeaderView, QTableCornerButton::section {{ border: none; background: transparent; }}
        QTabBar::tab {{ padding: 7px 10px; border-radius: 4px; margin-right: 3px; }}
        QTabBar::tab:selected {{ background: {base}; font-weight: bold; }}
        QTabBar#fgiDelivery::tab:selected {{ background: {hover}; color: {accent}; }}
        QTableWidget {{ alternate-background-color: {surface}; outline: none; }}
        QComboBox QAbstractItemView {{ border: none; outline: none; background: {base}; color: {text}; }}
        QTreeWidget::item {{ padding: 5px 1px; }}
        QProgressBar {{ background: {border}; border: none; border-radius: 3px; }}
        QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
    """)


def _fold(value):
    return "".join(
        c for c in unicodedata.normalize("NFD", value.casefold()) if not unicodedata.combining(c)
    )


def _row(layout, *items):
    row = QHBoxLayout()
    row.setSpacing(5)
    for item in items:
        if item is None:
            row.addStretch()
        else:
            row.addWidget(item)
    layout.addLayout(row)


def _label(text="", heading=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if heading:
        label.setObjectName("fgiHeading")
    return label


class _DockEdge(QWidget):
    def __init__(self, dock):
        window = dock.parentWidget()
        super().__init__(window)
        self.dock = dock
        self.center = window.centralWidget()
        # O separador pertence ao QMainWindow e deve continuar recebendo o arraste.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self.lower()
        dock.destroyed.connect(self.detach)
        dock.dockLocationChanged.connect(self.sync)
        dock.visibilityChanged.connect(self.sync)
        dock.topLevelChanged.connect(self.sync)
        dock.installEventFilter(self)
        self.center.installEventFilter(self)

    def detach(self):
        if self.dock is None:
            return
        dock, self.dock = self.dock, None
        if not sip.isdeleted(self.center):
            self.center.removeEventFilter(self)
        if not sip.isdeleted(dock):
            dock.removeEventFilter(self)
            dock.edge = None
        self.hide()
        self.deleteLater()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.DeferredDelete:
            self.detach()
        elif event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.StyleChange):
            self.sync()
        return False

    def sync(self):
        dock = self.dock
        if dock is None:
            return
        window = self.parentWidget()
        if sip.isdeleted(dock) or window is None or sip.isdeleted(window) or sip.isdeleted(self.center):
            self.detach()
            return
        center = self.center
        area = window.dockWidgetArea(dock)
        right = area == Qt.DockWidgetArea.RightDockWidgetArea
        left = area == Qt.DockWidgetArea.LeftDockWidgetArea
        active = False
        if dock.isVisible() and not dock.isFloating() and (right or left):
            x = center.geometry().right() + 1 if right else dock.geometry().right() + 1
            width = (dock.x() if right else center.x()) - x
            extent = window.style().pixelMetric(
                QStyle.PixelMetric.PM_DockWidgetSeparatorExtent, None, window
            )
            active = 0 < width <= extent
            if active:
                self.setGeometry(x, dock.y(), width, dock.height())
        self.setVisible(active)
        dock._set_insets(area if active else None)

    def paintEvent(self, event):
        if self.dock is None or sip.isdeleted(self.dock):
            return
        painter = QPainter(self)
        for part in (self.dock.surface, self.dock.bar, self.dock.footer):
            if not part.isVisible():
                continue
            option = QStyleOption()
            option.initFrom(part)
            option.rect.moveTop(part.mapTo(self.dock, QPoint()).y())
            if self.x() > self.dock.x():
                option.rect.moveRight(self.rect().right())
            part.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, part)


class InspectionDock(QDockWidget):
    _gutter = 8
    action = pyqtSignal(str, object)

    def __init__(self, parent):
        super().__init__("FGI", parent)
        self.setObjectName("FGIInspectionDock")
        self.setMinimumWidth(320)
        self.config = {}
        self._current = None
        self._loaded = None
        self._comparing = False
        self._searching = False
        self._busy = False
        self._paused = False
        self._entries = {}
        self._icons = {}
        self.surface = QWidget()
        self.surface.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setWidget(self.surface)
        layout = QVBoxLayout(self.surface)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._header(layout)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.inspection = QWidget()
        self.scroll.setWidget(self.inspection)
        body = QVBoxLayout(self.inspection)
        body.setSpacing(6)
        self._navigation(body)
        self._imagery(body)
        self._paint_tools(body)
        self._geometry(body)
        self._classification(body)
        layout.addWidget(self.scroll, 1)
        self._footer(layout)
        self._set_insets()
        self.edge = None
        if isinstance(parent, QMainWindow) and parent.centralWidget() is not None:
            self.edge = _DockEdge(self)
        self.configure({}, {})

    def _set_insets(self, area=None):
        left = 0 if area == Qt.DockWidgetArea.RightDockWidgetArea else self._gutter
        right = 0 if area == Qt.DockWidgetArea.LeftDockWidgetArea else self._gutter
        self.bar.layout().setContentsMargins(left, 4, min(4, right), 4)
        self.inspection.layout().setContentsMargins(left, 8, right, 8)
        self.footer.layout().setContentsMargins(left, 7, right, 7)

    def _button(self, text, action=None, tip="", symbol=None, style=""):
        button = QPushButton(text)
        button.setObjectName(style)
        button.setAccessibleName(tip or text)
        if tip:
            button.setToolTip(tip)
        if symbol:
            self._icons[button] = symbol
            button.setIconSize(QSize(16, 16))
        if not text:
            button.setFixedWidth(30)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if action:
            button.clicked.connect(lambda: self.action.emit(action, None))
        return button

    def _menu_item(self, menu, action, label, symbol):
        item = menu.addAction(label)
        item.triggered.connect(lambda checked: self.action.emit(action, None))
        self._icons[item] = symbol
        return item

    def _header(self, layout):
        self.bar = QWidget()
        self.bar.setObjectName("fgiTitleBar")
        self.bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setTitleBarWidget(self.bar)
        header = QHBoxLayout(self.bar)
        header.setSpacing(3)
        logo = _label()
        logo.setPixmap(plugin_icon().pixmap(22, 22))
        header.addWidget(logo)
        brand = _label("FGI")
        brand.setObjectName("fgiBrand")
        header.addWidget(brand)
        header.addSpacing(8)
        self.campaign_name = ElidedLabel()
        self.campaign_name.setObjectName("fgiMuted")
        header.addWidget(self.campaign_name, 1)
        self.campaigns = self._button(tr("Campanha"), symbol="chevron-down")
        self.campaigns.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        header.addWidget(self.campaigns)
        menu = QMenu(self.bar)
        self.campaigns.setMenu(menu)
        self.preferences = self._menu_item(
            menu, "preferences", tr("Preferências do intérprete…"), "settings-2"
        )
        self.review_action = self._menu_item(menu, "review", tr("Revisar campanha…"), "list-checks")
        self.export = self._menu_item(menu, "export", tr("Exportar resultados…"), "download")
        menu.addSeparator()
        self._menu_item(menu, "create", tr("Nova campanha…"), "plus")
        self._menu_item(menu, "open", tr("Abrir campanha…"), "folder-open")
        self.recent = menu.addMenu(tr("Campanhas recentes"))
        self._icons[self.recent] = "history"
        self.recent.setEnabled(False)
        self._menu_item(menu, "legacy", tr("Importar amostras do GeoPackage…"), "layers")
        menu.addSeparator()
        self._menu_item(menu, "import", tr("Importar configuração…"), "file-up")
        self.export_config = self._menu_item(
            menu, "export_config", tr("Exportar configuração…"), "file-down"
        )
        menu.addSeparator()
        self._menu_item(menu, "about", tr("Sobre o FGI"), "info")
        self.float_button = self._button("", tip=tr("Desacoplar painel"), symbol="panels-top-left")
        self.float_button.clicked.connect(lambda: self.setFloating(not self.isFloating()))
        self.topLevelChanged.connect(self._floating)
        header.addWidget(self.float_button)
        close = self._button("", tip=tr("Fechar painel"), symbol="x")
        close.clicked.connect(self.close)
        header.addWidget(close)
        self.welcome = QWidget()
        start = QVBoxLayout(self.welcome)
        start.setContentsMargins(16, 20, 16, 16)
        start.setSpacing(8)
        start.addWidget(_label(tr("Campanhas de inspeção"), True))
        for text, name, symbol in (
            (tr("Nova campanha"), "create", "plus"),
            (tr("Abrir campanha"), "open", "folder-open"),
            (tr("Importar configuração"), "import", "file-up"),
            (tr("Importar amostras do GeoPackage"), "legacy", "layers"),
        ):
            button = self._button(
                text, name, symbol=symbol, style="fgiPrimary" if name == "create" else ""
            )
            button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            start.addWidget(button)
        self.recent_button = QPushButton(tr("Campanhas recentes"))
        self._icons[self.recent_button] = "history"
        self.recent_button.setMenu(self.recent)
        self.recent_button.hide()
        start.addWidget(self.recent_button)
        start.addStretch()
        layout.addWidget(self.welcome, 1)
        self.busy = _label(tr("Processamento em andamento…"))
        self.busy.setMargin(6)
        self.busy.hide()
        layout.addWidget(self.busy)

    def _floating(self, floating):
        label = tr("Acoplar painel") if floating else tr("Desacoplar painel")
        self.float_button.setToolTip(label)
        self.float_button.setAccessibleName(label)

    def set_recent(self, paths):
        self.recent.clear()
        for path in paths:
            action = self.recent.addAction(icon("files", self._ink), str(path).replace("&", "&&"))
            action.triggered.connect(lambda checked, value=path: self.action.emit("recent", str(value)))
        self.recent.setEnabled(bool(paths))
        self.recent_button.setVisible(bool(paths))

    def _section(self, trigger):
        section = QWidget()
        section.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        section.setObjectName("fgiSection")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 3, 0, 4)
        layout.setSpacing(5)
        section.hide()
        trigger.setCheckable(True)
        trigger.toggled.connect(section.setVisible)
        return section, layout

    def _navigation(self, body):
        self.title = ElidedLabel()
        self.title.setObjectName("fgiTitle")
        self.block = self._button(tr("Bloco"), tip=tr("Buscar bloco por FID (Ctrl+F)"), symbol="search")
        self.progress_text = _label()
        self.progress_text.setObjectName("fgiCount")
        row = QHBoxLayout()
        row.addWidget(self.title, 1)
        row.addWidget(self.block)
        row.addSpacing(8)
        row.addWidget(self.progress_text)
        body.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(tr("Classificações nas fontes obrigatórias"))
        self.progress.setToolTip(self.progress.accessibleName())
        body.addWidget(self.progress)
        self.finder, fields = self._section(self.block)
        self.fid = QLineEdit()
        self.fid.setPlaceholderText(tr("FID do bloco"))
        self.fid.setAccessibleName(self.block.toolTip())
        self.fid.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,19}"), self.fid))
        self.fid.installEventFilter(self)
        self.block.toggled.connect(self._focus_fid)
        self.prev_block = self._button("", "previous_block", tr("Bloco anterior (↑)"), "arrow-up")
        self.next_block = self._button("", "next_block", tr("Próximo bloco (↓)"), "arrow-down")
        self.go = self._button(
            "", tip=tr("Localizar bloco"), symbol="corner-down-left", style="fgiSecondary"
        )
        self.go.clicked.connect(self._find)
        _row(fields, self.fid, self.go, self.prev_block, self.next_block)
        body.addWidget(self.finder)
        self.restore = self._button(
            tr("Voltar à inspeção"),
            "return",
            tr("Voltar à posição anterior à busca (Esc)"),
            "corner-up-left",
        )
        body.addWidget(self.restore)
        body.addSpacing(1)

    def _focus_fid(self, opened):
        if opened:
            self.fid.setFocus()
            self.fid.selectAll()
        else:
            self.surface.setFocus()

    def _imagery(self, body):
        self.source = SourceBox()
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.source.setAccessibleName(tr("Fonte de imagem"))
        self.source.activated.connect(
            lambda index: self.action.emit("source", self.source.itemData(index))
        )
        self.comparison_toggle = self._button(
            tr("Comparar"),
            tip=tr("Opções de comparação (Espaço)"),
            symbol="columns-2",
            style="fgiSecondary",
        )
        _row(body, self.source, self.comparison_toggle)
        self.comparison, fields = self._section(self.comparison_toggle)
        self.reference = SourceBox()
        self.reference.setAccessibleName(tr("Fonte de comparação"))
        self.reference.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.reference.setMinimumWidth(70)
        self.reference.setToolTip(tr("Imagem de referência para comparação"))
        fields.addWidget(self.reference)
        self.compare = self._button(tr("Pressione"), symbol="scan-eye")
        self.compare.pressed.connect(lambda: self._compare(True))
        self.compare.released.connect(lambda: self._compare(False))
        self.ab = self._button(
            tr("Lado a lado"), "side_by_side", tr("Comparar as duas fontes lado a lado"), "columns-2"
        )
        _row(fields, self.compare, None, self.ab)
        self.reference.currentTextChanged.connect(self._comparison_tip)
        body.addWidget(self.comparison)
        self.details_toggle = self._button(
            tr("Detalhes"), tip=tr("Data da imagem, comentário e revisão"), symbol="notebook-pen"
        )
        self.summary = ElidedLabel()
        self.summary.setObjectName("fgiMuted")
        self.zoom = self._button("", "zoom", tr("Centralizar na amostra"), "locate-fixed")
        self.map_button = self._button(tr("Mapa"), symbol="chevron-down")
        self.map_button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        menu = QMenu(self.surface)
        self.map_button.setMenu(menu)
        self.pick = self._menu_item(menu, "pick", tr("Selecionar amostra no mapa"), "mouse-pointer-click")
        self.earth = self._menu_item(menu, "earth", tr("Abrir no Google Earth (G)"), "earth")
        self.copy = self._menu_item(menu, "copy", tr("Copiar coordenadas"), "copy")
        menu.addSeparator()
        self.skip = self._menu_item(menu, "skip", tr("Pular bloco atual"), "skip-forward")
        row = QHBoxLayout()
        row.addWidget(self.details_toggle)
        row.addWidget(self.summary, 1)
        row.addWidget(self.zoom)
        row.addWidget(self.map_button)
        body.addLayout(row)
        self.details, fields = self._section(self.details_toggle)
        self.date = DateField()
        self.date.setMaximumDate(QDate.currentDate())
        self.date.setAccessibleName(tr("Data de captura"))
        self.date.setToolTip(self.date.accessibleName())
        self.unknown = CheckField(tr("Sem data"))
        self.unknown.toggled.connect(self._unknown_date)
        self.lookup = self._button(
            "",
            "date_lookup",
            tr("Consultar a data de captura da imagem"),
            "calendar-search",
            "fgiSecondary",
        )
        _row(fields, self.date, self.unknown, self.lookup)
        self.comment = QLineEdit()
        self.comment.installEventFilter(self)
        self.comment.setPlaceholderText(tr("Comentário"))
        self.comment.setAccessibleName(self.comment.placeholderText())
        self.same_image = CheckField(tr("Mesma imagem"))
        self.review = CheckField(tr("Revisar"))
        fields.addWidget(self.comment)
        _row(fields, self.same_image, None, self.review)
        self.review.toggled.connect(self._summary)
        self.comment.textChanged.connect(self._summary)
        self.date.dateChanged.connect(self._summary)
        self.same_image.toggled.connect(self._summary)
        body.addWidget(self.details)

    def _summary(self):
        values = []
        if self.review.isChecked():
            values.append(tr("Revisar"))
        if not self.unknown.isChecked():
            values.append(self.date.text())
        if self.comment.text().strip():
            values.append(tr("Comentário"))
        if self.same_image.isChecked():
            values.append(tr("Mesma imagem"))
        self.summary.setText(" · ".join(values))
        self.summary.setToolTip(self.summary.text())

    def _comparison_tip(self, name):
        label = tr("Manter pressionado para comparar com {name} (Espaço)", name=name)
        self.compare.setToolTip(label)
        self.compare.setAccessibleName(label)

    def _paint_tools(self, body):
        self.paint_tools = QWidget()
        layout = QVBoxLayout(self.paint_tools)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(3)
        self.tool_choice = SourceBox()
        self.tool_choice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.tool_choice.setAccessibleName(tr("Seleção de células"))
        self._paint_options = {
            "stroke": (
                tr("Traço livre"),
                "pencil-line",
                tr("Arraste para pintar. Ajuste o raio do pincel com [ e ]."),
            ),
            "freehand": (tr("Mão livre"), "lasso-select", tr("Contorne a área que deseja preencher.")),
            "rectangle": (tr("Retângulo"), "square-dashed", tr("Arraste de um canto ao outro da área.")),
            "radius": (tr("Raio"), "radius", tr("Arraste do centro até a borda do círculo.")),
        }
        for i, mode in enumerate(PAINT_TOOLS):
            label, _, tip = self._paint_options[mode]
            self.tool_choice.addItem(label, mode)
            self.tool_choice.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)
        self.tool_choice.currentIndexChanged.connect(self._tool_tip)
        self.tool_choice.activated.connect(
            lambda i: self.action.emit("paint_tool", self.tool_choice.itemData(i))
        )
        self.erase = self._button("", "erase", tr("Apagar classificação por seleção"), "eraser")
        self.erase.setCheckable(True)
        self.fill = self._button(
            tr("Tile inteiro"), "fill", tr("Aplicar a classe a todo o tile"), "grid-2x2"
        )
        self.fill.setEnabled(False)
        _row(layout, self.tool_choice, self.erase, self.fill)
        self.brush_controls = QWidget()
        brush = QHBoxLayout(self.brush_controls)
        brush.setContentsMargins(0, 1, 0, 1)
        brush.setSpacing(6)
        self.brush_icon = _label()
        brush.addWidget(self.brush_icon)
        label = _label(tr("Raio do pincel"))
        label.setObjectName("fgiMuted")
        brush.addWidget(label)
        self.brush_radius = DecimalField()
        self.brush_radius.setRange(0, 10000000)
        self.brush_radius.setSuffix(" m")
        self.brush_radius.setSpecialValueText("0 m")
        self.brush_radius.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.brush_radius.setAccessibleName(label.text())
        self.brush_radius.setToolTip(tr("Com 0 m, pinte só o traço. Use [ para reduzir e ] para ampliar."))
        self.brush_radius.setKeyboardTracking(False)
        self.brush_radius.valueChanged.connect(lambda value: self.action.emit("brush_radius", value))
        label.setBuddy(self.brush_radius)
        brush.addWidget(self.brush_radius, 1)
        layout.addWidget(self.brush_controls)
        self._tool_tip()
        self.paint_hint = ElidedLabel()
        self.paint_hint.setObjectName("fgiMuted")
        self.paint_hint.setMinimumHeight(self.fontMetrics().height() + 2)
        self.cell_count = _label()
        self.cell_count.setObjectName("fgiCount")
        info = QHBoxLayout()
        info.addWidget(self.paint_hint, 1)
        self.radius_label = _label()
        self.radius_label.hide()
        info.addWidget(self.radius_label, 1)
        info.addWidget(self.cell_count)
        layout.addLayout(info)
        body.addWidget(self.paint_tools)

    def _tool_tip(self):
        self.brush_controls.setVisible(self.tool_choice.currentData() == "stroke")
        tip = self.tool_choice.currentData(Qt.ItemDataRole.ToolTipRole)
        self.tool_choice.setToolTip(tip)
        self.tool_choice.setAccessibleDescription(tip)

    def show_brush_count(self, count):
        self.paint_hint.hide()
        self.radius_label.setText(tr("No traço · {count}", count=self.surface.locale().toString(count)))
        self.radius_label.show()

    def clear_brush_count(self):
        self.radius_label.hide()
        self.paint_hint.show()

    def show_radius(self, meters):
        self.paint_hint.setVisible(meters <= 0)
        self.radius_label.setVisible(meters > 0)
        if meters > 0:
            value = self.surface.locale().toString(meters, "f", 2)
            self.radius_label.setText(tr("Raio") + " " + value + " m")

    def paint_status(self, progress, code, armed, count=None):
        position, total, done, cells = progress
        self.title.setText(tr("Tile {n} de {total}", n=position, total=total))
        self.title.setToolTip(self.title.text())
        self.block.setText(
            self.block.fontMetrics().elidedText(
                "FID " + self._current["block"], Qt.TextElideMode.ElideRight, 90
            )
        )
        self.block.setToolTip("FID " + self._current["block"] + " · " + self.block.accessibleName())
        self.erase.setChecked(armed and code is None)
        self.fill.setEnabled(armed and code is not None)
        self.classes.setCurrentItem(self._entries.get(code))
        hint = tr("Escolha uma classe e arraste")
        if armed:
            name = self._entries[code].text(1) if code is not None else tr("Borracha")
            hint = tr("{name} · arraste no mapa", name=name)
            if count is not None:
                hint = (
                    tr("{name} · 1 célula", name=name)
                    if count == 1
                    else tr(
                        "{name} · {count} células", name=name, count=self.surface.locale().toString(count)
                    )
                )
        self.paint_hint.setText(hint)
        self.paint_hint.setToolTip(hint)
        self.cell_count.setText(
            f"{self.surface.locale().toString(done)} / {self.surface.locale().toString(cells)}"
        )
        self.cell_count.setToolTip(tr("Células classificadas no tile e na fonte atual"))

    def review_cell(self, record, metadata):
        self.restore_metadata(metadata)
        self.classes.setCurrentItem(self._entries.get(record["code"]))
        self.paint_hint.setText(tr("Célula") + " " + record["id"])
        self.paint_hint.setToolTip(self.paint_hint.text())
        self._loaded = None

    def _geometry(self, body):
        self.edit = self._button(tr("Editar área"), symbol="square-pen")
        body.addWidget(self.edit)
        self.tools, layout = self._section(self.edit)
        self.point = self._button(tr("Adicionar ponto no mapa"), "draw", symbol="map-pin-plus")
        body.addWidget(self.point)
        self.draw = self._button(tr("Desenhar"), "draw", symbol="pen-tool")
        self.split = self._button(tr("Dividir"), "split", symbol="scissors")
        self.merge = self._button(tr("Unir"), "merge", symbol="combine")
        self.reshape = self._button(
            tr("Vértices"), "reshape", tr("Mover um vértice da área ativa"), "vector-square"
        )
        for action in (self.draw, self.reshape, self.split, self.merge):
            action.setObjectName("fgiGeometry")
            action.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        _row(layout, self.draw, self.reshape)
        _row(layout, self.split, self.merge)
        self.segmentation = QWidget()
        segment = QVBoxLayout(self.segmentation)
        segment.setContentsMargins(0, 0, 0, 0)
        self.tolerance = IntegerField()
        self.tolerance.setRange(0, 255)
        self.tolerance.setValue(20)
        self.tolerance.setToolTip(tr("Tolerância da seleção assistida. Zero exige valores idênticos."))
        self.minimum = IntegerField()
        self.minimum.setRange(1, 1000000)
        self.minimum.setToolTip(tr("Tamanho mínimo em pixels"))
        limits = QHBoxLayout()
        for label, field in ((tr("Tolerância"), self.tolerance), (tr("Mín."), self.minimum)):
            group = QVBoxLayout()
            group.setSpacing(2)
            group.addWidget(_label(label))
            group.addWidget(field)
            field.setAccessibleName(field.toolTip())
            limits.addLayout(group)
        segment.addLayout(limits)
        select = self._button(tr("Seleção assistida"), symbol="scan-search")
        self.refine = self._button(
            tr("Recalcular"),
            symbol="refresh-cw",
            tip=tr("Reaplicar a tolerância e o tamanho mínimo no ponto selecionado"),
        )
        self.refine.setEnabled(False)
        for button, action in ((select, "segment"), (self.refine, "refine")):
            button.clicked.connect(
                lambda checked, name=action: self.action.emit(
                    name, {"tolerance": self.tolerance.value(), "min_size": self.minimum.value()}
                )
            )
        _row(segment, select, None, self.refine)
        layout.addWidget(self.segmentation)
        body.addWidget(self.tools)

    def _classification(self, body):
        self.search = SearchField()
        self.search.setAccessibleName(tr("Buscar classe por nome ou código (/)"))
        self.search.setToolTip(self.search.accessibleName())
        self.search.textChanged.connect(self._filter)
        self.search.installEventFilter(self)
        body.addWidget(self.search)
        self.classes = QTreeWidget()
        self.classes.setFrameShape(QFrame.Shape.NoFrame)
        self.classes.setAccessibleName(tr("Classes"))
        self.classes.setColumnCount(3)
        self.classes.setHeaderHidden(True)
        self.classes.setRootIsDecorated(False)
        self.classes.setItemsExpandable(False)
        self.classes.setIndentation(0)
        self.classes.setMinimumHeight(115)
        self.classes.setMouseTracking(True)
        self.classes.setUniformRowHeights(True)
        self.classes.setItemDelegate(ClassDelegate(self.classes))
        self.classes.setAllColumnsShowFocus(True)
        header = self.classes.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(25)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(0, 35)
        header.resizeSection(2, 33)
        header.moveSection(1, 0)
        self.classes.itemClicked.connect(self._activate)
        self.classes.installEventFilter(self)
        body.addWidget(self.classes, 1)
        self.empty = _label(tr("Nenhuma classe encontrada"))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        body.addWidget(self.empty, 1)

    def _footer(self, layout):
        self.footer = QWidget()
        self.footer.setObjectName("fgiFooter")
        self.footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(self.footer)
        row.setSpacing(4)
        self.advance = AutoSwitch()
        self.advance.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.advance.setToolTip(tr("Avançar automaticamente após classificar"))
        self.advance.setAccessibleName(self.advance.toolTip())
        self.advance.clicked.connect(lambda checked: self.action.emit("advance", checked))
        self.pause = self._button("", "pause", tr("Pausar avanço automático"), "pause")
        self.undo = self._button("", "undo", tr("Desfazer a última alteração (Ctrl+Z)"), "undo-2")
        self.previous = self._button("", "previous", tr("Amostra anterior (←)"), "chevron-left")
        self.next = self._button(
            tr("Próxima"), "next", tr("Próxima amostra (→ ou Enter)"), "arrow-right", "fgiPrimary"
        )
        self.next.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        row.addWidget(self.advance)
        row.addWidget(self.pause)
        row.addStretch()
        row.addWidget(self.undo)
        row.addWidget(self.previous)
        row.addWidget(self.next)
        layout.addWidget(self.footer)

    def _advance_label(self):
        automatic = tr("Automático") if self.width() >= 375 else tr("Auto")
        self.advance.setText(tr("Pausado") if self._paused and self.advance.isChecked() else automatic)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "advance"):
            self._advance_label()

    def _theme(self, theme):
        self.setProperty("fgiTheme", theme)
        dark = apply_theme(self.surface, theme, panel=True)
        palette = self.surface.palette()
        sheet = self.surface.styleSheet()
        self.bar.setPalette(palette)
        self.bar.setStyleSheet(sheet)
        for control in (
            self.classes,
            self.source,
            self.reference,
            self.tool_choice,
            self.brush_radius,
            self.search,
            self.fid,
            self.date,
            self.comment,
            self.tolerance,
            self.minimum,
        ):
            soft_shadow(control, dark)
        for button in self.surface.findChildren(QPushButton):
            if button.objectName() in ("fgiSecondary", "fgiPrimary"):
                soft_shadow(button, dark)
        self.classes.itemDelegate().dark = dark
        self.advance.dark = dark
        self.date.apply_theme(dark)
        self._ink = "#aec1cf" if dark else "#506879"
        self.brush_icon.setPixmap(icon("brush", self._ink).pixmap(16, 16))
        for i, mode in enumerate(PAINT_TOOLS):
            self.tool_choice.setItemIcon(i, icon(self._paint_options[mode][1], self._ink))
        for target, name in self._icons.items():
            primary = target.objectName() == "fgiPrimary"
            target.setIcon(icon(name, ("#193040" if dark else "#ffffff") if primary else self._ink))
        for action in self.recent.actions():
            action.setIcon(icon("files", self._ink))
        self.search.set_ink(self._ink)
        for field in (self.search, self.comment, self.fid):
            field_palette = field.palette()
            field_palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(self._ink))
            field.setPalette(field_palette)

    def configure(self, config, preferences, *, can_export_config=True):
        if self.config != config:
            self._loaded = None
            self._current = None
            self.search.clear()
            self.fid.clear()
            for button in (self.details_toggle, self.comparison_toggle, self.edit, self.block):
                button.setChecked(False)
        self.config = config or {}
        theme = preferences.get("theme", "system")
        if self.surface.property("fgiTheme") != theme:
            self._theme(theme)
        active = bool(self.config)
        self.welcome.setVisible(not active)
        self.scroll.setVisible(active)
        self.footer.setVisible(active)
        if self.edge is not None:
            self.edge.update()
        self._can_export_config = active and can_export_config
        self._sync_config_export()
        for item in (self.preferences, self.export, self.review_action):
            item.setEnabled(active)
        name = self.config.get("name", tr("Inspeção"))
        self.setWindowTitle(f"FGI | {name}")
        self.campaign_name.setText(name)
        self.campaign_name.setToolTip(name)
        if not active:
            return
        self.advance.setChecked(preferences.get("advance", True))
        tiled = config.get("method") == "tiles" and config["mode"] == "grid"
        self.paint_tools.setVisible(tiled)
        if tiled:
            step = max(0.001, config.get("cell_size", 1) / 2)
            self.brush_radius.setDecimals(3 if step < 0.1 else 2)
            self.brush_radius.setSingleStep(step)
        self.next.setText(tr("Próximo") if tiled else tr("Próxima"))
        self.fid.setPlaceholderText(tr("FID do tile") if tiled else tr("FID do bloco"))
        self.skip.setText(tr("Pular tile") if tiled else tr("Pular bloco atual"))
        self.pick.setText(tr("Selecionar tile no mapa") if tiled else tr("Selecionar amostra no mapa"))
        for widget, tip in (
            (self.go, tr("Ir para o tile (Enter)") if tiled else tr("Ir para o bloco (Enter)")),
            (
                self.block,
                tr("Buscar tile por FID (Ctrl+F)") if tiled else tr("Buscar bloco por FID (Ctrl+F)"),
            ),
            (self.prev_block, tr("Tile anterior (↑)") if tiled else tr("Bloco anterior (↑)")),
            (self.next_block, tr("Próximo tile (↓)") if tiled else tr("Próximo bloco (↓)")),
            (self.previous, tr("Tile anterior (←)") if tiled else tr("Amostra anterior (←)")),
            (self.next, tr("Próximo tile (→ ou Enter)") if tiled else tr("Próxima amostra (→ ou Enter)")),
            (self.zoom, tr("Enquadrar tile") if tiled else tr("Centralizar na amostra")),
            (
                self.advance,
                tr("Avançar ao concluir o tile")
                if tiled
                else tr("Avançar automaticamente após classificar"),
            ),
        ):
            widget.setAccessibleName(tip)
            widget.setToolTip(tip)
        self.fid.setAccessibleName(self.block.accessibleName())
        areas = config["mode"] == "areas"
        self.edit.setVisible(areas)
        self.point.setVisible(config["mode"] == "points")
        self.segmentation.setVisible(areas and config.get("method") in ("segment", "manual"))
        self.source.clear()
        for source in config["sources"]:
            symbol = {"raster": "image", "wayback": "history", "project": "layers"}.get(
                source.get("kind"), "cloud"
            )
            self.source.addItem(icon(symbol, self._ink), source["name"], source["id"])
        if self._current:
            self.source.setCurrentIndex(self.source.findData(self._current["source"]))
        self.comparison_toggle.setVisible(self.source.count() > 1)
        self._references()
        self._populate(preferences)
        if not self._current:
            self.refresh(None, None, (0, 0), False, False, initializing=True)

    def _references(self):
        selected = self.reference.currentData()
        self.reference.clear()
        for i in range(self.source.count()):
            if i != self.source.currentIndex():
                self.reference.addItem(
                    self.source.itemIcon(i), "B · " + self.source.itemText(i), self.source.itemData(i)
                )
        self.reference.setCurrentIndex(max(0, self.reference.findData(selected)))

    def _populate(self, preferences):
        self.classes.clear()
        self._entries = {}
        self._saved_item = None
        self._keys = {}
        overrides = preferences.get("shortcuts", {})
        by_code = {entry["code"]: entry for entry in self.config["classes"]}
        favorites = [code for code in dict.fromkeys(preferences.get("favorites", [])) if code in by_code]
        others = [code for code in by_code if code not in favorites]
        for codes, favorite in ((favorites, True), (others, False)):
            if not codes:
                continue
            group = self.classes
            if favorites:
                group = QTreeWidgetItem(self.classes)
                group.setFirstColumnSpanned(True)
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                group.setExpanded(True)
            for code in codes:
                entry = by_code[code]
                key = str(overrides.get(code, entry.get("shortcut", ""))).upper()
                if key:
                    self._keys[key] = code
                item = QTreeWidgetItem(group, [key, entry["name"], ""])
                item.setData(2, Qt.ItemDataRole.UserRole, favorite)
                item.setData(0, Qt.ItemDataRole.UserRole, code)
                item.setData(1, Qt.ItemDataRole.DecorationRole, QColor(entry["color"]))
                item.setToolTip(1, escape(f"{code} · {entry['name']}"))
                label = tr("Remover das favoritas") if favorite else tr("Marcar como favorita")
                item.setToolTip(2, label)
                item.setData(2, Qt.ItemDataRole.AccessibleTextRole, label)
                self._entries[code] = item
        self._filter(self.search.text())

    def _filter(self, text):
        needle = _fold(text.strip())
        visible = 0
        for code, item in self._entries.items():
            matches = needle in _fold(f"{code} {item.text(1)}")
            item.setHidden(not matches)
            visible += matches
        for row in range(self.classes.topLevelItemCount()):
            group = self.classes.topLevelItem(row)
            if group.childCount():
                count = sum(not group.child(i).isHidden() for i in range(group.childCount()))
                title = tr("Favoritas") if row == 0 else tr("Outras classes")
                group.setText(0, f"{title}  {count}")
                group.setHidden(not count)
        self.classes.setVisible(bool(visible))
        self.empty.setVisible(not visible)
        self.search.setPlaceholderText(tr("Buscar classe ({count})", count=len(self._entries)))

    def _activate(self, item, column):
        code = item.data(0, Qt.ItemDataRole.UserRole)
        if code is None:
            return
        if column == 2:
            self.action.emit("favorite", code)
        elif self._current:
            self.search.clear()
            self.surface.setFocus()
            self.action.emit("classify", code)

    def _find(self):
        if self.fid.hasAcceptableInput():
            fid = int(self.fid.text())
            self.surface.setFocus()
            self.block.setChecked(False)
            self.action.emit("search", fid)

    def _compare(self, enabled):
        if enabled != self._comparing:
            self._comparing = enabled
            self._sync_config_export()
            self.action.emit("compare", enabled)

    def end_comparison(self):
        self._compare(False)

    def _sync_config_export(self):
        self.export_config.setVisible(self._can_export_config and not self._busy and not self._comparing)

    def set_busy(self, busy):
        self._busy = busy
        if busy:
            self.end_comparison()
        self.surface.setDisabled(busy)
        self.busy.setVisible(busy)
        self.campaigns.setDisabled(busy)
        self._sync_config_export()

    def _unknown_date(self, unknown):
        self.date.setDisabled(unknown)
        if unknown:
            self.date.setDate(self.date.minimumDate())
        elif self.date.date() == self.date.minimumDate():
            self.date.setDate(QDate.currentDate())

    def set_date(self, value):
        date = QDate.fromString(value or "", Qt.DateFormat.ISODate)
        valid = date.isValid() and self.date.minimumDate() <= date <= self.date.maximumDate()
        self.unknown.setChecked(not valid)
        self.date.setDate(date if valid else self.date.minimumDate())

    def metadata(self):
        unknown = self.unknown.isChecked()
        return {
            "date": "" if unknown else self.date.date().toString(Qt.DateFormat.ISODate),
            **({"review": True} if self.review.isChecked() else {}),
            "unknown_date": unknown,
            "comment": self.comment.text().strip(),
            "same_image": self.same_image.isChecked(),
        }

    def refresh(self, current, observation, progress, paused, searching, initializing=False):
        self._current = current
        self.reshape.setEnabled(bool(current))
        self._searching = searching
        self.pause.setVisible(self.advance.isChecked())
        self.pause.setIcon(icon("play" if paused else "pause", self._ink))
        tip = tr("Retomar avanço automático") if paused else tr("Pausar avanço automático")
        self.pause.setToolTip(tip)
        self.pause.setAccessibleName(tip)
        self._paused = paused
        self._advance_label()
        multiple = bool(current and self.source.count() > 1)
        self.comparison_toggle.setEnabled(multiple)
        self.compare.setEnabled(multiple)
        self.ab.setEnabled(multiple)
        if not multiple:
            self.comparison_toggle.setChecked(False)
        if not initializing and not current and self.config["mode"] == "areas":
            self.edit.setChecked(True)
        self.restore.setVisible(searching)
        done, total = progress
        maximum = min(max(1, total), 2147483647)
        self.progress.setRange(0, maximum)
        self.progress.setValue(done * maximum // max(1, total))
        locale = self.surface.locale()
        summary = tr("{done} de {total}", done=locale.toString(done), total=locale.toString(total))
        text = summary
        if self.config.get("method") == "tiles":
            text = locale.toString(done * 100 // max(1, total)) + "%"
        self.progress_text.setText(text)
        tip = self.progress.accessibleName() + " · " + summary
        self.progress_text.setToolTip(tip)
        self.progress.setToolTip(tip)
        for control in (
            self.classes,
            self.previous,
            self.next,
            self.prev_block,
            self.next_block,
            self.skip,
            self.zoom,
            self.earth,
            self.copy,
            self.lookup,
            self.split,
            self.merge,
        ):
            control.setEnabled(bool(current))
        if current:
            prefix = {"grid": tr("Célula"), "points": tr("Ponto"), "areas": tr("Área")}[
                self.config["mode"]
            ]
            self.title.setText(f"{prefix} {current['id']}")
            self.title.setToolTip(self.title.text())
            block = tr("Bloco {id}", id=current["block"])
            self.block.setText(
                self.block.fontMetrics().elidedText(block, Qt.TextElideMode.ElideRight, 94)
            )
            self.block.setToolTip(block + " · " + self.block.accessibleName())
            if self.source.currentData() != current["source"]:
                self.source.setCurrentIndex(self.source.findData(current["source"]))
            if self.reference.findData(current["source"]) >= 0:
                self._references()
        else:
            self.title.setText(tr("Sem amostras"))
            self.title.setToolTip("")
        self.block.setVisible(bool(current))
        observation = observation or {}
        code = observation.get("code")
        item = self._entries.get(code)
        if self._saved_item is not None:
            self._saved_item.setData(1, Qt.ItemDataRole.UserRole, False)
        self._saved_item = item
        if item:
            item.setData(1, Qt.ItemDataRole.UserRole, True)
        self.classes.setCurrentItem(item)
        if item:
            self.classes.scrollToItem(item)
        identity = (current and current["id"], current and current["source"], observation)
        if identity != self._loaded:
            self._loaded = identity
            metadata = observation.get("metadata") or {}
            self.restore_metadata(metadata)

    def restore_metadata(self, metadata):
        self.review.setChecked(bool(metadata.get("review")))
        self.comment.setText(metadata.get("comment", ""))
        self.same_image.setChecked(bool(metadata.get("same_image")))
        self.set_date("" if metadata.get("unknown_date") else metadata.get("date", ""))

    def handle_key(self, event):
        if self._busy or not self.config:
            return False
        key = event.key()
        pressed = event.type() == QEvent.Type.KeyPress
        if key == Qt.Key.Key_Space and self._comparing and not pressed:
            if not event.isAutoRepeat():
                self._compare(False)
            return True
        if not pressed:
            return False
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_F:
            self.block.setChecked(True)
            self._focus_fid(True)
            return True
        if modifiers == Qt.KeyboardModifier.NoModifier and self.brush_controls.isVisible():
            if key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight):
                self.brush_radius.stepBy(1 if key == Qt.Key.Key_BracketRight else -1)
                return True
        if event.isAutoRepeat():
            return False
        if modifiers == Qt.KeyboardModifier.ControlModifier and key == Qt.Key.Key_Z:
            self.action.emit("undo", None)
            return True
        if modifiers != Qt.KeyboardModifier.NoModifier:
            return False
        if key == Qt.Key.Key_Slash:
            self.search.setFocus()
            self.search.selectAll()
            return True
        if key == Qt.Key.Key_Escape and self._searching:
            self.action.emit("return", None)
            return True
        if not self._current:
            return False
        if key == Qt.Key.Key_Space and self.compare.isEnabled():
            self._compare(True)
            return True
        navigation = {
            Qt.Key.Key_Left: "previous",
            Qt.Key.Key_Right: "next",
            Qt.Key.Key_Return: "next",
            Qt.Key.Key_Enter: "next",
            Qt.Key.Key_Up: "previous_block",
            Qt.Key.Key_Down: "next_block",
            Qt.Key.Key_G: "earth",
        }
        if key in navigation:
            self.action.emit(navigation[key], None)
            return True
        code = self._keys.get(event.text().upper())
        if code is not None:
            self.action.emit("classify", code)
            return True
        return False

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if obj is self.comment and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return True
            if obj is self.fid and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._find()
                return True
            if obj in (self.search, self.fid):
                if key == Qt.Key.Key_Escape:
                    obj.clear()
                    if obj is self.fid:
                        self.block.setChecked(False)
                    self.surface.setFocus()
                    return True
                if obj is self.search and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Down):
                    match = next((item for item in self._entries.values() if not item.isHidden()), None)
                    if match and key == Qt.Key.Key_Down:
                        self.classes.setFocus()
                        self.classes.setCurrentItem(match)
                    elif match:
                        self._activate(match, 1)
                    return True
            elif obj is self.classes:
                if key == Qt.Key.Key_Asterisk and self.classes.currentItem():
                    self._activate(self.classes.currentItem(), 2)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.classes.currentItem():
                    self._activate(self.classes.currentItem(), 1)
                    return True
                if key not in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                    return self.handle_key(event)
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        editing = isinstance(QApplication.focusWidget(), (QLineEdit, QAbstractSpinBox, QComboBox))
        if editing or not self.handle_key(event):
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not self.handle_key(event):
            super().keyReleaseEvent(event)

    def hideEvent(self, event):
        self.end_comparison()
        super().hideEvent(event)
