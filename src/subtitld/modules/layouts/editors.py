"""Batch E: the editors' layouts: Final Cut Pro 7's text generators in its
XML (xmeml), and the text clips and chapter markers of the early FCPXML
versions that modules.fcpxml does not read (it reads captions and titles).

Final Cut Pro 7 (xmeml)
    An <xmeml> sequence whose video track holds a <generatoritem> a
    subtitle: a text generator ("Text", or "Outline Text") with the
    subtitle's <start> and <end> in frames of the item's <rate> (its
    <timebase>, 1000/1001 of it when <ntsc> is TRUE), the words in the
    effect's "str" parameter (line breaks as carriage returns) and its
    style (plain, bold, italic, bold/italic) in a "style" or "fontstyle"
    parameter's list. Subtitle Edit writes three shapes of it: an "Outline
    Text" generator (its FinalCutProXml), a bare "Text" one (its Final Cut
    Pro Test Xml) and a "Text" one as Final Cut Pro exports it, with its
    logging info and motion filter, in a second video track (Test2). Each
    is read by any of the three; each is written as its own.

    The pictures Subtitld writes in xmeml (FCPIMAGE) are clip items of
    PNG files, never text generators: these layouts take no such file.

FCPXML 1.3 and 1.4 text clips
    A <video> element a subtitle, a generator ("Basic Subtitles") whose
    "Text" <param> holds the words, inside a clip of the storyline. 1.3
    puts the project at the document's root, 1.4 inside a library and an
    event. Subtitle Edit starts each clip where its offset is and reads
    the offset as the time on the timeline; Subtitld writes them that
    way, in one clip from the timeline's start, so Final Cut Pro puts
    them at the same times.

FCPXML chapter markers
    <chapter-marker>s of a clip: a chapter each, its title in `value`,
    from `start` for `duration` (Subtitle Edit's Final Cut Pro X Chapter
    Marker).
"""
import uuid
import xml.etree.ElementTree as ET
from fractions import Fraction

from subtitld.modules import markup
from subtitld.modules.layouts import Layout, common, register

# ------------------------------------------------------------ shared helpers


def _parse(text):
    try:
        return ET.fromstring(text.lstrip('﻿').encode('utf-8'))
    except ET.ParseError as error:
        raise ValueError(f'not XML: {error}') from error


def _head(text, size=4096):
    return text.lstrip('﻿')[:size]


def _style_of(segment):
    """Final Cut Pro 7's style number for a subtitle: 1 plain, 2 bold, 3
    italic, 4 bold and italic, as the whole of its text is."""
    _lead, rest = markup.split_lead(str(segment.get('text') or ''))
    runs = [style for run, style in markup.without_readings(markup.spans(rest)) if run.strip()]
    italic = bool(runs) and all(style.italic for style in runs)
    bold = bool(runs) and all(style.bold for style in runs)
    return 4 if italic and bold else 3 if italic else 2 if bold else 1


def _styled(text, style_name):
    style_name = (style_name or '').strip().lower()
    if style_name in ('bold', 'bold/italic'):
        text = f'<b>{text}</b>'
    if style_name in ('italic', 'bold/italic'):
        text = f'<i>{text}</i>'
    return text


# ------------------------------------------------------ Final Cut Pro 7 text

_TEXT_PARAMETERS = ('str', 'str1', 'str2', 'sourcetext', 'text')
_STYLES = ('Plain', 'Bold', 'Italic', 'Bold/Italic')
# Line breaks in a generator's text: carriage returns, which a parser would
# fold into line feeds unless written as a reference. A placeholder stands
# for one until the document is text.
_BREAK = ''


def _rate(rate, fallback):
    """The frames a second of an xmeml <rate>: its timebase, NTSC's 1000/1001
    of it when <ntsc> says TRUE."""
    if rate is None or not (rate.findtext('timebase') or '').strip():
        return fallback
    timebase = float(rate.findtext('timebase'))
    ntsc = (rate.findtext('ntsc') or '').strip().upper() == 'TRUE'
    return timebase * 1000.0 / 1001.0 if ntsc else timebase


