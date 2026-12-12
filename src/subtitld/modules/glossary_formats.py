"""Glossaries in other tools' files: CSV/TSV and TBX (modules/glossary.py
reads and writes through these by the file's extension).

CSV/TSV: one term a row. Columns, told by a header row when there is one:
the term, its translations (several separated by ";" or "|"), a note, the
words never to use (separated the same way), and whether case counts and
whether the words must stand alone ("yes"/"no"). A header whose first two
columns are language codes (en, pt-BR) names the pair; "term",
"translation(s)", "note", "forbidden", "case" and "whole word" (and their
usual other names) name the rest. Without a header the columns are in that
order. The delimiter is the file's (a .tsv's a tab); the text UTF-8, or
Windows-1252 when it is not UTF-8.

TBX: TBX-Basic as TBX v2 (<martif>, what most translation tools read and
write) and TBX v3 (ISO 30042:2019, <tbx>), both read. One concept entry
gives one term per original-language term, with the translation
language's terms as translations, except the deprecated or superseded
ones, which are words never to use; the entry's definition or note is the
term's note. Written as TBX v2 TBX-Basic. Case and whole-word are not
TBX's, so a TBX file leaves them as they are by default.
"""
import csv
import io
import os
import re
import xml.etree.ElementTree as ET

from subtitld.modules import glossary as _glossary

_XML_LANG = '{http://www.w3.org/XML/1998/namespace}lang'
_LANGUAGE_CODE = re.compile(r'^[A-Za-z]{2,3}([-_][A-Za-z0-9]{1,8})*$')
_SPLIT = re.compile(r'\s*[;|]\s*')
MAX_SIZE = 64 * 1024 * 1024

_HEADERS = {
    'source': ('term', 'terms', 'source', 'source term', 'original', 'word', 'entry'),
    'targets': ('translation', 'translations', 'target', 'targets', 'target term', 'equivalent'),
    'note': ('note', 'notes', 'comment', 'comments', 'definition', 'description', 'context'),
    'forbidden': ('forbidden', 'do not use', "don't use", 'avoid', 'never', 'deprecated', 'never use'),
    'case': ('case', 'case sensitive', 'match case', 'case-sensitive'),
    'whole_word': ('whole word', 'whole_word', 'whole words', 'whole-word'),
}
_ORDER = ('source', 'targets', 'note', 'forbidden', 'case', 'whole_word')
_YES = ('yes', 'y', 'true', '1', 'x', 'sim', 'oui', 'ja', 'sí', 'si')


def kind(path):
    """'csv', 'tbx' or 'json', by the file's extension (and its first
    bytes, for .xml and others)."""
    extension = os.path.splitext(str(path))[1].lower()
    if extension in ('.csv', '.tsv', '.tab'):
        return 'csv'
    if extension == '.tbx':
        return 'tbx'
    if extension == '.json':
        return 'json'
    try:
        with open(path, 'rb') as head_file:
            head = head_file.read(512).lstrip(b'\xef\xbb\xbf \t\r\n')
    except OSError:
        return 'json'
    if head.startswith(b'<'):
        return 'tbx'
    if head.startswith((b'{', b'[')):
        return 'json'
    return 'csv'


def _read_text(path):
    if os.path.getsize(path) > MAX_SIZE:
        raise _glossary.GlossaryError('The file is too big for a glossary')
    with open(path, 'rb') as glossary_file:
        data = glossary_file.read()
    for encoding in ('utf-8-sig', 'utf-16') if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig',):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode('cp1252', 'replace')


def _name(path):
    return os.path.splitext(os.path.basename(str(path)))[0]


def _words(value):
    return [word for word in _SPLIT.split(str(value or '').strip()) if word]


def _yes(value, default):
    value = str(value or '').strip().lower()
    return default if not value else value in _YES


# --------------------------------------------------------------------------- #
# CSV / TSV                                                                    #
# --------------------------------------------------------------------------- #
def _known_language(cell):
    """Whether a header cell is a language code Subtitld knows (en, pt-BR),
    so a first row of terms ("car", "API") is not taken for one."""
    if not _LANGUAGE_CODE.match(cell):
        return False
    from subtitld.modules import session
    main = _glossary.normal_language(cell).split('-')[0]
    return any(str(code).lower().replace('_', '-').split('-')[0] == main
               for code in session.LANGUAGE_DICT_LIST.values())


def _header(row):
    """(column of each field, source language, target language), or None
    when `row` is not a header."""
    cells = [cell.strip().lower() for cell in row]
    columns, languages = {}, []
    for index, cell in enumerate(cells):
        field = next((field for field, names in _HEADERS.items() if cell in names), None)
        if field and field not in columns:
            columns[field] = index
        elif index < 2 and _known_language(cell):
            languages.append((index, _glossary.normal_language(cell)))
    if len(languages) == 2 and 'source' not in columns and 'targets' not in columns:
        columns['source'], columns['targets'] = languages[0][0], languages[1][0]
        return columns, languages[0][1], languages[1][1]
    if 'source' in columns or 'targets' in columns:
        return columns, None, None
    return None


