#!/usr/bin/python3
"""Wayland AI Pet — Native GTK4 + gtk4-layer-shell desktop pet for Hyprland & wlroots.

Ultra-lightweight Wayland overlay pet controlled by any AI agent (MCP, local CLI,
or isolated VM bridge) via an atomic JSON state file and mouse interactions.
"""

from __future__ import annotations

import ctypes
import sys

# CRITICAL for gtk4-layer-shell on Wayland/Arch Linux:
# Load libgtk4-layer-shell BEFORE importing gi / Gtk / libwayland-client
# so symbol interposition hooks Wayland surface creation properly.
try:
    ctypes.CDLL("libgtk4-layer-shell.so", mode=ctypes.RTLD_GLOBAL)
except OSError:
    try:
        ctypes.CDLL("libgtk4-layer-shell.so.0", mode=ctypes.RTLD_GLOBAL)
    except OSError as exc:
        print(
            f"[wayland-ai-pet] Warning: could not preload libgtk4-layer-shell.so: {exc}",
            file=sys.stderr,
        )

import argparse
import json
import math
import os
import random
import signal
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Gtk4LayerShell, Pango

try:
    from gi.repository import GLibUnix
except ImportError:  # pragma: no cover
    GLibUnix = None  # type: ignore[assignment]


APP_ID = "dev.wayland.ai.pet"
PET_NAME = os.environ.get("PET_NAME", "Annabell")
_SCRIPT_DIR = Path(__file__).resolve().parent
_XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "wayland-ai-pet"
_XDG_STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "wayland-ai-pet"
DEFAULT_SPRITES_DIR = Path(os.environ.get("PET_SPRITES_DIR", str(_SCRIPT_DIR.parent / "sprites" if (_SCRIPT_DIR.parent / "sprites").exists() else _XDG_DATA / "sprites")))
DEFAULT_STATE_FILE = Path(os.environ.get("PET_STATE_FILE", str(_XDG_STATE / "state.json")))

DEFAULT_WIDTH = 230
DEFAULT_HEIGHT = 250
FRAME_INTERVAL_MS = 42  # ~24 fps
STATE_POLL_MS = 350
INACTIVITY_SLEEP_SEC = 600.0  # 10 minutes
DEFAULT_DURATION_SEC = 25.0
LONG_MOOD_MIN_SEC = 120.0
CLICK_HAPPY_DURATION_SEC = 6.0
BOUNCE_DURATION_SEC = 0.48

MARGIN_VERTICAL = 14
MARGIN_HORIZONTAL = 18

VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
LONG_HOLD_MOODS = ("sleep", "working")

CLICK_LINES = [
    "Hey! No tickling the scales! 🦖",
    "Mini-drone standing by! ✨",
    "All systems green and watching your desktop!",
    "Ready to help with your code! ⚡",
    "Everything looks smooth around here! 💫",
]

MOOD_ACCENT_RGB: Dict[str, Tuple[float, float, float]] = {
    "idle": (1.0, 0.243, 0.710),      # #ff3eb5 neon magenta
    "happy": (1.0, 0.451, 0.800),     # bright pink
    "thinking": (0.486, 0.549, 1.0),  # cyber violet-blue
    "working": (0.133, 0.827, 0.933), # neon cyan
    "sleep": (0.647, 0.541, 0.980),   # soft lavender
    "alert": (1.0, 0.341, 0.200),     # alert coral-orange
}

PET_CSS = """
window.pet-window,
.pet-root {
    background-color: transparent;
    background-image: none;
    box-shadow: none;
    border: none;
}

.speech-bubble {
    background-color: rgba(16, 14, 26, 0.90);
    border: 1.5px solid #ff3eb5;
    border-radius: 14px;
    box-shadow: 0 0 12px rgba(255, 62, 181, 0.42), 0 4px 12px rgba(0, 0, 0, 0.48);
    padding: 8px 12px;
    margin: 6px 8px 2px 8px;
}

.speech-header {
    color: #ff6bd6;
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: 0.4px;
}

.speech-body {
    color: #f8fafc;
    font-size: 12.5px;
    font-weight: 500;
}
"""


