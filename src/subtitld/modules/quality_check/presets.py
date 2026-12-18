"""Quality-check presets: which rules a subtitle is checked by, and with
what values.

A preset is a JSON document, the same whether Subtitld comes with it
(modules.quality_check.builtin), the user saved it or it was installed from
the library on subtitld.cc:

    {"format": "subtitld.quality-preset", "format_version": 1,
     "id": "netflix.fr", "name": "Netflix · French (France)",
     "version": "26.12.1", "author": "Subtitld", "licence": "CC-BY-4.0",
     "languages": ["fr", "fr-fr"], "source": "https://…", "description": "",
     "rules": {"reading_speed": {"cps": 17, "wpm": 0}, "gap": {…}, …},
     "variants": {"children": {"reading_speed": {"cps": 13}},
                  "sdh": {…}, "sdh+children": {…}}}

`rules` holds the rules checked, each with its values (modules.quality_check
.rules lists them and their values); a rule not there is not checked. A
time is {"seconds": n} or {"frames": n}. `languages` are the languages the
preset is written for, "*" for any. A variant changes some values: the
children's limits, the deaf and hard of hearing's (SDH); "sdh+children",
when both are picked, goes over the two.

What a project is checked by is the project's (SUBTITLE.quality, saved in
its USFX), per track: 'original' for its subtitles, a language code for
its translations:

    {"tracks": {"original": {"preset": {…the preset…}, "variants": ["sdh"]},
                "fr": {…}}}

The preset is kept whole, so the project is checked the same on a computer
that does not have it. A project that says nothing of a track is checked by
what the app picked last for that language (CONFIG['quality_check']
['defaults']), else by the built-in preset for it: Netflix's for the
language, Subtitld classic for a language Netflix has no guide for.

Changing a value makes the track's preset the project's own, "custom",
based on the one it was; it can be saved as a preset of the user's, in
<data>/quality_presets/<id>.json.
"""

import copy
import json
import os
import re
import uuid

from subtitld.modules import session
from subtitld.modules.quality_check import builtin

ORIGINAL = 'original'
FOLDER_NAME = 'quality_presets'
FALLBACK_ID = 'subtitld.classic'
CUSTOM_ID = 'custom'

# The settings of the quality check before presets, and their defaults.
_LEGACY_DEFAULTS = {'reading_speed_cps': 21, 'reading_speed_wpm': 140, 'minimum_duration': .7, 'maximum_duration': 7,
                    'maximum_lines': 2, 'maximum_characters_per_line': 42, 'prefer_compact': False,
                    'balance_ratio_enabled': False, 'balance_ratio': 50, 'spelling': True}

_revision = 0
_user_cache = None
_resolved_cache = {}


class PresetError(ValueError):
    pass


def revision():
    """A number that changes whenever what anything is checked by may have."""
    return _revision


def changed():
    global _revision
    _revision += 1
    _resolved_cache.clear()


def folder():
    return session.PATH_SUBTITLD_USER_DATA / FOLDER_NAME


# --------------------------------------------------------------------------- #
# Reading and checking presets                                                 #
# --------------------------------------------------------------------------- #
def _time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {'seconds': max(0.0, float(value))}
    if isinstance(value, dict):
        for unit in ('frames', 'seconds'):
            number = value.get(unit)
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                return {unit: max(0, int(number)) if unit == 'frames' else max(0.0, float(number))}
    return None


def _clean_values(rule_id, values):
    """`values` of rule `rule_id` as the rule takes them: unknown keys and
    values of the wrong kind left out."""
    from subtitld.modules.quality_check import rules as rules_module
    rule = rules_module.RULES.get(rule_id)
    if rule is None or not isinstance(values, dict):
        return None
    out = {}
    for param in rule.params:
        if param.key not in values:
            continue
        value = values[param.key]
        if param.type == 'time':
            value = _time(value)
        elif param.type == 'bool':
            value = bool(value)
        elif param.type in ('int', 'number'):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                continue
            value = min(param.maximum, max(param.minimum, value))
            value = int(round(value)) if param.type == 'int' else float(value)
        if value is not None:
            out[param.key] = value
    return out


