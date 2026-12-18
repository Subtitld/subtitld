# Translation memory and glossary

Translation memory / glossary is the last gap in Subtitld's row of the
comparison with 34 other editors: Tero and CaptionHub have a memory;
EZTitles, Happy Scribe and OOONA (through memoQ) have glossaries. Subtitld
shows the original and a translation side by side, translates through
add-ons, checks spelling and style-guide presets, and has review states.
This adds what a professional translator expects next to those: the
translations already made suggested again, and the client's terms kept.

Decided with the user (2026-12-11), every recommendation accepted:

1. **One memory per user**, a SQLite file in the user data folder, every
   language pair in it; each unit knows its project, client and date, for
   filters and to rank the project's own matches first. Local only: never
   sent to subtitld.cc or to co-editors (client texts are confidential).
   No size cap; Clear, and Remove a project's units.
2. **What enters:** on save, each original → translation pair that is
   approved (review states), or every pair when the project has no review
   states (a setting; approved only by default). TMX imports are kept, marked
   as imported and removable as a batch. Machine translations nobody edited
   do not enter. Opening a TMX without times offers to import it into the
   memory instead of refusing it.
3. **Matching:** line breaks joined and formatting tags left out before
   matching; a match is shown as plain text, broken again to the project's
   characters per line. 100% exact, 101% when the previous line matches too
   (context match); fuzzy from 70% (a setting), found by an FTS5 trigram
   search and ranked by an edit-distance ratio; three suggestions at most.
   They show in a strip under the translation box with the differences
   marked; Ctrl+1/2/3 puts one in; "Fill 100% matches" fills every
   exact match.
4. **Glossary:** term, translations, note, match case, whole word, and
   forbidden translations. A glossary is a file in the user data folder with
   a language pair and a client; a project uses one or more, saved in USFX
   metadata as quality presets are. CSV/TSV and TBX-Basic import and
   export. Terms underlined in the original (dotted, in the same highlighter
   as spelling) with the translation in a tooltip; a quality-check rule
   warns when a term's translation is missing from the translation or a
   forbidden one is used (no automatic fix).
5. **Machine translation:** `translate.text` gets optional `glossary` and
   `context` (previous / next line) params; add-ons that don't know them
   ignore them. An exact memory match is used without asking the engine.
   Offline Translate (OPUS-MT) can't take a glossary: the QC rule flags
   missed terms; the output is not rewritten.
6. **Sharing:** CLI `check --glossary FILE`, later `tm import/export`;
   co-editing shares the project's glossary as project metadata (server
   first, asked before); subtitld.cc glossary library last, if at all. The
   memory is never shared.
7. **UI:** a "Glossary & memory" left-panel tab. Order: glossary + QC rule
   + CLI → memory store + suggestions → import/export → machine translation
   → co-editing → subtitld.cc.

## Glossary

### Data model (modules/glossary.py, Qt-free)

A glossary file, `<user data>/glossaries/<id>.json`:

    {"format": "subtitld.glossary", "format_version": 1,
     "id": "acme-series", "name": "ACME series", "client": "ACME",
     "source_language": "en", "target_language": "pt-br",
     "version": 3, "modified": "2026-12-11T10:00:00Z",
     "terms": [
       {"id": "k3Pq9aZ2", "source": "Starfleet",
        "targets": ["Frota Estelar"],
        "forbidden": ["Esquadra Estelar"],
        "note": "Always capitalised", "case": true, "whole_word": true},
       {"id": "...", "source": "laptop*", "targets": ["notebook*"], ...}]}

- `source` and each target: words; a trailing `*` matches any ending
  ("laptop*" finds "laptops"), for inflected languages.
- `case`: match case (default off). `whole_word`: default on; ignored
  where the term is written in a script without spaces (CJK, Thai), where
  it is looked for anywhere.
- An entry with no `source` and only `forbidden` words is a word never to
  use in the translation, whatever the original says.
- Languages are matched by their main part when the exact code isn't the
  project's ("pt" glossary for "pt-br").
- `find_terms(text, entries)` → spans (start, end, entry) in the original;
  `check(original, translation, entries)` → missing and forbidden findings.

### In the project

`SUBTITLE.glossaries`: a list of the glossaries the project uses, each a
full copy (so the project carries its terms to another computer or a
co-editor), in USFX `<metadata>` as
`<subtitldcc:glossaries>[…]</subtitldcc:glossaries>`. Opening a project
whose glossary is in the library at a newer version takes the library's;
one not in the library can be added to it from the panel. Editing terms in
the panel changes the library file and the project's copy together.

### Quality check

