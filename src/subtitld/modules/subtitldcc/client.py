"""HTTP client for the subtitld.cc API v1 (standard library only)."""

from __future__ import annotations

import json
import platform
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterator
from typing import Any

try:
    from subtitld_videohash import hash_file
except ImportError:  # the copy bundled inside Subtitld keeps the hash module next to this one
    from .videohash import hash_file

DEFAULT_BASE_URL = "https://subtitld.cc"
CLIENT_ID = "subtitld"
RETRY_STATUSES = {429, 502, 503, 504}


class ApiError(Exception):
    """An error answer from the API: ``code`` is stable ("version_conflict"), ``message`` is for people
    (in the Accept-Language the client sent), ``body`` has any extra fields (such as ``latest``)."""

    def __init__(self, status: int, code: str, message: str = "", body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}


def _multipart(fields: dict[str, Any], files: dict[str, tuple[str, bytes]]) -> tuple[bytes, str]:
    boundary = "subtitld-" + secrets.token_hex(12)
    parts: list[bytes] = []
    for name, value in fields.items():
        for item in value if isinstance(value, (list, tuple)) else [value]:
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{item}\r\n'.encode()
            )
    for name, (filename, data) in files.items():
        safe = filename.replace('"', "'").replace("\r", "").replace("\n", "")
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{safe}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        parts.append(head.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class Client:
    """One connection to subtitld.cc. Pass ``token`` (from :mod:`subtitld_cc.auth`) to act as a person.

    Reads work without a token (public subtitles). Writes need one with the right scope.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        token: str | None = None,
        app_version: str = "0",
        os_name: str | None = None,
        language: str | None = None,
        timeout: float = 30,
        retries: int = 3,
        opener=None,
        sleep=time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.app_version = app_version
        self.os_name = os_name or platform.system() or "Unknown"
        self.language = language
        self.timeout = timeout
        self.retries = retries
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep

    @property
    def user_agent(self) -> str:
        return f"Subtitld/{self.app_version} ({self.os_name})"

    # --- Transport ---------------------------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: Any = None,
        form: dict | None = None,
        files: dict[str, tuple[str, bytes]] | None = None,
        idempotency_key: str | None = None,
        raw: bool = False,
    ):
        """Send one request (retrying network errors and 429/502/503/504 when that's safe) and return the
        decoded JSON, or the bytes with ``raw``."""
        url = f"{self.base_url}/api/v1{path}"
        if params:
            pairs = []
            for key, value in params.items():
                values = value if isinstance(value, list) else [value]
                pairs += [(key, item) for item in values if item is not None]
            if pairs:
                url += "?" + urllib.parse.urlencode(pairs)
        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if self.language:
            headers["Accept-Language"] = self.language
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data = None
        if files:
            data, headers["Content-Type"] = _multipart(form or {}, files)
        elif form is not None:
            data = urllib.parse.urlencode(form, doseq=True).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif json_body is not None:
            data = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"

        # Retrying a POST is only safe when the server can recognize the repeat.
        safe = method in ("GET", "PUT", "DELETE") or idempotency_key is not None
        attempts = 1 + (self.retries if safe else 0)
        for attempt in range(attempts):
            request = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with self._open(request, timeout=self.timeout) as response:
                    body = response.read()
                    if raw:
                        return body
                    return json.loads(body) if body else None
            except urllib.error.HTTPError as error:
                if error.code in RETRY_STATUSES and attempt + 1 < attempts:
                    self._sleep(self._delay(attempt, error.headers.get("Retry-After")))
                    continue
                raise self._error(error) from None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt + 1 < attempts:
                    self._sleep(self._delay(attempt))
                    continue
                raise
        raise RuntimeError("unreachable")

    @staticmethod
    def _delay(attempt: int, retry_after: str | None = None) -> float:
        if retry_after and retry_after.isdigit():
            return min(60.0, float(retry_after))
        return min(30.0, 0.5 * 2**attempt)

    @staticmethod
    def _error(error: urllib.error.HTTPError) -> ApiError:
        try:
            body = json.loads(error.read() or b"{}")
        except ValueError:
            body = {}
        return ApiError(error.code, body.get("code", "http_error"), body.get("message", ""), body)

    # --- Reading -----------------------------------------------------------------------------------------

    def meta(self) -> dict:
        return self.request("GET", "/meta")

    def me(self) -> dict:
        return self.request("GET", "/me")

    def lookup(self, videos: list[dict], languages: list[str] | None = None) -> list[dict]:
        """Matches for up to 50 videos, each {subtitld_hash, opensubtitles_hash, size, duration_ms}."""
        body = {"videos": videos, "languages": languages or []}
        return self.request("POST", "/videos/lookup", json_body=body)["results"]

    def lookup_file(self, path, languages: list[str] | None = None, duration_ms: int | None = None) -> dict:
        """Fingerprint a local video (first and last megabyte only) and look it up. The name isn't sent."""
        return self.lookup([fingerprint(path, duration_ms)], languages)[0]

    def search(self, q: str, *, cursor: str | None = None, limit: int = 20, **filters) -> dict:
        """One page: {results, next_cursor, total and titles on the first page}. ``filters``: lang (list),
        hi, forced, hide_mt, hide_links, rating ("4" or "unrated"), type (list)."""
        params = {"q": q, "cursor": cursor, "limit": limit}
        params.update({k: (str(v).lower() if isinstance(v, bool) else v) for k, v in filters.items()})
        return self.request("GET", "/search", params=params)

    def iter_search(self, q: str, **filters) -> Iterator[dict]:
        cursor = None
        while True:
            page = self.search(q, cursor=cursor, **filters)
            yield from page["results"]
            cursor = page.get("next_cursor")
            if not cursor:
                return

    def suggest_titles(self, q: str) -> list[dict]:
        return self.request("GET", "/titles/suggest", params={"q": q})["titles"]

    def asset(self, share_id: str) -> dict:
        return self.request("GET", f"/assets/{share_id}")

    def versions(self, share_id: str, cursor: str | None = None) -> dict:
        return self.request("GET", f"/assets/{share_id}/versions", params={"cursor": cursor})

    def download(self, share_id: str, fmt: str = "usf", version: int | None = None) -> bytes:
        params = {"format": fmt, "version": version}
        return self.request("GET", f"/assets/{share_id}/download", params=params, raw=True)

    # --- Themes (public; no sign-in needed, but for likes and reports) -----------------------------------

    def themes(
        self,
        *,
        kind: str = "",
        look: str = "",
        sort: str = "popular",
        q: str = "",
        cursor: str | None = None,
        limit: int = 24,
    ) -> dict:
        """One page of public themes: {results, next_cursor, total}. ``kind``: timeline (the default),
        subtitle or title; ``look``: dark or light (timeline themes); ``sort``: popular, new or liked. Each
        result's ``theme_id`` is the id its file installs under; ``likes`` counts its likes and ``liked``
        says whether the person signed in likes it (null when signed out)."""
        params = {
            "kind": kind or None,
            "look": look or None,
            "sort": sort,
            "q": q or None,
            "cursor": cursor,
            "limit": limit,
        }
        return self.request("GET", "/themes", params=params)

    def theme(self, share_id: str) -> dict:
        return self.request("GET", f"/themes/{share_id}")

    def download_theme(self, share_id: str, version: int | None = None) -> bytes:
        """The theme file, ready to import (it names itself cc.<share ID in hex>, its theme_id): JSON for a
        timeline theme, HTML for a subtitle or title theme."""
        return self.request("GET", f"/themes/{share_id}/download", params={"version": version}, raw=True)

    def theme_preview(self, share_id: str, version: int | None = None) -> bytes:
        """The preview subtitld.cc drew of the theme (PNG)."""
        return self.request("GET", f"/themes/{share_id}/preview", params={"version": version}, raw=True)

    def theme_video(self, share_id: str, version: int | None = None) -> bytes:
        """The short video subtitld.cc drew of an animated subtitle or title theme (WebM)."""
        return self.request("GET", f"/themes/{share_id}/video", params={"version": version}, raw=True)

    def like_theme(self, share_id: str) -> dict:
        """Like a theme (signed in, "rate" scope; not your own: ApiError "cannot_like"). {likes, liked}."""
        return self.request("PUT", f"/themes/{share_id}/like")

    def unlike_theme(self, share_id: str) -> dict:
        return self.request("DELETE", f"/themes/{share_id}/like")

    def report_theme(
        self, share_id: str, reason: str, details: str = "", *, version: int | None = None, client: str = ""
    ) -> dict:
        """Tell subtitld.cc's moderators of a problem with a theme (signed in, "rate" scope). ``reason``:
        broken, version, abuse, license or other; ``client``: where it is sent from ("Subtitld 26.12 ·
        Linux"). Once a day per theme: another answers ApiError "already_reported"."""
        body = {"reason": reason, "details": details, "version": version, "client": client}
        return self.request("POST", f"/themes/{share_id}/reports", json_body=body)

    # Publishing a subtitle or title theme (signed in, "publish" scope): send it, ask until it is drawn, then
    # publish it as a new theme or as the next version of one.

    def send_theme(self, filename: str, data: bytes, *, target: str | None = None) -> dict:
        """Send a subtitle or title theme (HTML) to be checked and drawn by subtitld.cc. ``target`` makes it
        the next version of that share ID. Answers at once: ask ``theme_upload`` until its "status" is no
        longer "checking" but "ready", "blocked" (see "error" and "problems") or "failed"."""
        form = {"target": target} if target else {}
        return self.request("POST", "/theme-uploads", form=form, files={"file": (filename, data)})

    def theme_upload(self, upload_id: str) -> dict:
        return self.request("GET", f"/theme-uploads/{upload_id}")

    def theme_upload_preview(self, upload_id: str) -> bytes:
        """The preview subtitld.cc drew of a theme sent to it (PNG), before it is published."""
        return self.request("GET", f"/theme-uploads/{upload_id}/preview", raw=True)

    def discard_theme(self, upload_id: str) -> None:
        self.request("DELETE", f"/theme-uploads/{upload_id}")

    def publish_theme(self, upload_id: str, *, idempotency_key: str | None = None, **fields) -> dict:
        """Publish a "ready" upload as a new theme: {"theme", "version"}. ``fields``: owner, title,
        description, font_licenses ({family: one of /meta "font_licenses"})."""
        key = idempotency_key or str(uuid.uuid4())
        return self.request(
            "POST", "/themes", json_body={"upload_id": upload_id, **fields}, idempotency_key=key
        )

    def new_theme_version(
        self,
        share_id: str,
        upload_id: str,
        *,
        parent: int,
        changelog: str,
        font_licenses: dict | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        """Publish the next version of a theme. Raises ApiError "version_conflict" (with body["latest"]) if
        someone published since ``parent``."""
        body = {
            "upload_id": upload_id,
            "parent": parent,
            "changelog": changelog,
            "font_licenses": font_licenses or {},
        }
        key = idempotency_key or str(uuid.uuid4())
        return self.request("POST", f"/themes/{share_id}/versions", json_body=body, idempotency_key=key)

    # --- Quality presets (public; no sign-in needed, but for likes and reports) ---------------------------

    def presets(
        self,
        *,
        language: str = "",
        guide: str = "",
        official: bool | None = None,
        sort: str = "popular",
        q: str = "",
        cursor: str | None = None,
        limit: int = 24,
    ) -> dict:
        """One page of public quality presets: {results, next_cursor, total}. ``language`` (BCP 47) keeps
        the presets for it, best fit first: written for it, for its base language, then for any language.
        ``guide``: netflix, amazon, bbc, dcmp, other or own; ``official``: only the ones Subtitld comes
        with (True) or only people's (False). Each result's ``preset_id`` is the id its file installs under
        (cc.<share ID in hex>), ``builtin_id`` the id Subtitld has it under when it comes with it, and
        ``summary`` its main figures."""
        params = {
            "language": language or None,
            "guide": guide or None,
            "official": None if official is None else ("true" if official else "false"),
            "sort": sort,
            "q": q or None,
            "cursor": cursor,
            "limit": limit,
        }
        return self.request("GET", "/presets", params=params)

    def preset(self, share_id: str) -> dict:
        """A preset's page: what the list says, and ``preset``, the whole preset (variants too), to draw."""
        return self.request("GET", f"/presets/{share_id}")

    def download_preset(self, share_id: str, version: int | None = None) -> bytes:
        """The preset file (JSON), named cc.<share ID in hex>, ready for presets.install()."""
        return self.request("GET", f"/presets/{share_id}/download", params={"version": version}, raw=True)

    def like_preset(self, share_id: str) -> dict:
        """Like a preset (signed in, "rate" scope; not your own: ApiError "cannot_like"). {likes, liked}."""
        return self.request("PUT", f"/presets/{share_id}/like")

    def unlike_preset(self, share_id: str) -> dict:
        return self.request("DELETE", f"/presets/{share_id}/like")

    def report_preset(
        self, share_id: str, reason: str, details: str = "", *, version: int | None = None, client: str = ""
    ) -> dict:
        """Tell subtitld.cc's moderators of a problem with a preset (signed in, "rate" scope). ``reason``:
        wrong (its values aren't the guide's), version, abuse, license or other. Once a day per preset:
        another answers ApiError "already_reported"."""
        body = {"reason": reason, "details": details, "version": version, "client": client}
        return self.request("POST", f"/presets/{share_id}/reports", json_body=body)

    # --- Publishing --------------------------------------------------------------------------------------

    def check(self, filename: str, data: bytes, *, target: str | None = None, **options) -> dict:
        """Upload a subtitle file to be checked (problems, quality, suggestions). ``target`` makes it a new
        version of that share ID. ``options``: encoding, fps, fixes (list)."""
        form = {k: v for k, v in {"target": target, **options}.items() if v}
        return self.request("POST", "/uploads", form=form, files={"file": (filename, data)})

    def update_upload(self, upload_id: str, **options) -> dict:
        """Change encoding, fps, fixes (list) or fork (bool) of a checked upload."""
        return self.request("PATCH", f"/uploads/{upload_id}", json_body=options)

    def discard_upload(self, upload_id: str) -> None:
        self.request("DELETE", f"/uploads/{upload_id}")

    def set_still(self, upload_id: str, image: bytes, filename: str = "still.jpg") -> dict:
        """A frame of the video (JPEG, PNG or WebP, at most 2 MB) for a checked upload, shown behind the
        subtitle's title. Kept only if it is published with its ``video``. Sending another replaces it."""
        return self.request("POST", f"/uploads/{upload_id}/still", files={"image": (filename, image)})

    def remove_still(self, upload_id: str) -> None:
        self.request("DELETE", f"/uploads/{upload_id}/still")

    def publish(self, upload_id: str, *, idempotency_key: str | None = None, **fields) -> dict:
        """Publish a checked upload as a new subtitle. ``fields``: visibility, language, kind, work_title,
        year, series_title, season, episode, owner, license, description, flags, release_names, video."""
        body = {"upload_id": upload_id, **fields}
        key = idempotency_key or str(uuid.uuid4())
        return self.request("POST", "/assets", json_body=body, idempotency_key=key)

    def new_version(
        self,
        share_id: str,
        upload_id: str,
        *,
        parent: int,
        changelog: str,
        kind: str = "fix",
        video: dict | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        """Publish the next version. Raises ApiError "version_conflict" (with body["latest"]) if someone
        published since ``parent``."""
        body = {"upload_id": upload_id, "parent": parent, "kind": kind, "changelog": changelog}
        if video:
            body["video"] = video
        key = idempotency_key or str(uuid.uuid4())
        return self.request("POST", f"/assets/{share_id}/versions", json_body=body, idempotency_key=key)

    def delete(self, share_id: str) -> None:
        """Delete a subtitle you own: its page, every version and the downloads. Not undoable."""
        self.request("DELETE", f"/assets/{share_id}")

    # --- Community -----------------------------------------------------------------------------------------

    def rate(self, share_id: str, stars: int, tags: list[str] | None = None, note: str = "") -> dict:
        body = {"stars": stars, "tags": tags or [], "note": note}
        return self.request("PUT", f"/assets/{share_id}/rating", json_body=body)

    def unrate(self, share_id: str) -> None:
        self.request("DELETE", f"/assets/{share_id}/rating")

    def confirm_match(self, share_id: str, video: dict, release_name: str = "") -> dict:
        """ "Works with my file". ``release_name`` only if the person chose to show it."""
        body = {**video, "release_name": release_name}
        return self.request("POST", f"/assets/{share_id}/matches", json_body=body)

    # --- Live co-editing (the "collab" scope) ---------------------------------------------------------------

    def projects(self, cursor: str | None = None) -> dict:
        """The shared projects you co-edit, most recently changed first: {results, next_cursor}."""
        return self.request("GET", "/collab/projects", params={"cursor": cursor})

    def project(self, doc_id: str) -> dict:
        return self.request("GET", f"/collab/projects/{doc_id}")

    def share_project(
        self,
        title: str,
        state: dict,
        *,
        owner: str = "",
        subtitle: str = "",
        idempotency_key: str | None = None,
    ) -> dict:
        """Share a project for live co-editing: ``state`` is its document now ({segments, speakers, meta},
        subtitles with IDs). ``owner``: yourself (the default) or a group you may publish as. ``subtitle``:
        the share ID the editor's subtitles came from; the project publishes to it if you may publish versions
        of it. Returns the project, with the address of its websocket."""
        body = {"title": title, "owner": owner, "state": state}
        if subtitle:
            body["subtitle"] = subtitle
        key = idempotency_key or str(uuid.uuid4())
        return self.request("POST", "/collab/projects", json_body=body, idempotency_key=key)

    def rename_project(self, doc_id: str, title: str) -> dict:
        return self.request("PATCH", f"/collab/projects/{doc_id}", json_body={"title": title})

    def close_project(self, doc_id: str) -> None:
        """Stop sharing it (the owner): no one connects any more."""
        self.request("DELETE", f"/collab/projects/{doc_id}")

    def add_member(self, doc_id: str, handle: str, role: str = "editor") -> dict:
        """Share it with a person or a group, by handle, in a role: "editor", "reviewer" or "viewer" (the
        owner). Returns the project."""
        return self.request(
            "POST", f"/collab/projects/{doc_id}/members", json_body={"handle": handle, "role": role}
        )

    def set_member_role(self, doc_id: str, handle: str, role: str) -> dict:
        """Give a member another role (the owner). Returns the project."""
        return self.request(
            "PATCH", f"/collab/projects/{doc_id}/members/{handle.lstrip('@')}", json_body={"role": role}
        )

    def project_published(self, doc_id: str, share_id: str, version: int) -> dict:
        """You published this version from the project: it publishes to that subtitle from now on, and the
        version credits everyone whose changes it had. Returns the project, with its ``coeditors``."""
        return self.request(
            "POST",
            f"/collab/projects/{doc_id}/published",
            json_body={"share_id": share_id, "version": version},
        )

    def project_media(self, doc_id: str) -> list[dict]:
        """The project's media files, described (hash, kind, size, name…; never their bytes)."""
        return self.request("GET", f"/collab/projects/{doc_id}/media")["results"]

    def project_media_file(self, doc_id: str, hash: str) -> dict:
        """One media file, with the hash of each chunk."""
        return self.request("GET", f"/collab/projects/{doc_id}/media/{hash}")

    def add_project_media(self, doc_id: str, **description) -> dict:
        """Describe a file of the project: hash, kind, size, chunk_size, chunks, fingerprint, name; a video's
        source_url too, where it was downloaded from (an older subtitld.cc leaves it out)."""
        return self.request("POST", f"/collab/projects/{doc_id}/media", json_body=description)

    def media_received(self, doc_id: str, hash: str, sender: str = "", device_name: str = "") -> None:
        """You received the file from ``sender`` (a handle)."""
        body = {"sender": sender, "device_name": device_name}
        self.request("POST", f"/collab/projects/{doc_id}/media/{hash}/received", json_body=body)

    def remove_member(self, doc_id: str, handle: str) -> None:
        """Stop sharing it with someone (the owner), or leave it (your own handle)."""
        self.request("DELETE", f"/collab/projects/{doc_id}/members/{handle.lstrip('@')}")

    # --- Signing out -------------------------------------------------------------------------------------

    def revoke(self) -> None:
        if self.token:
            self.request("POST", "/oauth/revoke", form={"token": self.token})
            self.token = None


def fingerprint(path, duration_ms: int | None = None) -> dict:
    """The lookup form of a local video: both hashes and the size (the file name stays here)."""
    hashed = hash_file(path)
    video = {"subtitld_hash": hashed["subtitld"], "size": hashed["size"]}
    if hashed.get("opensubtitles"):
        video["opensubtitles_hash"] = hashed["opensubtitles"]
    if duration_ms:
        video["duration_ms"] = duration_ms
    return video
