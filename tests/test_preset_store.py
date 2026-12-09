"""Quality presets from subtitld.cc: subtitld:// preset links, installing one under cc.<share ID in hex>,
what the browser offers for each (install, update, use, in use; nothing for the ones Subtitld comes with),
checking the track by it, likes and reports with the presets' own calls, and the section in the panel
(modules/quality_check/store.py, interface/preset_browser.py). subtitld.cc is a fake here: its client
answers from memory, and background calls run at once.

Standalone script, like the other suites here; puts this checkout's src/ on the path itself.
"""
import os, sys, tempfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import copy, json
from PySide6.QtWidgets import QApplication
app = QApplication([])
from subtitld.modules import config, session, subtitldcc_links
from subtitld.modules import subtitldcc_service as service
from subtitld.modules.quality_check import presets, store
from subtitld.interface import preset_browser, timeline_theme_browser
from subtitld.interface.translation import _

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


def preset_file(share_id, name, cps=15, languages=('*',)):
    data = copy.deepcopy(presets.get('netflix.fr'))
    data.update(id=store.preset_id(share_id), name=name, languages=list(languages), author='Lúcia',
                licence='CC-BY-4.0')
    data['rules']['reading_speed'] = {'cps': cps, 'wpm': 0}
    return data


def info(share_id, title, version=1, builtin_id=None, guide='own', guide_name=None):
    return {'share_id': share_id, 'preset_id': store.preset_id(share_id), 'builtin_id': builtin_id,
            'official': bool(builtin_id), 'url': f'https://subtitld.cc/{share_id}', 'title': title,
            'owner': 'subtitld' if builtin_id else 'lucia', 'languages': ['*'], 'guide': guide,
            'guide_name': guide_name, 'variants': [], 'rules': ['reading_speed'], 'version': version,
            'downloads': 3, 'likes': 1, 'liked': None,
            'summary': {'cps': 15, 'wpm': 0, 'characters': 42, 'width_percent': 0, 'lines': 2,
                        'min_duration': {'seconds': 1}, 'max_duration': {'seconds': 7}, 'gap': {'frames': 2},
                        'shot_changes': True}}


SITE = {
    'Novela00001': (info('Novela00001', 'Novela das nove'), preset_file('Novela00001', 'Novela das nove', 16)),
    'Kids0000001': (info('Kids0000001', 'Kids TV', guide='other', guide_name='ZDF'),
                    preset_file('Kids0000001', 'Kids TV', 12)),
    'NetflixFr01': (info('NetflixFr01', 'Netflix · French (France)', builtin_id='netflix.fr', guide='netflix'),
                    preset_file('NetflixFr01', 'Netflix · French (France)')),
}
downloaded, asked, calls = [], [], []


class FakeClient:
    def presets(self, language='', guide='', official=None, sort='popular', q='', cursor=None, limit=24):
        asked.append(language)
        results = [dict(entry) for entry, _data in SITE.values() if not guide or entry['guide'] == guide]
        return {'results': results, 'next_cursor': None, 'total': len(results)}

    def preset(self, share_id):
        if share_id not in SITE:
            raise service.ApiError(404, 'not_found') if hasattr(service, 'ApiError') else KeyError(share_id)
        return {**SITE[share_id][0], 'preset': SITE[share_id][1]}

    def download_preset(self, share_id, version=None):
        downloaded.append((share_id, version))
        return json.dumps(SITE[share_id][1]).encode()

    def like_preset(self, share_id):
        calls.append(('like', share_id))
        return {'likes': 2, 'liked': True}

    def unlike_preset(self, share_id):
        calls.append(('unlike', share_id))
        return {'likes': 1, 'liked': False}

    def report_preset(self, share_id, reason, details='', version=None, client=''):
        calls.append(('report', share_id, reason))
        return {}


class Done:
    def isRunning(self):
        return False


def call_now(function, on_success=None, on_failure=None):
    try:
        result = function()
    except Exception as error:  # noqa: BLE001
        if on_failure:
            on_failure(error)
    else:
        if on_success:
            on_success(result)
    return Done()


service.client = lambda token=None: FakeClient()
service.call = call_now
service.is_connected = lambda: True
config_path = Path(tempfile.mkdtemp()) / 'subtitld.config'
config_path.write_text(json.dumps({}))
session.CONFIG = config.Config(config_path)

print('links')
check('a preset link', subtitldcc_links.parse('subtitld://subtitld.cc/preset/Novela00001'),
      {'site': 'subtitld.cc', 'preset': 'Novela00001'})
