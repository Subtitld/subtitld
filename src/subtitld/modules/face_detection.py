"""Face detection on video frames, with OpenCV's YuNet.

The model ships in ``subtitld/models``. OpenCV runs it (``cv2.FaceDetectorYN``,
in plain opencv-python), so the Speakers panel needs nothing beyond the OpenCV
it already reads the video with.

YuNet replaced MediaPipe's BlazeFace (full-range). On frames from
films, talks and news footage it found faces in wide and group shots BlazeFace
missed, and at MIN_CONFIDENCE none of the faces it returned first was something
else; BlazeFace, at its 0.5, took a lavender field, a gloved hand and a cartoon
character's crotch for faces.
"""
import logging
import pathlib

import numpy as np
try:
    import cv2
except Exception:  # optional: not packaged on some platforms (e.g. Haiku)
    cv2 = None

log = logging.getLogger(__name__)

MODEL_PATH = pathlib.Path(__file__).parent.parent / 'models' / 'face_detection_yunet_2023mar.onnx'
# YuNet scores real faces 0.85 and up; what it mistook for faces (flowers,
# hands, a knee) stayed under 0.75.
MIN_CONFIDENCE = 0.8
# Larger frames are scaled down to this many pixels on their longer side first:
# the same faces, in half the time on 4K.
MAX_SIDE = 1280
# YuNet was trained on faces up to about 300 pixels and misses one that fills
# most of the frame (a close-up); a frame with no face is looked at again this
# small, which brings such a face back into that range.
CLOSE_UP_SIDE = 320

# Why detection cannot run here, once a first attempt has found out.
_unavailable = None


class Unavailable(Exception):
    """Face detection cannot run here; the message says why."""


class FaceDetector:
    """Finds faces in RGB frames. Raises Unavailable when it cannot run."""

    def __init__(self):
        global _unavailable
        if _unavailable is None:
            try:
                self._detector = self._open()
                # OpenCV before 4.8 loads this model but fails on its first
                # frame. Find out now.
                try:
                    self._detect(np.zeros((64, 64, 3), np.uint8), MAX_SIDE)
                except cv2.error:
                    raise Unavailable(f'OpenCV {cv2.__version__} cannot run the face model; 4.8 or newer is needed')
                return
            except Unavailable as e:
                _unavailable = str(e)
            except Exception as e:
                _unavailable = f'OpenCV could not start the face model ({e})'
            log.warning('Face detection is unavailable: %s', _unavailable)
        raise Unavailable(_unavailable)

    @staticmethod
    def _open():
        if cv2 is None or not hasattr(cv2, 'FaceDetectorYN'):
            raise Unavailable('OpenCV is not installed on this platform')
        try:
            model = MODEL_PATH.read_bytes()
        except OSError as e:
            raise Unavailable(f'its model is missing ({e})')
        # The bytes rather than the path: the file is read here, so a
        # non-ASCII install path never reaches OpenCV's C++ loader. OpenCV 5
        # warns that its new engine ignores the CPU target it is given; it
        # runs on the CPU all the same. (Some OpenCV 4 builds lack the logging
        # module; they do not warn either.)
        logging_ = getattr(getattr(cv2, 'utils', None), 'logging', None)
        level = logging_.getLogLevel() if logging_ else None
        if logging_:
            logging_.setLogLevel(logging_.LOG_LEVEL_ERROR)
        settings = dict(input_size=(320, 320), score_threshold=MIN_CONFIDENCE, nms_threshold=0.3, top_k=5000)
        try:
            return cv2.FaceDetectorYN.create(
                framework='onnx', bufferModel=np.frombuffer(model, np.uint8),
                bufferConfig=np.array([], np.uint8), **settings)
        except TypeError:
            # OpenCV 4.8 reads the model from a path only: a distribution's
            # own build, on a system where paths are UTF-8. Windows builds
            # bundle a newer one.
            return cv2.FaceDetectorYN.create(str(MODEL_PATH), '', **settings)
        finally:
            if logging_:
                logging_.setLogLevel(level)

    def detect(self, rgb):
        """Faces in an RGB uint8 frame, most confident first, as (x1, y1, x2, y2)
        pixel corners clamped to the frame."""
        bgr = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2BGR)
        return self._detect(bgr, MAX_SIDE) or self._detect(bgr, CLOSE_UP_SIDE)

    def _detect(self, bgr, max_side):
        h, w = bgr.shape[:2]
        scale = min(1.0, max_side / max(h, w))
        if scale < 1:
            bgr = cv2.resize(bgr, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
        self._detector.setInputSize((bgr.shape[1], bgr.shape[0]))
        _, faces = self._detector.detect(bgr)
        if faces is None:
            return []
        # Each row: box (x, y, width, height), five landmarks, then the score.
        found = sorted(faces, key=lambda f: f[14], reverse=True)
        return [(max(0, int(x / scale)), max(0, int(y / scale)),
                 min(w, int((x + bw) / scale)), min(h, int((y + bh) / scale)))
                for x, y, bw, bh in (f[:4] for f in found)]

    def close(self):
        self._detector = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
