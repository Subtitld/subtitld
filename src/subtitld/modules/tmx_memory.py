"""TMX as a translation memory: reading another tool's memory into the
user's (modules/translation_memory.py) and writing the user's out.

TMX 1.4b (https://www.gala-global.org/tmx-14b). A <tu> holds one <tuv> per
language, each with a <seg>; the header's srclang says which is the
original, or "*all*" when any can be. Reading takes the pairs asked for:
from one language to another, or to every other language a <tu> has. The
seg's text is read as modules/tmx.py reads a subtitle TMX's (line breaks
for <br/>, the inline codes' markup left out). A TMX with times (Subtitle
Edit's) is subtitles, and opens as a project instead; one without is a
memory, which the app offers to import when it is opened.

Writing: one <tu> per unit, the original's <tuv> first, line breaks kept as
they are in the <seg>, the project as an x-project prop, the dates as
creationdate and lastusagedate.
"""
import datetime
import os
import xml.etree.ElementTree as ET

from subtitld.modules import tmx
from subtitld.modules import translation_memory as tm

_XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
MAX_SIZE = 512 * 1024 * 1024


def _root(data):
    if isinstance(data, str):
        data = data.encode('utf-8')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError(f'Not well-formed XML: {error}') from error
    if root.tag != 'tmx':
        raise ValueError(f'Not a TMX document: its root is <{root.tag}>')
    return root


def _read_bytes(path):
    if os.path.getsize(path) > MAX_SIZE:
        raise ValueError('The file is too big for a translation memory')
    with open(path, 'rb') as tmx_file:
        return tmx_file.read()


def _variants(unit):
    found = []
    for tuv in unit.findall('tuv'):
        seg = tuv.find('seg')
        code = tm.language(tuv.get(_XML_LANG) or tuv.get('lang'))
        if seg is not None and code:
            text = tmx._seg_text(seg)
            if text:
                found.append((code, text))
    return found


def _has_times(unit):
    props = {prop.get('type'): prop.text for prop in unit.findall('prop')}
    return tmx._seconds(props.get('start')) is not None and tmx._seconds(props.get('end')) is not None


def info(data):
    """What a TMX document (bytes or text) holds: {'source': the header's
    srclang or '', 'languages': [codes, most used first], 'units': how many
    <tu>, 'timed': whether they have times (subtitles, not a memory)}."""
    root = _root(data)
    header = root.find('header')
    source = tm.language(header.get('srclang') if header is not None else '')
    source = '' if source == '*all*' else source
    counts, units, timed = {}, 0, 0
    for unit in root.iterfind('body/tu'):
        units += 1
        timed += _has_times(unit)
        for code, _text in _variants(unit):
            counts[code] = counts.get(code, 0) + 1
    languages = sorted(counts, key=lambda code: (-counts[code], code))
    return {'source': source, 'languages': languages, 'units': units, 'timed': bool(units) and timed == units}


def file_info(path):
    return info(_read_bytes(path))


def is_memory(path):
    """Whether the TMX file at `path` is a translation memory (it has
    units, none with times). False for a file that isn't TMX at all."""
    try:
        found = file_info(path)
    except (OSError, ValueError):
        return False
    return bool(found['units']) and not found['timed']


def parse(data, source_lang=None, target_lang=None, project=''):
    """The units of a TMX document, for translation_memory.add: from
    `source_lang` (default: the header's srclang, else each <tu>'s first
    language) to `target_lang` (default: every other language). A language
    matches its regional ones (en matches en-us)."""
    root = _root(data)
    header = root.find('header')
    header_source = tm.language(header.get('srclang') if header is not None else '')
    source_lang = tm.language(source_lang) or ('' if header_source == '*all*' else header_source)
    target_lang = tm.language(target_lang)

    def matches(code, wanted):
        return code == wanted or (('-' not in wanted) and tm.main_language(code) == wanted)

    units = []
    for unit in root.iterfind('body/tu'):
        variants = _variants(unit)
        if len(variants) < 2:
            continue
        original = next((variant for variant in variants if source_lang and matches(variant[0], source_lang)),
                        None if source_lang else variants[0])
        if original is None:
            continue
        for code, text in variants:
            if code == original[0] or (target_lang and not matches(code, target_lang)):
                continue
            units.append({'source': original[1], 'target': text, 'source_lang': original[0], 'target_lang': code,
                          'project': project})
    return units


def import_file(path, source_lang=None, target_lang=None):
    """Put a TMX file's units in the memory, as an import named by the
    file's name (removable together). (how many were new, how many read)."""
    units = parse(_read_bytes(path), source_lang, target_lang)
    batch = os.path.basename(path)
    return tm.add(units, origin=tm.TMX, batch=batch), len(units)


def _tmx_date(stamp):
    """translation_memory's ISO time as TMX writes dates (YYYYMMDDThhmmssZ)."""
    try:
        moment = datetime.datetime.strptime(str(stamp), '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        return None
    return moment.strftime('%Y%m%dT%H%M%SZ')


def tag(code):
    """A language code as TMX and BCP 47 write it (en-US, zh-Hans)."""
    parts = tm.language(code).split('-')
    for index, part in enumerate(parts[1:], 1):
        parts[index] = part.upper() if len(part) == 2 else part.title() if len(part) == 4 else part
    return '-'.join(parts)


def write(units, version=''):
    """A TMX 1.4b document (bytes) of `units` (translation_memory.units)."""
    sources = {unit['source_lang'] for unit in units}
    root = ET.Element('tmx', version='1.4')
    ET.SubElement(root, 'header', {
        'creationtool': 'Subtitld', 'creationtoolversion': str(version or ''), 'datatype': 'plaintext',
        'segtype': 'block', 'adminlang': 'en', 'srclang': tag(sources.pop()) if len(sources) == 1 else '*all*',
        'o-tmf': 'Subtitld', 'creationdate': _tmx_date(tm.now()),
    })
    body = ET.SubElement(root, 'body')
    for unit in units:
        attributes = {}
        for name, key in (('creationdate', 'created'), ('lastusagedate', 'used')):
            date = _tmx_date(unit.get(key))
            if date:
                attributes[name] = date
        attributes['srclang'] = tag(unit['source_lang'])
        tu = ET.SubElement(body, 'tu', attributes)
        if unit.get('project'):
            ET.SubElement(tu, 'prop', type='x-project').text = unit['project']
        if unit.get('client'):
            ET.SubElement(tu, 'prop', type='x-client').text = unit['client']
        for code, text in ((unit['source_lang'], unit['source']), (unit['target_lang'], unit['target'])):
            tuv = ET.SubElement(tu, 'tuv', {_XML_LANG: tag(code)})
            ET.SubElement(tuv, 'seg').text = str(text)
    ET.indent(root)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='utf-8') + b'\n'


def export_file(path, source_lang=None, target_lang=None, version=''):
    """Write the memory (or the pairs asked for) to a TMX file. How many units."""
    units = tm.units(source_lang, target_lang)
    with open(path, 'wb') as tmx_file:
        tmx_file.write(write(units, version))
    return len(units)