check('not a share ID, or more after it', (subtitldcc_links.parse('subtitld://subtitld.cc/preset/short'),
                                           subtitldcc_links.parse('subtitld://subtitld.cc/preset/Novela00001/2')),
      (None, None))

print('installing')
novela = SITE['Novela00001'][0]
from subtitld.modules import theme_store
check('the id is the share ID in hex, as themes\'', store.preset_id('Novela00001'), theme_store.theme_id('Novela00001'))
check('nothing installed yet', store.state(novela), 'install')
check('one Subtitld comes with is here already', store.state(SITE['NetflixFr01'][0]), 'builtin')
installed = store.save(*store.fetch('Novela00001'))
check('installed among the user\'s presets', (installed, installed in presets.user_presets()),
      (store.preset_id('Novela00001'), True))
check('where it came from is kept in it, and its version in the config',
      (presets.get(installed)['origin']['share_id'], session.CONFIG['quality_check']['installed'][installed]),
      ('Novela00001', {'share_id': 'Novela00001', 'version': 1, 'owner': 'lucia'}))
check('the browser offers to use it', store.state(novela), 'use')
check('or says it is in use', store.state(novela, current=installed), 'in_use')
check('a newer version on subtitld.cc is an update', store.state(dict(novela, version=2)), 'update')
for name, data in (('a file under another id', json.dumps(SITE['Kids0000001'][1]).encode()),
                   ('not JSON', b'<html>'), ('not a preset', b'{"id": "cc.9e8afa5a974d34d3"}')):
    try:
        store.save('Novela00001', 1, data)
        check(f'{name} is refused', 'saved', 'refused')
    except store.StoreError:
        check(f'{name} is refused', 'refused', 'refused')
presets.delete(installed)
store.forget(installed)
check('deleted, it can be installed again', (store.state(novela), installed in session.CONFIG['quality_check']['installed']),
      ('install', False))

print('the section in the Quality check panel')
browser = preset_browser.PresetBrowser(lambda: presets.ORIGINAL)
check('nothing fetched before it is shown', (browser.loaded, asked), (False, []))
browser.resize(420, 800)
browser.show()
app.processEvents()
check('shown: the presets for the track\'s language', asked, [presets.track_language(presets.ORIGINAL)])
check('not the ones Subtitld comes with', [card.info['share_id'] for card in browser.cards],
      ['Novela00001', 'Kids0000001'])
card = browser.cards[1]
check('its guide on the slanted label: the organisation\'s name', card._task_text.text(), 'ZDF')
check('drawn from the whole preset subtitld.cc sent', card.drawing.rules['reading_speed']['cps'], 12)
check('Install on the corner tab, the globe to its page', (card.main.text(), card.site is not None),
      (_('theme_store.action_install'), True))
picked = []
browser.used.connect(lambda: picked.append(presets.selection(presets.ORIGINAL)[0]['id']))
card.main.click()
kids = store.preset_id('Kids0000001')
check('Install: installed, and the track checked by it', (kids in presets.user_presets(), picked), (True, [kids]))
states = {card.info['share_id']: card.state for card in browser.cards}
check('its card says In use; the other offers to install', states, {'Novela00001': 'install', 'Kids0000001': 'in_use'})
presets.choose(presets.ORIGINAL, 'netflix.fr')
browser.track_changed()
check('another preset picked: Use again', {c.info['share_id']: c.state for c in browser.cards}['Kids0000001'], 'use')

print('likes and reports, with the presets\' own calls')
card = browser.cards[0]
card.like.click()
check('liked', (calls[-1], card.info['liked'], card.like.text()), (('like', 'Novela00001'), True, '2'))
dialog = timeline_theme_browser.ReportDialog(browser, card.info)
check('the presets\' reasons', [button.property('reason') for button in dialog.reasons.buttons()],
      list(preset_browser.REPORT_REASONS))
check('their own wording', dialog.reasons.buttons()[0].text(), _('preset_store.report_reason_wrong'))
dialog.reasons.buttons()[0].click()
dialog.accept()
check('sent as a preset report', calls[-1], ('report', 'Novela00001', 'wrong'))

print('a link to one preset')
browser.show_theme('Novela00001')
check('only that one', [card.info['share_id'] for card in browser.cards], ['Novela00001'])
browser.show_theme('NetflixFr01')
check('one Subtitld comes with: said so, no card', (browser.cards, browser.status.text()),
      ([], _('preset_store.builtin').format(name='Netflix · French (France)')))

print()
print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
