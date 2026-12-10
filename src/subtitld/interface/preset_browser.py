"""Quality presets on subtitld.cc, in the Quality check panel (modules/quality_check/store.py).

The panel's "subtitld.cc" button opens this section under the preset picker, in the panel itself: the
public presets for the track's language, the best fitting first, by style guide, popular, new or most
liked, or by name. Each is a card drawn as a theme's is (interface/timeline_theme_browser.py): its style
guide on the slanted label, its name on the band, and, in the picture's place, the preset drawn by
Subtitld's own card (interface/quality_preset_card.py) from the whole preset subtitld.cc sends. Then the
globe to its page, the heart with its likes, the flag (while the pointer is on the card) and the corner
tab: Install, Update when subtitld.cc has a newer version, Use, or a quiet In use mark for the one the
track is checked by. Installing a preset checks the track by it; it is in the picker from then on.

The presets Subtitld comes with are on subtitld.cc too, as official ones: they are here already, so not
listed. A subtitld:// preset link (subtitldcc_open.open_link) shows that one preset in the section.

Everything from subtitld.cc comes in the background (subtitldcc_service.call), once the section is
opened; nothing but liking and reporting needs signing in.
"""

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from subtitld.interface.quality_preset_card import PresetCard
from subtitld.interface.timeline_theme_browser import ThemeBrowser, ThemeCard, failure_text, knowns, take_part
from subtitld.interface.translation import _
from subtitld.modules import subtitldcc_service as service
from subtitld.modules.quality_check import presets, store

GUIDES = ('', 'netflix', 'amazon', 'bbc', 'dcmp', 'other', 'own')
REPORT_REASONS = ('wrong', 'version', 'abuse', 'license', 'other')
LISTED = ('install', 'update', 'use', 'in_use')    # not 'builtin': Subtitld has those already
remote = {}                             # share_id -> what subtitld.cc said of it last
_presets = {}                           # (share_id, version) -> the whole preset, to draw
knowns.append(remote)


def guide_label(info):
    """A preset's style guide, for the card's slanted label: the organisation's name, or nothing for
    someone's own style."""
    guide = info.get('guide') or ''
    if guide == 'other':
        return info.get('guide_name') or ''
    return _(f'preset_store.guide_{guide}') if guide in GUIDES[1:-1] else ''


class PresetCardView(ThemeCard):
    """A preset from subtitld.cc as a card: a theme's card, with the preset drawn in its picture's place
    once subtitld.cc sent it whole (set_preset)."""

    def __init__(self, info, language, parent=None):
        super().__init__(info, parent=parent)
        self.language = language
        self.drawing = PresetCard()
        self.drawing.setAccessibleName(_('theme_store.preview_of').format(name=info['title']))
        holder = QWidget()
        holder.setLayout(QVBoxLayout())
        holder.layout().setContentsMargins(12, 10, 12, 0)
        holder.layout().addWidget(self.drawing)
        self.layout().replaceWidget(self.preview, holder)
        self.preview.setParent(None)
        self.preview.deleteLater()
        self.preview = None
        summary = info.get('summary') or {}
        self.drawing.set_rules(_summary_rules(summary), language)

    def hasHeightForWidth(self):
        return False

    def set_preset(self, preset):
        if preset:
            self.drawing.set_rules(preset.get('rules') or {}, self.language)

    def set_preview(self, pixmap):
        pass


def _summary_rules(summary):
    """Rules enough to draw a card from the list's figures alone, until the whole preset comes."""
    rules = {}
    if summary.get('cps') or summary.get('wpm'):
        rules['reading_speed'] = {'cps': summary.get('cps') or 0, 'wpm': summary.get('wpm') or 0}
    if summary.get('characters') or summary.get('width_percent'):
        rules['line_length'] = {'characters': summary.get('characters') or 0,
                                'width_percent': summary.get('width_percent') or 0}
    if summary.get('lines'):
        rules['lines'] = {'maximum': summary['lines']}
    if summary.get('min_duration') or summary.get('max_duration'):
        rules['duration'] = {'minimum': summary.get('min_duration'), 'maximum': summary.get('max_duration')}
    if summary.get('gap'):
        rules['gap'] = {'minimum': summary['gap']}
    return rules


