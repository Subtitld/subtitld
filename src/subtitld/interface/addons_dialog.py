"""Add-ons management UI — single unified list with filter pills.

v0.4 swaps the QListWidget+selection-driven action row for a
QScrollArea-of-cards. Each card hosts its own per-row buttons (Install /
Update / Disable-Enable / Reveal / Remove) so the user no longer has to
select-then-act, and the panel can word-wrap to whatever width the host
gives it without ever needing a horizontal scrollbar.

Embed via `AddonsPanel` — a `QWidget` placed inside the Global options
left-panel tab in `left_panel_global.py`.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, QEvent, QThread, Signal, QPoint, QPointF, QRectF, QSize, QSizeF
from PySide6.QtGui import QIcon, QColor, QCursor, QPainter, QPainterPath, QLinearGradient
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QGraphicsOpacityEffect,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QDoubleSpinBox,
    QStyle,
    QStyleOptionButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from subtitld.interface import shapes
from subtitld.interface import theme
from subtitld.interface import utils
from subtitld.interface.translation import _
from subtitld.modules import addons, hardware as _hardware, session
from subtitld.modules.addons import compute as _compute
from subtitld.modules.addons import installer, languages as _languages, platforms, registry
from subtitld.modules.addons import schema as addon_schema
from subtitld.modules.addons.provider import (
    TASK_ASR_TRANSCRIBE,
    TASK_AUDIO_SEPARATE,
    TASK_MEDIA_DOWNLOAD,
    TASK_OCR_RECOGNIZE,
    TASK_TRANSLATE,
    TASK_TTS_SYNTHESIZE,
    TASK_VIDEO_PATCH,
    TASK_VIDEO_TRACK,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Worker threads
# ---------------------------------------------------------------------------
class _CatalogFetchThread(QThread):
    """Background fetch so the UI stays responsive on slow networks."""

    finished_with = Signal(object, object)  # (catalog_dict_or_None, error_or_None)

    def __init__(self, force_refresh: bool = False):
        super().__init__()
        self._force_refresh = force_refresh

    def run(self):
        try:
            catalog = installer.fetch_catalog(force_refresh=self._force_refresh)
            self.finished_with.emit(catalog, None)
        except Exception as exc:  # pragma: no cover - network paths
            # Network/HTTP errors are expected (server down, 404, no
            # connectivity) — surface them as a one-line warning, not a
            # full traceback. The UI already converts the message into a
            # friendly empty-state in `_on_catalog`.
            log.warning('addons_dialog: catalog fetch failed: %s', _short_error(exc))
            self.finished_with.emit(None, _short_error(exc))


class _InstallThread(QThread):
    """Runs `installer.download_and_install` off the GUI thread. Or, once the
    user agreed to install the system packages an add-on needs (Haiku),
    installs those with pkgman and then the zip already downloaded."""

    progress = Signal(float, str)
    done = Signal(str, str)  # (addon_id, error_msg_or_empty)

    def __init__(self, catalog_entry: dict | None = None, packages=(), zip_path=None, addon_id=''):
        super().__init__()
        self._entry = catalog_entry or {}
        self._packages = list(packages)
        self._zip_path = zip_path
        self._addon_id = addon_id or self._entry.get('id', '')
        # Set instead of an error when the add-on needs packages this
        # computer doesn't have: the dialog asks, then starts another thread.
        self.missing: installer.MissingPackagesError | None = None

    def run(self):
        try:
            if self._packages:
                self.progress.emit(0.5, '')
                platforms.install_packages(self._packages, on_line=lambda line: self.progress.emit(0.5, line))
            if self._zip_path is not None:
                addon_id = installer.install_from_zip(Path(self._zip_path), addon_id=self._addon_id or None)
            else:
                addon_id = installer.download_and_install(
                    self._entry,
                    on_progress=lambda v, msg: self.progress.emit(float(v), msg),
                )
            self.done.emit(addon_id, '')
        except installer.MissingPackagesError as exc:
            self.missing = exc
            self.done.emit(exc.addon_id, '')
        except Exception as exc:  # pragma: no cover - network paths
            log.warning('addons_dialog: install failed: %s', _short_error(exc))
            self.done.emit(self._addon_id, _short_error(exc))


class _HardwareThread(QThread):
    """Checks for graphics cards off the GUI thread: the NVIDIA driver can
    take a second to start."""

    finished_with = Signal(object)  # hardware.Hardware

    def run(self):
        self.finished_with.emit(_hardware.detect())


def _short_error(exc: BaseException) -> str:
    """Stringify a network/HTTP error in a UI-friendly way. urllib's
    HTTPError carries the URL plus a status; we keep just `<status>:
    <reason>`. Other exceptions fall back to `str(exc)`."""
    from urllib.error import HTTPError, URLError
    if isinstance(exc, HTTPError):
        return f'HTTP {exc.code}: {exc.reason}'
    if isinstance(exc, URLError):
        # URLError wraps the underlying OSError with a `reason` attribute.
        reason = getattr(exc, 'reason', exc)
        return f'{type(reason).__name__}: {reason}' if not isinstance(reason, str) else reason
    return str(exc) or type(exc).__name__


# ---------------------------------------------------------------------------
# Row model
# ---------------------------------------------------------------------------
@dataclass
class _Row:
    """One unified entry shown in the list — either purely installed,
    purely available, both, or built-in. Carries enough info to decide which
    action buttons to expose without re-querying the registry.

    `is_builtin` is set for providers that ship inside the Subtitld binary
    (Edge TTS, gTTS, the FFmpeg separator). They appear in the list so users can configure
    defaults / see capabilities, but the Install / Remove buttons are
    suppressed since their lifecycle isn't user-managed.
    """

    addon_id: str
    display_name: str
    summary: str
    license: str
    tasks: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    # What it runs on: see `addons.compute`. None when it doesn't say.
    compute: str | None = None
    accelerators: list[str] = field(default_factory=list)
    installed_manifest: dict | None = None
    catalog_entry: dict | None = None
    is_builtin: bool = False

    @property
    def is_installed(self) -> bool:
        # Built-ins count as "installed" for filter purposes — the user can
        # toggle them off / configure them just like installed add-ons.
        return self.installed_manifest is not None or self.is_builtin

    @property
    def is_available(self) -> bool:
        return self.catalog_entry is not None

    @property
    def installed_version(self) -> str | None:
        if self.installed_manifest:
            return self.installed_manifest.get('version')
        return None

    @property
    def latest_version(self) -> str | None:
        if self.catalog_entry:
            return self.catalog_entry.get('latest_version')
        return None

    @property
    def has_update(self) -> bool:
        if not (self.is_installed and self.is_available):
            return False
        installed = self.installed_version or ''
        latest = self.latest_version or ''
        return bool(installed) and bool(latest) and installed != latest


def _normalize_lang_list(raw: list | None) -> list[str]:
    """Run a raw manifest/catalog `languages` array through the BCP-47
    normalizer, dropping garbage. Order is preserved so the first declared
    language stays first when shown in tooltips."""
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for tag in raw:
        n = _languages.normalize(tag)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


# Map task IDs (the on-the-wire protocol strings) to translation keys for
# human-readable labels. Pill labels are kept terse for the filter row;
# this mapping deliberately uses a separate, more verbose set of strings
# (`task_name.*` vs `filter.task.*`) so the per-card meta line can read
# naturally — "Tasks: Text-to-speech" instead of "Tasks: TTS".
_TASK_TRANSLATION_KEYS: dict[str, str] = {
    'tts.synthesize': 'addons_dialog.task_name.tts.synthesize',
    'asr.transcribe': 'addons_dialog.task_name.asr.transcribe',
    'asr.align': 'addons_dialog.task_name.asr.align',
    'translate.text': 'addons_dialog.task_name.translate.text',
    'audio.separate': 'addons_dialog.task_name.audio.separate',
    'ocr.recognize': 'addons_dialog.task_name.ocr.recognize',
    'media.download': 'addons_dialog.task_name.media.download',
    'video.patch': 'addons_dialog.task_name.video.patch',
    'video.track': 'addons_dialog.task_name.video.track',
    'camera.record': 'addons_dialog.task_name.camera.record',
}


def _addon_localized(addon_id: str, field: str, fallback: str) -> str:
    """Look up `addons.<id>.<field>` in the locale file; fall back to the
    manifest-provided string when no translation is registered. Lets locales
    override addon display strings without forcing every manifest to ship
    its own translations."""
    if not addon_id:
        return fallback
    key = f'addons.{addon_id}.{field}'
    translated = _(key)
    if translated and translated != key:
        return translated
    return fallback


def _humanize_task(task_id: str) -> str:
    """Translate a single task id to its display label.

    Unknown task ids (third-party add-ons may declare new ones we don't
    know about) fall back to a prettified form: dots/underscores become
    spaces and the first letter is capitalised. That keeps the meta line
    readable without forcing the host to ship a translation for every
    future task type.
    """
    key = _TASK_TRANSLATION_KEYS.get(task_id)
    if key is not None:
        translated = _(key)
        # `_` returns the key itself when no translation exists.
        # In that (unexpected) case, prefer the prettified raw id over an
        # ugly dotted key in the UI.
        if translated and translated != key:
            return translated
    pretty = task_id.replace('.', ' ').replace('_', ' ').strip()
    return pretty[:1].upper() + pretty[1:] if pretty else task_id


def _humanize_tasks(tasks: list[str]) -> str:
    """Comma-join the human-readable label for each task id, dropping
    empties. Order preserved from the manifest."""
    return ', '.join(_humanize_task(t) for t in tasks if t and t != 'camera.list')


def _accelerator_name(accelerator: str) -> str:
    key = f'addons_dialog.accelerator.{accelerator}'
    translated = _(key)
    return translated if translated and translated != key else accelerator.upper()


def _accelerators_phrase(accelerators) -> str:
    """'NVIDIA GPU', 'NVIDIA GPU / Apple GPU', or just 'GPU' when the
    add-on names none."""
    if not accelerators:
        return _('addons_dialog.accelerator.any')
    return ' / '.join(_accelerator_name(acc) for acc in accelerators)


def _device_text(device: _hardware.Device) -> str:
    if device.memory_bytes:
        return _('addons_dialog.hardware.device_memory').format(
            name=device.name, memory=round(device.memory_bytes / 1024 ** 3))
    return device.name


def _compute_texts(verdict: _compute.Verdict,
                   hardware: _hardware.Hardware | None) -> tuple[str, str]:
    """(chip, tooltip) for what an add-on will run on here."""
    kind = verdict.kind
    if kind == _compute.UNCHECKED:
        kind = verdict.compute  # gpu_preferred / gpu_required: what it asks for
    if kind == _compute.USES_GPU:
        accelerator = _accelerator_name(verdict.accelerator)
        devices = (hardware.devices.get(verdict.accelerator) if hardware else ()) or ()
        device = _device_text(devices[0]) if devices else accelerator
        return (_('addons_dialog.compute.gpu').format(accelerator=accelerator),
                _('addons_dialog.compute.tooltip.gpu').format(device=device))
    accelerator = _accelerators_phrase(verdict.accelerators)
    return (_(f'addons_dialog.compute.{kind}').format(accelerator=accelerator),
            _(f'addons_dialog.compute.tooltip.{kind}').format(accelerator=accelerator))


def _hardware_text(hardware: _hardware.Hardware | None) -> str:
    """The panel's line on this computer's graphics cards."""
    if hardware is None:
        return _('addons_dialog.hardware.checking')
    found = hardware.found_devices()
    if found:
        return _('addons_dialog.hardware.found').format(
            devices=', '.join(_device_text(device) for _acc, device in found))
    if all(hardware.available(acc) is False for acc in _hardware.ACCELERATORS):
        return _('addons_dialog.hardware.none')
    return _('addons_dialog.hardware.unknown')


def _languages_from_manifest(manifest: dict) -> list[str]:
    """Resolve an installed manifest's languages, with fallback to the
    `voices[].language` / `models[].language` arrays.

    Some authored manifests (e.g. early Piper builds) declare per-voice
    languages but forget the top-level `languages` array. Without this
    fallback, any specific language filter would hide them entirely —
    which is the bug the user hit when picking pt-br made Piper vanish.

    Top-level wins if present, so authors who deliberately scope down a
    subset of voice languages still control what's advertised."""
    top = _normalize_lang_list(manifest.get('languages'))
    if top:
        return top
    derived: list[str] = []
    for key in ('voices', 'models'):
        for entry in (manifest.get(key) or []):
            if isinstance(entry, dict):
                tag = entry.get('language')
                if tag:
                    derived.append(tag)
    return _normalize_lang_list(derived)


