# Haiku packaging for Subtitld

A haikuporter recipe tree for Subtitld and the Python packages it needs that
HaikuPorts does not have. The packages are served from Subtitld's own
repository, [hpkg.subtitld.org](https://hpkg.subtitld.org):

    pkgman add-repo https://hpkg.subtitld.org
    pkgman install subtitld

    media-video/subtitld/subtitld-26.10.recipe   the application
    media-video/subtitld/additional-files/       its attributes, file type and icon
    dev-python/<name>/<name>-<version>.recipe    9 dependencies
    gen_recipes.py                               regenerates the dev-python recipes
                                                 (but OpenCV's, written by hand)

## A native application

Subtitld is Python, but on Haiku it looks and behaves like a native app:

* `/boot/system/apps/Subtitld` is Subtitld's own Python script, typed as an
  application and carrying Subtitld's signature
  (`application/x-vnd.qt6-Subtitld`, the one Qt gives an application on
  Haiku), version and vector icon as attributes (`subtitld.rdef.in`, compiled
  with `rc` and written with `resattr`, as frescobaldi's recipe does). Started
  from Deskbar or Tracker, it shows there as Subtitld, with its icon; started
  by its path from a Terminal, as python3.14. Tracker, the Deskbar menu and
  HaikuDepot show the icon.
* The icon, `subtitld.hvif`, is generated from `packaging/branding/icon.svg`
  by `packaging/branding/render-icons.py`, along with the resources: the
  mark's two shapes in their colours over a darker outline, and its shadow,
  flat (HVIF has no blur).

Projects (`.usfx`) are a file type of their own, with their icon
(`usfx.hvif`): `subtitld-filetypes.sh`, run once on install
(`POST_INSTALL_SCRIPTS`), adds the type and a sniffer rule so Tracker tells a
project from any other zip. Opened from Tracker, a project opens in Subtitld.

## Built by CI

The Build workflow (`.github/workflows/build.yml`, job `haiku`) runs
`.github/scripts/haiku-build.sh` in a Haiku R1/beta6 VM: it lints the tree,
builds the recipes with haikuporter, installs the packages with `pkgman`
and checks the app's modules import. No release is needed: the app's recipe
is renamed to the build's version and pointed at a tarball of the checkout,
shaped like GitHub's tag archive and served from localhost.

The same script runs locally in the image CI uses
([haiku-builder](https://github.com/cross-platform-actions/haiku-builder)
releases, a qcow2 for QEMU; log in over SSH as `user`, no password).

On a stable release, `release.yml` attaches only Subtitld's own `.hpkg` to
the GitHub release; the Python packages it needs are served from
[hpkg.subtitld.org](https://hpkg.subtitld.org). The build's `haiku` artifact
keeps every package.

## Dependencies

For Python 3.14, from HaikuPorts: pyside6, numpy, lxml, requests, certifi,
chardet, typing_extensions, click, pycparser and cffi. From hpkg.subtitld.org
only: QtWebEngine and PySide6's modules for it (pyside6_webengine), which
haikuports does not carry; the preview draws the subtitles with them, and the
CI build adds that repository before it builds. Left out on Haiku, as Subtitld
runs without it: edge-tts (aiohttp and its own dependencies have no 3.14 build
there), so Edge's voices are not offered.

### OpenCV

HaikuPorts has OpenCV (`opencv`, `opencv4.13`), but builds its Python bindings
for Python 3.10 only, and PySide6 there is 3.14 only. So
`dev-python/opencv_python_headless` builds `cv2` for Python 3.14: the modules
Subtitld and its add-ons use (dnn and objdetect for faces and text on screen,
features2d for the text detector's fallback, videoio on HaikuPorts' FFmpeg),
linked statically into the module, so nothing clashes with HaikuPorts'
OpenCV libraries.

Subtitld requires 4.14.0 or newer. hpkg.subtitld.org first had a 4.13.0 made
for the Wav2Lip add-on, without objdetect and features2d. The app looks only
at the names of the packages an add-on needs, so it never replaces an old
one: the app's own requirement is what makes pkgman do it.

It also requires GCC 14's libstdc++ or newer. The 4.13.0 did not say so, and
does not import on an R1/beta6 whose `gcc_syslibs` was never updated.

It is built without OpenCV's thread pool, which makes networks slower on
Haiku, not faster: in a virtual machine with 4 cores, finding faces took 672 ms
a picture with it and 67 ms without.

It is the one long build of the tree. `haiku-build.sh` leaves it out when
hpkg.subtitld.org already serves the version and revision of the recipe, and
installs that one.

Also required at runtime: **`cmd:ffmpeg`**, which comes from the `ffmpeg_tools`
package — *not* `ffmpeg`, which ships libraries only. Subtitld shells out to the
ffmpeg binary through `session.FFMPEG_EXECUTABLE`, so this matters.

Dropped on Haiku:

* `PySideSix-Frameless-Window` — `__main__.py` only imports it off-Haiku, so the
  package does not need it. Verified by deleting the module and relaunching.
* `pywhispercpp` — not built for Haiku yet. Already guarded upstream. whisper.cpp
  is portable C++, so this one is a plausible future port.

## How the dependencies are built

As haikuports packages its pure-Python modules now (iniconfig, certifi): PyPI's
wheel, repackaged with `installer` (`#noarchive`), so nothing is built and no
build backend is needed. Each recipe makes the Python 3.14 package alone, with
no empty base package; the commands a wheel installs (`gtts-cli`, `pysubs2`) go
with it.

`gen_recipes.py` writes them (all but OpenCV's, which is compiled): each archive's checksum comes from PyPI and is
checked against the download, and each recipe's copyright and license lines
come from the project's own LICENSE file. Check those again on a version bump.

## Building it yourself

On Haiku x86_64, from the repository root, with a source tarball shaped like
GitHub's tag archive (top directory `subtitld-<version>`):

    bash .github/scripts/haiku-build.sh <version> subtitld-<version>.tar.gz

It sets up a minimal tree (`haikuports.conf` with `PACKAGER`, `TREE_PATH`,
`TARGET_ARCHITECTURE`, a `licenses/` directory and a `FormatVersions` file),
adds hpkg.subtitld.org, builds every recipe with haikuporter, and installs and
checks the result. The packages land in `haiku-out/`.

## Known rough edges

* Versions are pinned to exactly what was verified working in the VM. Bump them
  deliberately rather than tracking latest.
* `TEST()` in the subtitld recipe does a headless import check, but
  haikuporter runs it in the build chroot, where neither the app nor its
  runtime dependencies are installed, so it fails there. CI does the same
  check after installing the packages instead.
