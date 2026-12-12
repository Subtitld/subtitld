"""Minimal mock translation add-on (`translate.text`) whose manifest lists
the "glossary" and "context" features.

It "translates" by writing the target language before the line, with each
glossary term the host sent replaced by its first translation, and ends
with "‹previous|next›" when it was sent the subtitles around the line: what
a test (or a person looking at the window) needs to see that both arrived.
With MOCK_TRANSLATE_LOG set, each request's params are appended there as a
JSON line.

Tests that go through discovery call `install(session.PATH_SUBTITLD_ADDONS)`
first: it lays the add-on out as the installer does, a manifest and a
`bin/mock-translate-addon` launcher that runs this file.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

ADDON_ID = 'mock-translate'


def install(addons_dir) -> Path:
    """Install the mock under `addons_dir` as `mock-translate/`. Only call
    it with a scratch addons directory."""
    root = Path(addons_dir) / ADDON_ID
    exe = root / 'bin' / 'mock-translate-addon'
    exe.parent.mkdir(parents=True, exist_ok=True)
    (root / 'manifest.json').write_text(json.dumps({
        'manifest_version': 1,
        'id': ADDON_ID,
        'version': '0.0.1',
        'display_name': 'Mock Translate',
        'executable': 'bin/mock-translate-addon',
        'protocol': 1,
        'startup_timeout_sec': 10,
        'tasks': ['translate.text'],
        'features': ['glossary', 'context'],
    }, indent=2), encoding='utf-8')
    exe.write_text(
        '#!/bin/sh\n'
        f'exec {shlex.quote(sys.executable)} {shlex.quote(os.path.abspath(__file__))} "$@"\n',
        encoding='utf-8')
    exe.chmod(0o755)
    return root


def _send(frame):
    sys.stdout.write(json.dumps(frame, separators=(',', ':')) + '\n')
    sys.stdout.flush()


def translate(params):
    text = str(params.get('text') or '')
    for term in params.get('glossary') or []:
        if term.get('found') and term.get('targets'):
            text = text.replace(term['found'], term['targets'][0])
    out = f"{params.get('target', '?')}: {text}"
    context = params.get('context')
    if context:
        out += f" ‹{len(context.get('previous') or '')}|{len(context.get('next') or '')}›"
    return out


def main():
    _send({'type': 'hello', 'protocol': 1, 'addon': ADDON_ID, 'version': '0.0.1',
           'capabilities': [{'task': 'translate.text'}]})
    for raw in sys.stdin:
        try:
            frame = json.loads(raw)
        except json.JSONDecodeError:
            continue
        kind = frame.get('type')
        if kind == 'shutdown':
            return 0
        if kind != 'translate.text':
            continue
        params = frame.get('params') or {}
        log = os.environ.get('MOCK_TRANSLATE_LOG')
        if log:
            with open(log, 'a', encoding='utf-8') as log_file:
                log_file.write(json.dumps(params, ensure_ascii=False) + '\n')
        _send({'id': frame.get('id'), 'type': 'result', 'data': {'text': translate(params)}})
    return 0


if __name__ == '__main__':
    sys.exit(main())
