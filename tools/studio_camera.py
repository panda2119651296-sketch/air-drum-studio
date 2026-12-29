"""Local webcam tracking of a coloured marker fitted near the stick tip."""

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path
import sys
from threading import Event, Lock, Thread
import time


ZONE_NOTES = (49, 45, 46, 42, 38, 36)
DEFAULT_AREA = (.13, .16, .87, .84)
MARKER_COLOURS = {
    "荧光绿": (35, 89),
    "橙色": (5, 23),
    "玫红色": (140, 176),
}
MAX_MARKER_AGE_SEC = .115
PREVIEW_SIZE = (520, 390)


def camera_dependencies():
    folder = Path(__file__).with_name("_camera_deps")
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    import cv2
    import numpy as np
    return cv2, np


def marker_position(cv2, np, bgr, hue, previous=None):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (hue[0], 115, 108), (hue[1], 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _, stats, centers = cv2.connectedComponentsWithStats(mask, connectivity=8)
    height, width = mask.shape
    candidates = []
    for index in range(1, count):
        _, _, w, h, area = stats[index]
        if not max(25, width * height * .00010) <= area <= width * height * .055:
            continue
        if not (w and h) or not .27 <= w / h <= 3.7 or area / (w * h) < .33:
            continue
        x, y = (float(centers[index][0]) / width, float(centers[index][1]) / height)
        distance = math.hypot(x - previous[0], y - previous[1]) if previous else 0
        score = float(area) / (1 + 4.0 * distance)
        candidates.append((score, x, y))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    score, x, y = candidates[0]
    if len(candidates) > 1 and candidates[1][0] >= score * .82:
        _, other_x, other_y = candidates[1]
        if math.hypot(x - other_x, y - other_y) > .08:
            return None
    return x, y


def zone_note(position, area=DEFAULT_AREA):
    if position is None:
        return None
    x, y = position
    left, top, right, bottom = area
    if not (left <= x < right and top <= y < bottom):
        return None
    col = min(2, int((x - left) * 3 / (right - left)))
    row = min(1, int((y - top) * 2 / (bottom - top)))
    return ZONE_NOTES[row * 3 + col]


def recorded_target(observations, hit_time, area):
    for arrived, marker in reversed(observations):
        if arrived > hit_time:
            continue
        if hit_time - arrived <= MAX_MARKER_AGE_SEC:
            return zone_note(marker, area)
        break
    return None


@dataclass(frozen=True)
class Preview:
    image: bytes
    marker: tuple | None
    fps: float


class Camera:
    def __init__(self, device_index=0, colour="荧光绿"):
        self.device_index = device_index
        self.colour = colour
        self.preview = None
        self.error = None
        self.stop = Event()
        self.observations = deque(maxlen=12)
        self.lock = Lock()
        self.thread = Thread(target=self._run, name="drum-webcam", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()

    def set_colour(self, name):
        with self.lock:
            self.colour = name
            self.observations.clear()

    def latest_target(self, area):
        return self.target_at(time.perf_counter(), area)

    def target_at(self, hit_time, area):
        with self.lock:
            return recorded_target(self.observations, hit_time, area)

    def _run(self):
        capture = None
        try:
            cv2, np = camera_dependencies()
            cv2.setNumThreads(1)
            for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
                if self.stop.is_set():
                    return
                capture = cv2.VideoCapture(self.device_index, backend)
                if capture.isOpened():
                    break
                capture.release()
                capture = None
            if capture is None:
                raise RuntimeError("打不开摄像头。请检查相机权限或关闭正在占用它的应用。")
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            capture.set(cv2.CAP_PROP_FPS, 30)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            previous = None
            previous_colour = None
            rates = deque(maxlen=18)
            next_preview = 0.0
            misses = 0
            while not self.stop.is_set():
                ok, bgr = capture.read()
                now = time.perf_counter()
                if not ok or bgr is None:
                    misses += 1
                    if misses >= 20:
                        raise RuntimeError("摄像头停止返回画面")
                    self.stop.wait(.035)
                    continue
                misses = 0
                color = self.colour
                if color != previous_colour:
                    previous = None
                    previous_colour = color
                bgr = cv2.flip(bgr, 1)
                marker = marker_position(cv2, np, bgr, MARKER_COLOURS[color], previous)
                previous = marker
                with self.lock:
                    if self.colour == color and not self.stop.is_set():
                        self.observations.append((now, marker))
                rates.append(now)
                if now >= next_preview:
                    image = cv2.resize(bgr, PREVIEW_SIZE, interpolation=cv2.INTER_AREA)
                    ok, data = cv2.imencode(".ppm", image)
                    if ok:
                        fps = (len(rates) - 1) / max(.001, now - rates[0])
                        self.preview = Preview(data.tobytes(), marker, fps)
                    next_preview = now + .065
        except (ImportError, OSError) as exc:
            self.error = f"摄像头组件不可用。请安装 requirements-camera.txt。{exc}"
        except Exception as exc:
            self.error = str(exc)
        finally:
            if capture is not None:
                capture.release()
