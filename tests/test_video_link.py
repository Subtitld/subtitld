"""Where a project's video was downloaded from (modules/video_link.py): kept by the files that can say it
(USF, USFX and its manifest, ASS and SSA, WebVTT), remembered with the downloaded file here, given with the
video to co-editors on subtitld.cc, and offered to download again when a project opens without its video.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself: the venv holds a NON-editable install, and importing that
instead silently tests stale code.
"""
import os, sys, tempfile, zipfile
from pathlib import Path
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_xdg = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_xdg, _key.lower())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
from subtitld.modules import ass, collab_media, file_io, media_links, session, usf, webvtt
from subtitld.modules.segment import Subtitle
from subtitld.modules.video_link import web_link

fails = []


def check(name, got, want):
    ok = got == want
    print(f'  [{"OK " if ok else "FAIL"}] {name}: {got!r}' + ('' if ok else f'   (want {want!r})'))
    if not ok:
        fails.append(name)


LINK = 'https://www.youtube.com/watch?v=abc123&t=4'
segments = [{'start': 1.0, 'end': 2.0, 'text': 'Hello'}]

print('a link, or not')
check('https', web_link(LINK), LINK)
check('trimmed', web_link(f'  {LINK} '), LINK)
check('no other scheme', [web_link(v) for v in ('javascript:alert(1)', 'file:///etc/passwd', 'ftp://x/y')], ['', '', ''])
check('no spaces nor line breaks', [web_link(v) for v in ('https://a b', 'https://a\nb', None)], ['', '', ''])

print('the files that keep it')
reader = usf.USFReader()
reader.read(usf.USFWriter().write(segments, video_url=LINK))
check('USF', reader.video_url, LINK)
reader.read(usf.USFWriter().write(segments))
check('USF without one', reader.video_url, None)
reader.read(usf.USFWriter().write(segments, video_url='javascript:alert(1)'))
check('USF: never another kind of link', reader.video_url, None)
check('ASS', ass.video_link(ass.write(segments, video_url=LINK)), LINK)
check('SSA', ass.video_link(ass.write(segments, fmt='ssa', video_url=LINK)), LINK)
check('ASS without one', ass.video_link(ass.write(segments)), None)
vtt = webvtt.write(segments, video_url=LINK)
check('WebVTT, in a NOTE', (webvtt.video_link(vtt), 'NOTE\nVideo: ' + LINK in vtt), (LINK, True))
check('WebVTT: the NOTE is no subtitle', [s['text'] for s in webvtt.parse(vtt)], ['Hello'])
check('WebVTT: a NOTE among the cues is no header\'s',
      webvtt.video_link('WEBVTT\n\n00:01.000 --> 00:02.000\nHi\n\nNOTE\nVideo: ' + LINK + '\n'), None)

print('a project file: saved, peeked, opened')
folder = Path(tempfile.mkdtemp())
video = folder / 'downloaded.mp4'
video.write_bytes(b'')
session.SUBTITLE = Subtitle({'language': 'en-us', 'segments': [dict(s) for s in segments], 'video_url': LINK})
session.VIDEO = {'filepath': str(video)}
session.FORMAT = {}
project = folder / 'project.usfx'
file_io.save_file(str(project), 'USFX')
with zipfile.ZipFile(project) as bundle:
    manifest = bundle.read('manifest.xml').decode()
check('the manifest names it with the video',
      f'path="{video}"' in manifest and 'url="https://www.youtube.com/watch?v=abc123&amp;t=4"' in manifest, True)
check('peeked', file_io.peek_video_url(str(project)), LINK)
for extension, fmt in (('usf', 'USF'), ('ass', 'ASS'), ('vtt', 'VTT')):
    saved = folder / f'project.{extension}'
    file_io.save_file(str(saved), fmt)
    check(f'peeked from a .{extension}', file_io.peek_video_url(str(saved)), LINK)
    session.SUBTITLE.video_url = None
    file_io.process_subtitles_file(str(saved))
    check(f'opened from a .{extension}', session.SUBTITLE.video_url, LINK)
