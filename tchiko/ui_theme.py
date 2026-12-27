"""Tchiko design system (`tchiko/ui_theme.py`).

One source of truth for every Tchiko surface (floating companion, chat window, settings):

- Colour, type and radius tokens, mirrored in Python (for Pango markup / Cairo) and CSS.
- A single application stylesheet, installed once per process by `apply_theme()`.
- Small widget helpers (`icon`, `icon_button`, `RingGauge`) and the shared
  Markdown -> Pango renderer used by the chat feed and the speech bubble.

Palette: graphite surfaces with one crimson accent taken from the mascot's coat.
Semantic green / amber are reserved for status, never decoration.
"""

from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import List, Optional, Tuple

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

# ── Tokens ───────────────────────────────────────────────────────────────────
BG = "#090a0f"
SURFACE = "#10131b"
SURFACE_RAISED = "#161a25"
SURFACE_HOVER = "#1f2433"
BORDER = "#282e3d"
BORDER_STRONG = "#394156"

GLASS_BG = "rgba(10, 11, 16, 0.88)"
GLASS_SURFACE = "rgba(16, 19, 27, 0.82)"
GLASS_RAISED = "rgba(22, 26, 37, 0.86)"
GLASS_BORDER = "rgba(255, 255, 255, 0.12)"
GLASS_BORDER_STRONG = "rgba(255, 255, 255, 0.20)"
GLASS_SPECULAR = "inset 0 1px 0 rgba(255, 255, 255, 0.08)"

TEXT = "#f2f4f8"
TEXT_SECONDARY = "#a3abbd"
TEXT_MUTED = "#6d768c"

# Semantic state palette (Crimson stays primary/executing; Cyan=listening, Violet=thinking, Emerald=ready, Amber=confirm)
CANVAS_DEEP = "#0c0e15"
ACCENT = "#e5484d"
ACCENT_HOVER = "#f2555a"
ACCENT_TEXT = "#ff8a8e"
CYAN = "#22d3ee"
CYAN_TEXT = "#67e8f9"
SKY = "#38bdf8"
BLUE = "#60a5fa"
PINK = "#f472b6"
VIOLET = "#a78bfa"
VIOLET_TEXT = "#c4b5fd"
SUCCESS = "#34d399"
WARNING = "#f5a524"
DANGER = ACCENT
CODE_TEXT = "#dce1ec"

FONT_UI = '"Ubuntu Sans", "Inter", "Cantarell", "Noto Sans", sans-serif'
FONT_MONO = '"JetBrains Mono", "Ubuntu Sans Mono", "Ubuntu Mono", monospace'
PANGO_MONO = "Ubuntu Sans Mono, JetBrains Mono, monospace"

# Display names for the BoopFace material coats (keys are the renderer's theme ids).
COAT_NAMES: List[Tuple[str, str]] = [
    ("phantom_cyan", "Obsidian Metal"),
    ("astral_violet", "Velvet Slate"),
    ("emerald_matrix", "Porcelain Glaze"),
    ("solar_gold", "Crimson Carbon"),
]

MOOD_NAMES: List[Tuple[str, str]] = [
    ("idle", "Hover"),
    ("happy", "Tippy-tap dance"),
    ("excited", "Zoomies"),
    ("thinking", "Curious head-tilt"),
    ("executing", "Ring juggle"),
    ("roar", "Puff up"),
    ("wing_slash", "Tumble spin"),
    ("dizzy", "Wobbly spin"),
    ("sleepy", "Nap"),
]

