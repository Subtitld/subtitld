"""Review (modules.review): notes on subtitles, answered and resolved; a
review state per track, back to "to review" when the text changes after
approval; progress and the next subtitle to look at; joining two
subtitles; and all of it in the project file (USF), notes as elements.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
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
from subtitld.modules import review, session, subtitles, usf
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


MARIA = ('maria', 'Maria Souza')
JOAO = ('joao', 'João Lima')
LOCAL = ('', 'Ana')

print('Who')
session.CONFIG['subtitldcc'] = {'account': {'handle': 'maria', 'name': 'Maria Souza'}}
check('signed in: the handle', review.me(), MARIA)
session.CONFIG['subtitldcc'] = {}
session.CONFIG['review'] = {'author_name': 'Ana'}
check('not signed in: the name given', review.me(), LOCAL)
session.CONFIG['review'] = {}
os.environ['USER'] = 'someone'
check('no name given: the computer user', review.me(), ('', 'someone'))

print('Notes')
cue = {'id': 'a1', 'start': 1.0, 'end': 3.0, 'text': 'I never said that.',
       'translations': {'pt-br': 'Eu nunca disse isso.'}}
first = review.add_note(cue, 'Too literal?', track='pt-br', quote=(3, 8), who=MARIA)
note = review.notes(cue)[first]
check('ID shape', len(first), 12)
check('note fields', (note['author'], note['author_name'], note['track'], note['quote'], note['quote_start']),
      ('maria', 'Maria Souza', 'pt-br', 'nunca', 3))
answer = review.add_note(cue, 'Changed it.', reply_to=first, who=JOAO)
check('an answer is about its thread\'s track', review.notes(cue)[answer].get('track'), 'pt-br')
deeper = review.add_note(cue, 'Thanks', reply_to=answer, who=MARIA)
check('an answer to an answer answers the thread', review.notes(cue)[deeper]['reply_to'], first)
other = review.add_note(cue, 'Timing is late', who=LOCAL)
check('threads about pt-br', [t[0] for t in review.threads(cue, 'pt-br')], [first])
check('threads about the original', [t[0] for t in review.threads(cue, '')], [other])
check('answers in order', [a[0] for a in review.threads(cue, 'pt-br')[0][2]], [answer, deeper])
check('is mine (handle)', review.is_mine(note, MARIA), True)
check('not mine (other handle)', review.is_mine(note, JOAO), False)
check('local name is mine', review.is_mine(review.notes(cue)[other], LOCAL), True)
check('local name is not a handle\'s', review.is_mine(review.notes(cue)[other], MARIA), False)
review.edit_note(cue, other, 'Timing is late by 3 frames')
check('edited', (review.notes(cue)[other]['text'], 'edited_at' in review.notes(cue)[other]),
      ('Timing is late by 3 frames', True))
check('resolving an answer resolves its thread', review.resolve(cue, answer, who=JOAO), first)
check('resolved by', (review.notes(cue)[first]['resolved'], review.notes(cue)[first]['resolved_by']), (True, 'joao'))
check('open threads', [t[0] for t in review.open_threads(cue)], [other])
review.resolve(cue, first, resolved=False)
check('opened again', 'resolved' in review.notes(cue)[first], False)
check('quote where it was', review.quote_span(cue, note), (3, 8))
cue['translations']['pt-br'] = 'Mas eu nunca disse isso.'
check('quote found where it moved', review.quote_span(cue, review.notes(cue)[first]), (7, 12))
cue['translations']['pt-br'] = 'Jamais disse isso.'
check('quote gone', review.quote_span(cue, review.notes(cue)[first]), None)
check('deleting a thread deletes its answers', review.delete_note(cue, first), {first, answer, deeper})
check('left', list(review.notes(cue)), [other])
review.delete_note(cue, other)
check('no notes: no key', 'notes' in cue, False)
empty_quote = review.add_note(cue, 'x', quote=(2, 2))
check('an empty quote is none', 'quote' in review.notes(cue)[empty_quote], False)
review.delete_note(cue, empty_quote)

print('States')
review.set_state(cue, review.APPROVED, who=MARIA)
check('approved', review.state_of(cue), review.APPROVED)
check('pt-br has none', review.state_of(cue, 'pt-br'), review.NONE)
cue['text'] = 'I never said this.'
check('text changed: to review', (review.state_of(cue), review.edited_since_approved(cue)), (review.REVIEW, True))
cue['text'] = 'I never said that.'
check('changed back: approved again', review.state_of(cue), review.APPROVED)
review.set_state(cue, review.CHANGES, track='pt-br', who=MARIA)
cue['translations']['pt-br'] = 'Nunca disse isso.'
check('changes asked stays changes asked', review.state_of(cue, 'pt-br'), review.CHANGES)
review.set_state(cue, review.NONE, track='pt-br')
check('cleared', list(review.states(cue)), [''])
review.set_state(cue, 'nonsense')
check('an unknown state clears', 'review' in cue, False)

print('Progress and the next one')
segments = [
    {'id': '1', 'start': 1.0, 'end': 2.0, 'text': 'One'},
    {'id': '2', 'start': 3.0, 'end': 4.0, 'text': 'Two'},
    {'id': '3', 'start': 5.0, 'end': 6.0, 'text': 'Three'},
    {'id': 'm', 'start': 5.5, 'end': 5.5, 'text': 'A mark', 'kind': 'mark', 'category': 'note'},
    {'id': '4', 'start': 7.0, 'end': 8.0, 'text': 'Four'},
]
review.set_state(segments[0], review.APPROVED)
review.set_state(segments[1], review.CHANGES)
review.add_note(segments[2], 'Check the name')
review.add_note(segments[3], 'Marks are not reviewed')
check('progress', review.progress(segments),
      {'total': 4, '': 2, 'review': 0, 'changes': 1, 'approved': 1, 'open_notes': 1})
check('next to look at', review.next_cue(segments, 3.0)['id'], '3')
check('goes round', review.next_cue(segments, 6.0)['id'], '2')
check('backwards', review.next_cue(segments, 5.0, backwards=True)['id'], '2')
check('next not approved', review.next_cue(segments, 1.0, test=review.not_approved)['id'], '2')
check('none', review.next_cue(segments, 0.0, track='fr', test=review.needs_attention), None)

print('Joining')
one = {'id': 'j1', 'start': 1.0, 'end': 2.0, 'text': 'Hello', 'speaker': 'A'}
two = {'id': 'j2', 'start': 2.5, 'end': 3.0, 'text': 'there', 'speaker': 'A'}
review.set_state(one, review.APPROVED)
review.set_state(two, review.CHANGES)
review.set_state(one, review.APPROVED, track='pt-br')
kept = review.add_note(two, 'Name?')
session.SUBTITLE.segments = [one, two]
joined = subtitles.merge_next_subtitle(session.SUBTITLE.segments[0])
check('joined text', joined['text'], 'Hello there')
check('notes of both', list(review.notes(joined)), [kept])
check('the lower state', review.state_of(joined), review.CHANGES)
check('a track only one had: none', review.state_of(joined, 'pt-br'), review.NONE)
both_approved = [{'id': 'k1', 'start': 1.0, 'end': 2.0, 'text': 'A', 'speaker': 'A'},
                 {'id': 'k2', 'start': 2.5, 'end': 3.0, 'text': 'B', 'speaker': 'A'}]
for item in both_approved:
    review.set_state(item, review.APPROVED)
session.SUBTITLE.segments = both_approved
joined = subtitles.merge_back_subtitle(session.SUBTITLE.segments[1])
check('both approved, joined: to review', review.state_of(joined), review.REVIEW)
session.SUBTITLE.segments = [{'id': 's1', 'start': 1.0, 'end': 3.0, 'text': 'Split me here', 'speaker': 'A'}]
review.add_note(session.SUBTITLE.segments[0], 'On the first half')
review.set_state(session.SUBTITLE.segments[0], review.APPROVED)
subtitles.slice_subtitle(session.SUBTITLE.segments[0], position=2.0, last_text='Split me', next_text='here')
check('cut: the first part keeps them', (len(review.notes(session.SUBTITLE.segments[0])),
                                        review.state_of(session.SUBTITLE.segments[0])), (1, review.REVIEW))
check('cut: the second part has none', ('notes' in session.SUBTITLE.segments[1],
                                        'review' in session.SUBTITLE.segments[1]), (False, False))

print('Cleaning what a file gives')
cleaned = review.clean_notes({
    'good_id_123': {'text': 'Fine', 'author': 'maria', 'at': '2026-12-10T14:05:40Z', 'resolved': True},
    'bad id!': {'text': 'New ID', 'at': 'yesterday', 'quote_start': -1},
    'orphan_0001': {'text': 'Answer to nothing', 'reply_to': 'missing_0001'},
    'empty_00001': {'text': '   '},
})
check('kept three', len(cleaned), 3)
check('good one as it was', cleaned['good_id_123'],
      {'author': 'maria', 'text': 'Fine', 'at': '2026-12-10T14:05:40Z', 'resolved': True})
check('bad time and offsets dropped', [note for key, note in cleaned.items() if note['text'] == 'New ID'][0],
      {'text': 'New ID', 'at': ''})
check('an orphan answer is a thread', 'reply_to' in cleaned['orphan_0001'], False)
check('states cleaned', review.clean_states({'': {'state': 'approved', 'by': 'm', 'junk': 1}, 'fr': {'state': 'x'}}),
      {'': {'state': 'approved', 'by': 'm'}})
check('settings cleaned', review.clean_settings({'approve_needs_check': True, 'other': 1}),
      {'approve_needs_check': True})
check('settings of the wrong type', review.clean_settings({'approve_needs_check': 'yes'}), None)

print('The project file')
cue = {'id': '9f3a1c0e7b2d4a61', 'start': 62.0, 'end': 64.5, 'text': 'I never said that.', 'speaker': 'Ana',
       'translations': {'pt-br': 'Eu nunca disse isso.'}}
thread = review.add_note(cue, 'Too literal?\nTry "jamais" & see.', track='pt-br', quote=(3, 8), who=JOAO)
reply = review.add_note(cue, 'Changed it.', reply_to=thread, who=MARIA)
review.resolve(cue, thread, who=MARIA)
original = review.add_note(cue, 'Línea <corta>', who=LOCAL)
review.set_state(cue, review.APPROVED, who=MARIA)
review.set_state(cue, review.CHANGES, track='pt-br', who=MARIA)
plain = {'id': 'b2', 'start': 70.0, 'end': 71.0, 'text': 'No review here.', 'speaker': 'Ana',
         'translations': {'pt-br': 'Nada aqui.'}}
content = usf.USFWriter().write([cue, plain], language='en-us', review_settings={'approve_needs_check': True})
check('notes are elements', content.count('<subtitldcc:note '), 3)
check('state is an attribute', 'subtitldcc:review=' in content, True)
check('only in the original\'s block', content.count('subtitldcc:review='), 1)
check('settings in the metadata', '<subtitldcc:review-settings>{"approve_needs_check":true}' in content, True)
check('a subtitle with none has no review attribute',
      '<subtitle start="00:01:10.000" stop="00:01:11.000" subtitldcc:id="b2">' in content, True)
reader = usf.USFReader()
back = reader.read(content.encode('utf-8'))
check('read: settings', reader.review_settings, {'approve_needs_check': True})
check('read: the text is the text alone', back[0]['text'], 'I never said that.')
check('read: notes', back[0].get('notes'), cue['notes'])
check('read: states', back[0].get('review'), cue['review'])
check('read: the states hold', (review.state_of(back[0]), review.state_of(back[0], 'pt-br')),
      (review.APPROVED, review.CHANGES))
check('read: the plain one has none', ('notes' in back[1], 'review' in back[1]), (False, False))
check('read: translation kept', list(back[0]['translations'].values()), ['Eu nunca disse isso.'])
again = usf.USFWriter().write(back, language='en-us', review_settings=reader.review_settings)
check('written again: the same', again, content)
without = usf.USFWriter().write([plain], language='en-us')
check('no review: nothing of it written', ('subtitldcc:review' in without, 'subtitldcc:note' in without),
      (False, False))

# Notes written by hand or another tool: no ID, a foreign <note>, a bad state.
hand = (b'<?xml version="1.0" encoding="UTF-8"?><USFSubtitles version="1.0" '
        b'xmlns:subtitldcc="https://subtitld.cc/ns/usf/1"><subtitles><language code="eng">English</language>'
        b'<subtitle start="00:00:01.000" stop="00:00:02.000" subtitldcc:review="not json">'
        b'<text>Hi</text><note>Some other tool\'s</note>'
        b'<subtitldcc:note author-name="Ana" resolved="true">No ID</subtitldcc:note>'
        b'<subtitldcc:note id="dup_000001">One</subtitldcc:note><subtitldcc:note id="dup_000001">Two</subtitldcc:note>'
        b'</subtitle></subtitles></USFSubtitles>')
back = usf.USFReader().read(hand)
check('hand-written: the text', back[0]['text'], 'Hi')
check('hand-written: own notes only, each its ID', sorted(note['text'] for note in back[0]['notes'].values()),
      ['No ID', 'One', 'Two'])
check('hand-written: bad state ignored', 'review' in back[0], False)

print('The project as the app opens and saves it')
session.SUBTITLE = Subtitle()
check('a field of the project', session.SUBTITLE.review_settings, None)
session.SUBTITLE.review_settings = {'approve_needs_check': True}
check('settings()', review.settings(), {'approve_needs_check': True})
session.SUBTITLE.review_settings = None
check('settings() defaults', review.settings(), {'approve_needs_check': False})

print('IDs')
_draws = iter(['_startsLow123', 'AfterThat_12'])
_token = review.secrets.token_urlsafe
review.secrets.token_urlsafe = lambda _n: next(_draws)
check('never starting with "_" (a key the app keeps to itself)', review.new_id(), 'AfterThat_12')
review.secrets.token_urlsafe = _token
check('12 characters', {len(review.new_id()) for _ in range(200)}, {12})

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
