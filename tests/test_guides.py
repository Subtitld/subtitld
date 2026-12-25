"""Guides (VIDEO_LAYERS_PLAN.md, Guides; modules.guides): video layers that
are never drawn, holding a motion track other cues follow. The model (the
role, kept out of the picture and of renders, a free layer, followers by
id), a subtitle following through its margins and a drawn mask through its
region, the followers made again when the guide or they move, a track
removed, USF and cuts carrying them; the panel's Guide type and what it
shows in the pile's place.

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
from subtitld.modules import (cue_ids, cue_kinds, guides, history, keyframes, position, session, subtitles, tracking,
                              usf, video_layer_builtin, video_layer_chain, video_layer_place)
from subtitld.modules.segment import Subtitle

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


session.CONFIG = {}
session.VIDEO = {'duration': 100.0, 'framerate': 25}
session.SUBTITLE = Subtitle(segments=[])

# A track moving right a tenth of the picture a second, lost for a moment.
SAMPLES = [[i / 10, 0.5 + i / 100, 0.4, 0.1, 0.1, 0.0 if i == 20 else 1.0] for i in range(41)]


def tracked_guide(start=10.0, end=14.0, layer=2, gid='g1'):
    guide = guides.new_guide(start, end, layer=layer, text='The sign')
    guide['id'] = gid
    tracking.store(guide, tracking.make('mock/steady', 1.0, [0.45, 0.35, 0.1, 0.1], 10.0, SAMPLES, links=[]))
    return guide


print('the model')
guide = tracked_guide()
picture = dict(cue_kinds.new_video_layer(10, 14, layer=1, effect=video_layer_builtin.FILL), id='p1')
check('a guide is a video layer, its role guide', (cue_kinds.kind_of(guide), guide['role'], cue_kinds.is_guide(guide)),
      ('video', 'guide', True))
check('never drawn: not a picture layer, never below one, no render even with a pile',
      (cue_kinds.picture_layers([guide, picture]) == [picture], cue_kinds.below(dict(picture, layer=3), [guide]),
       video_layer_chain.has_effects(dict(guide, effects=picture['effects']))), (True, [], False))
check('its track holds no links', guides.track_of(guide)['links'], [])
check('the lowest free layer', (guides.free_layer([picture], 10, 12), guides.free_layer([picture, guide], 11, 12),
                                guides.free_layer([picture, guide], 20, 21)), (2, 3, 1))
check('a label, else its layer', (guides.label(guide), guides.label(dict(guide, text=''))),
      ('The sign', 'guide.unnamed'))

sub = {'start': 11.0, 'end': 13.0, 'text': 'Look', 'id': 's1', 'position': {'h': '10%', 'v': '10%'}}
mask = dict(cue_kinds.new_video_layer(10.5, 12.0, layer=1, region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}),
            id='m1', role='mask', mask_shape='rect')
made_mask = dict(cue_kinds.new_video_layer(10, 12, layer=4, effect=video_layer_builtin.SHAPES), id='m2', role='mask')
far = {'start': 30.0, 'end': 31.0, 'text': 'Later', 'id': 's2'}
mark = {'kind': 'mark', 'start': 11.0, 'end': 11.0, 'text': 'x', 'id': 'k1'}
check('who can follow: a subtitle, any mask, a picture layer (where it is laid); not a mark, not a guide',
      [guides.can_follow(c) for c in (sub, mask, made_mask, picture, mark, guide)], [True, True, True, True, False, False])
segments = [guide, picture, sub, mask, far]
check('offered where its track meets the span', ([g['id'] for g in guides.offered(sub, segments)],
                                                guides.offered(far, segments)), (['g1'], []))
check('its samples, counted from the follower\'s start', [s[0] for s in guides.samples_for(guide, sub)][:3] +
      [guides.samples_for(guide, sub)[-1][0]], [0.0, 0.1, 0.2, 2.0])

print('a subtitle follows')
link = guides.follow(sub, guide, links=tracking.default_links(sub))
check('a copy of the part it covers, with the guide\'s id and the margins linked',
      (link['guide'], len(link['samples']), link['links'], 'anchor' in link),
      ('g1', 21, list(tracking.DEFAULT_LINKS), False))
check('its reference: the guide\'s, where the follower is', link['reference'], 0.0)
tracking.apply(sub, link)
check('keyed: its margin moves with the track', [round(position.as_percent(position.at(sub, t).h), 1) for t in (0, 1, 2)],
      [10.0, 20.0, 30.0])
check('it follows the guide', (guides.guide_of(sub, segments) is guide, guides.followers(guide, segments) == [sub]),
      (True, True))

print('a mask follows')
link = guides.follow(mask, guide, links=tracking.default_links(mask))
check('through its region', link['links'], list(tracking.REGION_LINKS))
tracking.apply(mask, link)
check('its region keyed, centred on the tracked box, its size kept',
      [{k: round(v, 2) for k, v in video_layer_place.region_at(mask, t).items()} for t in (0.5, 1.0)],
      [{'x': 0.5, 'y': 0.3, 'w': 0.2, 'h': 0.2}, {'x': 0.55, 'y': 0.3, 'w': 0.2, 'h': 0.2}])
check('the region\'s anchor kept on the track', tracking.of(mask)['anchor'], {'region': {'x': 0.5, 'y': 0.3, 'w': 0.2, 'h': 0.2}})
check('both follow it', [c['id'] for c in guides.followers(guide, segments)], ['s1', 'm1'])

print('moved')
guide['start'] += 1.0
guide['end'] += 1.0
changed = guides.refresh_moved([guide], segments)
check('the guide moved a second later: its followers made again',
      ([c['id'] for c in changed], tracking.of(sub)['samples'][0][0], tracking.of(mask)['samples'][0][0]),
      (['s1', 'm1'], 0.0, 0.5))
check('the subtitle where it was placed at the reference (now a second in), moving from there',
      [round(position.as_percent(position.at(sub, t).h), 1) for t in (0, 1, 1.5)], [0.0, 10.0, 15.0])
sub['start'], sub['end'] = 20.0, 21.0
check('a follower moved past the track: it stops following, its keys gone',
      ([c['id'] for c in guides.refresh_moved([sub], segments)], tracking.tracked(sub), keyframes.animates(sub, 'position.h')),
      (['s1'], False, False))
check('the place it had stays', sub['position'], {'h': '10%', 'v': '10%'})
guide.pop('tracking')
check('the guide\'s track gone: the mask stops following', ([c['id'] for c in guides.refresh(guide, segments)],
                                                            tracking.tracked(mask), keyframes.animates(mask)),
      (['m1'], False, False))

print('kept in USF')
guide = tracked_guide()
mask = dict(cue_kinds.new_video_layer(10.5, 12.0, layer=1, region={'x': 0.2, 'y': 0.2, 'w': 0.2, 'h': 0.2}),
            id='m1', role='mask', mask_shape='rect')
tracking.apply(mask, guides.follow(mask, guide, links=tracking.default_links(mask)))
sub = {'start': 11.0, 'end': 13.0, 'text': 'Look', 'id': 's1'}
tracking.apply(sub, guides.follow(sub, guide, links=tracking.default_links(sub)))
back = {c.get('id'): c for c in usf.USFReader().read(usf.USFWriter().write([guide, mask, sub]))}
check('the guide, its role and track', (back['g1'].get('role'), guides.track_of(back['g1']) == guides.track_of(guide)),
      ('guide', True))
check('the mask follows it, keys and all', (tracking.of(back['m1']) == tracking.of(mask),
                                            keyframes.of(back['m1']) == keyframes.of(mask)), (True, True))
check('the subtitle too', tracking.of(back['s1']) == tracking.of(sub), True)
check('and they still find it', [guides.guide_of(back[k], list(back.values())) is back['g1'] for k in ('m1', 's1')],
      [True, True])

print('two guides, a value each')
one, two = tracked_guide(gid='g1'), tracked_guide(layer=3, gid='g2')
two['tracking']['samples'] = [[i / 10, 0.5, 0.4, 0.1 * (1 + i / 40), 0.1 * (1 + i / 40), 1.0] for i in range(41)]
sub = {'start': 11.0, 'end': 13.0, 'text': 'Look', 'id': 's1', 'position': {'h': '10%', 'v': '10%'}}
segments = [one, two, sub]
check('no links: following it is nothing', guides.follow(sub, one)['links'], [])
tracking.apply(sub, guides.follow(sub, one))
check('so it does not follow', tracking.tracked(sub), False)
tracking.apply(sub, guides.follow(sub, one, links=[{'channel': 'x', 'property': 'position.h'}]))
tracking.apply(sub, guides.follow(sub, two, links=[{'channel': 's', 'property': 'scale'}]))
check('one copy a guide', (guides.guide_ids(sub), isinstance(sub['tracking'], list)), (['g1', 'g2'], True))
check('each value from its own', (tracking.key_of(tracking.linked(sub, 'position.h')[0]),
                                  tracking.key_of(tracking.linked(sub, 'scale')[0]), tracking.linked(sub, 'opacity')),
      ('g1', 'g2', (None, None)))
check('both keyed', (keyframes.animates(sub, 'position.h'), keyframes.animates(sub, 'scale')), (True, True))
check('a follower of both', (guides.followers(one, segments) == [sub], guides.followers(two, segments) == [sub]), (True, True))
two['start'] += 0.5
two['end'] += 0.5
guides.refresh(two, segments)
check('one guide moved: only its copy made again (its reference half a second later)',
      (tracking.of(sub, 'g2')['reference'], tracking.of(sub, 'g1')['reference']), (0.5, 0.0))
back = usf.USFReader().read(usf.USFWriter().write(segments))
check('USF keeps both', [tracking.key_of(e) for e in tracking.entries(back[2])], ['g1', 'g2'])
first, second = tracking.split(sub, 1.0)
check('cut: each half both copies', ([tracking.key_of(e) for e in first], [tracking.key_of(e) for e in second]),
      (['g1', 'g2'], ['g1', 'g2']))
tracking.remove(sub, 'g2')
check('one taken away: its keys go, the other stays', (guides.guide_ids(sub), keyframes.animates(sub, 'scale'),
                                                      keyframes.animates(sub, 'position.h'), isinstance(sub['tracking'], dict)),
      (['g1'], False, True, True))

print('cut')
session.SUBTITLE = Subtitle(segments=[tracked_guide()])
guide = session.SUBTITLE.segments[0]
subtitles.slice_subtitle(selected_subtitle=guide, position=12.0)
halves = guides.guides(session.SUBTITLE.segments)
check('a guide cut: two guides, each its part of the track',
      ([len(guides.track_of(g)['samples']) for g in halves], [h['start'] for h in halves]), ([20, 21], [10.0, 12.0]))

print('the panel')
from subtitld.interface.translation import _  # noqa: E402
from subtitld.interface.video_layer_panel import VideoLayerPanel  # noqa: E402
layer = dict(cue_kinds.new_video_layer(0, 2, layer=1, effect=video_layer_builtin.FILL), text='Spot')
follower = {'start': 0.5, 'end': 1.5, 'text': 'Hi'}
session.SUBTITLE = Subtitle(segments=[layer, follower])
cue_ids.ensure_ids(session.SUBTITLE.segments)
layer, follower = session.SUBTITLE.segments
shown = {'cue': layer}
panel = VideoLayerPanel(lambda: shown['cue'])
panel.show()
panel.refresh()
combo = panel.type_selector.combobox
check('three types', [combo.itemText(i) for i in range(combo.count())],
      [_('video_layer.type.picture'), _('video_layer.mask'), _('guide.type')])
steps = len(history.ALL_HISTORY)
combo.setCurrentIndex(2)
combo.activated.emit(2)
check('made a guide: one step; its pile waits, hidden; what it holds in its place',
      (layer.get('role'), len(history.ALL_HISTORY) - steps, [e['id'] for e in layer['effects']],
       panel.pile_scroll.isVisible(), panel.guide_box.isVisible(), panel.mask_box.isVisible()),
      ('guide', 1, [video_layer_builtin.FILL], False, True, False))
check('nothing tracked yet: said, Track motion offered, nothing to remove',
      (panel.guide_state.text(), panel.guide_track_button.text(), panel.guide_remove_button.isVisible()),
      (_('guide.empty'), _('tracking.track_motion'), False))
tracking.store(layer, tracking.make('mock/steady', 0.5, [0.45, 0.35, 0.1, 0.1], 10.0,
                                    [[i / 10, 0.5, 0.4, 0.1, 0.1, 1.0] for i in range(21)], links=[]))
tracking.apply(follower, guides.follow(follower, layer, links=tracking.default_links(follower)))
panel.refresh()
check('tracked: how long, who follows; removable',
      (panel.guide_state.text(), panel.guide_remove_button.isVisible()),
      (_('guide.tracked').format(seconds='2.0') + ' ' + _('guide.followers').format(count=1), True))
panel.guide_remove_button.click()
check('its track removed: the follower stops following', (guides.track_of(layer), tracking.tracked(follower),
                                                         panel.guide_remove_button.isVisible()), (None, False, False))
combo.setCurrentIndex(0)
combo.activated.emit(0)
check('a picture layer again: its pile back', ('role' in layer, panel.pile_scroll.isVisible(), panel.guide_box.isVisible(),
                                             video_layer_chain.has_effects(layer)), (False, True, False, True))

print('FAILED:' if fails else 'ALL PASS', fails if fails else '')
sys.exit(1 if fails else 0)
