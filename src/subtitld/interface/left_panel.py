from PySide6.QtWidgets import QVBoxLayout, QWidget, QHBoxLayout, QScrollArea, QStackedWidget, QPushButton, QSizePolicy, QGraphicsOpacityEffect
from PySide6.QtCore import QPropertyAnimation, QEasingCurve, QTimer, Qt

from subtitld.interface import theme
from subtitld.modules import session

from subtitld.interface import left_panel_subtitleslist
from subtitld.interface import left_panel_plaintext
from subtitld.interface import left_panel_vtimeline
from subtitld.interface import left_panel_metadata
from subtitld.interface import left_panel_videoproperties
from subtitld.interface import left_panel_audio
from subtitld.interface import left_panel_speakers
from subtitld.interface import left_panel_dubbing
from subtitld.interface import left_panel_qualitycheck
from subtitld.interface import left_panel_review
from subtitld.interface import left_panel_glossary
from subtitld.interface import left_panel_global
from subtitld.interface import left_panel_interface
from subtitld.interface import left_panel_keyboard
from subtitld.interface import left_panel_import
from subtitld.interface import left_panel_translation
from subtitld.interface import left_panel_autosave
from subtitld.interface import left_panel_subtitldcc
from subtitld.interface import utils
from subtitld.interface.translation import _


class left_panel(QWidget):
    def __init__(self, parent=None, tab_name=None, update_callback=None, translate_callback=None):
        super().__init__(parent)
        self.setObjectName('left_panel')

        self.setObjectName(f'left_panel_{tab_name}')
        self.setProperty('tab_name', tab_name)
        self.setProperty('class', 'transparent_panel')
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(10, 10, 10, 10)

        self.update = update_callback
        self.translate = translate_callback

        add_panel(self)


class navigation_button(QPushButton):
    def __init__(self, tab_name):
        super().__init__()
        self.tab_name = tab_name
        self.setProperty('class', 'navigation_button')
        self.setCheckable(True)
        self.setSizePolicy(QSizePolicy(QSizePolicy.Minimum, QSizePolicy.Maximum))
        self.setIcon(theme.icon(f'left_panel_{tab_name}.svg'))
        self.setToolTip(_(f'left_panel.tab_{tab_name}'))
    
    def mousePressEvent(self, e):
        show_panel(self.window(), self.tab_name, clicked=self)
        return super().mousePressEvent(e)


def show_panel(window, tab_name, clicked=None):
    """Bring the left panel `tab_name` up, as its navigation button does.
    `clicked`, the button being pressed, checks itself; any other way in,
    the panel's button is checked here."""
    stacked_tabs = window.findChild(QStackedWidget, 'left_panel_stackedwidgets')
    if stacked_tabs:
        tab = stacked_tabs.findChild(QWidget, f'left_panel_{tab_name}')
        if tab:
            stacked_tabs.setCurrentWidget(tab)
    for button in window.findChildren(navigation_button):
        if button is clicked:
            continue
        button.setChecked(clicked is None and button.tab_name == tab_name)
    update(window)


