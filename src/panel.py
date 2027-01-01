from functools import lru_cache

from qgis.PyQt.QtCore import QByteArray, QEvent, QRect, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPixmap, QTextCharFormat
from qgis.PyQt.QtSvg import QSvgRenderer
from qgis.PyQt.QtWidgets import (
    QAbstractSpinBox,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QLabel,
    QLineEdit,
    QListView,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionSpinBox,
    QToolButton,
)

from .i18n import date_format, tr, ui_locale
from .metadata import ROOT


@lru_cache(maxsize=128)
def icon(name, color, filled=False):
    data = (ROOT / "img" / "lucide" / f"{name}.svg").read_bytes()
    data = data.replace(b"currentColor", color.encode("ascii"))
    if filled:
        data = data.replace(b'fill="none"', f'fill="{color}"'.encode("ascii"))
    renderer = QSvgRenderer(QByteArray(data))
    if not renderer.isValid():
        raise ValueError(name)
    result = QIcon()
    for size in (14, 16, 18, 32, 48):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pixmap)
    return result


def soft_shadow(widget, dark):
    if isinstance(widget, (QLineEdit, QAbstractSpinBox, QComboBox)):
        widget.setFrame(False)
    effect = widget.graphicsEffect()
    if effect is None:
        effect = QGraphicsDropShadowEffect(widget)
        effect.setOffset(0, 1.5)
        effect.setBlurRadius(6)
        widget.setGraphicsEffect(effect)
    if isinstance(effect, QGraphicsDropShadowEffect):
        effect.setColor(QColor(0, 8, 16, 34) if dark else QColor(30, 54, 76, 17))


class ElidedLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event):
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class SearchField(QLineEdit):
    def __init__(self):
        super().__init__()
        self.hint = QLabel("/", self)
        self.hint.setObjectName("fgiShortcut")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.search_action = self.addAction(QIcon(), self.ActionPosition.LeadingPosition)
        self.search_action.triggered.connect(self.setFocus)
        self.clear_action = self.addAction(QIcon(), self.ActionPosition.TrailingPosition)
        self.clear_action.setText(tr("Limpar busca"))
        self.clear_action.triggered.connect(self.clear)
        self.clear_action.triggered.connect(self.setFocus)
        self.clear_action.setVisible(False)
        self.textChanged.connect(self._show_clear)

    def set_ink(self, color):
        self.search_action.setText(self.accessibleName())
        self.search_action.setIcon(icon("search", color))
        self.clear_action.setIcon(icon("x", color))

    def _show_clear(self, text):
        self.hint.setHidden(bool(text))
        self.clear_action.setVisible(bool(text))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.hint.setGeometry(self.width() - 30, (self.height() - 20) // 2, 22, 20)


class AutoSwitch(QCheckBox):
    dark = False

    def sizeHint(self):
        return QSize(
            self.fontMetrics().horizontalAdvance(self.text()) + 42,
            max(28, self.fontMetrics().height() + 6),
        )

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance("Auto") + 42, self.sizeHint().height())

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        off = "#647785" if self.dark else "#8497a6"
        active = "#a5c6dc" if self.dark else "#486c86"
        knob = "#20303b" if self.dark else "#ffffff"
        painter.setPen(Qt.PenStyle.NoPen)
        if self.hasFocus():
            painter.setBrush(QColor("#3e566a" if self.dark else "#d8e7f2"))
            painter.drawRoundedRect(self.rect(), 5, 5)
        painter.setBrush(QColor(active if self.isChecked() else off))
        middle = self.height() // 2
        painter.drawRoundedRect(QRect(0, middle - 8, 29, 16), 8, 8)
        painter.setBrush(QColor(knob))
        painter.drawEllipse(QRect(15 if self.isChecked() else 2, middle - 6, 12, 12))
        painter.setPen(self.palette().windowText().color())
        painter.drawText(self.rect().adjusted(36, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())


def field_style(dark):
    track = "#455d70" if dark else "#cbd8e1"
    muted = "#aec1cf" if dark else "#506879"
    over = "#3e566a" if dark else "#e2edf5"
    pressed = "#49677e" if dark else "#d3e5f0"
    return f"""
        QLineEdit, QComboBox, QAbstractSpinBox, QAbstractItemView, QHeaderView, QMenu,
        QToolButton, QPushButton, QCheckBox, QScrollBar {{
            border: none; outline: none;
        }}
        QTreeWidget, QTableWidget {{ padding: 0; margin: 0; }}
        QTableWidget::item, QTreeWidget::item {{ border: none; }}
        QScrollBar {{ background: transparent; }}
        QScrollBar:vertical {{ width: 8px; margin: 2px 0; }}
        QScrollBar:horizontal {{ height: 8px; margin: 0 2px; }}
        QScrollBar::handle {{ background: {track}; border-radius: 3px; }}
        QScrollBar::handle:vertical {{ min-height: 24px; }}
        QScrollBar::handle:horizontal {{ min-width: 24px; }}
        QScrollBar::handle:hover {{ background: {muted}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        QComboBox::drop-down, QDateEdit::drop-down {{
            border: none; width: 26px; border-radius: 4px; background: transparent;
        }}
        QComboBox::drop-down:hover, QDateEdit::drop-down:hover {{ background: {over}; }}
        QComboBox::down-arrow, QDateEdit::down-arrow {{ image: none; }}
        QLineEdit, QComboBox, QDateEdit {{ min-height: 20px; padding: 5px 7px; }}
        QAbstractSpinBox QLineEdit {{ min-height: 0; padding: 0; background: transparent; }}
        QTableWidget QLineEdit, QTableWidget QComboBox {{ min-height: 0; padding: 2px 5px; }}
        QPushButton::menu-indicator {{ image: none; width: 0; }}
        QCheckBox {{ spacing: 6px; min-height: 24px; border-radius: 4px; }}
        QSpinBox, QDoubleSpinBox {{ padding: 5px 54px 5px 7px; min-height: 19px; }}
        QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
            subcontrol-origin: border; subcontrol-position: right center;
            border: none; border-radius: 4px; width: 24px; height: 23px; background: transparent;
        }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{ right: 2px; }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{ right: 27px; }}
        QSpinBox::up-arrow, QSpinBox::down-arrow,
        QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow {{ image: none; }}
        QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover,
        QDoubleSpinBox::down-button:hover {{ background: {over}; }}
        QSpinBox::up-button:pressed, QSpinBox::down-button:pressed, QDoubleSpinBox::up-button:pressed,
        QDoubleSpinBox::down-button:pressed {{ background: {pressed}; }}
        QCheckBox::indicator {{
            width: 18px; height: 18px; border: none; background: transparent; image: none;
        }}
        QTableWidget::item:selected {{
            background: {selection_color(dark)}; color: {"#edf4fa" if dark else "#223c52"};
        }}
    """


def _field_ink(widget):
    return "#aec1cf" if widget.palette().text().color().lightness() > 128 else "#506879"


def selection_color(dark):
    return "#354d60" if dark else "#e1ecf5"


def _mark(painter, center, dark, checked, enabled, hover):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    if not enabled:
        painter.setOpacity(0.45)
    if checked:
        fill = "#a6cbe3" if dark else "#456982"
    else:
        fill = "#526879" if dark else "#c5d5e1"
    color = QColor(fill)
    if hover and enabled:
        color = color.lighter(115) if dark else color.darker(112)
    box = QRect(center.x() - 7, center.y() - 7, 16, 16)
    painter.setBrush(color)
    painter.drawRoundedRect(box, 4, 4)
    if checked:
        icon("check", "#193245" if dark else "#ffffff").paint(painter, box.adjusted(1, 1, -1, -1))
    painter.restore()


class CheckField(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        indicator = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        painter = QPainter(self)
        _mark(
            painter,
            indicator.center(),
            self.palette().windowText().color().lightness() > 128,
            self.isChecked(),
            self.isEnabled(),
            self.underMouse(),
        )


class CheckDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        state = QStyle.StateFlag
        dark = option.palette.text().color().lightness() > 128
        if option.state & state.State_Selected:
            painter.fillRect(option.rect, QColor(selection_color(dark)))
        checked = Qt.CheckState(index.data(Qt.ItemDataRole.CheckStateRole)) == Qt.CheckState.Checked
        _mark(
            painter,
            option.rect.center(),
            dark,
            checked,
            bool(option.state & state.State_Enabled),
            bool(option.state & (state.State_MouseOver | state.State_HasFocus)),
        )

    def editorEvent(self, event, model, option, index):
        if event.type() in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.MouseButtonDblClick,
        ):
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            if event.button() != Qt.MouseButton.LeftButton or not option.rect.contains(pos):
                return False
            flags = index.flags()
            if not (flags & Qt.ItemFlag.ItemIsEnabled and flags & Qt.ItemFlag.ItemIsUserCheckable):
                return False
            if event.type() != QEvent.Type.MouseButtonRelease:
                return event.type() == QEvent.Type.MouseButtonDblClick
            checked = Qt.CheckState(index.data(Qt.ItemDataRole.CheckStateRole)) == Qt.CheckState.Checked
            value = Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
            return model.setData(index, getattr(value, "value", value), Qt.ItemDataRole.CheckStateRole)
        return super().editorEvent(event, model, option, index)


class _StepIcons:
    def paintEvent(self, event):
        super().paintEvent(event)
        options = QStyleOptionSpinBox()
        self.initStyleOption(options)
        painter = QPainter(self)
        controls = QStyle.SubControl
        for control, name, enabled in (
            (controls.SC_SpinBoxDown, "chevron-down", self.value() > self.minimum()),
            (controls.SC_SpinBoxUp, "chevron-up", self.value() < self.maximum()),
        ):
            rect = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, options, control, self)
            center = rect.center()
            painter.setOpacity(1 if enabled and self.isEnabled() else 0.40)
            icon(name, _field_ink(self)).paint(painter, QRect(center.x() - 7, center.y() - 7, 16, 16))