srt = folder / 'project.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:02,000\nHello\n', encoding='utf-8')
file_io.process_subtitles_file(str(srt))
check('a file that says none leaves none of the last one\'s', session.SUBTITLE.video_url, None)
session.SUBTITLE.video_url = None
file_io.process_subtitles_file(str(project))
check('opened from the .usfx', session.SUBTITLE.video_url, LINK)

print('opening it where its video is not')
from subtitld.interface import open_url, startscreen
video.unlink()
offered, loaded, asked = [], [], []
open_url.offer_project_video = lambda window, path, url: offered.append((path, url))
startscreen.load_productionscreen = lambda window: loaded.append(session.VIDEO.get('filepath'))
startscreen.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (asked.append(True) or '', ''))
session.SUBTITLE, session.VIDEO = Subtitle(), {}
check('the download is offered, nothing opened yet',
      (startscreen.open_files(None, [str(project)]), offered, loaded, asked),
      (False, [(str(project), LINK)], [], []))
offered.clear()
check('not when the opener says not to ask', (startscreen.open_files(None, [str(project)], ask=False), offered, asked),
      (False, [], []))
check('choosing a copy instead asks for the file',
      (startscreen.open_files(None, [str(project)], offer_download=False), offered, asked), (False, [], [True]))

print('this computer remembers which download came from where')
session.CONFIG = {}
media_links.remember(str(folder / 'a.mp4'), LINK)
media_links.remember(str(folder / 'b.mp4'), 'javascript:alert(1)')
check('a download', media_links.link_for(str(folder / 'a.mp4')), LINK)
check('never another kind of link', media_links.link_for(str(folder / 'b.mp4')), None)
check('nor a file it did not download', media_links.link_for(str(folder / 'c.mp4')), None)
for number in range(media_links.REMEMBERED + 5):
    media_links.remember(str(folder / f'{number}.mp4'), LINK)
check('the newest only', (len(session.CONFIG['open_link']['downloaded']), media_links.link_for(str(folder / 'a.mp4'))),
      (media_links.REMEMBERED, None))

print('co-editors have it with the video')
here = folder / 'here.mp4'
here.write_bytes(b'video')
session.VIDEO = {'filepath': str(here)}
session.SUBTITLE = Subtitle({'video_url': LINK})
check('the video\'s entry of the media list', [(f['kind'], f['source_url']) for f in collab_media.project_files()],
      [('video', LINK)])
session.SUBTITLE.video_url = None
check('empty when not known', collab_media.project_files()[0]['source_url'], '')

print('the card offers it')
window = QWidget()
card = open_url.OpenUrlCard(window)
done, chosen, cancelled = [], [], []
card.offer(LINK, done.append, choose=lambda: chosen.append(True), cancelled=lambda: cancelled.append(True))
check('offered, the link not to edit, a copy to choose instead',
      (card._state, card.field.isHidden(), card.choose_row.isHidden(), card.primary.text()),
      ('offer', True, False, 'Download'))
card.choose_video()
check('choosing a copy', (chosen, cancelled, card._state), ([True], [], None))
card.offer(LINK, done.append, cancelled=lambda: cancelled.append(True))
check('no copy to choose when none was offered', card.choose_row.isHidden(), True)
card.cancel()
check('given up', (cancelled, done), ([True], []))
card.offer(LINK, done.append, cancelled=lambda: cancelled.append(True))
card._link = LINK
got = folder / 'got.mp4'
card._open_editor(str(got))
check('downloaded: for the project, and remembered', (done, media_links.link_for(str(got))), ([str(got)], LINK))
card.offer(LINK, done.append, cancelled=lambda: cancelled.append(True))
card.begin()
check('a link of its own then gives the offer up', (card._purpose, card._state, len(cancelled)), (None, 'enter', 2))

print('FAILED: ' + ', '.join(fails) if fails else 'all passed')
sys.exit(1 if fails else 0)
