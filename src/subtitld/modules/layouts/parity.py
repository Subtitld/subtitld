"""Subtitld's formats counted as Subtitle Edit counts its own: a format a
class, a layout a class, whether it reads, writes or both
(FORMAT_PARITY_PLAN.md).

Subtitle Edit 5 registers 407 format classes (SubtitleFormat.cs at
3427722, 2026-12-12: AllSubtitleFormats, GetBinaryFormats and
GetTextOtherFormats; Smil30 and Idx are commented out there). Each is
counted for Subtitld when it reads that layout, writes it, or both:

- EXISTING: the classes Subtitld's formats before the layouts handle,
  where (the format id, and the dialect or option that picks the layout)
  and whether it reads ('r') and writes ('w') it;
- the layouts (modules.layouts) say their classes themselves (se_class);
- SUBTITLD_ONLY: the formats Subtitld has that Subtitle Edit has none of.

tests/test_formats_se.py holds every claimed read to Subtitle Edit's own
file for that class (tests/formats_se): a claim that fails is in
KNOWN_FAILURES, with why, until it is fixed.
"""
from subtitld.modules import layouts

SE_COMMIT = '3427722ddb12d66c1b312d47b1e2ca542f0fa19b'
SE_CLASSES = 407

EXISTING = {
    'SubRip': ('SRT', 'rw'),
    'AdobeEncore': ('ENCORE/plain', 'rw'),
    'AdobeEncoreLineTabNewLine': ('ENCORE/linetabnewline', 'rw'),
    'AdobeEncoreLineTabs': ('ENCORE/linetabs', 'rw'),
    'AdobeEncoreTabs': ('ENCORE/tabs', 'rw'),
    'AdobeEncoreWithLineNumbers': ('ENCORE/numbered', 'rw'),
    'AdobeEncoreWithLineNumbersNtsc': ('ENCORE/numbered + timecode=drop', 'rw'),
    'AdobePremiereMarkersCsv': ('PREMIERE (MARKERS_PREMIERE)', 'rw'),
    'AdvancedSubStationAlpha': ('ASS', 'rw'),
    'AQTitle': ('AQTITLE', 'rw'),
    'AudacityLabels': ('AUDACITY (MARKERS_AUDACITY)', 'rw'),
    'AvidCaption': ('AVID', 'rw'),
    'AvidCaptionDropFrame': ('AVID + timecode=drop', 'rw'),
    'AvidDvd': ('AVIDDVD', 'rw'),
    'AwsTranscribeJson': ('JSON (json_subtitles "aws")', 'r'),
    'Bilibili': ('BCC', 'rw'),
    'Cappella': ('DETX', 'rw'),
    'Captionate': ('CAPTIONATE captionate_times=clock', 'rw'),
    'CaptionateMs': ('CAPTIONATE', 'rw'),
    'CheetahCaptionAsc': ('CHEETAHASC', 'rw'),
    'DCinemaInterop': ('DCP dcp_standard=interop', 'rw'),
    'DCinemaSmpte2007': ('DCP dcp_standard=smpte dcp_smpte=2007', 'rw'),
    'DCinemaSmpte2010': ('DCP dcp_standard=smpte', 'rw'),
    'DCinemaSmpte2014': ('DCP dcp_standard=smpte dcp_smpte=2014', 'rw'),
    'DfxpBasic': ('DFXP (profile ttml1)', 'rw'),
    'DvdStudioPro': ('DVDSTUDIOPRO/tab', 'rw'),
    'DvdStudioProSpaceOne': ('DVDSTUDIOPRO/one', 'rw'),
    'DvdStudioProSpaceOneSemicolon': ('DVDSTUDIOPRO/one + timecode=drop', 'rw'),
    'DvdStudioProSpace': ('DVDSTUDIOPRO/space', 'rw'),
    'DvdSubtitleSystem': ('DVDSS', 'rw'),
    'DvbTeletext': ('DVBTTX', 'r'),
    'Ebu': ('STL', 'rw'),
    'Edius4Frames': ('EDIUS (v4 .xml, frames)', 'rw'),
    'Edius4Ms': ('EDIUS (v4 .xml, marker_units=ms)', 'rw'),
    'EdiusMarkerList2Frames': ('EDIUS marker_version=2', 'rw'),
    'EdiusMarkerList2Ms': ('EDIUS marker_version=2, marker_units=ms', 'rw'),
    'EdiusMarkerList3Frames': ('EDIUS marker_version=3', 'rw'),
    'EdiusMarkerList3Ms': ('EDIUS marker_version=3, marker_units=ms', 'rw'),
    'DaVinciResolveMarkerEdl': ('EDL edl_style=markers', 'rw'),
    'Edl': ('EDL edl_style=events', 'rw'),
    'EZTSubtitlesProject': ('EZTXML', 'rw'),
    'FinalCutProXXml': ('FCPXML fcpxml_layout=titles-1.1', 'rw'),
    'FinalCutProXmlGap': ('FCPXML fcpxml_layout=gap', 'rw'),
    'FinalCutProXmlName': ('FCPXML fcpxml_layout=name', 'rw'),
    'FinalCutProXml14Text': ('FCPXML fcpxml_layout=text-1.4', 'rw'),
    'FinalCutProXmlCaptions': ('FCPXML', 'rw'),
    'FinalCutProXml15': ('FCPXML fcpxml_layout=titles-1.5', 'rw'),
    'FinalCutProXml16': ('FCPXML fcpxml_layout=titles-1.6', 'rw'),
    'FinalCutProXml17': ('FCPXML fcpxml_layout=titles-1.7', 'rw'),
    'FinalCutProXml18': ('FCPXML fcpxml_layout=titles-1.8', 'rw'),
    'FinalCutProXml19': ('FCPXML fcpxml_layout=titles-1.9', 'rw'),
    'FinalCutProXml110': ('FCPXML fcpxml_layout=titles-1.10', 'rw'),
    'FinalCutProXml111': ('FCPXML fcpxml_layout=titles-1.11', 'rw'),
    'FinalCutProXml112': ('FCPXML fcpxml_layout=titles-1.12', 'rw'),
    'FinalCutProXml113': ('FCPXML fcpxml_layout=titles-1.13', 'rw'),
    'FinalCutProXml114': ('FCPXML fcpxml_layout=titles-1.14', 'rw'),
    'FfmpegMetadataChapters': ('FFMETADATA', 'w'),
    'FlashXml': ('XMLDIALECT/flash', 'rw'),
    'GooglePlayJson': ('JSONDIALECT/google-play', 'rw'),
    'GpacTtxt': ('TTXT', 'rw'),
    'Gremots': ('JSONDIALECT/gremots', 'rw'),
    'HollyStarJson': ('JSONDIALECT/holistar', 'rw'),
    'EbuTt': ('TTML profile=ebu-tt', 'rw'),
    'EbuTtD': ('TTML profile=ebu-tt-d', 'rw'),
    'ItunesTimedText': ('DFXP (.itt)', 'rw'),
    'JacoSub': ('JACOSUB', 'rw'),
    'JsonAeneas': ('AENEAS', 'rw'),
    'JsonTed': ('JSONDIALECT/ted', 'rw'),
    'Json': ('JSON; JSONDIALECT/subtitle-edit', 'rw'),
    'JsonType2': ('JSONDIALECT/type2', 'rw'),
    'JsonType3': ('JSONDIALECT/ted-list', 'rw'),
    'JsonType4': ('JSONDIALECT/type4', 'rw'),
    'JsonType5': ('JSONDIALECT/type5', 'rw'),
    'JsonType6': ('JSONDIALECT/type6', 'rw'),
    'JsonType7': ('JSONDIALECT/type7', 'r'),
    'JsonType8': ('JSONDIALECT/type8', 'rw'),
    'JsonType8b': ('JSONDIALECT/type8b', 'rw'),
    'JsonType9': ('JSONDIALECT/type9', 'rw'),
    'JsonType10': ('JSONDIALECT/type10', 'rw'),
    'JsonType11': ('JSONDIALECT/type11', 'rw'),
    'JsonType12': ('JSONDIALECT/type12', 'rw'),
    'JsonType13': ('JSONDIALECT/type13', 'r'),
    'JsonType14': ('JSONDIALECT/type14', 'rw'),
    'JsonType15': ('JSONDIALECT/type15', 'rw'),
    'JsonType16': ('JSONDIALECT/type16', 'rw'),
    'JsonType17': ('JSONDIALECT/type17', 'rw'),
    'JsonType18': ('JSONDIALECT/type18', 'rw'),
    'JsonType19': ('JSONDIALECT/type19', 'rw'),
    'JsonType20': ('JSON (json_subtitles "google")', 'r'),
    'JsonType21': ('JSONDIALECT/type21', 'rw'),
    'JsonType22': ('JSON (json_subtitles "google")', 'r'),
    'JsonType23': ('JSONDIALECT/type23', 'rw'),
    'WistiaJson': ('JSONDIALECT/wistia', 'rw'),
    'JsonType24': ('JSONDIALECT/type24', 'rw'),
    'LambdaCap': ('LAMBDACAP', 'rw'),
    'Lrc': ('LRC lrc_times=hundredths', 'rw'),
    'Lrc3DigitsMs': ('LRC lrc_times=milliseconds', 'rw'),
    'LrcNoEndTime': ('LRC lrc_times=no_end', 'rw'),
    'MacCaption10': ('MCC', 'rw'),
    'MacSub': ('MACSUB', 'rw'),
    'MatroskaChaptersXml': ('MKVCHAPTERS', 'w'),
    'MicroDvd': ('SUB', 'rw'),
    'MPlayer2': ('MPL2', 'rw'),
    'NetflixImsc11Japanese': ('TTML profile=imsc1.1', 'rw'),
    'NetflixTimedText': ('DFXP (profile ttml1)', 'rw'),
    'NinsightXml': ('XMLDIALECT/ninsight', 'r'),
    'Oresme': ('ORESME', 'rw'),
    'PhoenixSubtitle': ('PJS', 'rw'),
    'PodcastIndexer': ('JSONDIALECT/podcastindex', 'rw'),
    'QuickTimeText': ('QTTEXT', 'rw'),
    'RealTime': ('REALTEXT', 'rw'),
    'RhozetHarmonic': ('XMLDIALECT/rhozet', 'rw'),
    'Sami': ('SAMI', 'rw'),
    'SamiAvDicPlayer': ('SAMI sami_layout=avdicplayer', 'rw'),
    'SamiModern': ('SAMI sami_layout=modern', 'rw'),
    'SamiYouTube': ('SAMI sami_layout=youtube', 'rw'),
    'Scenarist': ('SCENARIST', 'rw'),
    'ScenaristClosedCaptions': ('SCC timecode=non-drop', 'rw'),
    'ScenaristClosedCaptionsDropFrame': ('SCC timecode=drop', 'rw'),
    'SmpteTt2052': ('TTML/DFXP profile=smpte-tt', 'rw'),
    'SoftNiSub': ('SOFTNI', 'rw'),
    'SoftNicolonSub': ('SOFTNICOLON', 'rw'),
    'SonyDVDArchitect': ('DVDARCHITECT/dash', 'rw'),
    'SonyDVDArchitectExplicitDuration': ('DVDARCHITECT/explicit', 'rw'),
    'SonyDVDArchitectLineAndDuration': ('DVDARCHITECT/duration', 'rw'),
    'SonyDVDArchitectLineDurationLength': ('DVDARCHITECT/length', 'rw'),
    'SonyDVDArchitectTabs': ('DVDARCHITECT/tabs', 'rw'),
    'SonyDVDArchitectWithLineNumbers': ('DVDARCHITECT/numbered', 'rw'),
    'SonicDvdProducer': ('DVDPRODUCER', 'rw'),
    'Spruce': ('SPRUCE', 'rw'),
    'SpruceWithSpace': ('DVDSTUDIOPRO/spruce-space', 'rw'),
    'SubStationAlpha': ('ASS (.ssa)', 'rw'),
    'SubUrbia': ('JSONDIALECT/suburbia', 'rw'),
    'SubViewer10': ('SUBVIEWER1', 'rw'),
    'SubViewer20': ('SUBVIEWER2', 'rw'),
    'SwiftInterchange2': ('SIF', 'rw'),
    'SwiftText': ('SWIFTTEXT', 'rw'),
    'SwiftTextLineNumber': ('SWIFTNUMBERS', 'rw'),
    'SwiftTextLineNOAndDur': ('SWIFTNUMBERSDURATION', 'rw'),
    'TimeXml': ('XMLDIALECT/timexml', 'rw'),
    'TimeXml2': ('XMLDIALECT/timexml2', 'rw'),
    'TimedText10': ('TTML / DFXP profile=ttml1', 'rw'),
    'TimedText200604': ('XMLDIALECT/ttaf2006', 'rw'),
    'TimedText200604CData': ('XMLDIALECT/ttaf2006-cdata', 'rw'),
    'TimedText200604Ooyala': ('XMLDIALECT/ttaf2006-ooyala', 'rw'),
    'TimedText': ('TTML ttml_namespace=ttaf2006-10', 'rw'),
    'TimedTextImsc11': ('TTML profile=imsc1.1', 'rw'),
    'TimedTextNoNs': ('TTML ttml_namespace=none', 'rw'),
    'TimedTextImscRosetta': ('TTML (.imscr)', 'r'),
    'TMPlayer': ('VPLAYER (tmplayer)', 'rw'),
    'TranscriberXml': ('TRS', 'rw'),
    'Tmx14': ('TMX', 'rw'),
    'TurboTitler': ('TURBOTITLE', 'rw'),
    'TwentyThreeJson': ('JSONDIALECT/twentythree', 'rw'),
    'TwentyThreeJsonEmbed': ('JSONDIALECT/twentythree-embed', 'rw'),
    'TwentyThreeJsonEmbedWebSrt': ('JSONDIALECT/twentythree-websrt', 'rw'),
    'UniversalSubtitleFormat': ('USF', 'rw'),
    'VideoIndexerJson': ('JSONDIALECT/videoindexer', 'rw'),
    'WebVTT': ('VTT', 'rw'),
    'WebVTTFileWithLineNumber': ('VTT vtt_layout=numbered', 'rw'),
    'Xif': ('XIF', 'rw'),
    'YouTubeChapters': ('YOUTUBECHAPTERS', 'w'),
    'YouTubeSbv': ('SBV', 'rw'),
    'ZeroG': ('ZEROG', 'rw'),
    'UnknownSubtitle4': ('SUBVIEWER2 (.sub); generic block (.txt)', 'r'),
    'UnknownSubtitle5': ('XML (youtube_timedtext srv1)', 'r'),
    'UnknownSubtitle11': ('POWERDIVX (as .txt/.psb)', 'rw'),
    'UnknownSubtitle18': ('ENCORE (dvd_scripts)', 'r'),
    'UnknownSubtitle25': ('MPSUB (legacy)', 'rw'),
    'UnknownSubtitle27': ('VPLAYER (legacy)', 'r'),
    'UnknownSubtitle36': ('SPRUCE (dvd_scripts DSP)', 'r'),
    'UnknownSubtitle38': ('ENCORE (dvd_scripts)', 'r'),
    'UnknownSubtitle51': ('SPRUCE (dvd_scripts DSP)', 'r'),
    'YouTubeTimedText': ('XML (youtube_timedtext)', 'rw'),
    'UnknownSubtitle107': ('AVID (avid_subcap)', 'rw'),
    'PacUnicode': ('FPC (pac.py)', 'rw'),
    'Spt': ('SPOT (spot.py)', 'r'),
    'CheetahCaption': ('CAP (cheetahcap.py)', 'rw'),
    'CheetahCaptionOld': ('CAP (cheetahcap.py, _parse_old)', 'r'),
    'TSB4': ('TSB4 (tsb4.py)', 'r'),
    'EZTitlesBinary': ('EZT (eztitles.py)', 'r'),
    'Ayato': ('AYATO (ayato.py)', 'rw'),
    'CapMakerPlus': ('CAPMAKER (caption_vendors.py)', 'rw'),
    'Ultech130': ('ULTECH (caption_vendors.py)', 'r'),
    'NciCaption': ('NCI (caption_vendors.py)', 'r'),
    'IsmtDfxp': ('ISMT (isobmff_text.py)', 'rw'),
    'Sptx': ('SPOT (spot.py)', 'r'),
    'CaptionsInc': ('CAPTIONSINC (caption_vendors.py)', 'r'),
    'Cmaft': ('CMFT (isobmff_text.py)', 'rw'),
    'Pac': ('PAC (pac.py)', 'rw'),
    'Cavena890': ('CAVENA890 (cavena890.py)', 'rw'),
    'TimedTextImage': ('TTML image profile (ttml.py + picture_ocr)', 'rw'),
    'FinalCutProImage': ('FCPIMAGE (picture_indexes.py)', 'rw'),
    'SpuImage': ('SPUMUX (picture_indexes.py)', 'rw'),
    'Dost': ('DOST (picture_indexes.py)', 'rw'),
    'BdnXml': ('BDN (bdn.py)', 'rw'),
    'TimedImagesXml': ('TIMEDIMAGES (picture_indexes.py)', 'rw'),
    'SeImageHtmlIndex': ('SEIMAGEHTML (picture_indexes.py)', 'r'),
    'JsonTypeOnlyLoad1': ('JSONDIALECT words-time-duration', 'r'),
    'JsonTypeOnlyLoad2': ('JSONDIALECT capcut', 'r'),
    'JsonTypeOnlyLoad3': ('JSONDIALECT seriencamp', 'r'),
    'JsonTypeOnlyLoad4': ('JSONDIALECT gts', 'r'),
    'JsonTypeOnlyLoad5': ('JSONDIALECT ooona', 'r'),
    'JsonArchtime': ('JSONDIALECT archtime', 'r'),
    'Rdf1': ('XMLDIALECT rdf1', 'r'),
    'CombinedXml': ('XMLDIALECT combined', 'r'),
    'ClqttJson': ('JSONDIALECT clqtt', 'r'),
    'TranscriptiveJson': ('JSON (json_subtitles "watson")', 'r'),
    'JsonTypeOnlyLoad6': ('JSON (json_subtitles "youtube-live-chat")', 'r'),
}

