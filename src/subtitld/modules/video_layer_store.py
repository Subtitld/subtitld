"""Video layers' renders on disk (VIDEO_LAYERS_PLAN.md, Patch store). Qt-free.

One SQLite file per media file, named by its content fingerprint
(video_layers.media_fingerprint), in the user data folder: a render can take
minutes of an add-on's work, so it is **never evicted on its own**. The
Video layers panel shows the size and clears it.

A render is a layer's patches, one per frame it changes: the rectangle of
the frame it covers, in the media's pixels, and an image of it with alpha
(PNG or WebP bytes, as an add-on wrote them; Subtitld decodes them where it
draws them). An image two frames share is kept once, by the hash of its
bytes. A frame with no patch is one the layer leaves as it is.

    renders (key, effect, state, fps, width, height, first, end, made_at)
    frames  (render, frame, x, y, w, h, image)
    images  (hash, codec, data, size)

A render is 'making' while it is being written and 'ready' once it is
whole; while it is being made, the preview draws the frames of it that are
finished (video_layer_render.frame_made). One left 'making' (the app quit)
is not drawn, is made again, and goes after a day (LEFT_SECONDS). WAL mode, so reading never waits for writing; a
connection per thread. A file that cannot be read, or one from another
layout, is started over: renders can be made again.
"""

import hashlib
import logging
import os
import sqlite3
import threading
import time

