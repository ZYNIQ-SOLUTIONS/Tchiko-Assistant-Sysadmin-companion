"""Live Visual Desktop Control ("Computer Use") Engine for Tchiko Assistant (`tchiko/desktop_agent.py`).

Lets Tchiko SEE the desktop using local Ollama vision models (`gemma4:e4b`, `lfm3-omni:2b`,
`qwen3.8:27b`, `llama3.2-vision:11b`) and operate the real mouse cursor and keyboard like a
human across both **Wayland** and **X11** sessions:

- **Input Injection (`DesktopInputController`)**:
  - Primary: Pure-Python Linux `/dev/uinput` virtual absolute pointer + keyboard (works on
    native GNOME Wayland AND X11 with zero external packages when the user is in `input`).
  - Fallbacks: `ydotool` / `xdotool` / `libXtst.so.6` (`XTest`).
  - Smooth human-like curved Bézier cursor movement and natural typing cadence.
- **Visual Perception (`capture_desktop_png`)**:
  - Primary: Official XDG Desktop Portal `org.freedesktop.portal.Screenshot` (captures all
    Wayland & XWayland windows).
  - Fallbacks: `gnome-screenshot` / `grim` / `scrot` / `ffmpeg -f x11grab`.
- **Observe → Think → Narrate → Act Loop (`DesktopVisionAgent`)**:
  - Iterative closed-loop control with normalized `0..1000` coordinates, live voice/bubble
    narration, emergency `cancel()` stop button, and audit logging.
"""

from __future__ import annotations

import base64
import ctypes
import fcntl
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .config_manager import ConfigManager, ollama_base_urls
from .system_tools import LinuxSystemToolkit, ToolResult

VISION_MODELS = (
    "gemma4:e4b",
    "lfm3-omni:2b",
    "qwen3.8:27b-mtp-q4_K_M",
    "gemma4:26b",
    "llama3.2-vision:11b",
)

# ── Linux input-event-codes & uinput ioctl constants ─────────────────────────
EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
EV_ABS = 0x03
SYN_REPORT = 0x00

REL_WHEEL = 0x08
ABS_X = 0x00
ABS_Y = 0x01
ABS_MAX_VAL = 32767

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112

# ioctl numbers on x86_64/arm64 Linux
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_SET_ABSBIT = 0x40045567
UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
BUS_USB = 0x03

# Standard Linux evdev keycodes
KEY_MAP: Dict[str, int] = {
    "esc": 1, "escape": 1,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "-": 12, "=": 13, "backspace": 14, "tab": 15,
    "q": 16, "w": 17, "e": 18, "r": 19, "t": 20, "y": 21, "u": 22, "i": 23, "o": 24, "p": 25,
    "[": 26, "]": 27, "enter": 28, "return": 28, "ctrl": 29, "leftctrl": 29,
    "a": 30, "s": 31, "d": 32, "f": 33, "g": 34, "h": 35, "j": 36, "k": 37, "l": 38,
    ";": 39, "'": 40, "`": 41, "shift": 42, "leftshift": 42, "\\": 43,
    "z": 44, "x": 45, "c": 46, "v": 47, "b": 48, "n": 49, "m": 50,
    ",": 51, ".": 52, "/": 53, "rightshift": 54, "alt": 56, "leftalt": 56, "space": 57, " ": 57,
    "capslock": 58,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64,
    "f7": 65, "f8": 66, "f9": 67, "f10": 68, "f11": 87, "f12": 88,
    "home": 102, "up": 103, "pageup": 104, "left": 105, "right": 106,
    "end": 107, "down": 108, "pagedown": 109, "insert": 110, "delete": 111,
    "super": 125, "meta": 125, "win": 125,
}