# The classes Subtitld writes as an option of one of its formats (an
# EXISTING 'w' that is not the format's default): the format and the
# export options that write the class's layout. tests/test_formats_se.py
# writes each and reads it back; tests/se_oracle/check_written.py has
# Subtitle Edit read it.
WRITE_VARIANTS = {
    **{se_class: ('FCPXML', {'fcpxml_layout': layout}) for se_class, layout in (
        ('FinalCutProXXml', 'titles-1.1'), ('FinalCutProXmlGap', 'gap'), ('FinalCutProXmlName', 'name'),
        ('FinalCutProXml14Text', 'text-1.4'), *((f'FinalCutProXml1{minor}', f'titles-1.{minor}') for minor in range(5, 15)))},
    'Captionate': ('CAPTIONATE', {'captionate_times': 'clock'}),
    'DCinemaSmpte2007': ('DCP', {'dcp_standard': 'smpte', 'dcp_smpte': '2007'}),
    'DCinemaSmpte2014': ('DCP', {'dcp_standard': 'smpte', 'dcp_smpte': '2014'}),
    'SamiAvDicPlayer': ('SAMI', {'sami_layout': 'avdicplayer'}),
    'SamiModern': ('SAMI', {'sami_layout': 'modern'}),
    'SamiYouTube': ('SAMI', {'sami_layout': 'youtube'}),
    'TimedText200604CData': ('XMLDIALECT', {'xml_dialect': 'ttaf2006-cdata'}),
    'TimedText200604Ooyala': ('XMLDIALECT', {'xml_dialect': 'ttaf2006-ooyala'}),
    'TimedText': ('TTML', {'ttml_namespace': 'ttaf2006-10'}),
    'TimedTextNoNs': ('TTML', {'ttml_namespace': 'none'}),
    'WebVTTFileWithLineNumber': ('VTT', {'vtt_layout': 'numbered'}),
}

