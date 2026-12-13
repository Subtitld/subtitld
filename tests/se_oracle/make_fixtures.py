"""Remake tests/formats_se from Subtitle Edit itself (see README.md here):
one file a format in each layout Subtitle Edit writes, and what Subtitle
Edit reads back from each, its expected.json.

    SE_SOURCE=/path/to/subtitleedit python3 tests/se_oracle/make_fixtures.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / 'formats_se'
# Too big to keep (an hour of MacCaption's frames for the cue past an hour),
# and covered by the MCC suites.
LEFT_OUT = {'MacCaption10'}


def oracle(*args):
    return subprocess.run([str(HERE / 'run.sh'), *args], check=True, capture_output=True, text=True).stdout


def main():
    if not os.environ.get('SE_SOURCE'):
        sys.exit('set SE_SOURCE to a Subtitle Edit checkout')
    made = Path(tempfile.mkdtemp())
    print(oracle('gen', str(made)).strip())
    manifest = json.loads((made / 'manifest.json').read_text(encoding='utf-8'))
    files = [made / entry['file'] for entry in manifest if entry['file'] and entry['class'] not in LEFT_OUT]
    reads = [json.loads(line) for line in oracle('read', *map(str, files)).splitlines() if line.strip()]
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    expected = {}
    for path, read in zip(files, reads):
        shutil.copy(path, OUT / path.name)
        expected[path.stem] = {'file': path.name, 'se_detects': read.get('class'), 'cues': read.get('cues') or []}
    (OUT / 'expected.json').write_text(json.dumps(expected, indent=1, ensure_ascii=False, sort_keys=True) + '\n', encoding='utf-8')
    (OUT / 'manifest.json').write_text(json.dumps(
        [{key: entry[key] for key in ('class', 'name', 'extension', 'file', 'how')} for entry in manifest],
        indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    shutil.copy(HERE / 'FIXTURES_README.md', OUT / 'README.md')
    print(f'{len(expected)} files in {OUT}')


if __name__ == '__main__':
    main()
