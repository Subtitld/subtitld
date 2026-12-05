# Spell checking

Spell check is the most widespread feature Subtitld lacked: 12 of the 35
editors compared have it (Subtitle Edit, Aegisub, Gaupol, Subtitle Composer,
Jubler, Tero Subtitler, Kainote, EZTitles, Spot, FAB, OOONA…). This is how
Subtitld does it.

## What the user gets

- Misspelled words are underlined (wavy red, the platform's spell-check
  underline) as they type in the subtitle editor and in the translation box.
- Right-click a flagged word: suggestions (click one to replace the word),
  **Add to dictionary**, **Ignore** (for this session). The menu also says
  which dictionary is in use, offers to download one when it is missing, and
  turns checking on and off.
- The original is checked in the subtitle's language
  (`session.SUBTITLE.language`, falling back to the transcription language,
  then `en-us`, as other panels do); the translation box in the translation's
  target language (`CONFIG['translation']['engine_options']['target_language']`).
- Quality check gets a **Spelling** check: subtitles with unknown words are
  flagged with the other checks, and the reason names the words.
- Settings (quality-check panel, "Spelling" group): check spelling while
  typing (on by default), and the dictionaries in use with a download button.
- A personal word list per language, kept with the user's config:
  `<config>/spelling/<language>.txt` (one word a line, UTF-8; `<config>` is
  `session.PATH_SUBTITLD_USER_CONFIG`, from `session.user_folders()`).

## Engine: spylls, vendored

Hunspell's dictionaries (`.aff` + `.dic`) are the only open dictionaries
worth having, in ~90 languages. Ways to read them:

| Option | Verdict |
| --- | --- |
| pyenchant / system hunspell (C) | No: needs libenchant/libhunspell at run time; no wheels for macOS or Haiku, a native lib to bundle in every package. |
| A small in-house `.aff` reader (PFX/SFX expansion only) | No: wrong for compounding languages (German, Dutch, Hungarian, Finnish, Nordic), and suggestion quality would be poor. Real Hunspell is large. |
| **spylls** (pure-Python port of Hunspell, MPL-2.0) | **Yes.** Same answers as Hunspell, including compounds, BREAK, ICONV/OCONV, and Hunspell's suggestion algorithms. No native code, so it runs everywhere Subtitld runs, Haiku included. |

Measured with spylls 0.1.7 on Python 3.14 (this machine):

| Dictionary | Load | Lookup / word | One suggestion list | Memory |
| --- | --- | --- | --- | --- |
| en (wooorm) | 0.9 s | 0.1 ms | 0.6 s | 38 MB |
| de | 1.0 s | 2.4 ms | 1.1 s | |
| pt (Brazil) | 4.5 s | 0.3 ms | up to 4.5 s | 267 MB |
| el | 10 s | 0.1 ms | 1.7 s | 660 MB |
| fr, es, ru, hu, tr, ko | 1–5 s | < 6 ms | 0.1–3.6 s | |

So: lookups are cheap once loaded, but loading and suggesting are slow. All
of it runs on one worker thread; the GUI thread only reads caches.

spylls is **vendored** as `subtitld/spylls/` (its `hunspell` package minus
the 4.9 MB of sample dictionaries, imports made relative to Subtitld,
otherwise unchanged; LICENSE kept). Reasons: upstream has been quiet since
2021 (0.1.7), so there is nothing to keep in step with; and a PyPI dependency
would need a new Flatpak module, Haiku recipe, AUR package (none exists) and
snap/PyInstaller checks, where the vendored code is just more of Subtitld's
own files. MPL-2.0 is file-level: the vendored files stay MPL-2.0.

## Dictionaries: system first, then download on demand

Looked for, in order, as `<name>.aff` + `<name>.dic`:

1. Downloaded: `<data>/dictionaries/<name>/` (`session.PATH_SUBTITLD_USER_DATA`).
2. The system's Hunspell folders: `/usr/share/hunspell`,
   `/usr/share/myspell(/dicts)`, `/usr/local/share/hunspell`,
   `/run/host/usr/share/hunspell` (Flatpak with host access), Haiku's
   `/boot/system/data/hunspell` and `…/non-packaged/data/hunspell`, macOS
   `~/Library/Spelling`. Names tried: `pt_BR`, then `pt` / any `pt_*` only
   when the exact one is missing.

Missing → downloadable from **wooorm/dictionaries** (LibreOffice/Hunspell
sets, normalised, one folder per language, each with its licence), pinned to
commit `8cfea406b505e4d7df52d5a19bce525df98c54ab` and fetched from
`raw.githubusercontent.com` (`index.aff`, `index.dic`, `license`) only when
the user clicks Download; size and licence are shown first. Flatpak, Snap,
AppImage, Windows and macOS users get dictionaries this way; nothing is
bundled, so the packages do not grow.

Subtitld codes map to wooorm names: `pt-br`→`pt`, `pt-pt`→`pt-PT`,
`en-us`→`en`, `en-gb/ie/in/nz/…`→`en-GB`, `es-mx`→`es-MX`, `de-de`→`de`,
`nb-no`→`nb`, …: `lang-COUNTRY` when wooorm has it, else the bare language.
Languages wooorm does not cover (Arabic, Chinese, Japanese, Hindi, Finnish,
Thai…) have no checking; the menu says so.

### Licences

Dictionaries are data the user downloads, kept with their `license` file.
Licences vary per language (all open): English MIT AND BSD; French MPL-2.0;
Portuguese (Brazil) LGPL-3.0 OR MPL-2.0; Spanish GPL-3.0 OR LGPL-3.0 OR
MPL-1.1; German GPL-2.0 OR GPL-3.0; Italian GPL-3.0; Russian BSD-3-Clause;
Turkish MIT; Dutch BSD-3-Clause OR CC-BY-3.0; Hebrew AGPL-3.0; Icelandic
CC-BY-SA-3.0; Mongolian LPPL-1.3c; Luxembourgish EUPL-1.1; the rest GPL/LGPL/
MPL/Apache. The full table is in `modules/spelling.py` (`CATALOG`), shown
before each download. spylls itself: MPL-2.0.

## Design

- `modules/spelling.py` (no Qt): word splitting that skips formatting tags
  and override codes (`markup`), so raw translation text and the rich editor
  both check plain words; dictionary lookup/download; personal word lists;
  one `Speller` per language with caches; a single worker thread with a job
  queue (load, check words, suggest). `known(language, word)` answers from
  cache only (True/False/None) and queues what it does not know; a listener
  is called when answers arrive, so the GUI re-highlights then.
- `interface/spelling_highlighter.py`: a `QSyntaxHighlighter` on each editor
  (it draws over the text without touching the document's formats, so the
  editor's own underline/italic and `subtitle_text_editor.text()` are
  untouched), and the context menu.
- `quality_check.check_subtitle` adds a `spelling` issue from cached answers
  only (it runs while painting the timeline), queuing the rest.
- Config: `CONFIG['spelling'] = {'enabled': True}`; quality check's own
  `quality_check['spelling']` (on by default) decides the QC issue.
- At most the two languages in use are kept loaded; a third evicts the
  oldest.

## Status (2026-12-05)

Built as planned. `tests/test_spelling.py` covers the checker with a tiny
dictionary written by the test (no system dictionaries, no network).
Driven in the real window on Xwayland (GNOME): underlines while typing,
suggestions in the right-click menu (filled in as they are found), replace
as one undo step, Add to dictionary (`<config>/spelling/en-us.txt`), the
subtitles' language switched from the Import panel (pt-BR underlines go),
the quality check flagging misspelt subtitles on the timeline, and German
downloaded from wooorm and checking compounds. On native Wayland the same
script runs, but a script cannot open a popup menu there: the right-click
menu on native Wayland is left to a person.

Left for later: the website's comparison page; a list in the settings to
see and remove the personal words (the menu removes a word that is right
only because it was added).
