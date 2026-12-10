"""The review in documents (modules.documents): the Review report, a row
for each subtitle and track with a state or notes, in every format; the
open notes only or the resolved too; and the dialogue list's, translation
sheet's and dubbing script's Notes column, which gets the open notes.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import csv, io, os, sys, tempfile, zipfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import documents, review, session
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {'review': {'author_name': 'Ana'}}
cues = [
    {'id': 'a', 'start': 1.0, 'end': 2.0, 'text': 'I <i>never</i> said that.', 'speaker': 'Ana',
     'translations': {'pt-br': 'Eu nunca disse isso.'}},
    {'id': 'm', 'start': 2.5, 'end': 2.5, 'text': 'A mark', 'kind': 'mark', 'category': 'note'},
    {'id': 'b', 'start': 3.0, 'end': 4.0, 'text': 'Then who did?', 'speaker': 'Bruno',
     'translations': {'pt-br': 'Então quem disse?'}},
    {'id': 'c', 'start': 5.0, 'end': 6.0, 'text': 'Nobody.', 'speaker': 'Ana'},
    {'id': 'd', 'start': 7.0, 'end': 8.0, 'text': 'Quiet.', 'speaker': 'Ana'},
]
session.SUBTITLE = Subtitle({'segments': cues})
a, mark, b, c, d = cues
JOAO = ('joao', 'João Lima')
review.set_state(a, review.APPROVED, who=JOAO)
review.set_state(b, review.CHANGES, 'pt-br', who=JOAO)
thread = review.add_note(b, '"Então quem foi?" sounds more natural.', 'pt-br', quote=(6, 17), who=JOAO)
review.add_note(b, 'Agreed, changing it.', reply_to=thread)
done = review.add_note(c, 'Too short?', who=JOAO)
review.resolve(c, done)
review.set_state(c, review.APPROVED, who=JOAO)
c['text'] = 'Nobody at all.'           # edited since approved
for note in list(review.notes(a).values()) + list(review.notes(b).values()) + list(review.notes(c).values()):
    note['at'] = '2026-12-09T10:00:00Z'
for cue in (a, b, c):
    for entry in review.states(cue).values():
        entry['at'] = '2026-12-09T09:00:00Z'

print('The report')
document = documents.build('review', cues, {'title': True}, title='Demo')
table = document.sections[0]
check('its columns', table.header, ['#', 'Time', 'Track', 'Text', 'State', 'Notes'])
check('a row each subtitle and track with something', [(row[0], row[2]) for row in table.rows],
      [('1', 'Original'), ('2', 'pt-br'), ('3', 'Original')])
check('a mark is not numbered', table.rows[1][0], '2')
check("the track's text, plain", (table.rows[0][3], table.rows[1][3]), ('I never said that.', 'Então quem disse?'))
check('the state, who and when', table.rows[0][4], 'Approved\nJoão Lima, 2026-12-09')
check('edited since approved', table.rows[2][4].split('\n')[0], 'Edited since approved')
check('a thread, its quote and its answer', table.rows[1][5],
      'João Lima, 2026-12-09: “quem disse?” — "Então quem foi?" sounds more natural.\n'
      '  ↳ Ana, 2026-12-09: Agreed, changing it.')
check('a resolved note left out', table.rows[2][5], '')
check('the details', [label for label, _value in document.details],
      ['Running time', 'Subtitles', 'Speakers', 'Approved', 'Changes asked', 'Open notes', 'Date'])
check('counted', [value for _label, value in document.details[3:6]], ['1 / 4', '1', '1'])
check('the states in their colours', document.state_inks,
      {'Approved': documents.STATE_INKS['approved'], 'Changes asked': documents.STATE_INKS['changes'],
       'Edited since approved': documents.STATE_INKS['review']})
check('the widths fill the page', round(sum(table.widths)), 100)
everything = documents.build('review', cues, {'resolved': True}).sections[0]
check('resolved too, when asked', everything.rows[2][5], '[Resolved] João Lima, 2026-12-09: Too short?')
review.set_state(b, review.NONE, 'pt-br')
alone = documents.build('review', [a, c], {}).sections[0]
check('one track: no Track column', alone.header, ['#', 'Time', 'Text', 'State', 'Notes'])
review.set_state(b, review.CHANGES, 'pt-br', who=JOAO)
check('nothing reviewed: an empty table', documents.build('review', [d], {}).sections[0].rows, [])
words = {'column_state': 'Estado', 'state_approved': 'Aprovado', 'original': 'Original (en)'}
check('in the interface\'s words', documents.build('review', cues, {}, texts=words).sections[0].rows[0][2:5:2],
      ['Original (en)', 'Aprovado\nJoão Lima, 2026-12-09'])

print('Every format')
folder = Path(tempfile.mkdtemp())
text = documents.txt(document)
check('TXT: the notes under their row', '\n    João Lima, 2026-12-09: “quem disse?”' in text, True)
check('TXT: the answer under it', '\n      ↳ Ana, 2026-12-09: Agreed, changing it.' in text, True)
rows = list(csv.reader(io.StringIO(documents.csv_text(documents.build('review', cues, {'title': False})))))
check('CSV: a row each', len(rows), 4)
check('CSV: the state on a line', rows[1][4], 'Approved · João Lima, 2026-12-09')
check('CSV: the notes keep their lines', rows[2][5].count('\n'), 1)
for fmt in ('TXT', 'CSV', 'DOCX', 'ODT', 'PDF'):
    path = folder / f'review.{fmt.lower()}'
    documents.save(str(path), fmt, 'review', cues, {}, title='Demo')
    check(f'{fmt}: written', path.stat().st_size > 100, True)
import docx
written = docx.Document(str(folder / 'review.docx')).tables[-1]
check('DOCX: the state and its colour', (written.rows[1].cells[4].paragraphs[0].runs[0].text,
                                          str(written.rows[1].cells[4].paragraphs[0].runs[0].font.color.rgb)),
      ('Approved', documents.STATE_INKS['approved'].lstrip('#').upper()))
content = zipfile.ZipFile(folder / 'review.odt').read('content.xml').decode()
check('ODT: the answer in it', 'Agreed, changing it.' in content, True)
check('PDF: a page', documents.page_image(document, 600).isNull(), False)

print("The Notes column")
script = documents.build('script', cues, {'notes': True, 'title': False}).sections[0]
check("the dialogue list's: open notes, every track's named", [row[-1] for row in script.rows],
      ['', '', '[pt-br] João Lima, 2026-12-09: “quem disse?” — "Então quem foi?" sounds more natural.\n'
               '  ↳ Ana, 2026-12-09: Agreed, changing it.', '', ''])
check('no column, no notes', documents.build('script', cues, {'title': False}).sections[0].header,
      ['Time', 'Speaker', 'Text'])
sheet = documents.build('translation', cues, {'notes': True, 'title': False}).sections[0]
check("the translation sheet's", bool(sheet.rows[2][-1]), True)
dubbing = documents.build('dubbing', cues, {'notes': True, 'title': False}).sections[-1]
check("the dubbing script's", [bool(row[-1]) for row in dubbing.rows], [False, False, True, False, False])
check('in TXT, under its row', '\n    [pt-br] João Lima' in documents.txt(
    documents.build('script', cues, {'notes': True, 'title': False})), True)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'ALL PASS')
sys.exit(1 if fails else 0)