def validate(data):
    """`data` (a preset read from a file) as a preset, or PresetError.
    Values that cannot be read are left out, and so are rules Subtitld does
    not know (a preset made by a newer one)."""
    if not isinstance(data, dict) or data.get('format') != builtin.FORMAT:
        raise PresetError('not a quality preset')
    if int(data.get('format_version') or 1) > builtin.FORMAT_VERSION:
        raise PresetError('made by a newer Subtitld')
    preset_id = str(data.get('id') or '').strip()
    name = str(data.get('name') or '').strip()
    if not preset_id or not name or not re.fullmatch(r'[\w.\-+@]{1,80}', preset_id):
        raise PresetError('no id or name')
    rules = {}
    for rule_id, values in (data.get('rules') or {}).items():
        cleaned = _clean_values(rule_id, values if isinstance(values, dict) else {})
        if cleaned is not None:
            rules[rule_id] = cleaned
    variants = {}
    for variant_id, changes in (data.get('variants') or {}).items():
        if not isinstance(changes, dict) or not re.fullmatch(r'[a-z_+]{1,40}', str(variant_id)):
            continue
        cleaned = {rule_id: _clean_values(rule_id, values) for rule_id, values in changes.items()}
        cleaned = {rule_id: values for rule_id, values in cleaned.items() if values is not None}
        if cleaned:
            variants[variant_id] = cleaned
    languages = [str(code).strip().lower() for code in (data.get('languages') or ['*']) if str(code).strip()]
    out = {'format': builtin.FORMAT, 'format_version': builtin.FORMAT_VERSION, 'id': preset_id, 'name': name[:120],
           'version': str(data.get('version') or ''), 'author': str(data.get('author') or ''),
           'licence': str(data.get('licence') or ''), 'languages': languages or ['*'],
           'source': str(data.get('source') or ''), 'description': str(data.get('description') or ''),
           'rules': rules, 'variants': variants}
    for key in ('based_on', 'based_on_name', 'origin'):
        if data.get(key):
            out[key] = copy.deepcopy(data[key]) if isinstance(data[key], dict) else str(data[key])
    return out


def builtins():
    return {preset['id']: preset for preset in builtin.presets()}


def user_presets(reload=False):
    """The user's presets, saved or installed: {id: preset}."""
    global _user_cache
    if _user_cache is not None and not reload:
        return _user_cache
    found = {}
    path = folder()
    if path.is_dir():
        for name in sorted(os.listdir(path)):
            if not name.endswith('.json'):
                continue
            try:
                with open(path / name, encoding='utf-8') as preset_file:
                    preset = validate(json.load(preset_file))
            except (OSError, ValueError):
                continue
            found.setdefault(preset['id'], preset)
    _user_cache = found
    return found


def all_presets():
    """Every preset there is, the built-in ones first: {id: preset}."""
    result = builtins()
    for preset_id, preset in user_presets().items():
        result.setdefault(preset_id, preset)
    return result


def is_builtin(preset_id):
    return preset_id in builtins()


def get(preset_id):
    preset = all_presets().get(preset_id)
    return copy.deepcopy(preset) if preset else None


def language_matches(preset, language):
    """How well `preset` fits `language`: 2 written for it, 1 for its base
    language, 0.5 for any, 0 not."""
    language = str(language or '').lower().replace('_', '-')
    base = language.split('-')[0]
    codes = preset.get('languages') or ['*']
    if language in codes:
        return 2
    if base in codes or any(code.split('-')[0] == base for code in codes if code != '*'):
        return 1
    return 0.5 if '*' in codes else 0


def for_language(language):
    """The presets for `language`, the best fitting first, then the others:
    [(preset, fit)]."""
    presets = list(all_presets().values())
    return sorted(((preset, language_matches(preset, language)) for preset in presets),
                  key=lambda pair: -pair[1])