# Subtitld's formats Subtitle Edit has no class for (checked against its
# source at SE_COMMIT): the format id and what it is.
SUBTITLD_ONLY = {
    'SASAMI': 'Sasami2k script', 'SUBSONIC': 'SubSonic', 'VIPLAY': 'ViPlay', 'XOMBIE': 'XombieSub', 'SBT': 'SBT',
    'CAPTIONS32': 'Captions 32', 'SST': 'Stream SubText Player', 'SSTS': 'Stream SubText Script',
    'CMML': 'CMML', 'SMILTEXT': 'SMIL smilText', 'SSF': 'Structured Subtitle Format', 'TEXML': 'QuickTime TeXML',
    'KAR': 'KAR MIDI karaoke', 'MIDI': 'MIDI lyrics', 'KBP': 'Karaoke Builder Studio', 'ULTRASTAR': 'UltraStar',
    'TEXTGRID': 'Praat TextGrid', 'EAF': 'ELAN EAF', 'EXB': 'EXMARaLDA', 'CHAT': 'CHAT (CLAN)',
    'KATE': 'Ogg Kate', 'HLS': 'HLS playlist', 'DASH': 'DASH manifest', 'USFX': 'USF bundled with assets',
    'DCPMXF': 'SMPTE DCP subtitles in MXF', 'IMSCMXF': 'IMSC 1.1 in MXF', 'STLMXF': 'EBU STL in MXF',
}