_CSS = f"""
@define-color t_bg {BG};
@define-color t_surface {SURFACE};
@define-color t_raised {SURFACE_RAISED};
@define-color t_hover {SURFACE_HOVER};
@define-color t_border {BORDER};
@define-color t_border_strong {BORDER_STRONG};
@define-color t_glass_bg {GLASS_BG};
@define-color t_glass_surface {GLASS_SURFACE};
@define-color t_glass_raised {GLASS_RAISED};
@define-color t_glass_border {GLASS_BORDER};
@define-color t_glass_border_strong {GLASS_BORDER_STRONG};
@define-color t_text {TEXT};
@define-color t_text2 {TEXT_SECONDARY};
@define-color t_muted {TEXT_MUTED};
@define-color t_accent {ACCENT};
@define-color t_accent_hover {ACCENT_HOVER};
@define-color t_cyan {CYAN};
@define-color t_violet {VIOLET};
@define-color t_success {SUCCESS};
@define-color t_warning {WARNING};

/* ── Base & Zero-Chrome Frosted Window ────────────────────────────────── */
.tchiko-root, .tchiko-root * {{
    font-family: {FONT_UI};
}}
window.tchiko-window, .tchiko-root {{
    background-color: @t_bg;
    background-image:
        radial-gradient(ellipse at 50% 0%, rgba(167, 139, 250, 0.055), transparent 55%),
        radial-gradient(ellipse at 85% 15%, rgba(34, 211, 238, 0.045), transparent 50%),
        radial-gradient(ellipse at 12% 90%, rgba(229, 72, 77, 0.045), transparent 50%);
    color: @t_text;
    font-size: 10.5pt;
}}
window.tchiko-glass-window {{
    background-color: @t_glass_bg;
    border: 1px solid @t_glass_border;
    border-radius: 18px;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.60), {GLASS_SPECULAR};
}}
window.tchiko-glass-window decoration {{
    border-radius: 18px;
    box-shadow: 0 18px 48px rgba(0, 0, 0, 0.55);
    border: none;
    background-color: transparent;
}}
.tchiko-root label {{ color: @t_text; }}
.tchiko-root label.dim, .tchiko-dim {{ color: @t_text2; }}
.tchiko-root label.muted, .tchiko-muted {{ color: @t_muted; }}
.tchiko-root label.caption {{ font-size: 8.2pt; color: @t_muted; letter-spacing: 0.75px; font-weight: 700; }}
.tchiko-root label.title {{ font-size: 12pt; font-weight: 700; letter-spacing: -0.1px; }}
.tchiko-root label.display {{ font-size: 19pt; font-weight: 700; letter-spacing: -0.4px; }}
.tchiko-root label selection, .tchiko-root entry selection, .tchiko-bubble label selection {{
    background-color: alpha(@t_accent, 0.42);
    color: #ffffff;
}}
.tchiko-root label link, .tchiko-bubble label link {{ color: {CYAN_TEXT}; }}

scrolledwindow.tchiko-scroll, .tchiko-scroll viewport {{ background-color: transparent; border: none; }}
.tchiko-root scrollbar, .tchiko-bubble scrollbar {{ background-color: transparent; border: none; }}
.tchiko-root scrollbar slider, .tchiko-bubble scrollbar slider {{
    background-color: rgba(255, 255, 255, 0.14);
    border-radius: 999px;
    min-width: 3px;
    min-height: 3px;
    border: 2px solid transparent;
    transition: background-color 180ms ease;
}}
.tchiko-root scrollbar slider:hover, .tchiko-bubble scrollbar slider:hover {{ background-color: rgba(255, 255, 255, 0.30); }}
.tchiko-root separator {{ background-color: @t_glass_border; min-height: 1px; min-width: 1px; }}

/* ── Zero-Chrome Header Bar ───────────────────────────────────────────── */
headerbar.tchiko-titlebar {{
    background-image: none;
    background-color: rgba(11, 13, 20, 0.80);
    border: none;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    box-shadow: {GLASS_SPECULAR};
    padding: 6px 12px;
    min-height: 46px;
    color: @t_text;
    font-family: {FONT_UI};
}}
headerbar.tchiko-titlebar:backdrop {{ background-color: rgba(11, 13, 20, 0.70); }}
headerbar.tchiko-titlebar .title {{ font-weight: 700; font-size: 10.2pt; color: @t_text; letter-spacing: -0.1px; }}
headerbar.tchiko-titlebar button.titlebutton {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.02);
    border: 1px solid transparent;
    box-shadow: none;
    color: rgba(255, 255, 255, 0.32);
    min-width: 24px;
    min-height: 24px;
    border-radius: 999px;
    transition: background-color 160ms ease, color 160ms ease, border-color 160ms ease;
}}
headerbar.tchiko-titlebar:hover button.titlebutton {{
    color: @t_text2;
}}
headerbar.tchiko-titlebar button.titlebutton:hover {{
    background-color: rgba(255, 255, 255, 0.10);
    border-color: @t_glass_border;
    color: @t_text;
}}
headerbar.tchiko-titlebar button.titlebutton.close:hover {{
    background-color: alpha(@t_accent, 0.25);
    border-color: alpha(@t_accent, 0.50);
    color: #ffffff;
}}

/* ── Floating Segmented Switcher (Squircle Pill Tabs) ─────────────────── */
.tchiko-segmented {{
    background-color: rgba(18, 21, 31, 0.85);
    border: 1px solid @t_glass_border;
    border-radius: 999px;
    padding: 3px;
    box-shadow: {GLASS_SPECULAR}, 0 4px 16px rgba(0, 0, 0, 0.32);
}}
.tchiko-segmented button {{
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    box-shadow: none;
    border-radius: 999px;
    padding: 4px 15px;
    min-height: 22px;
    color: @t_text2;
    font-weight: 600;
    font-size: 8.8pt;
    font-family: {FONT_MONO};
    letter-spacing: 0.35px;
    transition: background-color 180ms ease, color 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
}}
.tchiko-segmented button:hover {{ color: @t_text; background-color: rgba(255, 255, 255, 0.05); }}
.tchiko-segmented button:checked {{
    background-color: rgba(255, 255, 255, 0.11);
    border-color: rgba(255, 255, 255, 0.16);
    color: #ffffff;
    box-shadow: {GLASS_SPECULAR}, 0 2px 10px rgba(0, 0, 0, 0.42);
}}

/* ── Notebook Tabs (Env Window etc.) ──────────────────────────────────── */
.tchiko-root notebook header {{
    background-color: rgba(14, 17, 25, 0.72);
    border-bottom: 1px solid @t_glass_border;
    padding: 4px 8px;
}}
.tchiko-root notebook tab {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 999px;
    padding: 5px 14px;
    margin: 2px 4px;
    color: @t_text2;
    font-weight: 600;
    font-size: 9pt;
    box-shadow: none;
    transition: background-color 160ms ease, color 160ms ease, border-color 160ms ease;
}}
.tchiko-root notebook tab:hover {{
    background-color: rgba(255, 255, 255, 0.05);
    color: @t_text;
}}
.tchiko-root notebook tab:checked {{
    background-color: rgba(255, 255, 255, 0.10);
    border-color: @t_glass_border_strong;
    color: #ffffff;
    box-shadow: {GLASS_SPECULAR};
}}

/* ── Buttons (Hairline Acrylic + Tactile Press Feedback) ──────────────── */
button.tchiko-btn, button.tchiko-icon-btn, button.tchiko-primary, button.tchiko-ghost-btn {{
    background-image: none;
    box-shadow: none;
    text-shadow: none;
    -gtk-icon-shadow: none;
    font-family: {FONT_UI};
    transition: background-color 140ms ease, border-color 140ms ease, color 140ms ease, box-shadow 140ms ease;
}}
button.tchiko-btn {{
    background-color: @t_glass_raised;
    color: @t_text;
    border: 1px solid @t_glass_border;
    border-radius: 10px;
    padding: 6px 14px;
    font-weight: 600;
    font-size: 9.4pt;
    box-shadow: {GLASS_SPECULAR}, 0 2px 8px rgba(0, 0, 0, 0.25);
}}
button.tchiko-btn:hover {{
    background-color: rgba(36, 42, 58, 0.92);
    border-color: @t_glass_border_strong;
    box-shadow: {GLASS_SPECULAR}, 0 4px 14px rgba(0, 0, 0, 0.36);
}}
button.tchiko-btn:active {{
    background-color: rgba(18, 21, 30, 0.95);
    border-color: alpha(@t_accent, 0.45);
    box-shadow: inset 0 2px 5px rgba(0, 0, 0, 0.45);
}}
button.tchiko-primary {{
    background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.14), rgba(0, 0, 0, 0.08));
    background-color: @t_accent;
    color: #ffffff;
    border: 1px solid rgba(255, 160, 164, 0.42);
    border-radius: 10px;
    padding: 6px 16px;
    font-weight: 700;
    font-size: 9.4pt;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.24), 0 4px 16px alpha(@t_accent, 0.32);
}}
button.tchiko-primary:hover {{
    background-color: @t_accent_hover;
    border-color: rgba(255, 190, 192, 0.62);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.30), 0 6px 22px alpha(@t_accent, 0.44);
}}
button.tchiko-primary:active {{
    background-color: #c93b40;
    box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.38);
}}
button.tchiko-primary:disabled {{
    background-image: none;
    background-color: @t_hover;
    border-color: @t_glass_border;
    color: @t_muted;
    box-shadow: none;
}}
button.tchiko-primary label {{ color: #ffffff; }}
button.tchiko-icon-btn {{
    background-color: transparent;
    color: @t_text2;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 5px;
    min-width: 20px;
    min-height: 20px;
}}
button.tchiko-icon-btn:hover {{
    background-color: rgba(255, 255, 255, 0.08);
    border-color: @t_glass_border;
    color: #ffffff;
}}
button.tchiko-icon-btn:active {{
    background-color: rgba(255, 255, 255, 0.14);
    box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.35);
}}
button.tchiko-ghost-btn {{
    background-color: transparent;
    color: @t_text2;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 4px 10px;
    font-size: 8.6pt;
    font-weight: 600;
}}
button.tchiko-ghost-btn:hover {{
    background-color: rgba(255, 255, 255, 0.07);
    border-color: rgba(255, 255, 255, 0.08);
    color: @t_text;
}}
button.tchiko-ghost-btn:active {{ background-color: rgba(255, 255, 255, 0.12); }}
button.tchiko-send {{
    background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.16), rgba(0, 0, 0, 0.08));
    background-color: @t_accent;
    color: #ffffff;
    border: 1px solid rgba(255, 165, 168, 0.45);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.25), 0 3px 12px alpha(@t_accent, 0.34);
    border-radius: 999px;
    padding: 0;
    min-width: 32px;
    min-height: 32px;
    transition: background-color 140ms ease, box-shadow 140ms ease;
}}
button.tchiko-send:hover {{
    background-color: @t_accent_hover;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.30), 0 4px 18px alpha(@t_accent, 0.48);
}}
button.tchiko-send:active {{ background-color: #c93b40; box-shadow: inset 0 2px 5px rgba(0, 0, 0, 0.4); }}
button.tchiko-send:disabled {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.07);
    border-color: @t_glass_border;
    color: @t_muted;
    box-shadow: none;
}}

/* ── Status pill ──────────────────────────────────────────────────────── */
button.tchiko-pill {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR};
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 8.1pt;
    font-weight: 600;
    font-family: {FONT_MONO};
    letter-spacing: 0.35px;
    border: 1px solid @t_glass_border;
    background-color: @t_glass_surface;
    color: @t_text2;
    transition: background-color 160ms ease, border-color 160ms ease, color 160ms ease;
}}
button.tchiko-pill:hover {{ background-color: rgba(255, 255, 255, 0.10); border-color: @t_glass_border_strong; color: @t_text; }}
button.tchiko-pill.ok {{ color: @t_success; border-color: alpha(@t_success, 0.36); background-color: alpha(@t_success, 0.10); }}
button.tchiko-pill.review {{ color: @t_warning; border-color: alpha(@t_warning, 0.38); background-color: alpha(@t_warning, 0.10); }}
button.tchiko-pill.listening {{ color: @t_cyan; border-color: alpha(@t_cyan, 0.38); background-color: alpha(@t_cyan, 0.10); }}
button.tchiko-pill.thinking {{ color: @t_violet; border-color: alpha(@t_violet, 0.38); background-color: alpha(@t_violet, 0.12); }}

/* ── Cards & tiles (Squircle Frosted Acrylic) ─────────────────────────── */
.tchiko-card {{
    background-color: @t_glass_surface;
    border: 1px solid @t_glass_border;
    border-radius: 14px;
    box-shadow: {GLASS_SPECULAR}, 0 6px 20px rgba(0, 0, 0, 0.24);
}}
.tchiko-card-pad {{ padding: 14px 16px; }}
button.tchiko-tile {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR}, 0 4px 14px rgba(0, 0, 0, 0.22);
    background-color: @t_glass_surface;
    border: 1px solid @t_glass_border;
    border-radius: 14px;
    padding: 13px 15px;
    color: @t_text;
    transition: background-color 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}}
button.tchiko-tile:hover {{
    background-color: rgba(28, 33, 47, 0.90);
    border-color: alpha(@t_violet, 0.45);
    box-shadow: {GLASS_SPECULAR}, 0 8px 24px rgba(0, 0, 0, 0.36), 0 0 0 1px alpha(@t_violet, 0.18);
}}
button.tchiko-tile:active {{
    background-color: rgba(18, 21, 30, 0.94);
    box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.42);
}}
.tchiko-tile-icon {{
    background-color: alpha(@t_accent, 0.14);
    border: 1px solid alpha(@t_accent, 0.24);
    color: {ACCENT_TEXT};
    border-radius: 10px;
    padding: 8px;
}}

/* ── Chat feed & Loaders / Thinking Pills ─────────────────────────────── */
.tchiko-user-bubble {{
    background-color: @t_glass_raised;
    border: 1px solid @t_glass_border_strong;
    border-radius: 18px 18px 6px 18px;
    padding: 11px 16px;
    box-shadow: {GLASS_SPECULAR}, 0 4px 16px rgba(0, 0, 0, 0.28);
}}
.tchiko-activity-chip {{
    background-color: alpha(@t_violet, 0.10);
    border: 1px solid alpha(@t_violet, 0.34);
    border-radius: 999px;
    padding: 5px 14px 5px 9px;
    font-family: {FONT_MONO};
    box-shadow: {GLASS_SPECULAR}, 0 4px 16px rgba(0, 0, 0, 0.28), 0 0 14px alpha(@t_violet, 0.12);
    transition: background-color 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
}}
.tchiko-activity-chip label {{ color: {VIOLET_TEXT}; font-size: 8.5pt; font-family: {FONT_MONO}; font-weight: 600; }}
.tchiko-activity-chip.listening {{
    background-color: alpha(@t_cyan, 0.10);
    border-color: alpha(@t_cyan, 0.38);
    box-shadow: {GLASS_SPECULAR}, 0 0 14px alpha(@t_cyan, 0.14);
}}
.tchiko-activity-chip.listening label {{ color: {CYAN_TEXT}; }}
.tchiko-activity-chip.executing {{
    background-color: alpha(@t_accent, 0.12);
    border-color: alpha(@t_accent, 0.40);
    box-shadow: {GLASS_SPECULAR}, 0 0 14px alpha(@t_accent, 0.16);
}}
.tchiko-activity-chip.executing label {{ color: {ACCENT_TEXT}; }}
.tchiko-activity-chip.verify {{
    background-color: alpha(@t_success, 0.10);
    border-color: alpha(@t_success, 0.36);
}}
.tchiko-activity-chip.verify label {{ color: @t_success; }}
.tchiko-activity-chip.recover {{
    background-color: alpha(@t_warning, 0.10);
    border-color: alpha(@t_warning, 0.38);
}}
.tchiko-activity-chip.recover label {{ color: @t_warning; }}
.tchiko-step-rail {{
    border-left: 2px solid alpha(@t_violet, 0.34);
    padding-left: 10px;
    margin-left: 6px;
}}
.tchiko-code-card {{
    background-color: rgba(7, 8, 13, 0.92);
    border: 1px solid @t_glass_border;
    border-radius: 12px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.32);
}}
.tchiko-code-head {{
    background-color: rgba(18, 21, 30, 0.90);
    border-bottom: 1px solid @t_glass_border;
    border-radius: 12px 12px 0 0;
    padding: 5px 10px 5px 13px;
}}
.tchiko-code-body {{ padding: 12px 14px; }}
.tchiko-code-text, .tchiko-root .tchiko-code-text {{
    font-family: {FONT_MONO};
    font-size: 9.2pt;
    color: {CODE_TEXT};
}}

/* ── Floating Dynamic Island Composer ─────────────────────────────────── */
.tchiko-composer {{
    background-color: rgba(16, 19, 28, 0.88);
    border: 1px solid @t_glass_border_strong;
    border-radius: 18px;
    padding: 7px 8px 7px 11px;
    box-shadow: {GLASS_SPECULAR}, 0 10px 30px rgba(0, 0, 0, 0.38);
    transition: border-color 180ms ease, box-shadow 180ms ease;
}}
.tchiko-composer.focused {{
    border-color: alpha(@t_accent, 0.72);
    box-shadow: {GLASS_SPECULAR}, 0 12px 32px rgba(0, 0, 0, 0.42), 0 0 0 3px alpha(@t_accent, 0.16);
}}
entry.tchiko-entry {{
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    outline-style: none;
    color: @t_text;
    caret-color: @t_accent;
    padding: 6px 6px;
    font-size: 10.5pt;
    font-family: {FONT_UI};
    min-height: 24px;
}}
entry.tchiko-entry placeholder, entry.tchiko-entry .placeholder {{ color: @t_muted; }}

/* ── Non-blocking Frosted Banners & Toasts ────────────────────────────── */
.tchiko-banner {{
    background-color: alpha(@t_warning, 0.09);
    border: 1px solid alpha(@t_warning, 0.36);
    border-left: 3px solid @t_warning;
    border-radius: 12px;
    padding: 11px 14px;
    box-shadow: {GLASS_SPECULAR}, 0 6px 20px rgba(0, 0, 0, 0.28);
}}
.tchiko-clarify-card {{
    background-color: @t_glass_surface;
    border: 1px solid alpha(@t_violet, 0.45);
    border-left: 3px solid @t_violet;
    border-radius: 14px;
    padding: 13px 15px;
    box-shadow: {GLASS_SPECULAR}, 0 8px 24px rgba(0, 0, 0, 0.30);
}}
button.tchiko-option-chip {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR};
    background-color: @t_glass_raised;
    color: @t_text;
    border: 1px solid @t_glass_border_strong;
    border-radius: 999px;
    padding: 6px 14px;
    font-size: 9pt;
    font-weight: 600;
    transition: background-color 140ms ease, border-color 140ms ease, box-shadow 140ms ease;
}}
button.tchiko-option-chip:hover {{
    background-color: alpha(@t_violet, 0.18);
    border-color: alpha(@t_violet, 0.72);
    color: #ffffff;
    box-shadow: 0 0 12px alpha(@t_violet, 0.22);
}}
button.tchiko-option-chip:active {{
    background-color: alpha(@t_violet, 0.28);
}}
.tchiko-exp-banner {{
    background-color: alpha(@t_success, 0.09);
    border: 1px solid alpha(@t_success, 0.34);
    border-left: 3px solid @t_success;
    border-radius: 12px;
    padding: 9px 13px;
    box-shadow: {GLASS_SPECULAR};
}}

/* ── Activity timeline & Semantic Micro-Badges ────────────────────────── */
list.tchiko-timeline {{ background-color: transparent; }}
list.tchiko-timeline row {{
    background-color: transparent;
    padding: 8px 14px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.05);
    border-left: 2px solid transparent;
    transition: background-color 140ms ease, border-color 140ms ease;
}}
list.tchiko-timeline row:hover {{
    background-color: rgba(255, 255, 255, 0.035);
    border-left: 2px solid alpha(@t_violet, 0.55);
}}
.tchiko-badge {{
    border-radius: 999px;
    padding: 2px 8px;
    font-size: 7.6pt;
    font-weight: 700;
    font-family: {FONT_MONO};
    letter-spacing: 0.55px;
    border: 1px solid @t_glass_border;
    background-color: rgba(255, 255, 255, 0.06);
    color: @t_text2;
}}
.tchiko-badge.tool {{ background-color: alpha(@t_accent, 0.14); border-color: alpha(@t_accent, 0.34); color: {ACCENT_TEXT}; }}
.tchiko-badge.recover, .tchiko-badge.repair {{ background-color: alpha(@t_warning, 0.14); border-color: alpha(@t_warning, 0.34); color: @t_warning; }}
.tchiko-badge.verify, .tchiko-badge.hardened {{ background-color: alpha(@t_success, 0.14); border-color: alpha(@t_success, 0.34); color: @t_success; }}
.tchiko-badge.verified {{ background-color: alpha(@t_cyan, 0.14); border-color: alpha(@t_cyan, 0.34); color: {CYAN_TEXT}; }}
.tchiko-badge.learn, .tchiko-badge.thinking {{ background-color: alpha(@t_violet, 0.16); border-color: alpha(@t_violet, 0.38); color: {VIOLET_TEXT}; }}
.tchiko-badge.ask {{ background-color: alpha(@t_warning, 0.16); border-color: alpha(@t_warning, 0.36); color: @t_warning; }}
.tchiko-badge.draft {{ background-color: rgba(255, 255, 255, 0.06); border-color: @t_glass_border; color: @t_text2; }}
.tchiko-badge.voice, .tchiko-badge.stt {{ background-color: alpha(@t_cyan, 0.14); border-color: alpha(@t_cyan, 0.34); color: {CYAN_TEXT}; }}
.tchiko-badge.live {{ background-color: alpha(@t_success, 0.14); border-color: alpha(@t_success, 0.34); color: @t_success; }}
.tchiko-badge.screen, .tchiko-badge.desktop {{ background-color: alpha(@t_violet, 0.14); border-color: alpha(@t_violet, 0.34); color: {VIOLET_TEXT}; }}
.tchiko-badge.tts {{ background-color: alpha(@t_accent, 0.14); border-color: alpha(@t_accent, 0.34); color: {ACCENT_TEXT}; }}
.tchiko-badge.service {{ background-color: alpha(@t_warning, 0.14); border-color: alpha(@t_warning, 0.34); color: @t_warning; }}

/* ── Live Mode monitor (right sidebar) ────────────────────────────────── */
.tchiko-live-sidebar {{
    background-color: rgba(12, 14, 21, 0.86);
    border-left: 1px solid rgba(255, 255, 255, 0.08);
    padding: 10px 10px;
}}
.tchiko-live-monitor {{
    background-color: @t_glass_surface;
    border: 1px solid @t_glass_border;
    border-radius: 14px;
    padding: 10px 12px;
    box-shadow: {GLASS_SPECULAR}, 0 6px 20px rgba(0, 0, 0, 0.28);
}}
.tchiko-live-chip {{
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 7.8pt;
    font-weight: 600;
    font-family: {FONT_MONO};
    border: 1px solid @t_glass_border;
    background-color: rgba(255, 255, 255, 0.05);
    color: @t_text2;
}}
.tchiko-live-chip.up {{ background-color: alpha(@t_success, 0.14); border-color: alpha(@t_success, 0.36); color: @t_success; }}
.tchiko-live-chip.down {{ background-color: alpha(@t_accent, 0.14); border-color: alpha(@t_accent, 0.36); color: {ACCENT_TEXT}; }}
.tchiko-live-chip.fallback {{ background-color: alpha(@t_warning, 0.14); border-color: alpha(@t_warning, 0.36); color: @t_warning; }}
.tchiko-live-chip.idle {{ background-color: rgba(255, 255, 255, 0.04); border-color: rgba(255, 255, 255, 0.08); color: @t_muted; }}
.tchiko-service-row {{
    background-color: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 6px 8px;
}}
.tchiko-service-title {{
    font-size: 8.6pt;
    font-weight: 600;
    color: @t_text;
}}
.tchiko-service-detail {{
    font-size: 7.6pt;
    color: @t_muted;
    font-family: {FONT_MONO};
}}
.tchiko-service-detail.error {{ color: {ACCENT_TEXT}; }}
.tchiko-service-detail.starting {{ color: {CYAN_TEXT}; }}
button.tchiko-service-run-btn {{
    background-image: none;
    box-shadow: none;
    background-color: alpha(@t_cyan, 0.16);
    color: {CYAN_TEXT};
    border: 1px solid alpha(@t_cyan, 0.42);
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 7.8pt;
    font-weight: 600;
    font-family: {FONT_MONO};
}}
button.tchiko-service-run-btn:hover {{
    background-color: alpha(@t_cyan, 0.26);
    border-color: @t_cyan;
    color: #ffffff;
}}
button.tchiko-service-run-btn:disabled {{
    background-color: rgba(255, 255, 255, 0.04);
    border-color: rgba(255, 255, 255, 0.08);
    color: @t_muted;
}}

/* ── Experiences & Learning ───────────────────────────────────────────── */
list.tchiko-exp-list {{ background-color: transparent; }}
list.tchiko-exp-list row {{
    background-color: transparent;
    padding: 10px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    border-left: 2px solid transparent;
    border-radius: 8px;
    margin: 2px 4px;
    transition: background-color 140ms ease, border-color 140ms ease;
}}
list.tchiko-exp-list row:hover {{ background-color: rgba(255, 255, 255, 0.04); }}
list.tchiko-exp-list row:selected {{
    background-color: alpha(@t_accent, 0.12);
    border-left: 2px solid @t_accent;
}}
button.tchiko-filter-btn {{
    background-image: none;
    box-shadow: none;
    background-color: @t_glass_surface;
    color: @t_text2;
    border: 1px solid @t_glass_border;
    border-radius: 999px;
    padding: 4px 12px;
    font-size: 8.2pt;
    font-weight: 600;
    font-family: {FONT_MONO};
    transition: background-color 140ms ease, border-color 140ms ease, color 140ms ease;
}}
button.tchiko-filter-btn:hover {{ background-color: rgba(255, 255, 255, 0.08); color: @t_text; }}
button.tchiko-filter-btn:checked {{
    background-color: alpha(@t_violet, 0.18);
    border-color: alpha(@t_violet, 0.62);
    color: #ffffff;
}}
button.tchiko-danger-btn {{
    background-image: none;
    box-shadow: none;
    background-color: alpha(@t_accent, 0.11);
    color: {ACCENT_TEXT};
    border: 1px solid alpha(@t_accent, 0.36);
    border-radius: 10px;
    padding: 5px 12px;
    font-weight: 600;
    font-size: 8.8pt;
}}
button.tchiko-danger-btn:hover {{ background-color: alpha(@t_accent, 0.24); border-color: @t_accent; color: #ffffff; }}
button.tchiko-danger-btn:active {{ background-color: alpha(@t_accent, 0.34); }}
textview.tchiko-code-view, textview.tchiko-code-view text {{
    background-color: rgba(7, 8, 13, 0.92);
    color: {CODE_TEXT};
    font-family: {FONT_MONO};
    font-size: 9pt;
}}
entry.tchiko-search {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR};
    background-color: @t_glass_surface;
    color: @t_text;
    border: 1px solid @t_glass_border;
    border-radius: 10px;
    padding: 6px 11px;
    font-size: 9.4pt;
    transition: border-color 160ms ease, box-shadow 160ms ease;
}}
entry.tchiko-search:focus {{
    border-color: alpha(@t_cyan, 0.65);
    box-shadow: 0 0 0 3px alpha(@t_cyan, 0.14);
}}

/* ── Chat Preview Collapsible Sidebar ─────────────────────────────────── */
.tchiko-chat-sidebar {{
    background-color: rgba(12, 14, 21, 0.86);
    border-right: 1px solid rgba(255, 255, 255, 0.08);
    padding: 10px 8px;
}}
list.tchiko-session-list {{ background-color: transparent; }}
list.tchiko-session-list row {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 8px 10px;
    margin: 3px 0;
    border-left: 2px solid transparent;
    transition: background-color 150ms ease, border-color 150ms ease, box-shadow 150ms ease;
}}
list.tchiko-session-list row:hover {{
    background-color: rgba(255, 255, 255, 0.05);
    border-color: rgba(255, 255, 255, 0.07);
}}
list.tchiko-session-list row:selected {{
    background-color: alpha(@t_accent, 0.12);
    border-color: alpha(@t_accent, 0.24);
    border-left: 2px solid @t_accent;
    box-shadow: {GLASS_SPECULAR};
}}
.tchiko-session-title {{ font-size: 9.2pt; font-weight: 600; color: @t_text; }}
.tchiko-session-meta {{ font-size: 7.7pt; color: @t_muted; font-family: {FONT_MONO}; }}

/* ── Settings ─────────────────────────────────────────────────────────── */
.tchiko-sidebar {{
    background-color: rgba(12, 14, 21, 0.86);
    border-right: 1px solid rgba(255, 255, 255, 0.08);
    padding: 10px 8px;
}}
.tchiko-sidebar button {{
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    box-shadow: none;
    border-radius: 11px;
    padding: 8px 12px;
    color: @t_text2;
    font-weight: 600;
    font-size: 9.8pt;
    transition: background-color 150ms ease, color 150ms ease, border-color 150ms ease;
}}
.tchiko-sidebar button:hover {{ background-color: rgba(255, 255, 255, 0.06); color: @t_text; }}
.tchiko-sidebar button:checked {{
    background-color: alpha(@t_accent, 0.14);
    border-color: alpha(@t_accent, 0.30);
    color: #ffffff;
    box-shadow: {GLASS_SPECULAR};
}}
.tchiko-sidebar button:checked image {{ color: {ACCENT_TEXT}; }}
.tchiko-row {{ padding: 12px 16px; }}
.tchiko-row-title {{ font-weight: 600; }}
.tchiko-hero-ok {{ background-color: alpha(@t_success, 0.07); border-color: alpha(@t_success, 0.34); }}
.tchiko-hero-review {{ background-color: alpha(@t_warning, 0.07); border-color: alpha(@t_warning, 0.34); }}
button.tchiko-coat {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR};
    background-color: @t_glass_raised;
    border: 1.5px solid @t_glass_border;
    border-radius: 14px;
    padding: 8px 10px 6px 10px;
    transition: border-color 160ms ease, background-color 160ms ease;
}}
button.tchiko-coat:hover {{ border-color: @t_glass_border_strong; background-color: rgba(34, 39, 54, 0.90); }}
button.tchiko-coat:checked {{ border-color: @t_accent; background-color: alpha(@t_accent, 0.12); }}
button.tchiko-coat label {{ font-size: 8.5pt; font-weight: 600; color: @t_text2; }}
button.tchiko-coat:checked label {{ color: @t_text; }}

/* ── Controls ─────────────────────────────────────────────────────────── */
.tchiko-root switch {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.10);
    box-shadow: none;
    border-radius: 999px;
    min-width: 42px;
    min-height: 22px;
    font-size: 0;
    transition: background-color 180ms ease, border-color 180ms ease;
}}
.tchiko-root switch:checked {{ background-color: @t_accent; border-color: alpha(@t_accent, 0.65); }}
.tchiko-root switch slider {{
    background-image: none;
    background-color: #ffffff;
    border: none;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.45);
    border-radius: 999px;
    min-width: 18px;
    min-height: 18px;
    margin: 2px;
}}
.tchiko-root switch image {{ color: transparent; }}
.tchiko-root combobox button, .tchiko-root combobox button.combo {{
    background-image: none;
    box-shadow: {GLASS_SPECULAR};
    background-color: @t_glass_raised;
    color: @t_text;
    border: 1px solid @t_glass_border;
    border-radius: 10px;
    padding: 5px 10px;
    font-size: 9.4pt;
    min-height: 22px;
}}
.tchiko-root combobox button:hover {{ border-color: @t_glass_border_strong; background-color: rgba(36, 42, 58, 0.92); }}
.tchiko-root scale trough {{
    background-color: rgba(255, 255, 255, 0.14);
    border: none;
    border-radius: 999px;
    min-height: 4px;
}}
.tchiko-root scale highlight {{ background-color: @t_accent; border: none; border-radius: 999px; }}
.tchiko-root scale slider {{
    background-image: none;
    background-color: #ffffff;
    border: none;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.50);
    border-radius: 999px;
    min-width: 16px;
    min-height: 16px;
    margin: -6px;
}}
.tchiko-root spinner, .tchiko-bubble spinner {{ color: @t_violet; }}

/* ── Menus & tooltips (process-wide: these are all Tchiko's) ──────────── */
menu, .menu, .context-menu {{
    background-color: rgba(18, 21, 31, 0.95);
    border: 1px solid {GLASS_BORDER_STRONG};
    border-radius: 14px;
    padding: 6px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.58), {GLASS_SPECULAR};
    font-family: {FONT_UI};
    font-size: 9.6pt;
}}
menu menuitem {{
    color: {TEXT};
    border-radius: 9px;
    padding: 6px 12px;
    min-height: 20px;
}}
menu menuitem:hover {{ background-color: rgba(255, 255, 255, 0.09); color: #ffffff; }}
menu menuitem:disabled {{ color: {TEXT_MUTED}; }}
menu menuitem check {{ min-width: 14px; min-height: 14px; }}
menu menuitem accelerator {{ color: {TEXT_MUTED}; }}
menu separator {{ background-color: rgba(255, 255, 255, 0.09); margin: 5px 4px; min-height: 1px; }}
menu menuitem arrow {{ color: {TEXT_MUTED}; }}
tooltip, tooltip.background {{
    background-color: rgba(10, 12, 18, 0.95);
    border: 1px solid {GLASS_BORDER_STRONG};
    border-radius: 10px;
    padding: 3px 6px;
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.48);
}}
tooltip label {{ color: {TEXT}; font-family: {FONT_UI}; font-size: 8.6pt; }}

/* ── Floating Companion (Dynamic Island / Spatial HUD) ────────────────── */
window.tchiko-ghost-win, .tchiko-ghost-transparent, .tchiko-ghost-box {{
    background-color: rgba(0, 0, 0, 0);
    background-image: none;
    border: none;
    box-shadow: none;
}}
.tchiko-bubble, .tchiko-bubble * {{ font-family: {FONT_UI}; }}
.tchiko-bubble {{
    background-color: rgba(14, 17, 25, 0.92);
    border: 1px solid {GLASS_BORDER_STRONG};
    border-radius: 20px;
    padding: 10px 10px 13px 14px;
    margin: 6px 14px 0px 14px;
    box-shadow: 0 18px 42px rgba(0, 0, 0, 0.60), {GLASS_SPECULAR};
    color: {TEXT};
}}
.tchiko-bubble label {{ color: {TEXT}; }}
.tchiko-bubble .bubble-name {{ font-weight: 700; font-size: 9.2pt; }}
.tchiko-bubble .bubble-state {{ font-size: 8.0pt; color: {TEXT_MUTED}; font-family: {FONT_MONO}; letter-spacing: 0.3px; }}
.tchiko-bubble .bubble-body {{ font-size: 9.5pt; }}
.tchiko-bubble button.tchiko-icon-btn {{ padding: 3px; min-width: 18px; min-height: 18px; color: {TEXT_MUTED}; border-radius: 999px; }}
.tchiko-bubble button.tchiko-icon-btn:hover {{ color: {TEXT}; background-color: rgba(255, 255, 255, 0.10); }}
.tchiko-status-dot {{
    background-color: {SUCCESS};
    border-radius: 999px;
    min-width: 7px;
    min-height: 7px;
}}
.tchiko-status-dot.ready {{ background-color: {SUCCESS}; box-shadow: 0 0 8px alpha({SUCCESS}, 0.65); }}
.tchiko-status-dot.listening {{ background-color: {CYAN}; box-shadow: 0 0 9px alpha({CYAN}, 0.78); }}
.tchiko-status-dot.thinking {{ background-color: {VIOLET}; box-shadow: 0 0 9px alpha({VIOLET}, 0.78); }}
.tchiko-status-dot.executing {{ background-color: {ACCENT}; box-shadow: 0 0 9px alpha({ACCENT}, 0.78); }}
.tchiko-status-dot.alert {{ background-color: {WARNING}; box-shadow: 0 0 9px alpha({WARNING}, 0.80); }}
.tchiko-status-dot.muted {{ background-color: {TEXT_MUTED}; }}

.tchiko-hover-dock {{
    background-color: rgba(14, 17, 25, 0.90);
    border: 1px solid {GLASS_BORDER_STRONG};
    border-radius: 999px;
    padding: 4px 7px;
    margin: 0px 12px 8px 12px;
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.54), {GLASS_SPECULAR};
}}
.tchiko-hover-dock button.tchiko-icon-btn {{
    color: {TEXT_SECONDARY};
    padding: 5px;
    min-width: 22px;
    min-height: 22px;
    border-radius: 999px;
}}
.tchiko-hover-dock button.tchiko-icon-btn:hover {{
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.12);
}}
.tchiko-hover-dock button.voice-active,
.tchiko-composer button.voice-active {{
    color: {CYAN_TEXT};
    background-color: alpha({CYAN}, 0.18);
    border: 1px solid alpha({CYAN}, 0.62);
    box-shadow: 0 0 12px alpha({CYAN}, 0.25);
}}
button.tchiko-voice-pill {{
    background-image: none;
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.52), {GLASS_SPECULAR};
    background-color: rgba(14, 17, 26, 0.92);
    color: {CYAN_TEXT};
    border: 1px solid alpha({CYAN}, 0.52);
    border-radius: 999px;
    padding: 4px 13px;
    margin: 0px 10px 6px 10px;
    font-family: {FONT_MONO};
    font-size: 8.1pt;
    font-weight: 700;
    letter-spacing: 0.3px;
    transition: background-color 180ms ease, border-color 180ms ease, color 180ms ease, box-shadow 180ms ease;
}}
button.tchiko-voice-pill:hover {{
    background-color: rgba(28, 33, 47, 0.96);
    border-color: {ACCENT};
    color: {ACCENT_TEXT};
}}
button.tchiko-voice-pill.hearing {{
    color: #ffffff;
    border-color: {CYAN};
    background-color: alpha({CYAN}, 0.26);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.50), 0 0 16px alpha({CYAN}, 0.32);
}}
button.tchiko-voice-pill.transcribing {{
    color: {VIOLET_TEXT};
    border-color: alpha({VIOLET}, 0.65);
    background-color: alpha({VIOLET}, 0.18);
}}
button.tchiko-voice-pill.speaking {{
    color: {ACCENT_TEXT};
    border-color: alpha({ACCENT}, 0.72);
    background-color: alpha({ACCENT}, 0.18);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.50), 0 0 16px alpha({ACCENT}, 0.28);
}}
button.tchiko-voice-pill.controlling {{
    color: #ffffff;
    border-color: {ACCENT};
    background-color: alpha({ACCENT}, 0.26);
}}
button.tchiko-voice-pill.error {{
    color: {WARNING};
    border-color: alpha({WARNING}, 0.68);
    background-color: alpha({WARNING}, 0.14);
}}
button.tchiko-desktop-stop-pill {{
    background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.16), rgba(0, 0, 0, 0.08));
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.54), 0 0 18px alpha({ACCENT}, 0.35);
    background-color: rgba(229, 72, 77, 0.94);
    color: #ffffff;
    border: 1px solid rgba(255, 165, 168, 0.72);
    border-radius: 999px;
    padding: 5px 14px;
    margin: 0px 10px 6px 10px;
    font-family: {FONT_MONO};
    font-size: 8.1pt;
    font-weight: 700;
}}
button.tchiko-desktop-stop-pill:hover {{
    background-color: #f2555a;
}}

.tchiko-quick-pill {{
    background-color: rgba(14, 17, 26, 0.94);
    border: 1px solid alpha(@t_accent, 0.60);
    border-radius: 999px;
    padding: 5px 6px 5px 14px;
    margin: 2px 14px 12px 14px;
    box-shadow: 0 14px 32px rgba(0, 0, 0, 0.55), {GLASS_SPECULAR}, 0 0 0 3px alpha(@t_accent, 0.14);
}}
.tchiko-quick-pill button.tchiko-icon-btn {{ color: {TEXT_MUTED}; padding: 4px; border-radius: 999px; }}
.tchiko-quick-pill button.tchiko-icon-btn:hover {{ color: {TEXT}; background-color: rgba(255, 255, 255, 0.10); }}
.tchiko-quick-pill button.tchiko-send {{ min-width: 26px; min-height: 26px; border-radius: 999px; }}
.tchiko-quick-pill entry.tchiko-entry {{ font-size: 9.8pt; padding: 3px 4px; min-height: 22px; }}

/* ── Environment Vault & Passwords Locker ─────────────────────────────── */
.tchiko-vault-kpi {{
    background-color: rgba(16, 19, 28, 0.86);
    border: 1px solid @t_glass_border;
    border-radius: 16px;
    padding: 12px 16px;
    box-shadow: {GLASS_SPECULAR}, 0 8px 24px rgba(0, 0, 0, 0.28);
}}
.tchiko-vault-tab-btn {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.035);
    border: 1px solid @t_glass_border;
    border-radius: 12px;
    padding: 7px 12px;
    box-shadow: {GLASS_SPECULAR};
    transition: background-color 150ms ease, border-color 150ms ease, box-shadow 150ms ease;
}}
.tchiko-vault-tab-btn:hover {{
    background-color: rgba(255, 255, 255, 0.08);
    border-color: @t_glass_border_strong;
}}
.tchiko-vault-tab-btn.active {{
    background-color: alpha(@t_violet, 0.14);
    border-color: alpha(@t_violet, 0.48);
    box-shadow: {GLASS_SPECULAR}, 0 0 14px alpha(@t_violet, 0.16);
}}
.tchiko-vault-tab-btn.has-saved {{
    border-bottom: 2px solid alpha(@t_success, 0.72);
}}
.tchiko-vault-notebook {{
    background-color: transparent;
}}
.tchiko-vault-notebook > header {{
    background-color: rgba(12, 14, 21, 0.72);
    border-bottom: 1px solid @t_glass_border;
    padding: 6px 20px;
}}
.tchiko-vault-notebook > header tabs tab {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 999px;
    padding: 5px 16px;
    margin: 2px 4px;
    color: @t_text2;
    font-family: {FONT_MONO};
    font-size: 8.8pt;
    font-weight: 600;
    letter-spacing: 0.3px;
    box-shadow: none;
}}
.tchiko-vault-notebook > header tabs tab:hover {{
    background-color: rgba(255, 255, 255, 0.06);
    color: @t_text;
}}
.tchiko-vault-notebook > header tabs tab:checked {{
    background-color: rgba(255, 255, 255, 0.11);
    border-color: @t_glass_border_strong;
    color: #ffffff;
    box-shadow: {GLASS_SPECULAR};
}}
.tchiko-vault-card {{
    background-color: rgba(16, 19, 28, 0.80);
    border: 1px solid @t_glass_border;
    border-left: 3px solid rgba(255, 255, 255, 0.12);
    border-radius: 14px;
    padding: 13px 15px;
    box-shadow: {GLASS_SPECULAR}, 0 6px 18px rgba(0, 0, 0, 0.22);
    transition: border-color 160ms ease, background-color 160ms ease;
}}
.tchiko-vault-card:hover {{
    background-color: rgba(22, 26, 38, 0.88);
    border-color: @t_glass_border_strong;
}}
.tchiko-vault-card.saved {{
    border-color: alpha(@t_success, 0.26);
    border-left: 3px solid @t_success;
    background-color: rgba(14, 22, 23, 0.84);
}}
.tchiko-vault-card.env {{
    border-color: alpha(@t_cyan, 0.26);
    border-left: 3px solid @t_cyan;
    background-color: rgba(13, 21, 28, 0.82);
}}
.tchiko-vault-card.config {{
    border-color: alpha(@t_violet, 0.26);
    border-left: 3px solid @t_violet;
}}
.tchiko-vault-card.error {{
    border-color: alpha(@t_accent, 0.42);
    border-left: 3px solid @t_accent;
}}
.tchiko-vault-icon-tile {{
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid @t_glass_border;
    border-radius: 10px;
    padding: 7px;
    color: @t_text2;
}}
.tchiko-vault-icon-tile.token {{
    background-color: alpha(@t_violet, 0.14);
    border-color: alpha(@t_violet, 0.30);
    color: {VIOLET_TEXT};
}}
.tchiko-vault-icon-tile.url {{
    background-color: alpha(@t_cyan, 0.12);
    border-color: alpha(@t_cyan, 0.28);
    color: {CYAN_TEXT};
}}
.tchiko-vault-icon-tile.api_key {{
    background-color: alpha(@t_accent, 0.13);
    border-color: alpha(@t_accent, 0.30);
    color: {ACCENT_TEXT};
}}
.tchiko-vault-mask-bar {{
    background-color: alpha(@t_success, 0.08);
    border: 1px solid alpha(@t_success, 0.24);
    border-radius: 9px;
    padding: 5px 10px;
}}
.tchiko-vault-mask-bar.env {{
    background-color: alpha(@t_cyan, 0.08);
    border-color: alpha(@t_cyan, 0.24);
}}
.tchiko-vault-mask-bar label {{
    font-family: {FONT_MONO};
    font-size: 8.3pt;
    color: @t_success;
}}
.tchiko-vault-mask-bar.env label {{
    color: {CYAN_TEXT};
}}
.tchiko-vault-entry-wrap {{
    background-color: rgba(9, 11, 17, 0.88);
    border: 1px solid @t_glass_border_strong;
    border-radius: 10px;
    padding: 2px 5px 2px 8px;
    transition: border-color 160ms ease, box-shadow 160ms ease;
}}
.tchiko-vault-entry-wrap:focus-within {{
    border-color: alpha(@t_cyan, 0.65);
    box-shadow: 0 0 0 3px alpha(@t_cyan, 0.13);
}}
entry.tchiko-vault-entry {{
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    outline-style: none;
    color: @t_text;
    caret-color: @t_cyan;
    font-family: {FONT_MONO};
    font-size: 9.2pt;
    padding: 5px 4px;
    min-height: 22px;
}}
entry.tchiko-vault-entry placeholder, entry.tchiko-vault-entry .placeholder {{
    color: @t_muted;
    font-family: {FONT_UI};
}}
.tchiko-env-chip {{
    background-color: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 6px;
    padding: 1px 6px;
    font-family: {FONT_MONO};
    font-size: 7.4pt;
    color: @t_text2;
}}
.tchiko-vault-status-pill {{
    border-radius: 999px;
    padding: 2px 9px;
    font-family: {FONT_MONO};
    font-size: 7.7pt;
    font-weight: 700;
    letter-spacing: 0.4px;
    border: 1px solid @t_glass_border;
    background-color: rgba(255, 255, 255, 0.05);
    color: @t_muted;
}}
.tchiko-vault-status-pill.saved {{
    color: @t_success;
    border-color: alpha(@t_success, 0.36);
    background-color: alpha(@t_success, 0.12);
}}
.tchiko-vault-status-pill.env {{
    color: {CYAN_TEXT};
    border-color: alpha(@t_cyan, 0.36);
    background-color: alpha(@t_cyan, 0.12);
}}
.tchiko-vault-status-pill.config {{
    color: {VIOLET_TEXT};
    border-color: alpha(@t_violet, 0.36);
    background-color: alpha(@t_violet, 0.12);
}}
.tchiko-vault-status-pill.error {{
    color: {ACCENT_TEXT};
    border-color: alpha(@t_accent, 0.44);
    background-color: alpha(@t_accent, 0.14);
}}
.tchiko-vault-toast {{
    background-color: rgba(14, 17, 25, 0.92);
    border-top: 1px solid @t_glass_border;
    padding: 8px 20px;
}}
.tchiko-vault-toast.ok {{
    background-color: alpha(@t_success, 0.10);
    border-top-color: alpha(@t_success, 0.34);
}}
.tchiko-vault-toast.warn {{
    background-color: alpha(@t_warning, 0.10);
    border-top-color: alpha(@t_warning, 0.34);
}}
.tchiko-vault-toast.error {{
    background-color: alpha(@t_accent, 0.11);
    border-top-color: alpha(@t_accent, 0.38);
}}

/* ── Keyboard Focus Rings (a11y) ──────────────────────────────────────── */
.tchiko-root button:focus,
.tchiko-root switch:focus,
.tchiko-segmented button:focus {{
    outline-color: alpha(@t_cyan, 0.78);
    outline-style: solid;
    outline-width: 2px;
    outline-offset: 1px;
}}

/* ── Inline Collapsible Reasoning / Tool Step Card ────────────────────── */
.tchiko-steps-card {{
    background-color: rgba(14, 17, 26, 0.72);
    border: 1px solid @t_glass_border;
    border-left: 2px solid alpha(@t_violet, 0.52);
    border-radius: 12px;
    padding: 4px 10px;
    box-shadow: {GLASS_SPECULAR};
}}
button.tchiko-steps-toggle {{
    background-image: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    padding: 3px 4px;
    color: {VIOLET_TEXT};
    font-family: {FONT_MONO};
    font-size: 8.2pt;
    font-weight: 600;
}}
button.tchiko-steps-toggle:hover {{
    color: #ffffff;
}}
.tchiko-steps-body {{
    border-top: 1px solid rgba(255, 255, 255, 0.06);
    padding-top: 6px;
    margin-top: 4px;
}}

/* ── Command Palette (Ctrl+K) ─────────────────────────────────────────── */
window.tchiko-palette-win {{
    background-color: rgba(12, 14, 22, 0.96);
    border: 1px solid @t_glass_border_strong;
    border-radius: 18px;
    box-shadow: 0 28px 72px rgba(0, 0, 0, 0.72), {GLASS_SPECULAR};
}}
list.tchiko-palette-list {{
    background-color: transparent;
}}
list.tchiko-palette-list row {{
    background-color: transparent;
    border-radius: 10px;
    padding: 8px 12px;
    margin: 2px 6px;
    border-left: 2px solid transparent;
}}
list.tchiko-palette-list row:hover {{
    background-color: rgba(255, 255, 255, 0.06);
}}
list.tchiko-palette-list row:selected {{
    background-color: alpha(@t_violet, 0.16);
    border-left: 2px solid @t_violet;
}}

/* ── 3-Step Visual Stepper (Pair Window etc.) ─────────────────────────── */
.tchiko-stepper-pill {{
    background-color: rgba(255, 255, 255, 0.04);
    border: 1px solid @t_glass_border;
    border-radius: 999px;
    padding: 4px 10px;
    font-family: {FONT_MONO};
    font-size: 7.8pt;
    font-weight: 600;
    color: @t_muted;
}}
.tchiko-stepper-pill.active {{
    background-color: alpha(@t_cyan, 0.14);
    border-color: alpha(@t_cyan, 0.45);
    color: {CYAN_TEXT};
}}
.tchiko-stepper-pill.done {{
    background-color: alpha(@t_success, 0.14);
    border-color: alpha(@t_success, 0.42);
    color: @t_success;
}}

/* ── Draggable Resizable Paned Dividers ───────────────────────────────── */
.tchiko-root paned > separator {{
    background-color: rgba(255, 255, 255, 0.08);
    min-width: 5px;
    min-height: 5px;
    transition: background-color 150ms ease;
}}
.tchiko-root paned > separator:hover,
.tchiko-root paned > separator:active {{
    background-color: alpha(@t_violet, 0.55);
}}
"""

