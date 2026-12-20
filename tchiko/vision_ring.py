"""2–5 FPS diff-gated desktop ring buffer captured with ``mss``.

Frames are downscaled and only published when a perceptual hash / pixel
diff says the desktop actually changed.
"""

from __future__ import annotations

import collections
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Deque, List, Optional, Tuple

_log = logging.getLogger("tchiko.vision_ring")

DEFAULT_FPS = 4.0
DEFAULT_MAX_WIDTH = 1280
DEFAULT_MAX_HEIGHT = 720
DEFAULT_RING = 8
HASH_SIZE = 16


@dataclass
class FrameSlot:
    ts: float
    width: int
    height: int
    rgb: bytes
    phash: int
    jpeg: Optional[bytes] = None


def _rgb_array(rgb: bytes, width: int, height: int):
    """Return an ``(H, W, 3)`` uint8 view when numpy is available and the buffer is complete."""
    if width <= 0 or height <= 0 or not rgb:
        return None
    try:
        import numpy as np  # type: ignore[import-not-found]
    except Exception:
        return None
    expected = int(width) * int(height) * 3
    if len(rgb) < expected:
        return None
    return np.frombuffer(rgb, dtype=np.uint8, count=expected).reshape((int(height), int(width), 3))


def _downsample_luma_py(rgb: bytes, width: int, height: int, size: int = HASH_SIZE) -> List[int]:
    out: List[int] = []
    for gy in range(size):
        y0 = int(gy * height / size)
        y1 = max(y0 + 1, int((gy + 1) * height / size))
        for gx in range(size):
            x0 = int(gx * width / size)
            x1 = max(x0 + 1, int((gx + 1) * width / size))
            total = 0
            count = 0
            for y in range(y0, min(y1, height)):
                row = y * width * 3
                for x in range(x0, min(x1, width)):
                    i = row + x * 3
                    if i + 2 >= len(rgb):
                        continue
                    r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
                    total += (r * 30 + g * 59 + b * 11) // 100
                    count += 1
            out.append(total // max(1, count))
    return out


def _downsample_luma(rgb: bytes, width: int, height: int, size: int = HASH_SIZE) -> List[int]:
    if width <= 0 or height <= 0 or not rgb:
        return [0] * (size * size)
    arr = _rgb_array(rgb, width, height)
    if arr is None:
        return _downsample_luma_py(rgb, width, height, size)
    luma = (
        arr[:, :, 0].astype("int32") * 30
        + arr[:, :, 1].astype("int32") * 59
        + arr[:, :, 2].astype("int32") * 11
    ) // 100
    out: List[int] = []
    for gy in range(size):
        y0 = int(gy * height / size)
        y1 = max(y0 + 1, int((gy + 1) * height / size))
        for gx in range(size):
            x0 = int(gx * width / size)
            x1 = max(x0 + 1, int((gx + 1) * width / size))
            cell = luma[y0 : min(y1, height), x0 : min(x1, width)]
            out.append(int(cell.sum()) // max(1, int(cell.size)))
    return out


def perceptual_hash(rgb: bytes, width: int, height: int) -> int:
    """Difference hash over downsampled luma, plus a coarse mean-luma nibble.

    Average-hash collapses on flat frames (every cell equals the mean). dHash
    compares neighbours so two solid colours still produce different hashes,
    and the mean nibble separates identical patterns at different brightness.
    """
    cells = _downsample_luma(rgb, width, height)
    if not cells:
        return 0
    bits = 0
    bit = 0
    size = HASH_SIZE
    for y in range(size):
        row = y * size
        for x in range(size - 1):
            if cells[row + x] > cells[row + x + 1]:
                bits |= 1 << bit
            bit += 1
    mean = sum(cells) // max(1, len(cells))
    bits |= (mean & 0xFF) << bit
    return bits


def hamming_distance(a: int, b: int) -> int:
    return int((a ^ b).bit_count())


def pixel_diff_ratio(a: bytes, b: bytes) -> float:
    """Mean absolute difference on the overlapping prefix, normalized 0..1."""
    n = min(len(a), len(b))
    if n <= 0:
        return 1.0
    # Sample every 24th byte to stay cheap without numpy.
    step = 24
    total = 0
    count = 0
    for i in range(0, n, step):
        total += abs(a[i] - b[i])
        count += 1
    return (total / max(1, count)) / 255.0


def frames_differ(
    prev: Optional[FrameSlot],
    rgb: bytes,
    width: int,
    height: int,
    *,
    hash_threshold: int = 6,
    pixel_threshold: float = 0.012,
) -> Tuple[bool, int]:
    ph = perceptual_hash(rgb, width, height)
    if prev is None:
        return True, ph
    if hamming_distance(prev.phash, ph) >= hash_threshold:
        return True, ph
    if pixel_diff_ratio(prev.rgb, rgb) >= pixel_threshold:
        return True, ph
    return False, ph


def downscale_rgb(rgb: bytes, width: int, height: int, max_w: int, max_h: int) -> Tuple[bytes, int, int]:
    if width <= max_w and height <= max_h:
        return rgb, width, height
    scale = min(max_w / float(width), max_h / float(height))
    nw = max(1, int(width * scale))
    nh = max(1, int(height * scale))
    arr = _rgb_array(rgb, width, height)
    if arr is not None:
        import numpy as np  # type: ignore[import-not-found]

        ys = np.minimum(height - 1, (np.arange(nh) * height) // nh)
        xs = np.minimum(width - 1, (np.arange(nw) * width) // nw)
        return arr[ys][:, xs].tobytes(), nw, nh
    out = bytearray(nw * nh * 3)
    for y in range(nh):
        sy = min(height - 1, int(y * height / nh))
        for x in range(nw):
            sx = min(width - 1, int(x * width / nw))
            si = (sy * width + sx) * 3
            di = (y * nw + x) * 3
            out[di : di + 3] = rgb[si : si + 3]
    return bytes(out), nw, nh


def rgb_to_jpeg(rgb: bytes, width: int, height: int, quality: int = 68) -> Optional[bytes]:
    """Encode an RGB frame as JPEG when Pillow is installed."""
    try:
        import io

        from PIL import Image  # type: ignore[import-not-found]

        img = Image.frombytes("RGB", (int(width), int(height)), rgb)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=int(quality), optimize=False)
        return buf.getvalue()
    except Exception:
        return None


def capturer_from_screen_stream(screen_stream: Any) -> Callable[[], Optional[Tuple[bytes, int, int]]]:
    """Build a ring capturer that reuses the live PipeWire JPEG buffer (fallback: mss)."""

    def _grab() -> Optional[Tuple[bytes, int, int]]:
        jpeg = None
        try:
            jpeg = screen_stream.get_latest_jpeg(wait_sec=0.2, max_age_sec=2.5)
        except Exception:
            jpeg = None
        if jpeg:
            try:
                import io

                from PIL import Image  # type: ignore[import-not-found]

                im = Image.open(io.BytesIO(jpeg)).convert("RGB")
                return downscale_rgb(im.tobytes(), im.width, im.height, DEFAULT_MAX_WIDTH, DEFAULT_MAX_HEIGHT)
            except Exception:
                pass
        return capture_mss_rgb()

    return _grab


def capture_mss_rgb(max_width: int = DEFAULT_MAX_WIDTH, max_height: int = DEFAULT_MAX_HEIGHT) -> Optional[Tuple[bytes, int, int]]:
    """Grab the primary monitor via mss and return downscaled RGB bytes."""
    try:
        import mss  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        grabber = getattr(mss, "MSS", None) or mss.mss
        with grabber() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            rgb = bytes(shot.rgb)
            return downscale_rgb(rgb, int(shot.width), int(shot.height), max_width, max_height)
    except Exception:
        return None


class DiffGatedRingBuffer:
    """Background 2–5 FPS capture loop that only stores changed frames."""

    def __init__(
        self,
        fps: float = DEFAULT_FPS,
        max_width: int = DEFAULT_MAX_WIDTH,
        max_height: int = DEFAULT_MAX_HEIGHT,
        maxlen: int = DEFAULT_RING,
        capturer: Optional[Callable[[], Optional[Tuple[bytes, int, int]]]] = None,
        on_frame: Optional[Callable[[FrameSlot], None]] = None,
    ) -> None:
        self.fps = max(2.0, min(5.0, float(fps)))
        self.max_width = int(max_width)
        self.max_height = int(max_height)
        self._ring: Deque[FrameSlot] = collections.deque(maxlen=max(2, int(maxlen)))
        self._capturer = capturer or (
            lambda: capture_mss_rgb(self.max_width, self.max_height)
        )
        self._on_frame = on_frame
        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self.pushed = 0
        self.skipped = 0

    @property
    def is_running(self) -> bool:
        return self._running

    def latest(self) -> Optional[FrameSlot]:
        with self._lock:
            return self._ring[-1] if self._ring else None

    def set_capturer(self, capturer: Callable[[], Optional[Tuple[bytes, int, int]]]) -> None:
        """Swap the capture backend (e.g. PipeWire stream instead of mss)."""
        with self._lock:
            self._capturer = capturer

    def snapshot(self) -> List[FrameSlot]:
        with self._lock:
            return list(self._ring)

    def push_rgb(self, rgb: bytes, width: int, height: int, jpeg: Optional[bytes] = None) -> Optional[FrameSlot]:
        """Diff-gate one RGB frame; return the slot when it was stored."""
        rgb_s, w, h = downscale_rgb(rgb, width, height, self.max_width, self.max_height)
        with self._lock:
            prev = self._ring[-1] if self._ring else None
        changed, ph = frames_differ(prev, rgb_s, w, h)
        if not changed:
            self.skipped += 1
            return None
        slot = FrameSlot(
            ts=time.monotonic(),
            width=w,
            height=h,
            rgb=rgb_s,
            phash=ph,
            jpeg=jpeg if jpeg is not None else rgb_to_jpeg(rgb_s, w, h),
        )
        with self._lock:
            self._ring.append(slot)
        self.pushed += 1
        if self._on_frame is not None:
            try:
                self._on_frame(slot)
            except Exception:
                _log.debug("vision ring frame callback failed", exc_info=True)
        return slot

    def start(self) -> bool:
        if self._running:
            return True
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="tchiko-vision-ring")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        th = self._thread
        self._thread = None
        if th is not None and th.is_alive():
            th.join(timeout=1.0)

    def _loop(self) -> None:
        interval = 1.0 / self.fps
        while self._running:
            t0 = time.monotonic()
            grabbed = None
            try:
                grabbed = self._capturer()
            except Exception:
                grabbed = None
            if grabbed is not None:
                rgb, w, h = grabbed
                self.push_rgb(rgb, w, h)
            elapsed = time.monotonic() - t0
            time.sleep(max(0.01, interval - elapsed))