def rows():
    """[{'se_class', 'subtitld', 'read', 'write'}] for every class counted,
    Subtitle Edit's then Subtitld's own (se_class None)."""
    found = {}
    for se_class, (where, rw) in EXISTING.items():
        found[se_class] = {'se_class': se_class, 'subtitld': where, 'read': 'r' in rw, 'write': 'w' in rw}
    for layout in layouts.load().values():
        for se_class in layout.se_class:
            entry = found.setdefault(se_class, {'se_class': se_class, 'subtitld': layout.id, 'read': False, 'write': False})
            entry['subtitld'] = layout.id if entry['subtitld'] == layout.id or not (entry['read'] or entry['write']) \
                else f"{entry['subtitld']}; {layout.id}"
            entry['read'] = True
            entry['write'] = entry['write'] or layout.write is not None
    out = [found[key] for key in sorted(found, key=str.casefold)]
    out += [{'se_class': None, 'subtitld': fmt, 'name': name, 'read': True, 'write': True}
            for fmt, name in SUBTITLD_ONLY.items()]
    return out


def counts():
    """The numbers to report: Subtitle Edit's classes Subtitld counts (read,
    written, either), Subtitld's own, and the total."""
    table = rows()
    se = [row for row in table if row['se_class']]
    own = [row for row in table if not row['se_class']]
    return {'se_classes': SE_CLASSES, 'se_commit': SE_COMMIT,
            'se_covered': sum(1 for row in se if row['read'] or row['write']),
            'se_read': sum(1 for row in se if row['read']), 'se_written': sum(1 for row in se if row['write']),
            'subtitld_only': len(own),
            'total': sum(1 for row in table if row['read'] or row['write']),
            'total_read': sum(1 for row in table if row['read']),
            'total_written': sum(1 for row in table if row['write'])}