def _generator_text(item):
    """(words, style name) of a text generator, or ('', '')."""
    effect = item.find('effect')
    if effect is None:
        return '', ''
    parameters = {}
    for parameter in effect.findall('parameter'):
        parameters.setdefault((parameter.findtext('parameterid') or '').strip(), []).append(parameter)
    words = ''
    for name in _TEXT_PARAMETERS:
        words = ''.join(parameter.findtext('value') or '' for parameter in parameters.get(name, []))
        if words:
            break
    style_name = ''
    for name in ('style', 'fontstyle'):
        for parameter in parameters.get(name, []):
            try:
                number = int((parameter.findtext('value') or '').strip())
            except ValueError:
                continue
            entries = parameter.findall('valuelist/valueentry')
            if 0 < number <= len(entries):
                style_name = entries[number - 1].findtext('name') or ''
        if style_name.strip().lower() not in ('', 'plain'):
            break
    return words.replace('\r\n', '\n').replace('\r', '\n'), style_name


def _generators(root):
    """The text generators of a document, those switched off left out."""
    return [item for track in root.iter('track') for item in track.findall('generatoritem')
            if (item.findtext('enabled') or 'TRUE').strip().upper() != 'FALSE']


def _xmeml_root(text):
    """The <xmeml> root of a document of text generators, else None."""
    if '<xmeml' not in _head(text) or '<generatoritem' not in text:
        return None
    root = _parse(text)
    if root.tag != 'xmeml':
        return None
    if not any(_generator_text(item)[0].strip() for item in _generators(root)):
        return None
    return root


def _read_xmeml(text, fps):
    root = _xmeml_root(text)
    if root is None:
        raise ValueError('no text generators')
    sequence = root.find('sequence')
    rate = _rate(sequence.find('rate') if sequence is not None else None, fps)
    segments = []
    for item in _generators(root):
        words, style_name = _generator_text(item)
        lines = [line.strip() for line in words.split('\n') if line.strip()]
        if not lines:
            continue
        item_rate = _rate(item.find('rate'), rate)
        start = float(item.findtext('start') or 0) / item_rate
        end = float(item.findtext('end') or 0) / item_rate
        segments.append({'start': common.rounded(start), 'end': common.rounded(end),
                         'text': _styled('\n'.join(lines), style_name)})
    if not segments:
        raise ValueError('no subtitles')
    return segments


def _shape(item):
    """Which of the three ways of writing a generator `item` is."""
    if item.find('logginginfo') is not None or item.find('filter') is not None:
        return 'export'
    if (item.findtext('effect/effectid') or '').strip() == 'Text':
        return 'text'
    return 'outline'


def _sniffer(shape):
    def sniff(text, _extension):
        root = _xmeml_root(text)
        if root is None:
            return False
        items = [item for item in _generators(root) if _generator_text(item)[0].strip()]
        return _shape(items[0]) == shape
    return sniff


def _element(parent, tag, text=None, **attributes):
    element = ET.SubElement(parent, tag, attributes)
    if text is not None:
        element.text = str(text)
    return element


def _rate_element(parent, timebase, ntsc):
    rate = _element(parent, 'rate')
    _element(rate, 'ntsc', 'TRUE' if ntsc else 'FALSE')
    _element(rate, 'timebase', timebase)
    return rate


def _parameter(effect, parameter_id, name, value=None, low=None, high=None, entries=None):
    """An effect's parameter: a value (text, or {child: text} for a point or
    a colour), its range and the names of a list's entries."""
    parameter = _element(effect, 'parameter')
    _element(parameter, 'parameterid', parameter_id)
    _element(parameter, 'name', name)
    if low is not None:
        _element(parameter, 'valuemin', low)
        _element(parameter, 'valuemax', high)
    if entries:
        listing = _element(parameter, 'valuelist')
        for number, entry in enumerate(entries, 1):
            item = _element(listing, 'valueentry')
            _element(item, 'name', entry)
            _element(item, 'value', number)
    if isinstance(value, dict):
        holder = _element(parameter, 'value')
        for key, part in value.items():
            _element(holder, key, part)
    elif value is not None:
        _element(parameter, 'value', value)
    return parameter


def _white(alpha=255):
    return {'alpha': alpha, 'red': 255, 'green': 255, 'blue': 255}


def _effect_head(item, name, effect_id, category, kind):
    effect = _element(item, 'effect')
    for tag, value in (('name', name), ('effectid', effect_id), ('effectcategory', category),
                       ('effecttype', kind), ('mediatype', 'video')):
        _element(effect, tag, value)
    return effect