def builtin_default(language):
    """The built-in preset a language is checked by when nothing else was
    picked: Netflix's for it, else Subtitld classic."""
    best, fit = None, 0
    for preset in builtin.presets():
        if not preset['id'].startswith('netflix.'):
            continue
        score = language_matches(preset, language)
        if score > fit:
            best, fit = preset, score
    return best['id'] if best and fit >= 1 else FALLBACK_ID


# --------------------------------------------------------------------------- #
# Which preset checks what                                                     #
# --------------------------------------------------------------------------- #
def _config():
    config = session.CONFIG.setdefault('quality_check', {}) if session.CONFIG is not None else {}
    return config


def track_language(track):
    from subtitld.modules import spelling
    return spelling.subtitle_language() if track in (None, ORIGINAL) else track


def _project_tracks(create=False):
    quality = getattr(session.SUBTITLE, 'quality', None)
    if not isinstance(quality, dict):
        if not create:
            return {}
        quality = {'tracks': {}}
        session.SUBTITLE.quality = quality
    tracks = quality.get('tracks')
    if not isinstance(tracks, dict):
        tracks = quality['tracks'] = {}
    return tracks


def _default_choice(language):
    defaults = _config().get('defaults') or {}
    language = str(language or '').lower().replace('_', '-')
    for key in (language, language.split('-')[0], '*'):
        choice = defaults.get(key)
        if isinstance(choice, dict) and choice.get('preset') in all_presets():
            return choice['preset'], [str(v) for v in choice.get('variants') or []]
    return builtin_default(language), []


def selection(track=ORIGINAL):
    """(preset, variants, own) a track is checked by: `own` says it is the
    project's choice rather than the app's default."""
    track = track or ORIGINAL
    entry = _project_tracks().get(track)
    if isinstance(entry, dict) and isinstance(entry.get('preset'), dict):
        try:
            return validate(entry['preset']), [str(v) for v in entry.get('variants') or []], True
        except PresetError:
            pass
    preset_id, variants = _default_choice(track_language(track))
    return get(preset_id) or get(FALLBACK_ID), variants, False


def _merge(rules, changes):
    for rule_id, values in (changes or {}).items():
        if rule_id in rules:
            rules[rule_id] = {**rules[rule_id], **values}


def variant_ids(preset):
    """The variants a preset offers, one by one ('children', 'sdh'): those
    named "a+b" are what two of them make together."""
    names = []
    for key in (preset.get('variants') or {}):
        for name in key.split('+'):
            if name not in names:
                names.append(name)
    return names


def apply_variants(preset, variants):
    """The rules of `preset` with `variants` picked."""
    rules = copy.deepcopy(preset.get('rules') or {})
    table = preset.get('variants') or {}
    picked = [name for name in variant_ids(preset) if name in variants]
    for name in picked:
        _merge(rules, table.get(name))
    if len(picked) > 1:
        for key, changes in table.items():
            if set(key.split('+')) == set(picked):
                _merge(rules, changes)
    return rules


def resolved(track=ORIGINAL):
    """The rules a track is checked by, with its variants: {rule: values}."""
    track = track or ORIGINAL
    key = (track, id(session.SUBTITLE), track_language(track))
    cached = _resolved_cache.get(key)
    if cached is not None:
        return cached
    preset, variants, _own = selection(track)
    rules = apply_variants(preset, variants)
    _resolved_cache[key] = rules
    return rules


def limits(track=ORIGINAL):
    """How long a subtitle may be for `track`, as the words of a transcript
    are grouped into subtitles: {'characters', 'lines', 'seconds'}."""
    rules = resolved(track)
    maximum = (rules.get('duration') or {}).get('maximum') or {}
    seconds = float(maximum.get('seconds') or (maximum.get('frames') or 0) / 25.0 or 7)
    return {'characters': int((rules.get('line_length') or {}).get('characters') or 42),
            'lines': int((rules.get('lines') or {}).get('maximum') or 2),
            'seconds': seconds}


def _remember_default(track, preset_id, variants):
    if preset_id == CUSTOM_ID:
        return
    language = str(track_language(track) or '').lower().replace('_', '-')
    defaults = _config().setdefault('defaults', {})
    defaults[language] = {'preset': preset_id, 'variants': list(variants)}


