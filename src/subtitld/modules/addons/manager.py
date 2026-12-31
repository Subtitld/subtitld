"""Top-level registry of providers — built-ins + discovered add-ons.

The `AddonManager` is a singleton accessed via `addons.get_manager()`. It:

  - holds a list of all currently-registered providers
  - is queried by the UI when populating engine comboboxes
  - knows which provider is the user's default for each task
  - is hooked to `app.aboutToQuit` so subprocess add-ons get a clean shutdown

Discovery is filesystem-based: anything under
`session.PATH_SUBTITLD_ADDONS/<id>/manifest.json` becomes one
`AddonTTSProvider` / `AddonASRProvider` / `AddonTranslationProvider`
depending on the tasks declared in its manifest. We don't spawn the
subprocess at discovery time — that's lazy, on first request.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QObject, Signal

from subtitld.modules import session
from subtitld.modules.addons import registry
from subtitld.modules.addons.platforms import current_platform_key
from subtitld.modules.addons.addon_provider import (
    AddonASRProvider,
    AddonAudioSeparatorProvider,
    AddonCameraProvider,
    AddonMediaDownloadProvider,
    AddonOCRProvider,
    AddonTranslationProvider,
    AddonTTSProvider,
    AddonVideoLipsyncProvider,
    AddonVideoPatchProvider,
    AddonVideoTrackProvider,
)
from subtitld.modules.addons.provider import (
    ASRProvider,
    AudioSeparatorProvider,
    Provider,
    SOURCE_ENGINES,
    TASK_ASR_ALIGN,
    TASK_ASR_TRANSCRIBE,
    TASK_AUDIO_SEPARATE,
    TASK_CAMERA_RECORD,
    TASK_MEDIA_DOWNLOAD,
    TASK_OCR_RECOGNIZE,
    TASK_TRANSLATE,
    TASK_TTS_SYNTHESIZE,
    TASK_VIDEO_LIPSYNC,
    TASK_VIDEO_PATCH,
    TASK_VIDEO_TRACK,
    TTSProvider,
    TranslationProvider,
)

log = logging.getLogger(__name__)

# The provider class for an add-on, by its primary task (`tasks[0]`). An
# add-on whose primary task is not here is skipped; the add-ons dialog and
# the installer read this too, so they don't offer what would be skipped.
ADDON_PROVIDER_CLASSES = {
    TASK_TTS_SYNTHESIZE: AddonTTSProvider,
    TASK_ASR_TRANSCRIBE: AddonASRProvider,
    # An add-on that only aligns is an ASR provider that only aligns.
    TASK_ASR_ALIGN: AddonASRProvider,
    TASK_TRANSLATE: AddonTranslationProvider,
    TASK_AUDIO_SEPARATE: AddonAudioSeparatorProvider,
    TASK_VIDEO_LIPSYNC: AddonVideoLipsyncProvider,
    TASK_OCR_RECOGNIZE: AddonOCRProvider,
    TASK_MEDIA_DOWNLOAD: AddonMediaDownloadProvider,
    TASK_VIDEO_PATCH: AddonVideoPatchProvider,
    TASK_VIDEO_TRACK: AddonVideoTrackProvider,
    TASK_CAMERA_RECORD: AddonCameraProvider,
}


def _resolve_executable(entry, exe_rel: str):
    """The add-on's executable, or None if it is not there.

    Manifests name it once for every platform, without an extension, and a
    Windows build is `<name>.exe`: look for that too, or every add-on would be
    skipped on Windows as missing.
    """
    exe_path = entry / exe_rel
    if exe_path.is_file():
        return exe_path
    if current_platform_key() == 'windows' and not exe_path.suffix.lower() == '.exe':
        with_exe = exe_path.with_name(exe_path.name + '.exe')
        if with_exe.is_file():
            return with_exe
    return None


def _copy_stamp(manifest_path: Path) -> tuple:
    """Tells one installed copy of an add-on from another, also of the same
    version: an install always writes a new manifest file."""
    stat = manifest_path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


class AddonManager(QObject):
    """Single source of truth for registered providers.

    Emits `providers_changed` whenever the registered set is mutated
    (register / unregister / discover that adds something new). UI panels
    that show a list of providers — the dubbing engine combobox, the
    transcription engine combobox, the addons panel itself — connect to
    this signal so a runtime install/uninstall rebuilds them without
    requiring an app restart.
    """

    providers_changed = Signal()

    def __init__(self):
        super().__init__()
        self._providers: dict[str, Provider] = {}
        # Which copy of each discovered add-on is registered (`_copy_stamp`).
        self._copies: dict[str, tuple] = {}
        self._lock = threading.Lock()
        registry.ensure_seeded()

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------
    def register(self, provider: Provider) -> None:
        """Add a provider to the registry. Replacing an existing id is OK —
        useful for hot-reloading during development."""
        pid = provider.id
        with self._lock:
            existing = self._providers.get(pid)
            self._providers[pid] = provider
        # Outside the lock too: stopping a process fails its requests, and
        # whoever hears that may ask the manager for a provider.
        if existing is not None and existing is not provider:
            log.info('AddonManager: replacing provider %s', pid)
            try:
                existing.shutdown()
            except Exception:
                log.exception('AddonManager: shutdown of replaced provider %s failed', pid)
        # Emit OUTSIDE the lock — listeners may re-enter the manager
        # (e.g. call `providers_for_task`) while handling the signal.
        self.providers_changed.emit()

    def register_builtin(self, provider: Provider) -> None:
        """Sugar for `register` that just makes intent obvious at the call
        site."""
        self.register(provider)

    def unregister(self, provider_id: str) -> None:
        with self._lock:
            provider = self._providers.pop(provider_id, None)
            self._copies.pop(provider_id, None)
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                log.exception('AddonManager: shutdown of %s failed', provider_id)
            self.providers_changed.emit()

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------
    def get(self, provider_id: str) -> Provider | None:
        with self._lock:
            return self._providers.get(provider_id)

    def all_providers(self) -> list[Provider]:
        with self._lock:
            return list(self._providers.values())

    def providers_for_task(self, task: str) -> list[Provider]:
        with self._lock:
            return [p for p in self._providers.values()
                    if task in p.tasks and registry.is_enabled(p.id)]

    def default_for_task(self, task: str) -> Provider | None:
        """Resolve the configured default for `task`, with a sensible fallback
        chain: explicit setting → first built-in → first discovered → None."""
        configured = registry.default_for_task(task)
        if configured:
            provider = self.get(configured)
            if provider is not None and task in provider.tasks and registry.is_enabled(provider.id):
                return provider
        # Fall back to first built-in, then first add-on. Never an engine
        # that brings subtitles from elsewhere (import, captions).
        candidates = [p for p in self.providers_for_task(task) if p.id not in SOURCE_ENGINES]
        if not candidates:
            return None
        candidates.sort(key=lambda p: (not p.is_builtin, p.id))
        return candidates[0]

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    def discover(self, addons_dir: Path | None = None) -> list[str]:
        """Scan the addons directory and register one provider per declared
        task. Returns the list of newly-registered provider ids. Idempotent —
        skips ids that are already registered, unless the add-on was
        installed again since (an update): the new copy then replaces the
        old one, whose process would go on answering until it was idle.
        """
        addons_root = Path(addons_dir) if addons_dir else Path(session.PATH_SUBTITLD_ADDONS)
        if not addons_root.exists():
            return []

        registered: list[str] = []
        for entry in sorted(addons_root.iterdir()):
            if not entry.is_dir():
                continue
            manifest_path = entry / 'manifest.json'
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            except (json.JSONDecodeError, OSError) as exc:
                log.warning('AddonManager: skipping %s — bad manifest: %s', entry.name, exc)
                continue

            addon_id = manifest.get('id') or entry.name
            stamp = _copy_stamp(manifest_path)
            if self.get(addon_id) is not None and self._copies.get(addon_id) in (None, stamp):
                log.debug('AddonManager: %s already registered, skipping', addon_id)
                continue

            # Verify platform support before instantiating.
            platforms = manifest.get('platforms')
            if isinstance(platforms, list) and platforms:
                if current_platform_key() not in platforms:
                    log.info('AddonManager: %s declares platforms=%s — skipping on %s',
                             addon_id, platforms, current_platform_key())
                    continue

            exe_rel = manifest.get('executable')
            if not exe_rel:
                log.warning('AddonManager: %s has no `executable` field — skipping', addon_id)
                continue
            exe_path = _resolve_executable(entry, exe_rel)
            if exe_path is None:
                log.warning('AddonManager: %s executable %s missing — skipping',
                            addon_id, entry / exe_rel)
                continue

            tasks = manifest.get('tasks') or []
            if not tasks:
                log.warning('AddonManager: %s declares no tasks — skipping', addon_id)
                continue

            # Pick the right provider class based on declared tasks. An add-on
            # advertising multiple tasks gets ONE provider object that
            # implements whichever ABC matches the *first* task — for v0 we
            # punt on multi-task add-ons; the manager will only expose it for
            # that one task. Multi-capability is tracked in the open-issues
            # list of the plan.
            primary = tasks[0]
            provider_class = ADDON_PROVIDER_CLASSES.get(primary)
            if provider_class is None:
                log.warning('AddonManager: %s primary task %r not supported',
                            addon_id, primary)
                continue
            provider: Provider = provider_class(addon_id, manifest, exe_path)

            self._copies[addon_id] = stamp
            self.register(provider)
            registered.append(addon_id)
            log.info('AddonManager: registered add-on %s (%s)', addon_id, primary)

        return registered

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def shutdown_all(self) -> None:
        with self._lock:
            providers = list(self._providers.values())
            self._providers.clear()
            self._copies.clear()
        for provider in providers:
            try:
                provider.shutdown()
            except Exception:
                log.exception('AddonManager: shutdown of %s failed', provider.id)


_manager_instance: AddonManager | None = None


def get_manager() -> AddonManager:
    """Module-level singleton accessor. Lazy on first call so unit tests can
    monkeypatch by reassigning `manager._manager_instance`."""
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = AddonManager()
    return _manager_instance
