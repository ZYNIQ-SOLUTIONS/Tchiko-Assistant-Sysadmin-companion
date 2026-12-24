# Tchiko Assistant — Troubleshooting Runbook

## 1. `TypeError: Couldn't find foreign struct converter for 'cairo.Context'`
- **Cause:** `python3-gi-cairo` is not installed on the host.
- **Status:** Fixed in v2.0+ — Tchiko renders all Cairo surfaces (`SvgGhostRenderer`, `RingGauge`, `_BubbleTail`, `LearningCurveChart`) through `ui_theme.surface_to_pixbuf()` with an automatic in-memory fallback.
- **Optional speedup:** Install `sudo apt install python3-gi-cairo` to enable zero-copy `Gdk.pixbuf_get_from_surface`.

## 2. Companion Window Won't Move or Stay Above on Wayland
- **Cause:** GNOME Wayland restricts client-side `Gtk.Window.move()` and `set_keep_above()`.
- **Fix:** `run_tchiko.sh` sets `GDK_BACKEND=x11,wayland` to run via XWayland. Verify `DISPLAY` is exported (`echo $DISPLAY`).

## 3. Global Hotkey (`Super+Shift+T`) or System Tray Not Showing
- Global hotkey requires `gir1.2-keybinder-3.0`: `sudo apt install gir1.2-keybinder-3.0`.
- System tray requires `gir1.2-ayatanaappindicator3-0.1` (and Ubuntu AppIndicators GNOME extension): `sudo apt install gir1.2-ayatanaappindicator3-0.1`.

## 4. Corrupted `config/settings.json`
- Run `python3 main.py --validate-config` to verify schema validity.
- If `settings.json` is truncated/invalid JSON, Tchiko automatically falls back to **safe supervised mode** (`approve_all_system_permissions: false`, `terminal_sandbox: true`) rather than permissive defaults.

## 5. Tchiko RC Browser TLS Warning
- Self-signed LAN certs show a one-time browser warning.
- For zero-warning HTTPS, provision a Let's Encrypt cert or pass custom PEM files:
  ```bash
  python3 main.py --remote --rc-tls-cert /etc/letsencrypt/live/host/fullchain.pem --rc-tls-key /etc/letsencrypt/live/host/privkey.pem
  ```

## 6. Live Mode rows stay Down
- Open Chat and read the Live Mode monitor. A **Down** row means that check failed: missing recorder or playback tool, unreachable STT/TTS/VLM/verifier server, missing clone sample, or no desktop input backend.
- Start each default server in its own terminal: `./scripts/serve_live_stack.sh stt`, then `tts`, `vlm`, and `verify`. Those commands need vLLM and an NVIDIA GPU, and they can download an uncached model. `./run_tchiko.sh` starts the same servers only when the weights are already cached; it does not download models.
- Place a 10–30 s clone WAV at `config/voice_sample.wav` if the Clone sample row is Down.
- Details: [`docs/LIVE_MODE.md`](LIVE_MODE.md).

## 7. Inspecting Security & Audit Trail
- Run `/audit-log` in chat or inspect `config/audit_log.jsonl` (mode `0600`) for every executed/blocked shell command and file mutation.
- Run `/rollback list` or `/undo` to revert any file write/patch recorded in `config/action_ledger.json`.
