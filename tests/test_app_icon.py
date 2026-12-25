"""Tchiko app icon files and the paths the app and installers load."""

from __future__ import annotations

import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RC_ROOT = PROJECT_ROOT / "rc"

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
RC_PNG_ICONS = {
    "apple-touch-icon.png": (180, 180),
    "favicon-32.png": (32, 32),
    "icon-192.png": (192, 192),
    "icon-512.png": (512, 512),
    "icon-maskable-192.png": (192, 192),
    "icon-maskable-512.png": (512, 512),
}
DESKTOP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != PNG_SIGNATURE:
        raise AssertionError(f"{path} is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class TestTchikoAppIcons(unittest.TestCase):
    def test_desktop_icon_files_exist_for_installer_and_windows(self) -> None:
        desktop_png = PROJECT_ROOT / "assets" / "tchiko-assistant.png"
        self.assertTrue(desktop_png.is_file())
        self.assertEqual(_png_size(desktop_png), (512, 512))
        self.assertGreater(desktop_png.stat().st_size, 4000)
        for size in DESKTOP_ICON_SIZES:
            path = PROJECT_ROOT / "assets" / "icons" / f"tchiko-assistant-{size}.png"
            self.assertTrue(path.is_file(), path.name)
            self.assertEqual(_png_size(path), (size, size), path.name)

        desktop = (PROJECT_ROOT / "Tchiko-Assistant.desktop").read_text(encoding="utf-8")
        self.assertIn("Icon=tchiko-assistant", desktop)
        self.assertIn("StartupWMClass=tchiko-assistant", desktop)

        makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("assets/icons/tchiko-assistant-", makefile)
        self.assertIn("hicolor/$${size}x$${size}/apps/tchiko-assistant.png", makefile)
        self.assertIn("Icon=tchiko-assistant", makefile)

        ui_theme = (PROJECT_ROOT / "tchiko" / "ui_theme.py").read_text(encoding="utf-8")
        self.assertIn("tchiko-assistant.png", ui_theme)
        self.assertIn("set_default_icon_from_file", ui_theme)

        main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('set_prgname("tchiko-assistant")', main_src)
        self.assertIn('assets" / "tchiko-assistant.png"', main_src)

    def test_rc_icons_are_the_boopface_logo_the_installer_loads(self) -> None:
        html = (RC_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="assets/apple-touch-icon.png"', html)
        self.assertIn('href="assets/favicon-32.png"', html)
        self.assertIn('href="assets/icon-192.png"', html)
        self.assertIn('href="assets/tchiko-icon.svg"', html)
        self.assertIn('src="assets/apple-touch-icon.png"', html)

        manifest = (RC_ROOT / "manifest.webmanifest").read_text(encoding="utf-8")
        for name in ("icon-192.png", "icon-512.png", "icon-maskable-192.png", "icon-maskable-512.png", "tchiko-icon.svg"):
            self.assertIn(f"assets/{name}", manifest)

        sw = (RC_ROOT / "sw.js").read_text(encoding="utf-8")
        for name in list(RC_PNG_ICONS) + ["tchiko-icon.svg"]:
            self.assertIn(f"./assets/{name}", sw)

        for name, size in RC_PNG_ICONS.items():
            path = RC_ROOT / "assets" / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(_png_size(path), size, name)
            self.assertGreater(path.stat().st_size, 400, name)

        official_path = PROJECT_ROOT / "assets" / "tchiko-logo.svg"
        rc_svg_path = RC_ROOT / "assets" / "tchiko-icon.svg"
        self.assertTrue(official_path.is_file())
        self.assertTrue(rc_svg_path.is_file())
        official = official_path.read_text(encoding="utf-8")
        rc_svg = rc_svg_path.read_text(encoding="utf-8")
        # Require the BoopFace Cairo export rather than a byte-identical copy of
        # a file self-test can regenerate.
        for label, svg in (("desktop", official), ("rc", rc_svg)):
            self.assertIn('viewBox="0 0 360 340"', svg, label)
            self.assertIn("<svg", svg, label)
            self.assertNotIn('id="head"', svg, label)
            self.assertNotIn("stroke-dasharray", svg, label)
            self.assertGreater(len(svg), 1000, label)

    def test_install_desktop_places_named_icon_files(self) -> None:
        makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("install-desktop:", makefile)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = os.environ.copy()
            env["HOME"] = str(home)
            completed = subprocess.run(
                ["make", "install-desktop"],
                cwd=PROJECT_ROOT,
                env=env,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
            for size in DESKTOP_ICON_SIZES:
                dest = home / f".local/share/icons/hicolor/{size}x{size}/apps/tchiko-assistant.png"
                self.assertTrue(dest.is_file(), dest)
                self.assertEqual(_png_size(dest), (size, size), dest.name)
                src = PROJECT_ROOT / "assets" / "icons" / f"tchiko-assistant-{size}.png"
                self.assertEqual(dest.read_bytes(), src.read_bytes(), dest.name)
            svg = home / ".local/share/icons/hicolor/scalable/apps/tchiko-assistant.svg"
            self.assertTrue(svg.is_file())
            self.assertEqual(svg.read_bytes(), (PROJECT_ROOT / "assets" / "tchiko-logo.svg").read_bytes())
            desktop = home / ".local/share/applications/Tchiko-Assistant.desktop"
            self.assertTrue(desktop.is_file())
            desktop_text = desktop.read_text(encoding="utf-8")
            self.assertIn("Icon=tchiko-assistant", desktop_text)
            self.assertIn(f"Exec={PROJECT_ROOT}/run_tchiko.sh", desktop_text)


class TestSettingsLiveModeTab(unittest.TestCase):
    def test_desktop_settings_puts_live_mode_on_its_own_page(self) -> None:
        src = (PROJECT_ROOT / "tchiko" / "settings_window.py").read_text(encoding="utf-8")
        self.assertIn('("live", "audio-input-microphone-symbolic", "Live Mode", self._build_live_page)', src)
        self.assertIn("def _build_live_page", src)
        companion = src.split("def _build_companion_page", 1)[1].split("def _build_live_page", 1)[0]
        live = src.split("def _build_live_page", 1)[1].split("def open_page", 1)[0]
        self.assertIn("self.size_scale", companion)
        self.assertNotIn("self.voice_enabled_switch", companion)
        self.assertNotIn("self.live_command_path_combo", companion)
        self.assertNotIn("self.speech_path_combo", companion)
        self.assertIn("self.voice_enabled_switch", live)
        self.assertIn("NVIDIA NOCA (unmatched tasks)", live)
        self.assertIn("Gemini STT and TTS", live)
        self.assertIn("self.vision_model_combo", live)

    def test_rc_settings_keep_live_mode_and_companion_apart(self) -> None:
        html = (PROJECT_ROOT / "rc" / "index.html").read_text(encoding="utf-8")
        live = html.split('id="settings-panel-live"', 1)[1].split('id="settings-panel-companion"', 1)[0]
        companion = html.split('id="settings-panel-companion"', 1)[1].split('id="settings-panel-remote"', 1)[0]
        self.assertIn('id="set-live-enabled"', live)
        self.assertIn('id="set-live-command-path"', live)
        self.assertIn('id="set-speech-path"', live)
        self.assertIn('id="set-size"', companion)
        self.assertNotIn('id="set-live-enabled"', companion)
        self.assertNotIn('id="set-speech-path"', companion)


def _gtk_ready() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check()[0] if hasattr(Gtk, "init_check") else True)
    except Exception:
        return False


@unittest.skipUnless(_gtk_ready(), "GTK display is required")
class TestSettingsLiveModeWindow(unittest.TestCase):
    def test_live_and_companion_pages_are_separate_and_keep_saved_values(self) -> None:
        import json
        import tempfile

        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk

        from tchiko.config_manager import ConfigManager
        from tchiko.settings_window import TchikoSettingsWindow
        from tchiko.ui_theme import APP_ICON_PATH

        self.assertTrue(APP_ICON_PATH.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "ghost_widget": {"size": 155, "theme": "phantom_cyan"},
                        "live_mode": {"enabled": True, "command_path": "noca"},
                        "voice": {"enabled": True, "speech_path": "gemini", "backend": "vllm"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = ConfigManager(cfg_path)
            window = TchikoSettingsWindow(cfg)
            try:
                window.show_all()
                icons = Gtk.Window.get_default_icon_list()
                self.assertTrue(icons)
                self.assertEqual(icons[0].get_width(), 512)
                self.assertEqual(icons[0].get_height(), 512)
                self.assertIn("live", window._nav_buttons)
                self.assertIn("companion", window._nav_buttons)
                window.open_page("live")
                self.assertEqual(window.stack.get_visible_child_name(), "live")
                self.assertTrue(window.voice_enabled_switch.get_active())
                self.assertEqual(window.live_command_path_combo.get_active_id(), "noca")
                self.assertEqual(window.speech_path_combo.get_active_id(), "gemini")
                window.open_page("companion")
                self.assertEqual(window.stack.get_visible_child_name(), "companion")
                self.assertEqual(int(window.size_scale.get_value()), 155)
            finally:
                window.destroy()


if __name__ == "__main__":
    unittest.main()

