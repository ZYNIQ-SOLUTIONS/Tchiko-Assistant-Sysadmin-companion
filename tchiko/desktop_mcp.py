"""MCP Client & Direct Host Ubuntu Desktop MCP Server for Tchiko (`tchiko/desktop_mcp.py`).

Provides two complementary MCP workflows for controlling an Ubuntu desktop:

1. **Streamable HTTP MCP Client (`MCPDesktopClient` & `ScreenEnvSandbox`)**:
   - Connects over Streamable HTTP MCP (JSON-RPC 2.0) with zero extra dependencies
     to **Hugging Face `screenenv`** (isolated Docker Ubuntu 22.04 + XFCE4 sandbox,
     ``pip install screenenv``) or any compatible Desktop MCP server (including Tchiko's
     own Direct Host MCP server).
   - Lets Tchiko test or execute GUI tasks safely in an isolated Docker desktop without
     hijacking the user's physical cursor.

2. **Direct Host Ubuntu Desktop MCP Server (`create_desktop_mcp_server` / CLI)**:
   - Exposes Tchiko's real Ubuntu session over Streamable HTTP or stdio using ``fastmcp``:
     - **X11**: ``/dev/uinput`` / ``xdotool`` + ``mss`` / ``ffmpeg`` / ``scrot`` + AT-SPI2
     - **Wayland (Ubuntu 24.04/25.10 default)**: ``/dev/uinput`` / ``ydotool`` / ``wtype``
       + PipeWire / ``grim`` + AT-SPI2
   - Run directly with:
     ``python3 -m tchiko.desktop_mcp --host 127.0.0.1 --port 8765``
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence, Tuple


DEFAULT_MCP_URL = "http://127.0.0.1:7860/mcp"


def _parse_mcp_http_payload(raw_body: bytes, content_type: str) -> Dict[str, Any]:
    """Parse either a plain JSON or Server-Sent Events (SSE) Streamable HTTP MCP response."""
    text = raw_body.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "text/event-stream" in (content_type or "").lower() or text.startswith("event:") or text.startswith("data:"):
        last_obj: Dict[str, Any] = {}
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            payload = stripped[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
                if isinstance(obj, dict):
                    last_obj = obj
            except Exception:
                continue
        return last_obj
    obj = json.loads(text)
    return obj if isinstance(obj, dict) else {}


def _extract_image_bytes(result: Dict[str, Any]) -> Optional[bytes]:
    """Extract raw image bytes from an MCP `tools/call` result (image content block or base64 text)."""
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            if itype == "image" and item.get("data"):
                try:
                    return base64.b64decode(str(item["data"]))
                except Exception:
                    continue
            if itype == "text" and isinstance(item.get("text"), str):
                txt = item["text"].strip()
                if txt.startswith("data:image/") and "," in txt:
                    try:
                        return base64.b64decode(txt.split(",", 1)[1])
                    except Exception:
                        continue
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict):
                        b64 = parsed.get("image_base64") or parsed.get("data") or parsed.get("screenshot")
                        if isinstance(b64, str) and len(b64) > 64:
                            return base64.b64decode(b64)
                except Exception:
                    pass
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        b64 = structured.get("image_base64") or structured.get("data") or structured.get("screenshot")
        if isinstance(b64, str) and len(b64) > 64:
            try:
                return base64.b64decode(b64)
            except Exception:
                pass
    return None


def _extract_text_summary(result: Dict[str, Any]) -> str:
    """Extract a readable one-line summary from an MCP `tools/call` result."""
    content = result.get("content")
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                parts.append(str(item["text"]).strip())
        if parts:
            return " ".join(parts)[:240]
    return "OK"


class MCPDesktopClient:
    """Zero-dependency Streamable HTTP MCP client for Hugging Face `screenenv` & host MCP servers."""

    def __init__(
        self,
        server_url: str = DEFAULT_MCP_URL,
        timeout_sec: float = 20.0,
        screen_size: Tuple[int, int] = (1920, 1080),
    ) -> None:
        self.server_url = (server_url or DEFAULT_MCP_URL).strip()
        self.timeout_sec = float(timeout_sec)
        self._screen_size = screen_size
        self._session_id: Optional[str] = None
        self._req_id = 0
        self._lock = threading.Lock()
        self._tools: Dict[str, Dict[str, Any]] = {}
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def available_tools(self) -> List[str]:
        return sorted(self._tools.keys())

    def _next_id(self) -> int:
        with self._lock:
            self._req_id += 1
            return self._req_id

    def _rpc(self, method: str, params: Optional[Dict[str, Any]] = None, is_notification: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not is_notification:
            payload["id"] = self._next_id()
        if params is not None:
            payload["params"] = params

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        req = urllib.request.Request(
            self.server_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid.strip()
            if is_notification or resp.status == 202:
                return {}
            ctype = resp.headers.get("Content-Type", "application/json")
            data = _parse_mcp_http_payload(resp.read(), ctype)
            if "error" in data and data["error"]:
                err = data["error"]
                msg = err.get("message") if isinstance(err, dict) else str(err)
                raise RuntimeError(f"MCP error ({method}): {msg}")
            result = data.get("result")
            return result if isinstance(result, dict) else {}

    def connect(self) -> Tuple[bool, str]:
        """Initialize Streamable HTTP MCP session and discover available desktop tools."""
        if not self.server_url:
            return False, "MCP server URL is not configured (set desktop_control.mcp_server_url)."
        try:
            from . import __version__ as package_version

            self._rpc(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "tchiko-desktop-agent", "version": package_version},
                },
            )
            try:
                self._rpc("notifications/initialized", {}, is_notification=True)
            except Exception:
                pass
            listed = self._rpc("tools/list", {})
            tools = listed.get("tools") or []
            self._tools = {
                str(t.get("name")): t for t in tools if isinstance(t, dict) and t.get("name")
            }
            self._connected = True
            return True, f"MCP Streamable HTTP ({self.server_url}, {len(self._tools)} tools)"
        except Exception as exc:
            self._connected = False
            return False, f"Failed to connect to MCP server at {self.server_url}: {exc}"

    def close(self) -> None:
        self._connected = False
        self._session_id = None

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self._connected:
            ok, msg = self.connect()
            if not ok:
                raise RuntimeError(msg)
        return self._rpc("tools/call", {"name": name, "arguments": arguments or {}})

    def _pick_tool(self, candidates: Sequence[str]) -> Optional[str]:
        for name in candidates:
            if name in self._tools:
                return name
        return candidates[0] if candidates else None

    def _tool_accepts_param(self, tool_name: str, param: str) -> bool:
        schema = (self._tools.get(tool_name) or {}).get("inputSchema") or {}
        props = schema.get("properties") if isinstance(schema, dict) else None
        return isinstance(props, dict) and param in props

    def capture_jpeg(self, max_width: int = 960, quality: int = 72) -> Optional[bytes]:
        """Capture a screenshot via the remote MCP server (`screenenv` or Tchiko Host MCP)."""
        from .desktop_agent import resize_to_jpeg

        tool = self._pick_tool(("screenshot", "take_screenshot", "capture_screen"))
        if not tool:
            return None
        try:
            res = self.call_tool(tool, {})
            img = _extract_image_bytes(res)
            if not img:
                return None
            # Update remote screen size from decoded image if available
            try:
                import io
                from PIL import Image

                im = Image.open(io.BytesIO(img))
                if im.width > 200 and im.height > 200:
                    self._screen_size = (int(im.width), int(im.height))
            except Exception:
                pass
            return resize_to_jpeg(img, max_width=max_width, quality=quality)
        except Exception:
            return None

    def execute_action(self, act: Dict[str, Any], screen_size: Optional[Tuple[int, int]] = None) -> str:
        """Translate a normalized (0..1000) Tchiko action to an MCP `tools/call` invocation."""
        kind = str(act.get("action") or "").strip().lower()
        has_xy = act.get("x") is not None and act.get("y") is not None
        nx = max(0.0, min(1000.0, float(act.get("x", 500) or 500))) / 1000.0
        ny = max(0.0, min(1000.0, float(act.get("y", 500) or 500))) / 1000.0
        sw, sh = screen_size or self._screen_size
        px, py = int(round(nx * sw)), int(round(ny * sh))

        if kind == "wait":
            secs = max(0.15, min(4.0, float(act.get("seconds", 0.5) or 0.5)))
            tool = self._pick_tool(("wait", "delay"))
            if tool and tool in self._tools:
                arg_key = "ms" if self._tool_accepts_param(tool, "ms") else "seconds"
                val = int(secs * 1000) if arg_key == "ms" else secs
                self.call_tool(tool, {arg_key: val})
            else:
                time.sleep(secs)
            return f"MCP waited {secs:.1f}s"

        if kind == "move":
            tool = self._pick_tool(("move_cursor", "move_mouse", "move"))
            assert tool is not None
            self.call_tool(tool, {"x": px, "y": py})
            return f"MCP moved cursor to ({px}, {py})"

        if kind in ("click", "double_click", "right_click"):
            if kind == "click":
                tool = self._pick_tool(("left_click", "click"))
            elif kind == "double_click":
                tool = self._pick_tool(("double_click",))
            else:
                tool = self._pick_tool(("right_click",))
            assert tool is not None
            args: Dict[str, Any] = {"x": px, "y": py}
            self.call_tool(tool, args)
            return f"MCP {kind} at ({px}, {py})"

        if kind == "drag":
            nx2 = max(0.0, min(1000.0, float(act.get("x2", 500) or 500))) / 1000.0
            ny2 = max(0.0, min(1000.0, float(act.get("y2", 500) or 500))) / 1000.0
            px2, py2 = int(round(nx2 * sw)), int(round(ny2 * sh))
            tool = self._pick_tool(("drag_and_drop", "drag"))
            assert tool is not None
            if self._tool_accepts_param(tool, "start_x"):
                args = {"start_x": px, "start_y": py, "end_x": px2, "end_y": py2}
            elif self._tool_accepts_param(tool, "x1"):
                args = {"x1": px, "y1": py, "x2": px2, "y2": py2}
            else:
                args = {"x": px, "y": py, "x2": px2, "y2": py2}
            self.call_tool(tool, args)
            return f"MCP dragged ({px}, {py}) -> ({px2}, {py2})"

        if kind == "type":
            txt = str(act.get("text") or "")
            if has_xy:
                click_tool = self._pick_tool(("left_click", "click"))
                if click_tool:
                    self.call_tool(click_tool, {"x": px, "y": py})
                    time.sleep(0.05)
            tool = self._pick_tool(("type_text", "write", "type"))
            assert tool is not None
            args = {"text": txt}
            if self._tool_accepts_param(tool, "press_enter") and act.get("press_enter"):
                args["press_enter"] = True
                self.call_tool(tool, args)
            else:
                self.call_tool(tool, args)
                if act.get("press_enter"):
                    key_tool = self._pick_tool(("press_key", "press_hotkey", "hotkey"))
                    if key_tool:
                        k_arg = "keys" if self._tool_accepts_param(key_tool, "keys") else "key"
                        self.call_tool(key_tool, {k_arg: ["enter"] if k_arg == "keys" else "Return"})
            return f"MCP typed {len(txt)} chars"

        if kind in ("key", "hotkey"):
            raw_keys = act.get("keys") or act.get("text") or []
            keys = [k.strip() for k in raw_keys.split("+")] if isinstance(raw_keys, str) else [str(k).strip() for k in raw_keys]
            if len(keys) == 1 and "press_key" in self._tools:
                self.call_tool("press_key", {"key": keys[0]})
            else:
                tool = self._pick_tool(("press_hotkey", "hotkey", "press_keys", "press_key"))
                assert tool is not None
                if self._tool_accepts_param(tool, "keys"):
                    self.call_tool(tool, {"keys": keys})
                else:
                    self.call_tool(tool, {"key": "+".join(keys)})
            return f"MCP pressed {'+'.join(keys)}"

        if kind == "scroll":
            amt = int(act.get("scroll_y", -4) or -4)
            tool = self._pick_tool(("scroll",))
            assert tool is not None
            if self._tool_accepts_param(tool, "direction"):
                direction = "up" if amt > 0 else "down"
                args = {"direction": direction, "amount": abs(amt)}
                if has_xy and self._tool_accepts_param(tool, "x"):
                    args["x"] = px
                    args["y"] = py
            else:
                args = {"scroll_y": amt}
                if has_xy:
                    args["x"] = px
                    args["y"] = py
            self.call_tool(tool, args)
            return f"MCP scrolled {amt:+d}"

        return f"MCP skipped ({kind})"


class ScreenEnvSandbox:
    """Optional lifecycle wrapper for Hugging Face `screenenv` isolated Ubuntu 22.04 Docker sandbox.

    Requires ``pip install screenenv`` and Docker. When started, exposes a Streamable HTTP
    MCP URL that `MCPDesktopClient` connects to automatically without hijacking your host cursor.
    """

    def __init__(self, headless: bool = True, resolution: Tuple[int, int] = (1280, 720)) -> None:
        self.headless = headless
        self.resolution = resolution
        self._sandbox: Any = None
        self.mcp_url: str = ""

    def start(self) -> Tuple[bool, str]:
        try:
            from screenenv import MCPRemoteServer  # type: ignore[import-not-found]
        except ImportError:
            return (
                False,
                "Hugging Face `screenenv` is not installed. Install with: pip install screenenv "
                "(or point desktop_control.mcp_server_url to an already-running screenenv MCP URL).",
            )
        try:
            self._sandbox = MCPRemoteServer(
                os_type="Ubuntu",
                resolution=self.resolution,
                headless=self.headless,
            )
            url = getattr(self._sandbox, "server_url", "") or getattr(self._sandbox, "url", "")
            self.mcp_url = str(url).strip()
            if not self.mcp_url:
                return False, "screenenv sandbox started but did not expose an MCP server_url."
            return True, f"screenenv Docker sandbox ready at {self.mcp_url}"
        except Exception as exc:
            self.stop()
            return False, f"Failed to start screenenv Docker sandbox: {exc}"

    def stop(self) -> None:
        if self._sandbox is not None:
            for meth in ("close", "stop"):
                fn = getattr(self._sandbox, meth, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
                    break
            self._sandbox = None
            self.mcp_url = ""


# ── Direct Host Ubuntu Desktop MCP Server (`fastmcp`) ────────────────────────

def build_host_desktop_handlers() -> Dict[str, Any]:
    """Create the stateful Direct Host Ubuntu desktop tool handlers (usable by FastMCP or tests)."""
    from . import desktop_agent as _desktop_agent
    from .desktop_agent import (
        DesktopInputController,
        capture_silent_jpeg,
        capture_wayland_portal_png,
        detect_display_session,
        resize_to_jpeg,
        try_smart_app_or_url_launch,
    )

    def get_screen_size() -> Tuple[int, int]:
        return _desktop_agent.get_screen_size()

    from .ui_grounding import DesktopUITree
    import subprocess

    controller = DesktopInputController()
    ui_tree = DesktopUITree()

    def _ensure_input() -> Tuple[bool, str]:
        if controller.backend != "none":
            return True, controller.backend
        return controller.ensure_ready(preferred_backend="auto")

    def _px_to_norm(x: int, y: int) -> Tuple[float, float]:
        sw, sh = get_screen_size()
        return (
            max(0.0, min(1000.0, (float(x) / max(1, sw)) * 1000.0)),
            max(0.0, min(1000.0, (float(y) / max(1, sh)) * 1000.0)),
        )

    def desktop_status() -> Dict[str, Any]:
        """Return Ubuntu session type (wayland/x11), active input driver, screen size, and active window."""
        ok, info = _ensure_input()
        sw, sh = get_screen_size()
        app, title = ui_tree.get_active_window_info()
        return {
            "session_type": detect_display_session(),
            "input_ready": ok,
            "input_backend": controller.backend,
            "input_info": info,
            "screen_width": sw,
            "screen_height": sh,
            "active_app": app,
            "active_window": title,
        }

    def screenshot(max_width: int = 960, quality: int = 75) -> Dict[str, Any]:
        """Capture the current Ubuntu desktop silently (grim on Wayland; mss/ffmpeg/scrot on X11)."""
        jpg = capture_silent_jpeg(max_width=max_width, quality=quality)
        if jpg is None:
            png = capture_wayland_portal_png()
            jpg = resize_to_jpeg(png, max_width=max_width, quality=quality) if png else None
        if not jpg:
            return {"ok": False, "error": "Unable to capture screen (install grim on Wayland or mss/scrot on X11)."}
        sw, sh = get_screen_size()
        return {
            "ok": True,
            "mime_type": "image/jpeg",
            "screen_width": sw,
            "screen_height": sh,
            "image_base64": base64.b64encode(jpg).decode("ascii"),
        }

    def get_ui_tree(max_elements: int = 40) -> Dict[str, Any]:
        """Inspect the active window's interactive AT-SPI2 accessibility tree with exact coordinates."""
        sw, sh = get_screen_size()
        title, els = ui_tree.snapshot_active_window(sw, sh, max_elements=max_elements)
        return {
            "window_title": title,
            "screen_width": sw,
            "screen_height": sh,
            "elements": [
                {
                    "id": el.element_id,
                    "role": el.role,
                    "name": el.name,
                    "x": el.px,
                    "y": el.py,
                    "norm_x": el.x,
                    "norm_y": el.y,
                    "width": el.width,
                    "height": el.height,
                }
                for el in els
            ],
        }

    def invoke_ui_element(element_id: int) -> str:
        """Click/activate an AT-SPI2 UI element in the background without moving the physical cursor."""
        ok = ui_tree.invoke_element_action(int(element_id))
        return f"Invoked AT-SPI element {element_id}" if ok else f"Could not invoke AT-SPI element {element_id}"

    def move_cursor(x: int, y: int) -> str:
        """Move the mouse cursor smoothly to pixel coordinates (x, y)."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        nx, ny = _px_to_norm(x, y)
        return controller.execute_action({"action": "move", "x": nx, "y": ny})

    def left_click(x: int, y: int) -> str:
        """Move to pixel coordinates (x, y) and perform a left click."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        nx, ny = _px_to_norm(x, y)
        return controller.execute_action({"action": "click", "x": nx, "y": ny})

    def double_click(x: int, y: int) -> str:
        """Move to pixel coordinates (x, y) and perform a double left click."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        nx, ny = _px_to_norm(x, y)
        return controller.execute_action({"action": "double_click", "x": nx, "y": ny})

    def right_click(x: int, y: int) -> str:
        """Move to pixel coordinates (x, y) and perform a right click."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        nx, ny = _px_to_norm(x, y)
        return controller.execute_action({"action": "right_click", "x": nx, "y": ny})

    def drag_and_drop(start_x: int, start_y: int, end_x: int, end_y: int) -> str:
        """Press and drag from (start_x, start_y) to (end_x, end_y) in pixels."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        nx1, ny1 = _px_to_norm(start_x, start_y)
        nx2, ny2 = _px_to_norm(end_x, end_y)
        return controller.execute_action({"action": "drag", "x": nx1, "y": ny1, "x2": nx2, "y2": ny2})

    def type_text(text: str, press_enter: bool = False) -> str:
        """Type text using the active Ubuntu keyboard backend (uinput/ydotool/wtype/xdotool)."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        return controller.execute_action({"action": "type", "text": text, "press_enter": bool(press_enter)})

    def press_hotkey(keys: List[str]) -> str:
        """Press a key or hotkey combination, e.g. ['ctrl', 'l'] or ['alt', 'tab']."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        return controller.execute_action({"action": "hotkey", "keys": list(keys)})

    def scroll(scroll_y: int = -4, x: Optional[int] = None, y: Optional[int] = None) -> str:
        """Scroll vertically (positive = up, negative = down), optionally at pixel (x, y)."""
        ok, info = _ensure_input()
        if not ok:
            return f"Error: {info}"
        act: Dict[str, Any] = {"action": "scroll", "scroll_y": int(scroll_y)}
        if x is not None and y is not None:
            nx, ny = _px_to_norm(x, y)
            act["x"] = nx
            act["y"] = ny
        return controller.execute_action(act)

    def launch_app_or_url(command: str) -> str:
        """Launch a desktop app or open a URL directly (e.g. 'open firefox and navigate to github.com')."""
        match = try_smart_app_or_url_launch(command)
        if not match:
            return f"No direct launcher matched: {command}"
        narr, argv = match
        subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"{narr} ({' '.join(argv)})"

    return {
        "controller": controller,
        "ui_tree": ui_tree,
        "tools": {
            "desktop_status": desktop_status,
            "screenshot": screenshot,
            "get_ui_tree": get_ui_tree,
            "invoke_ui_element": invoke_ui_element,
            "move_cursor": move_cursor,
            "left_click": left_click,
            "double_click": double_click,
            "right_click": right_click,
            "drag_and_drop": drag_and_drop,
            "type_text": type_text,
            "press_hotkey": press_hotkey,
            "scroll": scroll,
            "launch_app_or_url": launch_app_or_url,
        },
    }


def create_desktop_mcp_server(name: str = "tchiko-ubuntu-desktop") -> Any:
    """Create a FastMCP server exposing direct Ubuntu host desktop control tools."""
    try:
        from fastmcp import FastMCP  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "fastmcp is required to run the Direct Host Ubuntu Desktop MCP server. "
            "Install with: pip install fastmcp"
        ) from exc

    mcp = FastMCP(name)
    bundle = build_host_desktop_handlers()
    for fn in bundle["tools"].values():
        mcp.tool()(fn)
    return mcp


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tchiko-desktop-mcp",
        description="Direct Host Ubuntu Desktop MCP Server (X11: xdotool+mss+AT-SPI / Wayland: uinput/ydotool/wtype+grim+AT-SPI)",
    )
    parser.add_argument(
        "--transport",
        choices=("streamable-http", "stdio"),
        default="streamable-http",
        help="MCP transport protocol (default: streamable-http)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for streamable-http (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port for streamable-http (default: 8765)")
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        mcp = create_desktop_mcp_server()
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
