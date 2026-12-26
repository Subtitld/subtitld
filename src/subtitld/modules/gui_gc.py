"""Python's cyclic garbage collection, on the GUI thread only.

Python collects on whichever thread happens to make the object that sets it
off, and collecting deletes what it finds there and then. A widget or a timer
deleted off the GUI thread crashes Qt: the spell checker's thread, which makes
some hundred thousand objects as it reads a dictionary, took Subtitld down
that way, and any other thread could.

So once the application is there, automatic collection is off, and a timer on
the GUI thread collects when there is enough to. Objects no cycle holds are
freed at once as ever, on the thread that lets go of them.
"""
import gc
import sys
import time

INTERVAL = 30           # ms between looks: little to collect at a time, and a look costs next to nothing
MIDDLE_EVERY = 10       # young collections to one of the middle generation, as Python's own threshold
FULL_EVERY = 60.0       # s between full collections, at least...
FULL_SHARE = 1000       # ...and this many times what the last one took

_timer = None
_held = False
_young = 0              # young collections since the last full one
_full_at = 0.0
_full_took = 0.0


def install():
    """Collect on this thread from now on, when it is the GUI's; asked again,
    nothing. False when there is no Qt application, and collection stays
    Python's, or this is not its thread."""
    global _timer, _full_at
    core = sys.modules.get('PySide6.QtCore')
    app = core.QCoreApplication.instance() if core is not None else None
    if app is None or core.QThread.currentThread() != app.thread():
        return False
    if _timer is None:
        _timer = core.QTimer()
        _timer.setInterval(INTERVAL)
        _timer.timeout.connect(look)
        _timer.start()
        _full_at = time.monotonic()
        gc.disable()
    return True


def hold(held):
    """No collecting while `held`: it stops every thread for as long as it
    takes, which a sound playing does not have (modules.audioengine)."""
    global _held
    _held = held


def look():
    """Collect, if there is enough to: the young objects, now and then the
    middle generation, seldom everything. For the timer, and for a program
    without an event loop to run it (the command line)."""
    global _young, _full_at, _full_took
    if _held or _timer is None:
        return
    if gc.isenabled():      # the sound engine puts back what it found
        gc.disable()
    if gc.get_count()[0] <= gc.get_threshold()[0]:
        return
    _young += 1
    begun = time.monotonic()
    if _young >= MIDDLE_EVERY and begun - _full_at > max(FULL_EVERY, FULL_SHARE * _full_took):
        gc.collect()
        _young, _full_at = 0, time.monotonic()
        _full_took = _full_at - begun
    else:
        gc.collect(1 if _young % MIDDLE_EVERY == 0 else 0)