def _outline_effect(item, words, style):
    effect = _effect_head(item, 'Outline Text', 'Outline Text', 'Text', 'generator')
    _parameter(effect, 'part1', 'Text Settings', '')
    _parameter(effect, 'str', 'Text', words)
    _parameter(effect, 'font', 'Font', 'Lucida Grande')
    _parameter(effect, 'style', 'Style', style, 1, 4, _STYLES)
    _parameter(effect, 'align', 'Alignment', 2, 1, 3, ('Left', 'Center', 'Right'))
    for parameter_id, name, value, low, high in (
            ('size', 'Size', 18, 0, 200), ('track', 'Tracking', 1, 0, 100), ('lead', 'Leading', 0, -100, 100),
            ('aspect', 'Aspect', 1, 0, 4), ('linewidth', 'Line Width', 20, 0, 200),
            ('linesoft', 'Line Softness', 5, 0, 100), ('textopacity', 'Text Opacity', 100, 0, 100)):
        _parameter(effect, parameter_id, name, value, low, high)
    _parameter(effect, 'center', 'Center', {'horiz': '0.00833333', 'vert': '0.390741'})
    _parameter(effect, 'textcolor', 'Text Color', _white())
    _parameter(effect, 'supertext', 'Text Graphic')
    _parameter(effect, 'linecolor', 'Line Color', {'alpha': 255, 'red': 0, 'green': 0, 'blue': 0})
    _parameter(effect, 'part2', 'Background Settings', '')
    for parameter_id, name, low in (('xscale', 'Horizontal Size', 0), ('yscale', 'Vertical Size', 0),
                                    ('xoffset', 'Horizontal Offset', -100), ('yoffset', 'Vertical Offset', -100)):
        _parameter(effect, parameter_id, name, 0, low, 200 if low == 0 else 100)
    _parameter(effect, 'backcolor', 'Back Color', _white())
    _parameter(effect, 'superback', 'Back Graphic')
    _parameter(effect, 'crop', 'Crop', 'FALSE')
    _parameter(effect, 'autokern', 'Auto Kerning', 'TRUE')


def _text_effect(item, words, style, exported):
    effect = _effect_head(item, 'Text', 'Text', 'Text', 'generator')
    _parameter(effect, 'str', 'Text', words)
    _parameter(effect, 'fontname', 'Font', 'Lucida Grande' if exported else 'Arial')
    _parameter(effect, 'fontsize', 'Size', 18 if exported else 32, 0, 1000)
    _parameter(effect, 'fontstyle', 'Style', style, 1, 4, _STYLES)
    _parameter(effect, 'fontalign', 'Alignment', 2, 1, 3, ('Left', 'Center', 'Right'))
    _parameter(effect, 'fontcolor', 'Font Color', _white())
    _parameter(effect, 'origin', 'Origin', {'horiz': 0, 'vert': 0 if exported else '0.233854'})
    if exported:
        _parameter(effect, 'fonttrack', 'Tracking', 1, -200, 200)
        _parameter(effect, 'leading', 'Leading', 0, -100, 100)
        _parameter(effect, 'aspect', 'Aspect', 1, '0.1', 5)
        _parameter(effect, 'autokern', 'Auto Kerning', 'TRUE')
        _parameter(effect, 'subpixel', 'Use Subpixel', 'TRUE')


def _motion_filter(item):
    effect = _effect_head(_element(item, 'filter'), 'Basic Motion', 'basic', 'motion', 'motion')
    _parameter(effect, 'scale', 'Scale', 100, 0, 1000)
    _parameter(effect, 'rotation', 'Rotation', 0, -8640, 8640)
    _parameter(effect, 'center', 'Center', {'horiz': '0.00470958', 'vert': '0.396648'})
    _parameter(effect, 'centerOffset', 'Anchor Point', {'horiz': 0, 'vert': 0})


