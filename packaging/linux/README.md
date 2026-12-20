# .deb, .rpm and packages.subtitld.org

Subtitld for Debian, Ubuntu, Fedora, openSUSE and their kin, with updates
through the system's package manager.

- **The packages.** `build-packages.sh` puts the PyInstaller bundle the
  AppImage has into a .deb and an .rpm (nfpm, `nfpm.yaml`). They contain:
  the bundle in `/opt/subtitld`, the `subtitld` launcher in `/usr/bin`, the
  desktop entry, AppStream metainfo, file types and their icons, and
  `subtitld-thumbnailer`, which shows a project's picture in file managers
  (run by the system's Python 3). The packages depend on what the bundle
  leaves to the system. The .rpm names those dependencies by library, so it
  installs on any rpm distribution. Both need glibc 2.35 or newer (Ubuntu
  22.04, Debian 12, current Fedora and openSUSE Tumbleweed). build.yml builds
  them in the `appimage` job and installs them on clean Ubuntu 22.04,
  Debian 13 and Fedora systems (`.github/scripts/smoke-linux-package.sh`).
- **The repository.** On a stable release, release.yml attaches both
  packages to the GitHub Release. `make-repo.sh` then writes the indexes: a
  flat apt repository in `deb/` and `rpm/repodata/`, both signed. release.yml
  rsyncs them to packages.subtitld.org. The indexes name the packages
  `pool/TAG/FILE`, and the server redirects those paths to the release's
  download on GitHub (`nginx.conf`). The server stores a few kilobytes; the
  packages are downloaded from GitHub.
- **Updates for a package installed by hand.** Each package also adds the
  repository: `/etc/apt/sources.list.d/subtitld.sources` with
  `/usr/share/keyrings/subtitld.asc`, or `/etc/yum.repos.d/subtitld.repo`.
  This is what Chrome and VS Code do. It is left out while this folder has
  no `subtitld.asc`.

Users' instructions are in `index.html`, the site's front page.

## Setting it up (once)

1. **DNS.** Add `packages.subtitld.org`: an A record to the VPS
   (62.72.63.228), proxied through Cloudflare like subtitld.org.
2. **The site.** In CloudPanel, add a static site for
   `packages.subtitld.org`. Its site user (say `packages`) owns
   `/home/packages/htdocs/packages.subtitld.org`. Give it a Let's Encrypt
   certificate. Paste `nginx.conf`'s two `location` blocks into the site's
   Vhost, above its other location blocks.
3. **The signing key.** Use one key for the apt indexes, the rpm indexes and
   the .rpm files. RSA, because older rpm versions do not verify EdDSA:

       gpg --quick-gen-key 'Subtitld packages <subtitld@subtitld.org>' rsa4096 sign 5y
       gpg --armor --export 'Subtitld packages' > packaging/linux/subtitld.asc
       gpg --armor --export-secret-keys 'Subtitld packages'   # → secret LINUX_REPO_GPG_KEY

   Commit `subtitld.asc`. The packages carry it from then on. Keep a copy of
   the private key offline. Before the key expires, extend it
   (`gpg --quick-set-expire`) and commit the exported public key again.
4. **The upload.** Create an SSH key for the CI alone and add its public
   half to the site user's `~/.ssh/authorized_keys`. Then add to the GitHub
   repository's Actions settings:
   - secret `LINUX_REPO_SSH_KEY`: the private half;
   - secret `LINUX_REPO_KNOWN_HOSTS`: `ssh-keyscan 62.72.63.228` (check the
     fingerprints against the server's own);
   - variable `LINUX_REPO_TARGET`:
     `packages@62.72.63.228:/home/packages/htdocs/packages.subtitld.org/`.

   publish-linux-repo is skipped until `LINUX_REPO_TARGET` is set. Every
   upload replaces the folder's contents, except `.well-known/` (Let's
   Encrypt's), so the folder must hold nothing else.

   Done 2026-12-20: site user `packages`, the CI key in its
   `authorized_keys` (`restrict`), the signing key
   `40CEDBF302D1E159F5C6AE54364213D6342D19BE` (expires 2031-12-19), all three
   secrets and the variable. The rules are in CloudPanel's stored vhost as
   well as the live file.

5. **The first release.** After the first stable release with these
   packages, check the repository: `sudo apt update` on a Debian or Ubuntu
   system with the repository added, and `dnf makecache` on Fedora.

## Building them locally

    bash build-appimage.sh            # makes dist/subtitld
    VERSION=26.12.19.1200 bash packaging/linux/build-packages.sh dist/subtitld out
    docker run --rm -v "$PWD":/w -w /w debian:13 \
        bash .github/scripts/smoke-linux-package.sh out/subtitld_*.deb