def _build_rows(installed_manifests: list[dict], catalog: dict | None,
                builtin_providers: list | None = None) -> list[_Row]:
    """Merge installed manifests, catalog entries, and built-in providers
    into a single id-keyed sequence.

    Order: built-ins first (alphabetised), then user-installed add-ons, then
    catalog-only ones. Built-ins are pinned to the top so the user always
    sees the built-in engines (`Edge TTS`, ...) as a stable anchor regardless of how many
    add-ons they install.
    """
    by_id: dict[str, _Row] = {}

    # ---- Built-ins (synthesized from the running provider instances) ----
    for provider in builtin_providers or []:
        try:
            if not getattr(provider, 'is_builtin', False):
                continue
            pid = provider.id
        except Exception:
            continue
        by_id[pid] = _Row(
            addon_id=pid,
            display_name=getattr(provider, 'display_name', pid),
            # Built-ins don't carry a `summary` field; leave blank so the
            # card is compact. Tooltips on languages can fill the gap.
            summary='',
            license='built-in',
            tasks=list(getattr(provider, 'tasks', []) or []),
            languages=_normalize_lang_list(getattr(provider, 'languages', []) or []),
            is_builtin=True,
        )
        by_id[pid].compute, by_id[pid].accelerators = _compute.read({
            'compute': getattr(provider, 'compute', None),
            'accelerators': getattr(provider, 'accelerators', None),
        })

    for manifest in installed_manifests:
        addon_id = manifest.get('id') or ''
        if not addon_id or addon_id in by_id:
            # Don't let an installed add-on with the same id as a built-in
            # silently shadow the built-in row. (Wouldn't normally happen,
            # but the registry permits replace-by-id, so be defensive.)
            continue
        by_id[addon_id] = _Row(
            addon_id=addon_id,
            display_name=manifest.get('display_name') or addon_id,
            summary=manifest.get('summary', ''),
            license=manifest.get('license', '?'),
            tasks=list(manifest.get('tasks') or []),
            languages=_languages_from_manifest(manifest),
            installed_manifest=manifest,
        )
        by_id[addon_id].compute, by_id[addon_id].accelerators = _compute.read(manifest)

    if catalog:
        for entry in catalog.get('addons') or []:
            addon_id = entry.get('id') or ''
            if not addon_id:
                continue
            # Only what this Subtitld can run: an add-on for a task it has no
            # provider for, or whose every release needs a newer Subtitld, is
            # not offered (an installed one keeps its row, with no update).
            entry = installer.compatible_entry(entry)
            if entry is None:
                continue
            existing = by_id.get(addon_id)
            if existing is None:
                by_id[addon_id] = _Row(
                    addon_id=addon_id,
                    display_name=entry.get('display_name') or addon_id,
                    summary=entry.get('summary', ''),
                    license=entry.get('license', '?'),
                    tasks=list(entry.get('tasks') or []),
                    languages=_normalize_lang_list(entry.get('languages')),
                    catalog_entry=entry,
                )
                by_id[addon_id].compute, by_id[addon_id].accelerators = _compute.read(entry)
            else:
                existing.catalog_entry = entry
                # Catalog summary tends to be richer than manifest's; prefer it.
                if entry.get('summary'):
                    existing.summary = entry['summary']
                # Catalog languages override manifest ones if the manifest
                # didn't declare any (built-ins always have their own).
                if not existing.languages and not existing.is_builtin:
                    existing.languages = _normalize_lang_list(entry.get('languages'))
                # Same for what it runs on: an add-on released before the
                # field existed still gets the catalog's word for it.
                if existing.compute is None and not existing.is_builtin:
                    existing.compute, existing.accelerators = _compute.read(entry)

    builtin_rows = sorted(
        (r for r in by_id.values() if r.is_builtin),
        key=lambda r: r.display_name.lower(),
    )
    installed_rows = sorted(
        (r for r in by_id.values() if r.is_installed and not r.is_builtin),
        key=lambda r: r.display_name.lower(),
    )
    available_only = sorted(
        (r for r in by_id.values() if not r.is_installed),
        key=lambda r: r.display_name.lower(),
    )
    return builtin_rows + installed_rows + available_only


# ---------------------------------------------------------------------------
# Card widget — one rendered row, with its own action buttons inline
# ---------------------------------------------------------------------------
# What each task is called on a card's label, and its icon there.
_TASK_LABELS: dict[str, tuple[str, str]] = {
    'tts.synthesize': ('addons_dialog.filter.task.tts', 'addon_task_tts.svg'),
    'asr.transcribe': ('addons_dialog.filter.task.asr', 'addon_task_asr.svg'),
    'asr.align': ('addons_dialog.filter.task.asr', 'addon_task_asr.svg'),
    'translate.text': ('addons_dialog.filter.task.translate', 'addon_task_translate.svg'),
    'audio.separate': ('addons_dialog.filter.task.separation', 'addon_task_separation.svg'),
    'ocr.recognize': ('addons_dialog.filter.task.ocr', 'addon_task_ocr.svg'),
    'media.download': ('addons_dialog.filter.task.web', 'addon_task_web.svg'),
    'video.track': ('addons_dialog.filter.task.track', 'addon_task_track.svg'),
    'video.patch': ('addons_dialog.filter.task.effects', 'addon_task_effects.svg'),
    'camera.record': ('addons_dialog.filter.task.camera', 'addon_task_camera.svg'),
}


def _graphic(name: str) -> QIcon:
    return theme.icon(name)


class _IconLabel(QLabel):
    """A label with graphics/`name` painted in it, in the look current when painted."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icon = None

    def set_icon(self, name: str, size: int) -> None:
        self._icon = theme.icon(name)
        self.setFixedSize(size, size)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._icon is not None:
            painter = QPainter(self)
            self._icon.paint(painter, self.rect())
            painter.end()


class _VersionLabel(QLabel):
    """The add-on's version, and the one an update brings in the update green."""

    def __init__(self, version: str, update: str | None = None):
        super().__init__()
        self._version, self._update = version, update
        self._show()
        if update:
            theme.notifier.changed.connect(self._show)

    def _show(self, *_args):
        text = f'v{self._version}'
        if self._update:
            text += f' <span style="color:{theme.css("#9fd3ac")}">→ {self._update}</span>'
        self.setText(text)


class _Switch(QAbstractButton):
    """On and off, as a small painted switch."""
    ON = QColor('#5f9e6e')
    OFF = QColor('#4a5d6c')

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(32, 18)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.color(self.ON if self.isChecked() else self.OFF))
        painter.drawRoundedRect(QRectF(0, 0, 32, 18), 9, 9)
        painter.setBrush(theme.surface(QColor('#f0f6fa') if self.isEnabled() else QColor('#9aabb8')))
        painter.drawEllipse(QRectF(16 if self.isChecked() else 2, 2, 14, 14))


class _ElidedLabel(QLabel):
    """A one-line label that gives up width before the panel does: short
    of room, its text ends in "…" and the whole of it is the tooltip. A
    plain label is never narrower than its text, so a long name or licence
    kept a card, and the list, wider than the panel."""

    def __init__(self, text='', least=24, parent=None):
        super().__init__(text, parent)
        self._full = text
        self._least = least                     # it gives up width down to this (or its whole text, if shorter)
        self._own_tooltip = ''

    def setToolTip(self, text):
        self._own_tooltip = text
        super().setToolTip(text)

    def sizeHint(self):
        hint = super().sizeHint()
        metrics = self.fontMetrics()
        hint.setWidth(hint.width() + metrics.horizontalAdvance(self._full) - metrics.horizontalAdvance(self.text()))
        return hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self._least), hint.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, self.contentsRect().width())
        if shown != self.text():
            QLabel.setText(self, shown)
        QLabel.setToolTip(self, self._own_tooltip or (self._full if shown != self._full else ''))


def _licence_short(licence: str) -> str:
    """A licence's name alone, for its tag: "Apache" for "Apache-2.0", "MIT"
    for "MIT (wrapper) + MIT (python-audio-separator) + ...". The tag's
    tooltip holds the whole of it."""
    match = re.match(r'[A-Za-z]+', licence.strip())
    return match.group(0) if match else licence