_theme_installed = False
APP_ICON_PATH = Path(__file__).resolve().parent.parent / "assets" / "tchiko-assistant.png"


def apply_app_icon() -> None:
    """Show the Tchiko BoopFace mark on GTK windows and the taskbar."""
    if not APP_ICON_PATH.is_file():
        return
    try:
        Gtk.Window.set_default_icon_from_file(str(APP_ICON_PATH))
    except Exception:
        return


def enable_frosted_window(win: Gtk.Window, *, frameless: bool = False) -> None:
    """Apply zero-chrome frosted acrylic styling safely to a top-level GTK3 window.

    Uses an RGBA visual when the compositor supports alpha transparency, and falls
    back gracefully to the dark obsidian glass base on Xvfb / non-composited displays.
    """
    ctx = win.get_style_context()
    ctx.add_class("tchiko-glass-window")
    try:
        screen = win.get_screen()
        if screen is not None and screen.is_composited():
            visual = screen.get_rgba_visual()
            if visual is not None:
                win.set_visual(visual)
    except Exception:
        pass
    if frameless:
        try:
            win.set_decorated(False)
        except Exception:
            pass


STATE_COLORS = {
    "idle": SUCCESS,
    "ready": SUCCESS,
    "verify": SUCCESS,
    "listening": CYAN,
    "hearing": CYAN,
    "thinking": VIOLET,
    "transcribing": VIOLET,
    "planning": VIOLET,
    "executing": ACCENT,
    "speaking": ACCENT,
    "controlling": ACCENT,
    "alert": WARNING,
    "confirm": WARNING,
    "recover": WARNING,
    "error": WARNING,
    "muted": TEXT_MUTED,
}


