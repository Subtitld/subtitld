#!/usr/bin/env python3
"""Write the languages' names (session.LANGUAGE_DICT_LIST) into every locale
file, as "languages.<code>" keys: "languages.pt-br" is "Portuguese (Brazil)"
in English, "Portugiesisch (Brasilien)" in German.

The names come from the iso-codes package's translations (Debian/Ubuntu:
iso-codes; /usr/share/locale/<lang>/LC_MESSAGES/iso_639-*.mo and
iso_3166-1.mo), a language and its country put together as the English
names are. English keeps the names as they are. Keys a file already has
are left alone, so a name fixed by hand stays; new ones go at the end.

iso-codes' translations are a first draft only: some are dated or odd
("Grieks, Modern", Vietnamese "Khi-ni-a" for Kenya). The names in the
locale files were then reviewed against current CLDR usage; a language
added to the list later wants the same look over its new names.

    python3 packaging/language_names.py
"""

import ast
import gettext
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCALE = ROOT / 'src' / 'subtitld' / 'locale'
SESSION = ROOT / 'src' / 'subtitld' / 'modules' / 'session.py'

# Locale file → the gettext language of its iso-codes translations.
GETTEXT = {'zh_Hans': 'zh_CN'}

# English names in the list → iso-codes' own (its msgids).
LANGUAGES = {
    # Where there is no name for the variant, Chinese's (the script and place
    # after it still tell them apart).
    'Chinese, Cantonese': ['Yue Chinese', 'Cantonese', 'Chinese'],
    'Chinese, Mandarin': ['Mandarin Chinese', 'Chinese'],
    'Greek': ['Modern Greek (1453-)', 'Greek, Modern (1453-)'],
    'Norwegian Bokmal': ['Norwegian Bokmål', 'Norwegian'],
}
COUNTRIES = {
    'Czech Republic': 'Czechia',
    'Russia': 'Russian Federation',
    'State of Palestine': 'Palestine, State of',
    'Turkey': 'Türkiye',
}
# The two ways of writing Chinese, which iso-codes only names as Han's variants.
SCRIPTS = {
    'Simplified': {'cs': 'zjednodušená', 'de': 'vereinfacht', 'es': 'simplificado', 'fr': 'simplifié',
                   'id': 'Sederhana', 'it': 'semplificato', 'ja': '簡体字', 'ko': '간체', 'nl': 'vereenvoudigd',
                   'pl': 'uproszczony', 'pt_BR': 'simplificado', 'ru': 'упрощённое письмо', 'tr': 'Basitleştirilmiş',
                   'uk': 'спрощене письмо', 'vi': 'Giản thể', 'zh_Hans': '简体'},
    'Traditional': {'cs': 'tradiční', 'de': 'traditionell', 'es': 'tradicional', 'fr': 'traditionnel',
                    'id': 'Tradisional', 'it': 'tradizionale', 'ja': '繁体字', 'ko': '번체', 'nl': 'traditioneel',
                    'pl': 'tradycyjny', 'pt_BR': 'tradicional', 'ru': 'традиционное письмо', 'tr': 'Geleneksel',
                    'uk': 'традиційне письмо', 'vi': 'Phồn thể', 'zh_Hans': '繁体'},
}


def languages():
    source = SESSION.read_text(encoding='utf-8')
    start = source.index('LANGUAGE_DICT_LIST = {')
    end = source.index('}', start)
    return ast.literal_eval(source[start + len('LANGUAGE_DICT_LIST = '):end + 1])


def split(name):
    """'Portuguese (Brazil)' → ('Portuguese', ['Brazil']); 'Chinese, Mandarin
    (Simplified, China)' → ('Chinese, Mandarin', ['Simplified', 'China'])."""
    match = re.match(r'^(.*?)(?: \((.*)\))?$', name)
    parts = [part.strip() for part in (match.group(2) or '').split(',') if part.strip()]
    return match.group(1), parts


def translated_name(name, locale):
    """`name` (as in the English list) in `locale`. A language iso-codes has
    no translation for keeps its English name, as many are the same anyway
    (Swahili, Tamil); its country is still translated."""
    lang = GETTEXT.get(locale, locale)
    language, parts = split(name)
    msgids = LANGUAGES.get(language, language)
    msgids = [msgids] if isinstance(msgids, str) else msgids
    text = None
    for domain in ('iso_639-3', 'iso_639-2', 'iso_639'):
        catalogue = gettext.translation(domain, languages=[lang], fallback=True)
        for msgid in msgids:
            if catalogue.gettext(msgid) != msgid:
                text = catalogue.gettext(msgid)
                break
        if text:
            break
    if text is None:
        text = language
    # "Suaheli; Swaheli": the first of its names; "(1453-)": dates that tell
    # one Greek from another.
    text = text.split(';')[0].strip()
    text = re.sub(r'\s*\([^)]*\d[^)]*\)', '', text).strip()
    text = text[:1].upper() + text[1:]
    iso3166 = gettext.translation('iso_3166-1', languages=[lang], fallback=True)
    places = []
    for part in parts:
        if part in SCRIPTS:
            places.append(SCRIPTS[part][locale])
            continue
        # "Palestine, State of": the name before its comma.
        places.append(iso3166.gettext(COUNTRIES.get(part, part)).split(',')[0].strip())
    return f"{text} ({', '.join(places)})" if places else text


def main():
    names = languages()
    for path in sorted(LOCALE.glob('*.json')):
        locale = path.stem
        data = json.loads(path.read_text(encoding='utf-8'))
        added = 0
        for name, code in names.items():
            key = f'languages.{code}'
            if key in data:
                continue
            data[key] = name if locale == 'en_US' else translated_name(name, locale)
            added += 1
        path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + '\n', encoding='utf-8')
        print(f'{locale}: {added} added')


if __name__ == '__main__':
    main()
