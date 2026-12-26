"""How late the GUI thread runs while a video plays (VIDEO_ENGINE_PLAN.md, M0).

    python gui_late.py MODE VIDEO [LIBRARY] [SECONDS]

In a real window, 1280 × 720, for SECONDS (12):

- `idle`: nothing plays (the floor);
- `qt`: QMediaPlayer into a QGraphicsVideoItem, as the app plays now;
- `engine`: the decoder prototype. A Python thread asks it for the frames
  ahead and lays a see-through picture over each (the compositor's part);
  a timer on the GUI thread paints the one that is due.

A 5 ms timer measures the lateness, as PERFORMANCE.md did: how long after
its time each tick came. Prints one line of JSON.
"""

import collections
import json
import sys
import threading
import time

import numpy
from PySide6.QtCore import QPointF, QSizeF, Qt, QTimer, QUrl
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView, QWidget

W, H = 1280, 720


class Lateness:
    def __init__(self):
        self.late = []
        self.timer = QTimer()
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(5)
        self.timer.timeout.connect(self.tick)
        self.last = None

    def start(self):
        self.last = time.perf_counter()
        self.timer.start()

    def tick(self):
        now = time.perf_counter()
        self.late.append(max(0.0, (now - self.last) * 1000 - 5))
        self.last = now

    def result(self):
        values = sorted(self.late)
        pick = lambda q: round(values[min(len(values) - 1, int(len(values) * q))], 2)
        return {'ticks': len(values), 'p50': pick(0.5), 'p95': pick(0.95), 'p99': pick(0.99), 'max': round(values[-1], 2)}


class EngineView(QWidget):
    def __init__(self, library, path):
        super().__init__()
        import sv
        self.lib = sv.load(library)
        self.sv = sv
        self.path = path
        self.resize(W, H)
        self.image = None
        self.array = None
        self.shown = self.not_ready = self.painted = 0
        self.last_index = None
        self.queue = collections.OrderedDict()      # frame index -> composed array
        self.lock = threading.Lock()
        self.began = None
        self.stop = False
        self.decoder = None
        self.rate = 25.0

    def start(self):
        ratio = self.devicePixelRatioF()
        self.size_px = (int(round(self.width() * ratio)), int(round(self.height() * ratio)))
        self.decoder = self.sv.Decoder(self.lib, self.path, size=self.size_px)
        self.rate = self.decoder.rate
        self.first = int(2.0 * self.rate)
        self.decoder.frame_at((self.first + 0.5) / self.rate)
        # A see-through picture a quarter of the frame, as a layer's patch.
        w, h = self.size_px[0] // 2, self.size_px[1] // 2
        self.patch = numpy.zeros((h, w, 4), numpy.uint8)
        self.patch[:, :, 2] = 90
        self.patch[:, :, 3] = 128
        self.began = time.perf_counter() + 0.4
        threading.Thread(target=self.compose, daemon=True).start()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(4)
        self.timer.timeout.connect(self.present)
        self.timer.start()

    def due(self):
        return self.first + int(max(0.0, time.perf_counter() - self.began) * self.rate)

    def compose(self):
        """Whole frames, a few ahead of the one due: off the GUI thread."""
        w, h = self.size_px
        while not self.stop:
            index = self.due()
            with self.lock:
                wanted = next((k for k in range(index, index + 4) if k not in self.queue), None)
            if wanted is None:
                time.sleep(0.002)
                continue
            target = numpy.empty((h, w, 4), numpy.uint8)
            image, _at = self.decoder.frame_at((wanted + 0.5) / self.rate, wait_ms=200, into=target)
            if image is None:
                continue
            self.lib.sv_blend(target.ctypes.data, w, h, target.strides[0], self.patch.ctypes.data,
                              self.patch.shape[1], self.patch.shape[0], self.patch.strides[0], w // 4, h // 4)
            with self.lock:
                self.queue[wanted] = target
                while len(self.queue) > 8:
                    self.queue.popitem(last=False)

    def present(self):
        if time.perf_counter() < self.began:
            return
        index = self.due()
        if index == self.last_index:
            return
        with self.lock:
            array = self.queue.get(index)
        if array is None:
            self.not_ready += 1
            self.last_index = index
            return
        self.last_index = index
        self.array = array
        self.image = QImage(array.data, array.shape[1], array.shape[0], array.strides[0], QImage.Format_RGB32)
        self.image.setDevicePixelRatio(self.devicePixelRatioF())
        self.shown += 1
        self.update()

    def paintEvent(self, _event):
        if self.image is not None:
            painter = QPainter(self)
            painter.drawImage(QPointF(0, 0), self.image)
            painter.end()
            self.painted += 1

    def result(self):
        self.stop = True
        return {'shown': self.shown, 'not_ready': self.not_ready, 'painted': self.painted,
                'rate': round(self.rate, 3), 'pixels': list(self.size_px), 'stats': self.decoder.stats()}


class QtView(QGraphicsView):
    def __init__(self, path):
        super().__init__()
        from PySide6.QtMultimedia import QMediaPlayer
        from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
        self.resize(W, H)
        self.setScene(QGraphicsScene(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.item = QGraphicsVideoItem()
        self.item.setSize(QSizeF(W, H))
        self.scene().addItem(self.item)
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.item)
        self.frames = 0
        self.item.videoSink().videoFrameChanged.connect(self.count)
        self.player.setSource(QUrl.fromLocalFile(path))

    def count(self, frame):
        if frame.isValid():
            self.frames += 1

    def start(self):
        self.player.setPosition(2000)
        self.player.play()

    def result(self):
        self.player.pause()
        return {'shown': self.frames}


def main():
    mode, path = sys.argv[1], sys.argv[2]
    library = sys.argv[3] if len(sys.argv) > 3 else None
    seconds = float(sys.argv[4]) if len(sys.argv) > 4 else 12.0
    app = QApplication(sys.argv[:1])
    if mode == 'engine':
        view = EngineView(library, path)
    elif mode == 'qt':
        view = QtView(path)
    else:
        view = QWidget()
        view.resize(W, H)
    view.setWindowTitle(f'video engine spike: {mode}')
    view.show()
    meter = Lateness()
    out = {'mode': mode, 'video': path.rsplit('/', 1)[-1], 'platform': app.platformName()}

    def begin():
        if hasattr(view, 'start'):
            view.start()
        QTimer.singleShot(1500, meter.start)        # once it is playing
        QTimer.singleShot(int(1500 + seconds * 1000), finish)

    def finish():
        out['late_ms'] = meter.result()
        if hasattr(view, 'result'):
            out.update(view.result())
        print(json.dumps(out), flush=True)
        app.quit()

    QTimer.singleShot(800, begin)
    app.exec()


if __name__ == '__main__':
    main()