class _AddonCard(QFrame):
    """One `_Row` as a card. It paints its own face: a band along the top,
    the task on a dark label hanging from the top-left corner (75° slant,
    6px curve at its foot), and the buttons' 1px contact line under it all.
    On the band: the name, the version (and the one an update brings) and,
    once installed, the switch. Under it the summary and a tag each for what
    it runs on here and its licence. The footer is the dialogs' bar: remove,
    open folder and update as icons on the right, in that order, then the main
    action on a light slanted tab in the corner (Configure, or
    Install for one not installed).

    Buttons emit signals carrying the `_Row`. The card is rebuilt from
    scratch on every state change (install, enable/disable, etc.).
    """

    install_clicked = Signal(object)  # _Row
    update_clicked = Signal(object)
    toggle_clicked = Signal(object)
    reveal_clicked = Signal(object)
    remove_clicked = Signal(object)
    configure_clicked = Signal(object)

    RADIUS = 4
    BAND = 30                          # the band's height, the footer tab's
    LABEL = 27                         # the task label's: it stops 3px short of the band's foot
    COLOURS = {                        # card, band
        'installed': ('#33475a', '#3f566a'),
        'available': ('#2c3d4b', '#36495a'),
    }
    LABEL_TOP, LABEL_BOTTOM = QColor('#25343f'), QColor('#1c2831')

    def __init__(
        self,
        row: _Row,
        install_target_id: str | None = None,
        hardware: _hardware.Hardware | None = None,
        parent=None,
    ):
        """`install_target_id` is whichever add-on the panel is currently
        installing (or `None` when nothing is in flight): its install and
        update buttons are disabled meanwhile, and the card being installed
        shows its inline `progress_bar`. `hardware` is what this computer was
        found to have (None until checked), for the tag on what the add-on
        runs on here."""
        super().__init__(parent)
        self.row = row
        self.setProperty('class', 'addon_card')
        # as tall as its words need at the width it is given (height for width). Not Fixed: that pins the
        # height to the size hint of the width it had before, so a resize cut the text or left a gap
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._kind = 'installed' if row.is_installed else 'available'

        any_install_in_progress = install_target_id is not None
        is_install_target = install_target_id == row.addon_id

        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 1)            # the contact line's row
        outer.setSpacing(0)
        self.setLayout(outer)

        # --- The band: the task label, the name, the version, the switch ---
        band = QWidget()
        band.setFixedHeight(self.BAND)
        band.setLayout(QHBoxLayout())
        band.layout().setContentsMargins(9, 0, 12, 0)
        band.layout().setSpacing(0)
        self._task_icon = _IconLabel()
        self._task_icon.setProperty('class', 'addon_card_task_icon')
        self._task_text = QLabel()
        self._task_text.setProperty('class', 'addon_card_task')
        task = next((t for t in row.tasks if t in _TASK_LABELS), None)
        if task is not None:
            key, icon = _TASK_LABELS[task]
            self._task_icon.set_icon(icon, 14)
            self._task_text.setText(_(key))
        elif row.tasks:
            self._task_text.setText(_humanize_task(row.tasks[0]))
        for piece in (self._task_icon, self._task_text):
            piece.setContentsMargins(0, 0, 0, self.BAND - self.LABEL)    # centred on the label, not the band
        band.layout().addWidget(self._task_icon)
        band.layout().addSpacing(6)
        band.layout().addWidget(self._task_text)
        band.layout().addSpacing(24)                    # the label's padding and its slant

        name = _addon_localized(row.addon_id, 'display_name', row.display_name)
        main, aside = name, ''
        if name.endswith(')') and ' (' in name:
            main, aside = name[:-1].split(' (', 1)
        title = _ElidedLabel(main, least=60)           # the aside gives way first
        title.setProperty('class', 'addon_card_title')
        band.layout().addWidget(title)
        if aside:
            note = _ElidedLabel(aside)
            note.setProperty('class', 'addon_card_aside')
            # it takes the room left after the name, so it gives way first
            note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            band.layout().addSpacing(6)
            band.layout().addWidget(note, 1)
        else:
            band.layout().addStretch()

        if not row.is_builtin:
            version = None
            if row.is_installed and row.installed_version:
                version = _VersionLabel(row.installed_version, row.latest_version if row.has_update else None)
            elif row.latest_version:
                version = _VersionLabel(row.latest_version)
            if version is not None:
                version.setProperty('class', 'addon_card_version')
                band.layout().addWidget(version)
        if row.is_installed:
            switch = _Switch()
            switch.setChecked(registry.is_enabled(row.addon_id))
            switch.setToolTip(_('addons_dialog.actions.disable') if switch.isChecked()
                              else _('addons_dialog.actions.enable'))
            switch.setAccessibleName(switch.toolTip())
            switch.clicked.connect(lambda: self.toggle_clicked.emit(row))
            band.layout().addSpacing(10)
            band.layout().addWidget(switch)
        outer.addWidget(band)

        # --- The summary and the tags ------------------------------------
        body = QWidget()
        body.setLayout(QVBoxLayout())
        body.layout().setContentsMargins(14, 13, 14, 10)
        body.layout().setSpacing(11)
        summary_text = _addon_localized(row.addon_id, 'summary', row.summary)
        if summary_text:
            summary = QLabel(summary_text)
            summary.setWordWrap(True)
            summary.setProperty('class', 'addon_card_summary')
            body.layout().addWidget(summary)

        # the tags go in the footer, at its left
        tags = QHBoxLayout()
        tags.setContentsMargins(0, 0, 10, 0)            # the first one meets the card's left edge
        tags.setSpacing(3)
        verdict = _compute.assess(row.compute, row.accelerators, hardware)
        if verdict is not None:
            chip_text, chip_tooltip = _compute_texts(verdict, hardware)
            chip = _ElidedLabel(chip_text, least=10_000)   # whole: the licence gives way
            chip.setToolTip(chip_tooltip)
            chip.setProperty(
                'class',
                'addon_card_compute_warning' if verdict.kind == _compute.MISSING
                else 'addon_card_compute',
            )
            chip.setAttribute(Qt.WA_StyledBackground)
            tags.addWidget(chip, 0, Qt.AlignVCenter)     # as tall as its text and padding
        if row.license and row.license not in ('', '?', 'built-in'):
            licence = _ElidedLabel(_licence_short(row.license))
            licence.setProperty('class', 'addon_card_licence')
            licence.setToolTip(_('addons_dialog.details.license').format(license=row.license))
            licence.setAttribute(Qt.WA_StyledBackground)
            tags.addWidget(licence, 0, Qt.AlignVCenter)

        # Only the card whose row is the current install target shows a
        # bar; the panel pushes its percentage through `set_progress`.
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName('addon_card_progress_bar')
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(1)
        self.progress_bar.setVisible(is_install_target)
        body.layout().addWidget(self.progress_bar)
        outer.addWidget(body)
        # Shown once in the card: before, it would be a window of its own for a moment.
        body.setVisible(bool(summary_text) or is_install_target)   # no description: the band alone

        # --- The footer: the dialogs' bar ---------------------------------
        footer = QWidget()
        footer.setFixedHeight(30)
        footer.setLayout(QHBoxLayout())
        footer.layout().setContentsMargins(0, 0, 0, 0)
        footer.layout().setSpacing(0)
        has_tags = tags.count() > 0
        if has_tags:
            tags.itemAt(0).widget().setProperty('flush', True)   # square where it meets the edge
        tags.addStretch()
        footer.layout().addLayout(tags, 1)              # the tags give up width before the buttons do
        removable = row.is_installed and not row.is_builtin
        # the trash and the folder show only while the pointer is over the card
        self._hover_buttons = []
        if removable:
            trash = self._icon_button('addon_card_remove.svg', _('addons_dialog.actions.remove'), self.remove_clicked)
            self._hover_buttons.append(trash)
            footer.layout().addWidget(trash, 0, Qt.AlignVCenter)
            folder = self._icon_button('addon_card_folder.svg', _('addons_dialog.actions.reveal'), self.reveal_clicked)
            self._hover_buttons.append(folder)
            footer.layout().addWidget(folder, 0, Qt.AlignVCenter)
        # last, so the hover buttons open to its left and it stays where it is
        if row.is_installed and row.has_update and not row.is_builtin:
            update = self._icon_button('addon_card_update.svg',
                                       f"{_('addons_dialog.actions.update')} ({row.latest_version})",
                                       self.update_clicked)
            update.setEnabled(not any_install_in_progress)
            footer.layout().addWidget(update, 0, Qt.AlignVCenter)
        for button in self._hover_buttons:
            button.setVisible(False)
        tab = None
        if not row.is_installed and row.is_available and not row.is_builtin:
            tab = QPushButton(_('addons_dialog.actions.install'))
            tab.setIcon(_graphic('addon_card_install.svg'))
            tab.setEnabled(not any_install_in_progress)
            tab.clicked.connect(lambda: self.install_clicked.emit(row))
        elif row.is_installed:
            # Configure: only when the manifest declares a field the user can set.
            schema = ((row.installed_manifest if not row.is_builtin else None) or {}).get('config_schema') or {}
            if _user_settable_fields(schema.get('fields')):
                tab = QPushButton(_('addons_dialog.actions.configure'))
                tab.clicked.connect(lambda: self.configure_clicked.emit(row))
        if tab is not None:
            tab.setProperty('class', 'addon_card_tab')
            tab.setFixedHeight(30)
            footer.layout().addWidget(tab)
        outer.addWidget(footer)
        # in the card first, as the body
        footer.setVisible(has_tags or footer.layout().count() > 1)

    def hasHeightForWidth(self) -> bool:
        # not without wrapping words (a built-in without a summary): the list would give it no height, only its spacing
        return self.layout().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:
        return self.layout().totalHeightForWidth(width)

    def sizeHint(self):
        hint = super().sizeHint()
        if self.width() > 0 and self.hasHeightForWidth():
            hint.setHeight(self.heightForWidth(self.width()))
        return hint

    def _icon_button(self, icon: str, text: str, signal) -> QPushButton:
        button = QPushButton()
        button.setProperty('class', 'addon_card_icon')
        button.setIcon(_graphic(icon))
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(26, 26)                     # a control's height, its 3px corners showing on hover
        button.setToolTip(text)
        button.setAccessibleName(text)
        button.clicked.connect(lambda: signal.emit(self.row))
        return button

    def enterEvent(self, event):
        super().enterEvent(event)
        for button in self._hover_buttons:
            button.setVisible(True)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        # a press can leave the pointer on a child (a menu, a tooltip): hide only once it is off the card
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        for button in self._hover_buttons:
            button.setVisible(False)

    def _label_path(self) -> QPainterPath:
        """The task label: from the card's left edge to a 75° slant, square at
        the top, a 6px curve at its foot."""
        right = self._task_text.geometry().right() + 12 if self._task_text.text() else 0
        if right <= 0:
            return QPainterPath()
        h = self.LABEL
        run = h * shapes.RUN15
        top_x = right + run / 2
        foot_x = right - run / 2
        lean = 6 * shapes.RUN15
        path = QPainterPath(QPointF(0, 0))
        path.lineTo(top_x, 0)
        path.lineTo(foot_x + lean, h - 6)
        path.quadTo(foot_x, h, foot_x - 6, h)
        path.lineTo(0, h)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        card_colour, band_colour = self.COLOURS[self._kind]
        face = QRectF(0, 0, self.width(), self.height() - 1)
        shape = QPainterPath()
        shape.addRoundedRect(face, self.RADIUS, self.RADIUS)
        # the contact line, under the card
        painter.fillPath(shape.translated(0, 1).subtracted(shape), theme.color(shapes.CONTACT))
        painter.fillPath(shape, theme.surface(card_colour))
        painter.fillPath(shape.intersected(shapes.rect_path(QRectF(0, 0, self.width(), self.BAND))), theme.surface(band_colour))
        label = self._label_path().intersected(shape)
        if not label.isEmpty():
            gradient = QLinearGradient(0, 0, 0, self.LABEL)
            gradient.setColorAt(0, theme.surface(self.LABEL_TOP))
            gradient.setColorAt(1, theme.surface(self.LABEL_BOTTOM))
            painter.fillPath(label, gradient)

    def set_progress(self, percent: int) -> None:
        """Called by the panel during the active install. Idempotent —
        flips visibility on so a card freshly created (no `install_target`
        flag) still surfaces the bar if its install starts after creation."""
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(max(0, min(100, percent)))


# ---------------------------------------------------------------------------
# Schema 'storage' redirect
# ---------------------------------------------------------------------------
# A field may declare ``'storage': 'session.CONFIG.foo.bar.baz'`` to opt
# OUT of the default per-addon-id bag (``registry.options_for(addon_id)``)
# and persist into an explicit slot under ``session.CONFIG`` instead.
#
# Real-world motivation: every Subtitld Cloud-backed add-on shares ONE
# auth credential. The cloud bills the same account no matter which
# upstream brand the user picks, so
# storing the key under each provider's per-addon bag would force the
# user to paste the same string under every provider — and would drift
# instantly the first time they updated it in one place. The schema
# redirect points all of them at one shared slot
# (``session.CONFIG.transcription.engine_options.SubtitldCloud.api_key``)
# so a key entered under one cloud add-on is read back when the user
# picks another, with no special-case code in any provider.
#
# Without the redirect being honored here, ``provider.config_schema``
# declares ``storage`` paths the renderers silently ignore — the user
# pastes a key, it lands in the wrong bucket, the provider's catalog
# refresh sees no auth, and the picker shows "no models available".
# That was the symptom that drove this code into existence.


def _resolve_storage_path(path: str) -> tuple[dict, str] | None:
    """Parse a ``'session.CONFIG.<a>.<b>.…<leaf>'`` string into
    ``(parent_dict, 'leaf_key')`` so the caller can read or write the
    leaf without further ceremony.

    Returns ``None`` for malformed paths (anything that doesn't start
    with ``session.CONFIG.`` or has nothing after the prefix) or if the
    walk hits a non-dict node along the way — callers fall back to the
    per-addon options bag in either case, which keeps a typo'd schema
    from silently dropping the user's input.

    Intermediate dicts are auto-created via ``setdefault`` so the very
    first save under a fresh CONFIG doesn't need to seed the chain.
    """
    if not isinstance(path, str) or not path.startswith('session.CONFIG.'):
        return None
    parts = path.split('.')[2:]  # drop the 'session', 'CONFIG' prefix
    # Filter empty segments — catches trailing dots
    # (``'session.CONFIG.'``) and accidental doubled separators
    # (``'session.CONFIG..api_key'``) that would otherwise land writes
    # under ``session.CONFIG['']`` and corrupt the config.
    if not parts or any(not p for p in parts):
        return None
    node = session.CONFIG
    if not isinstance(node, dict):
        return None
    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            return None
    return (node, parts[-1])


