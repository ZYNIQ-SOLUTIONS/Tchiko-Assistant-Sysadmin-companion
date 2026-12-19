"""BoopFace-Powered Procedural Cairo & SVG Renderer for Tchiko Assistant.

Renders the **BoopFace** floating companion avatar with:
- Layered obsidian/velvet/porcelain/crimson superellipse ("squircle") chassis with
  side ear-pods, top specular rim light, and a recessed glossy OLED visor screen
- Spring-coupled top antenna with metallic collar, glowing bobble & pulsing halo
- Expressive luminous dual eyes with soft glow, specular catchlights, independent
  eyelid clipping, natural blinking, pointer-following gaze, cheek blushes,
  talking voice-bar animation, and distinct FX per mood
- Real **Spring Jelly Squash-and-Stretch Physics** (`squish_x`, `squish_y`)
- Fast zero-copy `Gdk.pixbuf_get_from_surface` rendering (with PNG fallback) plus
  lossless `.svg` export (`assets/tchiko-*.svg`, `landing/assets/tchiko-*.svg`).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

try:
    import cairo
except ImportError:  # headless RC / CI can import emotion names without pycairo
    cairo = None  # type: ignore[assignment]


def cairo_available() -> bool:
    """Return True when the desktop Cairo renderer can draw."""
    return cairo is not None


def _require_cairo() -> Any:
    if cairo is None:
        raise RuntimeError("pycairo is required for the desktop renderer")
    return cairo


THEMES: Dict[str, Dict[str, Tuple[float, float, float]]] = {
    "phantom_cyan": {
        # BoopFace Obsidian Metal (Default: dark obsidian head, luminous white eyes, crimson antenna)
        "head_top": (0.14, 0.16, 0.22),
        "head_mid": (0.07, 0.08, 0.11),
        "head_bottom": (0.03, 0.04, 0.06),
        "visor_top": (0.04, 0.05, 0.08),
        "visor_bottom": (0.015, 0.02, 0.035),
        "rim": (0.34, 0.39, 0.50),
        "eye": (0.98, 0.99, 1.00),
        "eye_glow": (0.70, 0.86, 1.00),
        "accent": (0.90, 0.28, 0.30),
        "aura": (0.90, 0.28, 0.30),
        "blush": (0.96, 0.42, 0.48),
    },
    "astral_violet": {
        # BoopFace Velvet Slate (Deep slate-indigo head, ice-white eyes, violet-crimson glow)
        "head_top": (0.18, 0.20, 0.30),
        "head_mid": (0.09, 0.10, 0.17),
        "head_bottom": (0.04, 0.05, 0.09),
        "visor_top": (0.05, 0.05, 0.11),
        "visor_bottom": (0.02, 0.02, 0.05),
        "rim": (0.44, 0.48, 0.68),
        "eye": (0.97, 0.98, 1.00),
        "eye_glow": (0.76, 0.62, 1.00),
        "accent": (0.88, 0.26, 0.42),
        "aura": (0.72, 0.36, 0.96),
        "blush": (0.94, 0.44, 0.64),
    },
    "emerald_matrix": {
        # BoopFace Porcelain Glaze (Crisp ceramic white chassis, dark obsidian visor, glowing mint eyes)
        "head_top": (1.00, 1.00, 1.00),
        "head_mid": (0.92, 0.94, 0.97),
        "head_bottom": (0.80, 0.84, 0.89),
        "visor_top": (0.09, 0.11, 0.15),
        "visor_bottom": (0.04, 0.05, 0.08),
        "rim": (0.68, 0.73, 0.82),
        "eye": (0.96, 1.00, 0.98),
        "eye_glow": (0.24, 0.85, 0.62),
        "accent": (0.92, 0.24, 0.26),
        "aura": (0.24, 0.81, 0.56),
        "blush": (0.96, 0.46, 0.52),
    },
    "solar_gold": {
        # BoopFace Crimson Carbon (Deep crimson-charcoal head, warm white eyes, amber-gold antenna)
        "head_top": (0.28, 0.10, 0.12),
        "head_mid": (0.14, 0.05, 0.07),
        "head_bottom": (0.07, 0.025, 0.035),
        "visor_top": (0.07, 0.03, 0.045),
        "visor_bottom": (0.03, 0.015, 0.02),
        "rim": (0.62, 0.24, 0.28),
        "eye": (1.00, 0.98, 0.93),
        "eye_glow": (0.98, 0.72, 0.28),
        "accent": (0.96, 0.65, 0.14),
        "aura": (0.96, 0.65, 0.14),
        "blush": (0.98, 0.46, 0.36),
    },
}

EMOTION_LIST: List[str] = [
    "idle",
    "happy",       # Smiling crescent eyes + rosy blush + bouncy hop
    "roar",        # Wide surprised eyes + shockwave puff
    "wing_slash",  # Playful tumble spin
    "excited",     # Wide bright starry eyes + energetic bounce
    "thinking",    # Curious narrowed inspect eyes + head tilt + scanner
    "executing",   # Alternating wave eyes + sleek orbital progress arc
    "sleepy",      # Soft sleep slits + floating Zs
    "dizzy",       # Wobbly spin eyes
]

EMOTION_COLORS: Dict[str, Tuple[float, float, float]] = {
    "idle": (0.90, 0.28, 0.30),
    "happy": (0.24, 0.81, 0.56),
    "roar": (0.96, 0.65, 0.14),
    "wing_slash": (0.90, 0.28, 0.30),
    "excited": (0.22, 0.74, 0.97),
    "thinking": (0.96, 0.65, 0.14),
    "executing": (0.90, 0.28, 0.30),
    "surprised": (1.00, 1.00, 1.00),
    "dizzy": (0.88, 0.22, 0.34),
    "sleepy": (0.45, 0.50, 0.62),
    "alert": (0.98, 0.20, 0.20),
}


def _squircle_points(
    cx: float, cy: float, rx: float, ry: float, power: float = 4.0, steps: int = 84
) -> List[Tuple[float, float]]:
    """Generate smooth BoopFace superellipse perimeter points."""
    pts: List[Tuple[float, float]] = []
    exp = 2.0 / power
    for i in range(steps):
        theta = (i / steps) * 2.0 * math.pi
        ct = math.cos(theta)
        st = math.sin(theta)
        x = cx + rx * math.copysign(abs(ct) ** exp, ct)
        y = cy + ry * math.copysign(abs(st) ** exp, st)
        pts.append((x, y))
    return pts


def _trace_poly(cr: Any, pts: List[Tuple[float, float]]) -> None:
    cr.move_to(pts[0][0], pts[0][1])
    for px, py in pts[1:]:
        cr.line_to(px, py)
    cr.close_path()


# Precompute unit-space squircles once to avoid trig work every frame.
_HEAD_PTS = _squircle_points(0.0, 4.0, 82.0, 75.0, power=4.0, steps=84)
_VISOR_PTS = _squircle_points(0.0, 7.0, 68.0, 56.0, power=4.2, steps=72)


class SvgGhostRenderer:
    """Renders Tchiko using the upgraded BoopFace squircle robot avatar in pure Cairo + SVG."""

    def __init__(self) -> None:
        self.phase: float = 0.0
        self.look_x: float = 0.0
        self.look_y: float = 0.0
        self.target_look_x: float = 0.0
        self.target_look_y: float = 0.0
        self.vel_x: float = 0.0
        self.vel_y: float = 0.0
        self.spin_angle: float = 0.0
        self.shockwave_prog: float = 0.0
        self.squish_boost: float = 0.0
        self.hovered: bool = False
        self.speaking: bool = False
        self.listening: bool = False
        self.state: str = "idle"
        self.emotion_ttl: float = 0.0
        self.idle_seconds: float = 0.0
        self.pet_accumulator: float = 0.0
        # BoopFace-specific blink, hover lift & antenna spring state
        self._blink_timer: float = 2.4
        self._blink_amount: float = 0.0
        self._hover_blend: float = 0.0
        self._speak_blend: float = 0.0
        self._listen_blend: float = 0.0
        self._antenna_x: float = 0.0
        self._antenna_vx: float = 0.0
        # Edge wall-peek state (-1 = left wall, +1 = right wall, 0 = none)
        self.peek_side: int = 0
        self.peek_progress: float = 0.0
        self.target_peek: float = 0.0

    def set_emotion(self, emotion: str, duration: float = 4.0) -> None:
        """Trigger an expressive BoopFace mood and spring bounce."""
        self.state = emotion
        self.emotion_ttl = duration
        self.squish_boost = 0.22 if emotion in ("roar", "excited", "happy", "surprised") else 0.12
        if emotion == "roar":
            self.shockwave_prog = 0.01
        elif emotion == "wing_slash":
            self.spin_angle = 0.01
        if emotion != "sleepy":
            self.idle_seconds = 0.0

    def trigger_boop_squish(self) -> None:
        """Apply an instant elastic squeeze impulse when clicked/booped."""
        self.squish_boost = 0.28
        self._antenna_vx += 20.0

    def apply_drag_velocity(self, dx: float, dy: float) -> None:
        """Feed drag velocity so the head tilts and the antenna sways."""
        self.vel_x = max(-30.0, min(30.0, self.vel_x * 0.6 + dx * 0.4))
        self.vel_y = max(-24.0, min(24.0, self.vel_y * 0.6 + dy * 0.4))
        self.idle_seconds = 0.0

    def register_petting(self, motion_delta: float) -> None:
        """Hover-rubbing squishes the BoopFace head & triggers happy/excited expressions."""
        self.idle_seconds = 0.0
        self.squish_boost = min(0.24, self.squish_boost + abs(motion_delta) * 0.004)
        self.pet_accumulator = min(100.0, self.pet_accumulator + abs(motion_delta) * 0.52)
        if self.pet_accumulator > 34.0 and self.state not in ("excited", "roar", "wing_slash", "executing"):
            self.set_emotion("excited", duration=4.0)
            self.pet_accumulator = 0.0
        elif self.pet_accumulator > 15.0 and self.state == "idle":
            self.set_emotion("happy", duration=2.6)

    def step(self, dt: float, speed: float = 1.0) -> None:
        """Advance spring-jelly physics, blinking, antenna sway, hover/speak blends, and mood timers."""
        speed_mult = (
            0.45
            if self.state == "sleepy"
            else (1.65 if self.state in ("excited", "happy", "executing", "roar", "wing_slash") else 1.0)
        )
        self.phase += dt * 3.8 * speed * speed_mult

        self.look_x += (self.target_look_x - self.look_x) * min(1.0, dt * 11.0)
        self.look_y += (self.target_look_y - self.look_y) * min(1.0, dt * 11.0)

        target_hover = 1.0 if self.hovered else 0.0
        self._hover_blend += (target_hover - self._hover_blend) * min(1.0, dt * 10.0)
        target_speak = 1.0 if self.speaking else 0.0
        self._speak_blend += (target_speak - self._speak_blend) * min(1.0, dt * 12.0)
        target_listen = 1.0 if self.listening else 0.0
        self._listen_blend += (target_listen - self._listen_blend) * min(1.0, dt * 10.0)

        # Smooth wall-peek transition (tucking behind the left/right screen edge)
        self.peek_progress += (self.target_peek - self.peek_progress) * min(1.0, dt * 8.5)
        if abs(self.peek_progress - self.target_peek) < 0.005:
            self.peek_progress = self.target_peek
        if self.peek_progress == 0.0 and self.target_peek == 0.0:
            self.peek_side = 0
        elif self.peek_progress > 0.05 and self.peek_side != 0 and not self.hovered:
            # Look curiously outward from behind the wall into the desktop
            self.target_look_x = -float(self.peek_side) * 0.85 * self.peek_progress
            self.target_look_y = math.sin(self.phase * 0.35) * 0.18 * self.peek_progress

        self.vel_x *= 0.82
        self.vel_y *= 0.82
        self.squish_boost *= 0.86
        self.pet_accumulator = max(0.0, self.pet_accumulator - dt * 8.0)

        # Antenna spring oscillator coupled to horizontal drag velocity
        target_ant = max(-22.0, min(22.0, -self.vel_x * 0.85))
        force_ant = (target_ant - self._antenna_x) * 145.0
        self._antenna_vx = (self._antenna_vx + force_ant * dt) * 0.86
        self._antenna_x += self._antenna_vx * dt

        # Natural periodic blinking when awake
        if self.state in ("idle", "thinking"):
            self._blink_timer -= dt
            if self._blink_timer <= 0.0:
                self._blink_amount = min(1.0, self._blink_amount + dt * 13.0)
                if self._blink_amount >= 1.0:
                    self._blink_timer = 3.2
            elif self._blink_amount > 0.0:
                self._blink_amount = max(0.0, self._blink_amount - dt * 11.0)
        else:
            self._blink_amount = 0.0

        if self.shockwave_prog > 0.0:
            self.shockwave_prog += dt * 1.4
            if self.shockwave_prog >= 1.0:
                self.shockwave_prog = 0.0 if self.state != "roar" else 0.01

        if self.spin_angle > 0.0 or self.state == "wing_slash":
            self.spin_angle += dt * 7.8
            if self.spin_angle >= 2.0 * math.pi:
                self.spin_angle = 0.0
                if self.state == "wing_slash":
                    self.state = "happy"
                    self.emotion_ttl = 2.0

        if self.emotion_ttl > 0:
            self.emotion_ttl = max(0.0, self.emotion_ttl - dt)
            if self.emotion_ttl == 0.0 and self.state not in ("executing", "thinking"):
                self.state = "idle"
                self.shockwave_prog = 0.0
        else:
            if not self.hovered and not self.speaking and self.state == "idle" and self.peek_progress < 0.1:
                self.idle_seconds += dt
                if self.idle_seconds > 38.0:
                    self.state = "sleepy"

    def render_to_pixbuf(
        self,
        width: int,
        height: int,
        theme_name: str = "phantom_cyan",
        opacity: float = 0.98,
        **_kwargs: Any,
    ) -> Any:
        """Render frame in pure Python Cairo and return a transparent GdkPixbuf.Pixbuf."""
        cairo_mod = _require_cairo()
        import gi

        gi.require_version("Gdk", "3.0")
        gi.require_version("GdkPixbuf", "2.0")

        w = max(64, int(width))
        h = max(64, int(height))
        surface = cairo_mod.ImageSurface(cairo_mod.FORMAT_ARGB32, w, h)
        cr = cairo_mod.Context(surface)
        self.draw(cr, width=w, height=h, theme_name=theme_name, opacity=opacity)
        from . import ui_theme as ui

        return ui.surface_to_pixbuf(surface, w, h)

    def export_to_svg(
        self,
        svg_path: str,
        width: int = 360,
        height: int = 340,
        theme_name: str = "phantom_cyan",
    ) -> str:
        """Export the exact BoopFace Cairo vector directly into a standalone .svg file."""
        cairo_mod = _require_cairo()
        surface = cairo_mod.SVGSurface(svg_path, float(width), float(height))
        cr = cairo_mod.Context(surface)
        self.draw(cr, width=width, height=height, theme_name=theme_name, opacity=1.0)
        surface.finish()
        return svg_path

    def draw(
        self,
        cr: Any,
        width: int = 220,
        height: int = 220,
        theme_name: str = "phantom_cyan",
        opacity: float = 0.98,
    ) -> None:
        """Draw the complete BoopFace robot avatar centered in (width, height)."""
        _require_cairo()
        theme = THEMES.get(theme_name, THEMES["phantom_cyan"])
        emo_rgb = EMOTION_COLORS.get(self.state, EMOTION_COLORS["idle"])

        cr.save()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        scale = min(width / 244.0, height / 244.0)
        jelly_wave = math.sin(self.phase * 2.6) * self.squish_boost
        hover_lift = -4.0 * self._hover_blend
        hover_scale = 1.0 + 0.035 * self._hover_blend

        if self.state in ("happy", "excited"):
            jump_sin = math.sin(self.phase * 1.45)
            bob_y = -abs(jump_sin) * 10.5 + 3.0 + hover_lift
            squish_x = 1.03 - abs(jump_sin) * 0.06 + jelly_wave
            squish_y = 0.97 + abs(jump_sin) * 0.06 - jelly_wave * 0.65
        elif self.state == "roar":
            bob_y = -4.0 + math.sin(self.phase * 3.5) * 2.0 + hover_lift
            squish_x = 1.09 + math.sin(self.phase * 4.0) * 0.03
            squish_y = 1.07 - math.sin(self.phase * 4.0) * 0.03
        elif self.state == "alert":
            bob_y = -2.0 + math.sin(self.phase * 4.5) * 2.5 + hover_lift
            squish_x = 1.04 + math.sin(self.phase * 5.0) * 0.025
            squish_y = 1.02 - math.sin(self.phase * 5.0) * 0.025
        elif self.state == "sleepy":
            bob_y = 6.0 + math.sin(self.phase * 0.7) * 1.5
            squish_x = 1.05 + math.sin(self.phase * 0.7) * 0.02
            squish_y = 0.95 - math.sin(self.phase * 0.7) * 0.02
        else:
            bob_y = math.sin(self.phase) * 4.0 + hover_lift
            squish_x = 1.0 + math.sin(self.phase * 1.1) * 0.018 + jelly_wave
            squish_y = 1.0 - math.sin(self.phase * 1.1) * 0.018 - jelly_wave * 0.65

        peek = self.peek_progress if self.peek_side != 0 else 0.0
        sway_x = math.cos(self.phase * 0.5) * 1.6 * (1.0 - 0.7 * peek)
        think_tilt = -0.075 if self.state == "thinking" else 0.0
        # Lean slightly outward from behind the wall so the peeking eye & head angle into the screen
        peek_tilt = -float(self.peek_side) * 0.14 * peek
        tilt_rad = (
            think_tilt
            + peek_tilt
            + (self.look_x * 0.095 * self._hover_blend)
            + max(-0.18, min(0.18, self.vel_x * 0.005))
        )

        # Shift horizontally toward the wall edge so ~25% of Tchiko remains visible peeking out
        peek_shift_x = float(self.peek_side) * peek * 152.0 * scale
        cr.translate(width / 2.0 + sway_x + peek_shift_x, height / 2.0 + bob_y + 9.0 * scale)
        cr.scale(scale, scale)

        # 1. Soft Radial Ground Shadow (fades out when tucked behind a wall)
        shadow_vis = max(0.0, 1.0 - peek * 1.25)
        if shadow_vis > 0.01:
            shadow_scale = max(0.55, 1.0 - (-bob_y / 48.0)) * squish_x
            cr.save()
            cr.translate(0.0, 96.0 - bob_y * 0.55)
            cr.scale(66.0 * shadow_scale, 11.5 * shadow_scale)
            sh_grad = cairo.RadialGradient(0.0, 0.0, 0.08, 0.0, 0.0, 1.0)
            sh_grad.add_color_stop_rgba(0.0, 0.01, 0.02, 0.04, 0.42 * opacity * shadow_vis)
            sh_grad.add_color_stop_rgba(0.55, 0.01, 0.02, 0.04, 0.18 * opacity * shadow_vis)
            sh_grad.add_color_stop_rgba(1.0, 0.01, 0.02, 0.04, 0.0)
            cr.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
            cr.set_source(sh_grad)
            cr.fill()
            cr.restore()

        # 2. Ambient Glow Aura
        active_boost = 1.0 if self.state in ("executing", "thinking", "alert", "excited", "roar") else 0.0
        aura_r = 104.0 + 8.0 * self._hover_blend + 5.0 * active_boost + math.sin(self.phase * 1.4) * 3.5
        aura_alpha = (0.24 + 0.12 * self._hover_blend + 0.10 * active_boost) * opacity
        aura = cairo.RadialGradient(0, 4, 22, 0, 4, aura_r)
        aura.add_color_stop_rgba(0.0, emo_rgb[0], emo_rgb[1], emo_rgb[2], aura_alpha)
        aura.add_color_stop_rgba(0.62, theme["aura"][0], theme["aura"][1], theme["aura"][2], 0.09 * opacity)
        aura.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.0)
        cr.arc(0, 4, aura_r, 0, 2.0 * math.pi)
        cr.set_source(aura)
        cr.fill()

        # 3. Apply Spin + Tilt + Hover Scale + Jelly Squish
        cr.rotate(tilt_rad + self.spin_angle)
        cr.scale(squish_x * hover_scale, squish_y * hover_scale)

        # 4. Side Ear-Pods (subtle hardware silhouette)
        self._draw_ear_pods(cr, theme, emo_rgb, opacity)

        # 5. Spring Antenna with Collar & Glowing Bobble
        self._draw_antenna(cr, theme, emo_rgb, opacity)

        # 6. Layered Squircle Chassis & Recessed Glossy Visor
        self._draw_squircle_head(cr, theme, emo_rgb, opacity)

        # 7. Expressive Luminous Eyes, Cheek Blushes & Speaking Wave
        self._draw_eyes(cr, theme, emo_rgb, opacity)

        # 8. Emotion FX (orbital executing arc, sleepy Zs, shockwave, alert pulse)
        self._draw_emotion_fx(cr, emo_rgb, opacity)

        cr.restore()

    def _draw_ear_pods(
        self,
        cr: cairo.Context,
        theme: Dict[str, Tuple[float, float, float]],
        emo_rgb: Tuple[float, float, float],
        opacity: float,
    ) -> None:
        """Sleek low-profile side ear-pods giving Tchiko an unmistakable companion silhouette."""
        ac = emo_rgb if self.state in ("executing", "alert", "excited", "happy", "thinking") else theme["accent"]
        for side in (-1.0, 1.0):
            cr.save()
            cr.translate(side * 83.0, 6.0)
            # Pod housing
            cr.save()
            cr.scale(8.5, 21.0)
            cr.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
            cr.restore()
            pod_grad = cairo.LinearGradient(0, -21, 0, 21)
            pod_grad.add_color_stop_rgba(0.0, theme["head_top"][0], theme["head_top"][1], theme["head_top"][2], opacity)
            pod_grad.add_color_stop_rgba(1.0, theme["head_bottom"][0], theme["head_bottom"][1], theme["head_bottom"][2], opacity)
            cr.set_source(pod_grad)
            cr.fill_preserve()
            cr.set_source_rgba(theme["rim"][0], theme["rim"][1], theme["rim"][2], 0.85 * opacity)
            cr.set_line_width(1.6)
            cr.stroke()

            # Tiny glowing accent strip on outer edge
            cr.move_to(side * 3.0, -7.5)
            cr.line_to(side * 3.0, 7.5)
            cr.set_source_rgba(ac[0], ac[1], ac[2], (0.72 + 0.24 * self._hover_blend) * opacity)
            cr.set_line_width(2.2)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.stroke()
            cr.restore()

    def _draw_antenna(
        self,
        cr: cairo.Context,
        theme: Dict[str, Tuple[float, float, float]],
        emo_rgb: Tuple[float, float, float],
        opacity: float,
    ) -> None:
        tip_x = self._antenna_x + math.sin(self.phase * 1.3) * 2.2
        tip_y = -98.0
        ac = emo_rgb if self.state in ("executing", "roar", "excited", "happy", "alert", "thinking") else theme["accent"]

        # Metallic collar socket on top of head
        cr.save()
        cr.translate(0.0, -72.0)
        cr.scale(13.0, 5.2)
        cr.arc(0.0, 0.0, 1.0, 0.0, 2.0 * math.pi)
        cr.restore()
        cr.set_source_rgba(theme["rim"][0], theme["rim"][1], theme["rim"][2], 0.9 * opacity)
        cr.fill()

        # Curved spring stem
        cr.move_to(0.0, -73.0)
        cr.curve_to(tip_x * 0.2, -84.0, tip_x * 0.7, -91.0, tip_x, tip_y)
        cr.set_source_rgba(theme["rim"][0], theme["rim"][1], theme["rim"][2], 0.96 * opacity)
        cr.set_line_width(4.4)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()

        # Pulsing halo around the bobble
        pulse = 0.5 + 0.5 * math.sin(self.phase * 2.6)
        halo_r = 21.0 + 5.0 * pulse + 4.0 * self._hover_blend
        halo = cairo.RadialGradient(tip_x, tip_y, 6.0, tip_x, tip_y, halo_r)
        halo.add_color_stop_rgba(0.0, ac[0], ac[1], ac[2], (0.48 + 0.22 * pulse) * opacity)
        halo.add_color_stop_rgba(1.0, ac[0], ac[1], ac[2], 0.0)
        cr.arc(tip_x, tip_y, halo_r, 0, 2.0 * math.pi)
        cr.set_source(halo)
        cr.fill()

        # Glowing antenna bobble
        bob_r = 11.2
        grad = cairo.RadialGradient(tip_x - 3.2, tip_y - 3.2, 1.2, tip_x, tip_y, bob_r)
        grad.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.99 * opacity)
        grad.add_color_stop_rgba(0.32, ac[0], ac[1], ac[2], 0.99 * opacity)
        grad.add_color_stop_rgba(1.0, ac[0] * 0.48, ac[1] * 0.48, ac[2] * 0.48, 0.99 * opacity)
        cr.arc(tip_x, tip_y, bob_r, 0, 2.0 * math.pi)
        cr.set_source(grad)
        cr.fill()

        cr.arc(tip_x, tip_y, bob_r, 0, 2.0 * math.pi)
        cr.set_source_rgba(theme["head_bottom"][0], theme["head_bottom"][1], theme["head_bottom"][2], 0.55 * opacity)
        cr.set_line_width(1.4)
        cr.stroke()

    def _draw_squircle_head(
        self,
        cr: cairo.Context,
        theme: Dict[str, Tuple[float, float, float]],
        emo_rgb: Tuple[float, float, float],
        opacity: float,
    ) -> None:
        # 1. Outer chassis fill
        grad = cairo.LinearGradient(0, -76, 0, 84)
        grad.add_color_stop_rgba(0.0, theme["head_top"][0], theme["head_top"][1], theme["head_top"][2], opacity)
        grad.add_color_stop_rgba(0.55, theme["head_mid"][0], theme["head_mid"][1], theme["head_mid"][2], opacity)
        grad.add_color_stop_rgba(1.0, theme["head_bottom"][0], theme["head_bottom"][1], theme["head_bottom"][2], opacity)
        _trace_poly(cr, _HEAD_PTS)
        cr.set_source(grad)
        cr.fill()

        # 2. Pointer-following chassis specular sheen
        sheen_x = -26.0 + self.look_x * 16.0
        sheen_y = -36.0 + self.look_y * 12.0
        sheen = cairo.RadialGradient(sheen_x, sheen_y, 4, sheen_x, sheen_y, 96)
        sheen.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.16 * opacity)
        sheen.add_color_stop_rgba(1.0, 1.0, 1.0, 1.0, 0.0)
        _trace_poly(cr, _HEAD_PTS)
        cr.set_source(sheen)
        cr.fill()

        # 3. Outer chassis crisp rim border (tints gently on hover/active)
        rim = theme["rim"]
        rim_grad = cairo.LinearGradient(0, -74, 0, 82)
        rim_grad.add_color_stop_rgba(0.0, min(1.0, rim[0] * 1.35), min(1.0, rim[1] * 1.35), min(1.0, rim[2] * 1.35), 0.95 * opacity)
        rim_grad.add_color_stop_rgba(0.6, rim[0], rim[1], rim[2], 0.78 * opacity)
        rim_grad.add_color_stop_rgba(1.0, rim[0] * 0.55, rim[1] * 0.55, rim[2] * 0.55, 0.85 * opacity)
        _trace_poly(cr, _HEAD_PTS)
        cr.set_source(rim_grad)
        cr.set_line_width(2.2)
        cr.stroke()

        # 4. Recessed glossy OLED visor screen
        v_grad = cairo.LinearGradient(0, -49, 0, 63)
        v_grad.add_color_stop_rgba(0.0, theme["visor_top"][0], theme["visor_top"][1], theme["visor_top"][2], opacity)
        v_grad.add_color_stop_rgba(1.0, theme["visor_bottom"][0], theme["visor_bottom"][1], theme["visor_bottom"][2], opacity)
        _trace_poly(cr, _VISOR_PTS)
        cr.set_source(v_grad)
        cr.fill()

        # Subtle inner visor glass glare arc across top-left
        cr.save()
        _trace_poly(cr, _VISOR_PTS)
        cr.clip()
        glare = cairo.LinearGradient(-56, -54, 34, 18)
        glare.add_color_stop_rgba(0.0, 1.0, 1.0, 1.0, 0.11 * opacity)
        glare.add_color_stop_rgba(0.48, 1.0, 1.0, 1.0, 0.025 * opacity)
        glare.add_color_stop_rgba(0.50, 1.0, 1.0, 1.0, 0.0)
        cr.rectangle(-70, -56, 140, 120)
        cr.set_source(glare)
        cr.fill()

        # Thinking mode: subtle horizontal scanning beam across the visor
        if self.state == "thinking":
            scan_y = -28.0 + math.sin(self.phase * 1.6) * 32.0
            s_grad = cairo.LinearGradient(0, scan_y - 12, 0, scan_y + 12)
            s_grad.add_color_stop_rgba(0.0, emo_rgb[0], emo_rgb[1], emo_rgb[2], 0.0)
            s_grad.add_color_stop_rgba(0.5, emo_rgb[0], emo_rgb[1], emo_rgb[2], 0.22 * opacity)
            s_grad.add_color_stop_rgba(1.0, emo_rgb[0], emo_rgb[1], emo_rgb[2], 0.0)
            cr.rectangle(-70, scan_y - 12, 140, 24)
            cr.set_source(s_grad)
            cr.fill()
        cr.restore()

        # Crisp micro-bezel around the visor
        _trace_poly(cr, _VISOR_PTS)
        cr.set_source_rgba(rim[0], rim[1], rim[2], 0.38 * opacity)
        cr.set_line_width(1.3)
        cr.stroke()

    def _draw_eyes(
        self,
        cr: cairo.Context,
        theme: Dict[str, Tuple[float, float, float]],
        emo_rgb: Tuple[float, float, float],
        opacity: float,
    ) -> None:
        gx = max(-9.5, min(9.5, self.look_x * 9.5))
        gy = max(-6.5, min(6.5, self.look_y * 6.5))
        eye_rgb = theme["eye"]
        glow_rgb = emo_rgb if self.state in ("alert", "executing", "thinking", "excited", "happy") else theme["eye_glow"]

        # Cheek blushes on happy / excited / petting
        blush_strength = 0.0
        if self.state in ("happy", "excited"):
            blush_strength = 0.55
        elif self.pet_accumulator > 6.0:
            blush_strength = min(0.45, self.pet_accumulator / 40.0)
        if blush_strength > 0.01:
            bl = theme["blush"]
            for side in (-1.0, 1.0):
                bx = side * 42.0 + gx * 0.65
                by = 28.0 + gy * 0.5
                cr.save()
                cr.translate(bx, by)
                cr.scale(13.0, 6.5)
                b_grad = cairo.RadialGradient(0, 0, 0.1, 0, 0, 1.0)
                b_grad.add_color_stop_rgba(0.0, bl[0], bl[1], bl[2], blush_strength * opacity)
                b_grad.add_color_stop_rgba(1.0, bl[0], bl[1], bl[2], 0.0)
                cr.arc(0, 0, 1.0, 0, 2.0 * math.pi)
                cr.set_source(b_grad)
                cr.fill()
                cr.restore()

        # Dual eyes at (-27, 4) and (+27, 4)
        for idx, side in enumerate((-1.0, 1.0)):
            ex = side * 27.0 + gx
            ey = 4.0 + gy
            rx, ry = 18.5, 21.0

            if self.state in ("roar", "excited"):
                rx, ry = 21.0, 23.0
            elif self.state == "alert":
                rx, ry = 19.5, 19.5
            elif self.state == "executing":
                wave_y = math.sin(self.phase * 2.5 - idx * 1.15) * 6.0
                ey += wave_y
                rx, ry = 17.5, 19.5

            # Soft outer OLED eye glow
            glow_r = max(rx, ry) * 1.55
            eg = cairo.RadialGradient(ex, ey, 4.0, ex, ey, glow_r)
            eg.add_color_stop_rgba(0.0, glow_rgb[0], glow_rgb[1], glow_rgb[2], 0.30 * opacity)
            eg.add_color_stop_rgba(1.0, glow_rgb[0], glow_rgb[1], glow_rgb[2], 0.0)
            cr.arc(ex, ey, glow_r, 0, 2.0 * math.pi)
            cr.set_source(eg)
            cr.fill()

            cr.save()
            cr.translate(ex, ey)

            if self.state == "dizzy":
                cr.rotate(self.phase * 2.1 * side)
                rx, ry = 19.0, 12.5

            # Clip to eye ellipse
            cr.save()
            cr.scale(rx, ry)
            cr.arc(0, 0, 1.0, 0, 2.0 * math.pi)
            cr.restore()
            cr.clip()

            # Luminous eye fill (subtle top-to-bottom OLED tint)
            e_grad = cairo.LinearGradient(0, -ry, 0, ry)
            e_grad.add_color_stop_rgba(0.0, eye_rgb[0], eye_rgb[1], eye_rgb[2], opacity)
            e_grad.add_color_stop_rgba(
                1.0,
                eye_rgb[0] * 0.88 + glow_rgb[0] * 0.12,
                eye_rgb[1] * 0.88 + glow_rgb[1] * 0.12,
                eye_rgb[2] * 0.88 + glow_rgb[2] * 0.12,
                opacity,
            )
            cr.set_source(e_grad)
            cr.paint()

            # Eyelid masking (matches dark OLED visor interior seamlessly)
            lid_rgb = theme["visor_bottom"]
            cr.set_source_rgba(lid_rgb[0], lid_rgb[1], lid_rgb[2], opacity)

            if self.state == "sleepy":
                cr.rectangle(-34, -34, 68, 30)
                cr.rectangle(-34, 5, 68, 30)
                cr.fill()
            elif self.state == "happy":
                # Rising rounded bottom lid creates warm smiling crescent eyes
                cr.arc(0, 26.5, 27.5, 0, 2.0 * math.pi)
                cr.fill()
            elif self.state == "thinking":
                # Curious asymmetric brow squint
                scan = math.sin(self.phase * 1.7) * 2.2
                top_cut = (22.0 if idx == 0 else 17.5) + scan
                cr.rectangle(-34, -34, 68, top_cut)
                cr.rectangle(-34, 12.0 + scan * 0.5, 68, 26)
                cr.fill()
            elif self.state == "alert":
                # Angled determined brow
                cr.move_to(-28, -28)
                cr.line_to(28, -28)
                cr.line_to(28, -11 + (7 if side < 0 else -5))
                cr.line_to(-28, -11 + (-5 if side < 0 else 7))
                cr.close_path()
                cr.fill()
            elif self._blink_amount > 0.01:
                lid_drop = self._blink_amount * 23.0
                cr.rectangle(-34, -34, 68, 12.0 + lid_drop)
                cr.rectangle(-34, 22.0 - lid_drop, 68, 24.0)
                cr.fill()

            # Crisp specular catchlight when eyes are open
            if self.state not in ("sleepy", "happy", "dizzy") and self._blink_amount < 0.35:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.92 * opacity)
                cr.arc(-rx * 0.28, -ry * 0.30, 3.6, 0, 2.0 * math.pi)
                cr.fill()
                if self.state == "excited":
                    # Extra sparkle star highlight
                    cr.arc(rx * 0.25, ry * 0.24, 2.2, 0, 2.0 * math.pi)
                    cr.fill()

            cr.restore()

        # Subtle animated voice equalizer / smile bar near visor bottom when speaking
        if self._speak_blend > 0.04 and self.state != "sleepy":
            bar_count = 5
            bar_gap = 7.0
            start_x = -((bar_count - 1) * bar_gap) / 2.0 + gx * 0.4
            base_y = 42.0 + gy * 0.3
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_width(3.0)
            for i in range(bar_count):
                amp = 2.0 + abs(math.sin(self.phase * 4.2 + i * 1.15)) * 5.2
                bx = start_x + i * bar_gap
                cr.move_to(bx, base_y - amp * 0.5)
                cr.line_to(bx, base_y + amp * 0.5)
                cr.set_source_rgba(glow_rgb[0], glow_rgb[1], glow_rgb[2], 0.85 * self._speak_blend * opacity)
                cr.stroke()

    def _draw_emotion_fx(
        self,
        cr: cairo.Context,
        emo_rgb: Tuple[float, float, float],
        opacity: float,
    ) -> None:
        p = self.phase
        if self.shockwave_prog > 0.0 or self.state == "roar":
            prog = self.shockwave_prog if self.shockwave_prog > 0.0 else ((p * 0.6) % 1.0)
            rad = 80.0 + prog * 34.0
            cr.arc(0, 4, rad, 0, 2.0 * math.pi)
            cr.set_source_rgba(1.0, 1.0, 1.0, max(0.0, (1.0 - prog) * 0.75 * opacity))
            cr.set_line_width(2.4)
            cr.stroke()

        if self.state == "executing":
            # Sleek dual rotating orbital arcs + glowing head spark
            cr.save()
            cr.translate(0.0, 4.0)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for k in range(2):
                a0 = p * 2.4 + k * math.pi
                a1 = a0 + 1.15
                cr.arc(0.0, 0.0, 95.0, a0, a1)
                cr.set_source_rgba(emo_rgb[0], emo_rgb[1], emo_rgb[2], 0.85 * opacity)
                cr.set_line_width(3.2)
                cr.stroke()
                # Leading glowing dot
                hx = math.cos(a1) * 95.0
                hy = math.sin(a1) * 95.0
                cr.arc(hx, hy, 4.4, 0, 2.0 * math.pi)
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.95 * opacity)
                cr.fill()
            cr.restore()
        elif self.state == "alert":
            pulse = (p * 0.8) % 1.0
            rad = 82.0 + pulse * 26.0
            cr.arc(0, 4, rad, 0, 2.0 * math.pi)
            cr.set_source_rgba(emo_rgb[0], emo_rgb[1], emo_rgb[2], (1.0 - pulse) * 0.72 * opacity)
            cr.set_line_width(2.6)
            cr.stroke()
        elif self.state == "sleepy":
            cr.select_font_face("Sans", cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_BOLD)
            for i in range(3):
                prog = (p * 0.4 + i * 0.33) % 1.0
                zx = 54.0 + prog * 24.0
                zy = -46.0 - prog * 34.0
                alpha = math.sin(prog * math.pi) * 0.88 * opacity
                cr.set_font_size(11.0 + prog * 6.0)
                cr.set_source_rgba(0.88, 0.91, 1.0, alpha)
                cr.move_to(zx, zy)
                cr.show_text("Z")

        # Live Voice Listening ripple ring (emerald/cyan pulse around Tchiko)
        if self._listen_blend > 0.05 and self.state != "executing":
            for wave_i in range(2):
                prog = (p * 0.55 + wave_i * 0.5) % 1.0
                rad = 84.0 + prog * 26.0
                alpha = (1.0 - prog) * 0.62 * self._listen_blend * opacity
                cr.arc(0.0, 4.0, rad, 0.0, 2.0 * math.pi)
                cr.set_source_rgba(0.24, 0.84, 0.60, alpha)
                cr.set_line_width(2.2)
                cr.stroke()