def parse_size(raw: str) -> Tuple[int, int]:
    """Parse --size as either '230' (width, preserves 230x250 ratio) or '230x250'."""
    text = raw.strip().lower()
    if "x" in text:
        parts = text.split("x", 1)
        w = max(80, min(800, int(parts[0])))
        h = max(80, min(800, int(parts[1])))
        return w, h
    w = max(80, min(800, int(text)))
    h = max(80, min(800, int(round(w * (DEFAULT_HEIGHT / DEFAULT_WIDTH)))))
    return w, h


class SpriteCache:
    """Loads, tracks mtimes, and caches pre-scaled GdkPixbufs for low-CPU rendering."""

    def __init__(self, sprites_dir: Path) -> None:
        self.sprites_dir = sprites_dir
        self._raw: Dict[str, Tuple[int, GdkPixbuf.Pixbuf]] = {}
        self._scaled: Dict[Tuple[str, int, int, int, int], GdkPixbuf.Pixbuf] = {}

    def get_scaled(
        self,
        mood: str,
        max_w: int,
        max_h: int,
        scale_factor: int = 1,
    ) -> Optional[GdkPixbuf.Pixbuf]:
        pixbuf, mtime_ns = self._load_raw(mood)
        if pixbuf is None and mood != "idle":
            pixbuf, mtime_ns = self._load_raw("idle")
            mood = "idle"
        if pixbuf is None:
            return None

        target_w = max(1, int(max_w * scale_factor))
        target_h = max(1, int(max_h * scale_factor))
        key = (mood, target_w, target_h, scale_factor, mtime_ns)
        cached = self._scaled.get(key)
        if cached is not None:
            return cached

        src_w = pixbuf.get_width()
        src_h = pixbuf.get_height()
        if src_w <= 0 or src_h <= 0:
            return None

        ratio = min(target_w / src_w, target_h / src_h)
        new_w = max(1, int(round(src_w * ratio)))
        new_h = max(1, int(round(src_h * ratio)))

        if new_w == src_w and new_h == src_h:
            scaled = pixbuf
        else:
            scaled = pixbuf.scale_simple(new_w, new_h, GdkPixbuf.InterpType.BILINEAR)
            if scaled is None:
                return None

        # Evict stale scaled entries for this mood
        stale_keys = [k for k in self._scaled if k[0] == mood and k != key]
        for k in stale_keys:
            self._scaled.pop(k, None)

        self._scaled[key] = scaled
        return scaled

    def _load_raw(self, mood: str) -> Tuple[Optional[GdkPixbuf.Pixbuf], int]:
        path = self.sprites_dir / f"{mood}.png"
        try:
            st = os.stat(path)
        except OSError:
            self._raw.pop(mood, None)
            return None, 0

        mtime_ns = st.st_mtime_ns
        cached = self._raw.get(mood)
        if cached is not None and cached[0] == mtime_ns:
            return cached[1], mtime_ns

        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        except GLib.Error:
            return None, 0

        self._raw[mood] = (mtime_ns, pixbuf)
        return pixbuf, mtime_ns


