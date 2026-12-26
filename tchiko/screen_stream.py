"""Continuous Live PipeWire Screen Stream for Tchiko (`tchiko/screen_stream.py`).

Replaces per-step screenshot popups with a persistent `org.freedesktop.portal.ScreenCast`
session piped directly into GStreamer (`Gst-1.0` + `pipewiresrc` -> `jpegenc` -> `appsink`):

- **One-time permission via `restore_token`**: GNOME asks to share the screen once and
  persists the token in `config/screencast_token.txt` (mode `0600`) so future sessions
  reconnect silently with zero popups or flashes.
- **Zero-disk rolling JPEG buffer**: Latest 960px-wide JPEG frame is always ready in RAM
  in `<1ms` when the vision agent needs a frame.
- **Live Frame-Diff Settle Detector (`wait_for_change` / `wait_for_settle`)**: Detects
  when a UI animation finishes or a new window opens instead of using blind `sleep()` calls.
"""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Tuple

from .config_manager import PROJECT_ROOT

_log = logging.getLogger("tchiko.screen_stream")

RESTORE_TOKEN_PATH = PROJECT_ROOT / "config" / "screencast_token.txt"


@contextmanager
def portal_response(bus: Any, path: str, callback: Callable) -> Iterator[Callable]:
    """Deliver portal replies on this worker, never dispatch GTK's default context."""
    from gi.repository import Gio, GLib

    ctx = GLib.MainContext.new()

    def wait(done: threading.Event, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not done.is_set() and time.monotonic() < deadline:
            ctx.iteration(False)
            done.wait(min(0.02, max(0.0, deadline - time.monotonic())))

    # GDBus records the calling thread's default context at subscription time.
    ctx.push_thread_default()
    try:
        sub = bus.signal_subscribe(
            "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
            path, None, Gio.DBusSignalFlags.NO_MATCH_RULE, callback, None,
        )
        try:
            yield wait
        finally:
            bus.signal_unsubscribe(sub)
    finally:
        ctx.pop_thread_default()


def compute_frame_diff(jpg_a: bytes, jpg_b: bytes) -> float:
    """Return normalized mean absolute luminance difference (0.0..1.0) between two JPEG frames."""
    if not jpg_a or not jpg_b:
        return 1.0
    if jpg_a == jpg_b:
        return 0.0
    try:
        from PIL import Image, ImageChops, ImageStat

        im_a = Image.open(io.BytesIO(jpg_a)).convert("L").resize((96, 54))
        im_b = Image.open(io.BytesIO(jpg_b)).convert("L").resize((96, 54))
        diff = ImageChops.difference(im_a, im_b)
        mean = ImageStat.Stat(diff).mean[0]
        return min(1.0, mean / 255.0)
    except Exception:
        return 0.5


class LiveScreenStream:
    """Persistent PipeWire ScreenCast + GStreamer live frame stream with frame-diff helpers."""

    def __init__(
        self,
        max_width: int = 960,
        jpeg_quality: int = 72,
        token_path: Path = RESTORE_TOKEN_PATH,
        on_state_change: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        self.max_width = int(max_width)
        self.jpeg_quality = int(jpeg_quality)
        self.token_path = token_path
        self.on_state_change = on_state_change

        self._lock = threading.Lock()
        self._running = False
        self._latest_jpeg: Optional[bytes] = None
        self._latest_ts: float = 0.0
        self._frame_event = threading.Event()
        self._pipeline: Any = None
        self._pw_fd: Optional[int] = None
        self._session_handle: str = ""
        self._bus: Any = None
        self._start_lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def frame_age_ms(self) -> Optional[float]:
        """Milliseconds since the last live JPEG frame arrived, or None if no frame yet."""
        with self._lock:
            ts = self._latest_ts
        if ts <= 0.0:
            return None
        return max(0.0, (time.monotonic() - ts) * 1000.0)

    def _emit_state(self, active: bool, detail: str) -> None:
        try:
            from .live_monitor import record_live_step

            record_live_step("SCREEN", detail or ("Screen stream on" if active else "Screen stream off"))
        except Exception:
            pass
        if self.on_state_change is not None:
            try:
                self.on_state_change(active, detail)
            except Exception:
                pass

    def _load_token(self) -> str:
        try:
            if self.token_path.exists():
                return self.token_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
        return ""

    def _save_token(self, token: str) -> None:
        if not token:
            return
        try:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(token.strip(), encoding="utf-8")
            os.chmod(self.token_path, 0o600)
        except OSError:
            pass

    def start(self, timeout_sec: float = 20.0) -> Tuple[bool, str]:
        """Open a persistent XDG ScreenCast PipeWire stream and start GStreamer capture."""
        with self._start_lock:
            return self._start_locked(timeout_sec)

    def _start_locked(self, timeout_sec: float) -> Tuple[bool, str]:
        if self._running:
            return True, "Live PipeWire stream already active"

        try:
            import gi

            gi.require_version("Gio", "2.0")
            gi.require_version("Gst", "1.0")
            from gi.repository import Gio, GLib, Gst
        except Exception as exc:
            return False, f"GStreamer/Gio unavailable: {exc}"

        Gst.init(None)
        if Gst.ElementFactory.find("pipewiresrc") is None:
            return False, "GStreamer pipewiresrc plugin not installed"

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            self._bus = bus
            sender = bus.get_unique_name().lstrip(":").replace(".", "_")

            def _portal_call(method: str, sig: str, args_tuple: tuple, tok: str) -> Tuple[int, dict]:
                req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{tok}"
                res_holder: dict = {"code": -1, "results": {}}
                done = threading.Event()

                def _cb(_c, _s, _o, _i, _sig, params, _u=None) -> None:
                    try:
                        c, r = params.unpack()
                        res_holder["code"] = int(c)
                        res_holder["results"] = dict(r) if isinstance(r, dict) else {}
                    finally:
                        done.set()

                with portal_response(bus, req_path, _cb) as wait:
                    bus.call_sync(
                        "org.freedesktop.portal.Desktop",
                        "/org/freedesktop/portal/desktop",
                        "org.freedesktop.portal.ScreenCast",
                        method,
                        GLib.Variant(sig, args_tuple),
                        None,
                        Gio.DBusCallFlags.NONE,
                        5000,
                        None,
                    )
                    wait(done, timeout_sec)
                return res_holder["code"], res_holder["results"]

            uid = f"{os.getpid()}_{int(time.time() * 1000)}"
            # 1. CreateSession
            c1, r1 = _portal_call(
                "CreateSession",
                "(a{sv})",
                ({
                    "handle_token": GLib.Variant("s", f"tchiko_cs_{uid}"),
                    "session_handle_token": GLib.Variant("s", f"tchiko_sess_{uid}"),
                },),
                f"tchiko_cs_{uid}",
            )
            if c1 != 0 or not r1.get("session_handle"):
                return False, f"ScreenCast CreateSession declined/failed (code={c1})"
            sess_handle = str(r1["session_handle"])
            self._session_handle = sess_handle

            # 2. SelectSources (monitor, cursor embedded, persist_mode=2 for silent reconnect)
            sel_opts = {
                "handle_token": GLib.Variant("s", f"tchiko_ss_{uid}"),
                "types": GLib.Variant("u", 1),  # 1 = MONITOR
                "multiple": GLib.Variant("b", False),
                "cursor_mode": GLib.Variant("u", 2),  # 2 = EMBEDDED cursor
                "persist_mode": GLib.Variant("u", 2),  # 2 = Persist until explicitly revoked
            }
            saved_tok = self._load_token()
            if saved_tok:
                sel_opts["restore_token"] = GLib.Variant("s", saved_tok)

            c2, _r2 = _portal_call("SelectSources", "(oa{sv})", (sess_handle, sel_opts), f"tchiko_ss_{uid}")
            if c2 != 0:
                self.stop()
                return False, f"ScreenCast SelectSources declined/failed (code={c2})"

            # 3. Start
            c3, r3 = _portal_call(
                "Start",
                "(osa{sv})",
                (sess_handle, "", {"handle_token": GLib.Variant("s", f"tchiko_st_{uid}")}),
                f"tchiko_st_{uid}",
            )
            if c3 != 0 or not r3.get("streams"):
                self.stop()
                return False, f"ScreenCast Start declined/cancelled (code={c3})"
            if r3.get("restore_token"):
                self._save_token(str(r3["restore_token"]))

            node_id = int(r3["streams"][0][0])

            # 4. OpenPipeWireRemote -> receive PipeWire fd via Gio.UnixFDList
            ret, fd_list = bus.call_with_unix_fd_list_sync(
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.ScreenCast",
                "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (sess_handle, {})),
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
                None,
            )
            fd_idx = int(ret.unpack()[0])
            pw_fd = fd_list.get(fd_idx)
            self._pw_fd = pw_fd

            # 5. Build GStreamer live JPEG rolling buffer pipeline (~10 FPS max)
            pipe_desc = (
                f"pipewiresrc fd={pw_fd} path={node_id} do-timestamp=true ! "
                f"videorate ! video/x-raw,framerate=8/1 ! "
                f"videoscale ! video/x-raw,width={self.max_width} ! "
                f"videoconvert ! jpegenc quality={self.jpeg_quality} ! "
                f"appsink name=sink emit-signals=true drop=true max-buffers=1 sync=false"
            )
            pipeline = Gst.parse_launch(pipe_desc)
            sink = pipeline.get_by_name("sink")

            def _on_new_sample(appsink: Any) -> Any:
                sample = appsink.emit("pull-sample")
                if sample is None:
                    return Gst.FlowReturn.OK
                buf = sample.get_buffer()
                ok_map, map_info = buf.map(Gst.MapFlags.READ)
                if ok_map:
                    try:
                        data = bytes(map_info.data)
                        with self._lock:
                            self._latest_jpeg = data
                            self._latest_ts = time.monotonic()
                        self._frame_event.set()
                    finally:
                        buf.unmap(map_info)
                return Gst.FlowReturn.OK

            sink.connect("new-sample", _on_new_sample)

            gst_bus = pipeline.get_bus()
            if gst_bus is not None:
                try:
                    gst_bus.add_signal_watch()

                    def _on_gst_err(_bus: Any, msg: Any) -> None:
                        if self._running:
                            self.stop()

                    gst_bus.connect("message::error", _on_gst_err)
                    gst_bus.connect("message::eos", _on_gst_err)
                except Exception:
                    pass

            pipeline.set_state(Gst.State.PLAYING)
            self._pipeline = pipeline
            self._running = True
            self._emit_state(True, "Live PipeWire vision active")
            return True, f"Live PipeWire ScreenCast streaming (node={node_id})"
        except Exception as exc:
            self.stop()
            return False, f"ScreenCast stream failed: {exc}"

    def _close_portal_session(self) -> None:
        """Close the XDG ScreenCast session so a failed or stopped start cannot linger."""
        handle = self._session_handle
        bus = self._bus
        self._session_handle = ""
        if not handle or bus is None:
            return
        try:
            from gi.repository import Gio

            bus.call_sync(
                "org.freedesktop.portal.Desktop",
                handle,
                "org.freedesktop.portal.Session",
                "Close",
                None,
                None,
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
        except Exception:
            _log.debug("ScreenCast portal session close failed", exc_info=True)

    def stop(self) -> None:
        """Stop GStreamer pipeline, close PipeWire remote fd, and close the portal session."""
        self._running = False
        if self._pipeline is not None:
            try:
                from gi.repository import Gst

                self._pipeline.set_state(Gst.State.NULL)
            except Exception:
                pass
            self._pipeline = None
        if self._pw_fd is not None:
            try:
                os.close(self._pw_fd)
            except OSError:
                pass
            self._pw_fd = None
        self._close_portal_session()
        self._latest_jpeg = None
        self._latest_ts = 0.0
        self._frame_event.clear()
        self._emit_state(False, "Live vision off")

    def get_latest_jpeg(
        self, wait_sec: float = 1.0, max_age_sec: Optional[float] = None
    ) -> Optional[bytes]:
        """Return the freshest live JPEG frame from RAM (<1ms when streaming)."""
        if not self._running:
            return None
        if self._latest_jpeg is None and wait_sec > 0:
            self._frame_event.wait(timeout=wait_sec)
        with self._lock:
            if self._latest_jpeg is None:
                return None
            if max_age_sec is not None and self._latest_ts > 0.0:
                if (time.monotonic() - self._latest_ts) > max_age_sec:
                    return None
            return self._latest_jpeg

    def wait_for_ui_change(
        self,
        before_jpeg: Optional[bytes],
        timeout_sec: float = 1.5,
        min_diff: float = 0.008,
    ) -> Optional[bytes]:
        """Wait until the live stream visibly changes after an action (reactive instead of fixed sleep)."""
        if not self._running:
            return None
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            cur = self.get_latest_jpeg(wait_sec=0.1)
            if cur and before_jpeg and compute_frame_diff(before_jpeg, cur) >= min_diff:
                time.sleep(0.08)  # brief settle after motion detected
                return self.get_latest_jpeg(wait_sec=0.1) or cur
            time.sleep(0.06)
        return self.get_latest_jpeg(wait_sec=0.1)
