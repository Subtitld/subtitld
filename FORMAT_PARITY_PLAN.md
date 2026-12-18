# Format parity with Subtitle Edit 5: inventory and plan

Status: done 2026-12-13. All of Subtitle Edit's 407 classes are read (355 written); with Subtitld's own 27, 434 formats (434 read, 382 written). P0 and batches A–G merged on claude/formats-408-327e81; 13 known failures in test_formats_se.py, each a deliberate difference from Subtitle Edit with its reason.
Companion file: `FORMAT_PARITY_SE.tsv`, one row per Subtitle Edit format class, with
Subtitld's match, read/write status, the batch it goes in and a note.

## 1. How it was counted

- **Subtitle Edit**: source at github.com/SubtitleEdit/subtitleedit, `main` @ 3427722
  (2026-12-12). These are the classes registered in `src/libse/SubtitleFormats/SubtitleFormat.cs`
  (`Smil30` and `Idx` are commented out there, so they are not counted):
  - `AllSubtitleFormats`: 356 classes.
  - `GetBinaryFormats`: 29 entries, 25 of them not already in the list above.
  - `GetTextOtherFormats`: 28 classes (picture indexes and load-only JSON among them).

  That makes **407 distinct classes** (the inventory first counted 409, including the two commented-out ones). SE counts a class
  whether it reads, writes or both, and counts every variant: FCP XML 1.5–1.14 are 10 classes,
  CSV is 8 and "Unknown" is 107.
- **Subtitld** was counted the same way, by **layout**. A Subtitld umbrella id counts once per
  SE class it really handles: XMLDIALECT, JSONDIALECT, the DVD script layouts, the DCP
  versions, the TTML profiles and the marker variants are all umbrellas.
- **Method**: three read-only agents went through the classes against the Subtitld modules.
  - For about 160 doubtful classes they built a sample from SE's `ToText` layout and opened it
    with Subtitld's real reader (`cli.read` / `file_io.process_subtitles_file`).
  - The samples are in the session scratchpad. They are not committed.
- **Status of each class**:
  - **covered**: Subtitld has a reader or a writer meant for this layout.
  - **generic**: only `generic_text`'s shape reader picks it up. Times and text come through,
    but the format is not recognised, and nothing writes it. This status does not count.
  - **missing**: nothing handles it.
- **Not counted on either side**:
  - Readers and writers that work inside containers: Blu-ray/DVD .sup, VobSub, Matroska, MP4,
    TS DVB/teletext/ARIB, MXF and 608/708 in video. These live outside SE's
    `SubtitleFormats` registry.
  - Subtitld's document and project exports: DOCX, ODT, PDF, Kdenlive, and so on.

  The two sides cover containers about equally (see §6).

## 2. The numbers

| | Classes |
|---|---|
| SE registered format classes | **407** |
| Covered by Subtitld (own reader and/or writer) | **205** (145 read+write, 57 read only, 3 write only) |
| Only read by the generic shape reader | 54 |
| Missing | 148 |
| Formats Subtitld has that SE lacks | **27** |
| **Subtitld today, counted SE's way** | **232** (205 + 27) |
| **After this plan** | **434** (407 + 27): 27 more than SE |

SE's 107 "Unknown N" classes plus srv3 (108): 11 covered, 33 generic only, 64 missing.

**Formats Subtitld has that SE lacks (27).** Each was checked against SE's source, and none
matched:
- Player-era text: Sasami2k, SubSonic, ViPlay, XombieSub, SBT, Captions 32,
  Stream SubText Player (SST), Stream SubText Script (SSTS).
- Markup: CMML, smilText, SSF, QuickTime TeXML.
- Karaoke: KAR, MIDI lyrics, KBP, UltraStar.
- Transcription research: Praat TextGrid, ELAN EAF, EXMARaLDA EXB, CHAT.
- Media: Ogg Kate.
- Streaming: HLS m3u8, DASH mpd.
- Subtitld's own USFX.
- MXF: SMPTE DCP MXF, IMSC MXF, EBU STL MXF.

  SE writes timed text into MXF from a container class, not a format class, so the three MXF
  entries are borderline. Without them the count is 24, and the final total is 431.