def state_color(state: str) -> str:
    """Map an agent / voice state string to its semantic Skydive color."""
    return STATE_COLORS.get((state or "").strip().lower(), SUCCESS)


def apply_theme() -> None:
    """Install the Tchiko stylesheet for this process (idempotent)."""
    global _theme_installed
    if _theme_installed:
        return
    screen = Gdk.Screen.get_default()
    if screen is None:
        return
    apply_app_icon()
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    _theme_installed = True


# ── Widget helpers ───────────────────────────────────────────────────────────
def icon(name: str, pixel_size: int = 16) -> Gtk.Image:
    """Symbolic icon that inherits the surrounding CSS text colour."""
    img = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.MENU)
    img.set_pixel_size(pixel_size)
    return img


def set_accessible_name(widget: Gtk.Widget, name: str, description: str = "") -> None:
    """Attach an ATK accessible name (and optional description) for screen readers."""
    if not name:
        return
    try:
        atk = widget.get_accessible()
        if atk is not None:
            atk.set_name(name)
            if description:
                atk.set_description(description)
    except Exception:
        pass


def icon_button(icon_name: str, tooltip: str, css_class: str = "tchiko-icon-btn", pixel_size: int = 16) -> Gtk.Button:
    btn = Gtk.Button()
    btn.set_image(icon(icon_name, pixel_size))
    btn.set_always_show_image(True)
    btn.set_tooltip_text(tooltip)
    btn.set_relief(Gtk.ReliefStyle.NONE)
    btn.set_valign(Gtk.Align.CENTER)
    btn.get_style_context().add_class(css_class)
    set_accessible_name(btn, tooltip)
    return btn