def _read_field_value(field: dict, addon_options: dict):
    """Pick the current value for a field, honoring its ``storage`` hint.

    Read order:

    1. If ``storage`` is set and resolves to an existing leaf → that.
    2. Else the per-addon-id options bag — and when this fallback fires
       AND a ``storage`` path is declared, the value is copied forward
       into the storage slot in the same call (legacy migration; see
       below).
    3. Else ``field['default']`` (may be ``None``).

    Why migrate on read, not just on next save: any user who pasted a
    key into the (broken) pre-fix flow has it sitting in the per-addon
    bag. Without the migration here, opening the picker and clicking
    Transcribe without first re-editing the key would leave the value
    where it is — visible in the UI (via the fallback) but invisible
    to ``cloud.read_api_key()`` (which reads only the storage slot).
    The provider's catalog refresh would then return "no models
    available" with a perfectly-good-looking key on screen.

    Migrating on the very first read flips that case correct without
    asking the user to re-type. We don't pop the value from the addon
    bag — preserving it costs nothing and means a downgrade to the
    pre-fix code still finds the key where it expects.
    """
    key = field['key']
    storage = field.get('storage')
    if storage:
        target = _resolve_storage_path(storage)
        if target is not None:
            parent, leaf = target
            if leaf in parent:
                return parent[leaf]
            # Storage slot is empty. If the user has a legacy value in
            # the per-addon bag (pre-fix write), migrate it forward
            # *now* so the provider's read path (which only knows about
            # the storage slot) picks it up — see docstring.
            legacy = addon_options.get(key)
            if legacy is not None:
                parent[leaf] = legacy
                return legacy
    return addon_options.get(key, field.get('default'))


def _write_field_value(field: dict, addon_options: dict, value) -> None:
    """Persist a field value, honoring its ``storage`` hint.

    Writes go to the storage path *exclusively* when one is declared
    (no shadow copy in the per-addon bag) — duplicate writes would
    drift the moment the user changed one and not the other, defeating
    the "one source of truth" intent of the redirect.
    """
    key = field['key']
    storage = field.get('storage')
    if storage:
        target = _resolve_storage_path(storage)
        if target is not None:
            parent, leaf = target
            parent[leaf] = value
            return
    addon_options[key] = value


# ---------------------------------------------------------------------------
# Config-schema renderer
# ---------------------------------------------------------------------------
# Config keys that name a SERVICE ADDRESS are infrastructure, not user
# settings, so no renderer below ever shows one. Which host an add-on talks
# to decides where the user's API key and their media are sent; a field
# inviting them to change it is a support burden at best and a way to walk
# a key off to another server at worst.
#
# Subtitld's own add-ons no longer declare one (addon-assemblyai dropped
# `base_url` in 1.0.4), but an older INSTALLED copy still does and a
# third-party manifest always could — so this is filtered at render time
# rather than trusted to every manifest. Developers pointing a build at a
# staging server use the SUBTITLD_CLOUD_BASE_URL environment variable that
# every cloud-backed add-on honours; see
# `addons/builtin/subtitld_cloud_shared.py`.
_HIDDEN_CONFIG_KEYS = frozenset({
    'base_url', 'base_uri', 'endpoint', 'cloud_endpoint', 'api_url',
    'api_base', 'api_endpoint', 'server_url',
})


def _user_settable_fields(fields):
    """The schema fields a user may see, in order. Drops service-address
    fields (see `_HIDDEN_CONFIG_KEYS`) and anything malformed."""
    return [field for field in (fields or [])
            if isinstance(field, dict) and field.get('key')
            and str(field['key']).strip().lower() not in _HIDDEN_CONFIG_KEYS]


def _number_spinbox(field: dict, current_value):
    """The input for an ``int`` / ``number`` setting: whole or decimal as the
    schema says, held to its range, showing the saved value clamped into it.

    Both types appear across the published add-ons; ``number`` used to fall
    through to a free-text box, which accepted anything (a Beam size of 8
    where the add-on allows 1-5).
    """
    integral = addon_schema.is_integral(field)
    spin = QSpinBox() if integral else QDoubleSpinBox()
    # A bound the manifest leaves out stays generous rather than capping a
    # legitimate value.
    try:
        low = float(field.get('min', -999999))
        high = float(field.get('max', 999999))
        step = float(field.get('step', 1))
    except (TypeError, ValueError):
        low, high, step = -999999.0, 999999.0, 1.0
    if integral:
        spin.setRange(int(low), int(high))
        spin.setSingleStep(max(1, int(step)))
    else:
        text = repr(step)
        spin.setDecimals(len(text.split('.')[1]) if '.' in text else 2)
        spin.setRange(low, high)
        spin.setSingleStep(step)
    value = addon_schema.coerce_number(field, current_value)
    if value is None:
        value = addon_schema.coerce_number(field, field.get('default'))
    if value is None:
        value = spin.minimum()
    spin.setValue(value)
    return spin


def _wrapping_label(text: str) -> QLabel:
    """A label that wraps, and asks for the height its wrapped text needs."""
    label = QLabel(text)
    label.setWordWrap(True)
    # A wrapped label's height depends on the width it gets; without
    # heightForWidth the layout keeps its one-line height and clips it.
    label.setMinimumWidth(1)
    policy = label.sizePolicy()
    policy.setHeightForWidth(True)
    label.setSizePolicy(policy)
    return label


class _AddonConfigDialog(utils.SimpleDialog):
    """Renders an add-on's `manifest['config_schema']['fields']` as a set
    of Qt widgets, persisting accepted values to `registry.options_for(id)`.

    Supported field types (anything else falls back to a free-form string):
      * `bool`   — QCheckBox. Truthy default → pre-checked.
      * `select` — QComboBox. `options[]` may be either plain strings or
                   `{value, label}` dicts. `default` matches against `value`.
      * `file`   — QLineEdit + Browse button. Stored as an absolute path
                   string, or an empty string if the user cleared it.
      * `string` — QLineEdit. Stored verbatim.

    The dialog reads the **live** options dict at construction time and
    snapshots current values. On accept it overwrites only the keys it
    rendered — unknown keys present in `options` are preserved untouched,
    so callers that bolt non-schema state onto the same dict (e.g. internal
    runtime cache) won't get clobbered.

    Persistence relies on `Config.save()` being called by the host on app
    close (see `__main__.py:200`). We don't force-save here — the existing
    autosave cadence is enough and avoids a surprise disk write per click.
    """

    def __init__(self, addon_id: str, manifest: dict, parent=None):
        display_name = (manifest.get('display_name') or addon_id) if manifest else addon_id
        super().__init__(
            parent,
            title=_('addons_dialog.configure.title').format(addon=display_name),
        )
        self._addon_id = addon_id
        # Each entry is `(key, getter, field)` where `getter()` returns
        # the value currently shown in the widget and `field` is the
        # original schema dict (needed at write time to re-check the
        # `storage` redirect). Stored as a list (not a dict) so multi-
        # instance keys would be possible later without breaking the
        # ordering of field rendering.
        self._readers: list[tuple[str, callable, dict]] = []

        fields = _user_settable_fields((manifest or {}).get('config_schema', {}).get('fields'))
        if not fields:
            empty = QLabel(_('addons_dialog.configure.no_fields'))
            empty.setWordWrap(True)
            self.content.layout().addWidget(empty)
            self.reject_button.setVisible(False)
            return

        # The fields sit in a scroll area: on a short screen, or at a
        # fractional display scale, the dialog may not get the height its
        # wrapped help text needs, and the rows would otherwise be squeezed
        # over one another. Sized in `showEvent`.
        self.setFixedWidth(self._WIDTH)
        self._form = QWidget()
        self._form.setObjectName('addons_config_form')
        self._form.setLayout(QVBoxLayout())
        self._form.layout().setContentsMargins(0, 0, 0, 0)
        self._form.layout().setSpacing(10)
        self._scroll = QScrollArea()
        self._scroll.setObjectName('addons_config_scroll')
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidget(self._form)
        self.content.layout().addWidget(self._scroll)

        current = dict(registry.options_for(addon_id))
        for field in fields:
            key = field.get('key')
            if not key:
                continue
            # `_read_field_value` honors the field's `storage` redirect
            # when set — without it, fields like the SubtitldCloud
            # api_key would always render empty on open even though the
            # value is sitting in its shared slot under session.CONFIG.
            self._render_field(field, _read_field_value(field, current))
            # `_render_field` appended a `(key, getter)` tuple; swap it
            # for a `(key, getter, field)` so `_on_accept` can re-check
            # the field's `storage` redirect at write time.
            last_key, last_getter = self._readers[-1]
            self._readers[-1] = (last_key, last_getter, field)

        # Replace SimpleDialog's accept handler so we persist before
        # closing. `clicked` is the only connection set in SimpleDialog;
        # disconnecting is safe.
        try:
            self.accept_button.clicked.disconnect()
        except RuntimeError:
            pass
        self.accept_button.clicked.connect(self._on_accept)

    def _render_field(self, field: dict, current_value):
        key = field['key']
        ftype = (field.get('type') or 'string').lower()
        label_text = field.get('label') or key
        help_text = field.get('help') or ''

        row = QWidget()
        row.setLayout(QVBoxLayout())
        row.layout().setContentsMargins(0, 0, 0, 0)
        row.layout().setSpacing(4)
        help_indent = 0

        if ftype == 'bool':
            cb = QCheckBox(label_text)
            cb.setChecked(bool(current_value))
            row.layout().addWidget(cb)
            # The help lines up with the box's label, not its indicator.
            opt = QStyleOptionButton()
            cb.initStyleOption(opt)
            help_indent = cb.style().subElementRect(QStyle.SE_CheckBoxContents, opt, cb).x()
            self._readers.append((key, lambda cb=cb: cb.isChecked()))
        elif ftype == 'select':
            row.layout().addWidget(_wrapping_label(label_text))
            combo = QComboBox()
            options = field.get('options') or []
            default_val = field.get('default')
            target = current_value if current_value is not None else default_val
            selected_idx = 0
            for i, opt in enumerate(options):
                if isinstance(opt, dict):
                    val = opt.get('value')
                    lbl = opt.get('label', val)
                else:
                    val = opt
                    lbl = str(opt)
                combo.addItem(str(lbl), val)
                if target is not None and val == target:
                    selected_idx = i
            if combo.count():
                combo.setCurrentIndex(selected_idx)
            row.layout().addWidget(combo)
            # `currentData()` returns whatever was stored as userData (the
            # raw `value` — string, int, bool — depending on the manifest).
            self._readers.append((key, lambda c=combo: c.currentData()))
        elif ftype in addon_schema.NUMERIC_TYPES:
            row.layout().addWidget(_wrapping_label(label_text))
            spin = _number_spinbox(field, current_value)
            row.layout().addWidget(spin)
            self._readers.append((key, lambda s=spin: s.value()))
        elif ftype == 'file':
            row.layout().addWidget(_wrapping_label(label_text))
            picker = QHBoxLayout()
            picker.setSpacing(4)
            line = QLineEdit(str(current_value) if current_value else '')
            browse = QPushButton(_('addons_dialog.configure.browse'))
            def _on_browse(line=line):
                path, _filt = QFileDialog.getOpenFileName(
                    self,
                    _('addons_dialog.configure.file_caption'),
                    line.text() or os.path.expanduser('~'),
                )
                if path:
                    line.setText(path)
            browse.clicked.connect(_on_browse)
            picker.addWidget(line, 1)
            picker.addWidget(browse)
            row.layout().addLayout(picker)
            # Empty string → store '' (not None) so the manifest can tell
            # "user cleared it" from "field has never been set". Addons
            # already treat empty string as "no value".
            self._readers.append((key, lambda l=line: l.text().strip()))
        else:
            row.layout().addWidget(_wrapping_label(label_text))
            line = QLineEdit('' if current_value is None else str(current_value))
            row.layout().addWidget(line)
            self._readers.append((key, lambda l=line: l.text()))

        if help_text:
            help_lbl = _wrapping_label(help_text)
            help_lbl.setContentsMargins(help_indent, 0, 0, 0)
            # Reuse the muted small-text styling from cards so the help
            # row reads as secondary information without needing new QSS.
            help_lbl.setProperty('class', 'addon_card_meta')
            row.layout().addWidget(help_lbl)

        self._form.layout().addWidget(row)

    _WIDTH = 460

    def showEvent(self, event):
        # Tall enough for every field at the width the dialog has, the help
        # text wrapped, but never taller than the screen: past that the
        # fields scroll.
        if hasattr(self, '_form'):
            margins = self.content.layout().contentsMargins()
            # The 1px inset row each side of the content (`build_dialog_chrome`).
            width = self._WIDTH - 2 - margins.left() - margins.right()
            self._form.layout().activate()
            needed = self._form.layout().totalHeightForWidth(width)
            screen = self.screen() or QApplication.primaryScreen()
            chrome = self.sizeHint().height() - self._scroll.sizeHint().height()
            room = screen.availableGeometry().height() - 80 - chrome if screen else needed
            if needed > room:
                # The scroll bar shows: keep the text clear of it.
                gap = self._scroll.verticalScrollBar().sizeHint().width() + 6
                self._form.layout().setContentsMargins(0, 0, gap, 0)
                needed = self._form.layout().totalHeightForWidth(width)
            self._scroll.setMinimumHeight(max(80, min(needed, room)))
            self.adjustSize()
        return super().showEvent(event)

    def _on_accept(self):
        # `options_for` returns the live dict — mutate in place so any
        # other references already handed out stay current. Fields with
        # a `storage` redirect bypass this dict entirely (see
        # `_write_field_value`); the redirect targets a shared slot
        # under `session.CONFIG` directly.
        options = registry.options_for(self._addon_id)
        for key, getter, field in self._readers:
            try:
                _write_field_value(field, options, getter())
            except Exception:
                log.exception('addons_dialog: failed to read config field %s', key)
        self.accept()