**Problems found in what Subtitld already supports.** These get fixed in batch P0:
- **Frames after a dot are read as hundredths.** `generic_text` reads `hh:mm:ss.ff` and
  `ssss.ff` that way, but SE writes frames there. Times come out up to ~0.5 s off in
  Unknown 26, 32, 35, 52, 57, 62, 80 and 95. Four of these are cited in Subtitld as supported.
- **Misdetections:**
  - Unknown 65 is taken for VPlayer, and its text becomes "00:04".
  - Unknown 70 is taken for MPL2, so its frames are read as deciseconds.
  - Unknown 104 is taken for DKS: one cue holds everything.
  - SE's DvdSubtitle `.sub` is taken for MPSub and gives 0 cues.
  - TranscriptiveJson is taken for Google STT JSON and gives 0 cues.
- **Wrong test layout.** `tests/test_generic_text.py` writes Unknown 31 as `hh:mm:ss:ff`. SE
  writes feet.frames there (16 frames a foot), which the reader refuses.
- **Extension routing:**
  - Unknown 30's `.asc` is refused by the Cheetah check.
  - Unknown 11's `.sub` reads nothing.
  - TimedTextImscRosetta's `.imscr` is refused.
- **Bad first cue.** KaraokeCdgCreatorText drops its first cue, a bare-seconds time.

## 3. Batches

Each batch adds dedicated readers and, where SE writes the layout, writers. Each layout gets a
named id in a dialect registry (§4), so the count is derived from code.

| Batch | Family | Classes | Notes |
|---|---|---|---|
| **P0** | Groundwork + fixes | — | Layout registry, `subtitld formats --parity`, the bugs above, in-house RTF text extractor, test harness, licence notice |
| **A** | Promote generic-only to real formats | 54 | 10 CSV/TSV (Csv–Csv5, Excel, Nuendo, DaVinci, Tsv1/2), 33 Unknown, FabSubtitler, Pe2, Ulead, TitleExchangePro, Pinnacle, nVivo, WhisperRaw, YouTube transcripts/chapters, Avid locators. Readers exist in shape; add detection and writers |
| **B** | Text: header + numbered timecode blocks | 52 | 29 Unknown + DigiBeta, ELR print, Footage, Midway CG-X, QubeMaster, Structured titles, Titra, DVDSubtitle, Belle Nuit, Caption Assistant, PSL, TMPGEnc text, UTX ×2, Grid 608, NCI roll-up, Smart Titler, SPC, DV, Vid Icelandic, Timeline ASCII ×2, Magic Video Titler. One parametrised writer per time notation (feet.frames, frames-after-dot, letter-spaced…) |
| **C** | Text: one cue a line + RTF-wrapped | 35 | 9 Unknown + Drtic, OGM chapters, RX markers, Otter, Speechmatics txt, WhisperRaw2, F4 text, InqScribe, CCExtractor transcript, ffmeta read; RTF: 13 Unknown + RTF 1/2, Image Logic, F4 RTF (inner layouts reuse A/B) |
| **D** | XML and HTML dialects | 40 | 11 Unknown XML + ABC iView, AE ft-MarkerExporter, EEG 708, ESUB-XF, Film Edit, FLV/NKH cue points, UT, YouTube annotations, TMPGEnc VME/AW5, PList caption, ATS ISS, Caraoke, F4 XML, OpenDVT, Vocapia, Oresme docx-XML, SpreadsheetML, SE project, MediaTransData, XMP, SMIL 3.0, IMSC Rosetta, Matroska chapters read; HTML: Unknown 9/105, Kanopy, SMIL timesheet, dl/dd |
| **E** | FCP family + write-side variants + JSON | 8 new + ~30 write gaps | xmeml text (FCP 7, Test/Test2), FCPXML 1.3/1.4 `<video>` text, chapter markers; writers for FCPXML titles 1.1–1.14 (one writer, version option), D-Cinema 2007/2014, SAMI AVDicPlayer/modern/YouTube, TT 2006 CDATA/Ooyala/2006-10/no-namespace, numbered WebVTT, Captionate frames, SE bare-array JSON, srv1; TranscriptiveJson, YouTube live-chat JSON |
| **F** | Binary + picture index | 14 | Chk, Avid STL, Wincaps W32, IAI, ELR, Timeline MVT, PNS, Play Captions, Video CD DAT, Canvass SDB, TED, WSB, FTE (all read, as SE); SE image HTML index. Specs exist only as SE's reader code, so these are the ones that would port structure |

