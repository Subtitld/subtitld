"""modules.quality_check: presets (built in, chosen per track and language,
variants, made custom, saved, imported, exported, the old settings moved
over, kept in the project's USFX), the rules (reading speed, characters per
line counted half for narrow characters, lines, durations and gaps in
frames, overlaps, shot changes, line breaks, joining and balancing lines,
translations by their own preset), and the fixes, one at a time and all at
once, undone as one step.

Standalone, like the other suites here; puts this checkout's src/ on the path.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, history, session, usf
from subtitld.modules import quality_check as qc
from subtitld.modules.quality_check import builtin, presets, textfit

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def project(cues, language='en-us', fps=24, cuts=()):
    session.SUBTITLE.reset()
    session.SUBTITLE.quality = None
    session.SUBTITLE.language = language
    session.VIDEO = {'framerate': fps, 'shot_changes': list(cuts), 'width': 1920, 'height': 1080}
    session.SUBTITLE.segments = [dict(cue) for cue in cues]
    session.document_loaded()
    history.history_clear()
    return session.SUBTITLE.segments


def codes(cue=None):
    found = qc.report() if cue is None else qc.issues_for(cue)
    return sorted(issue.code for issue in found)


session.CONFIG = config.Config(Path(_xdg) / 'subtitld.config')
session.CONFIG['quality_check']['enabled'] = True

print('built-in presets')
every = builtin.presets()
check('all valid', all(presets.validate(p) == presets.validate(presets.validate(p)) for p in every), True)
check('ids unique', len({p['id'] for p in every}), len(every))
check('Netflix per language', sorted(p['id'] for p in every if p['id'].startswith('netflix.'))[:4],
      ['netflix.ar', 'netflix.cs', 'netflix.de', 'netflix.en'])
check('each names its source', all(p['source'] for p in every if p['id'] != 'subtitld.classic'), True)
check('English checked by Netflix English', presets.builtin_default('en-us'), 'netflix.en')
check('Brazilian Portuguese', presets.builtin_default('pt-br'), 'netflix.pt-br')
check('European Portuguese falls to its base', presets.builtin_default('pt-pt'), 'netflix.pt-br')
check('a language Netflix has no guide for', presets.builtin_default('eo'), 'subtitld.classic')
french = presets.get('netflix.fr')
check('French adults 17 CPS', french['rules']['reading_speed']['cps'], 17)
check('French children 13 CPS', presets.apply_variants(french, ['children'])['reading_speed']['cps'], 13)
check('French SDH children 17 CPS', presets.apply_variants(french, ['sdh', 'children'])['reading_speed']['cps'], 17)
check('Japanese counts narrow half', presets.get('netflix.ja')['rules']['line_length']['half_width'], True)
check('BBC online counts width', presets.get('bbc.online')['rules']['line_length']['width_percent'], 68)
check('a rule it does not know is left out',
      presets.validate({**french, 'rules': {'tomorrow': {}, 'lines': {'maximum': 99}}})['rules'], {'lines': {'maximum': 10}})
try:
    presets.validate({'format': 'other'})
    check('not a preset refused', False, True)
except presets.PresetError:
    check('not a preset refused', True, True)

print('counting')
check('plain length', textfit.length('Hello world'), 11)
check('half width', textfit.length('ABC 漢字', half_width=True), 4.0)
check('tags are not characters', textfit.plain_lines('<i>Hello</i>\nworld'), ['Hello', 'world'])
check('leading word', textfit.ends_on_leading_word('I went to the', 'en'), True)
check('not after punctuation', textfit.ends_on_leading_word('Stop, the.', 'en'), False)
check('rebreak keeps tags', textfit.rebreak('<i>This is a sentence that is quite long for one line</i>', 42, 2, 'en'),
      '<i>This is a sentence that\nis quite long for one line</i>')
check('rebreak avoids ending on "the"', textfit.rebreak('I saw the big dog running in the park today', 26, 2, 'en'),
      'I saw the big dog\nrunning in the park today')
check('too many words for the lines', textfit.rebreak('a ' * 60, 10, 2), None)
check('one line when asked', textfit.rebreak('Short\ntext', 42, 2, prefer_one_line=True), 'Short text')

print('reading speed, lines, durations')
cues = project([{'start': 0.0, 'end': 1.0, 'text': 'This text is read far too quickly.'},
                {'start': 5.0, 'end': 9.0, 'text': 'A line that is much too long for Netflix, over forty-two'},
                {'start': 10.0, 'end': 10.5, 'text': 'Hi'},
                {'start': 20.0, 'end': 28.0, 'text': 'Long'},
                {'start': 30.0, 'end': 33.0, 'text': 'One\nTwo\nThree'}])
check('too fast', codes(cues[0]), ['cps'])
check('too long a line', codes(cues[1]), ['cpl'])
check('too short', codes(cues[2]), ['too_short'])
check('too long', codes(cues[3]), ['too_long'])
check('too many lines', 'lines' in codes(cues[4]), True)
check('statistics failed', qc.stats_failed(cues[0]), {'cps'})
check('not approved', qc.approved(cues[0]), False)
session.CONFIG['quality_check']['enabled'] = False
check('approved while the check is off', qc.approved(cues[0]), True)
session.CONFIG['quality_check']['enabled'] = True
check('5/6 s is 20 frames at 24 fps',
      codes(project([{'start': 0.0, 'end': 20 / 24, 'text': 'Hi'}])[0]), [])
check('19 frames is short', codes(project([{'start': 0.0, 'end': 19 / 24, 'text': 'Hi'}])[0]), ['too_short'])
cues = project([{'start': 0.0, 'end': 2.0, 'text': 'こんにちは、元気ですか、今日は'}], language='ja')
check('Japanese CPL 13', [i.values for i in qc.issues_for(cues[0]) if i.code == 'cpl'], [{'value': 15, 'limit': 13}])

print('marks and titles are not checked')
cues = project([{'start': 0.0, 'end': 0.1, 'text': 'x' * 90, 'kind': 'mark'},
                {'start': 1.0, 'end': 1.1, 'text': 'x' * 90, 'kind': 'title'}])
check('none', codes(), [])

print('gaps and overlaps')
cues = project([{'start': 0.0, 'end': 2.0, 'text': 'One.'}, {'start': 2.0 + 1 / 24, 'end': 4.0, 'text': 'Two.'},
                {'start': 4.0 + 5 / 24, 'end': 6.0, 'text': 'Three.'}, {'start': 5.9, 'end': 8.0, 'text': 'Four.'},
                {'start': 8.0 + 2 / 24, 'end': 10.0, 'text': 'Five.'}, {'start': 11.0, 'end': 13.0, 'text': 'Six.'}])
check('1 frame is too small', codes(cues[0]), ['too_small'])
check('5 frames should be closed', codes(cues[1]), ['closable'])
check('overlap', codes(cues[2]), ['overlap'])
check('2 frames is right', codes(cues[3]), [])
check('a second is right', codes(cues[4]), [])
check('closing the gap', qc.fix_for(qc.issues_for(cues[1])[0]), {'end': round(4.0 + 3 / 24, 3)})
check('ending before the overlap', qc.fix_for(qc.issues_for(cues[2])[0]), {'end': round(5.9 - 2 / 24, 3)})

print('shot changes (Netflix: half a second, 2 frames)')
cut = 10.0
cues = project([{'start': cut + 5 / 24, 'end': 12.0, 'text': 'Just after.'}], cuts=[cut])
check('starts 5 frames after a cut', codes(cues[0]), ['start_after_cut'])
check('snapped to it', qc.fix_for(qc.issues_for(cues[0])[0]), {'start': cut})
cues = project([{'start': cut - 4 / 24, 'end': 12.0, 'text': 'Just before.'}], cuts=[cut])
check('starts 4 frames before a cut', codes(cues[0]), ['start_before_cut'])
check('brought half a second before', qc.fix_for(qc.issues_for(cues[0])[0]), {'start': 9.5})
cues = project([{'start': 7.0, 'end': cut - 6 / 24, 'text': 'Ends near.'}], cuts=[cut])
check('ends 6 frames before a cut', codes(cues[0]), ['end_before_cut'])
check('ends 2 frames before it', qc.fix_for(qc.issues_for(cues[0])[0]), {'end': round(cut - 2 / 24, 3)})
cues = project([{'start': 7.0, 'end': cut - 2 / 24, 'text': 'Right.'}], cuts=[cut])
check('2 frames before a cut is right', codes(cues[0]), [])
cues = project([{'start': 7.0, 'end': cut + 3 / 24, 'text': 'Hangs over.'}], cuts=[cut])
check('ends 3 frames after a cut', codes(cues[0]), ['end_after_cut'])
cues = project([{'start': 7.0, 'end': 12.0, 'text': 'Crosses.'}], cuts=[cut])
check('crossing is fine for Netflix', codes(cues[0]), [])
presets.choose(None, 'bbc.broadcast')
check('crossing is a warning for the BBC', codes(cues[0]), ['crosses_cut'])
presets.choose(None, 'netflix.en')
cues = project([{'start': 7.0, 'end': 12.0, 'text': 'No shots known.'}])
check('nothing without shot changes', codes(cues[0]), [])
cues = project([{'start': cut - 0.3, 'end': cut - 0.1, 'text': 'Hi'}], cuts=[cut])
check('made longer within its shot', qc.fix_for([i for i in qc.issues_for(cues[0]) if i.code == 'too_short'][0]),
      {'start': round(cut - 2 / 24 - 20 / 24, 3), 'end': round(cut - 2 / 24, 3)})

cues = project([{'start': 6.0, 'end': cut - 5 / 24, 'text': 'Before the cut.'},
                {'start': cut + 5 / 24, 'end': 12.0, 'text': 'After the cut.'}], cuts=[cut])
plan = qc.plan_all()
check('fixing all chains them on the cut', [change.after for change in plan],
      [{'end': round(cut - 2 / 24, 3)}, {'start': cut}])
qc.apply_changes(plan)
check('and nothing is left', codes(), [])
cues = project([{'start': 6.0, 'end': cut - 0.1, 'text': 'Gap with a cut in it.'},
                {'start': cut + 0.1, 'end': 12.0, 'text': 'Next.'}], cuts=[cut])
check('a gap over a cut is not closed across it', [i.code for i in qc.report() if i.rule == 'gap'], [])

print('line rules')
cues = project([{'start': 0.0, 'end': 3.0, 'text': 'Keep this\nshort'},
                {'start': 4.0, 'end': 8.0, 'text': 'We walked all the way to the\nend of the road together'}])
check('Netflix English joins short lines', codes(cues[0]), ['one_line'])
check('joined', qc.fix_for(qc.issues_for(cues[0])[0]), {'text': 'Keep this short'})
check('a line ends on "the"', codes(cues[1]), ['leading_word'])
check('broken elsewhere', qc.fix_for(qc.issues_for(cues[1])[0]),
      {'text': 'We walked all the way\nto the end of the road together'})

print('presets per project')
cues = project([{'start': 0.0, 'end': 2.0, 'text': 'Twenty characters!!'}])
check('the app default', presets.selection()[0]['id'], 'netflix.en')
presets.choose(None, 'netflix.en', ['children'])
check('children', presets.resolved()['reading_speed']['cps'], 17)
check('remembered for the language', session.CONFIG['quality_check']['defaults']['en-us'],
      {'preset': 'netflix.en', 'variants': ['children']})
presets.set_value(None, 'reading_speed', 'cps', 9)
preset, variants, own = presets.selection()
check('a value changed makes it custom', (preset['id'], preset['based_on'], variants, own), ('custom', 'netflix.en', [], True))
check('with the variant made its value', preset['rules']['line_length']['characters'], 42)
check('checked by the new value', codes(cues[0]), ['cps'])
presets.set_rule(None, 'reading_speed', False)
check('a rule turned off', codes(cues[0]), [])
saved = presets.save_as(None, 'My house style')
check('saved as the user\'s', (saved, presets.selection()[0]['name']), ('user.my-house-style', 'My house style'))
check('in the user\'s folder', (presets.folder() / 'user.my-house-style.json').is_file(), True)
exported = Path(_xdg) / 'exported.json'
presets.export(None, exported)
check('exported', json.loads(exported.read_text())['id'], 'user.my-house-style')
presets.delete('user.my-house-style')
check('deleted', 'user.my-house-style' in presets.all_presets(), False)
check('imported back', presets.import_file(exported), 'user.my-house-style')
check('importing a built-in id keeps the built-in',
      presets.install(presets.get('netflix.fr')), 'netflix.fr.copy')

print('kept in the USFX')
presets.choose(None, 'netflix.en', ['sdh'] if presets.variant_ids(presets.get('netflix.en')) else [])
presets.choose('fr', 'netflix.fr', ['children'])
written = usf.USFWriter().write(session.SUBTITLE.segments, language='en', quality=session.SUBTITLE.quality)
reader = usf.USFReader()
reader.read(written) if hasattr(reader, 'read') else None
check('written', 'subtitldcc:quality' in written, True)
quality = json.loads(written.split('<subtitldcc:quality>')[1].split('</subtitldcc:quality>')[0])
check('both tracks', sorted(quality['tracks']), ['fr', 'original'])
check('the preset kept whole', quality['tracks']['fr']['preset']['rules']['reading_speed']['cps'], 17)

print('translations by their own preset')
session.CONFIG.setdefault('translation', {})['engine_options'] = {'show_translations': True, 'target_language': 'fr'}
cues = project([{'start': 0.0, 'end': 1.0, 'text': 'Fine.', 'translations': {'fr': 'Bien, mais beaucoup trop vite.'}}])
presets.choose('fr', 'netflix.fr')
found = qc.issues_for(cues[0])
check('the translation is too fast for French', [(i.code, i.track) for i in found], [('cps', 'fr')])
check('said so', 'fr' in qc.message(found[0]), True)
session.CONFIG['translation']['engine_options']['show_translations'] = False
check('not checked while hidden', codes(cues[0]), [])

print('fixing')
cues = project([{'start': 0.0, 'end': 0.4, 'text': 'Hi'}, {'start': 1.5, 'end': 2.5, 'text': 'There.'},
                {'start': 3.0, 'end': 6.0, 'text': 'A line that is far too long to be kept on one line here'}])
issue = [i for i in qc.issues_for(cues[2]) if i.code == 'cpl'][0]
check('one fix', qc.apply_fix(issue), True)
check('broken in two', '\n' in session.SUBTITLE.segments[2]['text'], True)
history.history_undo()
check('undone', '\n' in session.SUBTITLE.segments[2]['text'], False)
plan = qc.plan_all()
check('every subtitle with a fix', [sorted(change.after) for change in plan], [['end'], ['text']])
check('nothing changed yet', session.SUBTITLE.segments[0]['end'], 0.4)
check('applied', qc.apply_changes(plan), 2)
check('left clean', codes(), [])
history.history_undo()
check('all undone in one step', (session.SUBTITLE.segments[0]['end'], '\n' in session.SUBTITLE.segments[2]['text']),
      (0.4, False))

print('the settings before presets')
old = {'quality_check': {'enabled': True, 'reading_speed_cps': 15, 'maximum_characters_per_line': 37}}
presets.migrate(old)
check('a preset of the user\'s', old['quality_check']['defaults']['*'], {'preset': 'user.my-settings', 'variants': []})
check('with their values', presets.get('user.my-settings')['rules']['reading_speed']['cps'], 15)
check('the old keys gone', 'reading_speed_cps' in old['quality_check'], False)
untouched = {'quality_check': {'reading_speed_cps': 21}}
presets.migrate(untouched)
check('defaults left as they were make none', 'defaults' in untouched['quality_check'], False)

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
