"""Does Subtitle Edit read what Subtitld writes? Each layout (modules.layouts)
written with the four-cue sample, then opened by Subtitle Edit's library
(run.sh read): it must find the class the layout claims (or the one it
finds for its own file of that class) and the cues it would read from its
own file.

Needs Docker and a Subtitle Edit checkout; not part of the CI suites.

    SE_SOURCE=/path/to/subtitleedit python3 tests/se_oracle/check_written.py [LAYOUT_ID...]
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / 'src'))
sys.path.insert(0, str(HERE.parent))
from subtitld.modules import layouts  # noqa: E402
import se_parity  # noqa: E402

SAMPLE_TEXTS = ['Hello world.', 'Two lines here,\nsecond line.', '<i>Italic text.</i>', 'Past an hour.']
SAMPLE = [{'start': start, 'end': end, 'text': text} for (start, end), text in zip(se_parity.SAMPLE, SAMPLE_TEXTS)]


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
        written[str(path)] = layout
    if not written:
        sys.exit('no layout to check')
    result = subprocess.run([str(HERE / 'run.sh'), 'read', *written], check=True, capture_output=True, text=True).stdout
    failures = 0
    for line in result.splitlines():
        if not line.strip():
            continue
        read = json.loads(line)
        path = str(out / read['file'])
        layout = written[path]
        accepted = set(layout.se_class) | {se_parity.EXPECTED[name]['se_detects']
                                           for name in layout.se_class if name in se_parity.EXPECTED}
        if read.get('class') not in accepted:
            why = f"Subtitle Edit reads it as {read.get('class') or read.get('error') or 'nothing'}"
        else:
            expected = se_parity.EXPECTED.get(layout.se_class[0])
            why = se_parity.compare(read.get('cues') or [], expected['cues'] if expected else SAMPLE)
        print(f"  [{'FAIL' if why else 'OK  '}] {layout.id}: {why or read['class']}")
        failures += bool(why)
    print(f'{len(written) - failures} of {len(written)} read by Subtitle Edit as written')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