def _document_changed():
    if getattr(session, 'SUBTITLE', None) is not None and session.SUBTITLE.segments:
        session.set_unsaved()


def choose(track, preset_id, variants=()):
    """Check `track` by preset `preset_id`, with `variants`, in this project
    and from now on in new ones of its language."""
    track = track or ORIGINAL
    preset = get(preset_id)
    if preset is None:
        raise PresetError(f'no preset {preset_id}')
    variants = [name for name in variant_ids(preset) if name in variants]
    _project_tracks(create=True)[track] = {'preset': preset, 'variants': variants}
    _remember_default(track, preset_id, variants)
    changed()
    _document_changed()


def set_variants(track, variants):
    preset, _variants, _own = selection(track)
    if preset['id'] == CUSTOM_ID:
        entry = _project_tracks(create=True).setdefault(track or ORIGINAL, {'preset': preset})
        entry['variants'] = [name for name in variant_ids(preset) if name in variants]
        changed()
        _document_changed()
    else:
        choose(track, preset['id'], variants)


def _own_copy(track):
    """The project's own preset for `track`, made custom: what was picked of
    its variants becomes its values."""
    track = track or ORIGINAL
    preset, variants, _own = selection(track)
    if preset['id'] != CUSTOM_ID:
        rules = apply_variants(preset, variants)
        preset = {**preset, 'id': CUSTOM_ID, 'name': preset['name'], 'based_on': preset['id'],
                  'based_on_name': preset['name'], 'rules': rules, 'variants': {}, 'author': '', 'version': ''}
        preset.pop('origin', None)
        variants = []
    entry = {'preset': preset, 'variants': variants}
    _project_tracks(create=True)[track] = entry
    return entry


def set_rule(track, rule_id, enabled):
    """Check `track` by rule `rule_id`, or not."""
    from subtitld.modules.quality_check import rules as rules_module
    entry = _own_copy(track)
    rules = entry['preset']['rules']
    if enabled:
        rules.setdefault(rule_id, rules_module.RULES[rule_id].defaults())
    else:
        rules.pop(rule_id, None)
    changed()
    _document_changed()


def set_value(track, rule_id, key, value):
    """Set value `key` of rule `rule_id` for `track`."""
    entry = _own_copy(track)
    rules = entry['preset']['rules']
    values = dict(rules.get(rule_id) or {})
    values[key] = value
    cleaned = _clean_values(rule_id, values)
    if cleaned is None:
        raise PresetError(f'no rule {rule_id}')
    rules[rule_id] = cleaned
    changed()
    _document_changed()


def forget_project():
    """Opening or closing a project: what it is checked by changes."""
    changed()


# --------------------------------------------------------------------------- #
# The user's presets                                                           #
# --------------------------------------------------------------------------- #
def _slug(name):
    slug = re.sub(r'[^\w]+', '-', name.lower(), flags=re.UNICODE).strip('-')
    return slug[:40] or 'preset'


def _write(preset):
    path = folder()
    path.mkdir(parents=True, exist_ok=True)
    target = path / f'{preset["id"]}.json'
    temporary = path / f'.{preset["id"]}.json.tmp'
    with open(temporary, 'w', encoding='utf-8') as preset_file:
        json.dump(preset, preset_file, ensure_ascii=False, indent=2)
    os.replace(temporary, target)
    user_presets(reload=True)
    changed()
    return target


def save_as(track, name, author=''):
    """Save what `track` is checked by as a preset of the user's, named
    `name`, and check it by that one. Its id."""
    preset, variants, _own = selection(track)
    rules = apply_variants(preset, variants)
    name = str(name or '').strip() or preset['name']
    preset_id = f'user.{_slug(name)}'
    taken = all_presets()
    if preset_id in taken and not (preset_id in user_presets()):
        preset_id = f'{preset_id}-{uuid.uuid4().hex[:6]}'
    saved = {**{key: value for key, value in preset.items() if key not in ('origin',)}, 'id': preset_id, 'name': name,
             'rules': rules, 'variants': {}, 'author': author, 'version': '', 'licence': 'CC-BY-4.0',
             'languages': [str(track_language(track) or '*').lower()]}
    based = preset.get('based_on') or (preset['id'] if preset['id'] != CUSTOM_ID else '')
    if based:
        saved['based_on'] = based
        saved['based_on_name'] = preset.get('based_on_name') or preset['name']
    saved = validate(saved)
    _write(saved)
    choose(track, preset_id)
    return preset_id