def remote_info(info, state):
    """A card's info for a preset subtitld.cc lists."""
    return {**info, 'state': state, 'look': None, 'counterpart': None, 'mark': guide_label(info), 'slots': [],
            'options': False, 'removable': False, 'update': None}


class PresetBrowser(ThemeBrowser):
    """The presets on subtitld.cc for the track `track()` names, to install and check it by. `installed`
    after one was installed; `used` after the track is checked by another preset."""

    TEXTS = 'preset_store'
    REPORT_REASONS = REPORT_REASONS
    used = Signal()
    known = remote

    def __init__(self, track, parent=None):
        self.track = track
        self.language = presets.track_language(track())
        super().__init__(parent)
        self.setObjectName('preset_store')
        # The look's field picks the style guide here.
        self.guide = self.look
        self.guide.combobox.clear()
        for value in GUIDES:
            self.guide.combobox.addItem('', value)
        self.guide.combobox.setMinimumContentsLength(8)   # its label is longer than the look's
        self.sort.combobox.setMinimumContentsLength(8)
        # The search on a line of its own, above the guide and the order: the three side by side are
        # wider than the Quality check panel.
        self.bar.layout().removeWidget(self.search_field)
        self.head.layout().insertWidget(self.head.layout().indexOf(self.bar), self.search_field)
        self.bar.layout().setStretch(0, 1)
        self.bar.layout().setStretch(1, 1)
        self.gallery.clicked.disconnect()
        self.gallery.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(service.site_url('/themes/presets'))))
        self.translate()

    def translate(self):
        super().translate()
        self.heading.setText(_('preset_store.title'))
        if hasattr(self, 'guide'):
            self.guide.setLabel(_('preset_store.guide'))
            for index, value in enumerate(GUIDES):
                self.guide.combobox.setItemText(index, _(f'preset_store.guide_{value or "any"}'))
        self.showing_one_label.setText(_('preset_store.showing_one'))
        self.show_all.setText(_('preset_store.show_all'))

    # --- The track ------------------------------------------------------------------------------------

    def current(self):
        """The id of the preset the track is checked by."""
        return presets.selection(self.track())[0]['id']

    def track_changed(self):
        """Another track, or another preset for it: its language's presets, or the cards' marks again."""
        language = presets.track_language(self.track())
        if language != self.language:
            self.language = language
            if self.loaded and not self.share_id:
                self.reload()
                return
        self._restate()

    # --- What subtitld.cc lists ----------------------------------------------------------------------

    def reload(self):
        self.language = presets.track_language(self.track())
        self.loaded = True
        self.generation += 1
        self._clear()
        self.next_cursor = None
        self.more.hide()
        self.status.setText(_('preset_store.loading'))
        self.status.show()
        if self.share_id:
            self._call(self._one_query(self.share_id), self._one)
        else:
            self._page(None)

    def _query(self, cursor):
        language = self.language or ''
        guide = self.guide.combobox.currentData() or ''
        sort = self.sort.combobox.currentData() or 'popular'
        text = self.search.text().strip()
        return lambda: store.browse(language, guide=guide, sort=sort, q=text, cursor=cursor)

    def _one_query(self, share_id):
        return lambda: store.detail(share_id)

    def _state(self, info):
        return store.state(info, self.current())

    def _card(self, info):
        return PresetCardView(remote_info(info, self._state(info)), self.language)

    def _listed(self, answer):
        self.next_cursor = answer.get('next_cursor')
        results = answer.get('results') or []
        self._remember(results)
        self._add([info for info in results if self._state(info) in LISTED])
        self.more.setEnabled(True)
        self.more.setVisible(bool(self.next_cursor))
        self._say_if_empty()

    def _one(self, info):
        preset = info.get('preset')
        if preset:
            _presets[(info['share_id'], info['version'])] = preset
        self._remember([info])
        if self._state(info) == 'builtin':
            self.status.setText(_('preset_store.builtin').format(name=info['title']))
            self.status.show()
            return
        self._add([info])
        self.status.hide()

    def _say_if_empty(self):
        if self.cards:
            self.status.hide()
            return
        searching = self.search.text().strip() or self.guide.combobox.currentData()
        self.status.setText(_('preset_store.no_matches' if searching else 'preset_store.empty'))
        self.status.show()

    def _failed(self, error):
        self.more.setEnabled(True)
        if service.error_code(error) == 'not_found':
            self.status.setText(_('preset_store.not_found'))
        else:
            self.status.setText(_('theme_store.unreachable').format(error=failure_text(error)))
        self.status.show()

    def _add(self, infos):
        for info in infos:
            card = self._card(info)
            card.act.connect(self._act)
            self.list.addWidget(card)
            self.cards.append(card)
            key = (info['share_id'], info['version'])
            if key in _presets:
                card.set_preset(_presets[key])
            else:
                self._call(lambda share_id=info['share_id']: store.detail(share_id),
                           lambda detail, key=key: self._detail(key, detail), lambda _error: None)

    def _detail(self, key, detail):
        preset = detail.get('preset')
        if not preset:
            return
        _presets[key] = preset
        for card in self.cards:
            if (card.info['share_id'], card.info['version']) == key:
                card.set_preset(preset)

    def _restate(self):
        """The cards again, each saying what it offers now (after an install, or another choice)."""
        if not self.cards:
            return
        infos = [{k: v for k, v in card.info.items() if k != 'state'} for card in self.cards]
        self._clear()
        self._add([info for info in infos if self._state(info) in LISTED])
        self._say_if_empty()

    # --- Likes and reports: subtitld.cc's calls for presets ----------------------------------------------

    def like_calls(self):
        connection = service.client()
        return connection.like_preset, connection.unlike_preset

    def report_call(self):
        return service.client().report_preset

    # --- Installing and using -------------------------------------------------------------------------

    def _act(self, info, action):
        card = next(card for card in self.cards if card.info['share_id'] == info['share_id'])
        if action in ('like', 'report'):
            take_part(self, card, action)
        elif action == 'use':
            self._use(store.preset_id(info['share_id']))
        elif action in ('install', 'update'):
            self._install(card, info)

    def _use(self, installed):
        presets.choose(self.track(), installed)
        self.used.emit()
        self._restate()

    def _install(self, card, info):
        card.set_busy(_('theme_store.installing'))
        share_id, version = info['share_id'], info.get('version')

        def fetched(file):
            try:
                installed = store.save(*file)
            except store.StoreError as error:
                self.install_failed(card, error)
                return
            self.installed.emit()
            self._use(installed)

        self.calls.append(service.call(lambda: store.fetch(share_id, version), fetched,
                                       lambda error: self.install_failed(card, error)))

    def install_failed(self, card, error):
        if isinstance(card.main, QPushButton):
            card.main.setEnabled(True)
            card.main.setText(_(f'theme_store.action_{card.state}'))
        self.status.setText(_('preset_store.install_failed').format(error=failure_text(error)))
        self.status.show()


def open_link(window, share_id):
    """A subtitld:// preset link: that preset, in the Quality check panel's subtitld.cc section, to install
    and check the subtitles by; on the start screen, in a dialog holding the same section (installing it
    then makes it the one new projects of its language are checked by)."""
    from subtitld.interface import left_panel, subtitldcc_open
    from subtitld.interface import utils

    if subtitldcc_open.editor_shown(window) and getattr(window, 'qc_store', None) is not None:
        left_panel.show_panel(window, 'qualitycheck')
        window.qc_store_show(True)
        window.qc_store.show_theme(share_id)
        return
    dialog = utils.SimpleDialog(window, title=_('preset_store.title'))
    dialog.setMinimumSize(520, 560)
    section = PresetBrowser(lambda: presets.ORIGINAL)
    section.heading.hide()
    section.gallery.hide()
    dialog.content.layout().addWidget(section)
    dialog.content.layout().addStretch()
    dialog.accept_button.setText(_('theme_store.close'))
    dialog.reject_button.hide()
    section.show_theme(share_id)
    dialog.exec()