class AddonConfigInlineWidget(QWidget):
    """Schema-driven options renderer for embedding INSIDE other panels.

    Same field-type vocabulary as :class:`_AddonConfigDialog`
    (``bool`` / ``select`` / ``int`` / ``file`` / ``string``), but with two
    behavioral differences that make it suitable for an always-visible
    options strip rather than a modal config dialog:

    1. **Auto-save on every change.** Each widget's change signal writes
       straight into ``registry.options_for(addon_id)`` — no Accept/Cancel.
       This is what callers like the transcription panel want: the user
       changes the model picker, the next ``transcribe()`` call already
       sees it. No surprise stale values.
    2. **No window chrome.** Pure ``QWidget`` so the caller decides where
       it lives in its own layout.

    Unknown keys present in the registry options dict are left untouched,
    matching the dialog's behavior — useful for callers that bolt non-
    schema runtime state onto the same dict (e.g. internal caches).

    The widget reacts to ``provider``'s definition shape too: it accepts
    either an already-extracted ``fields`` list or a full
    ``config_schema`` dict via :meth:`for_provider`, so it's resilient to
    whichever shape the calling site has on hand.
    """

    def __init__(self, addon_id: str, fields: list, parent=None):
        super().__init__(parent)
        self._addon_id = addon_id
        # Snapshot the live registry dict — we mutate this in place, so any
        # other reference (e.g. the provider's own getters) sees changes
        # instantly without a save round-trip.
        self._options = registry.options_for(addon_id)
        # Index by key so `_store` can look the field's schema dict up
        # at write time (it needs the `storage` redirect, if any). The
        # change-signal lambdas only carry the key around — threading
        # the full dict through every lambda capture would be noisier
        # than this one-line index.
        self._fields_by_key: dict[str, dict] = {}

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.setLayout(layout)

        rendered = 0
        for field in _user_settable_fields(fields):
            # Secrets (API keys, tokens) are NOT exposed in the always-visible
            # inline strip (e.g. the transcription engine config) — they're set
            # in the add-ons Configure dialog. Keeps the Subtitld Cloud key off
            # the panel.
            if str(field.get('type', '')).lower() in ('password', 'secret'):
                continue
            self._fields_by_key[field['key']] = field
            self._render_field(field)
            rendered += 1
        # If nothing rendered (provider has no schema, or every field was
        # malformed) collapse to zero height so the caller's layout stays
        # clean. We don't add a placeholder — the calling panel usually
        # already says "no options".
        if rendered == 0:
            self.setVisible(False)

    @classmethod
    def for_provider(cls, provider, parent=None):
        """Convenience: build from a provider that exposes ``config_schema``
        and ``id``. Returns ``None`` if the provider has no schema or no
        usable fields — caller decides whether to add anything to the
        layout. Saves every call site from doing the same None-checks."""
        schema = getattr(provider, 'config_schema', None) or {}
        fields = _user_settable_fields(schema.get('fields')) if isinstance(schema, dict) else []
        if not fields:
            return None
        return cls(getattr(provider, 'id', ''), fields, parent=parent)

    # ------------------------------------------------------------------
    # Field rendering. Mirrors `_AddonConfigDialog._render_field` but
    # wires `.connect` to a setter instead of stashing a getter for
    # later. The two could be unified later if the divergence ever feels
    # like a maintenance burden; for now duplication keeps each call
    # site easy to reason about in isolation.
    # ------------------------------------------------------------------
    def _render_field(self, field: dict) -> None:
        key = field['key']
        ftype = (field.get('type') or 'string').lower()
        label_text = field.get('label') or key
        help_text = field.get('help') or ''
        # Honor `storage` redirects so a field pointed at a shared slot
        # (e.g. SubtitldCloud's api_key) shows the value entered under
        # ANY other provider sharing that slot. Without this, picking
        # one cloud add-on after entering the key under another would
        # render the field empty even though auth is configured.
        current_value = _read_field_value(field, self._options)

        row = QWidget()
        row.setLayout(QVBoxLayout())
        row.layout().setContentsMargins(0, 0, 0, 0)
        row.layout().setSpacing(2)

        if ftype == 'bool':
            cb = QCheckBox(label_text)
            cb.setChecked(bool(current_value))
            cb.toggled.connect(lambda checked, k=key: self._store(k, bool(checked)))
            row.layout().addWidget(cb)
        elif ftype == 'select':
            row.layout().addWidget(QLabel(label_text))
            combo = QComboBox()
            options = field.get('options') or []
            default_val = field.get('default')
            target = current_value if current_value is not None else default_val
            selected_idx = 0
            for i, opt in enumerate(options):
                if isinstance(opt, dict):
                    val = opt.get('value')
                    lbl = opt.get('label', val)
                else:
                    val = opt
                    lbl = str(opt)
                combo.addItem(str(lbl), val)
                if target is not None and val == target:
                    selected_idx = i
            if combo.count():
                combo.setCurrentIndex(selected_idx)
            combo.currentIndexChanged.connect(
                lambda _i, c=combo, k=key: self._store(k, c.currentData())
            )
            row.layout().addWidget(combo)
        elif ftype in addon_schema.NUMERIC_TYPES:
            row.layout().addWidget(QLabel(label_text))
            spin = _number_spinbox(field, current_value)
            spin.valueChanged.connect(lambda v, k=key: self._store(k, v))
            row.layout().addWidget(spin)
        elif ftype == 'file':
            row.layout().addWidget(QLabel(label_text))
            picker = QHBoxLayout()
            picker.setSpacing(4)
            line = QLineEdit(str(current_value) if current_value else '')
            browse = QPushButton(_('addons_dialog.configure.browse'))

            def _on_browse(_checked=False, line=line, k=key):
                # Note: the outer ``_`` translation function must not be
                # shadowed by the slot's `_checked` placeholder above.
                path, _filt = QFileDialog.getOpenFileName(
                    self,
                    _('addons_dialog.configure.file_caption'),
                    line.text() or os.path.expanduser('~'),
                )
                if path:
                    line.setText(path)
                    self._store(k, path)

            browse.clicked.connect(_on_browse)
            line.editingFinished.connect(lambda l=line, k=key: self._store(k, l.text().strip()))
            picker.addWidget(line, 1)
            picker.addWidget(browse)
            row.layout().addLayout(picker)
        else:  # 'string' or unknown → free-form text
            row.layout().addWidget(QLabel(label_text))
            line = QLineEdit('' if current_value is None else str(current_value))
            # editingFinished avoids per-keystroke disk churn; the value
            # commits when focus leaves the field (or on Enter).
            line.editingFinished.connect(lambda l=line, k=key: self._store(k, l.text()))
            row.layout().addWidget(line)

        if help_text:
            help_lbl = QLabel(help_text)
            help_lbl.setWordWrap(True)
            help_lbl.setProperty('class', 'addon_card_meta')
            row.layout().addWidget(help_lbl)

        self.layout().addWidget(row)

    def _store(self, key: str, value) -> None:
        """Write a single field value, honoring the schema's `storage`
        redirect when set (see `_write_field_value` above)."""
        field = self._fields_by_key.get(key) or {'key': key}
        try:
            _write_field_value(field, self._options, value)
        except Exception:
            log.exception(
                'addons_dialog: failed to persist inline config field %s for %s',
                key, self._addon_id,
            )


# ---------------------------------------------------------------------------
# Embeddable panel
# ---------------------------------------------------------------------------
class _LaidOutButton(QPushButton):
    """A button whose face is the labels in its layout: as wide as they are."""

    def sizeHint(self):
        return self.layout().sizeHint() if self.layout() is not None else super().sizeHint()

    def minimumSizeHint(self):
        return self.sizeHint()


class _StateSegment(_LaidOutButton):
    """One tab of the state strip: its name and, quieter, how many
    add-ons it holds under the other filters. Unless chosen, its words
    are half faded (more opaque under the pointer).

    Short of room (`_StateRow`), it first gives up some of its padding,
    then its count, which its tooltip then says."""

    PADDING = (8, 4, 4)                 # each side, at each step of giving way

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(8, 0, 8, 0)
        self.compact = 0
        self.layout().setSpacing(4)
        self.name = QLabel()
        self.name.setObjectName('addons_state_name')
        self.count = QLabel()
        self.count.setObjectName('addons_state_count')
        for label in (self.name, self.count):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            label.setGraphicsEffect(QGraphicsOpacityEffect(label))
            self.layout().addWidget(label)
        self.setFixedHeight(23)
        self.toggled.connect(lambda _checked: self._fade())
        self._fade()

    def set_compact(self, step):
        """0: all of it; 1: less padding; 2: no count either."""
        self.compact = step
        padding = self.PADDING[step]
        self.layout().setContentsMargins(padding, 0, padding, 0)
        self.count.setVisible(step < 2)
        self._tip()
        self.updateGeometry()

    def _tip(self):
        self.setToolTip(f'{self.name.text()} ({self.count.text()})' if self.compact >= 2 else '')

    def least_width(self):
        """Its width when it has given way as far as it goes."""
        return self.name.sizeHint().width() + 2 * self.PADDING[-1]

    def _fade(self):
        opacity = 1.0 if self.isChecked() else (.75 if self.underMouse() else .5)
        for label in (self.name, self.count):
            label.graphicsEffect().setOpacity(opacity)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._fade()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._fade()


class _StateRow(QWidget):
    """The state strip's row, with the header's icons at its right end. It
    never asks the panel for more than its segments need once they have
    given way (`_StateSegment.set_compact`), and gives them back their room
    as soon as it has it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.segments = []
        self._fitting = False

    def _needs(self, segments_width):
        """The row's width with the segments `segments_width` wide."""
        margins = self.layout().contentsMargins()
        strip = self.segments[0].parentWidget()
        others = sum(self.layout().itemAt(i).sizeHint().width() for i in range(self.layout().count())
                     if self.layout().itemAt(i).widget() not in (None, strip))
        return margins.left() + margins.right() + others + segments_width

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if not self.segments:
            return hint
        return QSize(self._needs(sum(segment.least_width() for segment in self.segments)), hint.height())

    def fit(self):
        """The least giving way that lets every segment show whole."""
        if self._fitting or not self.segments:
            return
        self._fitting = True
        try:
            for step in range(len(_StateSegment.PADDING)):
                for segment in self.segments:
                    segment.set_compact(step)
                if self._needs(sum(segment.sizeHint().width() for segment in self.segments)) <= self.width():
                    break
        finally:
            self._fitting = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


