"""Quality presets from subtitld.cc: installed among the user's presets (modules.quality_check.presets).

A preset downloaded from subtitld.cc names itself ``cc.<share ID in hex>``, as a theme from there does
(modules.theme_store), so installing it again (a newer version) replaces it. Which version of each is
installed is kept in ``CONFIG['quality_check']['installed']`` ({preset id: {'share_id', 'version',
'owner'}}), so the browser can offer an update when subtitld.cc has a newer one.

subtitld.cc lists the presets Subtitld comes with too, as official ones, each with the id Subtitld has it
under (``builtin_id``): those are here already, and not offered.

The network calls block; run them with subtitldcc_service.call().
"""

import json

from subtitld.modules import session, theme_store
from subtitld.modules import subtitldcc_service as service
from subtitld.modules.quality_check import presets

PREFIX = theme_store.PREFIX


class StoreError(Exception):
    """subtitld.cc sent something that isn't a preset this Subtitld can install."""


def preset_id(share_id):
    """The id subtitld.cc gives a preset's file: its share ID's 8 bytes, in hex (presets/downloads.py
    there)."""
    return theme_store.theme_id(share_id)


def _installed():
    config = session.CONFIG.setdefault('quality_check', {}) if isinstance(session.CONFIG, dict) else {}
    installed = config.get('installed')
    if not isinstance(installed, dict):
        installed = config['installed'] = {}
    return installed


def record(installed_id):
    """What is kept of a preset installed from subtitld.cc ({'share_id', 'version', 'owner'}), or {}."""
    found = _installed().get(installed_id)
    return found if isinstance(found, dict) else {}


def installed_version(share_id):
    """The subtitld.cc version of the preset installed here, or None (not installed, or its file is
    gone)."""
    installed = preset_id(share_id)
    if installed not in presets.user_presets():
        return None
    return record(installed).get('version')


def is_builtin(info):
    """Whether a preset subtitld.cc lists is one Subtitld comes with."""
    return bool(info.get('builtin_id')) and presets.is_builtin(info['builtin_id'])


def state(info, current=None):
    """What the browser offers for a preset subtitld.cc lists: 'builtin' (here already), 'install',
    'update', 'use' or 'in_use' (`current`: the id of the preset the track is checked by)."""
    if is_builtin(info):
        return 'builtin'
    version = installed_version(info['share_id'])
    if version is None:
        return 'install'
    if info.get('version') and version < info['version']:
        return 'update'
    return 'in_use' if current == preset_id(info['share_id']) else 'use'


def browse(language='', guide='', sort='popular', q='', cursor=None):
    """One page of the public presets on subtitld.cc, the ones for `language` first ({results,
    next_cursor, total}). Blocking."""
    return service.client().presets(language=language, guide=guide, sort=sort, q=q, cursor=cursor)


def detail(share_id):
    """What subtitld.cc says of one preset, with the whole preset in it (``preset``). Blocking."""
    return service.client().preset(share_id)


def fetch(share_id, version=None):
    """Download a preset from subtitld.cc: the version given, or its latest. Blocking. Returns (share_id,
    version, data, owner)."""
    connection = service.client()
    info = connection.preset(share_id)
    version = version or info['version']
    return share_id, version, connection.download_preset(share_id, version), info.get('owner') or ''


def save(share_id, version, data, owner=''):
    """Install a preset file subtitld.cc sent (bytes) among the user's presets. Returns its id."""
    try:
        loaded = json.loads(data)
        if loaded.get('id') != preset_id(share_id):
            raise StoreError(f'id {loaded.get("id")}: expected {preset_id(share_id)}')
        installed = presets.install(loaded, origin={'site': service.site_url(f'/{share_id}'), 'share_id': share_id,
                                                    'version': version})
    except (ValueError, AttributeError) as error:   # not JSON, not a preset, or a newer Subtitld's
        raise StoreError(str(error)) from error
    _installed()[installed] = {'share_id': share_id, 'version': version, 'owner': owner or ''}
    _save_config()
    return installed


def forget(installed_id):
    """Forget where a preset came from, once it was deleted."""
    if _installed().pop(installed_id, None) is not None:
        _save_config()


def _save_config():
    try:
        session.CONFIG.save()
    except Exception:  # saved again when Subtitld closes
        pass