def label(text: str = "", *classes: str, xalign: float = 0.0, wrap: bool = False, selectable: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign)
    for cls in classes:
        lbl.get_style_context().add_class(cls)
    if wrap:
        lbl.set_line_wrap(True)
        lbl.set_line_wrap_mode(2)  # Pango.WrapMode.WORD_CHAR
    lbl.set_selectable(selectable)
    return lbl


def flash_button_icon(btn: Gtk.Button, done_icon: str = "object-select-symbolic", ms: int = 1400) -> None:
    """Swap a button's icon briefly to confirm an action (e.g. copied)."""
    from gi.repository import GLib

    original = btn.get_image()
    size = original.get_pixel_size() if isinstance(original, Gtk.Image) else 16
    btn.set_image(icon(done_icon, size))

    def _restore() -> bool:
        if original is not None:
            btn.set_image(original)
        return False

    GLib.timeout_add(ms, _restore)


def _hex_rgb(value: str) -> Tuple[float, float, float]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def level_color(fraction: float) -> str:
    """Status colour for a utilisation level: calm until it matters."""
    if fraction >= 0.90:
        return ACCENT
    if fraction >= 0.75:
        return WARNING
    return SUCCESS


_GI_CAIRO_OK: Optional[bool] = None


def surface_to_pixbuf(surface, width: int, height: int):
    """Convert a Cairo ARGB32 ImageSurface to a GdkPixbuf.Pixbuf without requiring python3-gi-cairo."""
    global _GI_CAIRO_OK
    import io

    from gi.repository import GdkPixbuf

    surface.flush()
    if _GI_CAIRO_OK is not False:
        try:
            pb = Gdk.pixbuf_get_from_surface(surface, 0, 0, width, height)
            if pb is not None:
                _GI_CAIRO_OK = True
                return pb
        except Exception:
            _GI_CAIRO_OK = False

    buf = io.BytesIO()
    surface.write_to_png(buf)
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    loader.write(buf.getvalue())
    loader.close()
    return loader.get_pixbuf()