class IntegerField(_StepIcons, QSpinBox):
    pass


class DecimalField(_StepIcons, QDoubleSpinBox):
    pass


class DateField(QDateEdit):
    def __init__(self):
        super().__init__()
        self.setCalendarPopup(True)
        self.setDisplayFormat(date_format())
        self.setSpecialValueText(
            date_format().lower().replace("yyyy", tr("aaaa")).replace("d", tr("d"))
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        calendar = self.calendarWidget()
        calendar.setLocale(ui_locale())
        calendar.setFirstDayOfWeek(ui_locale().firstDayOfWeek())
        calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        calendar.setMinimumSize(284, 224)

    def apply_theme(self, dark):
        calendar = self.calendarWidget()
        base, text, muted, hover, accent, contrast = (
            ("#283845", "#e5edf3", "#aec1cf", "#354b5b", "#a5c6dc", "#193040")
            if dark else ("#ffffff", "#273c4d", "#506879", "#e3ecf3", "#3f617b", "#ffffff")
        )
        day = QTextCharFormat()
        day.setForeground(QColor(muted))
        for weekday in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            calendar.setWeekdayTextFormat(weekday, day)
        day.setBackground(QColor("#202e39" if dark else "#f0f3f8"))
        calendar.setHeaderTextFormat(day)
        calendar.setPalette(self.palette())
        calendar.setStyleSheet(f"""
            QCalendarWidget, QCalendarWidget QWidget, QCalendarWidget QMenu {{
                background: {base}; color: {text}; border: none; outline: none;
            }}
            QCalendarWidget QToolButton {{
                color: {text}; padding: 5px; border-radius: 4px; font-weight: bold;
            }}
            QCalendarWidget QToolButton:hover, QCalendarWidget QMenu::item:selected {{
                background: {hover};
            }}
            QCalendarWidget QToolButton::menu-indicator {{ width: 0; image: none; }}
            QCalendarWidget QMenu::item {{ padding: 5px 12px; }}
            QCalendarWidget QAbstractItemView {{
                selection-background-color: {accent}; selection-color: {contrast};
            }}
            QCalendarWidget QAbstractItemView::item:selected {{
                background: {accent}; color: {contrast}; border-radius: 4px;
            }}
        """)
        for side, symbol in (("prev", "chevron-left"), ("next", "chevron-right")):
            button = calendar.findChild(QToolButton, f"qt_calendar_{side}month")
            if button is not None:
                button.setIcon(icon(symbol, muted))
                button.setIconSize(QSize(16, 16))
        month = calendar.findChild(QToolButton, "qt_calendar_monthbutton")
        if month is not None:
            month.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            month.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            month.setIcon(icon("chevron-down", muted))
            month.setIconSize(QSize(14, 14))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setOpacity(1 if self.isEnabled() else 0.5)
        icon("calendar-days", _field_ink(self)).paint(
            painter, QRect(self.width() - 23, (self.height() - 16) // 2, 16, 16)
        )


class SourceBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFrame(False)
        view = QListView()
        view.setIconSize(QSize(16, 16))
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setItemDelegate(QStyledItemDelegate(view))
        self.setView(view)

    def showPopup(self):
        view = self.view()
        popup = view.window()
        base = self.palette().base().color().name()
        text = self.palette().text().color().name()
        dark = self.palette().text().color().lightness() > 128
        if popup.isWindow() and popup != self.window():
            popup.setStyleSheet(f"""
                QFrame {{ border: none; background: {base}; color: {text}; outline: none; }}
                QListView::item {{ padding: 5px 7px; border: none; border-radius: 4px; }}
                QListView::item:selected {{ background: {selection_color(dark)}; color: {text}; }}
            """)
        super().showPopup()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setOpacity(1 if self.isEnabled() else 0.5)
        icon("chevron-down", _field_ink(self)).paint(
            painter, QRect(self.width() - 22, (self.height() - 16) // 2, 16, 16)
        )


class ClassDelegate(QStyledItemDelegate):
    dark = False

    def sizeHint(self, option, index):
        return QSize(36, max(29, option.fontMetrics.height() + 12))

    def paint(self, painter, option, index):
        painter.save()
        palette = option.palette
        dark = self.dark
        muted = QColor("#a8becd" if dark else "#52687a")
        ink = palette.text().color()
        rect = option.rect
        center = rect.center()
        column = index.column()
        text = index.data() or ""
        row = index.sibling(index.row(), 0)
        if row.data(Qt.ItemDataRole.UserRole) is None:
            font = option.font
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(muted)
            rect.moveLeft(0)
            rect.setWidth(option.widget.viewport().width())
            painter.drawText(rect.adjusted(10, 1, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)
            painter.restore()
            return
        state = QStyle.StateFlag
        selected = bool(option.state & state.State_Selected)
        hover = bool(option.state & state.State_MouseOver)
        if selected or hover:
            fill = ("#394e60" if dark else "#deebf4") if selected else ("#303f4c" if dark else "#eff4f8")
            painter.fillRect(rect, QColor(fill))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if column == 1:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(index.data(Qt.ItemDataRole.DecorationRole))
            painter.drawRoundedRect(QRect(rect.left() + 11, center.y() - 6, 13, 13), 3, 3)
            saved = index.data(Qt.ItemDataRole.UserRole)
            if saved:
                icon("check", muted.name()).paint(
                    painter, QRect(rect.right() - 20, center.y() - 8, 16, 16)
                )
            area = rect.adjusted(34, 0, -24 if saved else -4, 0)
            painter.setPen(ink)
            painter.drawText(
                area,
                Qt.AlignmentFlag.AlignVCenter,
                option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, area.width()),
            )
        elif column == 0 and text:
            key = QRect(center.x() - 11, center.y() - 9, 23, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(palette.alternateBase())
            painter.drawRoundedRect(key, 4, 4)
            painter.setPen(muted)
            painter.drawText(key, Qt.AlignmentFlag.AlignCenter, text)
        elif column == 2:
            favorite = bool(index.data(Qt.ItemDataRole.UserRole))
            if favorite or hover or selected or not index.parent().isValid():
                color = ("#ecc487" if dark else "#b57926") if favorite else muted.name()
                icon("star", color, favorite).paint(
                    painter, QRect(center.x() - 7, center.y() - 7, 15, 15)
                )
        painter.restore()


def panel_style(dark):
    top, base, surface, track = (
        ("#202e39", "#283845", "#344757", "#405363")
        if dark
        else ("#f5f7fb", "#ffffff", "#f0f3f8", "#d6dfe7")
    )
    ink, muted, accent, contrast, hover, bottom = (
        ("#e5edf3", "#aec1cf", "#a5c6dc", "#193040", "#354b5b", "#1c2832")
        if dark
        else ("#273c4d", "#506879", "#3f617b", "#ffffff", "#e3ecf3", "#e9edf4")
    )
    return field_style(dark) + f"""
        QWidget#fgiTitleBar {{
            background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {base}, stop:1 {surface});
            border: none;
        }}
        QWidget#fgiSurface {{
            background: qlineargradient(x1:0,y1:0,x2:0.3,y2:1,stop:0 {top},stop:1 {bottom});
        }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
        QLabel, QComboBox, QLineEdit, QAbstractSpinBox, QCheckBox, QMenu {{ color: {ink}; }}
        QLabel#fgiMuted, QLabel#fgiCount {{ color: {muted}; }}
        QLabel#fgiShortcut {{ border: none; border-radius: 4px; background: {surface}; color: {muted}; }}
        QPushButton#fgiGeometry {{ padding: 4px 2px; }}
        QLabel#fgiBrand {{ font-weight: bold; color: {accent}; font-size: 11pt; }}
        QLabel#fgiTitle {{ font-size: 14pt; font-weight: bold; }}
        QProgressBar, QProgressBar::chunk {{ border-radius: 2px; }}
        QProgressBar {{ background: {track}; border: none; }}
        QProgressBar::chunk {{ background: {accent}; }}
        QLineEdit, QComboBox, QAbstractSpinBox, QTreeWidget, QMenu {{
            border-radius: 5px; background: {base};
        }}
        QMenu {{ padding: 4px; }}
        QLineEdit:disabled, QAbstractSpinBox:disabled {{ background: {surface}; color: {muted}; }}
        QLabel#fgiHeading {{ font-weight: bold; font-size: 13pt; }}
        QComboBox QAbstractItemView {{ border: none; outline: none; background: {base}; color: {ink}; }}
        QTreeWidget {{ color: {ink}; alternate-background-color: {surface}; }}
        QMenu::item {{ padding: 6px 22px 6px 26px; border-radius: 3px; }}
        QMenu::separator {{ background: transparent; height: 7px; }}
        QMenu::item:selected {{ background: {hover}; }}
        QPushButton {{
            background: transparent; color: {muted}; padding: 5px 7px; border: none;
            border-radius: 5px; min-height: 19px;
        }}
        QPushButton#fgiSecondary {{ background: {base}; color: {ink}; }}
        QPushButton:hover, QPushButton#fgiSecondary:hover, QPushButton:checked, QPushButton:pressed {{
            background: {hover}; color: {ink};
        }}
        QPushButton#fgiPrimary {{
            color: {contrast}; background: {accent}; font-weight: bold; padding: 7px 12px;
        }}
        QPushButton#fgiPrimary:hover {{ background: {"#b7d5ea" if dark else "#335269"}; }}
        QPushButton#fgiPrimary:pressed {{ background: {"#95b8d0" if dark else "#29465a"}; }}
        QPushButton#fgiSecondary:checked {{ background: {hover}; }}
        QPushButton:disabled, QMenu::item:disabled {{ color: {"#8699a8" if dark else "#758597"}; }}
        QLineEdit:focus, QComboBox:focus, QTreeWidget:focus, QAbstractSpinBox:focus,
        QPushButton:focus, QPushButton#fgiSecondary:focus, QCheckBox:focus {{
            background: {"#3e566a" if dark else "#d8e7f2"}; color: {ink};
        }}
        QPushButton#fgiPrimary:focus {{ background: {"#c3dfef" if dark else "#294d67"}; }}
        QWidget#fgiFooter {{ background: {base}; border: none; }}
        QWidget#fgiSection {{ background: transparent; border: none; }}
    """