def _generator(track, shape, number, segment, fps, timebase, ntsc):
    """A subtitle's generator item, as `shape` writes it."""
    name = 'Outline Text' if shape == 'outline' else 'Text'
    item = _element(track, 'generatoritem', id=f'{name}{number}')
    _element(item, 'name', name)
    _element(item, 'duration', 0 if shape == 'text' else 3000)
    _rate_element(item, timebase, ntsc)
    first = common.to_frames(segment['start'], fps)
    last = max(first, common.to_frames(segment['end'], fps))
    if shape != 'text':
        _element(item, 'in', 1380)
        _element(item, 'out', 1380 + last - first)
    _element(item, 'start', first)
    _element(item, 'end', last)
    words = _BREAK.join(common.lines(segment))
    style = _style_of(segment)
    if shape == 'outline':
        for tag, value in (('enabled', 'TRUE'), ('anamorphic', 'FALSE'), ('alphatype', 'black'),
                           ('masterclipid', f'Outline Text{number}')):
            _element(item, tag, value)
        _outline_effect(item, words, style)
    elif shape == 'text':
        _text_effect(item, words, style, exported=False)
        return
    else:
        _element(item, 'anamorphic', 'FALSE')
        _element(item, 'alphatype', 'black')
        logging = _element(item, 'logginginfo')
        for tag in ('scene', 'shottake', 'lognote'):
            _element(logging, tag)
        _element(logging, 'good', 'FALSE')
        _element(_element(item, 'labels'), 'label2')
        comments = _element(item, 'comments')
        for count in range(1, 5):
            _element(comments, f'mastercomment{count}')
        _text_effect(item, words, style, exported=True)
        _motion_filter(item)
    _element(_element(item, 'sourcetrack'), 'mediatype', 'video')


def _write_xmeml(shape):
    def write(segments, fps):
        fps = float(fps or common.DEFAULT_FPS)
        timebase = int(round(fps))
        ntsc = abs(timebase - fps) > 0.001
        shown = [segment for segment in segments if common.lines(segment)]
        duration = common.to_frames(max([float(segment['end']) for segment in shown] + [0]), fps)
        root = ET.Element('xmeml', version='5')
        sequence = _element(root, 'sequence', id='Subtitles')
        _element(sequence, 'uuid', str(uuid.uuid4()).upper())
        _element(sequence, 'updatebehavior', 'add')
        _element(sequence, 'name', 'Subtitles')
        _element(sequence, 'duration', duration)
        _rate_element(sequence, timebase, ntsc)
        timecode = _element(sequence, 'timecode')
        _rate_element(timecode, timebase, ntsc)
        for tag, value in (('string', '00:00:00:00'), ('frame', 0), ('source', 'source'), ('displayformat', 'NDF')):
            _element(timecode, tag, value)
        _element(sequence, 'in', -1 if shape == 'export' else 0)
        _element(sequence, 'out', -1 if shape == 'export' else duration)
        video = _element(_element(sequence, 'media'), 'video')
        characteristics = _element(_element(video, 'format'), 'samplecharacteristics')
        for tag, value in (('width', 1920), ('height', 1080), ('anamorphic', 'FALSE'), ('pixelaspectratio', 'Square'),
                           ('fielddominance', 'none')):
            _element(characteristics, tag, value)
        _rate_element(characteristics, timebase, ntsc)
        _element(characteristics, 'colordepth', 24)
        if shape == 'export':
            # Final Cut Pro's export: the text on the second video track.
            empty = _element(video, 'track')
            _element(empty, 'enabled', 'TRUE')
            _element(empty, 'locked', 'FALSE')
        track = _element(video, 'track')
        for number, segment in enumerate(shown, 1):
            _generator(track, shape, number, segment, fps, timebase, ntsc)
        ET.indent(root, space='  ')
        body = ET.tostring(root, encoding='unicode').replace(_BREAK, '&#13;')
        return '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE xmeml>\n' + body + '\n'
    return write


register(Layout(
    id='FCP7TEXTEXPORT', name='Final Cut Pro 7 XML, text generators as Final Cut Pro exports them',
    extensions=('xml',), sniff=_sniffer('export'), read=_read_xmeml, write=_write_xmeml('export'),
    se_class=('FinalCutProTest2Xml',), family='editors', stage='first', frames=True))
register(Layout(
    id='FCP7TEXT', name='Final Cut Pro 7 XML, text generators',
    extensions=('xml',), sniff=_sniffer('text'), read=_read_xmeml, write=_write_xmeml('text'),
    se_class=('FinalCutProTestXml',), family='editors', stage='first', frames=True))
register(Layout(
    id='FCP7OUTLINETEXT', name='Final Cut Pro 7 XML, outline text generators',
    extensions=('xml',), sniff=_sniffer('outline'), read=_read_xmeml, write=_write_xmeml('outline'),
    se_class=('FinalCutProXml',), family='editors', stage='first', frames=True))