def safe_scale_factor(widget) -> int:
    """Return a positive HiDPI scale factor without triggering Gtk-CRITICAL on invalid/destroyed widgets."""
    try:
        if isinstance(widget, Gtk.Widget) and widget.__grefcount__ > 0 and not widget.in_destruction():
            return max(1, int(widget.get_scale_factor()))
    except Exception:
        pass
    return 1


def set_hidpi_pixbuf(image: Gtk.Image, pixbuf, logical_size: int) -> None:
    """Show `pixbuf` at `logical_size` px, using all of its pixels on HiDPI screens.

    A plain `set_from_pixbuf` maps pixbuf pixels 1:1 to logical pixels, which looks soft at 2x
    scaling. Going through the icon path lets GTK map a (size x scale) pixbuf to device pixels.
    """
    image.set_from_gicon(pixbuf, Gtk.IconSize.DIALOG)
    image.set_pixel_size(logical_size)


class AvatarImage(Gtk.Image):
    """Paint an animated avatar without changing GTK's icon requisition every frame."""

    def __init__(self, renderer, size: int) -> None:
        super().__init__()
        self._renderer = renderer
        self._size = size
        self._theme = "phantom_cyan"
        self._opacity = 1.0
        self._surface = None
        self._dirty = True
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(size, size)
        try:
            gi.require_foreign("cairo")
        except ImportError:
            self._native = False
        else:
            self._native = True
            self.connect("draw", self._paint)

    def refresh(self, size: int, theme: str, opacity: float = 1.0) -> None:
        if size != self._size:
            self._size = size
            self.set_size_request(size, size)
        self._theme = theme
        self._opacity = opacity
        if self._native:
            self._dirty = True
            self.queue_draw()
        else:
            px = size * safe_scale_factor(self)
            set_hidpi_pixbuf(self, self._renderer.render_to_pixbuf(px, px, theme, opacity), size)

    def _paint(self, _widget, cr) -> bool:
        import cairo

        scale = safe_scale_factor(self)
        px = self._size * scale
        if self._surface is None or self._surface.get_width() != px:
            self._surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
            self._dirty = True
        if self._dirty:
            self._renderer.draw(cairo.Context(self._surface), px, px, self._theme, self._opacity)
            self._dirty = False
        cr.scale(1.0 / scale, 1.0 / scale)
        cr.set_source_surface(self._surface, 0, 0)
        cr.paint()
        return True


