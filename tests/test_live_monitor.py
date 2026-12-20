"""Tests for the chat-window Live Mode monitor (status probes + step log)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, List, Optional

from tchiko.config_manager import ConfigManager
from tchiko.live_monitor import (
    LIVE_LOG,
    LiveModeLog,
    LiveRuntimeView,
    RequirementStatus,
    probe_live_requirements,
    record_live_step,
    status_display_text,
)


class _ModelsHandler(BaseHTTPRequestHandler):
    models: List[str] = []
    health_ok = False

    def log_message(self, _fmt: str, *_args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/v1/models"):
            body = json.dumps({"data": [{"id": mid} for mid in type(self).models]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/health") and type(self).health_ok:
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class _MockServer:
    def __init__(self, models: List[str], health_ok: bool = False) -> None:
        handler = type("H", (_ModelsHandler,), {"models": list(models), "health_ok": health_ok})
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _row(rows: List[RequirementStatus], key: str) -> RequirementStatus:
    for row in rows:
        if row.key == key:
            return row
    raise AssertionError(f"missing requirement {key}: {[r.key for r in rows]}")


class TestLiveModeLog(unittest.TestCase):
    def setUp(self) -> None:
        LIVE_LOG.clear()

    def tearDown(self) -> None:
        LIVE_LOG.clear()

    def test_append_notifies_subscribers_and_keeps_order(self) -> None:
        log = LiveModeLog()
        seen: List[str] = []
        log.subscribe(lambda entry: seen.append(entry.text))
        log.append("VOICE", "Listening…")
        log.append("STT", "Partial: open")
        log.append("STT", "Partial: open firefox")
        self.assertEqual(seen, ["Listening…", "Partial: open", "Partial: open firefox"])
        self.assertEqual([e.text for e in log.snapshot()], seen)

    def test_duplicate_consecutive_steps_are_ignored(self) -> None:
        log = LiveModeLog()
        first = log.append("LIVE", "Live Mode off")
        second = log.append("LIVE", "Live Mode off")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(log.snapshot()), 1)

    def test_record_live_step_updates_shared_log(self) -> None:
        record_live_step("VOICE", "Hearing you…")
        texts = [e.text for e in LIVE_LOG.snapshot()]
        self.assertIn("Hearing you…", texts)


class TestLiveRequirementProbe(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        self._yaml_backup = yaml_path.read_bytes() if yaml_path.exists() else None
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        self.cfg.data["voice"]["backend"] = "vllm"
        self.cfg.data["voice"]["stt_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["voice"]["tts_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["voice"]["vllm_tts_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["desktop_control"]["vlm_base_url"] = "http://127.0.0.1:1"
        self.cfg.data["agent"]["vllm_base_url"] = "http://127.0.0.1:1"

    def tearDown(self) -> None:
        self._tmp.cleanup()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if self._yaml_backup is not None:
            yaml_path.write_bytes(self._yaml_backup)

    def test_unreachable_speech_and_vision_servers_show_down(self) -> None:
        rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(rows, "stt").state, "down")
        self.assertEqual(_row(rows, "tts").state, "down")
        self.assertEqual(_row(rows, "vlm").state, "down")
        self.assertEqual(_row(rows, "verifier").state, "down")
        self.assertIn("Down", status_display_text(_row(rows, "stt")))

    def test_live_servers_show_up_only_when_probe_succeeds(self) -> None:
        stt = _MockServer(["ibm-granite/granite-speech-5.0-470m-turboctc"])
        tts = _MockServer(["FunAudioLLM/Fun-CosyVoice3-0.5B-2512"])
        vlm = _MockServer(
            [
                "LiquidAI/LFM2.5-VL-3B",
                "HuggingFaceTB/SmolVLM2-256M-Video-Instruct",
            ]
        )
        try:
            self.cfg.data["voice"]["stt_base_url"] = stt.url
            self.cfg.data["voice"]["tts_base_url"] = tts.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = tts.url
            self.cfg.data["desktop_control"]["vlm_base_url"] = vlm.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "stt").state, "up")
            self.assertEqual(_row(rows, "tts").state, "up")
            self.assertEqual(_row(rows, "vlm").state, "up")
            self.assertEqual(_row(rows, "verifier").state, "up")
            self.assertIn("granite-speech", _row(rows, "stt").detail)
        finally:
            stt.close()
            tts.close()
            vlm.close()

    def test_tts_health_without_models_counts_as_up(self) -> None:
        tts = _MockServer([], health_ok=True)
        try:
            self.cfg.data["voice"]["tts_base_url"] = tts.url
            self.cfg.data["voice"]["vllm_tts_base_url"] = tts.url
            rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
            self.assertEqual(_row(rows, "tts").state, "up")
            self.assertIn("/health", _row(rows, "tts").detail)
        finally:
            tts.close()

    def test_live_runtime_marks_mic_and_ring_from_actual_flags(self) -> None:
        idle = probe_live_requirements(self.cfg.data, LiveRuntimeView(live_active=False, voice_active=False))
        live_down = probe_live_requirements(
            self.cfg.data,
            LiveRuntimeView(live_active=True, voice_active=False, ring_running=False, screen_running=False),
        )
        live_up = probe_live_requirements(
            self.cfg.data,
            LiveRuntimeView(live_active=True, voice_active=True, ring_running=True, screen_running=True),
        )
        if _row(idle, "mic").state != "down":
            self.assertEqual(_row(idle, "mic").state, "idle")
            self.assertEqual(_row(live_down, "mic").state, "down")
            self.assertEqual(_row(live_up, "mic").state, "up")
        self.assertEqual(_row(idle, "ring").state, "idle")
        self.assertEqual(_row(live_down, "ring").state, "down")
        self.assertEqual(_row(live_up, "ring").state, "up")
        self.assertEqual(_row(live_up, "screen").state, "up")

    def test_missing_clone_sample_is_down(self) -> None:
        missing = Path(self._tmp.name) / "no-such-voice.wav"
        self.cfg.data["voice"]["clone_sample_wav"] = str(missing)
        rows = probe_live_requirements(self.cfg.data, LiveRuntimeView())
        self.assertEqual(_row(rows, "clone").state, "down")


def _gtk_available() -> bool:
    if not os.environ.get("DISPLAY"):
        return False
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check()[0] if hasattr(Gtk, "init_check") else True)
    except Exception:
        return False


@unittest.skipUnless(_gtk_available(), "GTK chat window needs DISPLAY")
class TestLiveMonitorChatWindow(unittest.TestCase):
    def setUp(self) -> None:
        LIVE_LOG.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self._yaml_backup: Optional[bytes] = None
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if yaml_path.exists():
            self._yaml_backup = yaml_path.read_bytes()
        self.cfg = ConfigManager(config_path=Path(self._tmp.name) / "settings.json")
        from tchiko.agent_engine import TchikoAgentEngine
        from tchiko.assistant_window import TchikoAssistantWindow
        from tchiko.system_tools import LinuxSystemToolkit

        self.toolkit = LinuxSystemToolkit(self.cfg)
        self.engine = TchikoAgentEngine(self.cfg, self.toolkit)
        self.win = TchikoAssistantWindow(
            config=self.cfg,
            toolkit=self.toolkit,
            engine=self.engine,
            on_open_settings=lambda: None,
            on_ghost_state=lambda *_: None,
        )
        self.win.show_all()

    def tearDown(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass
        self._tmp.cleanup()
        LIVE_LOG.clear()
        yaml_path = Path(__file__).resolve().parent.parent / "antigravity.yaml"
        if self._yaml_backup is not None:
            yaml_path.write_bytes(self._yaml_backup)

    def _pump(self, timeout: float = 4.0, ready=None) -> None:
        from gi.repository import Gtk

        deadline = time.time() + timeout
        while time.time() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if ready is None or ready():
                if ready is not None:
                    return
            time.sleep(0.03)
        if ready is not None and not ready():
            self.fail("GTK Live Mode monitor did not reach the expected state")

    def test_status_chips_render_probed_rows(self) -> None:
        self._pump(ready=lambda: bool(self.win.live_status_snapshot()))
        rows = self.win.live_status_snapshot()
        keys = {row.key for row in rows}
        for key in ("mic", "playback", "vad", "stt", "tts", "clone", "screen", "ring", "vlm", "verifier", "input"):
            self.assertIn(key, keys)
        labels = [child.get_child().get_text() for child in self.win.live_status_box.get_children()]
        self.assertTrue(any(text.startswith("Speech-to-text:") for text in labels))
        self.assertTrue(any("Down" in text or "Up" in text or "Idle" in text or "Fallback" in text for text in labels))

    def test_log_updates_when_live_steps_arrive(self) -> None:
        self.win.record_live_log("VOICE", "Listening…")
        self.win.record_live_log("STT", "Partial: open firefox")
        self.win.record_live_log("STT", "open firefox")
        self._pump(ready=lambda: len(self.win.live_log_texts()) >= 3)
        texts = self.win.live_log_texts()
        self.assertTrue(any("Listening" in line for line in texts))
        self.assertTrue(any("Partial: open firefox" in line for line in texts))
        self.assertTrue(any(line.endswith("open firefox") or "STT  open firefox" in line for line in texts))

    def test_status_refresh_replaces_chip_text(self) -> None:
        fake = [
            RequirementStatus("stt", "Speech-to-text", "down", "Unreachable (http://127.0.0.1:1)"),
            RequirementStatus("tts", "Voice TTS", "up", "FunAudioLLM/Fun-CosyVoice3-0.5B-2512 @ http://127.0.0.1:9"),
        ]
        self.win._apply_live_status(fake)
        labels = [child.get_child().get_text() for child in self.win.live_status_box.get_children()]
        self.assertEqual(labels, ["Speech-to-text: Down", "Voice TTS: Up"])
        self.assertIn("1 service down", self.win.live_monitor_summary.get_text())


if __name__ == "__main__":
    unittest.main()