def load(self):
    self.left_panel_container = QWidget()
    self.left_panel_container.setLayout(QVBoxLayout())
    self.left_panel_container.layout().setContentsMargins(0, 0, 0, 0)

    self.left_panel = QWidget(self.left_panel_container)
    self.left_panel.setLayout(QHBoxLayout())
    self.left_panel.layout().setContentsMargins(0, self.titleBar.height() - 1, 0, 0)
    self.left_panel.layout().setSpacing(0)
    self.left_panel.opacity = QGraphicsOpacityEffect()
    self.left_panel.opacity.setOpacity(0)
    self.left_panel.setGraphicsEffect(self.left_panel.opacity)
    self.left_panel.animation = QPropertyAnimation(self.left_panel, b'pos')
    self.left_panel.animation.setEasingCurve(QEasingCurve.OutCubic)
    self.left_panel_container.layout().addWidget(self.left_panel)
    # self.left_panel.hide()

    self.main_horizontal_splitter.addWidget(self.left_panel_container)

    navigation_scroll = QScrollArea()
    navigation_scroll.setViewportMargins(0, 0, 0, 0)
    navigation_scroll.setWidgetResizable(True)
    navigation_scroll.setFixedWidth(50)
    navigation_scroll.setFrameShape(QScrollArea.NoFrame)
    navigation_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    navigation_scroll.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))

    self.left_panel_navigation = QWidget(self)
    self.left_panel_navigation.setObjectName('left_panel_navigation')
    self.left_panel_navigation.setSizePolicy(QSizePolicy(QSizePolicy.Maximum, QSizePolicy.Minimum))
    self.left_panel_navigation.setLayout(QVBoxLayout())
    self.left_panel_navigation.layout().setContentsMargins(0, 0, 0, 0)
    self.left_panel_navigation.layout().setSpacing(0)
    self.left_panel_navigation.layout().addStretch()
    navigation_scroll.setWidget(self.left_panel_navigation)

    self.left_panel.layout().addWidget(navigation_scroll)

    self.left_panel_stackedwidgets = QStackedWidget()
    self.left_panel_stackedwidgets.setObjectName('left_panel_stackedwidgets')
    # The panel can be made as narrow as one likes: only the page shown sets a minimum (a stack is
    # otherwise as wide as its widest page, the Import page's 454px), and a page narrower than that
    # minimum scrolls sideways instead of stopping the panel.
    self.left_panel_stackedwidgets.currentChanged.connect(lambda _index: fit_shown_page(self))
    self.left_panel_pages_scroll = QScrollArea()
    self.left_panel_pages_scroll.setObjectName('left_panel_pages_scroll')
    self.left_panel_pages_scroll.setWidgetResizable(True)
    self.left_panel_pages_scroll.setFrameShape(QScrollArea.NoFrame)
    self.left_panel_pages_scroll.setWidget(self.left_panel_stackedwidgets)
    self.left_panel_pages_scroll.viewport().setAutoFillBackground(False)
    self.left_panel.layout().addWidget(self.left_panel_pages_scroll)

    left_panel_subtitleslist.load(self)
    left_panel_plaintext.load(self)
    left_panel_vtimeline.load(self)
    left_panel_metadata.load(self)
    left_panel_videoproperties.load(self)
    left_panel_audio.load(self)
    left_panel_speakers.load(self)
    left_panel_dubbing.load(self)
    left_panel_qualitycheck.load(self)
    left_panel_review.load(self)
    left_panel_glossary.load(self)
    left_panel_global.load(self)
    left_panel_interface.load(self)
    left_panel_keyboard.load(self)
    left_panel_import.load(self)
    left_panel_translation.load(self)
    left_panel_subtitldcc.load(self)
    left_panel_autosave.load(self)

    self.left_panel_navigation.layout().itemAt(0).widget().click()
    fit_shown_page(self)


def fit_shown_page(self):
    stack = self.left_panel_stackedwidgets
    for index in range(stack.count()):
        page = stack.widget(index)
        shown = page is stack.currentWidget()
        policy = QSizePolicy.Preferred if shown else QSizePolicy.Ignored
        page.setSizePolicy(policy, policy)
    stack.updateGeometry()

    
def show(self):
    # Opacity = 1 immediately — setUpdatesEnabled handles flash-hiding.
    # See preview_panel.show() for the full rationale.
    self.left_panel.opacity.setOpacity(1.0)
    # At full opacity the effect does nothing but cost: everything in the
    # panel would be drawn through it, softening the text, and an opacity
    # effect inside it (a faded speaker card) would draw nothing at all.
    self.left_panel.opacity.setEnabled(False)
    # A project was just opened: the plain-text tab drops any text it had.
    left_panel_plaintext.reset(self)
    # Settle the subtitles panel's visibility BEFORE the slide starts, so the
    # panel animates in already wearing its final configuration. This is only
    # visibility (no content work), and it happens ahead of the animation, so
    # the layout invalidation it causes cannot override the animation's
    # position the way the deferred `update()` below would.
    left_panel_subtitleslist.reconcile_visibility(self)
    utils.animate_element(self.left_panel.animation, duration=1000, effect='slide_from_left')
    # Defer subtitleslist.show() (which is `update()`) until the slide
    # finishes — its setVisible() toggles on subtitles_panel_empty_state /
    # _simplelist_qsplitter / _bottom_panel / properties_information
    # invalidate the layout chain up to left_panel_container, which then
    # re-runs setGeometry on self.left_panel and overrides the animation's
    # pos, producing the one-frame "panel at final position" flash.
    # setUpdatesEnabled(False) in productionscreen.show suppresses paint
    # but NOT layout passes, so the override happens even there.
    # Same fix pattern as preview_panel.show — see _force_resize_update.
    anim = self.left_panel.animation
    def _on_finish():
        try:
            anim.finished.disconnect(_on_finish)
        except (TypeError, RuntimeError):
            pass
        left_panel_subtitleslist.show(self)
    anim.finished.connect(_on_finish)


def hide(self):
    utils.animate_element(self.left_panel.animation, duration=200, effect='slide_to_left')


def update(self):
    self.left_panel_stackedwidgets.currentWidget().update(self)


def add_panel(widget):
    button = navigation_button(widget.property('tab_name'))
    widget.window().left_panel_navigation.layout().insertWidget(widget.window().left_panel_navigation.layout().count() - 1, button)
    widget.window().left_panel_stackedwidgets.addWidget(widget)


def translate(self):
    for widget in self.left_panel_stackedwidgets.findChildren(left_panel):
        widget.translate(self)
    for button in self.left_panel_navigation.findChildren(navigation_button):
        button.setToolTip(_(f'left_panel.tab_{button.tab_name}'))