"""Tchiko RC pairing window (`tchiko/remote/pair_window.py`).

Displays the generated Tchiko Sigil (circular pairing pattern), a QR code that opens the
web app address on a phone, one-step link copy, live expiry countdown, and active remote connection status with the
6-digit end-to-end Safety Code and disconnect/unpair controls.
"""

from __future__ import annotations

import html
import threading
from typing import Any, Dict, Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

from .. import ui_theme as ui
from . import qr
from .service import PAIR_TTL_SEC, PairingSession, RemoteControlService

QR_TARGET_PX = 144  # logical size the web-app QR code is fitted to (whole modules only)


class TchikoPairWindow(Gtk.Window):
    """Desktop pairing & remote session manager for Tchiko RC."""

    def __init__(
        self,
        service: RemoteControlService,
        on_open_tunnel_settings: Optional[Any] = None,
    ) -> None:
        super().__init__(title="Tchiko RC — Remote Control")
        self.service = service
        self._on_open_tunnel_settings = on_open_tunnel_settings
        self._current_session: Optional[PairingSession] = None
        self._tick_id: Optional[int] = None
        self._qr_url: Optional[str] = None
        self._syncing_tunnel_switch = False
        self._installing_cf = False

        ui.apply_theme()
        self.get_style_context().add_class("tchiko-window")
        ui.enable_frosted_window(self)
        self.set_default_size(490, 740)
        self.set_size_request(360, 480)
        self.set_resizable(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_keep_above(True)
        self.connect("delete-event", self._on_delete_event)
        self.connect("show", self._on_show)
        self.connect("hide", self._on_hide)

        self._build_ui()

    def _on_delete_event(self, _widget: Gtk.Widget, _event: Any) -> bool:
        self.hide()
        return True

    def _build_ui(self) -> None:
        hbar = Gtk.HeaderBar()
        hbar.set_show_close_button(True)
        hbar.set_title("Tchiko RC")
        hbar.set_subtitle("Encrypted Remote Control")
        hbar.get_style_context().add_class("tchiko-titlebar")
        self.set_titlebar(hbar)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.get_style_context().add_class("tchiko-root")
        root.set_margin_start(22)
        root.set_margin_end(22)
        root.set_margin_top(18)
        root.set_margin_bottom(20)

        # ── 3-Step Visual Progress Stepper (wraps smoothly when narrow) ──────
        stepper = Gtk.FlowBox()
        stepper.set_selection_mode(Gtk.SelectionMode.NONE)
        stepper.set_halign(Gtk.Align.CENTER)
        stepper.set_row_spacing(6)
        stepper.set_column_spacing(6)
        stepper.set_max_children_per_line(5)
        self._step_pills: Dict[str, Gtk.Label] = {}
        for idx, (key, txt) in enumerate((("tunnel", "1. Tunnel"), ("sigil", "2. Scan Sigil"), ("connected", "3. Connected"))):
            pill = ui.label(txt, "tchiko-stepper-pill")
            self._step_pills[key] = pill
            stepper.add(pill)
            if idx < 2:
                stepper.add(ui.label("›", "muted"))
        root.pack_start(stepper, False, False, 0)

        # ── Connection status card ───────────────────────────────────────────
        self.status_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.status_card.get_style_context().add_class("tchiko-card")
        self.status_card.get_style_context().add_class("tchiko-card-pad")

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.status_dot = Gtk.Label(xalign=0.0)
        self.status_dot.set_markup(f"<span foreground='{ui.TEXT_MUTED}'>●</span>")
        top_row.pack_start(self.status_dot, False, False, 0)

        st_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.status_title = ui.label("Waiting for Tchiko RC", "tchiko-row-title")
        self.status_sub = ui.label("Single encrypted connection · ECDH P-256 + AES-256-GCM", "dim")
        self.status_sub.set_ellipsize(Pango.EllipsizeMode.END)
        st_text.pack_start(self.status_title, False, False, 0)
        st_text.pack_start(self.status_sub, False, False, 0)
        top_row.pack_start(st_text, True, True, 0)
        self.status_card.pack_start(top_row, False, False, 0)

        self.conn_controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.safety_lbl = Gtk.Label(xalign=0.0)
        self.conn_controls.pack_start(self.safety_lbl, True, True, 0)

        self.disconnect_btn = Gtk.Button(label="Disconnect")
        self.disconnect_btn.get_style_context().add_class("tchiko-btn")
        self.disconnect_btn.connect("clicked", lambda *_: self.service.disconnect_active())
        self.conn_controls.pack_end(self.disconnect_btn, False, False, 0)

        self.unpair_btn = Gtk.Button(label="Unpair")
        self.unpair_btn.get_style_context().add_class("tchiko-btn")
        self.unpair_btn.connect("clicked", self._on_unpair_clicked)
        self.conn_controls.pack_end(self.unpair_btn, False, False, 0)

        self.conn_controls.set_no_show_all(True)
        self.status_card.pack_start(self.conn_controls, False, False, 0)
        root.pack_start(self.status_card, False, False, 0)

        # ── Tchiko Sigil card ────────────────────────────────────────────────
        sigil_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sigil_card.get_style_context().add_class("tchiko-card")
        sigil_card.get_style_context().add_class("tchiko-card-pad")

        sigil_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sigil_head.pack_start(ui.label("TCHIKO SIGIL  ·  ONE-STEP PAIR", "caption"), True, True, 0)
        self.ttl_lbl = ui.label("", "dim", xalign=1.0)
        sigil_head.pack_end(self.ttl_lbl, False, False, 0)
        sigil_card.pack_start(sigil_head, False, False, 0)

        self.sigil_image = Gtk.Image()
        self.sigil_image.set_halign(Gtk.Align.CENTER)
        sigil_card.pack_start(self.sigil_image, False, False, 0)

        self.ttl_bar = Gtk.ProgressBar()
        self.ttl_bar.set_fraction(1.0)
        sigil_card.pack_start(self.ttl_bar, False, False, 0)

        hint = ui.label(
            "Scan the QR code below with your phone to open the web app, then scan this "
            "Tchiko Sigil. Each sigil is single-use and pairs one device at a time.",
            "dim",
            xalign=0.5,
            wrap=True,
        )
        hint.set_justify(Gtk.Justification.CENTER)
        sigil_card.pack_start(hint, False, False, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.CENTER)

        self.refresh_btn = Gtk.Button(label="New Sigil")
        self.refresh_btn.get_style_context().add_class("tchiko-btn")
        self.refresh_btn.connect("clicked", lambda *_: self.regenerate_sigil())
        btn_row.pack_start(self.refresh_btn, False, False, 0)

        self.copy_link_btn = Gtk.Button(label="Copy One-Step Link")
        self.copy_link_btn.get_style_context().add_class("tchiko-primary")
        self.copy_link_btn.connect("clicked", self._on_copy_one_step_link)
        btn_row.pack_start(self.copy_link_btn, False, False, 0)

        sigil_card.pack_start(btn_row, False, False, 0)
        root.pack_start(sigil_card, False, False, 0)

        # ── Cloudflare Tunnel card (External Access) ─────────────────────────
        self.tunnel_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.tunnel_card.get_style_context().add_class("tchiko-card")
        self.tunnel_card.get_style_context().add_class("tchiko-card-pad")

        tun_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.tunnel_dot = Gtk.Label(xalign=0.0)
        self.tunnel_dot.set_markup(f"<span foreground='{ui.TEXT_MUTED}'>●</span>")
        tun_row.pack_start(self.tunnel_dot, False, False, 0)

        tun_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.tunnel_title = ui.label("Cloudflare Tunnel · Outside Network", "tchiko-row-title")
        self.tunnel_sub = ui.label("Off · Local network (LAN) only", "dim")
        self.tunnel_sub.set_ellipsize(Pango.EllipsizeMode.END)
        tun_text.pack_start(self.tunnel_title, False, False, 0)
        tun_text.pack_start(self.tunnel_sub, False, False, 0)
        tun_row.pack_start(tun_text, True, True, 0)

        self.tunnel_switch = Gtk.Switch()
        self.tunnel_switch.set_valign(Gtk.Align.CENTER)
        self.tunnel_switch.connect("notify::active", self._on_tunnel_switch_toggled)
        tun_row.pack_end(self.tunnel_switch, False, False, 0)

        if self._on_open_tunnel_settings is not None:
            token_btn = Gtk.Button(label="Token…")
            token_btn.get_style_context().add_class("tchiko-btn")
            token_btn.set_valign(Gtk.Align.CENTER)
            token_btn.set_tooltip_text("Configure Cloudflare Tunnel token in Settings")
            token_btn.connect("clicked", lambda *_: self._on_open_tunnel_settings())
            tun_row.pack_end(token_btn, False, False, 0)

        self.tunnel_card.pack_start(tun_row, False, False, 0)

        self.tunnel_install_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.tunnel_install_hint = ui.label("Install cloudflared (~35 MB, no sudo) for one-click external access.", "dim", wrap=True)
        self.tunnel_install_row.pack_start(self.tunnel_install_hint, True, True, 0)
        self.install_cf_btn = Gtk.Button(label="Install cloudflared")
        self.install_cf_btn.get_style_context().add_class("tchiko-primary")
        self.install_cf_btn.set_valign(Gtk.Align.CENTER)
        self.install_cf_btn.connect("clicked", self._on_install_cloudflared)
        self.tunnel_install_row.pack_end(self.install_cf_btn, False, False, 0)
        self.tunnel_install_row.set_no_show_all(True)
        self.tunnel_card.pack_start(self.tunnel_install_row, False, False, 0)

        root.pack_start(self.tunnel_card, False, False, 0)

        # ── Web app QR card ──────────────────────────────────────────────────
        addr_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        addr_card.get_style_context().add_class("tchiko-card")
        addr_card.get_style_context().add_class("tchiko-card-pad")

        self.qr_image = Gtk.Image()
        self.qr_image.set_valign(Gtk.Align.CENTER)
        addr_card.pack_start(self.qr_image, False, False, 0)

        addr_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        addr_text.set_valign(Gtk.Align.CENTER)
        self.addr_caption = ui.label("SCAN TO OPEN WEB APP", "caption")
        addr_text.pack_start(self.addr_caption, False, False, 0)
        self.addr_url_lbl = ui.label("", "dim")
        self.addr_url_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        addr_text.pack_start(self.addr_url_lbl, False, False, 0)
        addr_text.pack_start(
            ui.label(
                "Point your phone camera at this code to open Tchiko RC in the browser.",
                "dim",
                wrap=True,
            ),
            False,
            False,
            0,
        )
        self.copy_url_btn = Gtk.Button(label="Copy Address")
        self.copy_url_btn.get_style_context().add_class("tchiko-btn")
        self.copy_url_btn.set_halign(Gtk.Align.START)
        self.copy_url_btn.connect("clicked", self._on_copy_url)
        addr_text.pack_start(self.copy_url_btn, False, False, 0)
        addr_card.pack_start(addr_text, True, True, 0)
        root.pack_start(addr_card, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.add(root)
        self.add(scroller)

    # ── Lifecycle & rendering ────────────────────────────────────────────────
    def _on_show(self, *_args: Any) -> None:
        self.service.start()
        threading.Thread(
            target=self.service.ensure_tunnel_for_token,
            kwargs={"wait_timeout": 0.0},
            name="tchiko-cf-check",
            daemon=True,
        ).start()
        self._ensure_sigil()
        self.refresh_status(self.service.status_snapshot())
        if self._tick_id is None:
            self._tick_id = GLib.timeout_add(500, self._on_tick)

    def _on_hide(self, *_args: Any) -> None:
        if self._tick_id is not None:
            GLib.source_remove(self._tick_id)
            self._tick_id = None

    def _ensure_sigil(self) -> None:
        session = self.service.get_or_create_pairing()
        if session is not self._current_session:
            self._current_session = session
            self._render_sigil(session)

    def regenerate_sigil(self) -> None:
        session = self.service.new_pairing_session()
        self._current_session = session
        self._render_sigil(session)
        self._update_countdown()

    def _render_sigil(self, session: PairingSession) -> None:
        logical = 250
        scale = ui.safe_scale_factor(self)
        svg_bytes = session.svg(size=logical * scale).encode("utf-8")
        try:
            loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
            loader.write(svg_bytes)
            loader.close()
            pixbuf = loader.get_pixbuf()
            if pixbuf is not None:
                ui.set_hidpi_pixbuf(self.sigil_image, pixbuf, logical)
        except Exception:
            self.sigil_image.clear()

    def _render_url_qr(self, url: str) -> None:
        """Show `url` as a QR code (re-rendered only when the address changes)."""
        if not url or url == self._qr_url:
            return
        self._qr_url = url
        self.qr_image.set_tooltip_text(url)
        try:
            matrix = qr.encode(url, ec="M")
        except ValueError:
            self.qr_image.clear()
            return
        modules = len(matrix) + 2 * 4  # symbol + quiet zone
        module_px = max(2, QR_TARGET_PX // modules)
        logical = modules * module_px
        scale = ui.safe_scale_factor(self)
        svg_bytes = qr.render_svg(matrix, module_px=module_px * scale).encode("utf-8")
        try:
            loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
            loader.write(svg_bytes)
            loader.close()
            pixbuf = loader.get_pixbuf()
            if pixbuf is not None:
                ui.set_hidpi_pixbuf(self.qr_image, pixbuf, logical)
        except Exception:
            self.qr_image.clear()

    def _on_tick(self) -> bool:
        if not self.get_visible():
            self._tick_id = None
            return False
        self._update_countdown()
        return True

    def _update_countdown(self) -> None:
        session = self._current_session
        if session is None or not session.active:
            # Automatically mint a fresh sigil once the old one expires or gets consumed.
            self.regenerate_sigil()
            return
        rem = session.remaining_sec
        self.ttl_bar.set_fraction(max(0.0, min(1.0, rem / PAIR_TTL_SEC)))
        self.ttl_lbl.set_text(f"{int(round(rem))}s")

    def refresh_status(self, snapshot: Dict[str, Any]) -> None:
        """Update the UI from a `RemoteControlService.status_snapshot()` dict (main-thread safe)."""
        GLib.idle_add(self._apply_status, snapshot)

    def _apply_status(self, snapshot: Dict[str, Any]) -> bool:
        primary_url = str(snapshot.get("primary_url", ""))
        self._render_url_qr(primary_url)
        self._apply_tunnel_status(snapshot.get("tunnel") or {}, primary_url)
        connected = bool(snapshot.get("connected"))
        paired = bool(snapshot.get("paired"))

        ctx = self.status_card.get_style_context()
        ctx.remove_class("tchiko-hero-ok")
        ctx.remove_class("tchiko-hero-review")

        if connected:
            ctx.add_class("tchiko-hero-ok")
            dev = snapshot.get("device_name") or "Remote Browser"
            ip = snapshot.get("peer_ip") or ""
            code = snapshot.get("safety_code") or ""
            self.status_dot.set_markup(f"<span foreground='{ui.SUCCESS}'>●</span>")
            self.status_title.set_text(f"Connected · {dev}")
            self.status_sub.set_text(f"{ip} · End-to-end encrypted channel active")
            self.safety_lbl.set_markup(
                f"<span size='small' foreground='{ui.TEXT_MUTED}'>SAFETY CODE  </span>"
                f"<span font_family='{ui.PANGO_MONO}' weight='bold' foreground='{ui.TEXT}'>"
                f"{html.escape(code)}</span>"
            )
            self.disconnect_btn.show()
            self.unpair_btn.show()
            self.conn_controls.set_no_show_all(False)
            self.conn_controls.show_all()
            self.conn_controls.set_no_show_all(True)
        elif paired:
            dev = snapshot.get("device_name") or "Paired device"
            self.status_dot.set_markup(f"<span foreground='{ui.WARNING}'>●</span>")
            self.status_title.set_text(f"Paired · {dev} (offline)")
            self.status_sub.set_text("Will reconnect automatically, or scan a new sigil to replace it.")
            self.safety_lbl.set_markup(
                f"<span size='small' foreground='{ui.TEXT_MUTED}'>1 device paired</span>"
            )
            self.conn_controls.set_no_show_all(False)
            self.conn_controls.show_all()
            self.disconnect_btn.hide()
            self.conn_controls.set_no_show_all(True)
        else:
            self.status_dot.set_markup(f"<span foreground='{ui.TEXT_MUTED}'>●</span>")
            self.status_title.set_text("Ready to pair")
            self.status_sub.set_text("Single encrypted connection · ECDH P-256 + AES-256-GCM")
            self.conn_controls.hide()

        if self._current_session is not None and self._current_session.used and self.get_visible():
            self.regenerate_sigil()
        tunnel_state = str((snapshot.get("tunnel") or {}).get("state") or "stopped")
        self._sync_stepper(tunnel_running=tunnel_state == "running", paired=paired, connected=connected)
        return False

    def _sync_stepper(self, *, tunnel_running: bool, paired: bool, connected: bool) -> None:
        pills = getattr(self, "_step_pills", None)
        if not pills:
            return
        states = {
            "tunnel": "done" if tunnel_running else "active",
            "sigil": "done" if (paired or connected) else ("active" if tunnel_running else ""),
            "connected": "done" if connected else ("active" if paired else ""),
        }
        for key, cls_name in states.items():
            pill = pills.get(key)
            if pill is None:
                continue
            ctx = pill.get_style_context()
            ctx.remove_class("active")
            ctx.remove_class("done")
            if cls_name:
                ctx.add_class(cls_name)

    def _apply_tunnel_status(self, tunnel: Dict[str, Any], primary_url: str) -> None:
        state = str(tunnel.get("state") or "stopped")
        installed = bool(tunnel.get("installed", False))
        pub_url = str(tunnel.get("public_url") or "")
        err = str(tunnel.get("error") or "")
        mode = str(tunnel.get("mode") or "quick")
        active = state in ("starting", "running")

        self._syncing_tunnel_switch = True
        try:
            self.tunnel_switch.set_sensitive(installed and not self._installing_cf)
            if self.tunnel_switch.get_active() != active:
                self.tunnel_switch.set_active(active)
        finally:
            self._syncing_tunnel_switch = False

        if not installed:
            self.tunnel_dot.set_markup(f"<span foreground='{ui.WARNING}'>●</span>")
            self.tunnel_sub.set_text("cloudflared binary not found")
            self.tunnel_sub.set_tooltip_text(err or "Install cloudflared to expose Tchiko RC outside your network.")
            self.tunnel_install_row.set_no_show_all(False)
            self.tunnel_install_row.show_all()
            self.tunnel_install_row.set_no_show_all(True)
        else:
            self.tunnel_install_row.hide()
            if state == "running":
                self.tunnel_dot.set_markup(f"<span foreground='{ui.SUCCESS}'>●</span>")
                mode_lbl = "Quick Tunnel" if mode == "quick" else "Named Tunnel"
                if pub_url:
                    sub = f"Live ({mode_lbl}) · {pub_url}"
                elif mode == "named":
                    sub = "Live (Named Tunnel) · Set Public URL in Settings for custom QR"
                else:
                    sub = f"Live ({mode_lbl})"
                self.tunnel_sub.set_text(sub)
                self.tunnel_sub.set_tooltip_text(pub_url or sub)
            elif state == "starting":
                self.tunnel_dot.set_markup(f"<span foreground='{ui.WARNING}'>●</span>")
                self.tunnel_sub.set_text(err or "Starting Cloudflare Tunnel…")
                self.tunnel_sub.set_tooltip_text(err or "Connecting to Cloudflare edge…")
            elif state == "error":
                self.tunnel_dot.set_markup(f"<span foreground='{ui.DANGER}'>●</span>")
                self.tunnel_sub.set_text(err or "Cloudflare Tunnel error")
                self.tunnel_sub.set_tooltip_text(err or "Cloudflare Tunnel error")
            else:
                self.tunnel_dot.set_markup(f"<span foreground='{ui.TEXT_MUTED}'>●</span>")
                self.tunnel_sub.set_text("Off · Local network (LAN) only")
                self.tunnel_sub.set_tooltip_text("Enable to access Tchiko RC from outside your local network.")

        if state == "running" and pub_url:
            self.addr_caption.set_text("SCAN TO OPEN WEB APP · CLOUDFLARE TUNNEL")
        else:
            self.addr_caption.set_text("SCAN TO OPEN WEB APP · LOCAL NETWORK")
        self.addr_url_lbl.set_text(primary_url)
        self.addr_url_lbl.set_tooltip_text(primary_url)

    # ── Actions ──────────────────────────────────────────────────────────────
    def _on_tunnel_switch_toggled(self, switch: Gtk.Switch, _pspec: Any) -> None:
        if self._syncing_tunnel_switch:
            return
        want = bool(switch.get_active())

        def _worker() -> None:
            if want:
                self.service.start_tunnel(persist=True)
            else:
                self.service.stop_tunnel(persist=True)

        threading.Thread(target=_worker, daemon=True, name="tchiko-cf-toggle").start()

    def _on_install_cloudflared(self, btn: Gtk.Button) -> None:
        if self._installing_cf:
            return
        self._installing_cf = True
        btn.set_sensitive(False)
        btn.set_label("Installing…")
        self.tunnel_sub.set_text("Downloading cloudflared…")

        def _worker() -> None:
            ok, msg = self.service.install_cloudflared()

            def _done() -> bool:
                self._installing_cf = False
                btn.set_sensitive(True)
                btn.set_label("Install cloudflared")
                if ok:
                    self.tunnel_sub.set_text("Installed! Starting Cloudflare Tunnel…")
                    self.service.start_tunnel(persist=True)
                else:
                    self.tunnel_sub.set_text(msg)
                    self.tunnel_sub.set_tooltip_text(msg)
                self._apply_status(self.service.status_snapshot())
                return False

            GLib.idle_add(_done)

        threading.Thread(target=_worker, daemon=True, name="tchiko-cf-install").start()

    def _on_copy_url(self, btn: Gtk.Button) -> None:
        url = self.service.primary_url()
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(url, -1)
        btn.set_label("Copied!")
        GLib.timeout_add(1600, lambda: (btn.set_label("Copy Address"), False)[1])

    def _on_copy_one_step_link(self, _btn: Gtk.Button) -> None:
        self._ensure_sigil()
        if self._current_session is None:
            return
        link = f"{self.service.primary_url()}/#pair={self._current_session.pair_fragment()}"
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(link, -1)
        self.copy_link_btn.set_label("Copied!")
        GLib.timeout_add(1600, lambda: (self.copy_link_btn.set_label("Copy One-Step Link"), False)[1])

    def _on_unpair_clicked(self, *_args: Any) -> None:
        self.service.revoke_pairing()
        self.regenerate_sigil()