def install(data, origin=None):
    """Add `data`, a preset read from a file or the library, to the user's
    presets. Its id."""
    preset = validate(data)
    if is_builtin(preset['id']):
        preset['id'] = f'{preset["id"]}.copy'
    if origin:
        preset['origin'] = origin
    _write(preset)
    return preset['id']


def import_file(path):
    with open(path, encoding='utf-8') as preset_file:
        return install(json.load(preset_file))


def export(track, path):
    """Write what `track` is checked by to `path`, as a preset file."""
    preset, variants, _own = selection(track)
    data = dict(preset)
    if preset['id'] == CUSTOM_ID:
        data['id'] = f'user.{_slug(preset.get("name") or "custom")}'
    with open(path, 'w', encoding='utf-8') as preset_file:
        json.dump(validate(data), preset_file, ensure_ascii=False, indent=2)


def delete(preset_id):
    """Remove a preset of the user's."""
    if preset_id not in user_presets():
        return False
    try:
        os.remove(folder() / f'{preset_id}.json')
    except OSError:
        # Saved under another file name: look for it.
        for name in os.listdir(folder()):
            try:
                with open(folder() / name, encoding='utf-8') as preset_file:
                    if json.load(preset_file).get('id') == preset_id:
                        os.remove(folder() / name)
                        break
            except (OSError, ValueError):
                continue
    user_presets(reload=True)
    defaults = _config().get('defaults') or {}
    for language in [key for key, choice in defaults.items() if (choice or {}).get('preset') == preset_id]:
        defaults.pop(language)
    changed()
    return True


# --------------------------------------------------------------------------- #
# The settings before presets                                                  #
# --------------------------------------------------------------------------- #
def migrate(config):
    """Settings of the quality check from before presets: values the user
    changed become a preset of theirs, which every language is then checked
    by; the old keys go."""
    quality = config.get('quality_check')
    if not isinstance(quality, dict) or 'migrated_to_presets' in quality:
        return
    old = {key: quality[key] for key in _LEGACY_DEFAULTS if key in quality}
    quality['migrated_to_presets'] = True
    if not old or all(old[key] == _LEGACY_DEFAULTS[key] for key in old):
        for key in old:
            quality.pop(key, None)
        return
    values = {**_LEGACY_DEFAULTS, **old}
    rules = {
        'reading_speed': {'cps': values['reading_speed_cps'], 'wpm': values['reading_speed_wpm']},
        'line_length': {'characters': values['maximum_characters_per_line'], 'width_percent': 0, 'half_width': False},
        'lines': {'maximum': values['maximum_lines']},
        'duration': {'minimum': {'seconds': values['minimum_duration']},
                     'maximum': {'seconds': values['maximum_duration']}},
        'overlap': {},
    }
    if values['prefer_compact']:
        rules['join_lines'] = {}
    if values['balance_ratio_enabled']:
        rules['line_balance'] = {'ratio': values['balance_ratio']}
    if values['spelling']:
        rules['spelling'] = {}
    rules['glossary'] = {}
    preset = {'format': builtin.FORMAT, 'format_version': builtin.FORMAT_VERSION, 'id': 'user.my-settings',
              'name': 'My settings', 'version': '', 'author': '', 'licence': 'CC-BY-4.0', 'languages': ['*'],
              'source': '', 'description': '', 'rules': rules, 'variants': {}}
    try:
        _write(validate(preset))
    except (OSError, ValueError):
        return
    quality.setdefault('defaults', {})['*'] = {'preset': 'user.my-settings', 'variants': []}
    for key in old:
        quality.pop(key, None)