# ------------------------------------------------------- FCPXML text clips

_TEXT_KEY = '9999/999166889/999166904/2/369'


def _time(value):
    value = (value or '').strip()
    if not value.endswith('s'):
        return None
    try:
        return Fraction(value[:-1])
    except (ValueError, ZeroDivisionError):
        return None


def _fcpxml_root(text):
    if '<fcpxml' not in _head(text):
        return None
    root = _parse(text)
    return root if root.tag == 'fcpxml' else None


def _parents(root):
    return {child: parent for parent in root.iter() for child in parent}


def _text_clips(root):
    """[(video, its Text)] of a document: the generator clips with a Text
    parameter."""
    found = []
    for video in root.iter('video'):
        param = next((param for param in video.findall('param') if param.get('name') == 'Text'), None)
        if param is not None and (param.get('value') or '').strip():
            found.append((video, param.get('value')))
    return found


def _tc_start(root):
    sequence = root.find('.//sequence')
    return (_time(sequence.get('tcStart')) if sequence is not None else None) or Fraction(0)


def _in_parent(element, parents, tc_start, attribute='offset'):
    """The time on the timeline of `element`'s offset (or start) in its
    parent's time, as Final Cut Pro reads it."""
    parent = parents.get(element)
    base = Fraction(0)
    if parent is not None and parent.tag != 'spine':
        base = (_time(parent.get('offset')) or Fraction(0)) - (_time(parent.get('start')) or Fraction(0))
    return base + (_time(element.get(attribute)) or Fraction(0)) - tc_start


def _clips_sniffer(at_root):
    def sniff(text, _extension):
        root = _fcpxml_root(text)
        if root is None or root.find('.//title') is not None or root.find('.//caption') is not None:
            return False
        return bool(_text_clips(root)) and (root.find('project') is not None) == at_root
    return sniff


def _read_clips(text, _fps):
    root = _fcpxml_root(text)
    if root is None:
        raise ValueError('not FCPXML')
    clips = _text_clips(root)
    if not clips:
        raise ValueError('no text clips')
    parents = _parents(root)
    tc_start = _tc_start(root)
    # Subtitle Edit starts every clip at its offset and means the offset as
    # the time on the timeline; Final Cut Pro means it in the parent's time.
    on_timeline = all(video.get('start') == video.get('offset') for video, _words in clips)
    segments = []
    for video, words in clips:
        start = ((_time(video.get('offset')) or Fraction(0)) - tc_start if on_timeline
                 else _in_parent(video, parents, tc_start))
        end = start + (_time(video.get('duration')) or Fraction(0))
        lines = [line.strip() for line in words.replace('\r\n', '\n').split('\n') if line.strip()]
        segments.append({'start': common.rounded(float(start)), 'end': common.rounded(float(end)),
                         'text': '\n'.join(lines)})
    return segments


def _fcpxml_time(fps):
    """(a function writing seconds as an FCPXML time on the frames of
    `fps`, the frame's duration)."""
    fps = float(fps or common.DEFAULT_FPS)
    whole = int(round(fps))
    numerator, denominator = (1001, whole * 1000) if abs(whole - fps) > 0.001 else (100, whole * 100)

    def when(seconds):
        count = max(0, int(round(Fraction(float(seconds)).limit_denominator(10 ** 6) * denominator / numerator)))
        value = count * numerator
        return f'{value // denominator}s' if value % denominator == 0 else f'{value}/{denominator}s'
    return when, f'{numerator}/{denominator}s'


def _project(version, at_root, fps, effect_name, effect_uid):
    """(document root, sequence) of an empty FCPXML project: at the root of
    the document (before 1.4) or in a library's event."""
    _when, frame = _fcpxml_time(fps)
    root = ET.Element('fcpxml', version=version)
    holder = ET.SubElement(root, 'project', name='Subtitles') if at_root else root
    resources = ET.SubElement(holder, 'resources')
    ET.SubElement(resources, 'format', id='r1', frameDuration=frame, width='1920', height='1080')
    ET.SubElement(resources, 'effect', id='r2', name=effect_name, uid=effect_uid)
    if not at_root:
        event = ET.SubElement(ET.SubElement(root, 'library'), 'event', name='Subtitles')
        holder = ET.SubElement(event, 'project', name='Subtitles')
    sequence = ET.SubElement(holder, 'sequence', format='r1', tcStart='0s', tcFormat='NDF', audioLayout='stereo',
                             audioRate='48k')
    return root, sequence