A `glossary` text rule on the translation tracks: for each entry whose
source is in the original, an issue when none of its targets is in the
translation ("Glossary: “Starfleet” is not translated as “Frota
Estelar”"); an issue for any forbidden word in it. Warnings, not errors.
The rule is in every built-in preset (as spelling); user presets get it
from the rule list. With no glossary in the project it finds nothing.

### Highlighting

The spelling highlighter of the original's box also draws the glossary
terms: a dotted underline in the accent colour; hovering a term shows its
translations and note; the right-click menu gets "Insert “Frota Estelar”"
into the translation and "Add to glossary…" for selected words.

### Command line

`subtitld check --glossary FILE` (repeatable; JSON, CSV/TSV or TBX) adds
the glossary rule to the translation's check; the project's own glossaries
are used when the input is a USFX.

## Translation memory

### Store (modules/translation_memory.py, Qt-free)

`<user data>/translation_memory.sqlite`:

    units(id, source_lang, target_lang, source, target, source_norm,
          previous_norm, project, client, origin ('project'|'tmx'),
          batch, created, used)
    units_fts: FTS5 (source_norm, tokenize='trigram'), content=units

- `source_norm`: plain text, line breaks as spaces, spaces folded,
  case kept (case differences lower the score a little).
- One row per (languages, source_norm, target); saving the same pair again
  updates `used`.
- Languages stored lower case; lookups match the main part too.
- Older SQLite without trigram (checked at start): a LIKE prefilter on
  words, slower but working.

### Lookups

`matches(text, source, target, previous=None, limit=3)`: exact by
`source_norm` (101% when `previous_norm` matches), then FTS5 candidates
(up to 50) scored with difflib's ratio on words and characters, kept from
the threshold up, the project's own units first on ties.

### Suggestions

A strip under the translation box (shown when translations are shown and
the memory has a match): up to three rows, "%, text, where from"; words
that differ from the original marked. Ctrl+1/2/3 (keyboard settings) puts
one in as an undo step. "Fill 100% matches" in the panel and the
translation box's menu.

### Saving into the memory

On save (and by "Add this project to the memory" in the panel), each
subtitle with an original and a translation in the shown language whose
review state for that track is approved — or every one when the project
has no review states and the setting allows it — goes in. Translations
filled by machine translation and not edited are marked by a hash on the
cue at translation time (`mt_hash` in memory only) and left out.

## Import and export

- TMX 1.4b as a memory (modules/tmx_memory.py, beside modules/tmx.py,
  sharing its seg reader): import every `<tu>` with the two languages
  asked; export the memory or a filter of it.
- TBX-Basic and CSV/TSV for glossaries (term, translations separated by
  `;` or `|`, note, forbidden).
- Opening a TMX without times: "This is a translation memory. Import it
  into yours?"

## Machine translation

`translate.text` params gain `glossary: [{"source", "found", "targets",
"forbidden"?}]` (only the terms found in that line, "any ending" stars left
out) and `context: {"previous", "next"}`, each sent only to an engine whose
manifest lists it in `"features": ["glossary", "context"]` (documented on
TranslationProvider). Before asking the engine, an exact memory match is
used, and the panel says how many lines came from the memory. Offline
Translate lists no features (README note, no release needed).

## Milestones

- **M1** modules/glossary.py: file format, library, matching, check; USFX
  read/write of the project's glossaries; QC rule; CLI `--glossary`;
  tests.
- **M2** Glossary & memory panel (glossary part): choose the project's
  glossaries, new / rename / delete, terms table with add / edit / delete
  and search; highlighting, tooltip, menu; 17 locales; real Wayland check.
- **M3** modules/translation_memory.py: store, normalising, lookups;
  saving on save; panel stats, Clear, Remove project; tests.
- **M4** Suggestion strip, Ctrl+1/2/3, Fill 100% matches.
- **M5** TMX memory import/export, TBX/CSV glossary import/export, the
  TMX open offer; CLI `tm import/export`.
- **M6** translate.text glossary/context params, exact matches skip the
  engine.
- **M7** Co-editing: `glossaries` as a docops META field (subtitld.cc
  server first). Done: the field and the feature "glossaries" in docops
  (subtitld.cc packages/collab), sent only to a server that names the
  feature; a project shared before sends its glossaries once when it first
  meets such a server; a collaborator's change reaches the panel, the
  underlines and the library (when it has that glossary at an older or the
  same version); editing works on the project's copy; reviewers and viewers
  do not edit glossaries; undo leaves them alone. Two people changing one
  glossary at the same moment: the later change wins (the whole field).
- ~~**M8** subtitld.cc glossary library~~: dropped (2026-12-13).

## Not in this

- Sharing the memory with anyone.
- Rewriting machine translations to put terms in.
- Term extraction (finding candidate terms automatically).
- Sub-segment (phrase) matches from the memory.
