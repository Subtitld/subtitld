# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

import os
import shutil

# Vosk used to be bundled here (libvosk.dyld at `vosk/`). It's now shipped
# as an external add-on, so the host bundle no longer carries it.

ffmpeg_path = shutil.which('ffmpeg')
ffprobe_path = shutil.which('ffprobe')

binaries_list = []
if ffmpeg_path:
    binaries_list.append((ffmpeg_path, '.'))
if ffprobe_path:
    binaries_list.append((ffprobe_path, '.'))

# libdatachannel, for live co-editing's direct links between collaborators (packaging/libdatachannel builds it):
# next to the app, where modules/rtc.py looks, with its licences. Without it the app still runs; collaborators
# just can't send each other media.
libdatachannel_dir = os.path.join('packaging', 'libdatachannel', 'dist', 'macos-arm64')
libdatachannel_datas = []
if os.path.isfile(os.path.join(libdatachannel_dir, 'libdatachannel.dylib')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'libdatachannel.dylib'), '.'))
    libdatachannel_datas.append((os.path.join(libdatachannel_dir, 'licenses'), 'licenses/libdatachannel'))
else:
    print('WARNING: no libdatachannel in', libdatachannel_dir, '- live co-editing will not send media')
# libopus, for the voice call (built with libdatachannel, its licence among libdatachannel's): next to the app too.
if os.path.isfile(os.path.join(libdatachannel_dir, 'libopus.0.dylib')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'libopus.0.dylib'), '.'))
else:
    print('WARNING: no libopus in', libdatachannel_dir, '- the voice call will be off')

# The video engine's library (packaging/video-engine/build.sh builds it against PySide6's own FFmpeg, where pip
# put it): beside the engine's modules, where modules/video_engine/library.py looks. PyInstaller points it at the
# FFmpeg in the app, as it does every library it takes in. Without it the preview stays on Qt's player.
video_engine = os.path.join('packaging', 'video-engine', 'dist', 'macos-arm64', 'libsubtitldvideo.dylib')
# dav1d, which that library has inside for AV1 (packaging/video-engine/build_dav1d.py): its licence.
dav1d_licence = os.path.join('packaging', 'video-engine', 'dist', 'dav1d', 'COPYING')
video_engine_datas = []
if os.path.isfile(video_engine):
    binaries_list.append((video_engine, 'subtitld/modules/video_engine'))
    if os.path.isfile(dav1d_licence):
        video_engine_datas.append((dav1d_licence, 'licenses/dav1d'))
else:
    print('WARNING: no', video_engine, '- the preview will not have the video engine')

a = Analysis(
    ['src/subtitld/__main__.py'],
    pathex=[],
    binaries=binaries_list,
    datas=[
        ('src/subtitld/graphics', 'subtitld/graphics'),
        ('src/subtitld/locale', 'subtitld/locale'),
        ('src/subtitld/subtitle_styles', 'subtitld/subtitle_styles'),
        ('src/subtitld/timeline_themes', 'subtitld/timeline_themes'),
        ('src/subtitld/themes', 'subtitld/themes'),
        ('src/subtitld/ftfy', 'subtitld/ftfy'),
        ('src/subtitld/spylls/LICENSE', 'subtitld/spylls'),
        ('src/subtitld/modules/layouts/SubtitleEdit-LICENSE.txt', 'subtitld/modules/layouts'),
        ('src/subtitld/models', 'subtitld/models'),
        # Contents/Resources/usfx.icns: the .usfx document type's icon.
        ('packaging/macos/usfx.icns', '.'),
    ] + libdatachannel_datas + video_engine_datas,
    hiddenimports=[
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtWidgets',
        'PySide6.QtWebSockets',
        'PySide6.QtSvg',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        'qframelesswindow',
        'charset_normalizer',
        'shiboken6',
    ],
    hookspath=['packaging/pyinstaller'],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['FixTk', 'tcl', 'tk', '_tkinter', 'tkinter', 'Tkinter'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Subtitld',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=True,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='src/subtitld/graphics/subtitld.png',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Subtitld',
)

app = BUNDLE(
    coll,
    name='Subtitld.app',
    icon='src/subtitld/graphics/subtitld.png',
    bundle_identifier='org.subtitld.Subtitld',
    version='26.03.0.0',
    info_plist={
        'NSHighResolutionCapable': 'True',
        'NSPrincipalClass': 'NSApplication',
        'CFBundleName': 'Subtitld',
        'CFBundleDisplayName': 'Subtitld',
        'CFBundleShortVersionString': '26.03.0.0',
        'CFBundleVersion': '26.03.0.0',
        # macOS asks the person with these words, and ends an app that has none.
        # An add-on's use of the camera counts as the app's that started it.
        'NSCameraUsageDescription': 'Subtitld records you with the camera when you ask it to, over the video.',
        'NSMicrophoneUsageDescription': 'Subtitld records your voice when you ask it to.',
        'LSApplicationCategoryType': 'public.app-category.video',
        # Subtitld's projects are its own; subtitles open in it too, without
        # taking them from the app that opens them now.
        'CFBundleDocumentTypes': [
            {
                'CFBundleTypeName': 'Subtitld project',
                'CFBundleTypeRole': 'Editor',
                'CFBundleTypeIconFile': 'usfx.icns',
                'LSItemContentTypes': ['org.subtitld.usfx'],
                'LSHandlerRank': 'Owner',
            },
            {
                'CFBundleTypeExtensions': ['srt', 'vtt', 'webvtt', 'ass', 'ssa', 'smi', 'sami', 'sub', 'sbv', 'ttml',
                                           'dfxp', 'scc', 'mcc', 'usf'],
                'CFBundleTypeName': 'Subtitles',
                'CFBundleTypeRole': 'Editor',
                'LSHandlerRank': 'Alternate',
            },
        ],
        # subtitld:// links, subtitld.cc's "Open in Subtitld" for a shared project:
        # macOS sends them to the app as it does files (__main__.FileOpenFilter).
        'CFBundleURLTypes': [
            {'CFBundleURLName': 'org.subtitld.link', 'CFBundleURLSchemes': ['subtitld']},
        ],
        'UTExportedTypeDeclarations': [
            {
                'UTTypeIdentifier': 'org.subtitld.usfx',
                'UTTypeDescription': 'Subtitld project',
                'UTTypeConformsTo': ['public.zip-archive', 'public.data'],
                'UTTypeIconFile': 'usfx.icns',
                'UTTypeTagSpecification': {'public.filename-extension': ['usfx'],
                                           'public.mime-type': ['application/x-usfx']},
            },
        ],
    },
)