class WaylandAIPetWindow(Gtk.ApplicationWindow):
    """Floating Wayland layer-shell desktop pet window."""

    def __init__(
        self,
        app: Gtk.Application,
        sprites_dir: Path,
        state_file: Path,
        pet_size: Tuple[int, int],
        initial_corner: str,
    ) -> None:
        super().__init__(application=app, title="AI Pet Pet")

        self.sprites_dir = sprites_dir
        self.state_file = state_file
        self.pet_width, self.pet_height = pet_size
        self.corner = initial_corner if initial_corner in VALID_CORNERS else "bottom-right"

        self.sprite_cache = SpriteCache(sprites_dir)
        self.layer_shell_active = False

        # Runtime animation & mood state
        now = time.monotonic()
        self.start_time = now
        self.last_activity_at = now
        self.mood = "idle"
        self.speech = ""
        self.mood_expire_at: Optional[float] = None
        self.speech_expire_at: Optional[float] = None
        self.sleep_locked = False
        self.bounce_start: Optional[float] = None
        self._last_click_line: Optional[str] = None
        self._last_state_mtime_ns: Optional[int] = None

        self._frame_source_id: Optional[int] = None
        self._poll_source_id: Optional[int] = None
        self.popover: Optional[Gtk.PopoverMenu] = None

        self.add_css_class("pet-window")
        self.set_decorated(False)
        self.set_resizable(False)

        self._setup_layer_shell()
        self._build_ui()
        self._setup_actions()
        self._setup_gestures()
        self._apply_corner(self.corner)

        # Load any existing state (restoring corner, and recent mood/speech if fresh)
        self._poll_state_file(initial=True)

        # Start timers
        self._frame_source_id = GLib.timeout_add(FRAME_INTERVAL_MS, self._on_frame_tick)
        self._poll_source_id = GLib.timeout_add(STATE_POLL_MS, self._on_state_tick)
        self.connect("close-request", self._on_close_request)

    def _setup_layer_shell(self) -> None:
        if not Gtk4LayerShell.is_supported():
            print(
                "[wayland-ai-pet] Warning: gtk4-layer-shell is not supported on this display; "
                "falling back to standard undecorated window.",
                file=sys.stderr,
            )
            return

        Gtk4LayerShell.init_for_window(self)
        Gtk4LayerShell.set_layer(self, Gtk4LayerShell.Layer.TOP)
        Gtk4LayerShell.set_namespace(self, "wayland-ai-pet")
        Gtk4LayerShell.set_keyboard_mode(self, Gtk4LayerShell.KeyboardMode.NONE)
        Gtk4LayerShell.set_exclusive_zone(self, 0)
        self.layer_shell_active = True

    def _build_ui(self) -> None:
        self.root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.root_box.add_css_class("pet-root")
        self.root_box.set_halign(Gtk.Align.CENTER)
        self.root_box.set_valign(Gtk.Align.END)

        # Speech bubble container inside a Revealer for smooth show/hide
        self.bubble_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.bubble_box.add_css_class("speech-bubble")

        self.speech_header = Gtk.Label(label=PET_NAME)
        self.speech_header.add_css_class("speech-header")
        self.speech_header.set_xalign(0.0)
        self.speech_header.set_halign(Gtk.Align.START)

        self.speech_label = Gtk.Label(label="")
        self.speech_label.add_css_class("speech-body")
        self.speech_label.set_wrap(True)
        self.speech_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.speech_label.set_max_width_chars(26)
        self.speech_label.set_xalign(0.0)
        self.speech_label.set_justify(Gtk.Justification.LEFT)

        self.bubble_box.append(self.speech_header)
        self.bubble_box.append(self.speech_label)

        self.bubble_revealer = Gtk.Revealer()
        self.bubble_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.bubble_revealer.set_transition_duration(200)
        self.bubble_revealer.set_child(self.bubble_box)
        self.bubble_revealer.set_reveal_child(False)
        self.bubble_revealer.set_visible(False)
        self.bubble_revealer.connect("notify::child-revealed", self._on_bubble_revealed_changed)

        # Pet sprite canvas
        self.drawing_area = Gtk.DrawingArea()
        self.drawing_area.set_content_width(self.pet_width)
        self.drawing_area.set_content_height(self.pet_height)
        self.drawing_area.set_halign(Gtk.Align.CENTER)
        self.drawing_area.set_valign(Gtk.Align.CENTER)
        self.drawing_area.set_draw_func(self._on_draw)

        self.root_box.append(self.bubble_revealer)
        self.root_box.append(self.drawing_area)
        self.set_child(self.root_box)

    def _setup_actions(self) -> None:
        # Corner action
        corner_action = Gio.SimpleAction.new("set-corner", GLib.VariantType.new("s"))
        corner_action.connect("activate", self._on_action_set_corner)
        self.add_action(corner_action)

        # Mood action
        mood_action = Gio.SimpleAction.new("set-mood", GLib.VariantType.new("s"))
        mood_action.connect("activate", self._on_action_set_mood)
        self.add_action(mood_action)

        # Quick say action (sends text to AI Pet via VM musegadget bridge)
        say_action = Gio.SimpleAction.new("say-dialog", None)
        say_action.connect("activate", self._on_action_say_dialog)
        self.add_action(say_action)

        # Toggle sleep action
        sleep_action = Gio.SimpleAction.new("toggle-sleep", None)
        sleep_action.connect("activate", self._on_action_toggle_sleep)
        self.add_action(sleep_action)

        # Quit action
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.close())
        self.add_action(quit_action)

        # Build right-click context menu
        menu = Gio.Menu()

        corner_menu = Gio.Menu()
        corner_labels = [
            ("Inferior Direito", "bottom-right"),
            ("Inferior Esquerdo", "bottom-left"),
            ("Superior Direito", "top-right"),
            ("Superior Esquerdo", "top-left"),
        ]
        for label, value in corner_labels:
            item = Gio.MenuItem.new(label, "win.set-corner")
            item.set_action_and_target_value("win.set-corner", GLib.Variant.new_string(value))
            corner_menu.append_item(item)

        mood_menu = Gio.Menu()
        for mood in VALID_MOODS:
            item = Gio.MenuItem.new(mood.capitalize(), "win.set-mood")
            item.set_action_and_target_value("win.set-mood", GLib.Variant.new_string(mood))
            mood_menu.append_item(item)

        section_nav = Gio.Menu()
        section_nav.append_submenu("Mover Canto", corner_menu)
        section_nav.append_submenu("Testar Humor", mood_menu)
        menu.append_section(None, section_nav)

        section_ctrl = Gio.Menu()
        section_ctrl.append("💬 Talk to AI Pet...", "win.say-dialog")
        section_ctrl.append("Dormir / Acordar", "win.toggle-sleep")
        section_ctrl.append("Sair", "win.quit")
        menu.append_section(None, section_ctrl)

        self.popover = Gtk.PopoverMenu.new_from_model(menu)
        self.popover.set_parent(self.drawing_area)
        self.popover.set_has_arrow(True)

    def _setup_gestures(self) -> None:
        left_click = Gtk.GestureClick()
        left_click.set_button(Gdk.BUTTON_PRIMARY)
        left_click.connect("released", self._on_left_click)
        self.drawing_area.add_controller(left_click)

        right_click = Gtk.GestureClick()
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_right_click)
        self.drawing_area.add_controller(right_click)

    def _apply_corner(self, corner: str) -> None:
        if corner not in VALID_CORNERS:
            return
        self.corner = corner

        is_top = corner.startswith("top-")
        is_left = corner.endswith("-left")

        if self.layer_shell_active:
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.TOP, is_top)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.BOTTOM, not is_top)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.LEFT, is_left)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.RIGHT, not is_left)

            Gtk4LayerShell.set_margin(
                self, Gtk4LayerShell.Edge.TOP, MARGIN_VERTICAL if is_top else 0
            )
            Gtk4LayerShell.set_margin(
                self, Gtk4LayerShell.Edge.BOTTOM, 0 if is_top else MARGIN_VERTICAL
            )
            Gtk4LayerShell.set_margin(
                self, Gtk4LayerShell.Edge.LEFT, MARGIN_HORIZONTAL if is_left else 0
            )
            Gtk4LayerShell.set_margin(
                self, Gtk4LayerShell.Edge.RIGHT, 0 if is_left else MARGIN_HORIZONTAL
            )

        # Align bubble and pet cleanly to the anchored corner
        h_align = Gtk.Align.START if is_left else Gtk.Align.END
        self.bubble_revealer.set_halign(h_align)
        self.drawing_area.set_halign(h_align)
        self.root_box.set_valign(Gtk.Align.START if is_top else Gtk.Align.END)

        # Keep pet anchored to the screen edge even when speech bubble expands
        if is_top:
            self.root_box.reorder_child_after(self.bubble_revealer, self.drawing_area)
        else:
            self.root_box.reorder_child_after(self.drawing_area, self.bubble_revealer)

    def _trigger_bounce(self) -> None:
        self.bounce_start = time.monotonic()

    def _set_speech(self, text: str, duration_sec: Optional[float] = None) -> None:
        cleaned = text.strip()
        self.speech = cleaned
        if cleaned:
            self.speech_label.set_text(cleaned)
            self.bubble_revealer.set_visible(True)
            self.bubble_revealer.set_reveal_child(True)
            if duration_sec is not None and duration_sec > 0:
                self.speech_expire_at = time.monotonic() + duration_sec
            else:
                self.speech_expire_at = None
        else:
            self.speech_expire_at = None
            self.bubble_revealer.set_reveal_child(False)

    def _on_bubble_revealed_changed(self, revealer: Gtk.Revealer, _pspec: object) -> None:
        if not revealer.get_reveal_child() and not revealer.get_child_revealed():
            revealer.set_visible(False)

    def _set_mood(
        self,
        mood: str,
        duration_sec: Optional[float] = None,
        bounce: bool = True,
        sleep_locked: bool = False,
    ) -> None:
        if mood not in VALID_MOODS:
            mood = "idle"
        changed = mood != self.mood
        self.mood = mood
        self.sleep_locked = sleep_locked if mood == "sleep" else False

        if bounce and changed:
            self._trigger_bounce()

        if mood == "idle":
            self.mood_expire_at = None
        elif self.sleep_locked:
            self.mood_expire_at = None
        elif duration_sec is not None and duration_sec > 0:
            effective = float(duration_sec)
            if mood in LONG_HOLD_MOODS:
                effective = max(effective, LONG_MOOD_MIN_SEC)
            self.mood_expire_at = time.monotonic() + effective
        else:
            self.mood_expire_at = None

    def _emit_bridge_event(self, payload: dict) -> None:
        events_path = self.state_file.parent / "events.jsonl"
        try:
            events_path.parent.mkdir(parents=True, exist_ok=True)
            with events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _on_action_say_dialog(self, _action: Gio.SimpleAction, _param: object) -> None:
        self.last_activity_at = time.monotonic()
        dlg = Gtk.Window(application=self.get_application(), title=f"Chat with {PET_NAME}")
        dlg.set_default_size(360, 110)
        dlg.set_resizable(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(14)
        box.set_margin_end(14)

        entry = Gtk.Entry()
        entry.set_placeholder_text("Send a short message to your AI companion...")

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_halign(Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancelar")
        btn_send = Gtk.Button(label="Enviar")

        def do_send(*_args):
            txt = entry.get_text().strip()
            dlg.close()
            if txt:
                self._set_mood("thinking", duration_sec=35.0, bounce=True)
                self._set_speech("Pensando...", duration_sec=35.0)
                self._emit_bridge_event({"type": "say", "text": txt[:300], "ts": time.time()})

        entry.connect("activate", do_send)
        btn_send.connect("clicked", do_send)
        btn_cancel.connect("clicked", lambda *_: dlg.close())

        btn_box.append(btn_cancel)
        btn_box.append(btn_send)
        box.append(entry)
        box.append(btn_box)
        dlg.set_child(box)
        dlg.present()
        entry.grab_focus()

    def _on_left_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        _x: float,
        _y: float,
    ) -> None:
        self.last_activity_at = time.monotonic()
        choices = [line for line in CLICK_LINES if line != self._last_click_line]
        line = random.choice(choices) if choices else CLICK_LINES[0]
        self._last_click_line = line

        self._set_mood("happy", duration_sec=CLICK_HAPPY_DURATION_SEC, bounce=False)
        self._trigger_bounce()
        self._set_speech(line, duration_sec=CLICK_HAPPY_DURATION_SEC)
        self._emit_bridge_event({"type": "pet", "ts": time.time()})

    def _on_right_click(
        self,
        _gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
    ) -> None:
        self.last_activity_at = time.monotonic()
        if self.popover is None:
            return
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self.popover.set_pointing_to(rect)
        self.popover.popup()

    def _on_action_set_corner(self, _action: Gio.SimpleAction, param: GLib.Variant) -> None:
        self.last_activity_at = time.monotonic()
        corner = param.get_string()
        self._apply_corner(corner)

    def _on_action_set_mood(self, _action: Gio.SimpleAction, param: GLib.Variant) -> None:
        self.last_activity_at = time.monotonic()
        mood = param.get_string()
        if mood == "sleep":
            self._set_mood("sleep", duration_sec=None, bounce=True, sleep_locked=True)
            self._set_speech("")
        elif mood == "idle":
            self._set_mood("idle", duration_sec=None, bounce=True)
            self._set_speech("")
        else:
            self._set_mood(mood, duration_sec=DEFAULT_DURATION_SEC, bounce=True)
            self._set_speech(f"Modo {mood} ativado! ✨", duration_sec=6.0)

    def _on_action_toggle_sleep(self, _action: Gio.SimpleAction, _param: object) -> None:
        self.last_activity_at = time.monotonic()
        if self.mood == "sleep":
            self._set_mood("happy", duration_sec=4.0, bounce=True)
            self._set_speech("Acordei! De volta ao posto! ✨", duration_sec=4.0)
        else:
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
            self._set_speech("Modo soneca ativado... zZz 🌙", duration_sec=3.5)

    def _on_state_tick(self) -> bool:
        self._poll_state_file(initial=False)
        self._check_timers()
        return GLib.SOURCE_CONTINUE

    def _poll_state_file(self, initial: bool = False) -> None:
        try:
            st = os.stat(self.state_file)
        except OSError:
            return

        mtime_ns = st.st_mtime_ns
        if self._last_state_mtime_ns == mtime_ns:
            return

        try:
            raw = self.state_file.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            # File may be mid-write; retry on next poll tick
            return

        if not isinstance(data, dict):
            self._last_state_mtime_ns = mtime_ns
            return

        self._last_state_mtime_ns = mtime_ns

        # Always apply corner if valid
        corner = data.get("corner")
        if isinstance(corner, str) and corner in VALID_CORNERS and corner != self.corner:
            self._apply_corner(corner)

        mood = data.get("mood")
        if not isinstance(mood, str) or mood not in VALID_MOODS:
            mood = self.mood

        speech = data.get("speech", "")
        if not isinstance(speech, str):
            speech = ""

        duration_raw = data.get("duration_sec", DEFAULT_DURATION_SEC)
        try:
            duration_sec = float(duration_raw)
        except (TypeError, ValueError):
            duration_sec = DEFAULT_DURATION_SEC
        if duration_sec < 0:
            duration_sec = DEFAULT_DURATION_SEC

        # On startup, ignore stale mood/speech if updated_at already expired
        if initial:
            updated_at = data.get("updated_at")
            if isinstance(updated_at, (int, float)):
                age = time.time() - float(updated_at)
                mood_ttl = max(duration_sec, LONG_MOOD_MIN_SEC) if mood in LONG_HOLD_MOODS else duration_sec
                if age > mood_ttl and mood_ttl > 0:
                    return
                remaining_speech = max(0.0, duration_sec - age) if duration_sec > 0 else 0.0
                remaining_mood = max(0.0, mood_ttl - age) if mood_ttl > 0 else 0.0
                self._set_mood(mood, duration_sec=remaining_mood if remaining_mood > 0 else None, bounce=False)
                if speech.strip() and remaining_speech > 0:
                    self._set_speech(speech, duration_sec=remaining_speech)
                return

        self.last_activity_at = time.monotonic()
        if mood == "sleep" and duration_sec == 0:
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
        else:
            self._set_mood(mood, duration_sec=duration_sec if duration_sec > 0 else DEFAULT_DURATION_SEC, bounce=True)

        if speech.strip():
            self._set_speech(speech, duration_sec=duration_sec if duration_sec > 0 else DEFAULT_DURATION_SEC)
        else:
            self._set_speech("")

    def _check_timers(self) -> None:
        now = time.monotonic()

        if self.speech_expire_at is not None and now >= self.speech_expire_at:
            self._set_speech("")

        if self.mood_expire_at is not None and now >= self.mood_expire_at:
            self._set_mood("idle", duration_sec=None, bounce=False)

        if (
            self.mood != "sleep"
            and (now - self.last_activity_at) >= INACTIVITY_SLEEP_SEC
        ):
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
            self._set_speech("")

    def _on_frame_tick(self) -> bool:
        self.drawing_area.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _compute_motion(self, now: float) -> Tuple[float, float, float]:
        """Return (vertical_offset_px, scale_x, scale_y) for bobbing + click/mood bounce."""
        elapsed = now - self.start_time

        if self.mood == "sleep":
            bob_y = math.sin(elapsed * 1.1) * 2.2
        elif self.mood == "alert":
            bob_y = math.sin(elapsed * 4.4) * 3.8
        else:
            bob_y = math.sin(elapsed * 2.2) * 4.5

        bounce_y = 0.0
        scale_x = 1.0
        scale_y = 1.0

        if self.bounce_start is not None:
            dt = now - self.bounce_start
            if dt >= BOUNCE_DURATION_SEC:
                self.bounce_start = None
            else:
                progress = dt / BOUNCE_DURATION_SEC
                envelope = math.exp(-progress * 3.2)
                hop = abs(math.sin(progress * math.pi * 1.5)) * envelope
                bounce_y = -hop * 14.0
                stretch = math.sin(progress * math.pi * 2.0) * envelope * 0.045
                scale_x = 1.0 - stretch
                scale_y = 1.0 + stretch

        return bob_y + bounce_y, scale_x, scale_y

    def _on_draw(
        self,
        area: Gtk.DrawingArea,
        cr: cairo.Context,
        width: int,
        height: int,
    ) -> None:
        # Clear fully transparent background
        cr.save()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.restore()

        now = time.monotonic()
        offset_y, scale_x, scale_y = self._compute_motion(now)
        scale_factor = max(1, area.get_scale_factor())

        pad_x = 10
        pad_top = 18
        pad_bottom = 14
        avail_w = max(32, width - 2 * pad_x)
        avail_h = max(32, height - pad_top - pad_bottom)

        # Subtle floating ground shadow ellipse
        shadow_factor = max(0.70, min(1.08, 1.0 + offset_y * 0.015))
        shadow_rx = (avail_w * 0.28) * shadow_factor
        shadow_ry = 5.5 * shadow_factor
        cr.save()
        cr.translate(width / 2.0, height - 7.0)
        cr.scale(1.0, shadow_ry / max(1.0, shadow_rx))
        grad = cairo.RadialGradient(0, 0, 1.0, 0, 0, max(2.0, shadow_rx))
        grad.add_color_stop_rgba(0.0, 0.04, 0.02, 0.08, 0.30)
        grad.add_color_stop_rgba(1.0, 0.04, 0.02, 0.08, 0.0)
        cr.set_source(grad)
        cr.arc(0, 0, max(2.0, shadow_rx), 0, math.tau)
        cr.fill()
        cr.restore()

        pixbuf = self.sprite_cache.get_scaled(self.mood, avail_w, avail_h, scale_factor)
        cx = width / 2.0
        cy = pad_top + avail_h / 2.0 + offset_y

        if pixbuf is not None:
            cr.save()
            cr.translate(cx, cy)
            cr.scale(scale_x / scale_factor, scale_y / scale_factor)
            pw = pixbuf.get_width()
            ph = pixbuf.get_height()
            Gdk.cairo_set_source_pixbuf(cr, pixbuf, -pw / 2.0, -ph / 2.0)
            cr.get_source().set_filter(cairo.FILTER_BILINEAR)
            cr.paint()
            cr.restore()
        else:
            self._draw_placeholder(cr, cx, cy, min(avail_w, avail_h), scale_x, scale_y, now)

        # Gentle floating Zzz indicator when sleeping
        if self.mood == "sleep":
            self._draw_sleep_zzz(cr, width, pad_top, now)

    def _draw_placeholder(
        self,
        cr: cairo.Context,
        cx: float,
        cy: float,
        box_size: float,
        scale_x: float,
        scale_y: float,
        now: float,
    ) -> None:
        """Graceful neon-styled placeholder drawn when sprite PNG is missing."""
        r, g, b = MOOD_ACCENT_RGB.get(self.mood, MOOD_ACCENT_RGB["idle"])
        radius = box_size * 0.34
        pulse = 0.78 + 0.22 * math.sin((now - self.start_time) * 3.0)

        cr.save()
        cr.translate(cx, cy)
        cr.scale(scale_x, scale_y)

        # Outer neon glow aura
        aura = cairo.RadialGradient(0, 0, radius * 0.3, 0, 0, radius * 1.45)
        aura.add_color_stop_rgba(0.0, r, g, b, 0.35 * pulse)
        aura.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(aura)
        cr.arc(0, 0, radius * 1.45, 0, math.tau)
        cr.fill()

        # Core chibi orb
        cr.set_source_rgba(0.08, 0.07, 0.14, 0.92)
        cr.arc(0, 0, radius, 0, math.tau)
        cr.fill()

        cr.set_line_width(2.5)
        cr.set_source_rgba(r, g, b, 0.95)
        cr.arc(0, 0, radius, 0, math.tau)
        cr.stroke()

        # Cute eyes
        eye_y = -radius * 0.12
        eye_dx = radius * 0.32
        cr.set_source_rgba(0.97, 0.98, 0.99, 0.95)
        if self.mood == "sleep":
            cr.set_line_width(2.4)
            for sign in (-1, 1):
                cr.arc(sign * eye_dx, eye_y, radius * 0.12, 0.15 * math.pi, 0.85 * math.pi)
                cr.stroke()
        else:
            for sign in (-1, 1):
                cr.arc(sign * eye_dx, eye_y, radius * 0.11, 0, math.tau)
                cr.fill()

        # Mood tag text
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12.0)
        label = f"AI Pet · {self.mood}"
        ext = cr.text_extents(label)
        cr.set_source_rgba(0.97, 0.98, 0.99, 0.92)
        cr.move_to(-ext.width / 2.0, radius * 0.45)
        cr.show_text(label)
        cr.restore()

    def _draw_sleep_zzz(self, cr: cairo.Context, width: int, pad_top: float, now: float) -> None:
        t = (now - self.start_time) * 0.75
        cr.save()
        cr.select_font_face("Sans", cairo.FONT_SLANT_ITALIC, cairo.FONT_WEIGHT_BOLD)
        for idx, glyph in enumerate(("z", "Z", "z")):
            phase = (t + idx * 0.33) % 1.0
            alpha = math.sin(phase * math.pi) * 0.85
            x = width * 0.70 + idx * 10.0 + math.sin(phase * math.tau) * 3.0
            y = pad_top + 36.0 - phase * 26.0
            cr.set_font_size(11.0 + idx * 3.0)
            cr.set_source_rgba(0.85, 0.75, 1.0, alpha)
            cr.move_to(x, y)
            cr.show_text(glyph)
        cr.restore()

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if self._frame_source_id is not None:
            GLib.source_remove(self._frame_source_id)
            self._frame_source_id = None
        if self._poll_source_id is not None:
            GLib.source_remove(self._poll_source_id)
            self._poll_source_id = None
        if self.popover is not None:
            self.popover.unparent()
            self.popover = None
        return False


