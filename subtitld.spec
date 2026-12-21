# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

import os
import shutil

# Vosk used to be bundled here as a built-in ASR provider — `libvosk.so`
# would ship inside the binary at `vosk/`. It's now an external add-on,
# so the host binary no longer carries it. Users who want offline
# transcription install it via the AddonsPanel.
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
libdatachannel_dir = os.path.join('packaging', 'libdatachannel', 'dist', 'linux-x86_64')
libdatachannel_datas = []
if os.path.isfile(os.path.join(libdatachannel_dir, 'libdatachannel.so')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'libdatachannel.so'), '.'))
    libdatachannel_datas.append((os.path.join(libdatachannel_dir, 'licenses'), 'licenses/libdatachannel'))
else:
    print('WARNING: no libdatachannel in', libdatachannel_dir, '- live co-editing will not send media')
# libopus, for the voice call (built with libdatachannel, its licence among libdatachannel's): next to the app too.
if os.path.isfile(os.path.join(libdatachannel_dir, 'libopus.so.0')):
    binaries_list.append((os.path.join(libdatachannel_dir, 'libopus.so.0'), '.'))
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
        'qframelesswindow'
    ],
    hookspath=['packaging/pyinstaller'],
    hooksconfig={},
    runtime_hooks=['packaging/pyinstaller/rthook_portaudio.py'],
    excludes=['FixTk', 'tcl', 'tk', '_tkinter', 'tkinter', 'Tkinter'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# libstdc++ and libgcc_s: the system's, not copies of the build machine's.
# Drivers the system loads into the app (VAAPI's, OpenGL's) are built with
# its own, often newer, and fail to load against an older copy that came
# first ("CXXABI_1.3.15 not found"). The bundle needs no more than Ubuntu
# 22.04's (GLIBCXX_3.4.29, CXXABI_1.3.13), and glibc 2.35, which it needs as
# well, came after them: any system that runs it has a libstdc++ new enough.
#
# libasound too, as the AppImage tool's excludelist has it: ALSA loads the
# system's own plugins into the app, PipeWire's and PulseAudio's among them,
# and those need the system's libasound. Against the build machine's (Ubuntu
# 22.04's 1.2.6) they fail to load, the sound has no "default" output, and
# PortAudio plays it to the first free card: an HDMI port, on a desktop with
# PipeWire (issue #59). Every Linux desktop has a libasound.
#
# libfontconfig and libfreetype too, also on that excludelist: fontconfig
# reads the system's own configuration (/etc/fonts), written for the system's
# version. The build machine's (Ubuntu 22.04's 2.13) cannot read newer ones:
# on openSUSE Tumbleweed it rejects the rules that say what sans-serif,
# monospace and emoji are, with 75 errors at every start. Every Linux desktop
# has both, and a newer one reads the older files.
#
# Qt's GTK platform theme (libqgtk3) out, and the GTK it alone brings: it
# draws the file dialogs with the build machine's GTK, into which GTK then
# loads the system's own modules (gdk-pixbuf's SVG loader, GIO's gvfs and
# dconf), built for the system's newer GLib and librsvg. They fail to load;
# on a system whose icon theme has only SVG icons (Debian 13's Adwaita) GTK
# has no icon for the dialog and aborts the app (issue #94). The AppRun
# picks the desktop portal's file dialogs instead (xdgdesktopportal, which
# stays), drawn by the desktop outside the app.
GTK_THEME_ONLY = ('libqgtk3.so', 'libgtk-3.so.0', 'libgdk-3.so.0', 'libepoxy.so.0',
                  'libatk-1.0.so.0', 'libatk-bridge-2.0.so.0', 'libatspi.so.0')
a.binaries = [entry for entry in a.binaries
              if os.path.basename(entry[0]) not in ('libstdc++.so.6', 'libgcc_s.so.1', 'libasound.so.2',
                                                 'libfontconfig.so.1', 'libfreetype.so.6')
              + GTK_THEME_ONLY]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='subtitld',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='snap/gui/icon.png',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='subtitld',
)
