"""FFmpeg's headers, for where the video engine's library is built against
PySide6's own FFmpeg (Windows, macOS): PySide6 brings the libraries and no
headers.

    python packaging/video-engine/ffmpeg_headers.py OUT

Out of FFmpeg's sources, at the version packaging/qt-ffmpeg/build-linux.sh
names (PySide6's: one place to keep it), into OUT, which build.sh then
takes as FFMPEG_INCLUDE. The two headers FFmpeg's configure writes are
written here: both systems are little-endian and read unaligned words.
build.sh stops if PySide6's libavcodec is of another major version than
these headers.
"""
import hashlib
import re
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

LIBRARIES = ('libavcodec', 'libavformat', 'libavutil', 'libswresample', 'libswscale')
AVCONFIG = '''#ifndef AVUTIL_AVCONFIG_H
#define AVUTIL_AVCONFIG_H
#define AV_HAVE_BIGENDIAN 0
#define AV_HAVE_FAST_UNALIGNED 1
#endif /* AVUTIL_AVCONFIG_H */
'''


def main(out):
    out = Path(out)
    script = (Path(__file__).resolve().parents[1] / 'qt-ffmpeg' / 'build-linux.sh').read_text()
    version = re.search(r'^FFMPEG=(\S+)$', script, re.M).group(1)
    sha256 = re.search(r'^SHA256=([0-9a-f]{64})$', script, re.M).group(1)
    with tempfile.TemporaryDirectory() as work:
        tarball = Path(work) / 'ffmpeg.tar.xz'
        urllib.request.urlretrieve(f'https://ffmpeg.org/releases/ffmpeg-{version}.tar.xz', tarball)
        if hashlib.sha256(tarball.read_bytes()).hexdigest() != sha256:
            sys.exit(f'ffmpeg-{version}.tar.xz is not the file build-linux.sh names (SHA256)')
        with tarfile.open(tarball) as archive:
            for member in archive:
                parts = Path(member.name).parts
                if member.isfile() and len(parts) == 3 and parts[1] in LIBRARIES and parts[2].endswith('.h'):
                    target = out / parts[1] / parts[2]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.extractfile(member).read())
    (out / 'libavutil' / 'avconfig.h').write_text(AVCONFIG)
    (out / 'libavutil' / 'ffversion.h').write_text(
        f'#ifndef AVUTIL_FFVERSION_H\n#define AVUTIL_FFVERSION_H\n#define FFMPEG_VERSION "{version}"\n'
        '#endif /* AVUTIL_FFVERSION_H */\n')
    print(f'FFmpeg {version} headers in {out}')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
