"""A file's own sound, for the sound engine to play until it has the file's
sound extracted (VIDEO_ENGINE_PLAN.md, M3).

The sound engine plays the video's sound from a file FFmpeg extracts when
the video is opened (interface.playercontrols), which for a film takes
tens of seconds. QMediaPlayer played the file's sound itself meanwhile.
The video engine has no sound of its own: `Source` reads the file's sound
through the engine's library (library.Sound), from any sample on, and the
sound engine plays it as it plays any other clip (audioengine.Clip reads
an AudioSource's `read_frames`; this has the same). So the sound engine
is the clock from the first moment, and the picture follows it as ever.

Its samples are laid as the extracted sound's are (from the sound's own
first sample, at the engine's rate, one channel or two as the file has,
more mixed down to two), so nothing moves when the one takes over from
the other.
"""

import ctypes
import threading
from pathlib import Path

import numpy as np

from subtitld.modules.video_engine import library


class Source:
    """What audioengine.Clip asks of an AudioSource, read from the file itself."""

    def __init__(self, path, samplerate, length=0.0):
        """Raises library.NoSound for a file with none, RuntimeError for
        one that cannot be read. `length`, in seconds, stands in where the
        file does not say its own."""
        self._sound = library.Sound(path, samplerate)
        self._lock = threading.Lock()
        self.filepath = Path(path)
        self.samplerate = int(samplerate)
        self.channels = 2
        self.frames = self._sound.frames or int(max(0.0, float(length or 0.0)) * self.samplerate)

    def read_frames(self, start_frame, num_frames):
        """`num_frames` samples from `start_frame` on, two channels, as
        float32: silence where the file has none, or once this is closed."""
        count = max(0, int(num_frames))
        data = np.zeros((count, 2), dtype=np.float32)
        if count:
            # One reader at a time (a clip reads ahead on a thread of its
            # own), and none while it is closed.
            with self._lock:
                if self._sound is not None:
                    self._sound.read(max(0, int(start_frame)), count, data.ctypes.data_as(ctypes.c_void_p))
        return data

    def close(self):
        with self._lock:
            sound, self._sound = self._sound, None
        if sound is not None:
            sound.close()
