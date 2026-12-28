# Title editor spike (TITLE_EDITOR_PLAN.md, milestone 1)

Throwaway. The results are in the plan.

- `titles/`: the test titles, in the proposed structure.
- `themedoc.py`: reads a theme with the place of everything, edits by place.
- `test_roundtrip.py [corpus] [N/M]`: its test, against Chromium too.
- `relaxed.py corpus N/M`: how many themes a looser structure would open.
- `bench.py export|preview THEME.html [folder]`: draws and times a title;
  `PYTHONPATH` says with which Subtitld. `SIZE=1280x720`, `LIMIT=seconds`.
- `compare.py A B`: two folders of frames, pixel by pixel.
- `detect.py N/M THEME...`: what moves in the middle (needs `detect.patch`).
- `timed.patch`, `detect.patch`: against `src/`, for a copy of it. With the
  first, `FAST=1` and `REGRAB=1` turn the renderer's fixes on.
