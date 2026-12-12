# Extra fixtures

Files for Subtitle Edit format classes that `tests/formats_se` has no file for
(Subtitle Edit reads them but does not write them), and where each came from.

Batch F, binary layouts (`tests/test_layouts_binary.py`):

- `Chk.chk`, `AvidStlNumbered.stl`, `WinCaps32.w32`, `IaiSub.sub`,
  `ELRStudioClosedCaption.elr`, `TimeLineMvt.mvt`, `Pns.pns`,
  `PlayCaptionsFreeEditor.tmm` + `.rtf`, `VideoCdDat.dat`, `Ted20.ted`, `Wsb.wsb`,
  `Fte.fte`, `se_image_html/` (SeImageHtmlIndex and its PNGs): built byte by byte by
  `make_binary.py` here, following each class's reader in Subtitle Edit's source
  (`src/libse/SubtitleFormats/<Class>.cs`).
- `CanvassSstg1.sdb`: Subtitle Edit's own `tests/libse/Files/sample_SSTG1.sdb`
  (MIT, the sample its CanvassSstg1Test reads).
- `binary_expected.json`: what Subtitle Edit reads from each of the above
  (`tests/se_oracle/run.sh read`), at commit 3427722 of its source.