class _AddonsHeader(QWidget):
    """The panel's header: a shade darker than whatever the panel stands
    on, and a faint shadow rising from its foot through the tabs' row,
    both painted around the chosen tab, which so shows the panel's own
    background and opens into the list below, whatever that background
    is."""
    SHADE = QColor(0, 0, 0, 38)
    SHADOW = QColor(0, 0, 0, 34)
    RADIUS = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tabs = []
        self.tabs_row = None

    def _hole(self):
        tab = next((t for t in self.tabs if t.isChecked() and t.isVisible()), None)
        path = QPainterPath()
        if tab is None:
            return path
        rect = QRectF(tab.mapTo(self, QPoint(0, 0)), QSizeF(tab.size()))
        path.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        foot = QPainterPath()
        foot.addRect(rect.adjusted(0, self.RADIUS, 0, 0))
        return path.united(foot)                        # rounded on top only

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # everything but the chosen tab: the tab's outline inside the header's, filled odd-even
        around = QPainterPath()
        around.setFillRule(Qt.OddEvenFill)
        around.addRect(QRectF(self.rect()))
        around.addPath(self._hole())
        painter.setClipPath(around)
        painter.fillRect(self.rect(), theme.surface(self.SHADE))
        if self.tabs_row is not None and self.tabs_row.isVisible():
            row = QRectF(self.tabs_row.geometry())
            shadow = QLinearGradient(0, row.center().y(), 0, row.bottom() + 1)
            shadow.setColorAt(0, QColor(0, 0, 0, 0))
            shadow.setColorAt(1, theme.surface(self.SHADOW))
            painter.fillRect(row, shadow)


class _FadedIconButton(QPushButton):
    """An icon in the header's corner: half faded, like the tabs beside it
    that are not chosen (more opaque under the pointer)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setGraphicsEffect(QGraphicsOpacityEffect(self))
        self._fade()

    def _fade(self):
        self.graphicsEffect().setOpacity(.75 if self.underMouse() else .5)

    def enterEvent(self, event):
        super().enterEvent(event)
        self._fade()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._fade()


class _FiltersPopover(QFrame):
    """What the Filters button opens: the task, the language and the
    hardware, as labelled fields."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName('addons_filters_popover')
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        frame = QFrame()
        frame.setObjectName('addons_filters_popover_frame')
        frame.setAttribute(Qt.WA_StyledBackground)
        frame.setLayout(QVBoxLayout())
        frame.layout().setContentsMargins(10, 10, 10, 10)
        frame.layout().setSpacing(8)
        self.layout().addWidget(frame)
        self.task = utils.LabeledComboBox()
        self.language = utils.LabeledComboBox()
        self.hardware = utils.LabeledComboBox()
        for field_widget in (self.task, self.language, self.hardware):
            frame.layout().addWidget(field_widget)
        self.setFixedWidth(320)