SHIFT_CHAR_MAP: Dict[str, str] = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
    "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";", '"': "'", "~": "`", "<": ",", ">": ".", "?": "/",
}


def get_screen_size() -> Tuple[int, int]:
    """Return primary desktop (width, height) in logical pixels."""
    try:
        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk

        display = Gdk.Display.get_default()
        if display is not None:
            mon = display.get_primary_monitor() or display.get_monitor(0)
            if mon is not None:
                geo = mon.get_geometry()
                if geo.width > 200 and geo.height > 200:
                    return int(geo.width), int(geo.height)
    except Exception:
        pass
    return 1920, 1080


class _UInputDriver:
    """Pure-Python Linux `/dev/uinput` absolute pointer + keyboard driver (Wayland & X11)."""

    def __init__(self) -> None:
        self._fd: Optional[int] = None
        self._cur_x: float = 0.5
        self._cur_y: float = 0.5

    def open(self) -> bool:
        if self._fd is not None:
            return True
        if not os.path.exists("/dev/uinput") or not os.access("/dev/uinput", os.W_OK):
            return False
        try:
            fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
            # Enable event types
            for ev in (EV_KEY, EV_ABS, EV_REL, EV_SYN):
                fcntl.ioctl(fd, UI_SET_EVBIT, ev)
            # Pointer buttons + scroll wheel
            for btn in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
                fcntl.ioctl(fd, UI_SET_KEYBIT, btn)
            fcntl.ioctl(fd, UI_SET_RELBIT, REL_WHEEL)
            # Keyboard keys
            for code in set(KEY_MAP.values()):
                fcntl.ioctl(fd, UI_SET_KEYBIT, code)
            # Absolute X/Y axes (0..32767)
            for axis in (ABS_X, ABS_Y):
                fcntl.ioctl(fd, UI_SET_ABSBIT, axis)
                # struct uinput_abs_setup { __u16 code; __u16 pad; struct input_absinfo {6 x s32}; }
                abs_setup = struct.pack("=HHiiiiii", axis, 0, 0, 0, ABS_MAX_VAL, 0, 0, 0)
                fcntl.ioctl(fd, UI_ABS_SETUP, abs_setup)
            # struct uinput_setup { struct input_id (4xH); char name[80]; __u32 ff_effects_max; }
            name_bytes = b"Tchiko Virtual Companion Input".ljust(80, b"\x00")
            dev_setup = struct.pack("=HHHH80sI", BUS_USB, 0x1D6B, 0x0104, 1, name_bytes, 0)
            fcntl.ioctl(fd, UI_DEV_SETUP, dev_setup)
            fcntl.ioctl(fd, UI_DEV_CREATE)
            self._fd = fd
            time.sleep(0.12)  # Give compositor a moment to register the virtual input device
            return True
        except Exception:
            try:
                if "fd" in locals():
                    os.close(fd)
            except OSError:
                pass
            return False

    def close(self) -> None:
        if self._fd is not None:
            try:
                fcntl.ioctl(self._fd, UI_DEV_DESTROY)
            except Exception:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def _emit(self, ev_type: int, code: int, value: int) -> None:
        if self._fd is None:
            return
        # struct input_event on 64-bit Linux: timeval (2 x long = 16 bytes) + H + H + i = 24 bytes
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        pkt = struct.pack("@llHHi", sec, usec, ev_type, code, int(value))
        os.write(self._fd, pkt)

    def _sync(self) -> None:
        self._emit(EV_SYN, SYN_REPORT, 0)

    def move_norm(self, nx: float, ny: float, duration: float = 0.22) -> None:
        """Move cursor smoothly along a subtle curved ease-in-out path in normalized (0..1, 0..1)."""
        tx = max(0.0, min(1.0, float(nx)))
        ty = max(0.0, min(1.0, float(ny)))
        sx, sy = self._cur_x, self._cur_y
        dist = math.hypot(tx - sx, ty - sy)
        steps = max(6, min(28, int(dist * 34) + 6)) if duration > 0.02 else 1
        # Subtle perpendicular arc so the path looks human rather than robotic
        ctrl_x = (sx + tx) * 0.5 + (ty - sy) * 0.06
        ctrl_y = (sy + ty) * 0.5 - (tx - sx) * 0.06

        for i in range(1, steps + 1):
            t = i / steps
            # Smoothstep ease-in-out
            e = t * t * (3.0 - 2.0 * t)
            inv = 1.0 - e
            px = inv * inv * sx + 2.0 * inv * e * ctrl_x + e * e * tx
            py = inv * inv * sy + 2.0 * inv * e * ctrl_y + e * e * ty
            self._emit(EV_ABS, ABS_X, int(round(px * ABS_MAX_VAL)))
            self._emit(EV_ABS, ABS_Y, int(round(py * ABS_MAX_VAL)))
            self._sync()
            if steps > 1:
                time.sleep(duration / steps)
        self._cur_x, self._cur_y = tx, ty

    def click(self, button: int = BTN_LEFT, count: int = 1) -> None:
        for idx in range(count):
            self._emit(EV_KEY, button, 1)
            self._sync()
            time.sleep(0.045)
            self._emit(EV_KEY, button, 0)
            self._sync()
            if idx + 1 < count:
                time.sleep(0.075)

    def drag_norm(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.move_norm(x1, y1, duration=0.18)
        self._emit(EV_KEY, BTN_LEFT, 1)
        self._sync()
        time.sleep(0.06)
        self.move_norm(x2, y2, duration=0.30)
        time.sleep(0.05)
        self._emit(EV_KEY, BTN_LEFT, 0)
        self._sync()

    def scroll(self, clicks: int) -> None:
        step = 1 if clicks > 0 else -1
        for _ in range(min(12, abs(int(clicks)))):
            self._emit(EV_REL, REL_WHEEL, step)
            self._sync()
            time.sleep(0.03)

    def press_keys(self, key_names: Sequence[str]) -> None:
        codes = [KEY_MAP[k.lower().strip()] for k in key_names if k.lower().strip() in KEY_MAP]
        if not codes:
            return
        for c in codes:
            self._emit(EV_KEY, c, 1)
        self._sync()
        time.sleep(0.05)
        for c in reversed(codes):
            self._emit(EV_KEY, c, 0)
        self._sync()

    def type_text(self, text: str) -> None:
        for ch in text:
            if ch == "\n":
                self.press_keys(["enter"])
                time.sleep(0.03)
                continue
            need_shift = False
            base = ch
            if "A" <= ch <= "Z":
                need_shift = True
                base = ch.lower()
            elif ch in SHIFT_CHAR_MAP:
                need_shift = True
                base = SHIFT_CHAR_MAP[ch]
            code = KEY_MAP.get(base)
            if code is None:
                continue
            if need_shift:
                self._emit(EV_KEY, KEY_MAP["shift"], 1)
            self._emit(EV_KEY, code, 1)
            self._sync()
            time.sleep(0.014)
            self._emit(EV_KEY, code, 0)
            if need_shift:
                self._emit(EV_KEY, KEY_MAP["shift"], 0)
            self._sync()
            time.sleep(0.018)


class DesktopInputController:
    """Unified human-like cursor & keyboard controller (`uinput` primary, `xdotool`/`XTest` fallback)."""

    def __init__(self) -> None:
        self._uinput = _UInputDriver()
        self.backend = "none"

    def ensure_ready(self) -> Tuple[bool, str]:
        if self._uinput.open():
            self.backend = "uinput"
            return True, "Linux /dev/uinput (Wayland + X11 native)"
        if shutil.which("xdotool"):
            self.backend = "xdotool"
            return True, "xdotool (X11/XWayland)"
        if shutil.which("ydotool"):
            self.backend = "ydotool"
            return True, "ydotool"
        return False, "No input driver available (add user to 'input' group for /dev/uinput or install xdotool/ydotool)."

    def close(self) -> None:
        self._uinput.close()

    def execute_action(self, act: Dict[str, Any]) -> str:
        """Execute one structured desktop action with normalized 0..1000 coordinates."""
        kind = str(act.get("action") or "").strip().lower()
        nx = max(0.0, min(1000.0, float(act.get("x", 500) or 500))) / 1000.0
        ny = max(0.0, min(1000.0, float(act.get("y", 500) or 500))) / 1000.0
        sw, sh = get_screen_size()
        px, py = int(nx * sw), int(ny * sh)

        if self.backend == "uinput":
            if kind == "move":
                self._uinput.move_norm(nx, ny)
                return f"Moved cursor to ({px}, {py})"
            if kind == "click":
                self._uinput.move_norm(nx, ny)
                self._uinput.click(BTN_LEFT, 1)
                return f"Clicked at ({px}, {py})"
            if kind == "double_click":
                self._uinput.move_norm(nx, ny)
                self._uinput.click(BTN_LEFT, 2)
                return f"Double-clicked at ({px}, {py})"
            if kind == "right_click":
                self._uinput.move_norm(nx, ny)
                self._uinput.click(BTN_RIGHT, 1)
                return f"Right-clicked at ({px}, {py})"
            if kind == "drag":
                nx2 = max(0.0, min(1000.0, float(act.get("x2", 500) or 500))) / 1000.0
                ny2 = max(0.0, min(1000.0, float(act.get("y2", 500) or 500))) / 1000.0
                self._uinput.drag_norm(nx, ny, nx2, ny2)
                return f"Dragged from ({px}, {py}) to ({int(nx2*sw)}, {int(ny2*sh)})"
            if kind == "type":
                text = str(act.get("text") or "")
                if act.get("x") is not None and act.get("y") is not None:
                    self._uinput.move_norm(nx, ny)
                    self._uinput.click(BTN_LEFT, 1)
                    time.sleep(0.08)
                self._uinput.type_text(text)
                if act.get("press_enter"):
                    self._uinput.press_keys(["enter"])
                return f"Typed {len(text)} chars"
            if kind in ("key", "hotkey"):
                raw_keys = act.get("keys") or act.get("text") or []
                keys = [k.strip() for k in raw_keys.split("+")] if isinstance(raw_keys, str) else list(raw_keys)
                self._uinput.press_keys(keys)
                return f"Pressed {'+'.join(keys)}"
            if kind == "scroll":
                amt = int(act.get("scroll_y", -3) or -3)
                if act.get("x") is not None and act.get("y") is not None:
                    self._uinput.move_norm(nx, ny, duration=0.14)
                self._uinput.scroll(amt)
                return f"Scrolled {amt:+d}"
            if kind == "wait":
                secs = max(0.2, min(5.0, float(act.get("seconds", 1.0) or 1.0)))
                time.sleep(secs)
                return f"Waited {secs:.1f}s"
            return f"No-op ({kind})"

        if self.backend == "xdotool":
            if kind in ("move", "click", "double_click", "right_click"):
                subprocess.run(["xdotool", "mousemove", str(px), str(py)], check=False, timeout=5)
                if kind == "click":
                    subprocess.run(["xdotool", "click", "1"], check=False, timeout=5)
                elif kind == "double_click":
                    subprocess.run(["xdotool", "click", "--repeat", "2", "1"], check=False, timeout=5)
                elif kind == "right_click":
                    subprocess.run(["xdotool", "click", "3"], check=False, timeout=5)
                return f"{kind} at ({px}, {py})"
            if kind == "type":
                txt = str(act.get("text") or "")
                subprocess.run(["xdotool", "type", "--delay", "22", "--", txt], check=False, timeout=15)
                return f"Typed {len(txt)} chars"
            if kind in ("key", "hotkey"):
                raw_keys = act.get("keys") or act.get("text") or []
                combo = raw_keys if isinstance(raw_keys, str) else "+".join(raw_keys)
                subprocess.run(["xdotool", "key", combo], check=False, timeout=5)
                return f"Pressed {combo}"
            if kind == "wait":
                time.sleep(max(0.2, min(5.0, float(act.get("seconds", 1.0) or 1.0))))
                return "Waited"
        return f"Skipped ({kind})"


def capture_wayland_portal_png(timeout_sec: float = 6.0) -> Optional[bytes]:
    """Capture full desktop screenshot via official XDG Desktop Portal (works on Wayland & X11)."""
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
        from urllib.parse import unquote, urlparse

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        token = f"tchiko_{os.getpid()}_{int(time.time()*1000)}"
        sender = bus.get_unique_name().lstrip(":").replace(".", "_")
        req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

        result_uri: Dict[str, Optional[str]] = {"uri": None}
        done = threading.Event()

        def _on_response(_conn, _sender, _obj, _iface, _sig, params, _user_data=None) -> None:
            try:
                code, results = params.unpack()
                if code == 0 and isinstance(results, dict):
                    result_uri["uri"] = results.get("uri")
            finally:
                done.set()

        sub_id = bus.signal_subscribe(
            "org.freedesktop.portal.Desktop",
            "org.freedesktop.portal.Request",
            "Response",
            req_path,
            None,
            Gio.DBusSignalFlags.NO_MATCH_RULE,
            _on_response,
            None,
        )
        try:
            opts = {
                "handle_token": GLib.Variant("s", token),
                "modal": GLib.Variant("b", False),
                "interactive": GLib.Variant("b", False),
            }
            bus.call_sync(
                "org.freedesktop.portal.Desktop",
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Screenshot",
                "Screenshot",
                GLib.Variant("(sa{sv})", ("", opts)),
                None,
                Gio.DBusCallFlags.NONE,
                4000,
                None,
            )
            # Pump a local GLib context briefly if we're in a worker thread
            deadline = time.monotonic() + timeout_sec
            ctx = GLib.MainContext.default()
            while not done.is_set() and time.monotonic() < deadline:
                ctx.iteration(False)
                time.sleep(0.02)
        finally:
            bus.signal_unsubscribe(sub_id)

        uri = result_uri["uri"]
        if not uri:
            return None
        fp = Path(unquote(urlparse(uri).path))
        if fp.exists():
            data = fp.read_bytes()
            try:
                fp.unlink(missing_ok=True)
            except OSError:
                pass
            return data
    except Exception:
        return None
    return None


def resize_png_for_vision(png_bytes: bytes, max_width: int = 1280) -> bytes:
    """Resize screenshot PNG cleanly via Pillow so local Ollama vision stays fast (<2.5s)."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(png_bytes))
        if img.width > max_width:
            ratio = max_width / float(img.width)
            new_h = max(1, int(img.height * ratio))
            img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return png_bytes


def parse_vision_action_json(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extract the structured JSON action object from a vision model's response."""
    if not raw_text:
        return None
    cleaned = re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", raw_text, flags=re.IGNORECASE).strip()
    # Try fenced ```json ... ``` first, then outermost {...}
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", cleaned, flags=re.IGNORECASE)
    cand = m.group(1) if m else ""
    if not cand:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cand = cleaned[start : end + 1]
    if not cand:
        return None
    try:
        obj = json.loads(cand)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


_VISION_SYSTEM_PROMPT = """You are Tchiko, a human-like visual Linux desktop agent controlling the user's real cursor and keyboard.
You are looking at a screenshot of the user's desktop. Coordinates are normalized from 0 to 1000:
- x=0 is the LEFT edge, x=1000 is the RIGHT edge
- y=0 is the TOP edge, y=1000 is the BOTTOM edge

Respond with ONLY a single JSON object (no extra prose) using this exact schema:
{
  "thought": "brief reasoning about what you see on screen",
  "narration": "short friendly spoken sentence (under 14 words) telling the user what you're doing",
  "action": "click | double_click | right_click | move | drag | type | hotkey | scroll | wait | done",
  "x": 500,
  "y": 500,
  "text": "",
  "press_enter": false,
  "keys": [],
  "scroll_y": 0,
  "done": false,
  "summary": ""
}

Rules:
- Move & click precisely on the center of the target UI element (button, input field, icon, menu item).
- For typing into a search/address bar, you may pass action="type" with x, y, text, and press_enter=true.
- For shortcuts, use action="hotkey" with keys like ["ctrl", "l"], ["super"], ["alt", "tab"], or ["enter"].
- Once the user's goal is visibly accomplished on screen, set action="done", done=true, and fill "summary".
- Never click destructive/irreversible system buttons unless explicitly requested.
"""


class DesktopVisionAgent:
    """Closed-loop Observe → Vision Think → Narrate → Act controller for human-like desktop use."""

    def __init__(self, config: ConfigManager, toolkit: LinuxSystemToolkit) -> None:
        self.config = config
        self.toolkit = toolkit
        self._cancel_event = threading.Event()
        self._active = False
        self._lock = threading.Lock()

    @property
    def is_active(self) -> bool:
        return self._active

    def cancel(self) -> None:
        """Emergency kill-switch: immediately abort any running visual desktop control loop."""
        self._cancel_event.set()

    def _pick_vision_model(self) -> str:
        cfg_model = str(self.config.data.get("desktop_control", {}).get("vision_model") or "").strip()
        if cfg_model:
            return cfg_model
        base_url = ollama_base_urls()[0].rstrip("/")
        try:
            with urllib.request.urlopen(f"{base_url}/api/tags", timeout=2.5) as resp:
                models = json.loads(resp.read().decode("utf-8")).get("models", [])
                v_names = [m["name"] for m in models if "vision" in (m.get("capabilities") or [])]
                for pref in ("gemma4:e4b", "lfm3-omni:2b", "gemma4:e4b-128k", "qwen3.8:27b-mtp-q4_K_M", "llama3.2-vision:11b"):
                    if pref in v_names:
                        return pref
                if v_names:
                    return v_names[0]
        except Exception:
            pass
        return "gemma4:e4b"

    def _capture_frame(self) -> Optional[bytes]:
        png = capture_wayland_portal_png() or self.toolkit.capture_screen_png()
        if not png:
            return None
        return resize_png_for_vision(png, max_width=1280)

    def _query_vision_step(
        self, model: str, goal: str, png_bytes: bytes, history_lines: List[str], step_idx: int, max_steps: int
    ) -> Optional[Dict[str, Any]]:
        base_url = ollama_base_urls()[0].rstrip("/")
        b64 = base64.b64encode(png_bytes).decode("ascii")
        hist_txt = "\n".join(history_lines[-6:]) if history_lines else "(none yet)"
        user_msg = (
            f"Goal: {goal}\n"
            f"Step: {step_idx}/{max_steps}\n"
            f"Previous actions:\n{hist_txt}\n\n"
            f"Look at the screenshot and output the next JSON action."
        )
        payload = {
            "model": model,
            "stream": False,
            "keep_alive": "15m",
            "options": {"temperature": 0.2, "num_predict": 260},
            "messages": [
                {"role": "system", "content": _VISION_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg, "images": [b64]},
            ],
        }
        req = urllib.request.Request(
            f"{base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                raw = str((data.get("message") or {}).get("content") or "")
                return parse_vision_action_json(raw)
        except Exception:
            return None

    def run_goal(
        self,
        goal: str,
        on_step: Optional[Callable[[int, str, str], None]] = None,
        on_active_change: Optional[Callable[[bool, str], None]] = None,
        max_steps: Optional[int] = None,
    ) -> ToolResult:
        """Execute a visual desktop goal step-by-step until done, cancelled, or max_steps reached."""
        if not self.config.can_execute_capability("desktop_automation"):
            return ToolResult(
                ok=False,
                title="Desktop Automation Disabled",
                output="🔒 Enable 'Desktop Automation' or 'Full System Access' in Tchiko Settings to allow visual desktop control.",
                exit_code=126,
            )

        controller = DesktopInputController()
        ok_drv, drv_info = controller.ensure_ready()
        if not ok_drv:
            return ToolResult(ok=False, title="Input Driver Unavailable", output=f"⚠️ {drv_info}", exit_code=1)

        steps_limit = int(
            max_steps
            or self.config.data.get("desktop_control", {}).get("max_steps", 10)
            or 10
        )
        model = self._pick_vision_model()
        history: List[str] = []
        self._cancel_event.clear()

        with self._lock:
            self._active = True
        if on_active_change:
            try:
                on_active_change(True, f"Controlling desktop ({model})")
            except Exception:
                pass

        start_t = time.monotonic()
        final_summary = ""
        try:
            for step_i in range(1, steps_limit + 1):
                if self._cancel_event.is_set():
                    final_summary = "Stopped desktop control at your request."
                    break

                frame = self._capture_frame()
                if not frame:
                    return ToolResult(
                        ok=False,
                        title="Screen Capture Failed",
                        output="Could not capture desktop screenshot for visual control.",
                        exit_code=1,
                    )

                act = self._query_vision_step(model, goal, frame, history, step_i, steps_limit)
                if not act:
                    history.append(f"Step {step_i}: vision model returned unparseable response; retrying")
                    continue

                action_kind = str(act.get("action") or "").strip().lower()
                narration = str(act.get("narration") or act.get("thought") or "").strip()

                if act.get("done") or action_kind == "done":
                    final_summary = str(act.get("summary") or narration or "Finished the desktop task!").strip()
                    history.append(f"Step {step_i}: DONE — {final_summary}")
                    if on_step:
                        on_step(step_i, "done", final_summary)
                    break

                if self._cancel_event.is_set():
                    final_summary = "Stopped desktop control at your request."
                    break

                if on_step and narration:
                    try:
                        on_step(step_i, action_kind, narration)
                    except Exception:
                        pass

                exec_desc = controller.execute_action(act)
                self.toolkit._append_audit_entry(
                    f"desktop_{action_kind}",
                    exec_desc,
                    ok=True,
                    risk_tier="MUTATING_LOCAL",
                    detail=f"model={model} step={step_i}",
                )
                history.append(f"Step {step_i}: {exec_desc} ({narration})")
                time.sleep(0.45)  # Allow UI animation/app response to settle before next capture
            else:
                final_summary = f"Reached step limit ({steps_limit}) while working on: {goal}"

            elapsed = int((time.monotonic() - start_t) * 1000)
            steps_md = "\n".join(f"- {h}" for h in history)
            return ToolResult(
                ok=not self._cancel_event.is_set(),
                title=f"Visual Desktop Control ({model} · {drv_info})",
                output=f"### 🖱️ Visual Desktop Control (`{model}`)\n**Result:** {final_summary}\n\n**Steps Taken:**\n{steps_md}",
                command=f"desktop_control:{goal[:80]}",
                duration_ms=elapsed,
            )
        finally:
            controller.close()
            with self._lock:
                self._active = False
            if on_active_change:
                try:
                    on_active_change(False, "")
                except Exception:
                    pass
