"""Readers fixed to read Subtitle Edit's files as Subtitle Edit does
(tests/test_formats_se.py holds them to its own files), and what those
files leave out: an EDL subtitle's lines under its clip name and the
statements that are not its lines, RealText cleared before and after its
text, Power DivX in a .sub with its MicroDVD codes, SubViewer 2 with "|"
between lines and the real one without, Google's speech JSON in words and
in phrases, IBM Watson's (Transcriptive's), YouTube's live-chat replay,
Subtitle Edit's JSON array written and read back, an .imscr opened as
TTML, Karaoke CDG Creator's text, and the valid forms of the JSON Subtitle
Edit's writers break.

Standalone script, like the other suites here.

    python tests/test_layouts_fixes.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import edl, file_io, json_dialects, json_subtitles, legacy, session
from subtitld.modules.segment import text_of

HERE = Path(__file__).resolve().parent
SCRATCH = Path(tempfile.mkdtemp())
fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def opened(name, content, fps=25.0):
    """(format, [(start, end, text)]) of `content` saved as `name` and
    opened as Subtitld opens files."""
    path = SCRATCH / name
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding='utf-8')
    session.FORMAT = {}
    session.VIDEO = {'framerate': fps}
    segments, fmt = file_io.process_subtitles_file(str(path))
    return fmt, [(segment['start'], segment['end'], text_of(segment)) for segment in segments]


print('EDL: a subtitle\'s lines under its clip name')
EDL = ('TITLE: x\nFCM: NON-DROP FRAME\n\n'
       '001  AX       V     C        00:00:01:00 00:00:03:00 00:00:01:00 00:00:03:00\n'
       '* FROM CLIP NAME: First line\nsecond line\nthird\n\n'
       '002  AX       V     C        00:00:04:00 00:00:05:00 00:00:04:00 00:00:05:00\n'
       '* FROM CLIP NAME: Moving\nM2   AX       050.0                00:00:04:00\n'
       '* FROM CLIP: /media/clip.mov\n\n'
       '003  AX       V     C        00:00:06:00 00:00:07:00 00:00:06:00 00:00:07:00\n'
       '* FROM CLIP NAME: One\n* COMMENT: two\n')
check('bare lines after the name are its lines; M2 and "*" lines are not',
      [segment['text'] for segment in edl.parse(EDL)[0]], ['First line\nsecond line\nthird', 'Moving', 'One\ntwo'])
check('no more than five lines, as Subtitle Edit takes',
      edl.parse('001  AX       V     C        00:00:01:00 00:00:03:00 00:00:01:00 00:00:03:00\n'
                '* FROM CLIP NAME: 1\n2\n3\n4\n5\n6\n7\n')[0][0]['text'], '1\n2\n3\n4\n5')

print('RealText: <clear/> before the text and after it')
check("Subtitle Edit's: a <b> around the window, each time cleared before its text",
      legacy.parse('<window>\n<center><b>\n<time begin="0:00:01.0" end="0:00:02.0" /><clear/>One\n'
                   '<time begin="0:00:03.0" /><clear/><i>Two</i>\n</b></center>\n</window>', 'realtext'),
      [{'start': 1.0, 'end': 2.0, 'text': 'One'}, {'start': 3.0, 'end': 6.0, 'text': '<i>Two</i>'}])
check('text cleared after it ends there (runs to the next time)',
      [(s['start'], s['end'], s['text']) for s in legacy.parse(
          '<window><time begin="1"/>One<clear/><time begin="4"/>Two</window>', 'realtext')],
      [(1.0, 4.0, 'One'), (4.0, 7.0, 'Two')])
check('what Subtitld writes reads back',
      legacy.parse(legacy.write([{'start': 1.0, 'end': 2.5, 'text': '<b>Bold</b>\nline'}], 'realtext'), 'realtext'),
      [{'start': 1.0, 'end': 2.5, 'text': '<b>Bold</b>\nline'}])

print('Power DivX in a .sub, with MicroDVD\'s codes')
check('a .sub of {h:mm:ss} times is Power DivX, not MicroDVD',
      opened('psb.sub', '{0:00:01}{0:00:03}{y:i}Hello|there\n{0:00:04}{0:00:06}{Y:b}Both|lines\n'),
      ('POWERDIVX', [(1.0, 3.0, '<i>Hello</i>\nthere'), (4.0, 6.0, '<b>Both\nlines</b>')]))
check('a MicroDVD .sub is still MicroDVD', opened('mdvd.sub', '{25}{75}Hello\n{100}{150}There\n')[0], 'SUB')
check('written with the codes again',
      legacy.write([{'start': 1.0, 'end': 3.0, 'text': '<i>Hello</i>\nthere'}], 'powerdivx'),
      '{00:00:01}{00:00:03}{y:i}Hello|there\n')

print('SubViewer 2: "|" between lines only the spaced way')
check('spaced times and no header: "|" breaks, {\\i1} is italics',
      opened('u4.sub', '00:00:01.00, 00:00:03.52\nOne|two\n\n00:00:04.00, 00:00:05.00\n{\\i1}It{\\i0}\n'),
      ('SUBVIEWER2', [(1.0, 3.52, 'One\ntwo'), (4.0, 5.0, '<i>It</i>')]))
check('SubViewer 2 itself keeps a "|" in its text',
      opened('sv2.sub', '[INFORMATION]\n[TITLE]x\n[END INFORMATION]\n[SUBTITLE]\n'
             '00:00:01.00,00:00:03.00\nA|B[br]C\n\n00:00:04.00,00:00:05.00\nD\n')[1][0][2], 'A|B\nC')

print('Google speech JSON: words, and whole subtitles in "word"')
WORDS = {'results': [{'alternatives': [{'transcript': 'Hello there. Bye.', 'words': [
    {'startTime': '1s', 'endTime': '1.4s', 'word': 'Hello'}, {'startTime': '1.4s', 'endTime': '1.9s', 'word': 'there.'},
    {'startTime': '5s', 'endTime': '5.5s', 'word': 'Bye.'}]}]}]}
check('words are grouped into subtitles', [(s['start'], s['end'], s['text']) for s in json_subtitles.read(WORDS)[0]],
      [(1.0, 1.9, 'Hello there.'), (5.0, 5.5, 'Bye.')])
PHRASES = {'results': [{'alternatives': [{'words': [
    {'startOffset': 1, 'endOffset': 2, 'word': 'One line'}, {'startOffset': 2.1, 'endOffset': 3, 'word': 'Two\nlines'}]}]}]}
check('phrases are subtitles as they are', [(s['start'], s['end'], s['text']) for s in json_subtitles.read(PHRASES)[0]],
      [(1.0, 2.0, 'One line'), (2.1, 3.0, 'Two\nlines')])

print("IBM Watson's speech JSON (Transcriptive)")
WATSON = {'results': [{'final': True, 'alternatives': [{'confidence': 0.9, 'transcript': 'hello there ',
          'timestamps': [['hello', 1.0, 1.4], ['%HESITATION', 1.4, 1.6], ['there', 1.6, 2.0]]}]},
                      {'final': True, 'alternatives': [{'transcript': 'bye ', 'timestamps': [['bye', 6.0, 6.5]]}]}],
          'result_index': 0, 'speaker_labels': [{'from': 1.0, 'to': 1.4, 'speaker': 0}, {'from': 1.6, 'to': 2.0, 'speaker': 0},
                                                {'from': 6.0, 'to': 6.5, 'speaker': 1}]}
segments, _language, tool = json_subtitles.read(WATSON)
check('told from Google, hesitations left out, speakers as letters',
      (tool, [(s['start'], s['end'], s['text'], s.get('speaker')) for s in segments]),
      ('watson', [(1.0, 2.0, 'hello there', 'A'), (6.0, 6.5, 'bye', 'B')]))
check('opened from a file', opened('watson.json', json.dumps(WATSON))[1][0][2], 'hello there')


def chat(offset, author, *runs, stamp='0:00'):
    return json.dumps({'clickTrackingParams': 'x', 'replayChatItemAction': {'actions': [{'addChatItemAction': {'item': {
        'liveChatTextMessageRenderer': {'message': {'runs': list(runs)}, 'authorName': {'simpleText': author},
                                        'timestampText': {'simpleText': stamp}, 'timestampUsec': '1'}}}}],
        'videoOffsetTimeMsec': str(offset)}}, ensure_ascii=False)


print("YouTube's live-chat replay, a JSON document a line")
LIVE = '\n'.join([chat(-30000, 'Early', {'text': 'before'}, stamp='-0:30'),
                  chat(5123, 'Ann', {'text': 'hi '}, {'emoji': {'emojiId': '😀', 'shortcuts': [':grin:']}}),
                  chat(83000, 'Bob', {'text': 'later'}, stamp='1:23')]) + '\n'
check('a message a subtitle, at its offset, its author the speaker; none before the video',
      opened('stream.live_chat.json', LIVE),
      ('JSON', [(5.123, 7.623, 'hi 😀'), (83.0, 85.5, 'later')]))
check('one message alone is one JSON document, and read too', opened('one.json', chat(1000, 'Ann', {'text': 'solo'}))[1],
      [(1.0, 3.5, 'solo')])
try:
    opened('lines.json', '{"a": 1}\n{"b": 2}\n')
    refused = False
except file_io.CorruptedProjectFileError:
    refused = True
check('other JSON lines are no chat, and refused', refused, True)

print("Subtitle Edit's JSON array")
written = json_dialects.write([{'start': 1.0, 'end': 3.52, 'text': 'Two\nlines'}, {'start': 4.0, 'end': 5.0, 'text': 'x'}],
                              'subtitle-edit')
check('written as Subtitle Edit writes it', written,
      '[{"start":1,"end":3.52,"text":"Two<br />lines"},{"start":4,"end":5,"text":"x"}]')
check('read back, "<br />" a line break', opened('se.json', written), ('JSON', [(1.0, 3.52, 'Two\nlines'), (4.0, 5.0, 'x')]))

print('IMSC Rosetta (.imscr) is TTML')
check('opened as TTML', opened('rosetta.imscr', (HERE / 'formats_se' / 'TimedTextImscRosetta.imscr').read_bytes())[0], 'TTML')

print("Karaoke CDG Creator's text")
check('the first time, bare seconds under a minute, kept',
      opened('karaoke.txt', '59.874 : 1:00.113 : Toa\n1:00.113 : 1:00.500 : dy\n1:03.000 : 1:03.400 : Hel\n')[1],
      [(59.874, 60.113, 'Toa'), (60.113, 60.5, 'dy'), (63.0, 63.4, 'Hel')])

print("The JSON Subtitle Edit's writers break, as it should be")
VALID = {'type7': '{"start": [1000, 4000], "end": [3520, 6240], "text": ["One", "Two"]}',
         'type9': '[{"index":1,"start":"00:00:01,000","end":"00:00:03,520","text":["One"]},'
                  '{"index":2,"start":"00:00:04,000","end":"00:00:06,240","text":["Two","lines"]}]',
         'type13': '{"job": {"lang": "en", "id": "0"}, "speakers": [{"duration": "2.52", "name": "One", "time": "1"},'
                   '{"duration": "2.24", "name": "Two<br />lines", "time": "4"}], "format": "1.0"}'}
for dialect, text in VALID.items():
    fmt, cues = opened(f'{dialect}.json', text)
    check(f'{dialect} read', (fmt, session.FORMAT['options'].get('json_dialect'), [(s, e) for s, e, _t in cues]),
          ('JSONDIALECT', dialect, [(1.0, 3.52), (4.0, 6.24)]))

print()
print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
