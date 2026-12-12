"""The editors' layouts (modules.layouts.editors) and FCPXML's title
layouts (modules.fcpxml.LAYOUTS): Final Cut Pro 7's XML (xmeml) with its
three ways of writing a text generator, FCPXML 1.3/1.4 text clips and
chapter markers, written and read back at 25, 29.97 and 23.976 frames,
files laid out as other programs write them (the text in another
parameter, a sequence at an NTSC rate, clips inside a spine), and the
edge cases: an empty subtitle, a line break, a cue past an hour, files
that are not theirs.

Standalone script, like the other suites here; it puts this checkout's
src/ on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from subtitld.modules import fcpxml, layouts  # noqa: E402

fails = []
SCRATCH = Path(tempfile.mkdtemp())


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def near(got, want, frame):
    """The cues of `got` at `want`'s times, a frame apart at most."""
    if len(got) != len(want):
        return f'{len(got)} cues, want {len(want)}'
    for (start, end, text), (want_start, want_end, want_text) in zip(got, want):
        if abs(start - want_start) > frame + 0.001 or abs(end - want_end) > frame + 0.001:
            return f'{start}-{end} for {want_start}-{want_end}'
        if text != want_text:
            return f'{text!r} for {want_text!r}'
    return 'ok'


def cues(segments):
    return [(s['start'], s['end'], s['text']) for s in segments]


SAMPLE = [{'start': 1.0, 'end': 3.52, 'text': 'Hello world.'},
          {'start': 4.0, 'end': 6.24, 'text': 'Two lines here,\nsecond line.'},
          {'start': 7.0, 'end': 8.0, 'text': ''},
          {'start': 10.48, 'end': 12.0, 'text': '<i>Italic text.</i>'},
          {'start': 3723.04, 'end': 3725.52, 'text': 'Past an hour & more.'}]
WANT = [(s['start'], s['end'], s['text']) for s in SAMPLE if s['text']]
WANT_PLAIN = [(start, end, text.replace('<i>', '').replace('</i>', '')) for start, end, text in WANT]
EDITORS = ('FCP7TEXTEXPORT', 'FCP7TEXT', 'FCP7OUTLINETEXT', 'FCPXML13TEXT', 'FCPXML14TEXT', 'FCPXMLCHAPTERS')

print('Each layout written and read back, at three frame rates')
for layout_id in EDITORS:
    layout = layouts.load()[layout_id]
    for fps in (25.0, 30000 / 1001, 24000 / 1001):
        path = SCRATCH / f'{layout_id}-{fps:.3f}.{layout.extensions[0]}'
        layouts.save(str(path), SAMPLE, layout_id, fps=fps)
        found = layouts.detect(str(path), 'first')
        check(f'{layout_id} at {fps:.3f} detected', found.id if found else None, layout_id)
        got = cues(layouts.read_file(str(path), layout, fps=25.0))
        # Text clips keep no italics; a chapter's name is one line.
        want = WANT if layout_id.startswith('FCP7') else WANT_PLAIN
        if layout_id == 'FCPXMLCHAPTERS':
            want = [(start, end, text.replace('\n', ' ')) for start, end, text in want]
        check(f'{layout_id} at {fps:.3f} read back', near(got, want, 1 / fps), 'ok')

