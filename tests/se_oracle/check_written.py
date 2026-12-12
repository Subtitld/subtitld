"""Does Subtitle Edit read what Subtitld writes? Each layout (modules.layouts)
written with the four-cue sample, then opened by Subtitle Edit's library
(run.sh read): it must find the class the layout claims (or the one it
finds for its own file of that class) and the cues it would read from its
own file. So is each class Subtitld writes as an option of one of its
formats (modules.layouts.parity.WRITE_VARIANTS), written through
file_io.save_file.

Needs Docker and a Subtitle Edit checkout; not part of the CI suites.

    SE_SOURCE=/path/to/subtitleedit python3 tests/se_oracle/check_written.py [LAYOUT_ID | SE_CLASS | variants ...]

With no arguments every layout and every variant is checked; "variants"
picks all the variants, a class of WRITE_VARIANTS that one.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
# file_io needs Qt (off screen) and a configuration of its own, never the
# user's.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
_XDG = tempfile.mkdtemp()
for _key in ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
    os.environ[_key] = os.path.join(_XDG, _key.lower())
sys.path.insert(0, str(HERE.parents[1] / 'src'))
sys.path.insert(0, str(HERE.parent))
from subtitld.modules import layouts  # noqa: E402
from subtitld.modules.layouts import parity  # noqa: E402
import se_parity  # noqa: E402

SAMPLE_TEXTS = ['Hello world.', 'Two lines here,\nsecond line.', '<i>Italic text.</i>', 'Past an hour.']
SAMPLE = [{'start': start, 'end': end, 'text': text} for (start, end), text in zip(se_parity.SAMPLE, SAMPLE_TEXTS)]


def _write_variants(wanted, out):
    """{path: (se_class, format)} of the variants asked for, written."""
    chosen = [se_class for se_class in parity.WRITE_VARIANTS
              if not wanted or 'variants' in wanted or se_class in wanted]
    if not chosen:
        return {}
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])  # noqa: F841 - file_io's drawing needs one
    from subtitld.modules import file_io, session
    from subtitld.modules.segment import Subtitle
    written = {}
    for se_class in chosen:
        fmt, options = parity.WRITE_VARIANTS[se_class]
        extension = Path(se_parity.EXPECTED[se_class]['file']).suffix if se_class in se_parity.EXPECTED else '.txt'
        path = out / f'{se_class}{extension}'
        session.SUBTITLE = Subtitle({'segments': [dict(cue) for cue in SAMPLE], 'language': 'en'})
        session.VIDEO = {'framerate': 25.0}
        session.FORMAT = {'options': dict(options, fps=25.0)}
        file_io.save_file(str(path), fmt)
        written[str(path)] = (se_class, f'{fmt} {options}')
    return written


def main():
    if not os.environ.get('SE_SOURCE'):
        sys.exit('set SE_SOURCE to a Subtitle Edit checkout')
    wanted = set(sys.argv[1:])
    out = Path(tempfile.mkdtemp())
    written = {}
    for layout in layouts.load().values():
        if layout.write is None or not layout.se_class or (wanted and layout.id not in wanted):
            continue
        se_class = layout.se_class[0]
        # The oracle reads at the class's rate: the file is named for it.
        path = out / f'{se_class}.{layout.extensions[0]}'
        fps = 29.97 if any(mark in se_class for mark in ('Ntsc', 'DropFrame', 'Semicolon')) else 25.0
        layouts.save(str(path), SAMPLE, layout.id, fps=fps)
        written[str(path)] = (layout.se_class, layout.id)
    variants_out = Path(tempfile.mkdtemp())
    for path, (se_class, name) in _write_variants(wanted, variants_out).items():
        written[path] = ((se_class,), name)
    if not written:
        sys.exit('no layout to check')
    result = subprocess.run([str(HERE / 'run.sh'), 'read', *written], check=True, capture_output=True, text=True).stdout
    failures = 0
    for line in result.splitlines():
        if not line.strip():
            continue
        read = json.loads(line)
        path = next(path for path in written if Path(path).name == read['file'])
        classes, name = written[path]
        accepted = set(classes) | {se_parity.EXPECTED[se_class]['se_detects']
                                   for se_class in classes if se_class in se_parity.EXPECTED}
        if read.get('class') not in accepted:
            why = f"Subtitle Edit reads it as {read.get('class') or read.get('error') or 'nothing'}"
        else:
            expected = se_parity.EXPECTED.get(classes[0])
            why = se_parity.compare(read.get('cues') or [], expected['cues'] if expected else SAMPLE)
        print(f"  [{'FAIL' if why else 'OK  '}] {name}: {why or read['class']}")
        failures += bool(why)
    print(f'{len(written) - failures} of {len(written)} read by Subtitle Edit as written')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