from subtitld.modules import session

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS renders (
    key TEXT PRIMARY KEY, effect TEXT NOT NULL, state TEXT NOT NULL,
    fps REAL NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
    first INTEGER NOT NULL, "end" INTEGER NOT NULL, made_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS frames (
    render TEXT NOT NULL, frame INTEGER NOT NULL,
    x INTEGER NOT NULL, y INTEGER NOT NULL, w INTEGER NOT NULL, h INTEGER NOT NULL,
    image TEXT NOT NULL, PRIMARY KEY (render, frame));
CREATE TABLE IF NOT EXISTS images (
    hash TEXT PRIMARY KEY, codec TEXT NOT NULL, data BLOB NOT NULL, size INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS frames_image ON frames (image);
CREATE TABLE IF NOT EXISTS layers (
    cue TEXT PRIMARY KEY, key TEXT NOT NULL);
"""
MAKING, READY = 'making', 'ready'
LEFT_SECONDS = 24 * 3600     # a render 'making' for longer was left by an app that quit
CODECS = ('png', 'webp')


def folder():
    return os.path.join(str(session.PATH_SUBTITLD_USER_DATA), 'video_layers')


class Store:
    """The renders of one media file."""

    def __init__(self, path):
        self.path = str(path)
        self.local = threading.local()
        self.lock = threading.Lock()
        self.connections = []
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        try:
            self._check()
        except sqlite3.DatabaseError as error:
            log.warning('video layers: %s could not be read (%s); started over', self.path, error)
            self.close()
            for suffix in ('', '-wal', '-shm'):
                try:
                    os.remove(self.path + suffix)
                except OSError:
                    pass
            self._check()

    def _check(self):
        db = self._db()
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0, SCHEMA_VERSION):
            raise sqlite3.DatabaseError(f'layout {version}')
        db.executescript(SCHEMA)
        db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        db.commit()
        left = db.execute('SELECT key FROM renders WHERE state = ? AND made_at < ?',
                          (MAKING, time.time() - LEFT_SECONDS)).fetchall()
        for row in left:
            self.discard(row[0])

    def _db(self):
        db = getattr(self.local, 'db', None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            db.execute('PRAGMA journal_mode = WAL')
            db.execute('PRAGMA synchronous = NORMAL')
            self.local.db = db
            with self.lock:
                self.connections.append(db)
        return db

    def close(self):
        with self.lock:
            for db in self.connections:
                try:
                    db.close()
                except sqlite3.Error:
                    pass
            self.connections = []
        self.local = threading.local()

    # ------------------------------------------------------------- writing
    def begin(self, key, effect, fps, width, height, first, end):
        """A render of `key` being made: any earlier one of it is dropped."""
        db = self._db()
        with db:
            self._drop(db, key)
            db.execute('INSERT INTO renders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (key, str(effect or ''), MAKING, float(fps), int(width), int(height), int(first), int(end),
                        time.time()))

    def add(self, key, frame, rect, data, codec='png'):
        """A frame's patch: `rect` (x, y, w, h) of the media's frame it covers
        and the image's bytes."""
        if codec not in CODECS:
            raise ValueError(f'a patch is {", ".join(CODECS)}, not {codec!r}')
        x, y, w, h = (int(value) for value in rect)
        if w <= 0 or h <= 0:
            raise ValueError('a patch covers some of the frame')
        data = bytes(data)
        digest = hashlib.sha256(data).hexdigest()[:40]
        db = self._db()
        with db:
            db.execute('INSERT OR IGNORE INTO images VALUES (?, ?, ?, ?)', (digest, codec, data, len(data)))
            db.execute('INSERT OR REPLACE INTO frames VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (key, int(frame), x, y, w, h, digest))

    def remove(self, key, frame):
        """Take a frame's patch out of a render."""
        db = self._db()
        with db:
            db.execute('DELETE FROM frames WHERE render = ? AND frame = ?', (key, int(frame)))

    def finish(self, key, cue=None):
        """The render is whole: it is drawn from now on. `cue`, the id of the
        video layer it was made for, remembers it as that layer's latest."""
        db = self._db()
        with db:
            db.execute('UPDATE renders SET state = ?, made_at = ? WHERE key = ?', (READY, time.time(), key))
            if cue:
                db.execute('INSERT OR REPLACE INTO layers VALUES (?, ?)', (str(cue), key))

    def latest(self, cue):
        """The key of the render last made for the video layer with id
        `cue`, while it is still kept; None otherwise."""
        row = self._db().execute('SELECT l.key FROM layers l JOIN renders r ON r.key = l.key '
                                 'WHERE l.cue = ? AND r.state = ?', (str(cue), READY)).fetchone()
        return row[0] if row else None

    def discard(self, key):
        db = self._db()
        with db:
            self._drop(db, key)

    @staticmethod
    def _drop(db, key):
        db.execute('DELETE FROM frames WHERE render = ?', (key,))
        db.execute('DELETE FROM renders WHERE key = ?', (key,))
        db.execute('DELETE FROM layers WHERE key = ?', (key,))
        db.execute('DELETE FROM images WHERE hash NOT IN (SELECT image FROM frames)')

    # ------------------------------------------------------------- reading
    def render(self, key):
        """{'key', 'effect', 'state', 'fps', 'width', 'height', 'first', 'end',
        'made_at'} of a render, or None."""
        row = self._db().execute('SELECT key, effect, state, fps, width, height, first, "end", made_at '
                                 'FROM renders WHERE key = ?', (key,)).fetchone()
        if row is None:
            return None
        return dict(zip(('key', 'effect', 'state', 'fps', 'width', 'height', 'first', 'end', 'made_at'), row))

    def ready(self, key):
        found = self.render(key)
        return found is not None and found['state'] == READY

    def patch(self, key, frame):
        """(x, y, w, h, codec, data) of a frame's patch, or None when the
        layer leaves that frame as it is."""
        row = self._db().execute('SELECT f.x, f.y, f.w, f.h, i.codec, i.data FROM frames f '
                                 'JOIN images i ON i.hash = f.image WHERE f.render = ? AND f.frame = ?',
                                 (key, int(frame))).fetchone()
        return None if row is None else (row[0], row[1], row[2], row[3], row[4], bytes(row[5]))

    def frames(self, key):
        """The frames a render has a patch for, in order."""
        return [row[0] for row in self._db().execute('SELECT frame FROM frames WHERE render = ? ORDER BY frame',
                                                     (key,))]

    def keys(self, state=None):
        query, args = 'SELECT key FROM renders', ()
        if state:
            query, args = query + ' WHERE state = ?', (state,)
        return [row[0] for row in self._db().execute(query, args)]

    def size(self):
        """The bytes the file takes on disk."""
        total = 0
        for suffix in ('', '-wal'):
            try:
                total += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        return total

    def clear(self, keep=()):
        """Every render but those in `keep`, gone, and the file made small."""
        keep = set(keep)
        db = self._db()
        with db:
            for key in self.keys():
                if key not in keep:
                    self._drop(db, key)
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        db.execute('VACUUM')


_stores = {}
_stores_lock = threading.Lock()


def for_media(fingerprint):
    """The store of the media with this fingerprint (opened once), or None
    for media with none (it cannot be read)."""
    if not fingerprint:
        return None
    path = os.path.join(folder(), f'{fingerprint}.sqlite')
    with _stores_lock:
        store = _stores.get(path)
        if store is None:
            store = _stores[path] = Store(path)
        return store


def close_all():
    with _stores_lock:
        for store in _stores.values():
            store.close()
        _stores.clear()


def total_size():
    """The bytes every media's renders take."""
    total = 0
    try:
        names = os.listdir(folder())
    except OSError:
        return 0
    for name in names:
        try:
            total += os.path.getsize(os.path.join(folder(), name))
        except OSError:
            pass
    return total