class StateOrb(Gtk.DrawingArea):
    """Organic morphing state indicator (Cairo) for pills, headers, and thinking badges.

    Pauses its tick timer automatically when hidden or idle to keep CPU usage near zero.
    Does NOT touch BoopFace SVG — this is a compact secondary semantic indicator.
    """

    def __init__(self, size: int = 16, state: str = "ready") -> None:
        super().__init__()
        self._size = max(10, int(size))
        self._state = (state or "ready").strip().lower()
        self._phase = 0.0
        self._timer_id: Optional[int] = None
        self.set_size_request(self._size, self._size)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._on_draw)
        self.connect("map", lambda *_: self._sync_timer())
        self.connect("unmap", lambda *_: self._stop_timer())
        self.connect("destroy", lambda *_: self._stop_timer())

    def set_state(self, state: str) -> None:
        new_state = (state or "ready").strip().lower()
        if new_state == self._state:
            return
        self._state = new_state
        self._sync_timer()
        self.queue_draw()

    @property
    def state(self) -> str:
        return self._state

    def _is_animated(self) -> bool:
        return self._state in (
            "listening", "hearing", "thinking", "transcribing", "planning",
            "executing", "speaking", "controlling", "alert", "confirm", "recover", "error",
        )

    def _sync_timer(self) -> None:
        if self._is_animated() and self.get_mapped():
            if self._timer_id is None:
                from gi.repository import GLib

                self._timer_id = GLib.timeout_add(33, self._on_tick)
        else:
            self._stop_timer()

    def _stop_timer(self) -> None:
        if self._timer_id is not None:
            from gi.repository import GLib

            tid, self._timer_id = self._timer_id, None
            try:
                GLib.source_remove(tid)
            except Exception:
                pass

    def _on_tick(self) -> bool:
        if not self.get_mapped() or not self._is_animated():
            self._timer_id = None
            return False
        self._phase += 0.16
        self.queue_draw()
        return True

    def _on_draw(self, _widget: Gtk.Widget, cr) -> bool:
        alloc = self.get_allocation()
        w = float(max(alloc.width, self._size))
        h = float(max(alloc.height, self._size))
        cx, cy = w * 0.5, h * 0.5
        base_r = min(w, h) * 0.30
        r, g, b = _hex_rgb(state_color(self._state))
        p = self._phase

        if self._state in ("thinking", "transcribing", "planning"):
            # Dual rotating arc around breathing core (Violet)
            cr.set_source_rgba(r, g, b, 0.22)
            cr.arc(cx, cy, base_r * 1.45, 0, math.tau)
            cr.fill()
            cr.set_line_width(max(1.4, base_r * 0.34))
            cr.set_line_cap(1)  # ROUND
            cr.set_source_rgba(r, g, b, 0.95)
            cr.arc(cx, cy, base_r * 1.25, p, p + math.pi * 0.85)
            cr.stroke()
            cr.set_source_rgba(r, g, b, 0.45)
            cr.arc(cx, cy, base_r * 1.25, p + math.pi, p + math.pi * 1.65)
            cr.stroke()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.90)
            cr.arc(cx, cy, base_r * 0.46, 0, math.tau)
            cr.fill()
        elif self._state in ("listening", "hearing"):
            # Pulsing acoustic halo (Cyan)
            wave = 0.5 + 0.5 * math.sin(p * 1.7)
            cr.set_source_rgba(r, g, b, 0.26 * (1.0 - wave * 0.5))
            cr.arc(cx, cy, base_r * (1.15 + wave * 0.60), 0, math.tau)
            cr.fill()
            cr.set_source_rgba(r, g, b, 0.96)
            cr.arc(cx, cy, base_r * (0.88 + wave * 0.14), 0, math.tau)
            cr.fill()
        elif self._state in ("executing", "speaking", "controlling"):
            # Crisp directional diamond/pulse (Crimson)
            pulse = 0.88 + 0.22 * math.sin(p * 2.2)
            cr.set_source_rgba(r, g, b, 0.25)
            cr.arc(cx, cy, base_r * 1.55 * pulse, 0, math.tau)
            cr.fill()
            d = base_r * 1.05 * pulse
            cr.move_to(cx, cy - d)
            cr.line_to(cx + d, cy)
            cr.line_to(cx, cy + d)
            cr.line_to(cx - d, cy)
            cr.close_path()
            cr.set_source_rgba(r, g, b, 0.98)
            cr.fill()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.85)
            cr.arc(cx, cy, d * 0.28, 0, math.tau)
            cr.fill()
        elif self._state in ("alert", "confirm", "recover", "error"):
            # Beacon pulse (Amber)
            wave = 0.5 + 0.5 * math.sin(p * 1.4)
            cr.set_source_rgba(r, g, b, 0.30)
            cr.arc(cx, cy, base_r * (1.10 + wave * 0.50), 0, math.tau)
            cr.fill()
            cr.set_source_rgba(r, g, b, 0.96)
            cr.arc(cx, cy, base_r * 0.90, 0, math.tau)
            cr.fill()
        else:
            # Calm ambient dot (Emerald ready / muted)
            cr.set_source_rgba(r, g, b, 0.22)
            cr.arc(cx, cy, base_r * 1.38, 0, math.tau)
            cr.fill()
            cr.set_source_rgba(r, g, b, 0.94)
            cr.arc(cx, cy, base_r * 0.88, 0, math.tau)
            cr.fill()
        return True


class BargeInWaveform(Gtk.DrawingArea):
    """Compact 5-bar reactive audio waveform for voice pills and composers."""

    BAR_COUNT = 5

    def __init__(self, width: int = 24, height: int = 14) -> None:
        super().__init__()
        self._w = width
        self._h = height
        self._mode = "idle"
        self._level = 0.0
        self._phase = 0.0
        self._timer_id: Optional[int] = None
        self.set_size_request(width, height)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._on_draw)
        self.connect("map", lambda *_: self._sync_timer())
        self.connect("unmap", lambda *_: self._stop_timer())
        self.connect("destroy", lambda *_: self._stop_timer())

    def set_mode(self, mode: str) -> None:
        m = (mode or "idle").strip().lower()
        if m == self._mode:
            return
        self._mode = m
        self._sync_timer()
        self.queue_draw()

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))
        if self.get_mapped():
            self.queue_draw()

    def _is_active(self) -> bool:
        return self._mode in ("listening", "hearing", "speaking", "transcribing")

    def _sync_timer(self) -> None:
        if self._is_active() and self.get_mapped():
            if self._timer_id is None:
                from gi.repository import GLib

                self._timer_id = GLib.timeout_add(45, self._on_tick)
        else:
            self._stop_timer()

    def _stop_timer(self) -> None:
        if self._timer_id is not None:
            from gi.repository import GLib

            tid, self._timer_id = self._timer_id, None
            try:
                GLib.source_remove(tid)
            except Exception:
                pass

    def _on_tick(self) -> bool:
        if not self.get_mapped() or not self._is_active():
            self._timer_id = None
            return False
        self._phase += 0.34
        self.queue_draw()
        return True

    def _on_draw(self, _widget: Gtk.Widget, cr) -> bool:
        alloc = self.get_allocation()
        w = float(max(alloc.width, self._w))
        h = float(max(alloc.height, self._h))
        gap = 2.0
        bar_w = max(2.0, (w - gap * (self.BAR_COUNT - 1)) / self.BAR_COUNT)
        r, g, b = _hex_rgb(state_color(self._mode if self._mode != "idle" else "muted"))
        amp_base = 0.72 if self._mode in ("hearing", "speaking") else (0.48 if self._mode == "listening" else 0.16)
        if self._level > 0.05:
            amp_base = max(amp_base, self._level)

        for i in range(self.BAR_COUNT):
            x = i * (bar_w + gap)
            envelope = 0.65 + 0.35 * math.sin((i + 0.5) / self.BAR_COUNT * math.pi)
            if self._is_active():
                wave = 0.35 + 0.65 * abs(math.sin(self._phase + i * 0.92))
                bh = max(bar_w, h * amp_base * wave * envelope)
            else:
                bh = bar_w
            y = (h - bh) * 0.5
            rad = min(bar_w * 0.5, bh * 0.5)
            cr.set_source_rgba(r, g, b, 0.92 if self._is_active() else 0.45)
            cr.new_path()
            cr.arc(x + rad, y + rad, rad, math.pi, 2.0 * math.pi)
            cr.arc(x + rad, y + bh - rad, rad, 0.0, math.pi)
            cr.close_path()
            cr.fill()
        return True


class ShimmerLoader(Gtk.DrawingArea):
    """Sleek frosted horizontal shimmer bar shown while async content loads."""

    def __init__(self, height: int = 3, color_hex: str = VIOLET) -> None:
        super().__init__()
        self._h = max(2, height)
        self._rgb = _hex_rgb(color_hex)
        self._offset = -0.35
        self._timer_id: Optional[int] = None
        self.set_size_request(-1, self._h)
        self.connect("draw", self._on_draw)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())
        self.connect("destroy", lambda *_: self._stop())

    def set_color(self, color_hex: str) -> None:
        self._rgb = _hex_rgb(color_hex)
        self.queue_draw()

    def _start(self) -> None:
        if self._timer_id is None and self.get_mapped():
            from gi.repository import GLib

            self._timer_id = GLib.timeout_add(33, self._on_tick)

    def _stop(self) -> None:
        if self._timer_id is not None:
            from gi.repository import GLib

            tid, self._timer_id = self._timer_id, None
            try:
                GLib.source_remove(tid)
            except Exception:
                pass

    def _on_tick(self) -> bool:
        if not self.get_mapped():
            self._timer_id = None
            return False
        self._offset += 0.038
        if self._offset > 1.35:
            self._offset = -0.35
        self.queue_draw()
        return True

    def _on_draw(self, _widget: Gtk.Widget, cr) -> bool:
        import cairo

        alloc = self.get_allocation()
        w = float(max(alloc.width, 40))
        h = float(max(alloc.height, self._h))
        r, g, b = self._rgb
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.06)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        grad = cairo.LinearGradient(w * (self._offset - 0.25), 0, w * (self._offset + 0.25), 0)
        grad.add_color_stop_rgba(0.0, r, g, b, 0.0)
        grad.add_color_stop_rgba(0.5, r, g, b, 0.92)
        grad.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(grad)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        return True


