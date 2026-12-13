# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

import os
import shutil
from glob import glob

# Vosk used to be bundled here (libvosk.dll at `vosk/`). It's now shipped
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
libdatachannel_dir = os.path.join('packaging', 'libdatachannel', 'dist', 'windows-x64')
libdatachannel_datas = []
if os.path.isfile(os.path.join(libdatachannel_dir, 'datachannel.dll')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'datachannel.dll'), '.'))
    libdatachannel_datas.append((os.path.join(libdatachannel_dir, 'licenses'), 'licenses/libdatachannel'))
else:
    print('WARNING: no libdatachannel in', libdatachannel_dir, '- live co-editing will not send media')
# libopus, for the voice call (built with libdatachannel, its licence among libdatachannel's): next to the app too.
if os.path.isfile(os.path.join(libdatachannel_dir, 'opus.dll')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'opus.dll'), '.'))
else:
    print('WARNING: no libopus in', libdatachannel_dir, '- the voice call will be off')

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
    ] + libdatachannel_datas,
    hiddenimports=[
        'PySide6.QtCore',
        'PySide6.QtGui', 
        'PySide6.QtWidgets',
        'PySide6.QtWebSockets',
        'PySide6.QtSvg',
        'qframelesswindow',
        'charset_normalizer',
        'shiboken6',
    ],
    hookspath=['packaging/pyinstaller'],
    hooksconfig={},
    runtime_hooks=['packaging/pyinstaller/rthook_stdio.py'],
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
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='snap/gui/icon.png',
    contents_directory=''
)

# The command line (subtitld convert, check...: modules/cli.py): the same
# program as a console one, so a terminal shows what it says, waits for it
# and gets its exit code, which a windowed program gives none of. The MSIX
# package names it `subtitld` in the terminal (AppxManifest.xml).
exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='subtitld-cli',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='snap/gui/icon.png',
    contents_directory=''
)

coll = COLLECT(
    exe,
    exe_cli,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Subtitld',
)
