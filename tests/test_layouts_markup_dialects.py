"""The XML and HTML dialects of modules.layouts.markup_dialects, for what
Subtitle Edit's own files (tests/formats_se, held by test_formats_se.py)
do not show: the layouts Subtitle Edit only reads (NKH cue points, the
dl/dd page), other frame rates and the rates files declare, positions and
styling written and read back, header variants, text that needs escaping,
and the XML of other formats none of these may take.

Standalone script, like the other suites here.

    python tests/test_layouts_markup_dialects.py
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import file_io, layouts, session
from subtitld.modules.layouts import markup_dialects as md

SCRATCH = Path(tempfile.mkdtemp())
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def cues(text, layout_id, fps=25.0):
    return [(s['start'], s['end'], s['text']) for s in layouts.read_data(text, layouts.load()[layout_id], fps)]


def round_trip(layout_id, segments, fps=25.0):
    return cues(layouts.write(segments, layout_id, fps), layout_id, fps)


def detected(text, extension='xml'):
    """The layout that takes `text` saved as a file, at either stage."""
    path = SCRATCH / f'sample{len(list(SCRATCH.iterdir()))}.{extension}'
    path.write_text(text, encoding='utf-8')
    found = layouts.detect(str(path), 'first') or layouts.detect(str(path), 'last')
    return found.id if found else None


def opened(text, extension='xml'):
    path = SCRATCH / f'opened{len(list(SCRATCH.iterdir()))}.{extension}'
    path.write_text(text, encoding='utf-8')
    session.FORMAT = {}
    session.VIDEO = {'framerate': 25.0}
    try:
        return file_io.process_subtitles_file(str(path))[1]
    except Exception as error:      # noqa: BLE001 - which reader refused is what is checked
        return type(error).__name__


SAMPLE = [{'start': 1.0, 'end': 3.52, 'text': 'Hello world.'},
          {'start': 4.0, 'end': 6.24, 'text': 'Two lines here,\nsecond line.'}]

print('Layouts Subtitle Edit only reads')
NKH = '''<?xml version="1.0" encoding="utf-8"?>
<cuepoints>
  <cuepoint time="1.5"><subtitle>First line</subtitle></cuepoint>
  <cuepoint time="3.25"/>
  <cuepoint time="4"><subtitle>Second</subtitle></cuepoint>
</cuepoints>'''
check('NKH cue points: detected', detected(NKH), 'NKHCUEPOINTS')
check('NKH cue points: an empty cue point ends the one before', cues(NKH, 'NKHCUEPOINTS'),
      [(1.5, 3.25, 'First line'), (4.0, 6.0, 'Second')])
DLDD = '<dl><dt>Speaker</dt><dd><span data-time="1000">Hello there.</span><span data-time="1500">Again.</span></dd></dl>'
check('dl/dd: detected as .html', detected(DLDD, 'html'), 'DLDDHTML')
check('dl/dd: each until the next, a millisecond apart', cues(DLDD, 'DLDDHTML'),
      [(1.0, 1.499, 'Hello there.'), (1.5, 2.5, 'Again.')])
CHAPTERS = '''<?xml version="1.0"?>
<Chapters><EditionEntry>
  <ChapterAtom><ChapterTimeStart>00:00:00.5</ChapterTimeStart>
    <ChapterDisplay><ChapterString>Intro</ChapterString><ChapterLanguage>eng</ChapterLanguage></ChapterDisplay>
    <ChapterAtom><ChapterTimeStart>00:01:00.000000000</ChapterTimeStart>
      <ChapterDisplay><ChapterString>Inside</ChapterString></ChapterDisplay></ChapterAtom>
  </ChapterAtom>
</EditionEntry></Chapters>'''
check('Matroska chapters: millisecond and nanosecond times, nested atoms', cues(CHAPTERS, 'MATROSKACHAPTERS'),
      [(0.5, 60.0, 'Intro'), (60.0, 64.0, 'Inside')])
check('Matroska chapters: read only, a chapter list', (layouts.load()['MATROSKACHAPTERS'].write,
                                                       layouts.load()['MATROSKACHAPTERS'].kind), (None, 'chapters'))

print('Frame rates')
for layout_id in ('EEG708XML', 'FILMEDITXML', 'ESUBXF', 'ORESMEDOCX', 'MSOFFICEWORKBOOK', 'MEDIATRANSDATA',
                  'XMPMARKERS', 'CCTVSEQUENCE'):
    got = round_trip(layout_id, [{'start': 1.5, 'end': 3.0, 'text': 'At thirty.'},
                                 {'start': 61.2, 'end': 63.4, 'text': 'Later.'}], fps=30.0)
    # Oresme's table says when the last one starts only.
    want = [(1.5, 3.0), (61.2, 63.7 if layout_id == 'ORESMEDOCX' else 63.4)]
    check(f'{layout_id} at 30 fps', [(start, end) for start, end, _text in got], want)
ESUB = layouts.write(SAMPLE, 'ESUBXF', 29.97)
check('ESUB-XF says the rate it counts at', 'framerate="29.97"' in ESUB, True)
check('ESUB-XF read at the rate it declares, not the video\'s', cues(ESUB, 'ESUBXF', 25.0)[0][:2], (1.0, 3.534))
check('ESUB-XF in milliseconds (timebase="msec")',
      cues('<esub-xf xmlns="urn:esub-xf" timebase="msec"><subtitlelist><subtitle display="1500" clear="2750">'
           '<hregion><line>Hi</line></hregion></subtitle></subtitlelist></esub-xf>', 'ESUBXF'), [(1.5, 2.75, 'Hi')])
XMP = layouts.write(SAMPLE, 'XMPMARKERS', 29.97)
check('XMP: NTSC rate written as a fraction', '<xmpDM:frameRate>f30000s1001</xmpDM:frameRate>' in XMP, True)
check('XMP: read back at the rate it says', cues(XMP, 'XMPMARKERS', 25.0)[0][:2], (1.001, 3.537))
PREMIERE = XMP.replace('f30000s1001', 'f254016000000').replace('<xmpDM:startTime>30</xmpDM:startTime>',
                                                                 '<xmpDM:startTime>254016000000</xmpDM:startTime>')
check("XMP: Premiere's ticks", [start for start, _end, text in cues(PREMIERE, 'XMPMARKERS') if text == 'Hello world.'], [1.0])
FILMEDIT = layouts.write(SAMPLE, 'FILMEDITXML', 30.0)
check('Film Edit: the rate in <fps> is the one read at', cues(FILMEDIT, 'FILMEDITXML', 25.0)[0][:2], (1.0, 3.533))
ISS = layouts.write(SAMPLE, 'ATSISS', 25.0)
check('ATS ISS: time codes at 29.97, as its track says, read back exact', cues(ISS, 'ATSISS', 25.0),
      [(1.0, 3.52, 'Hello world.'), (4.0, 6.24, 'Two lines here,\nsecond line.')])

print('Positions and styling')
STYLED = [{'start': 1.0, 'end': 2.0, 'text': '{\\an8}At the top.'},
          {'start': 3.0, 'end': 4.0, 'text': '<i>All italic.</i>'},
          {'start': 5.0, 'end': 6.0, 'text': '{\\an7}Top left.'}]
check('TMPGEnc VMW: top and top-left layouts, the italic one', [text for _s, _e, text in round_trip('TMPGENCVME', STYLED)],
      ['{\\an8}At the top.', '<i>All italic.</i>', '{\\an7}Top left.'])
check('TMPGEnc AW5: the same, every text ending "\\n"', [text for _s, _e, text in round_trip('TMPGENCAW5', STYLED)],
      ['{\\an8}At the top.', '<i>All italic.</i>', '{\\an7}Top left.'])
check('Office workbook: positions', [text for _s, _e, text in round_trip('MSOFFICEWORKBOOK', STYLED)],
      ['{\\an8}At the top.', 'All italic.', '{\\an7}Top left.'])
check('ESUB-XF: top, italic, bold and colour spans',
      [text for _s, _e, text in round_trip('ESUBXF', [
          {'start': 1.0, 'end': 2.0, 'text': '{\\an8}Up here.'},
          {'start': 3.0, 'end': 4.0, 'text': 'Plain <i>slanted</i> <b>bold</b>'},
          {'start': 5.0, 'end': 6.0, 'text': '<font color="#ff0000">Red</font>'}])],
      ['{\\an8}Up here.', 'Plain <i>slanted</i> <b>bold</b>', '<font color="#FF2D34">Red</font>'])
OLD_WORKBOOK = layouts.write(SAMPLE[:1], 'MSOFFICEWORKBOOK').replace(
    '<Cell ss:StyleID="s0">\n          <Data ss:Type="String">0</Data>\n        </Cell>\n        <Cell ss:StyleID="s0">\n'
    '          <Data ss:Type="String">HCenter VBottom</Data>', '<Cell ss:StyleID="s0">\n          <Data ss:Type="String">HLeft VTop</Data>')
check('Office workbook: the older nine columns', cues(OLD_WORKBOOK, 'MSOFFICEWORKBOOK'), [(1.0, 3.52, '{\\an7}Hello world.')])

print('Text that needs escaping, and header variants')
TRICKY = [{'start': 1.0, 'end': 2.0, 'text': 'Tom & Jerry say "hi" <3'}]
for layout_id in ('ABCIVIEW', 'EEG708XML', 'FLVCUEPOINTS', 'UTSUBTITLEXML', 'YOUTUBEANNOTATIONS', 'PLISTCAPTION', 'ATSISS',
                  'CARAOKEXML', 'VOCAPIASPLIT', 'SUBTITLEEDITORPROJECT', 'MEDIATRANSDATA', 'XMPMARKERS', 'CCTVSEQUENCE',
                  'ENTRYXML', 'PHRASEXML', 'PAGECUEPOINTSXML', 'CLIPXML', 'TITLESXML', 'PARFUMSXML', 'CUEVALUESXML',
                  'TIMEDTEXTMS', 'CAPTIONSTIMEINXML', 'DIAXML', 'OPENDVT', 'F4XML', 'AFTEREFFECTSMARKERS', 'FILMEDITXML'):
    check(f'{layout_id}: "&", quotes and "<3"', [text for _s, _e, text in round_trip(layout_id, TRICKY)],
          ['Tom & Jerry say "hi" <3'])
check('UT subtitle XML: "]]>" in a text written without CDATA',
      round_trip('UTSUBTITLEXML', [{'start': 1.0, 'end': 2.0, 'text': 'a ]]> b'}])[0][2], 'a ]]> b')
check('ABC iView: two-digit milliseconds everywhere are hundredths',
      cues('<root><reel><title start="00:00:01:50" end="00:00:02:05">x</title></reel></root>', 'ABCIVIEW'), [(1.5, 2.05, 'x')])
BOM = '﻿<?xml version="1.0" encoding="UTF-16"?>\r\n<!-- exported -->\r\n<captions>\r\n' \
      '<caption time_in="1.5" time_out="2"><![CDATA[With a BOM]]></caption>\r\n</captions>'
check('a byte-order mark, a UTF-16 declaration and a comment before the root', cues(BOM, 'CAPTIONSTIMEINXML'),
      [(1.5, 2.0, 'With a BOM')])
check('F4: text before the first stamp starts at zero',
      md.f4_segments('First words #00:00:02-5# then more #00:00:04-0#'), [
          {'start': 0.0, 'end': 2.5, 'text': 'First words'}, {'start': 2.5, 'end': 4.0, 'text': 'then more'}])
check('SMIL Timesheet: a paragraph with no data-end lasts until the next',
      cues('<html><body><p data-begin="0:01.00">One</p><p data-begin="0:02.50" data-end="0:04.00">Two &amp; more</p>'
           '</body></html>', 'SMILTIMESHEET'), [(1.0, 2.499, 'One'), (2.5, 4.0, 'Two & more')])
check('Chain of waits: a pause, then text', cues('<br>\n[WAIT&nbsp;1.5sec]<br>\nHello\n[WAIT&nbsp;2sec]<br>\n',
                                                'WAITCHAINHTML'), [(1.5, 3.5, 'Hello')])
check('Kanopy: italics kept, the time stamp span dropped',
      cues("<div>\n<a href='#' begin=\"1.000\" end=\"2.000\"><span class='ts'>00:01</span> An <i>odd</i> one</a>\n</div>",
           'KANOPYHTML'), [(1.0, 2.0, 'An <i>odd</i> one')])
check('Cue start values: ends at the next start, less 24 ms',
      cues('<Data><Cue value="1000">A long first cue that would run on.</Cue><Cue value="2000">B</Cue></Data>', 'CUEVALUESXML'),
      [(1.0, 1.976, 'A long first cue that would run on.'), (2.0, 3.0, 'B')])

print("Other formats' XML not taken")
SRV3 = '<?xml version="1.0" encoding="utf-8" ?><timedtext format="3"><body><p t="1000" d="2000">Hi</p></body></timedtext>'
check('YouTube srv3 <timedtext> left to its reader', detected(SRV3), None)
check('YouTube srv3 still opens as before', opened(SRV3) != 'TIMEDTEXTMS', True)
RDF1 = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:xmpDM="http://ns.adobe.com/xmp/1.0/DynamicMedia/" xmpDM:startTime="25" xmpDM:duration="50">'
        '<xmpDM:name><rdf:Alt><rdf:li>Marker</rdf:li></rdf:Alt></xmpDM:name></rdf:Description></rdf:RDF></x:xmpmeta>')
check("XMP markers as attributes left to xml_dialects' rdf1", detected(RDF1), None)
WORD = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr>'
        '<w:tc><w:p><w:r><w:t>Name</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Value</w:t></w:r></w:p></w:tc>'
        '</w:tr></w:tbl></w:body></w:document>')
check('a Word document whose table has no time codes', detected(WORD), None)
TIMEXML = ('<Subtitle><Paragraph><Number>1</Number><StartMilliseconds>0</StartMilliseconds>'
           '<EndMilliseconds>1000</EndMilliseconds><Text>x</Text></Paragraph></Subtitle>')
check("Subtitle Edit's own <Subtitle> XML (timexml) not taken", detected(TIMEXML), None)
check('an <xml> root without markers or dia', detected('<xml><layers/><foo/></xml>'), None)
check('an HTML page with no timing', detected('<html><body><p>Hello</p><a class="caption">x</a></body></html>', 'html'), None)
TTML = ('<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="00:00:01.000" end="00:00:02.000">'
        "<span class='ts'>x</span></p></div></body></tt>")
check('TTML not taken by the Kanopy page', detected(TTML, 'html'), None)
check('not well-formed XML of a root these know refused, not guessed',
      detected('<uts><ut secIn="1" secOut="2">broken</uts>'), None)

if fails:
    print(f'FAILED: {len(fails)}')
    sys.exit(1)
print('ALL PASS')