class RingGauge(Gtk.Image):
    """Circular utilisation gauge with frosted track, radial glow arc, and percentage in the centre."""

    def __init__(self, size: int = 76) -> None:
        super().__init__()
        self._size = size
        self.set_valign(Gtk.Align.CENTER)
        self.set_fraction(0.0)

    def set_fraction(self, fraction: float) -> None:

        import cairo

        shown = max(0.0, min(1.0, fraction))
        px = self._size * safe_scale_factor(self)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
        cr = cairo.Context(surface)
        stroke = px * 0.088
        radius = px / 2.0 - stroke * 1.15
        cx = cy = px / 2.0
        cr.set_line_width(stroke)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)

        # Subtle frosted inner disc
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.025)
        cr.arc(cx, cy, radius - stroke * 0.35, 0, 2 * math.pi)
        cr.fill()

        # Hairline track ring
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.stroke()

        if shown > 0.004:
            rgb = _hex_rgb(level_color(shown))
            start = -math.pi / 2.0
            end = start + 2 * math.pi * shown
            # Soft outer ambient halo arc
            cr.set_source_rgba(rgb[0], rgb[1], rgb[2], 0.16)
            cr.set_line_width(stroke * 2.35)
            cr.arc(cx, cy, radius, start, end)
            cr.stroke()
            # Secondary mid glow arc
            cr.set_source_rgba(rgb[0], rgb[1], rgb[2], 0.34)
            cr.set_line_width(stroke * 1.45)
            cr.arc(cx, cy, radius, start, end)
            cr.stroke()
            # Crisp main arc
            cr.set_source_rgb(*rgb)
            cr.set_line_width(stroke)
            cr.arc(cx, cy, radius, start, end)
            cr.stroke()

        text = f"{int(round(shown * 100))}%"
        cr.select_font_face("Ubuntu Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(radius * 0.54)
        ext = cr.text_extents(text)
        cr.set_source_rgb(*_hex_rgb(TEXT))
        cr.move_to(cx - ext.width / 2.0 - ext.x_bearing, cy - ext.height / 2.0 - ext.y_bearing)
        cr.show_text(text)

        set_hidpi_pixbuf(self, surface_to_pixbuf(surface, px, px), self._size)


# ── Markdown ─────────────────────────────────────────────────────────────────
_HIDDEN_BLOCKS = re.compile(r"<(?:think|output)>.*?(?:</(?:think|output)>|$)", re.DOTALL | re.IGNORECASE)
_UNCLOSED_ASK_USER_RE = re.compile(r"<ask_user(?=\s|>|/)[\s\S]*$", re.IGNORECASE)
_FENCE = re.compile(r"```([a-zA-Z0-9_+-]*)[ \t]*\n?(.*?)(?:```|$)", re.DOTALL)


def strip_hidden_blocks(text: str) -> str:
    """Drop model reasoning / fabricated-output tags that must never reach the user."""
    if "<channel|>" in text:
        parts = text.split("<channel|>", 1)
        if parts[1].strip():
            text = parts[1]
        else:
            text = text.replace("<channel|>", "")
    cleaned = _HIDDEN_BLOCKS.sub("", text)
    if "<ask_user" in cleaned.lower():
        from .conversation import _apply_outside_fences, format_ask_user_tags_as_markdown

        cleaned = format_ask_user_tags_as_markdown(cleaned)
        if "<ask_user" in cleaned.lower():
            cleaned = _apply_outside_fences(cleaned, lambda seg: _UNCLOSED_ASK_USER_RE.sub("", seg))
    return cleaned


def split_markdown_blocks(text: str) -> List[Tuple[str, str, str]]:
    """Split a reply into ("text" | "code", content, language) blocks at fenced code."""
    cleaned = strip_hidden_blocks(text)
    blocks: List[Tuple[str, str, str]] = []
    pos = 0
    for match in _FENCE.finditer(cleaned):
        before = cleaned[pos : match.start()].strip()
        if before:
            blocks.append(("text", before, ""))
        code = match.group(2).strip("\n")
        if code.strip():
            blocks.append(("code", code, match.group(1) or ""))
        pos = match.end()
    tail = cleaned[pos:].strip()
    if tail:
        blocks.append(("text", tail, ""))
    return blocks


def _inline(line: str) -> str:
    """Inline Markdown (code, bold, italic, links) on an already-escaped line."""
    stash: List[str] = []

    def _keep(match: "re.Match[str]") -> str:
        stash.append(
            f"<span font_family='{PANGO_MONO}' size='smaller' background='{SURFACE_HOVER}' "
            f"foreground='{TEXT}'> {match.group(1)} </span>"
        )
        return f"\x00{len(stash) - 1}\x00"

    line = re.sub(r"`([^`]+)`", _keep, line)
    line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
    line = re.sub(r"(?<![\w*])\*([^*\s][^*]*?)\*(?![\w*])", r"<i>\1</i>", line)
    line = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        lambda m: f'<a href="{m.group(2).replace(chr(34), "%22")}">{m.group(1)}</a>',
        line,
    )
    return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], line)


def markdown_to_pango(text: str, compact: bool = False) -> str:
    """Render prose Markdown (no fenced code) as Pango markup. Always returns valid markup."""
    out: List[str] = []
    for raw in strip_hidden_blocks(text).splitlines():
        stripped = raw.strip()
        line = html.escape(stripped, quote=False)
        if not stripped:
            out.append("")
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1))
            body = _inline(heading.group(2))
            if compact or level >= 3:
                out.append(f"<b>{body}</b>")
            else:
                out.append(f"<span size='large' weight='bold'>{body}</span>")
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            out.append(f"<span foreground='{BORDER_STRONG}'>────────────</span>")
            continue
        indent = "    " * (min(len(raw) - len(raw.lstrip()), 8) // 2)
        bullet = re.match(r"^[-*•]\s+(.*)$", line)
        if bullet:
            out.append(f"{indent}<span foreground='{TEXT_MUTED}'>•</span>  {_inline(bullet.group(1))}")
            continue
        numbered = re.match(r"^(\d+)[.)]\s+(.*)$", line)
        if numbered:
            out.append(
                f"{indent}<span foreground='{TEXT_MUTED}'>{numbered.group(1)}.</span>  {_inline(numbered.group(2))}"
            )
            continue
        if line.startswith("&gt;"):
            out.append(f"<span foreground='{TEXT_SECONDARY}'><i>{_inline(line[4:].strip())}</i></span>")
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            if re.fullmatch(r"[|\s:-]+", stripped):
                continue
            out.append(f"<span font_family='{PANGO_MONO}' size='smaller'>{line}</span>")
            continue
        out.append(_inline(line))
    # Collapse runs of blank lines so spacing stays even.
    collapsed: List[str] = []
    for item in out:
        if item == "" and (not collapsed or collapsed[-1] == ""):
            continue
        collapsed.append(item)
    return "\n".join(collapsed).strip("\n")


def streaming_markup(text: str, compact: bool = False) -> str:
    """Markup for a reply that is still arriving: prose rendered, fenced code syntax-highlighted."""
    parts: List[str] = []
    for kind, content, lang in split_markdown_blocks(text):
        if kind == "code":
            parts.append(
                f"<span font_family='{PANGO_MONO}' size='smaller' foreground='{CODE_TEXT}'>"
                f"{highlight_code_pango(content, lang)}</span>"
            )
        else:
            parts.append(markdown_to_pango(content, compact=compact))
    return "\n\n".join(p for p in parts if p)


_PY_KW = re.compile(
    r"\b(def|class|return|import|from|as|if|elif|else|for|while|in|not|and|or|try|except|finally|with|async|await|yield|lambda|None|True|False|pass|break|continue|raise)\b"
)
_SH_KW = re.compile(r"\b(if|then|else|elif|fi|for|do|done|while|case|esac|export|local|return|exit|set|sudo|cd|echo|grep|curl|git|systemctl)\b")
_NUM_RE = re.compile(r"\b(\d+(?:\.\d+)?)\b")


def _encode_stash_id(idx: int) -> str:
    return "".join(chr(ord("a") + ((idx >> (4 * shift)) & 0xF)) for shift in range(4))


def _decode_stash_id(token: str) -> int:
    return sum((ord(ch) - ord("a")) << (4 * shift) for shift, ch in enumerate(token))


def highlight_code_pango(code: str, lang: str = "") -> str:
    """Lightweight pure-stdlib syntax highlighter returning valid Pango markup."""
    norm = (lang or "").strip().lower()
    out: List[str] = []
    for raw in code.splitlines():
        esc = html.escape(raw, quote=False)
        stripped = raw.strip()
        if norm in ("diff", "patch"):
            if raw.startswith("+") and not raw.startswith("+++"):
                out.append(f"<span foreground='{SUCCESS}'>{esc}</span>")
            elif raw.startswith("-") and not raw.startswith("---"):
                out.append(f"<span foreground='{ACCENT_TEXT}'>{esc}</span>")
            elif raw.startswith("@@"):
                out.append(f"<span foreground='{CYAN_TEXT}'>{esc}</span>")
            else:
                out.append(esc)
            continue
        if stripped.startswith("#") and norm in ("py", "python", "sh", "bash", "shell", "zsh", "yaml", "yml", "toml", "ini", ""):
            out.append(f"<span foreground='{TEXT_MUTED}'><i>{esc}</i></span>")
            continue
        if stripped.startswith("//") and norm in ("js", "javascript", "ts", "typescript", "css", "c", "cpp", "rust", "go"):
            out.append(f"<span foreground='{TEXT_MUTED}'><i>{esc}</i></span>")
            continue
        # Highlight strings by stashing them behind digit-free placeholders so regex passes stay clean
        stash: List[str] = []

        def _stash_str(m: "re.Match[str]", _stash: List[str] = stash) -> str:
            idx = len(_stash)
            _stash.append(f"<span foreground='{SUCCESS}'>{m.group(0)}</span>")
            return f"\x01{_encode_stash_id(idx)}\x02"

        line = re.sub(r'("[^"\\]*(?:\\.[^"\\]*)*"|\'[^\'\\]*(?:\\.[^\'\\]*)*\')', _stash_str, esc)
        if norm in ("py", "python"):
            line = _PY_KW.sub(rf"<span foreground='{VIOLET_TEXT}' weight='bold'>\1</span>", line)
            line = _NUM_RE.sub(rf"<span foreground='{WARNING}'>\1</span>", line)
        elif norm in ("sh", "bash", "shell", "zsh", "console"):
            line = _SH_KW.sub(rf"<span foreground='{CYAN_TEXT}' weight='bold'>\1</span>", line)
        elif norm in ("json", "yaml", "yml"):
            line = re.sub(r"^(\s*)([a-zA-Z0-9_.\-]+)(:)", rf"\1<span foreground='{CYAN_TEXT}'>\2</span>\3", line)
            line = re.sub(r"\b(true|false|null)\b", rf"<span foreground='{VIOLET_TEXT}' weight='bold'>\1</span>", line)
            line = _NUM_RE.sub(rf"<span foreground='{WARNING}'>\1</span>", line)
        else:
            line = _NUM_RE.sub(rf"<span foreground='{WARNING}'>\1</span>", line)
        line = re.sub(r"\x01([a-p]{4})\x02", lambda m, _stash=stash: _stash[_decode_stash_id(m.group(1))], line)
        out.append(line)
    return "\n".join(out)


def first_code_block(text: str) -> Optional[str]:
    for kind, content, _lang in split_markdown_blocks(text):
        if kind == "code":
            return content
    return None