A–F are 203 classes (149 missing + 54 generic). Six parallel workers, one per batch, as tier 1
used. Each batch writes its own modules and adds its rows to the registry, so the shared files
(`session.py`, `file_io.py` detection) take one line per format. P0 lands first so the batches
only append.

**Read-only where SE is read-only.** SE's writer is a stub, or its own reader rejects what it
writes, for: Spt, NCI, ELR, TED, AribB36, CaptionsInc, the JsonTypeOnlyLoad family, TSB4 and
most binary formats. Those stay read-only here too.

### Tests

1. **Round trip per class**: our writer, then our reader, gives the same times and text (frames
   at 25 and 29.97 DF where the layout uses frames).
2. **Fixture per class from SE itself.** Build SE's `libse` in Docker (`mcr.microsoft.com/dotnet/sdk:10.0`,
   no install on the host), with a 50-line console program.
   - For every class it writes one fixed 3-cue subtitle (two-line cue, italics, a cue past an
     hour) to `tests/formats_se/<Class>.<ext>`.
   - Our reader must get the same cues from that file.
3. **SE reads what we write.** The same program loads every file Subtitld writes and checks two
   things:
   - SE's detection picks the expected class.
   - The cues match.

   This is the strongest evidence that a format "counts". Picture and binary formats are only
   checked when SE writes them.
4. **SE's own unit tests**, where they have inline samples: `tests/libse/SubtitleFormats/*Test.cs`
   (about 80 files, e.g. CanvassSstg1Test, Cavena890Test, EbuTtDTest, Grid608Test). Those
   samples are copied in as fixtures.
5. **Real files.** The existing `tests/corpus` (FATE and the tier-4 files) must still read the
   same, so new detectors take nothing from older formats. A detection-order test opens every
   fixture and asserts which format wins.
6. A CLI smoke test: `subtitld convert` from each fixture to SRT and back.

The SE oracle is optional, but without it the "Unknown" layouts are only checked against our own
reading of SE's C#.

## 4. Counting and reporting on subtitld.org/compare

- In P0, add a layout registry: every format class gets an id, a name, extensions, read and
  write flags, and an `se_class` field (or `null` for ours).
- `subtitld formats --parity` prints the counts from it. It also writes the TSV, so the number
  on the site is generated, not typed.
- Give the "Unknown N" layouts descriptive names, e.g. "Feet-and-frames caption list (.txt)",
  with `se_class` kept for the mapping. Don't name them "Unknown 57".
- Report two numbers, the way SE is counted: "**reads N, writes M** subtitle formats, counted
  one per layout as Subtitle Edit counts them". Add a footnote: "plus subtitles inside MKV,
  MP4, TS, MXF, AVI; not counted".
- Link the full list (the TSV rendered as a table) so the claim can be checked.

## 5. Licence and attribution

SE's repository is **MIT** now (`LICENSE`: "Copyright (c) 2026 Nikolaj Olsson"). Older Subtitld
docstrings say "GPL-3 as Subtitld is": cavena890, tsb4, spot, cheetahcap. Either way the code
can be used in Subtitld. MIT asks that the copyright and permission notice go with "substantial
portions":
- **Layouts learned by reading SE**, written in Subtitld's own code: these are facts about file
  formats, and no notice is strictly needed. We credit SE anyway, as the modules already do.
- **Structure ported**: byte tables, fixed headers, the binary readers in batch F, and the
  compressed header blob in caption_vendors. These need the notice.
- **SE-generated fixtures in tests**: these need the notice too.

Plan:
- Add `LICENSES/SubtitleEdit-MIT.txt`, plus a line in the README credits and in the packaged
  licence notices, listing the modules that follow SE.
- Update the four GPL-3 docstrings to say MIT, citing the commit.
- Put a README in `tests/formats_se/`.

## 6. Containers (outside both counts, for completeness)