class AddonsPanel(QWidget):
    """Single-list add-ons manager. Search, a Filters popover (task, language, hardware) and the state strip
    on top, scrollable list of cards in the middle, install-from-file +
    refresh + progress at the bottom."""

    # Install-state filter values
    _STATE_ALL = 'all'
    _STATE_INSTALLED = 'installed'
    _STATE_AVAILABLE = 'available'
    _STATE_UPDATES = 'updates'

    # Task-type filter values (None means "any task")
    _TASK_ANY = None

    # Language filter sentinel: empty string means "any language" (the
    # combobox stores the BCP-47 tag in `userData`).
    _LANG_ANY = ''

    # Hardware filter values
    _HARDWARE_ANY = 'any'
    _HARDWARE_HERE = 'here'

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty('class', 'transparent_panel')
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(0)

        # The header: the search, the filters and the state strip, edge to edge and always in view above the list.
        # The search and the Filters tab run along its top edge, the state tabs stand on its bottom one, the chosen
        # filters' tags between them.
        self._header = _AddonsHeader()
        self._header.setObjectName('addons_header')
        self._header.setLayout(QVBoxLayout())
        self._header.layout().setContentsMargins(0, 0, 0, 0)
        self._header.layout().setSpacing(8)
        self.layout().addWidget(self._header)

        self._state_filter = self._STATE_ALL
        self._task_filter = self._TASK_ANY
        self._language_filter = self._LANG_ANY
        self._hardware_filter = self._HARDWARE_ANY
        self._search_text = ''

        # --- Search, and the Filters button that opens the rest ---------
        search_row = QHBoxLayout()
        search_row.setSpacing(0)                        # one group: the field and the button meet
        self._search = QLineEdit()
        self._search.setObjectName('addons_search')
        self._search.setClearButtonEnabled(True)
        self._search.addAction(theme.icon('addons_search.svg'), QLineEdit.LeadingPosition)
        self._search.textChanged.connect(self._on_search_changed)
        search_row.addWidget(self._search, 1, Qt.AlignTop)

        self._filters_button = _LaidOutButton()
        self._filters_button.setObjectName('addons_filters_button')
        self._filters_button.setLayout(QHBoxLayout())
        self._filters_button.layout().setContentsMargins(21, 0, 12, 1)     # the slant, and the contact line
        self._filters_button.layout().setSpacing(6)
        filters_icon = _IconLabel()
        filters_icon.set_icon('addons_filters.svg', 14)
        self._filters_text = QLabel()
        self._filters_text.setObjectName('addons_filters_text')
        self._filters_count = QLabel()
        self._filters_count.setObjectName('addons_filters_count')
        for label in (filters_icon, self._filters_text, self._filters_count):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._filters_button.layout().addWidget(label)
        self._filters_button.setFixedHeight(34)
        self._filters_button.clicked.connect(self._open_filters)
        search_row.addWidget(self._filters_button)
        self._header.layout().addLayout(search_row)

        # The task, the language and the hardware live in the popover. The
        # fields' combo boxes keep the names the rest of the panel uses.
        self._filters_popover = _FiltersPopover(self)
        self._task_combo = self._filters_popover.task.combobox
        for value in (self._TASK_ANY, TASK_TTS_SYNTHESIZE, TASK_ASR_TRANSCRIBE, TASK_AUDIO_SEPARATE, TASK_TRANSLATE,
                      TASK_OCR_RECOGNIZE, TASK_MEDIA_DOWNLOAD, TASK_VIDEO_TRACK, TASK_VIDEO_PATCH):
            self._task_combo.addItem('', value)
        self._task_combo.currentIndexChanged.connect(self._on_task_changed)
        # `userData` is the canonical lowercased tag we match against.
        self._language_combo = self._filters_popover.language.combobox
        self._language_combo.currentIndexChanged.connect(self._on_language_changed)
        # "Runs on this computer" hides only the add-ons that need a
        # graphics card this computer was found not to have.
        self._hardware_combo = self._filters_popover.hardware.combobox
        self._hardware_combo.addItem('', self._HARDWARE_ANY)
        self._hardware_combo.addItem('', self._HARDWARE_HERE)
        self._hardware_combo.currentIndexChanged.connect(self._on_hardware_changed)

        # --- The state strip: one exclusive row, the chosen one sunk ----
        # On a faint shadow rising from the header's bottom edge to the row's middle; the chosen tab stands over it.
        self._state_row = _StateRow()
        self._state_row.setObjectName('addons_state_row')
        self._header.tabs_row = self._state_row
        state_row = QHBoxLayout(self._state_row)
        state_row.setContentsMargins(10, 0, 10, 0)
        state_row.setSpacing(0)
        self._state_strip = QWidget()
        self._state_strip.setObjectName('addons_state_strip')
        self._state_strip.setLayout(QHBoxLayout())
        self._state_strip.layout().setContentsMargins(0, 0, 0, 0)
        self._state_strip.layout().setSpacing(0)
        self._state_group = QButtonGroup(self)
        self._state_group.setExclusive(True)
        self._state_pills: dict[str, _StateSegment] = {}
        states = (self._STATE_ALL, self._STATE_INSTALLED, self._STATE_AVAILABLE, self._STATE_UPDATES)
        for index, value in enumerate(states):
            segment = _StateSegment()
            segment.setProperty('segment', 'first' if index == 0 else ('last' if index == len(states) - 1 else 'middle'))
            self._state_group.addButton(segment)
            self._state_strip.layout().addWidget(segment)
            self._state_pills[value] = segment
            self._state_row.segments.append(segment)
            self._header.tabs.append(segment)
            segment.toggled.connect(lambda _checked: self._header.update())
        self._state_pills[self._STATE_ALL].setChecked(True)
        state_row.addWidget(self._state_strip, 0, Qt.AlignBottom)
        state_row.addStretch()

        # In the header's bottom-right corner, as icons: install from a file, refresh the catalog.
        self.install_from_file_button = self._header_icon('addons_from_file.svg')
        self.install_from_file_button.clicked.connect(self._install_from_file)
        self.refresh_button = self._header_icon('addons_refresh.svg')
        self.refresh_button.clicked.connect(lambda: self._refresh_catalog(force=True))
        state_row.addWidget(self.install_from_file_button)
        state_row.addWidget(self.refresh_button)

        # --- The chosen filters, each a tag that clears it: inside the search field, at its right end; the
        # field's text stops before them (_place_tags)
        self._tags_row = QWidget(self._search)
        tags_row = QHBoxLayout(self._tags_row)
        tags_row.setContentsMargins(0, 0, 0, 0)
        tags_row.setSpacing(4)
        self._tags = QHBoxLayout()
        self._tags.setSpacing(4)
        tags_row.addLayout(self._tags)
        # What this computer has: not shown on the panel, but the Hardware field's tooltip
        self._hardware_info = QLabel('')
        self._hardware_info.setVisible(False)
        self._tags_row.setVisible(False)                # shown while a filter is chosen
        self._search.installEventFilter(self)           # at the field's right end through a resize
        self._header.layout().addWidget(self._state_row)

        # --- Scrollable card list + empty-state placeholder --------------
        # The list and the placeholder share the same slot in the layout
        # via a QStackedWidget. `_render_list` flips pages based on
        # whether we have rows to show / the catalog fetch failed.
        self._list_stack = QStackedWidget()

        # Page 0: scroll area containing a vertical column of cards.
        # `setHorizontalScrollBarPolicy(AlwaysOff)` is the explicit fix
        # for the cosmetic horizontal-scrollbar bug — long add-on names
        # now wrap inside the card title label rather than spilling sideways.
        self._scroll_area = QScrollArea()
        self._scroll_area.setObjectName('addons_panel_scroll')
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_area.setFrameShape(QFrame.NoFrame)

        self._list_inner = QWidget()
        self._list_inner.setObjectName('addons_panel_scroll_inner')
        self._list_layout = QVBoxLayout(self._list_inner)
        # the room under the last card scrolls with the list, so the list itself reaches the panel's foot
        self._list_layout.setContentsMargins(0, 0, 0, 10)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch(1)  # pushes cards to the top
        # while the scroll bar shows, a gap between it and the cards
        self._scroll_area.verticalScrollBar().rangeChanged.connect(
            lambda _low, high: self._list_layout.setContentsMargins(0, 0, 6 if high > 0 else 0, 10))

        self._scroll_area.setWidget(self._list_inner)
        self._list_stack.addWidget(self._scroll_area)  # page 0

        # Page 1: empty-state label.
        self._empty_label = QLabel('')
        self._empty_label.setObjectName('addons_panel_empty')
        self._empty_label.setProperty('class', 'addons_empty_state')
        self._empty_label.setAlignment(Qt.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._list_stack.addWidget(self._empty_label)  # page 1

        list_area = QWidget()
        list_area.setLayout(QVBoxLayout())
        list_area.layout().setContentsMargins(10, 10, 10, 0)
        list_area.layout().addWidget(self._list_stack)
        self.layout().addWidget(list_area, 1)

        # Overall fetch state, drives placeholder copy when the list is
        # empty: 'loading' (initial), 'ok' (catalog loaded), 'error' (last
        # fetch failed).
        self._fetch_state = 'loading'
        self._fetch_error_msg = ''

        # Now that the inner layout exists, hook up the strip's handlers.
        for value, segment in self._state_pills.items():
            segment.toggled.connect(lambda checked, v=value: self._on_state_toggled(v, checked))

        # --- Internal state ------------------------------------------
        # Progress feedback now lives inside the active card — see
        # `_AddonCard.progress_bar`. We track the install target here so
        # progress callbacks can find the right card (it gets rebuilt
        # every render, so we keep the *id* and resolve to a widget on
        # demand).
        self._catalog: dict | None = None
        self._rows: list[_Row] = []
        self._fetch_thread: _CatalogFetchThread | None = None
        self._install_thread: _InstallThread | None = None
        self._install_target_id: str | None = None
        self._cards_by_id: dict[str, _AddonCard] = {}
        # This computer's graphics cards: checked once per run, in the
        # background the first time the panel is built.
        self._hardware: _hardware.Hardware | None = _hardware.cached()
        self._hardware_thread: _HardwareThread | None = None

        self.retranslate()
        self._refresh_local_only()  # immediate render of installed items
        self._refresh_catalog(force=False)
        if self._hardware is None:
            thread = _HardwareThread()
            thread.finished_with.connect(self._on_hardware)
            thread.finished.connect(lambda: self._release_thread('_hardware_thread'))
            self._hardware_thread = thread
            thread.start()

    @staticmethod
    def _header_icon(icon: str) -> QPushButton:
        button = _FadedIconButton()
        button.setObjectName('addons_header_icon')
        button.setIcon(_graphic(icon))
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(30, 23)                     # the tabs' height: the row ends where they do
        return button

    # -- Filter handlers ---------------------------------------------------
    def _on_state_toggled(self, value: str, checked: bool):
        if not checked:
            return
        self._state_filter = value
        self._render_list()

    def _on_task_changed(self, _index: int):
        self._task_filter = self._task_combo.currentData()
        self._render_list()

    def _on_search_changed(self, text: str):
        self._place_tags()                              # the clear button comes and goes with the text
        self._search_text = text.strip().lower()
        self._render_list()

    def _open_filters(self):
        popover = self._filters_popover
        popover.adjustSize()
        below = self._filters_button.mapToGlobal(QPoint(self._filters_button.width() - popover.width(),
                                                        self._filters_button.height() + 4))
        popover.move(below)
        popover.show()

    def _on_language_changed(self, _index: int):
        # Combobox stores normalized BCP-47 tags as userData; '' means "any".
        data = self._language_combo.currentData()
        self._language_filter = data if isinstance(data, str) else self._LANG_ANY
        self._render_list()

    def _on_hardware_changed(self, _index: int):
        data = self._hardware_combo.currentData()
        self._hardware_filter = data if isinstance(data, str) else self._HARDWARE_ANY
        self._render_list()

    def _on_hardware(self, hardware):
        self._hardware = hardware
        self._hardware_info.setText(_hardware_text(hardware))
        self._filters_popover.hardware.setToolTip(self._hardware_info.text())
        self._render_list()

    def _repopulate_language_combo(self):
        """Rebuild the language dropdown from the current row set.

        The combobox keeps its currently-selected tag if the new row set
        still includes it; otherwise it falls back to "Any language" so we
        don't strand the user on a filter that hides everything.

        We block signals during the rebuild because clearing + re-adding
        items fires `currentIndexChanged`, which would re-trigger
        `_render_list` mid-render.
        """
        previous = self._language_filter
        self._language_combo.blockSignals(True)
        try:
            self._language_combo.clear()
            self._language_combo.addItem(_('addons_dialog.filter.lang.any'), self._LANG_ANY)
            unique = _languages.collect_unique_tags([r.languages for r in self._rows])
            # Sort by the human-readable display name so the dropdown reads
            # alphabetically as the user sees it ("Arabic", "Chinese",
            # "English (United States)" …) rather than by raw tag, where
            # `de-de` would precede `en` lexicographically.
            for tag in sorted(unique, key=lambda t: _languages.display_name(t).lower()):
                self._language_combo.addItem(_languages.display_name(tag) or tag, tag)
            # Restore previous selection if still present.
            if previous and previous != self._LANG_ANY:
                idx = self._language_combo.findData(previous)
                if idx >= 0:
                    self._language_combo.setCurrentIndex(idx)
                else:
                    self._language_filter = self._LANG_ANY
                    self._language_combo.setCurrentIndex(0)
            else:
                self._language_combo.setCurrentIndex(0)
        finally:
            self._language_combo.blockSignals(False)

    # -- Refresh -----------------------------------------------------------
    def _builtin_providers(self) -> list:
        """Pull built-in providers off the live `AddonManager`. Wrapped in a
        try because tests may run this panel without a manager initialised."""
        try:
            return [
                p for p in addons.get_manager().all_providers()
                if getattr(p, 'is_builtin', False)
            ]
        except Exception:
            log.exception('addons_dialog: failed to enumerate built-in providers')
            return []

    def _rebuild_rows(self):
        """Rebuild `self._rows` from current installed manifests + cached
        catalog + live built-ins, then refresh the language combobox so
        newly-introduced tags are selectable. Caller is responsible for the
        subsequent `_render_list()`."""
        self._rows = _build_rows(
            installer.list_installed(),
            self._catalog,
            self._builtin_providers(),
        )
        self._repopulate_language_combo()

    def _refresh_local_only(self):
        """Render the list using just the installed manifests (no network).
        Called once at construction so the user sees something immediately
        even if the catalog fetch is slow."""
        self._rebuild_rows()
        self._render_list()

    def _refresh_catalog(self, force: bool):
        if self._fetch_thread is not None:
            return
        self._fetch_state = 'loading'
        self._fetch_error_msg = ''
        # Re-render so the empty-state label flips to "Loading…" if we're
        # currently showing the unreachable / no-results placeholder.
        self._render_list()
        thread = _CatalogFetchThread(force_refresh=force)
        thread.finished_with.connect(self._on_catalog)
        thread.finished.connect(lambda: self._release_thread('_fetch_thread'))
        self._fetch_thread = thread
        thread.start()

    def _on_catalog(self, catalog, error):
        if error or not isinstance(catalog, dict):
            self._fetch_state = 'error'
            self._fetch_error_msg = error or 'unknown error'
            # Still re-render — installed items remain visible. When there
            # are none, the centered empty-state shows the reachability
            # error.
            self._rebuild_rows()
            self._render_list()
            return
        self._fetch_state = 'ok'
        self._fetch_error_msg = ''
        self._catalog = catalog
        self._rebuild_rows()
        self._render_list()

    # -- Render ------------------------------------------------------------
    def _state_pass(self, row: _Row, state: str) -> bool:
        if state == self._STATE_INSTALLED and not row.is_installed:
            return False
        if state == self._STATE_AVAILABLE and row.is_installed:
            return False
        if state == self._STATE_UPDATES and not row.has_update:
            return False
        return True

    def _filter_pass(self, row: _Row) -> bool:
        return self._state_pass(row, self._state_filter) and self._other_filters_pass(row)

    def _other_filters_pass(self, row: _Row) -> bool:
        """Everything but the state: what the strip's counts are taken under."""
        if self._search_text:
            haystack = ' '.join((row.addon_id, row.display_name, row.summary,
                                 _addon_localized(row.addon_id, 'display_name', row.display_name),
                                 _addon_localized(row.addon_id, 'summary', row.summary))).lower()
            if self._search_text not in haystack:
                return False
        # Task filter
        if self._task_filter is not None and self._task_filter not in row.tasks:
            return False
        # Language filter — RFC 4647 prefix-of matching; '' means "any" and
        # a row with no declared languages can't satisfy a specific filter.
        if self._language_filter:
            if not _languages.any_match(self._language_filter, row.languages):
                return False
        if self._hardware_filter == self._HARDWARE_HERE:
            verdict = _compute.assess(row.compute, row.accelerators, self._hardware)
            if not _compute.runs_here(verdict):
                return False
        return True

    def _clear_cards(self):
        """Drop every layout item — widgets AND spacers — and re-add a
        single trailing stretch.

        Walking with `removeWidget` only drops the widget items; the
        trailing stretch from the previous render is a `QSpacerItem`
        (no widget) and survives. Without this, every rebuild appended
        another stretch via `addStretch(1)`, and the cards ended up
        sandwiched between accumulating stretches — visually pushed
        down/centered. `takeAt` removes any item type."""
        # Walk in reverse so removing items doesn't shift the indices we
        # still want to visit.
        for i in reversed(range(self._list_layout.count())):
            item = self._list_layout.takeAt(i)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                # Hidden at once: until Qt gets to deleting it, a card
                # left out of the layout stays where it was, under (or
                # peeking out from below) the new list's cards.
                widget.hide()
                widget.deleteLater()
            # Spacer items have no widget and no explicit destructor —
            # `takeAt` already removed them from the layout, that's enough.
        self._list_layout.addStretch(1)

    def _render_list(self):
        self._clear_cards()
        # Drop stale references — the cards we kept here were just
        # deleteLater()'d. Re-populated below.
        self._cards_by_id = {}

        rendered = 0
        # Insert above the trailing stretch (which is at index count()-1).
        for row in self._rows:
            if not self._filter_pass(row):
                continue
            card = _AddonCard(row, install_target_id=self._install_target_id,
                              hardware=self._hardware)
            card.install_clicked.connect(self._install_row)
            card.update_clicked.connect(self._install_row)  # same code path
            card.toggle_clicked.connect(self._toggle_row)
            card.reveal_clicked.connect(self._reveal_row)
            card.remove_clicked.connect(self._remove_row)
            card.configure_clicked.connect(self._configure_row)
            self._list_layout.insertWidget(self._list_layout.count() - 1, card)
            self._cards_by_id[row.addon_id] = card
            rendered += 1

        self._update_filter_chrome()

        # Page 0 = list, Page 1 = empty-state placeholder. Pick the
        # message based on what's actually going on (loading / fetch
        # error / filtered-out / fully empty).
        if rendered:
            self._list_stack.setCurrentIndex(0)
        else:
            self._empty_label.setText(self._empty_state_text())
            self._list_stack.setCurrentIndex(1)

    def _update_filter_chrome(self):
        """The strip's counts, the Filters button's count and the tags of the
        filters chosen in it."""
        others = [row for row in self._rows if self._other_filters_pass(row)]
        for value, segment in self._state_pills.items():
            segment.count.setText(str(sum(1 for row in others if self._state_pass(row, value))))
            segment._tip()
        self._state_row.fit()                           # the counts' widths changed
        chosen = []
        if self._task_filter is not None:
            chosen.append((self._task_combo.currentText(), lambda: self._task_combo.setCurrentIndex(0)))
        if self._language_filter:
            chosen.append((self._language_combo.currentText(), lambda: self._language_combo.setCurrentIndex(0)))
        if self._hardware_filter != self._HARDWARE_ANY:
            chosen.append((self._hardware_combo.currentText(), lambda: self._hardware_combo.setCurrentIndex(0)))
        self._filters_count.setText(str(len(chosen)))
        self._tags_row.setVisible(bool(chosen))
        self._filters_count.setVisible(bool(chosen))
        while self._tags.count():
            item = self._tags.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()                       # gone now, not when the deletion comes round
                item.widget().deleteLater()
        for text, clear in chosen:
            tag = QPushButton(text)
            tag.setObjectName('addons_filter_tag')
            tag.setIcon(theme.icon('addons_tag_clear.svg'))
            tag.setLayoutDirection(Qt.RightToLeft)          # the ✕ after the text
            tag.setToolTip(_('addons_dialog.filter.clear'))
            tag.clicked.connect(clear)
            self._tags.addWidget(tag)
            tag.show()                                  # now, so the row's size counts it
        self._place_tags()

    def eventFilter(self, watched, event):
        if watched is self._search and event.type() == QEvent.Resize:
            self._place_tags()
        return super().eventFilter(watched, event)

    TAGS_RIGHT = 6                                      # from the search field's right end
    CLEAR_BUTTON = 22                                   # the field's clear button, while it has text

    def _place_tags(self):
        """The chosen filters' tags sit at the search field's right end (left
        of its clear button while there is text), and its text stops before
        them."""
        if not self._tags_row.isVisibleTo(self._search):
            self._search.setTextMargins(0, 0, 0, 0)
            return
        self._tags_row.adjustSize()
        size = self._tags_row.sizeHint()
        self._tags_row.resize(size)
        right = self.TAGS_RIGHT + (self.CLEAR_BUTTON if self._search.text() else 0)
        self._tags_row.move(self._search.width() - right - size.width(), (self._search.height() - size.height()) // 2)
        self._tags_row.raise_()
        self._search.setTextMargins(0, 0, size.width() + self.TAGS_RIGHT + 4, 0)

    def _empty_state_text(self) -> str:
        """Pick the right placeholder copy. Loading state takes priority,
        then fetch error, then "no rows under this filter" vs "nothing
        installed and no catalog entries"."""
        any_rows_total = bool(self._rows)
        any_filter_active = (
            self._state_filter != self._STATE_ALL
            or self._task_filter is not None
            or self._hardware_filter != self._HARDWARE_ANY
        )
        if self._fetch_state == 'loading' and not any_rows_total:
            return _('addons_dialog.empty.loading')
        if self._fetch_state == 'error' and not any_rows_total:
            return _('addons_dialog.empty.unreachable').format(
                error=self._fetch_error_msg or '—'
            )
        if any_rows_total and any_filter_active:
            return _('addons_dialog.empty.no_match')
        if any_rows_total:
            # Shouldn't really happen — rendered==0 with rows and no
            # filter means every row failed to render. Be safe.
            return _('addons_dialog.empty.no_match')
        # No rows at all and the fetch succeeded → catalog is genuinely
        # empty.
        return _('addons_dialog.empty.catalog_empty')

    # -- Per-card actions --------------------------------------------------
    def _install_row(self, row: _Row):
        if not row or not row.catalog_entry or self._install_thread is not None:
            return
        # Mark this row as the install target BEFORE re-rendering so the
        # newly-built card has its progress bar visible from frame zero.
        self._install_target_id = row.addon_id
        self._start_install(_InstallThread(row.catalog_entry))
        # Re-render so all cards' Install/Update buttons disable while a
        # background install is in flight (prevents queuing two at once)
        # AND the target card surfaces its inline progress bar.
        self._render_list()

    def _start_install(self, thread: _InstallThread):
        thread.progress.connect(self._on_install_progress)
        thread.done.connect(self._on_install_done)
        thread.finished.connect(lambda t=thread: self._release_thread('_install_thread', t))
        self._install_thread = thread
        thread.start()

    def _offer_packages(self, missing: installer.MissingPackagesError) -> bool:
        """Ask to install the system packages an add-on needs, and start
        installing them and the add-on on yes. True when started."""
        ask = utils.SimpleDialog(self, title=_('addons_dialog.packages_title'))
        ask.content.layout().addWidget(QLabel(
            _('addons_dialog.packages_text').format(addon=missing.name,
                                                   packages='\n'.join(missing.packages))
        ))
        ask.exec()
        if ask.result() != 1:
            return False
        self._install_target_id = missing.addon_id
        self._start_install(_InstallThread(packages=missing.packages, zip_path=missing.zip_path,
                                           addon_id=missing.addon_id))
        return True

    def _on_install_progress(self, value: float, message: str):
        # `message` is intentionally unused — the inline progress bar is
        # the only visual feedback during installs now. Find the card
        # by the target id; if filters hid it (user clicked "Installed"
        # mid-install) the progress just goes nowhere — that's fine.
        if not self._install_target_id:
            return
        card = self._cards_by_id.get(self._install_target_id)
        if card is not None:
            card.set_progress(int(value * 100))

    def _on_install_done(self, addon_id: str, error: str):
        # Clear target before re-render so the rebuilt card shows no bar.
        self._install_target_id = None
        thread = self._install_thread
        missing = getattr(thread, 'missing', None)
        if missing is not None:
            # The worker is past run(): let it go so another can start.
            thread.wait()
            self._install_thread = None
            self._offer_packages(missing)
            self._render_list()
            return
        if error:
            err = utils.SimpleDialog(self, title=_('addons_dialog.install_error'))
            err.content.layout().addWidget(QLabel(
                _('addons_dialog.status.install_failed').format(addon=addon_id, error=error)
            ))
            err.reject_button.setVisible(False)
            err.exec()
            self._render_list()
            return
        try:
            addons.get_manager().discover()
        except Exception:
            log.exception('addons_dialog: discover after install failed')
        # Re-merge installed + cached catalog and re-render. The newly-
        # installed row swaps badge from "available" to "installed".
        self._rebuild_rows()
        self._render_list()

    def _toggle_row(self, row: _Row):
        if not row or not row.is_installed:
            return
        registry.set_enabled(row.addon_id, not registry.is_enabled(row.addon_id))
        # Card rebuild reflects the new toggle button label + state hint.
        self._render_list()

    def _remove_row(self, row: _Row):
        if not row or not row.is_installed:
            return
        confirm = utils.SimpleDialog(self, title=_('addons_dialog.confirm_remove'))
        confirm.content.layout().addWidget(QLabel(
            _('addons_dialog.confirm_remove_text').format(addon=row.addon_id)
        ))
        confirm.exec()
        if confirm.result() != 1:
            return
        # Take the provider down before nuking its files — otherwise a
        # running subprocess holds an fd onto the binary.
        try:
            addons.get_manager().unregister(row.addon_id)
        except Exception:
            log.exception('addons_dialog: unregister %s failed', row.addon_id)
        installer.uninstall(row.addon_id)
        self._rebuild_rows()
        self._render_list()

    def _configure_row(self, row: _Row):
        # Built-ins shouldn't surface a Configure button (the card render
        # gates that), but be defensive — if a future built-in ships a
        # manifest with a config_schema, we'll handle it without crashing.
        manifest = row.installed_manifest if row else None
        if not manifest:
            return
        dlg = _AddonConfigDialog(row.addon_id, manifest, parent=self)
        dlg.exec()
        # Some addons read options at startup only (e.g. device selection
        # for qwen3/f5 affects model load). The user might need to
        # restart the addon process for new values to take effect — we
        # don't auto-restart, because most values (skip_ref_text,
        # voice_ref_audio path) ARE applied per-request. The few that
        # aren't fail gracefully (next request after process respawn
        # picks up the new value). Keep the UX simple and let the user
        # toggle enable/disable if they want an immediate restart.

    def _reveal_row(self, row: _Row):
        if not row or not row.is_installed or not row.installed_manifest:
            return
        path = row.installed_manifest.get('_install_dir')
        if path and os.path.isdir(path):
            try:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            except Exception:
                log.exception('addons_dialog: reveal %s failed', path)

    def _install_from_file(self):
        zip_path, _filt = QFileDialog.getOpenFileName(
            self,
            _('addons_dialog.from_file_caption'),
            os.path.expanduser('~'),
            'ZIP archives (*.zip)',
        )
        if not zip_path:
            return
        try:
            addon_id = installer.install_from_zip(Path(zip_path))
            addons.get_manager().discover()
        except installer.MissingPackagesError as missing:
            if self._install_thread is None:
                self._offer_packages(missing)
            self._render_list()
            return
        except Exception as exc:
            err = utils.SimpleDialog(self, title=_('addons_dialog.install_error'))
            err.content.layout().addWidget(QLabel(str(exc)))
            err.reject_button.setVisible(False)
            err.exec()
        else:
            confirm = utils.SimpleDialog(self, title=_('addons_dialog.installed_title'))
            confirm.content.layout().addWidget(QLabel(
                _('addons_dialog.installed_text').format(addon=addon_id)
            ))
            confirm.reject_button.setVisible(False)
            confirm.exec()
        self._rebuild_rows()
        self._render_list()

    # -- Translate ---------------------------------------------------------
    def retranslate(self):
        for value, key in ((self._STATE_ALL, 'all'), (self._STATE_INSTALLED, 'installed'),
                           (self._STATE_AVAILABLE, 'available'), (self._STATE_UPDATES, 'updates')):
            self._state_pills[value].name.setText(_(f'addons_dialog.filter.state.{key}'))
            self._state_pills[value]._tip()
        self._state_row.fit()
        self._search.setPlaceholderText(_('addons_dialog.filter.search'))
        self._filters_text.setText(_('addons_dialog.filter.button'))

        popover = self._filters_popover
        popover.task.setLabel(_('addons_dialog.filter.task.label'))
        for index, key in enumerate(('any', 'tts', 'asr', 'separation', 'translate', 'ocr', 'web', 'track', 'effects')):
            self._task_combo.setItemText(index, _(f'addons_dialog.filter.task.{key}'))
        # Language filter — only the "Any" entry needs translation; the rest
        # of the rows are raw BCP-47 tags. We rebuild the combobox so the
        # entry text picks up the current locale.
        popover.language.setLabel(_('addons_dialog.filter.lang.label').rstrip(':： '))
        self._repopulate_language_combo()
        popover.hardware.setLabel(_('addons_dialog.filter.hardware.label').rstrip(':： '))
        for index, key in enumerate(('any', 'this_computer')):
            self._hardware_combo.setItemText(index, _(f'addons_dialog.filter.hardware.{key}'))
        self._hardware_info.setText(_hardware_text(self._hardware))
        self._filters_popover.hardware.setToolTip(self._hardware_info.text())

        for button, key in ((self.install_from_file_button, 'from_file'), (self.refresh_button, 'refresh')):
            button.setToolTip(_(f'addons_dialog.actions.{key}'))
            button.setAccessibleName(button.toolTip())

        # Card buttons re-translate themselves on the next render.
        self._render_list()

    # -- Teardown ----------------------------------------------------------
    def _release_thread(self, attr: str, thread: QThread | None = None):
        """Slot for a worker's own QThread.finished: drop `self.<attr>`.
        The signal comes while the worker's thread is still returning, and
        destroying a QThread before it has returned makes Qt abort the
        process ("QThread: Destroyed while thread is still running"), so
        wait for it first. Given `thread`, `self.<attr>` is only dropped
        while it is still that one (another may have started since)."""
        current = getattr(self, attr, None)
        if thread is None:
            thread = current
        if current is thread:
            setattr(self, attr, None)
        if thread is not None:
            thread.wait()  # past run(), at most still unwinding: returns at once
            thread.deleteLater()

    def shutdown(self):
        """Drain in-flight worker threads. Hooked to the application's
        aboutToQuit (see `left_panel_global.load`), and called when the
        window fails half-way through being built, so we don't leave a
        dangling QThread behind."""
        for attr in ('_fetch_thread', '_install_thread', '_hardware_thread'):
            thread = getattr(self, attr, None)
            if thread is None:
                continue
            try:
                if thread.isRunning():
                    thread.wait(2000)
                    if thread.isRunning():
                        thread.terminate()
                        thread.wait(1000)
            except Exception:
                log.exception('addons_dialog: thread teardown for %s failed', attr)
