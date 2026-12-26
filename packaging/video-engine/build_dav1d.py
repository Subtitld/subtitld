"""dav1d, VideoLAN's AV1 decoder, as a static library for the video engine's
library to take in (build.sh's DAV1D), where the FFmpeg the app runs on
decodes AV1 only with a GPU's help: PySide6's own, on Windows and macOS.

    python packaging/video-engine/build_dav1d.py OUT

Its sources at the version named here, from VideoLAN's own server and
checked against the SHA256 below, built with Meson and Ninja (pip has both)
for whatever CC builds for, and left in OUT: include/dav1d/, lib/libdav1d.a
and COPYING, its licence (BSD 2-clause), which goes into the package with
it. A cross compiler (CC=x86_64-w64-mingw32-gcc) takes the description of
that machine dav1d's sources carry.

x86 needs nasm, for dav1d's assembly: most of its speed. ARM needs nothing
but the compiler.

None of its names shows outside the library it goes into: dav1d is built
with hidden names but for the ones of its interface, and DAV1D_API, which
marks those, is emptied here. Another dav1d in the same program (an
FFmpeg's, OpenCV's) is then never taken for this one, nor this one for it,
with nothing asked of the linker.

An OUT that already holds this version is left as it is (a cache in CI).
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

VERSION = '1.5.5'
SHA256 = 'ca96b1d0ba3f01f55de7231d775892b64994ba061aaeeaaa4f662a390b3abf9e'
URL = f'https://downloads.videolan.org/pub/videolan/dav1d/{VERSION}/dav1d-{VERSION}.tar.xz'
# What build.sh builds the engine's library for, when nothing else is said:
# an older deployment target here than there is fine, a newer one is not.
MACOS = '12.0'


def fetch(target):
    for attempt in range(4):
        try:
            urllib.request.urlretrieve(URL, target)
            break
        except OSError as error:
            if attempt == 3:
                sys.exit(f'{URL}: {error}')
            time.sleep(5 * (attempt + 1))
    if hashlib.sha256(target.read_bytes()).hexdigest() != SHA256:
        sys.exit(f'dav1d-{VERSION}.tar.xz is not the file this script names (SHA256)')


def meson():
    found = shutil.which('meson')
    return [found] if found else [sys.executable, '-m', 'mesonbuild.mesonmain']


def cross_file(source, environment):
    """The description dav1d carries of the machine a cross compiler builds
    for (x86_64-w64-mingw32-gcc: package/crossfiles/x86_64-w64-mingw32.meson),
    or None for a compiler of this machine. Meson takes CC for this
    machine's compiler when it builds for another: it is taken out."""
    compiler = Path(environment.get('CC', '').split(' ')[0]).name
    triplet = compiler.rsplit('-', 1)[0] if '-' in compiler else ''
    found = source / 'package' / 'crossfiles' / f'{triplet}.meson'
    if not triplet or not found.exists():
        return None
    environment.pop('CC', None)
    return found


def main(out):
    out = Path(out).resolve()
    stamp = out / 'dav1d.version'
    wanted = f'{VERSION} {SHA256}\n'
    if stamp.exists() and stamp.read_text() == wanted and (out / 'lib' / 'libdav1d.a').exists():
        print(f'dav1d {VERSION} is in {out} already')
        return
    environment = dict(os.environ)
    if sys.platform == 'darwin':
        environment.setdefault('MACOSX_DEPLOYMENT_TARGET', MACOS)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        work = Path(work).resolve()
        tarball = work / 'dav1d.tar.xz'
        fetch(tarball)
        with tarfile.open(tarball) as archive:
            try:
                archive.extractall(work, filter='data')
            except TypeError:  # a Python from before tarfile's filters
                archive.extractall(work)
        source = work / f'dav1d-{VERSION}'
        build = work / 'build'
        setup = meson() + [
            'setup', str(build), str(source), '--buildtype=release', '--default-library=static',
            f'--prefix={out}', '--libdir=lib', '-Denable_tools=false', '-Denable_tests=false',
            '-Dc_args=-DDAV1D_API=']
        cross = cross_file(source, environment)
        if cross is not None:
            setup.append(f'--cross-file={cross}')
        if out.exists():
            shutil.rmtree(out)
        for command in (setup, meson() + ['compile', '-C', str(build)],
                        meson() + ['install', '-C', str(build), '--no-rebuild']):
            done = subprocess.run(command, env=environment, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
            if done.returncode:
                sys.exit(f'{done.stdout}\n{" ".join(command)}: failed')
            if command is setup and '#define HAVE_ASM 1' not in (build / 'config.h').read_text():
                sys.exit(f'{done.stdout}\ndav1d would be built without its assembly: too slow to be of use')
        shutil.copy(source / 'COPYING', out / 'COPYING')
    if not (out / 'lib' / 'libdav1d.a').exists():
        sys.exit(f'dav1d was built and left no lib/libdav1d.a in {out}')
    stamp.write_text(wanted)
    print(f'dav1d {VERSION} in {out}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
