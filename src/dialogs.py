import re
from html import escape
from pathlib import Path
from uuid import uuid4

from qgis.PyQt.QtCore import QSize, Qt, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QColor, QDesktopServices, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsColorizeEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .i18n import display_date, language_code, tr
from .jobs import storage_warning
from .metadata import DESCRIPTION_PT, INFO, ROOT, changelog, plugin_icon
from .output import staging_folder
from .panel import (
    CheckDelegate,
    CheckField,
    DecimalField,
    IntegerField,
    SourceBox,
    icon,
    soft_shadow,
)
from .providers import check_url, validate_sources
from .spatial import tile_layers
from .widgets import apply_theme


def _methods():
    return {
        "grid": [
            (tr("Grade por tile · seleção em lote"), "tiles"),
            (tr("Célula a célula"), "grid"),
            (tr("Importar células"), "import"),
        ],
        "points": [
            (tr("Aleatória"), "random"),
            (tr("Grade regular"), "grid"),
            (tr("Importar pontos"), "import"),
            (tr("Inserção manual"), "manual"),
        ],
        "areas": [
            (tr("Seleção assistida"), "segment"),
            (tr("Desenho manual"), "manual"),
            (tr("Importar polígonos"), "import"),
        ],
    }


def _source_types():
    return {
        "project": tr("Projeto QGIS"),
        "xyz": "XYZ",
        "raster": tr("Raster local"),
        "wayback": "Esri Wayback",
        "wms": "WMS / WMTS",
        "arcgismapserver": "ArcGIS REST",
    }


def _rasters():
    return tr("Rasters (*.tif *.tiff *.vrt *.img *.jp2);;Todos os arquivos (*)")


def _vectors():
    return tr("Vetores (*.gpkg *.shp *.geojson *.json);;Todos os arquivos (*)")


def _choice(options, value=None):
    box = SourceBox()
    for label, data in options:
        box.addItem(label, data)
    box.setCurrentIndex(max(0, box.findData(value)))
    return box


class _ActionButton(QPushButton):
    def __init__(self, text, callback, symbol, primary=False):
        super().__init__(text)
        self.symbol = symbol
        self.setIconSize(QSize(16, 16))
        if primary:
            self.setObjectName("fgiPrimary")
        self.setAutoDefault(False)
        if callback is not None:
            self.clicked.connect(lambda: callback())
        self.sync_icon()

    def sync_icon(self):
        self.setIcon(icon(self.symbol, self.palette().buttonText().color().name()))