def _document(root):
    ET.indent(root, space='  ')
    return ('<?xml version="1.0" encoding="utf-8" standalone="no"?>\n<!DOCTYPE fcpxml>\n'
            + ET.tostring(root, encoding='unicode') + '\n')


def _write_clips(version, at_root):
    def write(segments, fps):
        when, _frame = _fcpxml_time(fps)
        shown = [segment for segment in segments if common.lines(segment)]
        length = when(max([float(segment['end']) for segment in shown] + [1.0]))
        root, sequence = _project(version, at_root, fps, 'Basic Subtitles',
                                  '~/Generators.localized/Basic Subtitles.motn')
        sequence.set('duration', length)
        clip = ET.SubElement(ET.SubElement(sequence, 'spine'), 'clip', name='Subtitles', offset='0s', start='0s',
                             duration=length)
        for segment in shown:
            words = common.joined(segment)
            video = ET.SubElement(clip, 'video', {
                'name': words, 'lane': '1', 'offset': when(segment['start']), 'ref': 'r2',
                'duration': when(max(0.0, float(segment['end']) - float(segment['start']))),
                'start': when(segment['start'])})
            ET.SubElement(video, 'param', name='Text', key=_TEXT_KEY, value=words)
        return _document(root)
    return write


register(Layout(
    id='FCPXML13TEXT', name='Final Cut Pro XML 1.3, text clips',
    extensions=('fcpxml',), sniff=_clips_sniffer(True), read=_read_clips, write=_write_clips('1.3', True),
    se_class=('FinalCutProXml13',), family='editors', stage='first'))
register(Layout(
    id='FCPXML14TEXT', name='Final Cut Pro XML 1.4, text clips',
    extensions=('fcpxml',), sniff=_clips_sniffer(False), read=_read_clips, write=_write_clips('1.4', False),
    se_class=('FinalCutProXml14',), family='editors', stage='first'))


# --------------------------------------------------- FCPXML chapter markers

def _markers(root):
    return [marker for marker in root.iter('chapter-marker') if (marker.get('value') or '').strip()]


def _sniff_markers(text, _extension):
    root = _fcpxml_root(text)
    if root is None or root.find('.//title') is not None or root.find('.//caption') is not None:
        return False
    return bool(_markers(root)) and not _text_clips(root)


def _read_markers(text, _fps):
    root = _fcpxml_root(text)
    if root is None:
        raise ValueError('not FCPXML')
    parents = _parents(root)
    tc_start = _tc_start(root)
    segments = []
    for marker in _markers(root):
        # A marker's start is in its clip's time.
        start = _in_parent(marker, parents, tc_start, 'start')
        duration = _time(marker.get('duration')) or Fraction(0)
        segments.append({'start': common.rounded(float(start)), 'end': common.rounded(float(start + duration)),
                         'text': common.html_text(marker.get('value').replace('\u2028', '\n'))})
    if not segments:
        raise ValueError('no chapter markers')
    return segments


def _write_markers(segments, fps):
    when, _frame = _fcpxml_time(fps)
    shown = [segment for segment in segments if common.lines(segment)]
    length = when(max([float(segment['end']) for segment in shown] + [1.0]))
    root, sequence = _project('1.2', True, fps, 'Custom', '.../Titles.localized/Custom.moti')
    sequence.set('duration', length)
    clip = ET.SubElement(ET.SubElement(sequence, 'spine'), 'clip', name='Chapters', offset='0s', start='0s',
                         duration=length, tcFormat='NDF')
    ET.SubElement(clip, 'video', offset='0s', ref='r2', duration=length)
    for segment in shown:
        ET.SubElement(clip, 'chapter-marker', {
            'duration': when(max(0.0, float(segment['end']) - float(segment['start']))),
            'start': when(segment['start']), 'value': common.joined(segment, ' '), 'posterOffset': '0s'})
    return _document(root)


register(Layout(
    id='FCPXMLCHAPTERS', name='Final Cut Pro XML chapter markers',
    extensions=('fcpxml',), sniff=_sniff_markers, read=_read_markers, write=_write_markers,
    se_class=('FinalCutProXCM',), family='editors', stage='first', kind='chapters'))
