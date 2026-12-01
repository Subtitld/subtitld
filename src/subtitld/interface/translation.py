#!/usr/bin/env python3
"""The interface's texts in the chosen language: locale/<language>.json, one
flat {key: text} object a language, read once; a key the language lacks is
looked up in English, and a key English lacks is shown as it is."""

import json

from PySide6.QtCore import QLocale

from subtitld.modules.session import PATH_LOCALE

FALLBACK_LANGUAGE = 'en_US'

# Every locale file read so far, by language.
_TRANSLATIONS = {}
_language = FALLBACK_LANGUAGE


def _read(language):
    return json.loads((PATH_LOCALE / f'{language}.json').read_text(encoding='utf-8'))


def _load(language):
    if language not in _TRANSLATIONS:
        _TRANSLATIONS[language] = _read(language)
    return _TRANSLATIONS[language]


_load(FALLBACK_LANGUAGE)


def _(text):
    for language in (_language, FALLBACK_LANGUAGE):
        translated = _TRANSLATIONS[language].get(text)
        if translated is not None:
            return translated
    return text


def set_language(language):
    """Translate into `language` (a locale file's name, like 'pt_BR') from
    now on; en_US if there is no file for it. Widgets built before keep their
    texts until their translate() runs."""
    global _language
    if language not in get_available_language_names():
        language = FALLBACK_LANGUAGE
    _load(language)
    _language = language


def get_language():
    return _language


def system_language(ui_languages=None):
    """The language to use when none was picked: the first of the system's
    preferred interface languages there is a locale file for, the same
    language from another country counting (pt_PT gets pt_BR); en_US if
    none. `ui_languages` is BCP 47 tags, best first, and defaults to the
    system's (LANGUAGE, then LC_ALL / LC_MESSAGES / LANG on Linux)."""
    available = get_available_language_names()
    if ui_languages is None:
        ui_languages = QLocale.system().uiLanguages()
    for tag in ui_languages:
        name = QLocale(tag).name()  # 'pt-Latn-BR' -> 'pt_BR'
        if name in available:
            return name
        for code in available:
            if code.split('_')[0] == name.split('_')[0]:
                return code
    return FALLBACK_LANGUAGE


def pick_language(saved=None, ui_languages=None):
    """The language to start in: the one saved in the settings if there is a
    file for it, else the system's."""
    if saved in get_available_language_names():
        return saved
    return system_language(ui_languages)


def get_available_language_names():
    """Every language there is a locale file for, by its name in itself:
    {'en_US': 'English', 'pt_BR': 'Português (Brasil)'}."""
    return {path.stem: _load(path.stem).get('language_name') or path.stem
            for path in sorted(PATH_LOCALE.glob('*.json'))}