Both sides cover: PGS, VobSub, DVD .sup, Matroska/MP4 text, CMAF, DVB and teletext in TS, ARIB
B24, XSub, MXF timed text, CDG, and 608/708 in video.
- **SE only**: HD DVD .sup, PSP UMD, reading chapters from MKV/MP4 (Subtitld writes them),
  WebVTT thumbnails, Final Draft .fdx, SatBox PNG, Premiere .prproj captions, ARIB B36 files.
  These are SE classes it doesn't register; they could join batch D/F later.
- **Subtitld only**: SCTE-27 and A/53 written, TextST read.

## 7. Questions for the user

1. **Count SE's "Unknown N" dialects?** Recommendation: yes. They are real layouts SE ships,
   and SE's 408 includes them. Implement them with descriptive names; leaving them out would
   make the comparison unfair to us.
2. **How do read-only formats count?** Recommendation: as SE counts them (a class counts if it
   reads or writes), with reads and writes shown as separate numbers on /compare.
3. **SE's non-subtitle classes** (chapters, markers, transcripts, projects, SpreadsheetML,
   about 25)? Recommendation: implement and count them, since SE does, and list them under "also
   reads" on /compare.
4. **One PR or several?** Recommendation: P0 as its own PR first, then one PR per batch (A–F),
   each merged when its tests pass. 203 formats in one PR is too much to review, and the
   batches don't depend on each other once P0 is in.
5. **Use SE itself as a test oracle** (dotnet SDK image in Docker, about 0.8 GB pulled, used only
   in tests)? Recommendation: yes. It is the only independent check for the 107 "Unknown"
   layouts.

## 8. Worker guide (batches A–G)

Everything a batch needs is in place after P0:

- **Your classes**: rows of `FORMAT_PARITY_SE.tsv` whose `batch` column starts with your
  letter. The `note` column says what the inventory found; the `shape` notes for "Unknown"
  classes are in the same row.
- **The layout's truth**: `tests/formats_se/<Class>.<ext>` is Subtitle Edit's own file for
  the class, and `tests/formats_se/expected.json` holds what SE reads back from it. Its C#
  is at `$SE_SOURCE/src/libse/SubtitleFormats/<Class>.cs`, with
  `SE_SOURCE=/tmp/claude-1001/s/832826630155/scratchpad/se/repo`; SE's unit tests are in
  `$SE_SOURCE/tests/libse/SubtitleFormats/`. Copy any sample they have as an extra
  fixture under `tests/formats_se/extra/`.
- **Where code goes**: your family module in `src/subtitld/modules/layouts/` (A
  `promoted.py`, B `blocks.py`, C `lines.py`, D `markup_dialects.py`, E `editors.py`, F
  `binary.py`).
  - Read `layouts/__init__.py`'s docstring for the rules.
  - `layouts/lines.py`'s `DOTFRAMESLINE` is the worked example.
  - Helpers are in `layouts/common.py` (clocks, frames, feet+frames, lines, italics) and
    `layouts/rtf.py` (RTF to text and back).
  - Batch E and G change existing modules too (`fcpxml.py`, `dcp.py`, `sami.py`,
    `xml_dialects.py`, `webvtt.py`, `legacy.py`...). No other batch touches those.
- **One Layout per layout.**
  - Give it a descriptive `id` (UPPERCASE, new) and `name`, not "Unknown 57".
  - List every SE class it is in `se_class`: two classes that write the same bytes are one
    Layout.
  - Write the layout when SE writes it, byte for byte where practical. Read only when SE
    is read only.
- **Sniffing.**
  - `stage='first'` only with marks no other format has.
  - Otherwise `stage='last'`.
  - The suite fails a layout that takes another class's file or any real-corpus file.
- **Done means**:
  1. `python tests/test_formats_se.py` passes, and so do the suites of any module you
     changed.
  2. Each of your classes is read as SE reads it.
  3. Each written layout reads back as itself.
  4. `python tests/se_oracle/check_written.py <your layout ids>` shows SE reads what you
     write. Run it with
     `SE_ORACLE_CACHE=/tmp/claude-1001/s/832826630155/scratchpad/oracle_cache`, which is
     the cached build.
  5. Add a short `tests/test_layouts_<family>.py` for anything the fixtures do not cover:
     frame rates, edge cases, the RTF and the header variants.
- **Commits** go on your own branch only. Use the user's identity, and add no
  Co-Authored-By or AI attribution lines. Don't push.