print('Final Cut Pro 7 XML as others write it')
XMEML = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE xmeml>
<xmeml version="5"><sequence><name>S</name><rate><ntsc>{ntsc}</ntsc><timebase>{timebase}</timebase></rate>
<media><video><track>
<generatoritem><name>Text</name><rate><ntsc>{ntsc}</ntsc><timebase>{timebase}</timebase></rate>
<start>{start}</start><end>{end}</end>
<effect><name>Text</name><effectid>Text</effectid><effectcategory>Text</effectcategory><effecttype>generator</effecttype>
<parameter><parameterid>{param}</parameterid><name>Text</name><value>First line&#13;second line</value></parameter>
</effect></generatoritem>
</track></video></media></sequence></xmeml>'''
for timebase, ntsc, param in ((30, 'TRUE', 'str'), (24, 'TRUE', 'str1'), (25, 'FALSE', 'sourcetext')):
    rate = timebase * 1000 / 1001 if ntsc == 'TRUE' else timebase
    text = XMEML.format(ntsc=ntsc, timebase=timebase, param=param, start=timebase * 60, end=timebase * 62)
    found = layouts.sniff_text(text, 'xml', 'first')
    check(f'text in {param}, {timebase} ntsc {ntsc}: detected', found.id if found else None, 'FCP7TEXT')
    got = cues(layouts.read_data(text, layouts.LAYOUTS['FCP7TEXT'], fps=25.0))
    check(f'text in {param}, {timebase} ntsc {ntsc}: read',
          got, [(round(timebase * 60 / rate, 3), round(timebase * 62 / rate, 3), 'First line\nsecond line')])
# A disabled generator, and one with no words, are no subtitles.
disabled = XMEML.format(ntsc='FALSE', timebase=25, param='str', start=0, end=50).replace(
    '<generatoritem><name>Text</name>', '<generatoritem><name>Text</name><enabled>FALSE</enabled>')
check('a disabled generator is not detected', layouts.sniff_text(disabled, 'xml', 'first'), None)

print('FCPXML text clips inside a spine are timed in their parent')
CLIPS = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.4"><resources>
<format id="r1" frameDuration="100/2500s" width="1920" height="1080"/>
<effect id="r2" name="Basic Subtitles" uid="~/Generators.localized/Basic Subtitles.motn"/>
</resources><library><event name="E"><project name="P"><sequence format="r1" tcStart="0s">
<spine><gap offset="0s" start="3600s" duration="20s">
<video lane="1" offset="3601s" ref="r2" start="0s" duration="2s"><param name="Text" key="9999/999166631/999166633/2/351" value="In the gap"/></video>
</gap></spine></sequence></project></event></library></fcpxml>'''
found = layouts.sniff_text(CLIPS, 'fcpxml', 'first')
check('clips in a gap: detected', found.id if found else None, 'FCPXML14TEXT')
check('clips in a gap: read in the gap\'s time',
      cues(layouts.read_data(CLIPS, layouts.LAYOUTS['FCPXML14TEXT'])), [(1.0, 3.0, 'In the gap')])

print('FCPXML chapter markers')
MARKERS = CLIPS.replace('<video lane="1" offset="3601s" ref="r2" start="0s" duration="2s"><param name="Text" key="9999/999166631/999166633/2/351" value="In the gap"/></video>',
                        '<chapter-marker start="3605s" duration="1s" value="Chapter one two lines"/>')
found = layouts.sniff_text(MARKERS, 'fcpxml', 'first')
check('chapter markers: detected', found.id if found else None, 'FCPXMLCHAPTERS')
check('chapter markers: read', cues(layouts.read_data(MARKERS, layouts.LAYOUTS['FCPXMLCHAPTERS'])),
      [(5.0, 6.0, 'Chapter one\ntwo lines')])

print("FCPXML's own files are not the editors' layouts")
for layout in ['captions', *[name for name in fcpxml.LAYOUTS if name != 'captions']]:
    path = SCRATCH / f'fcpxml-{layout}.fcpxml'
    fcpxml.save(str(path), [('en', [dict(s) for s in SAMPLE])], fps=25.0, layout=layout)
    found = layouts.detect(str(path), 'first')
    check(f'FCPXML {layout}: left to FCPXML', found.id if found else None, None)
    segments, settings = fcpxml.read(str(path))
    check(f'FCPXML {layout}: layout read back', settings.get('layout'), layout)
    want = WANT if layout == 'captions' else WANT_PLAIN
    got = [(start, end, text.replace('<i>', '').replace('</i>', '')) if layout != 'captions' else (start, end, text)
           for start, end, text in cues(segments)]
    check(f'FCPXML {layout}: cues read back', near(got, want, 1 / 25), 'ok')

print('The export dialog offers the layouts of each format')
from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication.instance() or QApplication([])
from subtitld.modules import session  # noqa: E402
from subtitld.modules.layouts import parity  # noqa: E402
from subtitld.interface.export_dialog import _SubtitlesPanel  # noqa: E402
for se_class, (fmt, options) in sorted(parity.WRITE_VARIANTS.items()):
    session.CONFIG.pop('export_subtitles', None)
    session.FORMAT = {'options': dict(options)}
    panel = _SubtitlesPanel()
    if fmt == 'DCP':
        panel.format_combo.setCurrentText(fmt)
        index = panel.dcp_standard_combo.combobox.findData(options['dcp_standard'])
        panel.dcp_standard_combo.combobox.setCurrentIndex(index)
    panel.format_combo.setCurrentText(fmt)
    panel._refresh_options()
    _fmt, _choices, exported = panel.export_choices()
    check(f'{se_class}: offered and chosen as the file opened was',
          (panel.dialect_options.isHidden(), {key: exported.get(key) for key in options}), (False, options))
panel.format_combo.setCurrentText('SRT')
panel._refresh_options()
check('no layouts for SRT', panel.dialect_options.isHidden(), True)

print('ALL PASS' if not fails else f'FAILED: {len(fails)}')
sys.exit(1 if fails else 0)