def _checked(value):
    item = QTableWidgetItem()
    item.setFlags(
        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
    )
    item.setCheckState(Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
    return item


def _key(table, row, assigned):
    key = table.value(row, table.columnCount() - 1).upper()
    if key:
        if not re.fullmatch("[A-Z0-9]", key):
            raise ValueError(tr("Use uma letra de A a Z ou um algarismo por classe."))
        if key == "G":
            raise ValueError(tr("A tecla G abre o Google Earth. Escolha outra tecla."))
        if key in assigned:
            raise ValueError(
                tr(
                    "A tecla {key} já está atribuída à classe {assigned_class}.",
                    key=key,
                    assigned_class=assigned[key],
                )
            )
        assigned[key] = table.value(row, 1)
    return key


class _Rows(QTableWidget):
    def __init__(self, titles, stretch):
        super().__init__(0, len(titles))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalHeaderLabels(titles)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
        self.verticalHeader().hide()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        header.setMaximumSectionSize(520)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)

    def append(self, *values):
        row = self.rowCount()
        self.insertRow(row)
        for col, value in enumerate(values):
            if isinstance(value, QComboBox):
                self.setCellWidget(row, col, value)
                value.activated.connect(
                    lambda _, box=value: self.setCurrentIndex(self.indexAt(box.pos()))
                )
            else:
                item = value if isinstance(value, QTableWidgetItem) else QTableWidgetItem(str(value))
                self.setItem(row, col, item)
        self.setCurrentCell(row, 0)

    def value(self, row, column):
        return self.item(row, column).text().strip()

    def checked(self, row, column):
        return self.item(row, column).checkState() == Qt.CheckState.Checked

    def controls(self, add=None, label=None):
        layout = QHBoxLayout()
        if add:
            layout.addWidget(_ActionButton(label or tr("Adicionar"), add, "plus"))
            layout.addWidget(
                _ActionButton(tr("Remover"), lambda: self.removeRow(self.currentRow()), "trash-2")
            )
        layout.addStretch()
        layout.addWidget(_ActionButton(tr("Subir"), lambda: self.move_row(-1), "arrow-up"))
        layout.addWidget(_ActionButton(tr("Descer"), lambda: self.move_row(1), "arrow-down"))
        return layout

    def move_row(self, delta):
        row = self.currentRow()
        other = row + delta
        if row < 0 or not 0 <= other < self.rowCount():
            return
        for col in range(self.columnCount()):
            box = self.cellWidget(row, col)
            if box:
                target = self.cellWidget(other, col)
                index = box.currentIndex()
                box.setCurrentIndex(target.currentIndex())
                target.setCurrentIndex(index)
            else:
                item = self.takeItem(row, col)
                self.setItem(row, col, self.takeItem(other, col))
                self.setItem(other, col, item)
        self.setCurrentCell(other, 0)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.AltModifier and event.key() in (
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            self.move_row(-1 if event.key() == Qt.Key.Key_Up else 1)
            return
        super().keyPressEvent(event)


class _FormDialog(QDialog):
    def __init__(self, parent, title, confirm, symbol, theme=None):
        super().__init__(parent)
        self.setWindowTitle(f"FGI | {title}")
        self.setWindowIcon(plugin_icon())
        apply_theme(self, theme or (parent.property("fgiTheme") if parent else None) or "system")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("fgiHeading")
        layout.addWidget(heading)
        self.body = QVBoxLayout()
        layout.addLayout(self.body, 1)
        self.error = QLabel()
        self.error.setObjectName("fgiError")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QDialogButtonBox()
        cancel = _ActionButton(tr("Cancelar"), None, "x")
        save = _ActionButton(confirm, None, symbol, primary=True)
        buttons.addButton(cancel, QDialogButtonBox.ButtonRole.RejectRole)
        buttons.addButton(save, QDialogButtonBox.ButtonRole.AcceptRole)
        save.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def showEvent(self, event):
        super().showEvent(event)
        self._style_controls()

    def _style_controls(self):
        dark = self.property("fgiDark")
        for kind in (QLineEdit, SourceBox, QSpinBox, QDoubleSpinBox, QTableWidget, _ActionButton):
            for control in self.findChildren(kind):
                if isinstance(control, _ActionButton):
                    control.sync_icon()
                if isinstance(control.parentWidget(), (QSpinBox, QDoubleSpinBox, QComboBox)):
                    continue
                if isinstance(control.parentWidget().parentWidget(), QTableWidget):
                    continue
                soft_shadow(control, dark)

    def report(self, message, field):
        self.error.setText(message)
        self.error.show()
        field.setFocus()


class ImportDialog(_FormDialog):
    def __init__(self, parent):
        super().__init__(parent, tr("Importar configuração"), tr("Importar"), "files")
        self.setMinimumWidth(440)
        self.origin = _choice([(tr("Arquivo JSON"), "file"), ("URL", "url")])
        self.origin.setAccessibleName(tr("Origem"))
        ink = self.palette().text().color().name()
        self.origin.setItemIcon(0, icon("files", ink))
        self.origin.setItemIcon(1, icon("cloud", ink))
        self.body.addWidget(QLabel(self.origin.accessibleName()))
        self.body.addWidget(self.origin)
        self.address = QLineEdit()
        self.address.setPlaceholderText(tr("Endereço do modelo JSON"))
        self.address.setAccessibleName(self.address.placeholderText())
        self.address.hide()
        self.body.addWidget(self.address)
        self.origin.currentIndexChanged.connect(self._source_changed)

    def _source_changed(self):
        self.error.hide()
        remote = self.origin.currentData() == "url"
        self.address.setVisible(remote)
        if remote:
            self.address.setFocus()
        self.adjustSize()

    def accept(self):
        if self.origin.currentData() == "url":
            try:
                check_url(self.address.text().strip())
            except ValueError as error:
                return self.report(str(error), self.address)
        super().accept()


class CreationDialog(_FormDialog):
    catalog_requested = pyqtSignal()

    def __init__(self, parent, defaults):
        super().__init__(parent, tr("Nova campanha"), tr("Criar campanha"), "plus")
        self.resize(735, 495)
        self.config = dict(defaults)
        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs)
        self._campaign_tab()
        self._sources_tab()
        self._classes_tab()
        for index, symbol in enumerate(("grid-2x2", "layers", "keyboard")):
            self.tabs.setTabIcon(index, icon(symbol, self.palette().text().color().name()))

    def _campaign_tab(self):
        page = QWidget()
        self.tabs.addTab(page, tr("Campanha e amostragem"))
        form = QFormLayout(page)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(10)
        self.name = QLineEdit(self.config.get("name", ""))
        self.interpreter = QLineEdit(self.config.get("interpreter", ""))
        self.mode = _choice(
            [(tr("Células"), "grid"), (tr("Pontos"), "points"), (tr("Áreas"), "areas")],
            self.config.get("mode"),
        )
        self.method = SourceBox()
        self.input = QLineEdit(self.config.get("input", ""))
        self.input_label = QLabel()
        self.input_layer = SourceBox()
        self.input.editingFinished.connect(self._layers)
        self.input.textChanged.connect(self.input_layer.clear)
        self.crs = QLineEdit(str(self.config.get("crs", "") or ""))
        self.crs.setPlaceholderText(tr("Usar o SRC da entrada ou informar um código EPSG"))
        self.reference_hint = QLabel(
            tr("O raster de referência será incluído entre as fontes de imagem.")
        )
        self.reference_hint.setWordWrap(True)
        fields = QHBoxLayout()
        fields.addWidget(self.input, 1)
        fields.addWidget(_ActionButton(tr("Procurar…"), self._choose_input, "folder-open"))
        self.cell_size = DecimalField()
        self.cell_size.setDecimals(3)
        self.cell_size.setRange(0.001, 1000000)
        self.cell_size.setValue(self.config.get("cell_size", 10))
        self.cell_size.setSuffix(" m")
        self.count = IntegerField()
        self.count.setRange(1, 1000000)
        self.count.setValue(self.config.get("count", 50))
        form.addRow(tr("Nome da campanha"), self.name)
        form.addRow(tr("Intérprete"), self.interpreter)
        form.addRow(tr("Unidade"), self.mode)
        form.addRow(tr("Método"), self.method)
        form.addRow(self.input_label, fields)
        form.addRow(tr("Camada de tiles"), self.input_layer)
        form.addRow(self.reference_hint)
        form.addRow(tr("SRC de destino"), self.crs)
        form.addRow(tr("Lado da célula"), self.cell_size)
        form.addRow(tr("Pontos por bloco"), self.count)
        self.mode.currentIndexChanged.connect(self._set_methods)
        self.method.currentIndexChanged.connect(self._set_fields)
        self._set_methods()
        self.method.setCurrentIndex(max(0, self.method.findData(self.config.get("method"))))

    def _layers(self):
        path = self.input.text().strip()
        selected = self.input_layer.currentText() or self.config.get("input_layer")
        self.input_layer.clear()
        if path.lower().endswith(".gpkg") and Path(path).is_file() and not self.raster:
            try:
                names = tile_layers(path)
            except (RuntimeError, ValueError):
                names = []
            self.input_layer.addItems(names)
            if selected in names:
                self.input_layer.setCurrentText(selected)
            elif "tiles" in names:
                self.input_layer.setCurrentText("tiles")
        self._set_fields()

    def _set_methods(self):
        self.method.clear()
        for label, key in _methods()[self.mode.currentData()]:
            self.method.addItem(label, key)
        self.method.setEnabled(self.method.count() > 1)
        self._layers()

    def _set_fields(self):
        mode = self.mode.currentData()
        importing = self.method.currentData() == "import"
        self.raster = mode == "areas" and not importing
        tiled = self.method.currentData() == "tiles"
        self.reference_hint.setText(
            tr(
                "Cada polígono representa um tile. Escolha a classe e arraste sobre a grade para classificar as "
                "células."
            )
            if tiled
            else tr("O raster de referência será incluído entre as fontes de imagem.")
        )
        self.reference_hint.setVisible(self.raster or tiled)
        if self.raster:
            self.input_label.setText(tr("Raster de referência"))
        elif tiled:
            self.input_label.setText(tr("Polígonos dos tiles"))
        elif mode == "points" and self.method.currentData() == "manual":
            self.input_label.setText(tr("Referência do SRC"))
        elif importing and mode == "points":
            self.input_label.setText(tr("Camada de pontos"))
        else:
            self.input_label.setText(tr("Camada de polígonos"))
        self.input.setPlaceholderText(tr("Arquivo raster") if self.raster else tr("Arquivo vetorial"))
        form = self.tabs.widget(0).layout()
        size_label = {
            "grid": tr("Lado da célula"),
            "points": tr("Espaçamento"),
            "areas": tr("Resolução do GeoTIFF"),
        }
        form.labelForField(self.cell_size).setText(size_label[mode])
        for field, enabled in (
            (self.input_layer, tiled and self.input_layer.count() > 1),
            (self.crs, not self.raster),
            (
                self.cell_size,
                self.method.currentData() in ("grid", "tiles") or (mode == "areas" and importing),
            ),
            (self.count, self.method.currentData() == "random"),
        ):
            field.setVisible(enabled)
            form.labelForField(field).setVisible(enabled)

    def _choose_input(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.input_label.text(), "", _rasters() if self.raster else _vectors()
        )
        if path:
            self.input.setText(path)
            self._layers()

    def _sources_tab(self):
        page = QWidget()
        self.tabs.addTab(page, tr("Fontes de imagem"))
        layout = QVBoxLayout(page)
        self.sources = _Rows(
            [tr("Nome"), tr("Tipo"), tr("Endereço ou ID"), tr("Obrigatória"), tr("Zoom máx.")], 2
        )
        self.sources.setItemDelegateForColumn(3, CheckDelegate(self.sources))
        self.sources.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.sources.setColumnWidth(0, 155)
        layout.addWidget(self.sources)
        controls = self.sources.controls(self._add_source, tr("Adicionar fonte"))
        controls.insertWidget(1, _ActionButton(tr("Raster local…"), self._add_raster, "image"))
        layout.addLayout(controls)
        wayback = QHBoxLayout()
        self.catalog = SourceBox()
        self.catalog.setPlaceholderText(tr("Publicação do Esri Wayback"))
        self.add_release = _ActionButton(tr("Incluir publicação"), self._add_release, "plus")
        self.add_release.setEnabled(False)
        wayback.addWidget(_ActionButton(tr("Consultar Wayback"), self.catalog_requested.emit, "history"))
        wayback.addWidget(self.catalog, 1)
        wayback.addWidget(self.add_release)
        layout.addLayout(wayback)
        hint = QLabel(
            tr(
                "Para o projeto QGIS, informe a camada ou deixe o endereço vazio para usar o mapa atual. Para o "
                "Wayback, use o número da publicação."
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        for source in self.config.get("sources", []):
            self._add_source(source)
        if not self.sources.rowCount():
            self._add_source({"name": tr("Projeto QGIS")})
        self.sources.setCurrentCell(0, 0)

    def _add_source(self, source=None):
        source = source or {}
        name = QTableWidgetItem(source.get("name", ""))
        name.setData(Qt.ItemDataRole.UserRole, dict(source, id=str(source.get("id") or uuid4().hex)))
        kind = _choice(((label, value) for value, label in _source_types().items()), source.get("kind"))
        self.sources.append(
            name,
            kind,
            source.get("uri", ""),
            _checked(source.get("required", True)),
            str(source.get("max_zoom", "")),
        )

    def _add_raster(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Imagem local"), "", _rasters())
        if path:
            self._add_source({"name": Path(path).stem, "kind": "raster", "uri": path})

    def set_catalog(self, releases):
        self.catalog.clear()
        for number, date in sorted(releases.items(), key=lambda pair: pair[1], reverse=True):
            self.catalog.addItem(f"{date} ({number})", str(number))
        self.catalog.setCurrentIndex(0 if releases else -1)
        self.add_release.setEnabled(bool(releases))

    def _add_release(self):
        self._add_source(
            {
                "name": f"Wayback {self.catalog.currentText()}",
                "kind": "wayback",
                "uri": self.catalog.currentData(),
            }
        )

    def _classes_tab(self):
        page = QWidget()
        self.tabs.addTab(page, tr("Classes e atalhos"))
        layout = QVBoxLayout(page)
        self.classes = _Rows([tr("Código"), tr("Classe"), tr("Cor"), tr("Opacidade"), tr("Tecla")], 1)
        self.classes.itemChanged.connect(self._color_sample)
        layout.addWidget(self.classes)
        controls = self.classes.controls(self._add_class, tr("Adicionar classe"))
        controls.insertWidget(1, _ActionButton(tr("Escolher cor…"), self._choose_color, "palette"))
        layout.addLayout(controls)
        layout.addWidget(
            QLabel(tr("Cada atalho usa uma letra ou um algarismo. A tecla G abre o Google Earth."))
        )
        for item in self.config.get("classes", []):
            self._add_class(item)
        if self.classes.rowCount():
            self.classes.setCurrentCell(0, 0)

    def _add_class(self, item=None):
        item = item or {}
        code = QTableWidgetItem(str(item.get("code", "")))
        code.setData(Qt.ItemDataRole.UserRole, bool(item.get("selected")))
        self.classes.append(
            code,
            item.get("name", ""),
            item.get("color", "#567992"),
            item.get("opacity", 77),
            item.get("shortcut", ""),
        )

    @staticmethod
    def _color_sample(item):
        if item.column() == 2:
            item.setData(Qt.ItemDataRole.DecorationRole, QColor(item.text().strip()))

    def _choose_color(self):
        row = self.classes.currentRow()
        if row >= 0:
            item = self.classes.item(row, 2)
            color = QColorDialog.getColor(QColor(item.text()), self, tr("Cor da classe"))
            if color.isValid():
                item.setText(color.name())

    def _read_sources(self):
        result = []
        table = self.sources
        for row in range(table.rowCount()):
            name, uri = table.value(row, 0), table.value(row, 2)
            kind = table.cellWidget(row, 1).currentData()
            if not name or (not uri and kind != "project"):
                table.setCurrentCell(row, 0 if not name else 2)
                raise ValueError(tr("Preencha o nome e o endereço de cada fonte."))
            source = dict(table.item(row, 0).data(Qt.ItemDataRole.UserRole))
            same_release = kind == source.get("kind") == "wayback" and uri == source.get("uri")
            source.update(name=name, kind=kind, uri=uri, required=table.checked(row, 3))
            zoom = table.value(row, 4)
            if zoom and kind in ("xyz", "wayback"):
                if not zoom.isdecimal() or not 1 <= int(zoom) <= 30:
                    raise ValueError(tr("O nível máximo de zoom deve estar entre 1 e 30."))
                source["max_zoom"] = int(zoom)
            else:
                source.pop("max_zoom", None)
            if kind == "wayback" and self.catalog.findData(uri) >= 0:
                source["publication"] = self.catalog.itemText(self.catalog.findData(uri)).split()[0]
            elif not same_release:
                source.pop("publication", None)
            result.append(source)
        path = self.input.text().strip()
        if self.raster and not any(s["kind"] == "raster" and s["uri"] == path for s in result):
            result.append(
                {
                    "id": uuid4().hex,
                    "name": Path(path).stem,
                    "kind": "raster",
                    "uri": path,
                    "required": not any(s["required"] for s in result),
                }
            )
        validate_sources(result)
        if len({source["id"] for source in result}) != len(result):
            raise ValueError(tr("Há identificadores repetidos. Remova as fontes duplicadas."))
        if not any(source["required"] for source in result):
            raise ValueError(tr("Inclua ao menos uma fonte obrigatória."))
        return result

    def _read_classes(self):
        result, codes, assigned = [], set(), {}
        table = self.classes
        for row in range(table.rowCount()):
            code, name, color = (table.value(row, col) for col in range(3))
            if not code or code in codes or not name:
                table.setCurrentCell(row, 0 if not code or code in codes else 1)
                raise ValueError(tr("Informe o nome e um código exclusivo para cada classe."))
            if not re.fullmatch("#[a-fA-F0-9]{6}", color):
                table.setCurrentCell(row, 2)
                raise ValueError(tr("Escolha uma cor ou use o formato hexadecimal #RRGGBB."))
            codes.add(code)
            opacity = table.value(row, 3)
            if not re.fullmatch("[0-9]{1,3}", opacity) or int(opacity) > 255:
                table.setCurrentCell(row, 3)
                raise ValueError(tr("Informe a opacidade entre 0 e 255."))
            selected = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            try:
                shortcut = _key(table, row, assigned)
            except ValueError:
                table.setCurrentCell(row, 4)
                raise
            result.append(
                {
                    "code": code,
                    "name": name,
                    "color": color.lower(),
                    "shortcut": shortcut,
                    "opacity": int(opacity),
                    "selected": selected,
                }
            )
        if not result:
            raise ValueError(tr("Inclua ao menos uma classe."))
        return result

    def accept(self):
        for field, message in (
            (self.name, tr("Informe o nome da campanha.")),
            (self.interpreter, tr("Informe o intérprete.")),
            (self.input, tr("Selecione o arquivo de entrada.")),
        ):
            if not field.text().strip():
                self.tabs.setCurrentIndex(0)
                return self.report(message, field)
        try:
            sources = self._read_sources()
        except ValueError as error:
            self.tabs.setCurrentIndex(1)
            return self.report(str(error), self.sources)
        try:
            classes = self._read_classes()
        except ValueError as error:
            self.tabs.setCurrentIndex(2)
            return self.report(str(error), self.classes)
        self.config.pop("input_layer", None)
        if self.method.currentData() == "tiles" and self.input_layer.currentText():
            self.config["input_layer"] = self.input_layer.currentText()
        crs = "" if self.raster else self.crs.text().strip()
        if crs.isdecimal():
            crs = "EPSG:" + crs
        self.config.update(
            crs=crs,
            name=self.name.text().strip(),
            interpreter=self.interpreter.text().strip(),
            input=self.input.text().strip(),
            method=self.method.currentData(),
            mode=self.mode.currentData(),
            cell_size=self.cell_size.value(),
            count=self.count.value(),
            sources=sources,
            classes=classes,
        )
        super().accept()


class PreferencesDialog(_FormDialog):
    def __init__(self, parent, config, preferences):
        super().__init__(
            parent, tr("Preferências do intérprete"), tr("Salvar"), "save", preferences.get("theme")
        )
        self.resize(570, 480)
        self.body.setSpacing(9)
        self.preferences = dict(preferences)
        self.classes = {str(item["code"]): item for item in config.get("classes", [])}
        account = QLabel()
        account.setTextFormat(Qt.TextFormat.PlainText)
        account.setText(
            "  ·  ".join(value for value in (config.get("interpreter"), config.get("name")) if value)
        )
        account.setWordWrap(True)
        self.body.addWidget(account)
        self.theme = _choice(
            [(tr("Seguir o QGIS"), "system"), (tr("Claro"), "light"), (tr("Escuro"), "dark")],
            preferences.get("theme"),
        )
        self.theme.currentIndexChanged.connect(self._select_theme)
        form = QFormLayout()
        form.addRow(tr("Tema"), self.theme)
        self.body.addLayout(form)
        self.advance = CheckField(tr("Avançar após classificar"))
        self.advance.setChecked(preferences.get("advance", True))
        self.pause = CheckField(tr("Pausar ao trocar de fonte"))
        self.pause.setChecked(preferences.get("pause_on_change", True))
        self.body.addWidget(self.advance)
        self.body.addWidget(self.pause)
        self.table = _Rows([tr("Favorita"), tr("Classe"), tr("Código"), tr("Tecla")], 1)
        self.table.setItemDelegateForColumn(0, CheckDelegate(self.table))
        self.body.addWidget(self.table)
        controls = self.table.controls()
        controls.insertWidget(0, _ActionButton(tr("Restaurar atalhos"), self._restore, "undo-2"))
        self.body.addLayout(controls)
        hint = QLabel(
            tr("Use Alt + ↑ ou Alt + ↓ para ordenar as favoritas. A tecla G abre o Google Earth.")
        )
        hint.setWordWrap(True)
        self.body.addWidget(hint)
        favorites = preferences.get("favorites", [])
        keys = preferences.get("shortcuts", {})
        for code in dict.fromkeys([*favorites, *self.classes]):
            if code not in self.classes:
                continue
            entry = self.classes[code]
            name = QTableWidgetItem(entry["name"])
            name.setData(Qt.ItemDataRole.DecorationRole, QColor(entry["color"]))
            label = QTableWidgetItem(code)
            for item in (name, label):
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.append(
                _checked(code in favorites), name, label, keys.get(code, entry.get("shortcut", ""))
            )
        self.table.setCurrentCell(0, 0)

    def _select_theme(self):
        apply_theme(self, self.theme.currentData())
        self._style_controls()

    def _restore(self):
        for row in range(self.table.rowCount()):
            code = self.table.value(row, 2)
            self.table.item(row, 3).setText(self.classes[code].get("shortcut", ""))

    def accept(self):
        shortcuts, favorites, assigned = {}, [], {}
        for row in range(self.table.rowCount()):
            code = self.table.value(row, 2)
            try:
                shortcuts[code] = _key(self.table, row, assigned)
            except ValueError as error:
                self.table.setCurrentCell(row, 3)
                return self.report(str(error), self.table)
            if self.table.checked(row, 0):
                favorites.append(code)
        self.preferences.update(
            theme=self.theme.currentData(),
            advance=self.advance.isChecked(),
            pause_on_change=self.pause.isChecked(),
            favorites=favorites,
            shortcuts=shortcuts,
        )
        super().accept()


class ExportDialog(_FormDialog):
    def __init__(self, parent, *, areas=False, source_count=1):
        super().__init__(parent, tr("Exportar resultados"), tr("Exportar"), "download")
        self.setMinimumWidth(500)
        self.areas = areas
        self.source_count = source_count
        self.options = {}
        self.delivery = QTabBar()
        self.delivery.setObjectName("fgiDelivery")
        self.delivery.setDrawBase(False)
        self.delivery.setAccessibleName(tr("Modalidade de exportação"))
        self.delivery.setIconSize(QSize(16, 16))
        self.delivery.setUsesScrollButtons(False)
        ink = self.palette().text().color().name()
        for key, symbol, label in (
            ("simple", "layers", tr("Simplificada")),
            ("complete", "files", tr("Completa")),
            ("custom", "settings-2", tr("Personalizada")),
        ):
            index = self.delivery.addTab(icon(symbol, ink), label)
            self.delivery.setTabData(index, key)
        self.body.addWidget(self.delivery)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.body.addWidget(self.description)
        self.custom = QWidget()
        choices = QVBoxLayout(self.custom)
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setSpacing(6)
        self.per_source = CheckField(tr("Separar por fonte de imagem"))
        self.csv = CheckField(tr("Incluir tabela CSV"))
        self.geotiff = CheckField(tr("Incluir raster GeoTIFF"))
        self.archive = CheckField(tr("Compactar em ZIP"))
        for field in (self.per_source, self.csv, self.geotiff, self.archive):
            choices.addWidget(field)
            field.toggled.connect(self._preview)
        self.geotiff.setHidden(not areas)
        self.body.addWidget(self.custom)
        self.summary = QLabel()
        self.summary.setObjectName("fgiExportSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.body.addWidget(self.summary)
        destination = QLabel(tr("Pasta de destino"))
        self.body.addWidget(destination)
        fields = QHBoxLayout()
        self.directory = QLineEdit()
        self.directory.setAccessibleName(destination.text())
        destination.setBuddy(self.directory)
        fields.addWidget(self.directory, 1)
        fields.addWidget(_ActionButton(tr("Procurar…"), self._choose_folder, "folder-open"))
        self.body.addLayout(fields)
        self.delivery.currentChanged.connect(self._change_delivery)
        self._change_delivery()

    def _change_delivery(self):
        mode = self.delivery.tabData(self.delivery.currentIndex())
        self.custom.setVisible(mode == "custom")
        if mode == "simple":
            text = tr("Um único arquivo inspecao.gpkg com uma camada por fonte de imagem.")
        elif mode == "complete":
            text = (
                tr("Um ZIP com um GeoPackage e um GeoTIFF por fonte, além de uma tabela CSV única.")
                if self.areas
                else tr("Um ZIP com um GeoPackage por fonte e uma tabela CSV única.")
            )
        else:
            text = tr("O GeoPackage está incluído. Escolha como organizar e entregar os resultados.")
        self.description.setText(text)
        self._preview()
        if self.isVisible():
            self.adjustSize()

    def _selection(self):
        mode = self.delivery.tabData(self.delivery.currentIndex())
        if mode == "custom":
            return dict(
                per_source=self.per_source.isChecked(),
                csv=self.csv.isChecked(),
                geotiff=self.areas and self.geotiff.isChecked(),
                archive=self.archive.isChecked(),
            )
        full = mode == "complete"
        return dict(per_source=full, csv=full, geotiff=full and self.areas, archive=full)

    def _preview(self):
        options = self._selection()
        packages = self.source_count if options["per_source"] else 1
        formats = [f"{packages} × GeoPackage"]
        if options["csv"]:
            formats.append("1 × CSV")
        if options["geotiff"]:
            formats.append(f"{self.source_count} × GeoTIFF")
        content = "  ·  ".join(formats)
        if options["archive"]:
            content = tr("Conteúdo do ZIP   |   {content}", content=content)
        self.summary.setText(content)

    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, tr("Pasta de destino"), self.directory.text())
        if path:
            self.directory.setText(path)

    def accept(self):
        path = self.directory.text().strip()
        if not path or not Path(path).is_dir():
            return self.report(tr("Selecione uma pasta de destino existente."), self.directory)
        try:
            with staging_folder(path) as probe:
                (probe / "probe").touch(exist_ok=False)
        except PermissionError:
            return self.report(tr("Escolha uma pasta com permissão de escrita."), self.directory)
        except OSError as error:
            return self.report(storage_warning(error) or str(error), self.directory)
        self.options = {"directory": path, **self._selection()}
        super().accept()


class ReviewDialog(_FormDialog):
    def __init__(self, parent, campaign):
        super().__init__(parent, tr("Revisar campanha"), tr("Abrir amostra"), "corner-down-left")
        self.campaign = campaign
        self.sources = {s["id"]: s["name"] for s in campaign.config["sources"]}
        self.classes = {c["code"]: c["name"] for c in campaign.config["classes"]}
        self.resize(710, 480)
        self.filter = _choice(
            [
                (tr("Pendentes"), "pending"),
                (tr("Marcadas para revisão"), "flagged"),
                (tr("Sem data"), "undated"),
                (tr("Classificadas"), "classified"),
                (tr("Todas"), "all"),
            ]
        )
        self.body.addWidget(self.filter)
        identity = [tr("Tile"), tr("Célula")] if campaign.tiled else [tr("Bloco"), tr("Amostra")]
        self.rows = _Rows([*identity, tr("Fonte"), tr("Classe"), tr("Data")], 3)
        self.rows.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rows.cellDoubleClicked.connect(lambda *_: self.accept())
        self.body.addWidget(self.rows)
        self.previous = _ActionButton(
            tr("Anterior"), lambda: self.load(self.offset - 100), "chevron-left"
        )
        self.next = _ActionButton(tr("Próxima"), lambda: self.load(self.offset + 100), "chevron-right")
        self.page = QLabel()
        actions = QHBoxLayout()
        actions.addWidget(self.previous)
        actions.addStretch()
        actions.addWidget(self.page)
        actions.addStretch()
        actions.addWidget(self.next)
        self.body.addLayout(actions)
        self.filter.currentIndexChanged.connect(lambda: self.load(0))
        self.load(0)

    def load(self, offset):
        self.offset = offset
        self.records = self.campaign.review(self.filter.currentData(), offset, 101)
        self.rows.setRowCount(0)
        for rec in self.records[:100]:
            self.rows.append(
                rec["block"],
                rec["id"],
                self.sources[rec["source"]],
                self.classes.get(rec["code"], tr("Pendente")),
                display_date(rec["date"]),
            )
        self.rows.selectRow(0)
        self.previous.setEnabled(offset > 0)
        self.next.setEnabled(len(self.records) > 100)
        self.page.setText(
            tr("Página {page}", page=offset // 100 + 1) if self.records else tr("Nenhuma amostra")
        )
        self.error.hide()

    def accept(self):
        row = self.rows.currentRow()
        if row < 0:
            return self.report(tr("Selecione uma amostra."), self.rows)
        self.selection = self.records[row]
        super().accept()


class _InfoDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(plugin_icon())
        apply_theme(self, parent.property("fgiTheme") or "system")
        self.dark = self.property("fgiDark")
        self.theme = "dark" if self.dark else "light"
        self.accent = "#acd6ef" if self.dark else "#296384"
        self.setStyleSheet(
            self.styleSheet() + f"""
            QTabBar {{ background: {"#263a48" if self.dark else "#deebf2"}; border-radius: 6px; }}
            QTabBar::tab {{
                background: transparent; color: {self.accent}; margin: 3px;
                padding: 8px 10px; font-weight: bold;
            }}
            QTabBar::tab:hover {{ background: {"#314958" if self.dark else "#edf5f9"}; }}
            QTabBar::tab:selected {{ background: {"#405a6c" if self.dark else "#ffffff"}; }}
            QFrame#fgiCard, QTextBrowser {{
                background: {"#243440" if self.dark else "#ffffff"}; border-radius: 6px;
            }}
            QLabel#fgiVersion, QLabel#fgiTitle {{ color: {self.accent}; font-weight: bold; }}
            QLabel#fgiTitle {{ font-size: 11pt; }}
            QPushButton#fgiLink {{ background: transparent; color: {self.accent}; font-weight: bold; }}
            QPushButton#fgiLink:hover, QPushButton#fgiLink:focus {{
                background: {"#314958" if self.dark else "#deebf2"};
            }}
        """
        )

    def _header(self, heading):
        row = QHBoxLayout()
        row.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(self.windowIcon().pixmap(52, 52))
        row.addWidget(mark)
        titles = QVBoxLayout()
        titles.setSpacing(3)
        details = QHBoxLayout()
        version = QLabel(f"FGI {INFO['version']}")
        version.setObjectName("fgiVersion")
        details.addWidget(version)
        details.addStretch()
        titles.addLayout(details)
        title = QLabel(heading)
        title.setAccessibleDescription(INFO["name"])
        title.setToolTip(INFO["name"])
        title.setObjectName("fgiHeading")
        titles.addWidget(title)
        row.addLayout(titles, 1)
        return row

    def _guide(self, section):
        path = ROOT / "docs" / "index.html"
        if not path.is_file():
            return QUrl(INFO["homepage"])
        url = QUrl.fromLocalFile(str(path))
        url.setQuery(f"lang={language_code()}&theme={self.theme}")
        url.setFragment(section)
        return url

    def _link(self, label, symbol, url):
        target = url if isinstance(url, QUrl) else QUrl(url)
        button = _ActionButton(label, lambda: self._open(target), symbol)
        button.setObjectName("fgiLink")
        button.setIcon(icon(symbol, self.accent))
        button.setToolTip(target.toDisplayString())
        return button

    def _open(self, url):
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(
                self,
                self.windowTitle(),
                tr("Não foi possível abrir o endereço.\n{url}", url=url.toDisplayString()),
            )

    @staticmethod
    def _label(text, style=""):
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setObjectName(style)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _card(self):
        card = QFrame()
        card.setObjectName("fgiCard")
        soft_shadow(card, self.dark)
        return card


class WhatsNewDialog(_InfoDialog):
    def __init__(self, parent):
        super().__init__(parent, tr("Novidades do FGI"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)
        layout.addLayout(self._header(tr("O que mudou no FGI?")))
        layout.addWidget(
            self._label(
                tr(
                    "O FGI foi reconstruído para o QGIS 3.44 e 4.x. O painel reúne as ferramentas por tarefa e alguns "
                    "fluxos mudaram."
                )
            )
        )
        card = self._card()
        rows = QVBoxLayout(card)
        rows.setContentsMargins(16, 15, 16, 15)
        rows.setSpacing(16)
        for symbol, title, description in (
            (
                "folder-open",
                tr("Campanhas e configurações"),
                tr(
                    "No menu Campanha, abra ou crie um arquivo .fgi. Para reutilizar classes e fontes, exporte a "
                    "configuração em JSON e importe-a em outra campanha."
                ),
            ),
            (
                "brush",
                tr("Células, pontos e áreas"),
                tr(
                    "Navegue por tiles e pinte várias células com um traço. Também é possível classificar pontos ou "
                    "delimitar áreas por segmentação assistida."
                ),
            ),
            (
                "columns-2",
                tr("Comparação e revisão"),
                tr(
                    "Compare imagens de datas diferentes, marque dúvidas e use Revisar campanha para conferir as "
                    "pendências antes de exportar por fonte."
                ),
            ),
        ):
            row = QHBoxLayout()
            row.setSpacing(13)
            mark = QLabel()
            mark.setPixmap(icon(symbol, self.accent).pixmap(22, 22))
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(4)
            text.addWidget(self._label(title, "fgiTitle"))
            text.addWidget(self._label(description))
            row.addLayout(text, 1)
            rows.addLayout(row)
        layout.addWidget(card)
        layout.addWidget(
            self._label(tr("O guia também está disponível em Campanha → Sobre o FGI → Documentação."))
        )
        footer = QHBoxLayout()
        self.guide = self._link(tr("Abrir guia completo"), "book-open", self._guide("sobre"))
        footer.addWidget(self.guide)
        footer.addStretch()
        start = _ActionButton(tr("Continuar"), self.accept, "arrow-right", primary=True)
        start.setDefault(True)
        footer.addWidget(start)
        layout.addLayout(footer)
        start.ensurePolished()
        start.sync_icon()
        soft_shadow(start, self.dark)
        start.setFocus()
        self.ensurePolished()
        width = max(562, self.minimumSizeHint().width())
        self.resize(width, layout.totalHeightForWidth(width))


class AboutDialog(_InfoDialog):
    def __init__(self, parent):
        super().__init__(parent, tr("Sobre o FGI"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(12)
        layout.addLayout(self._header("Fast Grid Inspection"))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setIconSize(QSize(16, 16))
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(True)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        self.history = self._history()
        for title, symbol, page in (
            (tr("Sobre"), "info", self._overview()),
            (tr("Aplicações"), "earth", self._applications()),
            (tr("Créditos"), "heart-handshake", self._credits()),
            (tr("Histórico de versões"), "history", self.history),
        ):
            self.tabs.addTab(page, icon(symbol, self.accent), title)
        layout.addWidget(self.tabs, 1)
        footer = QHBoxLayout()
        self.references = self._link(
            tr("Ver aplicações e referências"), "book-open", self._guide("sobre/aplicacoes")
        )
        footer.addWidget(self.references)
        footer.addStretch()
        close = _ActionButton(tr("Fechar"), self.accept, "x")
        footer.addWidget(close)
        layout.addLayout(footer)
        close.ensurePolished()
        close.sync_icon()
        soft_shadow(close, self.dark)
        self.ensurePolished()
        width = max(670, self.tabs.tabBar().sizeHint().width() + 48)
        self.resize(width, max(526, 25 * self.fontMetrics().height() + 90))

    def _overview(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 14, 4, 5)
        layout.setSpacing(16)
        layout.addStretch()
        layout.addWidget(self._label(tr(DESCRIPTION_PT), "fgiTitle"))
        layout.addWidget(
            self._label(
                tr(
                    "Na grade por tile, um traço pode classificar várias células. Compare as imagens, revise as "
                    "divergências e exporte os resultados por fonte."
                )
            )
        )
        card = self._card()
        author = QVBoxLayout(card)
        author.setContentsMargins(16, 13, 16, 13)
        author.addWidget(self._label(tr("Desenvolvimento"), "fgiVersion"))
        author.addWidget(self._label(INFO["author"], "fgiTitle"))
        author.addWidget(self._label(INFO["email"]))
        layout.addWidget(card)
        links = QHBoxLayout()
        self.guide = self._link(tr("Documentação"), "book-open", self._guide("sobre"))
        links.addWidget(self.guide)
        links.addWidget(self._link(tr("Código-fonte"), "code-xml", INFO["repository"]))
        links.addWidget(self._link(tr("Relatar problema"), "bug", INFO["tracker"]))
        links.addStretch()
        layout.addLayout(links)
        layout.addStretch()
        return page

    def _logo(self, key, title, width):
        image = QLabel()
        image.setToolTip(title)
        image.setAccessibleName(title)
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo = QPixmap(str(ROOT / "img" / "institutions" / f"{key}.png"))
        image.setPixmap(logo.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation))
        if self.dark and key != "atlas":
            contrast = QGraphicsColorizeEffect(image)
            contrast.setColor(self.palette().windowText().color())
            image.setGraphicsEffect(contrast)
        return image

    def _applications(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 5)
        layout.setSpacing(10)
        globe = QLabel()
        globe.setPixmap(icon("earth", self.accent).pixmap(34, 34))
        globe.setAlignment(Qt.AlignmentFlag.AlignCenter)
        atlas = tr("Atlas dos Remanescentes de Vegetação do Estado de Goiás")
        paper_language = "pt-br" if language_code() == "pt" else "en"
        for mark, name, body, label, url in (
            (
                globe,
                "Global Pasture Watch",
                tr(
                    "O LAPIG/UFG, em parceria com o WRI e a OpenGeoHub, produziu amostras de referência. Os "
                    "intérpretes usaram o FGI para classificar células em imagens do Google e do Bing."
                ),
                tr("Ler artigo"),
                "https://doi.org/10.1038/s41597-024-04139-6",
            ),
            (
                self._logo("atlas", atlas, 50),
                atlas,
                tr(
                    "No projeto da UFG com a SEMAD-GO, o LAPIG usou o FGI na seleção de amostras. A equipe "
                    "interpretou imagens CBERS-4A e Sentinel-2 para distinguir 11 classes de vegetação nativa."
                ),
                tr("Ver trabalho"),
                f"https://proceedings.science/proceedings/sbsr-2025/paper/197346?lang={paper_language}",
            ),
        ):
            card = self._card()
            row = QHBoxLayout(card)
            row.setContentsMargins(12, 15, 14, 10)
            row.setSpacing(12)
            mark.setFixedWidth(50)
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(10)
            text.addWidget(self._label(name, "fgiTitle"), 0, Qt.AlignmentFlag.AlignTop)
            text.addWidget(self._label(body), 1, Qt.AlignmentFlag.AlignTop)
            text.addWidget(self._link(label, "external-link", url), 0, Qt.AlignmentFlag.AlignLeft)
            row.addLayout(text, 1)
            layout.addWidget(card)
        return page

    def _credits(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(5, 16, 5, 5)
        layout.setSpacing(12)
        layout.addStretch()
        layout.addWidget(self._label(tr("Agradecimentos e financiamento"), "fgiHeading"))
        body = tr(
            "O FGI contou com o apoio do WRI, do LAPIG/UFG, da OpenGeoHub Foundation e do IIASA. O Land & "
            "Carbon Lab financiou o trabalho por meio do Global Pasture Watch."
        )
        links = {
            "WRI": "https://www.wri.org/",
            "LAPIG/UFG": "https://lapig.iesa.ufg.br/",
            "OpenGeoHub Foundation": "https://opengeohub.org/",
            "IIASA": "https://iiasa.ac.at/",
            "Land & Carbon Lab": "https://www.landcarbonlab.org/",
            "Global Pasture Watch": (
                "https://www.wri.org/events/2023/4/"
                "global-pasture-watch-mapping-monitoring-global-grasslands-livestock"
            ),
        }
        html = escape(body)
        for name, address in links.items():
            html = html.replace(
                escape(name), f'<a style="color:{self.accent}" href="{address}">{escape(name)}</a>'
            )
        support = QLabel(html)
        support.setWordWrap(True)
        support.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        support.linkActivated.connect(lambda url: self._open(QUrl(url)))
        layout.addWidget(support)
        repository = self._link(
            tr("Créditos do repositório"),
            "external-link",
            INFO["repository"] + "#acknowledgements--funding",
        )
        layout.addWidget(repository, 0, Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        row.setSpacing(24)
        row.addStretch()
        row.addWidget(self._logo("lapig", "LAPIG / UFG", 100))
        row.addWidget(self._logo("wri", "World Resources Institute", 96))
        row.addWidget(self._logo("ogh", "OpenGeoHub Foundation", 132))
        row.addStretch()
        layout.addLayout(row, 2)
        return page

    def _history(self):
        history = QTextBrowser()
        history.setAccessibleName(tr("Histórico de versões"))
        history.setPalette(self.palette())
        history.setFrameShape(QFrame.Shape.NoFrame)
        history.setOpenExternalLinks(False)
        history.document().setDocumentMargin(14)
        history.setHtml(self._history_html())
        return history

    @staticmethod
    def _history_html():
        sections = []
        for line in changelog().splitlines():
            if re.fullmatch(r"\d+(?:\.\d+)+", line):
                sections.append(f"<p><b>{line}</b></p>")
            elif line:
                sections.append(
                    f'<p style="margin: 5px 0 5px 12px; text-indent: -12px">• {escape(line)}</p>'
                )
        return "".join(sections)
