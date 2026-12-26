"""A package's check of its preview (VIDEO_ENGINE_PLAN.md, M4): `subtitld
--video-check` plays a video with both of the preview's players, Qt's and
the video engine, and fails when either shows no picture, or when the
engine's library is not there. And the library's build script
(packaging/video-engine/build.sh): the path it writes for a package's own
FFmpeg, and its refusal of headers that are another FFmpeg's.

Skipped without the library or FFmpeg.

Standalone script, like the other suites here. It puts this checkout's src/
on the path itself.
"""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
sys.path.insert(0, str(SRC))
from subtitld.modules.video_engine import library

fails = []


def check(name, ok, got=''):
    print(f'  [{"OK " if ok else "FAIL"}] {name}' + (f': {got}' if got != '' else ''))
    if not ok:
        fails.append(name)


if library.load() is None or not shutil.which('ffmpeg'):
    print('SKIPPED: no video engine library (packaging/video-engine/build.sh) or no ffmpeg')
    sys.exit(0)

work = Path(tempfile.mkdtemp())
environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(SRC))
environment.pop('SUBTITLD_VIDEO_ENGINE', None)
for key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    environment[key] = str(work / key.lower())


def clip(name, source, *codec):
    path = work / name
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', source, '-t', '4',
                    *codec, str(path)], check=True)
    return str(path)


def run(*arguments, code=None, **more):
    """`subtitld --video-check` with these arguments; `code` runs that
    Python in its place (the same environment, and `more` in it)."""
    command = [sys.executable, '-c', code] if code else [sys.executable, '-m', 'subtitld', '--video-check']
    done = subprocess.run(command + list(arguments), env=dict(environment, **more), capture_output=True, text=True,
                          timeout=120)
    return done.returncode, done.stdout + done.stderr


picture = clip('picture.mp4', 'testsrc2=size=320x180:rate=25', '-c:v', 'libx264', '-pix_fmt', 'yuv420p')
black = clip('black.mp4', 'color=black:size=320x180:rate=25', '-c:v', 'libx264', '-pix_fmt', 'yuv420p')

print('The library says what it runs on')
built, running = library.version(), library.linked()
check('the FFmpeg it was built with is the one it runs on', f'Lavc{running[0]}.' in built, (built, running))
check('its file', os.path.isfile(library.where() or ''), library.where())

print('Both players')
code, said = run(picture)
check('a video with a picture passes', code == 0, code)
check("Qt's player is asked", 'Qt showed' in said)
check('the video engine is asked', 'the video engine showed' in said)
check('the library is named', 'video engine: ' in said and 'running on libavcodec' in said)

print('Which player the preview has here')
# The engine, where its FFmpeg decodes AV1 by itself (PySide6's own does not).
HERE = "the preview's player here: "
by_default = 'the video engine' if library.decodes('av1') else "Qt's: the video engine's FFmpeg decodes no AV1 by itself"
check('said first, as it is when nothing is asked', (HERE + by_default + '\n') in said, by_default)
code, said = run('engine', picture, SUBTITLD_VIDEO_ENGINE='0')
check('and when the old player is asked for', (HERE + "Qt's, as asked\n") in said and code == 0, code)

print('One player')
code, said = run('engine', picture)
check('the engine alone passes', code == 0 and 'Qt showed' not in said and 'the video engine showed' in said, code)
code, said = run('qt', picture)
check("Qt's alone passes", code == 0 and 'Qt showed' in said and 'the video engine showed' not in said, code)

print('What fails')
code, said = run('engine', black)
check('a picture of one colour', code == 1 and 'one colour' in said, code)
code, said = run('engine', str(work / 'none.mp4'))
check('a file that is not there', code == 1 and '::error::' in said, code)
code, said = run()
check('no video given', code == 1, code)
WITHOUT = '''
import sys
from subtitld.modules.video_engine import library
library._candidates = lambda: iter(())
from subtitld.modules import video_check
sys.exit(video_check.main(sys.argv[1:]))
'''
code, said = run(picture, code=WITHOUT)
check('a package without the library', code == 1 and '::error::the video engine has no library here' in said, code)
check("its preview is Qt's", (HERE + "Qt's: the video engine has no library here") in said)
code, said = run('qt', picture, code=WITHOUT)
check("Qt's player alone does not ask for it", code == 0, code)

print('The build script')
build = ROOT / 'packaging' / 'video-engine' / 'build.sh'
compiler = shutil.which(os.environ.get('CC', 'cc'))
if not compiler or not sys.platform.startswith('linux') or not shutil.which('readelf'):
    print('  (not here: no compiler or not Linux)')
else:
    out = work / 'plain' / 'libsubtitldvideo.so'
    done = subprocess.run(['sh', str(build), str(out)], capture_output=True, text=True)
    check('builds, into a folder it makes', done.returncode == 0 and out.is_file(), done.stderr[-300:])
    check('no warnings', 'warning' not in done.stderr, done.stderr[-300:])
    dynamic = subprocess.run(['readelf', '-d', str(out)], capture_output=True, text=True).stdout
    check('no path written in it by default', 'PATH' not in dynamic)
    out = work / 'packaged' / 'libsubtitldvideo.so'
    done = subprocess.run(['sh', str(build), str(out)], capture_output=True, text=True,
                          env=dict(os.environ, RPATH='$ORIGIN/../../../PySide6/Qt/lib'))
    dynamic = subprocess.run(['readelf', '-d', str(out)], capture_output=True, text=True).stdout
    # RPATH and not RUNPATH: looked along before LD_LIBRARY_PATH, which a
    # frozen app and a snap set.
    check("a package's own FFmpeg first", '(RPATH)' in dynamic and '$ORIGIN/../../../PySide6/Qt/lib' in dynamic
          and '(RUNPATH)' not in dynamic, [line for line in dynamic.splitlines() if 'PATH' in line])
    # Headers of one FFmpeg and libraries of another: stopped before anything is built.
    headers = work / 'headers' / 'libavcodec'
    headers.mkdir(parents=True)
    (headers / 'version_major.h').write_text('#define LIBAVCODEC_VERSION_MAJOR  61\n')
    other = work / 'other'
    other.mkdir()
    for name in ('avformat', 'avcodec', 'swscale', 'swresample', 'avutil'):
        (other / f'lib{name}.so.99').write_bytes(b'')
    done = subprocess.run(['sh', str(build), str(work / 'mixed.so')], capture_output=True, text=True,
                          env=dict(os.environ, FFMPEG_INCLUDE=str(work / 'headers'), FFMPEG_LIBDIR=str(other)))
    check('headers of another FFmpeg are refused', done.returncode != 0 and 'is not libavcodec 61' in done.stderr
          and not (work / 'mixed.so').exists(), done.stderr[-200:])
    done = subprocess.run(['sh', str(build), str(work / 'none.so')], capture_output=True, text=True,
                          env=dict(os.environ, FFMPEG_INCLUDE=str(work / 'headers'), FFMPEG_LIBDIR=str(work)))
    check('a folder without FFmpeg is said', done.returncode != 0 and 'no avformat library' in done.stderr,
          done.stderr[-200:])

print("Where PySide6's own FFmpeg is looked for")
folders, patterns = library._qt_ffmpeg()
check('folders and names for this system', bool(folders) and len(patterns) >= 5, (folders, patterns))

shutil.rmtree(work, ignore_errors=True)
print()
print('ALL PASS' if not fails else f'{len(fails)} FAILED: {fails}')
sys.exit(1 if fails else 0)