def read_csv(text, name='glossary', delimiter=None):
    """A glossary (not yet validated) of CSV or TSV text."""
    if delimiter is None:
        sample = text[:20000]
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=',;\t').delimiter
        except csv.Error:
            delimiter = '\t' if '\t' in sample else ','
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(cell.strip() for cell in row)]
    source_language = target_language = None
    columns = {field: index for index, field in enumerate(_ORDER)}
    if rows:
        found = _header(rows[0])
        if found:
            columns, source_language, target_language = found
            rows = rows[1:]

    def cell(row, field):
        index = columns.get(field)
        return row[index] if index is not None and index < len(row) else ''

    terms = []
    for row in rows:
        terms.append({
            'source': cell(row, 'source').strip(), 'targets': _words(cell(row, 'targets')),
            'note': cell(row, 'note').strip(), 'forbidden': _words(cell(row, 'forbidden')),
            'case': _yes(cell(row, 'case'), False), 'whole_word': _yes(cell(row, 'whole_word'), True),
        })
    return {'name': name, 'source_language': source_language or '*', 'target_language': target_language or '*',
            'terms': terms}


def write_csv(glossary, delimiter=','):
    """A glossary as CSV (or TSV) text, with a header that names its
    languages when it has them."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator='\r\n')
    source, target = glossary.get('source_language') or '*', glossary.get('target_language') or '*'
    first = [source, target] if '*' not in (source, target) else ['term', 'translations']
    writer.writerow(first + ['note', 'forbidden', 'case', 'whole word'])
    for term in glossary.get('terms') or ():
        writer.writerow([term.get('source', ''), '; '.join(term.get('targets') or ()), term.get('note', ''),
                         '; '.join(term.get('forbidden') or ()), 'yes' if term.get('case') else 'no',
                         'yes' if term.get('whole_word', True) else 'no'])
    return out.getvalue()


# --------------------------------------------------------------------------- #
# TBX                                                                          #
# --------------------------------------------------------------------------- #
def _local(tag):
    return str(tag).rsplit('}', 1)[-1]


def _children(element, *names):
    return [child for child in element if _local(child.tag) in names]


def _language(element):
    code = _glossary.normal_language(element.get(_XML_LANG) or element.get('lang') or '')
    return '' if code in ('und', 'mul', 'zxx') else code


def _text_of(element):
    return re.sub(r'\s+', ' ', ''.join(element.itertext())).strip()


def _term_holders(language_section):
    """(term, its administrative status) for each term of a <langSet> or
    <langSec>: v2 <tig>/<ntig>, v3 <termSec>."""
    found = []
    for holder in _children(language_section, 'tig', 'ntig', 'termSec'):
        term = next((node for node in holder.iter() if _local(node.tag) == 'term'), None)
        if term is None or not _text_of(term):
            continue
        status = ''
        for note in holder.iter():
            if _local(note.tag) == 'termNote' and note.get('type') in ('administrativeStatus',
                                                                         'normativeAuthorization'):
                status = _text_of(note).lower()
        found.append((_text_of(term), status))
    return found


def read_tbx(data, name='glossary', source_language=None, target_language=None):
    """A glossary (not yet validated) of TBX v2 or v3 (bytes or text)."""
    if isinstance(data, str):
        data = data.encode('utf-8')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise _glossary.GlossaryError(f'Not well-formed XML: {error}') from error
    if _local(root.tag) not in ('martif', 'tbx'):
        raise _glossary.GlossaryError(f'Not a TBX document: its root is <{_local(root.tag)}>')
    entries = [node for node in root.iter() if _local(node.tag) in ('termEntry', 'conceptEntry')]
    counts, first = {}, None
    for entry in entries:
        for section in _children(entry, 'langSet', 'langSec'):
            code = _language(section)
            if code:
                counts[code] = counts.get(code, 0) + 1
                first = first or code
    source = _glossary.normal_language(source_language) or _language(root) or first or ''
    if source not in counts:
        # en for en-us; a language with no entries (a file of words never to use) stays.
        source = next((code for code in counts if code.split('-')[0] == source.split('-')[0]), source)
    others = sorted((code for code in counts if code != source), key=lambda code: -counts[code])
    target = _glossary.normal_language(target_language) or (others[0] if others else '')
    if target and target not in counts:
        target = next((code for code in others if code.split('-')[0] == target.split('-')[0]), target)
    for header in root.iter():
        if _local(header.tag) == 'title' and _text_of(header):
            name = _text_of(header)[:200] if name == 'glossary' else name
            break
    terms = []
    for entry in entries:
        note = ''
        for node in entry:
            if _local(node.tag) in ('note', 'descrip', 'descripGrp') and not note:
                note = _text_of(node)
        sources, targets, forbidden = [], [], []
        for section in _children(entry, 'langSet', 'langSec'):
            code = _language(section)
            for term, status in _term_holders(section):
                bad = status.startswith(('deprecated', 'superseded')) or status in ('forbidden', 'notrecommended')
                if code == source and not bad:
                    sources.append(term)
                elif code == target:
                    (forbidden if bad else targets).append(term)
            if not note:
                note = next((_text_of(node) for node in section if _local(node.tag) in ('note', 'descrip')), '')
        for term in sources or ([''] if forbidden else []):
            terms.append({'source': term, 'targets': targets, 'forbidden': forbidden, 'note': note})
    return {'name': name, 'source_language': source or '*', 'target_language': target or '*', 'terms': terms}


def write_tbx(glossary):
    """A glossary as TBX v2 TBX-Basic (bytes)."""
    source = glossary.get('source_language') or '*'
    target = glossary.get('target_language') or '*'
    source, target = ('und' if source == '*' else source), ('und' if target == '*' else target)
    root = ET.Element('martif', {'type': 'TBX-Basic', _XML_LANG: source})
    header = ET.SubElement(root, 'martifHeader')
    description = ET.SubElement(ET.SubElement(header, 'fileDesc'), 'titleStmt')
    ET.SubElement(description, 'title').text = glossary.get('name') or glossary.get('id') or 'glossary'
    if glossary.get('client'):
        ET.SubElement(ET.SubElement(ET.SubElement(header, 'fileDesc'), 'sourceDesc'), 'p').text = glossary['client']
    ET.SubElement(ET.SubElement(header, 'encodingDesc'), 'p', type='XCSURI').text = 'TBXBasicXCSV02.xcs'
    body = ET.SubElement(ET.SubElement(root, 'text'), 'body')
    for term in glossary.get('terms') or ():
        entry = ET.SubElement(body, 'termEntry', id='t-' + str(term.get('id') or _glossary.new_id()))
        if term.get('note'):
            ET.SubElement(entry, 'note').text = term['note']
        if term.get('source'):
            tig = ET.SubElement(ET.SubElement(entry, 'langSet', {_XML_LANG: source}), 'tig')
            ET.SubElement(tig, 'term').text = term['source']
        if term.get('targets') or term.get('forbidden'):
            section = ET.SubElement(entry, 'langSet', {_XML_LANG: target})
            for word, status in [(word, 'preferredTerm-admn-sts' if index == 0 else 'admittedTerm-admn-sts')
                                 for index, word in enumerate(term.get('targets') or ())] + \
                                [(word, 'deprecatedTerm-admn-sts') for word in term.get('forbidden') or ()]:
                tig = ET.SubElement(section, 'tig')
                ET.SubElement(tig, 'term').text = word
                ET.SubElement(tig, 'termNote', type='administrativeStatus').text = status
    ET.indent(root)
    return (b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE martif SYSTEM "TBXBasiccoreStructV02.dtd">\n'
            + ET.tostring(root, encoding='utf-8') + b'\n')


# --------------------------------------------------------------------------- #
# Files                                                                        #
# --------------------------------------------------------------------------- #
def read_file(path, source_language=None, target_language=None):
    """A glossary (not yet validated) of a CSV, TSV or TBX file."""
    if kind(path) == 'tbx':
        if os.path.getsize(path) > MAX_SIZE:
            raise _glossary.GlossaryError('The file is too big for a glossary')
        with open(path, 'rb') as tbx_file:
            return read_tbx(tbx_file.read(), _name(path), source_language, target_language)
    text = _read_text(path)
    delimiter = '\t' if os.path.splitext(str(path))[1].lower() in ('.tsv', '.tab') else None
    data = read_csv(text, _name(path), delimiter)
    if source_language and data['source_language'] == '*':
        data['source_language'] = source_language
    if target_language and data['target_language'] == '*':
        data['target_language'] = target_language
    return data


def write_file(glossary, path):
    found = kind(path) if os.path.splitext(str(path))[1] else 'json'
    if found == 'tbx':
        with open(path, 'wb') as tbx_file:
            tbx_file.write(write_tbx(glossary))
    else:
        delimiter = '\t' if os.path.splitext(str(path))[1].lower() in ('.tsv', '.tab') else ','
        with open(path, 'w', encoding='utf-8-sig', newline='') as csv_file:
            csv_file.write(write_csv(glossary, delimiter))