class WaylandAIPetApp(Gtk.Application):
    """GTK4 Application host for AI Pet Pet."""

    def __init__(
        self,
        sprites_dir: Path,
        state_file: Path,
        pet_size: Tuple[int, int],
        initial_corner: str,
    ) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.sprites_dir = sprites_dir
        self.state_file = state_file
        self.pet_size = pet_size
        self.initial_corner = initial_corner
        self.window: Optional[WaylandAIPetWindow] = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)

        provider = Gtk.CssProvider()
        provider.load_from_string(PET_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        if GLibUnix is not None and hasattr(GLibUnix, "signal_add"):
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._on_unix_signal)
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._on_unix_signal)
        else:
            signal.signal(signal.SIGINT, lambda *_: self.quit())
            signal.signal(signal.SIGTERM, lambda *_: self.quit())

    def _on_unix_signal(self) -> bool:
        if self.window is not None:
            self.window.close()
        self.quit()
        return GLib.SOURCE_REMOVE

    def do_activate(self) -> None:
        if self.window is None:
            self.window = WaylandAIPetWindow(
                app=self,
                sprites_dir=self.sprites_dir,
                state_file=self.state_file,
                pet_size=self.pet_size,
                initial_corner=self.initial_corner,
            )
        self.window.present()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="annabell-pet",
        description="Native GTK4 + gtk4-layer-shell Hyprland desktop pet for AI Pet.",
    )
    parser.add_argument(
        "--size",
        default=f"{DEFAULT_WIDTH}x{DEFAULT_HEIGHT}",
        help="Pet canvas size as WIDTH or WIDTHxHEIGHT (default: 230x250).",
    )
    parser.add_argument(
        "--corner",
        choices=VALID_CORNERS,
        default="bottom-right",
        help="Initial screen corner (default: bottom-right).",
    )
    parser.add_argument(
        "--sprites-dir",
        type=Path,
        default=DEFAULT_SPRITES_DIR,
        help=f"Directory with mood PNG sprites (default: {DEFAULT_SPRITES_DIR}).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"JSON state file watched for MCP updates (default: {DEFAULT_STATE_FILE}).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        pet_size = parse_size(args.size)
    except ValueError:
        print(f"[wayland-ai-pet] Invalid --size value: {args.size}", file=sys.stderr)
        return 2

    app = WaylandAIPetApp(
        sprites_dir=args.sprites_dir,
        state_file=args.state_file,
        pet_size=pet_size,
        initial_corner=args.corner,
    )
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
