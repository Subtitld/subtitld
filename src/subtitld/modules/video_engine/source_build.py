"""The video engine's library, built where Subtitld runs from its source.

Every package carries the library, and a checkout of the source does not:
it is built by hand (packaging/video-engine/build.sh), and forgetting to was
silent, the preview falling back to Qt's player and its missing layers
(seen 2026-12-30). So a checkout builds it for itself, the first time it is
asked for and again when its C source is newer: about two seconds, once.

It takes a C compiler, pkg-config and FFmpeg's headers. Where one is not
there, nothing is built and `problem()` says why; a library built before is
used as it is. SUBTITLD_VIDEO_BUILD=0 builds nothing.
"""

import os
import shutil
import subprocess
import sys
import tempfile

SECONDS = 120               # a build that takes longer is given up on

_state = {'problem': None}


def folder():
    """packaging/video-engine of the checkout this runs from, or None: a
    package has none."""
    here = os.path.dirname(os.path.abspath(__file__))
    found = os.path.normpath(os.path.join(here, '..', '..', '..', '..', 'packaging', 'video-engine'))
    return found if os.path.isfile(os.path.join(found, 'build.sh')) \
        and os.path.isfile(os.path.join(found, 'subtitld_video.c')) else None


def problem():
    """Why the last build did not go, or None."""
    return _state['problem']


def stale(library, source):
    """Whether `library` is not there, or older than what it is made from."""
    try:
        made = os.path.getmtime(library)
    except OSError:
        return True
    return any(os.path.getmtime(os.path.join(source, name)) > made for name in ('subtitld_video.c', 'build.sh'))


def ensure(library):
    """Build `library` where this is a checkout and it is not there, or is
    older than its source. Whether it was built."""
    _state['problem'] = None
    source = folder()
    if source is None or sys.platform == 'win32' \
            or os.environ.get('SUBTITLD_VIDEO_BUILD', '').strip().lower() in ('0', 'no', 'false', 'off'):
        return False
    try:
        if not stale(library, source):
            return False
    except OSError:
        return False
    compiler = os.environ.get('CC') or 'cc'
    missing = [name for name in (compiler.split()[0], 'pkg-config', 'sh') if shutil.which(name) is None]
    if missing:
        _state['problem'] = f"it cannot be built here: {', '.join(missing)} not found"
        return False
    made = None
    try:
        # Beside it, then in its place in one move: another Subtitld may be
        # running on the one there, or building it too.
        handle, made = tempfile.mkstemp(suffix='.building', dir=os.path.dirname(library))
        os.close(handle)
        run = subprocess.run(['sh', os.path.join(source, 'build.sh'), made], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, errors='replace', timeout=SECONDS, check=False)
        if run.returncode != 0:
            said = [line.strip() for line in run.stderr.splitlines() if line.strip()]
            errors = [line for line in said if 'error' in line.lower()] or said
            _state['problem'] = 'it could not be built: ' + (errors[0] if errors else f'code {run.returncode}')
            return False
        os.replace(made, library)
        made = None
        return True
    except (OSError, subprocess.SubprocessError) as error:
        _state['problem'] = f'it could not be built: {error}'
        return False
    finally:
        if made is not None:
            try:
                os.remove(made)
            except OSError:
                pass
