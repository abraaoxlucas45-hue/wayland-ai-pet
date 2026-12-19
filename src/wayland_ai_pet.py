#!/usr/bin/python3
"""Wayland AI Pet v2.1 — Level 15 Armor & Expressive Presence Engine.

Native GTK4 + gtk4-layer-shell + Cairo + Hyprland IPC desktop companion for Linux.
Features 9 expressive moods & actions (including wave, celebrate, and mini kaiju),
dynamic screen roaming via layer-shell margins (zero fullscreen click-blocking
overlay), smooth walk-to-corner in roam mode, gravity/jumping/walking/window-perching
physics, global-cursor drag & toss, fullscreen auto-hide, DPMS wake-up greeting &
smart night sleep, optional Linux sysfs thermal awareness, pre-scaled Cairo
ImageSurface caching, and adaptive frame rate for low CPU overhead.

Controlled safely by any AI agent (MCP tool, local CLI, or isolated VM bridge)
via an atomic JSON state file and desktop mouse interactions.
"""

from __future__ import annotations

import ctypes
import sys

# CRITICAL for gtk4-layer-shell on Wayland:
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
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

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
DEFAULT_SPRITES_DIR = Path(
    os.environ.get(
        "PET_SPRITES_DIR",
        str(
            _SCRIPT_DIR.parent / "sprites"
            if (_SCRIPT_DIR.parent / "sprites").exists()
            else _XDG_DATA / "sprites"
        ),
    )
).expanduser()
DEFAULT_STATE_FILE = Path(
    os.environ.get("PET_STATE_FILE", str(_XDG_STATE / "state.json"))
).expanduser()

DEFAULT_WIDTH = 230
DEFAULT_HEIGHT = 250

# Adaptive frame rate intervals (milliseconds)
FPS_ACTIVE_MS = 33   # ~30 FPS during movement, physics, drag, particles
FPS_IDLE_MS = 100    # ~10 FPS during gentle idle/sitting breathing
FPS_SLEEP_MS = 250   # ~4 FPS during sleep

STATE_POLL_MS = 350
TELEMETRY_POLL_SEC = 30
CURSOR_POLL_INTERVAL_SEC = 0.25  # ~4 Hz cursor awareness when idle

INACTIVITY_SLEEP_SEC = 600.0        # 10 minutes (daytime)
NIGHT_INACTIVITY_SLEEP_SEC = 300.0  # 5 minutes (23:30–06:30 local time)
DPMS_WAKEUP_MIN_OFF_SEC = 60.0      # Wake-up wave greeting if DPMS was off >= 60s
DPMS_OFF_POLL_INTERVAL_SEC = 5.0    # Light check while DPMS is off for prompt wake-up
DEFAULT_DURATION_SEC = 25.0
LONG_MOOD_MIN_SEC = 120.0
CLICK_HAPPY_DURATION_SEC = 6.0
WAKEUP_GREETING_DURATION_SEC = 6.0
BOUNCE_DURATION_SEC = 0.48
SQUASH_DURATION_SEC = 0.34
WAVE_DURATION_SEC = 2.6
CELEBRATE_EFFECT_SEC = 2.6
KAIJU_AURA_MIN_SEC = 3.2
KAIJU_SHAKE_DURATION_SEC = 0.62

# Optional generic Linux thermal alert threshold (°C; set PET_THERMAL_ALERT_C=0 to disable)
try:
    THERMAL_ALERT_TEMP_C = float(os.environ.get("PET_THERMAL_ALERT_C", "85"))
except ValueError:
    THERMAL_ALERT_TEMP_C = 85.0
THERMAL_ALERT_COOLDOWN_SEC = 600.0  # 10 minutes

# Physics constants (logical pixels & seconds; +Y is UP from floor)
GRAVITY = 1580.0
WALK_SPEED = 98.0
FLOOR_Y = 0.0
FOOT_OFFSET_PX = 12.0
DRAG_THRESHOLD_PX = 8.0
MAX_PARTICLES = 24
WINDOW_MIN_TOP_Y = 90.0
WINDOW_MIN_WIDTH = 140.0

MARGIN_VERTICAL = 14
MARGIN_HORIZONTAL = 18

VALID_MODES = ("roam", "docked")
VALID_MOODS = (
    "idle",
    "happy",
    "thinking",
    "working",
    "sleep",
    "alert",
    "wave",
    "celebrate",
    "kaiju",
)
ACTION_SPRITES = (
    "walk_1",
    "walk_2",
    "jump",
    "fall",
    "sit",
    "grab",
    "wave",
    "celebrate",
    "kaiju",
)
VALID_ACTIONS = (
    "walk",
    "jump",
    "sit_window",
    "come_cursor",
    "wave",
    "celebrate",
    "kaiju",
    "dock",
    "roam",
)
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
LONG_HOLD_MOODS = ("sleep", "working")

SPRITE_FALLBACKS: Dict[str, Tuple[str, ...]] = {
    "walk_1": ("walk_1", "idle"),
    "walk_2": ("walk_2", "walk_1", "idle"),
    "jump": ("jump", "happy", "idle"),
    "fall": ("fall", "alert", "jump", "idle"),
    "sit": ("sit", "idle"),
    "grab": ("grab", "alert", "happy", "idle"),
    "wave": ("wave", "happy", "idle"),
    "celebrate": ("celebrate", "happy", "idle"),
    "kaiju": ("kaiju", "alert", "happy", "idle"),
}

WAVE_SPARK_COLORS = [
    (1.0, 0.36, 0.84),
    (0.20, 0.94, 0.98),
    (1.0, 0.72, 0.94),
]
CELEBRATE_HEART_COLORS = [
    (1.0, 0.24, 0.71),
    (1.0, 0.80, 0.22),
    (0.45, 0.86, 1.0),
]
CELEBRATE_SPARK_COLORS = [
    (1.0, 0.82, 0.20),
    (1.0, 0.24, 0.76),
    (0.24, 0.92, 0.98),
    (1.0, 0.96, 0.72),
]
KAIJU_SPARK_COLORS = [
    (1.0, 0.184, 0.659),
    (1.0, 0.42, 0.80),
    (0.88, 0.12, 0.96),
]

WAKEUP_GREETING_LINES = [
    "Hey! Welcome back to the desk! ✨",
    "Back on duty — ready when you are! 🦖🖤",
    "Display's back! Missed you! 👋✨",
]

CLICK_LINES = [
    "Hey! No tickling the scales! 🦖",
    "Mini-drones standing by! ✨",
    "All systems green and watching your desktop!",
    "Level 15 armor calibrated and glowing! 💖",
    "Ready to help with your code! ⚡",
    "Everything looks smooth around here! 💫",
    "Scales calibrated and ready to roam! 🌸",
]

TOSS_LANDING_LINES = [
    "Woohoo! Perfect landing! 🦖",
    "Hey, easy on the pilot! ⚡",
    "10/10 touchdown! ✨",
    "Scenic flight approved! 💖",
    "Gravity check passed! 💫",
]

PERCH_LINES = [
    "Great view from up here! ✨",
    "Supervising this window! 👀",
    "Tactical perch acquired! 🦖",
]

MOOD_ACCENT_RGB: Dict[str, Tuple[float, float, float]] = {
    "idle": (1.0, 0.243, 0.710),       # #ff3eb5 neon magenta
    "happy": (1.0, 0.451, 0.800),      # bright pink
    "thinking": (0.486, 0.549, 1.0),   # cyber violet-blue
    "working": (0.133, 0.827, 0.933),  # neon cyan
    "sleep": (0.647, 0.541, 0.980),    # soft lavender
    "alert": (1.0, 0.341, 0.200),      # alert coral-orange
    "wave": (0.28, 0.93, 0.96),        # bright neon pink/cyan
    "celebrate": (1.0, 0.80, 0.22),    # festive gold/magenta
    "kaiju": (1.0, 0.184, 0.659),      # #ff2fa8 electric neon magenta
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


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def get_inactivity_sleep_sec(now_local: Optional[time.struct_time] = None) -> float:
    """Return smart inactivity timeout: 300s between 23:30 and 06:30 local time, else 600s."""
    lt = now_local if now_local is not None else time.localtime()
    minutes = lt.tm_hour * 60 + lt.tm_min
    if minutes >= (23 * 60 + 30) or minutes < (6 * 60 + 30):
        return NIGHT_INACTIVITY_SLEEP_SEC
    return INACTIVITY_SLEEP_SEC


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


def read_cpu_temp_celsius() -> Optional[float]:
    """Read highest plausible CPU thermal zone temperature from Linux sysfs."""
    thermal_root = Path("/sys/class/thermal")
    if not thermal_root.is_dir():
        return None

    preferred_types = ("x86_pkg_temp", "coretemp", "k10temp", "cpu-thermal", "acpitz")
    preferred_temps: List[float] = []
    fallback_temps: List[float] = []

    try:
        zones = sorted(thermal_root.glob("thermal_zone*"))
    except OSError:
        return None

    for zone in zones:
        try:
            raw_temp = (zone / "temp").read_text(encoding="utf-8").strip()
            temp_c = float(raw_temp) / 1000.0
        except (OSError, ValueError):
            continue
        if not (15.0 <= temp_c <= 125.0):
            continue
        try:
            ztype = (zone / "type").read_text(encoding="utf-8").strip().lower()
        except OSError:
            ztype = ""
        if any(key in ztype for key in preferred_types):
            preferred_temps.append(temp_c)
        else:
            fallback_temps.append(temp_c)

    if preferred_temps:
        return max(preferred_temps)
    if fallback_temps:
        return max(fallback_temps)
    return None


@dataclass
class MonitorInfo:
    id: int = 0
    name: str = "fallback"
    x: float = 0.0
    y: float = 0.0
    width: float = 1920.0
    height: float = 1080.0
    scale: float = 1.0
    reserved_left: float = 0.0
    reserved_top: float = 0.0
    reserved_right: float = 0.0
    reserved_bottom: float = 0.0
    active_workspace_id: int = 1
    focused: bool = True
    dpms_status: bool = True

    @property
    def usable_width(self) -> float:
        return max(320.0, self.width - self.reserved_left - self.reserved_right)

    @property
    def usable_height(self) -> float:
        return max(240.0, self.height - self.reserved_top - self.reserved_bottom)


@dataclass
class WindowRect:
    address: str
    x: float
    y: float
    width: float
    height: float
    workspace_id: int
    monitor_id: int
    cls: str = ""
    title: str = ""
    floating: bool = False
    fullscreen: bool = False


@dataclass
class CachedSprite:
    surface: cairo.ImageSurface
    width: int
    height: int
    name: str
    is_fallback: bool


@dataclass
class Particle:
    kind: str  # "heart", "dust", "spark", "zzz"
    x: float
    y: float
    vx: float
    vy: float
    age: float
    lifetime: float
    size: float
    color_rgb: Tuple[float, float, float]
    phase: float = 0.0
    glyph: str = ""


class SpriteCache:
    """Loads PNGs, tracks mtimes, and caches pre-scaled Cairo ImageSurfaces."""

    MISSING_RECHECK_SEC = 2.5

    def __init__(self, sprites_dir: Path) -> None:
        self.sprites_dir = sprites_dir
        self._raw: Dict[str, Tuple[int, GdkPixbuf.Pixbuf]] = {}
        self._missing_checked_at: Dict[str, float] = {}
        self._surfaces: Dict[Tuple[str, int, int, int, int], CachedSprite] = {}

    def get_surface(
        self,
        requested_name: str,
        max_w: int,
        max_h: int,
        scale_factor: int = 1,
    ) -> Optional[CachedSprite]:
        candidates = SPRITE_FALLBACKS.get(requested_name, (requested_name, "idle"))
        pixbuf: Optional[GdkPixbuf.Pixbuf] = None
        mtime_ns = 0
        resolved_name = requested_name

        for candidate in candidates:
            pb, mt = self._load_raw(candidate)
            if pb is not None:
                pixbuf = pb
                mtime_ns = mt
                resolved_name = candidate
                break

        if pixbuf is None:
            return None

        target_w = max(1, int(max_w * scale_factor))
        target_h = max(1, int(max_h * scale_factor))
        key = (resolved_name, target_w, target_h, scale_factor, mtime_ns)
        cached = self._surfaces.get(key)
        if cached is not None:
            if cached.is_fallback == (resolved_name != requested_name):
                return cached
            return CachedSprite(
                surface=cached.surface,
                width=cached.width,
                height=cached.height,
                name=resolved_name,
                is_fallback=(resolved_name != requested_name),
            )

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

        # Convert GdkPixbuf -> Cairo ImageSurface ONCE (zero per-frame conversion)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, new_w, new_h)
        ctx = cairo.Context(surface)
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        Gdk.cairo_set_source_pixbuf(ctx, scaled, 0, 0)
        ctx.paint()
        surface.flush()

        # Evict stale scaled entries for this sprite name
        stale_keys = [k for k in self._surfaces if k[0] == resolved_name and k != key]
        for k in stale_keys:
            self._surfaces.pop(k, None)

        entry = CachedSprite(
            surface=surface,
            width=new_w,
            height=new_h,
            name=resolved_name,
            is_fallback=(resolved_name != requested_name),
        )
        self._surfaces[key] = entry
        return entry

    def _load_raw(self, name: str) -> Tuple[Optional[GdkPixbuf.Pixbuf], int]:
        now = time.monotonic()
        missing_at = self._missing_checked_at.get(name)
        if missing_at is not None and (now - missing_at) < self.MISSING_RECHECK_SEC:
            return None, 0

        path = self.sprites_dir / f"{name}.png"
        try:
            st = os.stat(path)
        except OSError:
            self._raw.pop(name, None)
            self._missing_checked_at[name] = now
            return None, 0

        self._missing_checked_at.pop(name, None)
        mtime_ns = st.st_mtime_ns
        cached = self._raw.get(name)
        if cached is not None and cached[0] == mtime_ns:
            return cached[1], mtime_ns

        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        except GLib.Error:
            self._missing_checked_at[name] = now
            return None, 0

        self._raw[name] = (mtime_ns, pixbuf)
        return pixbuf, mtime_ns


class HyprlandIPC:
    """Async Hyprland event socket (.socket2.sock) + fast JSON query interface."""

    def __init__(self) -> None:
        self.xdg_runtime = os.environ.get("XDG_RUNTIME_DIR", "")
        self.signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        self.available = bool(self.xdg_runtime and self.signature)

        if self.available:
            hypr_dir = Path(self.xdg_runtime) / "hypr" / self.signature
            self.cmd_socket_path: Optional[Path] = hypr_dir / ".socket.sock"
            self.evt_socket_path: Optional[Path] = hypr_dir / ".socket2.sock"
        else:
            self.cmd_socket_path = None
            self.evt_socket_path = None

        self._evt_sock: Optional[socket.socket] = None
        self._evt_watch_id: Optional[int] = None
        self._reconnect_id: Optional[int] = None
        self._recv_buf = b""
        self._on_event: Optional[Callable[[str, str], None]] = None
        self._closed = False

    def start_event_listener(self, callback: Callable[[str, str], None]) -> bool:
        self._on_event = callback
        if not self.available or self.evt_socket_path is None:
            return False
        return self._connect_event_socket()

    def _connect_event_socket(self) -> bool:
        if self._closed or self.evt_socket_path is None:
            return False
        self._disconnect_event_socket()

        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            sock.connect(str(self.evt_socket_path))
            sock.setblocking(False)
            self._evt_sock = sock
            self._recv_buf = b""
            self._evt_watch_id = GLib.io_add_watch(
                sock.fileno(),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                self._on_event_socket_io,
            )
            return True
        except OSError:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            self._schedule_reconnect()
            return False

    def _disconnect_event_socket(self) -> None:
        if self._evt_watch_id is not None:
            GLib.source_remove(self._evt_watch_id)
            self._evt_watch_id = None
        if self._evt_sock is not None:
            try:
                self._evt_sock.close()
            except OSError:
                pass
            self._evt_sock = None

    def _schedule_reconnect(self) -> None:
        if self._closed or not self.available or self._reconnect_id is not None:
            return

        def _retry() -> bool:
            self._reconnect_id = None
            self._connect_event_socket()
            return GLib.SOURCE_REMOVE

        self._reconnect_id = GLib.timeout_add_seconds(10, _retry)

    def _on_event_socket_io(self, _fd: int, condition: GLib.IOCondition) -> bool:
        if self._evt_sock is None or self._closed:
            return GLib.SOURCE_REMOVE

        if condition & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
            self._disconnect_event_socket()
            self._schedule_reconnect()
            return GLib.SOURCE_REMOVE

        try:
            chunk = self._evt_sock.recv(8192)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        except OSError:
            self._disconnect_event_socket()
            self._schedule_reconnect()
            return GLib.SOURCE_REMOVE

        if not chunk:
            self._disconnect_event_socket()
            self._schedule_reconnect()
            return GLib.SOURCE_REMOVE

        self._recv_buf += chunk
        while b"\n" in self._recv_buf:
            raw_line, self._recv_buf = self._recv_buf.split(b"\n", 1)
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if ">>" in line and self._on_event is not None:
                event_name, event_data = line.split(">>", 1)
                try:
                    self._on_event(event_name, event_data)
                except Exception:
                    pass

        return GLib.SOURCE_CONTINUE

    def _query_json(self, socket_cmd: str, cli_cmd: List[str]) -> Optional[Any]:
        # Fast path: direct Unix domain socket (avoids fork/exec overhead)
        if self.cmd_socket_path is not None and self.cmd_socket_path.exists():
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(0.18)
                sock.connect(str(self.cmd_socket_path))
                sock.sendall(socket_cmd.encode("utf-8"))
                chunks: List[bytes] = []
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                payload = b"".join(chunks).decode("utf-8", errors="ignore").strip()
                if payload:
                    return json.loads(payload)
            except (OSError, json.JSONDecodeError):
                pass
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

        # Fallback path: hyprctl CLI
        if not self.available:
            return None
        try:
            proc = subprocess.run(
                ["hyprctl", *cli_cmd, "-j"],
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return json.loads(proc.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            pass
        return None

    def get_active_monitor(self) -> MonitorInfo:
        data = self._query_json("j/monitors", ["monitors"])
        if not isinstance(data, list) or not data:
            return MonitorInfo()

        chosen = None
        for mon in data:
            if isinstance(mon, dict) and mon.get("focused"):
                chosen = mon
                break
        if chosen is None:
            chosen = data[0] if isinstance(data[0], dict) else None
        if chosen is None:
            return MonitorInfo()

        raw_w = float(chosen.get("width", 1920))
        raw_h = float(chosen.get("height", 1080))
        transform = int(chosen.get("transform", 0) or 0)
        if transform % 2 == 1:
            raw_w, raw_h = raw_h, raw_w

        scale = float(chosen.get("scale", 1.0) or 1.0)
        if scale <= 0.0:
            scale = 1.0

        reserved = chosen.get("reserved", [0, 0, 0, 0])
        if not isinstance(reserved, list) or len(reserved) < 4:
            reserved = [0, 0, 0, 0]

        active_ws = chosen.get("activeWorkspace")
        ws_id = 1
        if isinstance(active_ws, dict):
            ws_id = int(active_ws.get("id", 1) or 1)

        dpms_raw = chosen.get("dpmsStatus", True)
        dpms_status = True if dpms_raw is None else bool(dpms_raw)

        return MonitorInfo(
            id=int(chosen.get("id", 0) or 0),
            name=str(chosen.get("name", "monitor")),
            x=float(chosen.get("x", 0.0) or 0.0),
            y=float(chosen.get("y", 0.0) or 0.0),
            width=raw_w / scale,
            height=raw_h / scale,
            scale=scale,
            reserved_left=float(reserved[0] or 0.0),
            reserved_top=float(reserved[1] or 0.0),
            reserved_right=float(reserved[2] or 0.0),
            reserved_bottom=float(reserved[3] or 0.0),
            active_workspace_id=ws_id,
            focused=bool(chosen.get("focused", True)),
            dpms_status=dpms_status,
        )

    def get_cursor_pos(self) -> Optional[Tuple[float, float]]:
        data = self._query_json("j/cursorpos", ["cursorpos"])
        if isinstance(data, dict) and "x" in data and "y" in data:
            try:
                return float(data["x"]), float(data["y"])
            except (TypeError, ValueError):
                return None
        return None

    def get_workspace_windows(
        self,
        workspace_id: int,
        monitor: MonitorInfo,
    ) -> Tuple[List[WindowRect], bool]:
        """Return (perchable_windows, any_fullscreen_on_workspace)."""
        data = self._query_json("j/clients", ["clients"])
        if not isinstance(data, list):
            return [], False

        windows: List[WindowRect] = []
        any_fullscreen = False

        for item in data:
            if not isinstance(item, dict):
                continue
            ws = item.get("workspace")
            ws_id = int(ws.get("id", -1)) if isinstance(ws, dict) else -1
            if ws_id != workspace_id:
                continue
            if not item.get("mapped", True) or item.get("hidden", False):
                continue

            is_fs = bool(item.get("fullscreen", 0)) or bool(item.get("fullscreenClient", 0))
            if is_fs:
                any_fullscreen = True
                continue

            at = item.get("at")
            size = item.get("size")
            if (
                not isinstance(at, list)
                or len(at) < 2
                or not isinstance(size, list)
                or len(size) < 2
            ):
                continue

            wx = float(at[0])
            wy = float(at[1])
            ww = float(size[0])
            wh = float(size[1])
            local_y = wy - monitor.y

            # Require room above the window for the pet and sensible width
            if local_y < WINDOW_MIN_TOP_Y or local_y > (monitor.height - 60.0):
                continue
            if ww < WINDOW_MIN_WIDTH or wh < 40.0:
                continue

            windows.append(
                WindowRect(
                    address=str(item.get("address", "")),
                    x=wx,
                    y=wy,
                    width=ww,
                    height=wh,
                    workspace_id=ws_id,
                    monitor_id=int(item.get("monitor", monitor.id) or monitor.id),
                    cls=str(item.get("class", "")),
                    title=str(item.get("title", "")),
                    floating=bool(item.get("floating", False)),
                    fullscreen=False,
                )
            )

        return windows, any_fullscreen

    def get_active_window_address(self) -> Tuple[str, bool]:
        """Return (active_window_address, is_fullscreen)."""
        data = self._query_json("j/activewindow", ["activewindow"])
        if not isinstance(data, dict):
            return "", False
        addr = str(data.get("address", "") or "")
        is_fs = bool(data.get("fullscreen", 0)) or bool(data.get("fullscreenClient", 0))
        return addr, is_fs

    def close(self) -> None:
        self._closed = True
        if self._reconnect_id is not None:
            GLib.source_remove(self._reconnect_id)
            self._reconnect_id = None
        self._disconnect_event_socket()


class WaylandAIPetWindow(Gtk.ApplicationWindow):
    """Floating Wayland layer-shell living desktop pet window."""

    def __init__(
        self,
        app: Gtk.Application,
        sprites_dir: Path,
        state_file: Path,
        pet_size: Tuple[int, int],
        initial_corner: str,
        initial_mode: str = "roam",
    ) -> None:
        super().__init__(application=app, title=f"{PET_NAME} Pet")

        self.sprites_dir = sprites_dir
        self.state_file = state_file
        events_env = os.environ.get("PET_EVENTS_FILE", "").strip()
        self.events_file = (
            Path(events_env).expanduser() if events_env else self.state_file.parent / "events.jsonl"
        )
        self.pet_width, self.pet_height = pet_size
        self.corner = initial_corner if initial_corner in VALID_CORNERS else "bottom-right"
        self.mode = initial_mode if initial_mode in VALID_MODES else "roam"

        self.sprite_cache = SpriteCache(sprites_dir)
        self.hypr = HyprlandIPC()
        self.layer_shell_active = False

        # Monitor & window tracking state
        self.monitor: MonitorInfo = self.hypr.get_active_monitor()
        self.visible_windows: List[WindowRect] = []
        self.active_window_addr: str = ""
        self.perched_window: Optional[WindowRect] = None
        self.target_window: Optional[WindowRect] = None
        self._hidden_for_fullscreen = False

        # Runtime animation, mood & behavior state
        now = time.monotonic()
        self.start_time = now
        self.last_activity_at = now
        self._last_tick_time = now
        self.mood = "idle"
        self.speech = ""
        self.mood_expire_at: Optional[float] = None
        self.speech_expire_at: Optional[float] = None
        self.sleep_locked = False
        self.bounce_start: Optional[float] = None
        self.bounce_strength: float = 1.0
        self.squash_start: Optional[float] = None
        self.squash_intensity: float = 0.0
        self.wave_until: float = 0.0
        self.celebrate_until: float = 0.0
        self.kaiju_aura_until: float = 0.0
        self.kaiju_shake_start: float = 0.0
        self.kaiju_shake_until: float = 0.0
        self._wave_spark_timer: float = 0.0
        self._celebrate_burst_timer: float = 0.0
        self._kaiju_spark_timer: float = 0.0
        self._hop_sprite_override: Optional[str] = None
        self._pending_kaiju_stomp: bool = False
        self._pending_walk_after_land_x: Optional[float] = None
        self._pending_corner_top_hop: Optional[str] = None

        # DPMS sleep & wake-up tracking
        self._dpms_off: bool = False
        self._dpms_off_since: Optional[float] = None
        self._last_dpms_poll_at: float = now
        self._last_wakeup_line: Optional[str] = None

        # Behavior & physics state (roam coordinates: x from usable left, y from usable bottom)
        self.behavior: str = "idle"
        self.pos_x: float = 0.0
        self.pos_y: float = FLOOR_Y
        self.vx: float = 0.0
        self.vy: float = 0.0
        self.facing_left: bool = False
        self.follow_cursor: bool = True
        self.walk_target_x: Optional[float] = None
        self._walk_step_timer: float = 0.0
        self._walk_frame: int = 0
        self._walk_dust_timer: float = 0.0
        self._next_ai_at: float = now + random.uniform(3.5, 7.5)
        self._last_cursor_poll_at: float = 0.0

        # Drag & toss state
        self._pointer_down: bool = False
        self._is_dragging: bool = False
        self._drag_start_cursor: Optional[Tuple[float, float]] = None
        self._drag_offset_x: float = 0.0
        self._drag_offset_y: float = 0.0
        self._drag_max_dist: float = 0.0
        self._drag_vx: float = 0.0
        self._drag_vy: float = 0.0
        self._drag_tilt: float = 0.0
        self._was_tossed: bool = False

        # Particles & text memory
        self.particles: List[Particle] = []
        self._last_click_line: Optional[str] = None
        self._last_toss_line: Optional[str] = None
        self._last_state_mtime_ns: Optional[int] = None
        self._last_action_ts: Optional[float] = None

        # Thermal alert cooldown
        self._last_thermal_alert_at: float = -THERMAL_ALERT_COOLDOWN_SEC

        # Cached layer-shell margins to minimize compositor commits
        self._applied_margin_x: Optional[int] = None
        self._applied_margin_y: Optional[int] = None

        # Timers & popover
        self._frame_source_id: Optional[int] = None
        self._current_frame_ms: Optional[int] = None
        self._poll_source_id: Optional[int] = None
        self._telemetry_source_id: Optional[int] = None
        self._window_refresh_source_id: Optional[int] = None
        self.popover: Optional[Gtk.PopoverMenu] = None

        self.add_css_class("pet-window")
        self.set_decorated(False)
        self.set_resizable(False)

        self._setup_layer_shell()
        self._build_ui()
        self._setup_actions()
        self._setup_gestures()

        # Position according to initial mode & corner
        self.pos_x, self.pos_y = self._corner_to_roam_pos(self.corner)
        self._apply_mode_layout()

        # Refresh Hyprland window cache & attach async event listener
        self._refresh_hyprland_state(check_fullscreen=True)
        self.hypr.start_event_listener(self._on_hyprland_event)

        # Load any existing state (preserving v1 + v2 fields)
        self._poll_state_file(initial=True)

        # Start adaptive frame timer, state poller, and telemetry monitor
        self._sync_frame_timer()
        self._poll_source_id = GLib.timeout_add(STATE_POLL_MS, self._on_state_tick)
        self._telemetry_source_id = GLib.timeout_add_seconds(
            TELEMETRY_POLL_SEC, self._on_telemetry_tick
        )
        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------------
    # Setup & UI Construction
    # ------------------------------------------------------------------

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
        self.speech_label.set_max_width_chars(24)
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
        toggle_mode_action = Gio.SimpleAction.new("toggle-mode", None)
        toggle_mode_action.connect("activate", self._on_action_toggle_mode)
        self.add_action(toggle_mode_action)

        sit_win_action = Gio.SimpleAction.new("sit-window", None)
        sit_win_action.connect("activate", lambda *_: self.perform_action("sit_window"))
        self.add_action(sit_win_action)

        toggle_cursor_action = Gio.SimpleAction.new("toggle-cursor", None)
        toggle_cursor_action.connect("activate", self._on_action_toggle_cursor)
        self.add_action(toggle_cursor_action)

        quick_action = Gio.SimpleAction.new("quick-action", GLib.VariantType.new("s"))
        quick_action.connect("activate", self._on_action_quick)
        self.add_action(quick_action)

        corner_action = Gio.SimpleAction.new("set-corner", GLib.VariantType.new("s"))
        corner_action.connect("activate", self._on_action_set_corner)
        self.add_action(corner_action)

        mood_action = Gio.SimpleAction.new("set-mood", GLib.VariantType.new("s"))
        mood_action.connect("activate", self._on_action_set_mood)
        self.add_action(mood_action)

        say_action = Gio.SimpleAction.new("say-dialog", None)
        say_action.connect("activate", self._on_action_say_dialog)
        self.add_action(say_action)

        sleep_action = Gio.SimpleAction.new("toggle-sleep", None)
        sleep_action.connect("activate", self._on_action_toggle_sleep)
        self.add_action(sleep_action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.close())
        self.add_action(quit_action)

        self.popover = Gtk.PopoverMenu.new_from_model(self._build_context_menu())
        self.popover.set_parent(self.drawing_area)
        self.popover.set_has_arrow(True)

    def _build_context_menu(self) -> Gio.Menu:
        menu = Gio.Menu()

        section_mode = Gio.Menu()
        mode_label = (
            "📌 Dock to Corner" if self.mode == "roam" else "🐾 Free Roam Mode"
        )
        section_mode.append(mode_label, "win.toggle-mode")
        section_mode.append("🪟 Perch on Active Window", "win.sit-window")
        cursor_label = (
            "👀 Follow Cursor (On)" if self.follow_cursor else "👀 Follow Cursor (Off)"
        )
        section_mode.append(cursor_label, "win.toggle-cursor")
        menu.append_section(None, section_mode)

        quick_menu = Gio.Menu()
        for label, value in (
            ("🚶 Patrol Walk", "walk"),
            ("🦘 Jump", "jump"),
            ("🪟 Perch on Window", "sit_window"),
            ("🖱️ Come to Cursor", "come_cursor"),
            ("👋 Wave", "wave"),
            ("🎉 Celebrate", "celebrate"),
            ("🦖 Kaiju", "kaiju"),
        ):
            item = Gio.MenuItem.new(label, "win.quick-action")
            item.set_action_and_target_value("win.quick-action", GLib.Variant.new_string(value))
            quick_menu.append_item(item)

        corner_menu = Gio.Menu()
        for label, value in (
            ("Bottom Right", "bottom-right"),
            ("Bottom Left", "bottom-left"),
            ("Top Right", "top-right"),
            ("Top Left", "top-left"),
        ):
            item = Gio.MenuItem.new(label, "win.set-corner")
            item.set_action_and_target_value("win.set-corner", GLib.Variant.new_string(value))
            corner_menu.append_item(item)

        mood_labels = {
            "idle": "Idle",
            "happy": "Happy",
            "thinking": "Thinking",
            "working": "Working",
            "sleep": "Sleep",
            "alert": "Alert",
            "wave": "Wave",
            "celebrate": "Celebrate",
            "kaiju": "Kaiju 🦖",
        }
        mood_menu = Gio.Menu()
        for mood in VALID_MOODS:
            item = Gio.MenuItem.new(mood_labels.get(mood, mood.capitalize()), "win.set-mood")
            item.set_action_and_target_value("win.set-mood", GLib.Variant.new_string(mood))
            mood_menu.append_item(item)

        section_sub = Gio.Menu()
        section_sub.append_submenu("✨ Quick Actions", quick_menu)
        section_sub.append_submenu("📍 Move Corner", corner_menu)
        section_sub.append_submenu("🎭 Test Mood", mood_menu)
        menu.append_section(None, section_sub)

        section_ctrl = Gio.Menu()
        section_ctrl.append(f"💬 Chat with {PET_NAME}...", "win.say-dialog")
        sleep_label = "☀️ Wake Up" if self.mood == "sleep" else "😴 Sleep / Wake"
        section_ctrl.append(sleep_label, "win.toggle-sleep")
        section_ctrl.append("🚪 Quit", "win.quit")
        menu.append_section(None, section_ctrl)

        return menu

    def _setup_gestures(self) -> None:
        # Primary button drag gesture handles BOTH short click (pet) and drag-and-toss
        drag = Gtk.GestureDrag()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.drawing_area.add_controller(drag)

        # Secondary button opens right-click menu
        right_click = Gtk.GestureClick()
        right_click.set_button(Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", self._on_right_click)
        self.drawing_area.add_controller(right_click)

    # ------------------------------------------------------------------
    # Layer-Shell Positioning & Mode Layout
    # ------------------------------------------------------------------

    def _max_roam_x(self) -> float:
        return max(0.0, self.monitor.usable_width - self.pet_width)

    def _max_roam_y(self) -> float:
        return max(0.0, self.monitor.usable_height - self.pet_height)

    def _corner_to_roam_pos(self, corner: str) -> Tuple[float, float]:
        max_x = self._max_roam_x()
        max_y = self._max_roam_y()
        is_left = corner.endswith("-left")
        is_top = corner.startswith("top-")
        x = MARGIN_HORIZONTAL if is_left else max(0.0, max_x - MARGIN_HORIZONTAL)
        y = max(FLOOR_Y, max_y - MARGIN_VERTICAL) if is_top else FLOOR_Y
        return x, y

    def _apply_mode_layout(self) -> None:
        self._applied_margin_x = None
        self._applied_margin_y = None

        if self.mode == "docked":
            self._apply_corner(self.corner, switch_to_docked=False)
            return

        # Roam mode: anchor strictly LEFT + BOTTOM (no fullscreen overlay)
        if self.layer_shell_active:
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.TOP, False)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.RIGHT, False)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.LEFT, True)
            Gtk4LayerShell.set_anchor(self, Gtk4LayerShell.Edge.BOTTOM, True)
            Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.TOP, 0)
            Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.RIGHT, 0)

        self.bubble_revealer.set_halign(Gtk.Align.CENTER)
        self.drawing_area.set_halign(Gtk.Align.CENTER)
        self.root_box.set_valign(Gtk.Align.END)
        self.root_box.reorder_child_after(self.drawing_area, self.bubble_revealer)

        self.pos_x = clamp(self.pos_x, 0.0, self._max_roam_x())
        self.pos_y = clamp(self.pos_y, FLOOR_Y, self._max_roam_y())
        self._sync_layer_margins(force=True)

    def _sync_layer_margins(self, force: bool = False) -> None:
        if not self.layer_shell_active or self.mode != "roam":
            return

        ix = int(round(clamp(self.pos_x, 0.0, self._max_roam_x())))
        iy = int(round(clamp(self.pos_y, FLOOR_Y, self._max_roam_y())))

        if force or ix != self._applied_margin_x:
            Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.LEFT, ix)
            self._applied_margin_x = ix
        if force or iy != self._applied_margin_y:
            Gtk4LayerShell.set_margin(self, Gtk4LayerShell.Edge.BOTTOM, iy)
            self._applied_margin_y = iy

    def _apply_corner(self, corner: str, switch_to_docked: bool = True) -> None:
        if corner not in VALID_CORNERS:
            return
        self.corner = corner
        if switch_to_docked:
            self.mode = "docked"
            self.perched_window = None
            self.target_window = None
            self.walk_target_x = None
            self._hop_sprite_override = None
            self._pending_kaiju_stomp = False
            self._pending_walk_after_land_x = None
            self._pending_corner_top_hop = None
            self.vx = 0.0
            self.vy = 0.0
            if self.mood != "sleep":
                self.behavior = "idle"

        is_top = corner.startswith("top-")
        is_left = corner.endswith("-left")

        if self.layer_shell_active and self.mode == "docked":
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
            self._applied_margin_x = None
            self._applied_margin_y = None

        h_align = Gtk.Align.START if is_left else Gtk.Align.END
        self.bubble_revealer.set_halign(h_align)
        self.drawing_area.set_halign(h_align)
        self.root_box.set_valign(Gtk.Align.START if is_top else Gtk.Align.END)

        if is_top:
            self.root_box.reorder_child_after(self.bubble_revealer, self.drawing_area)
        else:
            self.root_box.reorder_child_after(self.drawing_area, self.bubble_revealer)

        self._sync_frame_timer()

    def _set_mode(self, new_mode: str, announce: bool = False) -> None:
        if new_mode not in VALID_MODES or new_mode == self.mode:
            return
        prev_corner = self.corner
        self.mode = new_mode
        if new_mode == "roam":
            self.pos_x, self.pos_y = self._corner_to_roam_pos(prev_corner)
            self._apply_mode_layout()
            if self.pos_y > FLOOR_Y + 4.0:
                self.behavior = "falling"
                self.vx = 0.0
                self.vy = 0.0
            else:
                self.behavior = "sleep" if self.mood == "sleep" else "idle"
            self._next_ai_at = time.monotonic() + random.uniform(2.5, 5.0)
            if announce:
                self._set_speech("Free roam enabled! Time to patrol! 🐾", duration_sec=4.5)
        else:
            self.perched_window = None
            self.target_window = None
            self.walk_target_x = None
            self._hop_sprite_override = None
            self._pending_kaiju_stomp = False
            self._pending_walk_after_land_x = None
            self._pending_corner_top_hop = None
            self.vx = 0.0
            self.vy = 0.0
            self.behavior = "sleep" if self.mood == "sleep" else "idle"
            self._apply_mode_layout()
            if announce:
                self._set_speech("Docked to corner watch! 📌", duration_sec=4.0)

        self._sync_frame_timer()

    # ------------------------------------------------------------------
    # Coordinate Helpers for Hyprland
    # ------------------------------------------------------------------

    def _global_to_usable(self, gx: float, gy: float) -> Tuple[float, float]:
        """Convert global Hyprland logical coords to (usable_x_from_left, usable_y_from_bottom)."""
        ux = (gx - self.monitor.x) - self.monitor.reserved_left
        floor_screen_y = self.monitor.height - self.monitor.reserved_bottom
        uy = floor_screen_y - (gy - self.monitor.y)
        return ux, uy

    def _window_perch_bounds(self, win: WindowRect) -> Tuple[float, float, float]:
        """Return (min_x, max_x, perch_y) in roam coordinates for sitting on `win`."""
        win_left_u, win_top_u = self._global_to_usable(win.x, win.y)
        perch_y = clamp(win_top_u - FOOT_OFFSET_PX, FLOOR_Y + 20.0, self._max_roam_y())

        # Keep pet's center well inside the window's top edge
        margin_in = min(24.0, win.width * 0.12)
        min_x = clamp(win_left_u + margin_in - self.pet_width * 0.25, 0.0, self._max_roam_x())
        max_x = clamp(
            win_left_u + win.width - margin_in - self.pet_width * 0.75,
            min_x,
            self._max_roam_x(),
        )
        return min_x, max_x, perch_y

    # ------------------------------------------------------------------
    # Hyprland Event Integration & Fullscreen Auto-Hide
    # ------------------------------------------------------------------

    def _on_hyprland_event(self, event_name: str, event_data: str) -> None:
        if event_name == "fullscreen":
            is_fs = event_data.strip() == "1"
            self._set_hidden_for_fullscreen(is_fs)
            return

        if event_name in ("workspace", "workspacev2", "focusedmon", "monitoradded", "monitorremoved", "dpms"):
            self.monitor = self.hypr.get_active_monitor()
            self._last_dpms_poll_at = time.monotonic()
            self._update_dpms_state(self.monitor.dpms_status)
            if self.perched_window is not None:
                self._drop_from_perch()
            self._schedule_window_refresh(check_fullscreen=True)
            return

        if event_name in (
            "activewindow",
            "activewindowv2",
            "closewindow",
            "movewindow",
            "movewindowv2",
            "changefloatingmode",
            "openwindow",
        ):
            self._schedule_window_refresh(check_fullscreen=(event_name.startswith("activewindow")))

    def _schedule_window_refresh(self, check_fullscreen: bool = False) -> None:
        if self._window_refresh_source_id is not None:
            GLib.source_remove(self._window_refresh_source_id)
            self._window_refresh_source_id = None

        def _run() -> bool:
            self._window_refresh_source_id = None
            self._refresh_hyprland_state(check_fullscreen=check_fullscreen)
            return GLib.SOURCE_REMOVE

        self._window_refresh_source_id = GLib.timeout_add(90, _run)

    def _refresh_hyprland_state(self, check_fullscreen: bool = False) -> None:
        if not self.hypr.available:
            return
        self.monitor = self.hypr.get_active_monitor()
        self._last_dpms_poll_at = time.monotonic()
        self._update_dpms_state(self.monitor.dpms_status)
        windows, any_fs = self.hypr.get_workspace_windows(
            self.monitor.active_workspace_id, self.monitor
        )
        active_addr, active_fs = self.hypr.get_active_window_address()
        self.visible_windows = windows
        self.active_window_addr = active_addr

        if check_fullscreen:
            self._set_hidden_for_fullscreen(any_fs or active_fs)

        # Validate currently perched window (drop with gravity if closed/moved)
        if self.perched_window is not None:
            matched = next(
                (w for w in self.visible_windows if w.address == self.perched_window.address),
                None,
            )
            if matched is None:
                self._drop_from_perch()
            else:
                prev = self.perched_window
                moved_far = (
                    abs(matched.x - prev.x) > 36.0
                    or abs(matched.y - prev.y) > 24.0
                    or abs(matched.width - prev.width) > 48.0
                )
                if moved_far:
                    self._drop_from_perch()
                else:
                    self.perched_window = matched
                    min_x, max_x, perch_y = self._window_perch_bounds(matched)
                    self.pos_x = clamp(self.pos_x, min_x, max_x)
                    self.pos_y = perch_y
                    self._sync_layer_margins()

    def _drop_from_perch(self) -> None:
        self.perched_window = None
        self.target_window = None
        self.walk_target_x = None
        if self.mode == "roam" and self.behavior != "dragging" and self.pos_y > FLOOR_Y + 2.0:
            self.behavior = "falling"
            self.vy = 0.0
            self.vx = 0.0
            self._sync_frame_timer()

    def _set_hidden_for_fullscreen(self, hidden: bool) -> None:
        if hidden == self._hidden_for_fullscreen:
            return
        self._hidden_for_fullscreen = hidden
        if hidden:
            self.set_visible(False)
        else:
            self.set_visible(True)
            self._apply_mode_layout()
            self.present()
            self._last_tick_time = time.monotonic()
            self.drawing_area.queue_draw()
        self._sync_frame_timer()

    def _update_dpms_state(self, dpms_on: bool) -> None:
        now = time.monotonic()
        if not dpms_on:
            if not self._dpms_off:
                self._dpms_off = True
                self._dpms_off_since = now
                self.walk_target_x = None
                self._pending_walk_after_land_x = None
                self._pending_corner_top_hop = None
                self._set_mood(
                    "sleep",
                    duration_sec=None,
                    bounce=False,
                    sleep_locked=True,
                    trigger_effects=False,
                )
                self._set_speech("")
                self._sync_frame_timer()
            return

        if not self._dpms_off:
            return

        off_duration = (
            (now - self._dpms_off_since) if self._dpms_off_since is not None else 0.0
        )
        self._dpms_off = False
        self._dpms_off_since = None
        self.last_activity_at = now

        if off_duration >= DPMS_WAKEUP_MIN_OFF_SEC:
            choices = [line for line in WAKEUP_GREETING_LINES if line != self._last_wakeup_line]
            greeting = random.choice(choices) if choices else WAKEUP_GREETING_LINES[0]
            self._last_wakeup_line = greeting
            self._set_mood("wave", duration_sec=WAKEUP_GREETING_DURATION_SEC, bounce=True)
            self._set_speech(greeting, duration_sec=WAKEUP_GREETING_DURATION_SEC)
        elif self.mood == "sleep":
            self._set_mood("idle", duration_sec=None, bounce=False)

        self._last_tick_time = now
        self._sync_frame_timer()
        self.drawing_area.queue_draw()

    # ------------------------------------------------------------------
    # Behavior Actions & Physics Engine
    # ------------------------------------------------------------------

    def perform_action(self, action: str, from_state_file: bool = False) -> None:
        now = time.monotonic()
        self.last_activity_at = now
        if self.mood == "sleep" and action != "dock":
            self._set_mood("idle", duration_sec=None, bounce=False, trigger_effects=False)

        if action == "dock":
            self._set_mode("docked", announce=not from_state_file)
            return
        if action == "roam":
            self._set_mode("roam", announce=not from_state_file)
            return
        if action == "wave":
            if not (from_state_file and self.mood == "wave"):
                self._set_mood("wave", duration_sec=5.0, bounce=False, trigger_effects=False)
            self._trigger_mood_effects("wave")
            if not (from_state_file and self.speech):
                self._set_speech("Hey there! Ready when you are! 👋✨", duration_sec=5.0)
            self._sync_frame_timer()
            return
        if action == "celebrate":
            if not (from_state_file and self.mood == "celebrate"):
                self._set_mood("celebrate", duration_sec=8.0, bounce=False, trigger_effects=False)
            self._trigger_mood_effects("celebrate")
            if not (from_state_file and self.speech):
                self._set_speech("Woohoo! Epic victory! 🎉💖✨", duration_sec=6.0)
            self._sync_frame_timer()
            return
        if action == "kaiju":
            if not (from_state_file and self.mood == "kaiju"):
                self._set_mood("kaiju", duration_sec=10.0, bounce=False, trigger_effects=False)
            self._trigger_mood_effects("kaiju")
            if not (from_state_file and self.speech):
                self._set_speech("LEVEL 15 KAIJU MODE! RAWR! 🦖⚡", duration_sec=6.5)
            self._sync_frame_timer()
            return

        # Movement actions require roam mode
        if self.mode != "roam":
            self._set_mode("roam", announce=False)

        if action == "walk":
            self._start_patrol_walk()
        elif action == "jump":
            self._start_jump(vx=random.uniform(-90.0, 90.0), vy=560.0)
        elif action == "sit_window":
            if not self._jump_to_window(prefer_active=True):
                self._start_jump(vx=0.0, vy=440.0)
                if not (from_state_file and self.speech):
                    self._set_speech(
                        "No open window with headroom to perch on right now! 🪟", duration_sec=4.0
                    )
        elif action == "come_cursor":
            self._walk_to_cursor()

        self._sync_frame_timer()

    def _trigger_mood_effects(self, mood: str, allow_hop: bool = True) -> None:
        now = time.monotonic()
        if mood == "wave":
            self.wave_until = max(self.wave_until, now + WAVE_DURATION_SEC)
            self._wave_spark_timer = 0.0
            self._trigger_bounce(1.0)
            self._spawn_sparks(6, palette=WAVE_SPARK_COLORS)
        elif mood == "celebrate":
            self.celebrate_until = max(self.celebrate_until, now + CELEBRATE_EFFECT_SEC)
            self._celebrate_burst_timer = 0.0
            self._spawn_hearts(6, palette=CELEBRATE_HEART_COLORS)
            self._spawn_sparks(8, palette=CELEBRATE_SPARK_COLORS)
            if (
                allow_hop
                and self.mode == "roam"
                and self.perched_window is None
                and self.behavior not in ("dragging", "jumping", "falling")
            ):
                self._start_jump(vx=0.0, vy=440.0, sprite_override="celebrate")
            else:
                self._trigger_bounce(1.38)
        elif mood == "kaiju":
            self.kaiju_aura_until = max(self.kaiju_aura_until, now + KAIJU_AURA_MIN_SEC)
            self._kaiju_spark_timer = 0.0
            self._spawn_sparks(8, palette=KAIJU_SPARK_COLORS)
            if (
                allow_hop
                and self.mode == "roam"
                and self.perched_window is None
                and self.behavior not in ("dragging", "jumping", "falling")
            ):
                self._pending_kaiju_stomp = True
                self._start_jump(vx=0.0, vy=390.0, sprite_override="kaiju")
            else:
                self._trigger_kaiju_stomp_impact(now)

        self._sync_frame_timer()

    def _trigger_kaiju_stomp_impact(self, now: float) -> None:
        self.kaiju_shake_start = now
        self.kaiju_shake_until = now + KAIJU_SHAKE_DURATION_SEC
        self.squash_start = now
        self.squash_intensity = 0.92
        self._spawn_dust(6)
        self._spawn_sparks(7, palette=KAIJU_SPARK_COLORS)
        self._sync_frame_timer()

    def _walk_to_corner(self, corner: str) -> None:
        """Smoothly walk (and optionally jump for top-*) to the requested corner in roam mode."""
        if self.mode != "roam" or corner not in VALID_CORNERS or self.behavior == "dragging":
            return

        is_left = corner.endswith("-left")
        is_top = corner.startswith("top-")
        max_x = self._max_roam_x()
        target_x = clamp(
            MARGIN_HORIZONTAL if is_left else max(0.0, max_x - MARGIN_HORIZONTAL),
            0.0,
            max_x,
        )

        self._pending_corner_top_hop = corner if is_top else None
        self._pending_walk_after_land_x = None

        if is_top:
            # If a perchable window is already near that side and within a smooth jump arc, hop up!
            win = self._pick_corner_window(is_left=is_left)
            if win is not None:
                min_x, win_max_x, _ = self._window_perch_bounds(win)
                preferred_x = min_x + 8.0 if is_left else max(min_x, win_max_x - 8.0)
                if abs(preferred_x - self.pos_x) <= 520.0:
                    self._pending_corner_top_hop = None
                    self._jump_to_specific_window(win, target_x=preferred_x)
                    return
                # Walk toward the window's side first, then jump upon arrival
                target_x = clamp(preferred_x, 0.0, max_x)

        if self.perched_window is not None:
            # Hop off the window toward the destination side, then finish walking on the floor
            self._pending_walk_after_land_x = target_x
            self._drop_from_perch()
            self.vx = clamp((target_x - self.pos_x) * 1.1, -280.0, 280.0)
            if abs(self.vx) > 8.0:
                self.facing_left = self.vx < 0.0
            return

        if abs(target_x - self.pos_x) <= 22.0:
            self.facing_left = not is_left
            if is_top:
                self._pending_corner_top_hop = None
                if not self._jump_to_corner_window(corner):
                    self._start_jump(vx=0.0, vy=520.0)
            else:
                self._trigger_bounce(0.85)
            return

        self.walk_target_x = target_x
        self.facing_left = target_x < self.pos_x
        self.vx = -WALK_SPEED * 1.2 if self.facing_left else WALK_SPEED * 1.2
        self.vy = 0.0
        self.behavior = "walking"
        self._sync_frame_timer()

    def _pick_corner_window(self, is_left: bool) -> Optional[WindowRect]:
        self._refresh_hyprland_state(check_fullscreen=False)
        if not self.visible_windows:
            return None

        mid_x = self.monitor.usable_width * 0.5
        scored: List[Tuple[float, WindowRect]] = []
        for win in self.visible_windows:
            if self.perched_window is not None and win.address == self.perched_window.address:
                continue
            win_left_u, win_top_u = self._global_to_usable(win.x, win.y)
            win_center_u = win_left_u + win.width * 0.5
            on_side = (win_center_u <= mid_x + 80.0) if is_left else (win_center_u >= mid_x - 80.0)
            if not on_side:
                continue
            edge_dist = win_center_u if is_left else max(0.0, self.monitor.usable_width - win_center_u)
            # Prefer higher windows (larger win_top_u) close to the requested side
            score = edge_dist - win_top_u * 0.45
            scored.append((score, win))

        if not scored:
            return None
        scored.sort(key=lambda item: item[0])
        return scored[0][1]

    def _jump_to_corner_window(self, corner: str) -> bool:
        is_left = corner.endswith("-left")
        win = self._pick_corner_window(is_left=is_left)
        if win is None:
            return False
        min_x, win_max_x, _ = self._window_perch_bounds(win)
        target_x = min_x + 8.0 if is_left else max(min_x, win_max_x - 8.0)
        return self._jump_to_specific_window(win, target_x=target_x)

    def _start_patrol_walk(self) -> None:
        if self.perched_window is not None:
            min_x, max_x, _ = self._window_perch_bounds(self.perched_window)
            if (max_x - min_x) < 40.0:
                self._drop_from_perch()
                return
            candidates = [
                x
                for x in (min_x + 8.0, (min_x + max_x) / 2.0, max_x - 8.0)
                if abs(x - self.pos_x) > 35.0
            ]
            target_x = random.choice(candidates) if candidates else random.uniform(min_x, max_x)
        else:
            max_x = self._max_roam_x()
            if max_x < 60.0:
                return
            for _ in range(6):
                target_x = random.uniform(16.0, max(16.0, max_x - 16.0))
                if abs(target_x - self.pos_x) >= 120.0:
                    break
            else:
                target_x = 16.0 if self.pos_x > max_x * 0.5 else max(16.0, max_x - 16.0)

        self.walk_target_x = target_x
        self.facing_left = target_x < self.pos_x
        self.vx = -WALK_SPEED if self.facing_left else WALK_SPEED
        self.vy = 0.0
        self.behavior = "walking"

    def _walk_to_cursor(self) -> None:
        cur = self.hypr.get_cursor_pos()
        if cur is None:
            self._start_patrol_walk()
            return
        cur_ux, cur_uy = self._global_to_usable(cur[0], cur[1])
        target_x = clamp(cur_ux - self.pet_width * 0.5, 0.0, self._max_roam_x())

        if self.perched_window is not None:
            self._drop_from_perch()
            self.vx = clamp((target_x - self.pos_x) * 1.4, -320.0, 320.0)
            self.facing_left = self.vx < 0.0
            return

        if abs(target_x - self.pos_x) < 28.0:
            self.facing_left = cur_ux < (self.pos_x + self.pet_width * 0.5)
            self._start_jump(vx=0.0, vy=480.0)
            self._set_speech("Right here beside your cursor! ✨", duration_sec=3.5)
            return

        self.walk_target_x = target_x
        self.facing_left = target_x < self.pos_x
        self.vx = -WALK_SPEED * 1.35 if self.facing_left else WALK_SPEED * 1.35
        self.vy = 0.0
        self.behavior = "walking"
        if cur_uy > self.pet_height * 0.9:
            # Playful hop toward elevated cursor
            self.vy = 420.0
            self.behavior = "jumping"
            self._spawn_sparks(3)

    def _start_jump(self, vx: float = 0.0, vy: float = 560.0) -> None:
        self.perched_window = None
        self.target_window = None
        self.walk_target_x = None
        self.vx = vx
        self.vy = vy
        if abs(vx) > 5.0:
            self.facing_left = vx < 0.0
        self.behavior = "jumping"
        self._spawn_sparks(3)
        self._spawn_dust(3)

    def _pick_target_window(self, prefer_active: bool = True) -> Optional[WindowRect]:
        self._refresh_hyprland_state(check_fullscreen=False)
        if not self.visible_windows:
            return None

        if prefer_active and self.active_window_addr:
            for win in self.visible_windows:
                if win.address == self.active_window_addr:
                    return win

        candidates = [
            w
            for w in self.visible_windows
            if self.perched_window is None or w.address != self.perched_window.address
        ]
        if not candidates:
            candidates = self.visible_windows
        return random.choice(candidates)

    def _jump_to_window(self, prefer_active: bool = True) -> bool:
        win = self._pick_target_window(prefer_active=prefer_active)
        if win is None:
            return False

        min_x, max_x, perch_y = self._window_perch_bounds(win)
        target_x = clamp(self.pos_x, min_x, max_x)
        if abs(target_x - self.pos_x) < 20.0 and max_x > min_x + 20.0:
            target_x = random.uniform(min_x, max_x)

        dy = perch_y - self.pos_y
        overshoot = 58.0
        apex_dy = max(65.0, dy + overshoot)
        vy0 = math.sqrt(2.0 * GRAVITY * apex_dy)
        t_up = vy0 / GRAVITY
        t_down = math.sqrt(2.0 * max(10.0, (self.pos_y + apex_dy) - perch_y) / GRAVITY)
        total_t = max(0.28, t_up + t_down)
        vx0 = clamp((target_x - self.pos_x) / total_t, -780.0, 780.0)

        self.perched_window = None
        self.target_window = win
        self.walk_target_x = None
        self.vx = vx0
        self.vy = vy0
        if abs(vx0) > 8.0:
            self.facing_left = vx0 < 0.0
        self.behavior = "jumping"
        self._spawn_sparks(4)
        self._spawn_dust(3)
        return True

    def _step_physics_and_ai(self, now: float, dt: float) -> None:
        if self.mode != "roam" or self._hidden_for_fullscreen:
            return

        if self.behavior == "dragging":
            self._update_drag_physics(dt)
            return

        if self.mood == "sleep":
            # Gently finish falling if sleep triggers mid-air
            if self.behavior in ("jumping", "falling"):
                self._integrate_airborne(now, dt)
            else:
                self.behavior = "sleep"
                self.vx = 0.0
                self.vy = 0.0
            return

        if self.behavior == "sleep":
            self.behavior = "idle"

        if self.behavior == "walking":
            self._step_walking(now, dt)
        elif self.behavior in ("jumping", "falling"):
            self._integrate_airborne(now, dt)
        elif self.behavior in ("idle", "sitting_window"):
            self._step_idle_or_sitting(now)

    def _step_walking(self, now: float, dt: float) -> None:
        min_x = 0.0
        max_x = self._max_roam_x()
        if self.perched_window is not None:
            min_x, max_x, perch_y = self._window_perch_bounds(self.perched_window)
            self.pos_y = perch_y

        target_x = self.walk_target_x if self.walk_target_x is not None else self.pos_x
        target_x = clamp(target_x, min_x, max_x)
        delta = target_x - self.pos_x
        step = self.vx * dt

        if abs(delta) <= abs(step) + 2.0 or abs(self.vx) < 1.0:
            self.pos_x = target_x
            self.vx = 0.0
            self.walk_target_x = None
            self.behavior = "sitting_window" if self.perched_window is not None else "idle"
            self._next_ai_at = now + random.uniform(4.5, 11.0)
        else:
            self.pos_x = clamp(self.pos_x + step, min_x, max_x)
            self.facing_left = self.vx < 0.0

        self._walk_step_timer += dt
        if self._walk_step_timer >= 0.18:
            self._walk_step_timer = 0.0
            self._walk_frame = 1 - self._walk_frame

        self._walk_dust_timer += dt
        if self._walk_dust_timer >= 0.24:
            self._walk_dust_timer = 0.0
            self._spawn_dust(1)

        self._sync_layer_margins()

    def _integrate_airborne(self, now: float, dt: float) -> None:
        prev_y = self.pos_y
        self.vy -= GRAVITY * dt
        self.vx *= max(0.0, 1.0 - 0.55 * dt)

        new_x = self.pos_x + self.vx * dt
        new_y = self.pos_y + self.vy * dt

        max_x = self._max_roam_x()
        max_y = self._max_roam_y()

        # Soft wall bounce
        if new_x <= 0.0:
            new_x = 0.0
            self.vx = abs(self.vx) * 0.45
            if self.vx > 15.0:
                self.facing_left = False
        elif new_x >= max_x:
            new_x = max_x
            self.vx = -abs(self.vx) * 0.45
            if self.vx < -15.0:
                self.facing_left = True

        # Ceiling clamp
        if new_y >= max_y:
            new_y = max_y
            if self.vy > 0.0:
                self.vy = 0.0

        if self.vy <= 0.0 and self.behavior == "jumping":
            self.behavior = "falling"

        # Check landing onto target window (when descending)
        if self.vy <= 0.0 and self.target_window is not None:
            min_x, win_max_x, perch_y = self._window_perch_bounds(self.target_window)
            if prev_y >= perch_y - 10.0 and new_y <= perch_y + 4.0:
                if (min_x - 30.0) <= new_x <= (win_max_x + 30.0):
                    impact = abs(self.vy)
                    self.pos_x = clamp(new_x, min_x, win_max_x)
                    self.pos_y = perch_y
                    self.vx = 0.0
                    self.vy = 0.0
                    self.perched_window = self.target_window
                    self.target_window = None
                    self.behavior = "sitting_window"
                    self._on_landed(now, impact, on_window=True)
                    self._sync_layer_margins()
                    return

        # Floor landing
        if new_y <= FLOOR_Y:
            impact = abs(self.vy)
            self.pos_x = new_x
            self.pos_y = FLOOR_Y
            self.vx = 0.0
            self.vy = 0.0
            self.perched_window = None
            self.target_window = None
            self.behavior = "sleep" if self.mood == "sleep" else "idle"
            self._on_landed(now, impact, on_window=False)
            self._sync_layer_margins()
            return

        self.pos_x = new_x
        self.pos_y = new_y
        self._sync_layer_margins()

    def _on_landed(self, now: float, impact_speed: float, on_window: bool) -> None:
        self.squash_start = now
        self.squash_intensity = clamp(impact_speed / 850.0, 0.25, 1.0)
        self._spawn_dust(5)
        self._next_ai_at = now + random.uniform(6.0, 14.0 if on_window else 11.0)

        if self._was_tossed:
            self._was_tossed = False
            choices = [line for line in TOSS_LANDING_LINES if line != self._last_toss_line]
            line = random.choice(choices) if choices else TOSS_LANDING_LINES[0]
            self._last_toss_line = line
            self._set_mood("happy", duration_sec=4.5, bounce=False)
            self._set_speech(line, duration_sec=4.5)
            self._spawn_sparks(4)
            self._emit_bridge_event({"type": "toss", "ts": time.time()})
        elif on_window and not self.speech:
            if random.random() < 0.45:
                self._set_speech(random.choice(PERCH_LINES), duration_sec=4.0)

    def _step_idle_or_sitting(self, now: float) -> None:
        # Optional low-rate cursor awareness (~4Hz)
        if self.follow_cursor and (now - self._last_cursor_poll_at) >= CURSOR_POLL_INTERVAL_SEC:
            self._last_cursor_poll_at = now
            cur = self.hypr.get_cursor_pos()
            if cur is not None:
                cur_ux, _ = self._global_to_usable(cur[0], cur[1])
                center_x = self.pos_x + self.pet_width * 0.5
                if cur_ux < center_x - 24.0:
                    self.facing_left = True
                elif cur_ux > center_x + 24.0:
                    self.facing_left = False

        # Autonomous living-pet AI decisions
        if now < self._next_ai_at:
            return

        # Don't wander away frantically while thinking/working
        if self.mood in ("working", "thinking"):
            self._next_ai_at = now + random.uniform(8.0, 14.0)
            return

        roll = random.random()
        if self.behavior == "sitting_window":
            if roll < 0.45:
                # Stroll along the top edge of the window
                self._start_patrol_walk()
            elif roll < 0.80:
                # Hop down back to the floor
                self._start_jump(vx=random.uniform(-110.0, 110.0), vy=280.0)
            else:
                self._next_ai_at = now + random.uniform(6.0, 12.0)
        else:
            if roll < 0.45:
                self._start_patrol_walk()
            elif roll < 0.68:
                if not self._jump_to_window(prefer_active=False):
                    self._start_patrol_walk()
            elif roll < 0.82:
                self._start_jump(vx=random.uniform(-60.0, 60.0), vy=470.0)
            else:
                self.facing_left = not self.facing_left
                self._next_ai_at = now + random.uniform(4.0, 9.0)

    # ------------------------------------------------------------------
    # Mouse Drag, Toss & Click-to-Pet Gestures
    # ------------------------------------------------------------------

    def _on_drag_begin(self, _gesture: Gtk.GestureDrag, _start_x: float, _start_y: float) -> None:
        self.last_activity_at = time.monotonic()
        self._pointer_down = True
        self._is_dragging = False
        self._drag_max_dist = 0.0
        self._drag_vx = 0.0
        self._drag_vy = 0.0
        self._drag_tilt = 0.0
        self._drag_start_cursor = self.hypr.get_cursor_pos()

        if self._drag_start_cursor is not None:
            cur_ux, cur_uy = self._global_to_usable(*self._drag_start_cursor)
            base_x, base_y = (
                (self.pos_x, self.pos_y)
                if self.mode == "roam"
                else self._corner_to_roam_pos(self.corner)
            )
            self._drag_offset_x = base_x - cur_ux
            self._drag_offset_y = base_y - cur_uy

    def _on_drag_update(self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        if not self._pointer_down:
            return

        if self._drag_start_cursor is not None:
            cur = self.hypr.get_cursor_pos()
            if cur is not None:
                dist = math.hypot(
                    cur[0] - self._drag_start_cursor[0],
                    cur[1] - self._drag_start_cursor[1],
                )
            else:
                dist = math.hypot(offset_x, offset_y)
        else:
            dist = math.hypot(offset_x, offset_y)

        self._drag_max_dist = max(self._drag_max_dist, dist)

        if not self._is_dragging and self._drag_max_dist >= DRAG_THRESHOLD_PX:
            self._enter_drag_mode()

    def _enter_drag_mode(self) -> None:
        self._is_dragging = True
        self.last_activity_at = time.monotonic()
        if self.mood == "sleep":
            self._set_mood("alert", duration_sec=4.0, bounce=False)
        if self.mode != "roam":
            self.pos_x, self.pos_y = self._corner_to_roam_pos(self.corner)
            self.mode = "roam"
            self._apply_mode_layout()
        self.perched_window = None
        self.target_window = None
        self.walk_target_x = None
        self.behavior = "dragging"
        self._sync_frame_timer()

    def _update_drag_physics(self, dt: float) -> None:
        cur = self.hypr.get_cursor_pos()
        if cur is None:
            return
        cur_ux, cur_uy = self._global_to_usable(cur[0], cur[1])
        target_x = clamp(cur_ux + self._drag_offset_x, 0.0, self._max_roam_x())
        target_y = clamp(cur_uy + self._drag_offset_y, FLOOR_Y, self._max_roam_y())

        inst_vx = (target_x - self.pos_x) / max(0.008, dt)
        inst_vy = (target_y - self.pos_y) / max(0.008, dt)
        alpha = clamp(dt * 14.0, 0.15, 0.65)
        self._drag_vx = self._drag_vx * (1.0 - alpha) + inst_vx * alpha
        self._drag_vy = self._drag_vy * (1.0 - alpha) + inst_vy * alpha

        if abs(self._drag_vx) > 40.0:
            self.facing_left = self._drag_vx < 0.0

        target_tilt = clamp(-self._drag_vx * 0.00048, -0.36, 0.36)
        self._drag_tilt += (target_tilt - self._drag_tilt) * clamp(dt * 12.0, 0.1, 0.6)

        self.pos_x = target_x
        self.pos_y = target_y
        self._sync_layer_margins()

    def _on_drag_end(self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        was_dragging = self._is_dragging
        self._pointer_down = False
        self._is_dragging = False
        self._drag_start_cursor = None

        if not was_dragging and self._drag_max_dist < DRAG_THRESHOLD_PX:
            self._on_pet_click()
            return

        if was_dragging:
            self._drag_tilt = 0.0
            self.vx = clamp(self._drag_vx * 0.62, -950.0, 950.0)
            self.vy = clamp(self._drag_vy * 0.62, -400.0, 820.0)
            self._was_tossed = True

            # Snap gently onto a window if dropped softly near its top border
            if abs(self.vx) < 180.0 and abs(self.vy) < 180.0:
                self._refresh_hyprland_state(check_fullscreen=False)
                for win in self.visible_windows:
                    min_x, max_x, perch_y = self._window_perch_bounds(win)
                    if (min_x - 20.0) <= self.pos_x <= (max_x + 20.0) and abs(
                        self.pos_y - perch_y
                    ) <= 36.0:
                        self.pos_x = clamp(self.pos_x, min_x, max_x)
                        self.pos_y = perch_y
                        self.vx = 0.0
                        self.vy = 0.0
                        self.perched_window = win
                        self.behavior = "sitting_window"
                        self._on_landed(time.monotonic(), 240.0, on_window=True)
                        self._sync_layer_margins()
                        self._sync_frame_timer()
                        return

            self.behavior = "jumping" if self.vy > 40.0 else "falling"
            self._sync_frame_timer()

    def _on_pet_click(self) -> None:
        self.last_activity_at = time.monotonic()
        choices = [line for line in CLICK_LINES if line != self._last_click_line]
        line = random.choice(choices) if choices else CLICK_LINES[0]
        self._last_click_line = line

        if self.behavior == "sleep":
            self.behavior = "idle"
        self._set_mood("happy", duration_sec=CLICK_HAPPY_DURATION_SEC, bounce=False)
        self._trigger_bounce()
        self._spawn_hearts(5)
        self._set_speech(line, duration_sec=CLICK_HAPPY_DURATION_SEC)
        self._emit_bridge_event({"type": "pet", "ts": time.time()})
        self._sync_frame_timer()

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
        self.popover.set_menu_model(self._build_context_menu())
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self.popover.set_pointing_to(rect)
        self.popover.popup()

    # ------------------------------------------------------------------
    # Menu & Dialog Actions
    # ------------------------------------------------------------------

    def _on_action_toggle_mode(self, _action: Gio.SimpleAction, _param: object) -> None:
        self.last_activity_at = time.monotonic()
        self._set_mode("docked" if self.mode == "roam" else "roam", announce=True)

    def _on_action_toggle_cursor(self, _action: Gio.SimpleAction, _param: object) -> None:
        self.last_activity_at = time.monotonic()
        self.follow_cursor = not self.follow_cursor
        msg = "Following cursor! 👀" if self.follow_cursor else "Free gaze enabled! ✨"
        self._set_speech(msg, duration_sec=3.5)

    def _on_action_quick(self, _action: Gio.SimpleAction, param: GLib.Variant) -> None:
        self.perform_action(param.get_string())

    def _on_action_set_corner(self, _action: Gio.SimpleAction, param: GLib.Variant) -> None:
        self.last_activity_at = time.monotonic()
        corner = param.get_string()
        self._apply_corner(corner, switch_to_docked=True)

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
            self._set_speech(f"{mood.capitalize()} mode active! ✨", duration_sec=6.0)
        self._sync_frame_timer()

    def _on_action_toggle_sleep(self, _action: Gio.SimpleAction, _param: object) -> None:
        self.last_activity_at = time.monotonic()
        if self.mood == "sleep":
            self.behavior = "sitting_window" if self.perched_window is not None else "idle"
            self._set_mood("happy", duration_sec=4.0, bounce=True)
            self._set_speech("Awake and back on duty! ✨", duration_sec=4.0)
            self._spawn_sparks(4)
        else:
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
            self._set_speech("Nap mode enabled... zZz 🌙", duration_sec=3.5)
        self._sync_frame_timer()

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
        entry.set_placeholder_text(f"Send a short message to {PET_NAME}...")

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_halign(Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_send = Gtk.Button(label="Send")

        def do_send(*_args: object) -> None:
            txt = entry.get_text().strip()
            dlg.close()
            if txt:
                self._set_mood("thinking", duration_sec=35.0, bounce=True)
                self._set_speech("Thinking...", duration_sec=35.0)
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

    # ------------------------------------------------------------------
    # Mood, Speech & Bridge Events
    # ------------------------------------------------------------------

    def _trigger_bounce(self) -> None:
        self.bounce_start = time.monotonic()
        self._sync_frame_timer()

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

        if mood == "sleep" and self.behavior not in ("jumping", "falling", "dragging"):
            self.behavior = "sleep"
        elif mood != "sleep" and self.behavior == "sleep":
            self.behavior = "sitting_window" if self.perched_window is not None else "idle"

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

        self._sync_frame_timer()

    def _emit_bridge_event(self, payload: dict) -> None:
        try:
            self.events_file.parent.mkdir(parents=True, exist_ok=True)
            with self.events_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ------------------------------------------------------------------
    # State File v2 Poller & Generic Linux Thermal Awareness
    # ------------------------------------------------------------------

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
            return

        if not isinstance(data, dict):
            self._last_state_mtime_ns = mtime_ns
            return

        self._last_state_mtime_ns = mtime_ns

        # Optional v2 follow_cursor flag
        follow_val = data.get("follow_cursor")
        if isinstance(follow_val, bool):
            self.follow_cursor = follow_val

        # Optional v2 mode key
        mode_val = data.get("mode")
        if isinstance(mode_val, str) and mode_val in VALID_MODES and mode_val != self.mode:
            self._set_mode(mode_val, announce=False)

        # Corner handling (keeps v1 docked compatibility without overriding roam unexpectedly)
        corner = data.get("corner")
        if isinstance(corner, str) and corner in VALID_CORNERS and corner != self.corner:
            if self.mode == "docked" or mode_val == "docked":
                self._apply_corner(corner, switch_to_docked=True)
            else:
                self.corner = corner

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

        action_val = data.get("action")
        action_ts_raw = data.get("action_ts")
        action_ts: Optional[float] = (
            float(action_ts_raw) if isinstance(action_ts_raw, (int, float)) else None
        )
        valid_action = (
            action_val if isinstance(action_val, str) and action_val in VALID_ACTIONS else None
        )
        if valid_action is not None and action_ts is not None and action_ts == self._last_action_ts:
            valid_action = None

        # On startup, ignore stale mood/speech/action if updated_at already expired
        if initial:
            updated_at = data.get("updated_at")
            if isinstance(updated_at, (int, float)):
                age = time.time() - float(updated_at)
                mood_ttl = (
                    max(duration_sec, LONG_MOOD_MIN_SEC)
                    if mood in LONG_HOLD_MOODS
                    else duration_sec
                )
                if age > mood_ttl and mood_ttl > 0:
                    return
                remaining_speech = max(0.0, duration_sec - age) if duration_sec > 0 else 0.0
                remaining_mood = max(0.0, mood_ttl - age) if mood_ttl > 0 else 0.0
                self._set_mood(
                    mood,
                    duration_sec=remaining_mood if remaining_mood > 0 else None,
                    bounce=False,
                )
                if speech.strip() and remaining_speech > 0:
                    self._set_speech(speech, duration_sec=remaining_speech)
                if valid_action is not None and age < 20.0:
                    if action_ts is not None:
                        self._last_action_ts = action_ts
                    self.perform_action(valid_action)
                return

        self.last_activity_at = time.monotonic()
        if mood == "sleep" and duration_sec == 0:
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
        else:
            self._set_mood(
                mood,
                duration_sec=duration_sec if duration_sec > 0 else DEFAULT_DURATION_SEC,
                bounce=True,
            )

        if speech.strip():
            self._set_speech(
                speech, duration_sec=duration_sec if duration_sec > 0 else DEFAULT_DURATION_SEC
            )
        else:
            self._set_speech("")

        if valid_action is not None:
            if action_ts is not None:
                self._last_action_ts = action_ts
            self.perform_action(valid_action)

    def _check_timers(self) -> None:
        now = time.monotonic()

        if self.speech_expire_at is not None and now >= self.speech_expire_at:
            self._set_speech("")

        if self.mood_expire_at is not None and now >= self.mood_expire_at:
            self._set_mood("idle", duration_sec=None, bounce=False)

        if self.mood != "sleep" and (now - self.last_activity_at) >= INACTIVITY_SLEEP_SEC:
            self._set_mood("sleep", duration_sec=None, bounce=False, sleep_locked=True)
            self._set_speech("")

    def _on_telemetry_tick(self) -> bool:
        if self._hidden_for_fullscreen:
            return GLib.SOURCE_CONTINUE

        # Keep monitor bounds fresh periodically
        if self.hypr.available:
            self.monitor = self.hypr.get_active_monitor()

        now = time.monotonic()
        self._check_thermal_telemetry(now)
        return GLib.SOURCE_CONTINUE

    def _check_thermal_telemetry(self, now: float) -> None:
        if THERMAL_ALERT_TEMP_C <= 0.0:
            return
        if (now - self._last_thermal_alert_at) < THERMAL_ALERT_COOLDOWN_SEC:
            return
        temp_c = read_cpu_temp_celsius()
        if temp_c is None:
            return

        if temp_c >= THERMAL_ALERT_TEMP_C:
            self._last_thermal_alert_at = now
            self.last_activity_at = now
            self._set_mood("alert", duration_sec=12.0, bounce=True)
            self._set_speech(
                f"🔥 High CPU temperature ({temp_c:.0f}°C)! Consider easing the workload.",
                duration_sec=12.0,
            )
            self._spawn_sparks(5)

    # ------------------------------------------------------------------
    # Adaptive Frame Loop & Lightweight Particle System
    # ------------------------------------------------------------------

    def _desired_frame_interval_ms(self) -> Optional[int]:
        if self._hidden_for_fullscreen:
            return None

        now = time.monotonic()
        is_active = (
            self.behavior in ("walking", "jumping", "falling", "dragging")
            or self._pointer_down
            or self.bounce_start is not None
            or self.squash_start is not None
            or now < self.wave_until
            or len(self.particles) > 0
        )
        if is_active:
            return FPS_ACTIVE_MS
        if self.mood == "sleep":
            return FPS_SLEEP_MS
        return FPS_IDLE_MS

    def _sync_frame_timer(self) -> None:
        desired = self._desired_frame_interval_ms()
        if desired == self._current_frame_ms:
            return

        if self._frame_source_id is not None:
            GLib.source_remove(self._frame_source_id)
            self._frame_source_id = None

        self._current_frame_ms = desired
        if desired is not None:
            self._last_tick_time = time.monotonic()
            self._frame_source_id = GLib.timeout_add(desired, self._on_frame_tick)

    def _on_frame_tick(self) -> bool:
        now = time.monotonic()
        dt = clamp(now - self._last_tick_time, 0.001, 0.06)
        self._last_tick_time = now

        self._step_physics_and_ai(now, dt)
        self._update_particles(dt)
        self.drawing_area.queue_draw()

        # Re-evaluate adaptive frame rate cleanly
        desired = self._desired_frame_interval_ms()
        if desired != self._current_frame_ms:
            self._frame_source_id = None
            self._current_frame_ms = None
            self._sync_frame_timer()
            return GLib.SOURCE_REMOVE

        return GLib.SOURCE_CONTINUE

    def _add_particle(self, p: Particle) -> None:
        if len(self.particles) >= MAX_PARTICLES:
            self.particles.pop(0)
        self.particles.append(p)

    def _spawn_hearts(self, count: int) -> None:
        cx = self.pet_width * 0.5
        cy = self.pet_height * 0.38
        for _ in range(count):
            self._add_particle(
                Particle(
                    kind="heart",
                    x=cx + random.uniform(-34.0, 34.0),
                    y=cy + random.uniform(-16.0, 16.0),
                    vx=random.uniform(-22.0, 22.0),
                    vy=random.uniform(-68.0, -38.0),
                    age=0.0,
                    lifetime=random.uniform(0.85, 1.35),
                    size=random.uniform(6.5, 10.5),
                    color_rgb=random.choice(
                        [(1.0, 0.24, 0.71), (1.0, 0.45, 0.80), (0.98, 0.58, 0.90)]
                    ),
                    phase=random.uniform(0.0, math.tau),
                )
            )

    def _spawn_dust(self, count: int) -> None:
        foot_x = self.pet_width * 0.5
        foot_y = self.pet_height - 14.0
        for _ in range(count):
            spread_vx = random.uniform(-55.0, 55.0)
            if self.behavior == "walking":
                spread_vx = (35.0 if self.facing_left else -35.0) + random.uniform(-18.0, 18.0)
            self._add_particle(
                Particle(
                    kind="dust",
                    x=foot_x + random.uniform(-18.0, 18.0),
                    y=foot_y + random.uniform(-4.0, 3.0),
                    vx=spread_vx,
                    vy=random.uniform(-28.0, -6.0),
                    age=0.0,
                    lifetime=random.uniform(0.35, 0.60),
                    size=random.uniform(5.0, 9.5),
                    color_rgb=random.choice(
                        [(0.13, 0.83, 0.93), (1.0, 0.28, 0.72), (0.72, 0.65, 1.0)]
                    ),
                )
            )

    def _spawn_sparks(self, count: int) -> None:
        cx = self.pet_width * 0.5
        cy = self.pet_height * 0.52
        for _ in range(count):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(35.0, 88.0)
            self._add_particle(
                Particle(
                    kind="spark",
                    x=cx + random.uniform(-24.0, 24.0),
                    y=cy + random.uniform(-20.0, 20.0),
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd - 20.0,
                    age=0.0,
                    lifetime=random.uniform(0.42, 0.78),
                    size=random.uniform(4.5, 7.5),
                    color_rgb=random.choice(
                        [(0.13, 0.83, 0.93), (1.0, 0.40, 0.80), (0.95, 0.98, 1.0)]
                    ),
                )
            )

    def _update_particles(self, dt: float) -> None:
        if not self.particles:
            return
        alive: List[Particle] = []
        for p in self.particles:
            p.age += dt
            if p.age >= p.lifetime:
                continue
            p.x += p.vx * dt
            p.y += p.vy * dt
            if p.kind == "heart":
                p.x += math.sin(p.age * 6.5 + p.phase) * 14.0 * dt
            elif p.kind == "dust":
                p.vx *= max(0.0, 1.0 - 3.5 * dt)
                p.size += 5.0 * dt
            elif p.kind == "spark":
                p.vx *= max(0.0, 1.0 - 2.2 * dt)
                p.vy += 45.0 * dt
            alive.append(p)
        self.particles = alive

    # ------------------------------------------------------------------
    # Rendering (Cairo + Cached ImageSurface)
    # ------------------------------------------------------------------

    def _select_sprite_name(self, now: float) -> str:
        if self.behavior == "dragging":
            return "grab"
        if self.behavior == "jumping":
            return "jump"
        if self.behavior == "falling":
            return "fall"
        if self.behavior == "walking":
            return "walk_1" if self._walk_frame == 0 else "walk_2"
        if self.behavior == "sitting_window":
            return "sleep" if self.mood == "sleep" else "sit"
        if now < self.wave_until:
            return "wave"
        return self.mood

    def _compute_motion(
        self,
        now: float,
        sprite_is_fallback: bool,
    ) -> Tuple[float, float, float, float]:
        """Return (offset_y_px, scale_x, scale_y, tilt_rad)."""
        elapsed = now - self.start_time
        offset_y = 0.0
        scale_x = 1.0
        scale_y = 1.0
        tilt_rad = 0.0

        if self.behavior == "dragging":
            offset_y = math.sin(elapsed * 5.0) * 1.8
            tilt_rad = self._drag_tilt
            scale_x = 0.96
            scale_y = 1.05
        elif self.behavior == "walking":
            stride = elapsed * 12.5
            if sprite_is_fallback:
                offset_y = -abs(math.sin(stride)) * 6.5
                tilt_rad = math.sin(stride) * 0.075
            else:
                offset_y = -abs(math.sin(stride)) * 2.5
                tilt_rad = math.sin(stride) * 0.025
        elif self.behavior == "jumping":
            scale_x = 0.93
            scale_y = 1.08
            tilt_rad = clamp(self.vx * 0.00022, -0.18, 0.18)
        elif self.behavior == "falling":
            scale_x = 0.95
            scale_y = 1.06
            tilt_rad = clamp(self.vx * 0.00018, -0.18, 0.18)
        elif self.behavior == "sitting_window":
            # Gentle leg-dangle sway
            offset_y = math.sin(elapsed * 2.1) * 2.0
            tilt_rad = math.sin(elapsed * 2.4) * 0.038
        elif self.mood == "sleep":
            offset_y = math.sin(elapsed * 1.1) * 2.2
        elif self.mood == "alert":
            offset_y = math.sin(elapsed * 4.4) * 3.8
        else:
            offset_y = math.sin(elapsed * 2.2) * 4.2

        # Playful wave tilt
        if now < self.wave_until and self.behavior in ("idle", "sitting_window"):
            tilt_rad += math.sin(elapsed * 11.0) * 0.09

        # Click / mood bounce envelope
        if self.bounce_start is not None:
            dt = now - self.bounce_start
            if dt >= BOUNCE_DURATION_SEC:
                self.bounce_start = None
            else:
                progress = dt / BOUNCE_DURATION_SEC
                envelope = math.exp(-progress * 3.2)
                hop = abs(math.sin(progress * math.pi * 1.5)) * envelope
                offset_y += -hop * 14.0
                stretch = math.sin(progress * math.pi * 2.0) * envelope * 0.045
                scale_x *= 1.0 - stretch
                scale_y *= 1.0 + stretch

        # Landing squash-and-stretch compression
        if self.squash_start is not None:
            dt = now - self.squash_start
            if dt >= SQUASH_DURATION_SEC:
                self.squash_start = None
            else:
                progress = dt / SQUASH_DURATION_SEC
                wave = math.sin(progress * math.pi) * math.exp(-progress * 2.2)
                amount = wave * 0.22 * self.squash_intensity
                scale_x *= 1.0 + amount
                scale_y *= 1.0 - amount

        return offset_y, scale_x, scale_y, tilt_rad

    def _on_draw(
        self,
        area: Gtk.DrawingArea,
        cr: cairo.Context,
        width: int,
        height: int,
    ) -> None:
        cr.save()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.paint()
        cr.restore()

        now = time.monotonic()
        scale_factor = max(1, area.get_scale_factor())

        pad_x = 10
        pad_top = 18
        pad_bottom = 14
        avail_w = max(32, width - 2 * pad_x)
        avail_h = max(32, height - pad_top - pad_bottom)

        sprite_req = self._select_sprite_name(now)
        cached = self.sprite_cache.get_surface(sprite_req, avail_w, avail_h, scale_factor)
        is_fallback = cached.is_fallback if cached is not None else True

        offset_y, scale_x, scale_y, tilt_rad = self._compute_motion(now, is_fallback)

        # Ground/perch shadow (fades gently when airborne or dragging)
        show_shadow = self.behavior != "dragging"
        if show_shadow:
            air_alpha = 1.0
            if self.mode == "roam" and self.behavior in ("jumping", "falling"):
                air_alpha = clamp(1.0 - (self.pos_y / 260.0), 0.12, 0.85)
            shadow_factor = clamp(1.0 + offset_y * 0.015, 0.70, 1.12) * air_alpha
            shadow_rx = max(2.0, (avail_w * 0.28) * shadow_factor)
            shadow_ry = max(1.0, 5.5 * shadow_factor)
            cr.save()
            cr.translate(width / 2.0, height - 7.0)
            cr.scale(1.0, shadow_ry / shadow_rx)
            grad = cairo.RadialGradient(0, 0, 1.0, 0, 0, shadow_rx)
            grad.add_color_stop_rgba(0.0, 0.04, 0.02, 0.08, 0.30 * air_alpha)
            grad.add_color_stop_rgba(1.0, 0.04, 0.02, 0.08, 0.0)
            cr.set_source(grad)
            cr.arc(0, 0, shadow_rx, 0, math.tau)
            cr.fill()
            cr.restore()

        # Keep feet anchored downward during landing squash
        squash_shift_y = (1.0 - scale_y) * (avail_h * 0.42) if scale_y < 1.0 else 0.0
        cx = width / 2.0
        cy = pad_top + avail_h / 2.0 + offset_y + squash_shift_y
        flip_x = -1.0 if self.facing_left else 1.0

        if cached is not None:
            cr.save()
            cr.translate(cx, cy)
            if abs(tilt_rad) > 0.0005:
                cr.rotate(tilt_rad)
            cr.scale((flip_x * scale_x) / scale_factor, scale_y / scale_factor)
            cr.set_source_surface(cached.surface, -cached.width / 2.0, -cached.height / 2.0)
            cr.get_source().set_filter(cairo.FILTER_BILINEAR)
            cr.paint()
            cr.restore()
        else:
            self._draw_placeholder(
                cr, cx, cy, min(avail_w, avail_h), flip_x * scale_x, scale_y, tilt_rad, now
            )

        # Lightweight particle effects (hearts, dust, sparks)
        if self.particles:
            self._draw_particles(cr)

        # Gentle floating Zzz indicator when sleeping
        if self.mood == "sleep":
            self._draw_sleep_zzz(cr, width, pad_top, now)

    def _draw_particles(self, cr: cairo.Context) -> None:
        for p in self.particles:
            t = clamp(p.age / max(0.01, p.lifetime), 0.0, 1.0)
            alpha = (1.0 - t) * min(1.0, t * 5.0)
            r, g, b = p.color_rgb

            cr.save()
            cr.translate(p.x, p.y)
            if p.kind == "heart":
                s = p.size * (0.85 + 0.25 * math.sin(t * math.pi))
                cr.set_source_rgba(r, g, b, 0.92 * alpha)
                cr.move_to(0.0, s * 0.35)
                cr.curve_to(-s * 0.65, -s * 0.2, -s * 0.65, -s * 0.85, 0.0, -s * 0.32)
                cr.curve_to(s * 0.65, -s * 0.85, s * 0.65, -s * 0.2, 0.0, s * 0.35)
                cr.fill()
            elif p.kind == "dust":
                rad = max(1.5, p.size)
                grad = cairo.RadialGradient(0, 0, 0.5, 0, 0, rad)
                grad.add_color_stop_rgba(0.0, r, g, b, 0.55 * alpha)
                grad.add_color_stop_rgba(1.0, r, g, b, 0.0)
                cr.set_source(grad)
                cr.arc(0, 0, rad, 0, math.tau)
                cr.fill()
            elif p.kind == "spark":
                s = p.size * (1.0 - 0.3 * t)
                cr.set_source_rgba(r, g, b, 0.95 * alpha)
                cr.move_to(0, -s)
                cr.line_to(s * 0.28, -s * 0.28)
                cr.line_to(s, 0)
                cr.line_to(s * 0.28, s * 0.28)
                cr.line_to(0, s)
                cr.line_to(-s * 0.28, s * 0.28)
                cr.line_to(-s, 0)
                cr.line_to(-s * 0.28, -s * 0.28)
                cr.close_path()
                cr.fill()
            cr.restore()

    def _draw_placeholder(
        self,
        cr: cairo.Context,
        cx: float,
        cy: float,
        box_size: float,
        scale_x: float,
        scale_y: float,
        tilt_rad: float,
        now: float,
    ) -> None:
        """Graceful neon-styled placeholder drawn when sprite PNG is missing."""
        r, g, b = MOOD_ACCENT_RGB.get(self.mood, MOOD_ACCENT_RGB["idle"])
        radius = box_size * 0.34
        pulse = 0.78 + 0.22 * math.sin((now - self.start_time) * 3.0)

        cr.save()
        cr.translate(cx, cy)
        if abs(tilt_rad) > 0.0005:
            cr.rotate(tilt_rad)
        cr.scale(abs(scale_x), scale_y)

        aura = cairo.RadialGradient(0, 0, radius * 0.3, 0, 0, radius * 1.45)
        aura.add_color_stop_rgba(0.0, r, g, b, 0.35 * pulse)
        aura.add_color_stop_rgba(1.0, r, g, b, 0.0)
        cr.set_source(aura)
        cr.arc(0, 0, radius * 1.45, 0, math.tau)
        cr.fill()

        cr.set_source_rgba(0.08, 0.07, 0.14, 0.92)
        cr.arc(0, 0, radius, 0, math.tau)
        cr.fill()

        cr.set_line_width(2.5)
        cr.set_source_rgba(r, g, b, 0.95)
        cr.arc(0, 0, radius, 0, math.tau)
        cr.stroke()

        eye_y = -radius * 0.12
        eye_dx = radius * 0.32
        look_shift = -radius * 0.08 if self.facing_left else radius * 0.08
        cr.set_source_rgba(0.97, 0.98, 0.99, 0.95)
        if self.mood == "sleep":
            cr.set_line_width(2.4)
            for sign in (-1, 1):
                cr.arc(sign * eye_dx, eye_y, radius * 0.12, 0.15 * math.pi, 0.85 * math.pi)
                cr.stroke()
        else:
            for sign in (-1, 1):
                cr.arc(sign * eye_dx + look_shift, eye_y, radius * 0.11, 0, math.tau)
                cr.fill()

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(12.0)
        label = f"{PET_NAME} · {self.mood}"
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

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        for attr in (
            "_frame_source_id",
            "_poll_source_id",
            "_telemetry_source_id",
            "_window_refresh_source_id",
        ):
            src_id = getattr(self, attr, None)
            if src_id is not None:
                GLib.source_remove(src_id)
                setattr(self, attr, None)
        self.hypr.close()
        if self.popover is not None:
            self.popover.unparent()
            self.popover = None
        return False


class WaylandAIPetApp(Gtk.Application):
    """GTK4 Application host for Wayland AI Pet v2.0."""

    def __init__(
        self,
        sprites_dir: Path,
        state_file: Path,
        pet_size: Tuple[int, int],
        initial_corner: str,
        initial_mode: str = "roam",
    ) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.sprites_dir = sprites_dir
        self.state_file = state_file
        self.pet_size = pet_size
        self.initial_corner = initial_corner
        self.initial_mode = initial_mode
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
                initial_mode=self.initial_mode,
            )
            self.hold()
            self.window.connect("close-request", lambda *_: (self.release(), False)[1])
        if not self.window._hidden_for_fullscreen:
            self.window.present()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wayland-ai-pet",
        description="Living GTK4 + gtk4-layer-shell Wayland desktop pet engine (v2.0).",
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
        "--mode",
        choices=VALID_MODES,
        default="roam",
        help="Initial movement mode: roam or docked (default: roam).",
    )
    parser.add_argument(
        "--sprites-dir",
        type=Path,
        default=DEFAULT_SPRITES_DIR,
        help=f"Directory with mood/action PNG sprites (default: {DEFAULT_SPRITES_DIR}).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"JSON state file watched for AI/CLI updates (default: {DEFAULT_STATE_FILE}).",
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
        initial_mode=args.mode,
    )
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
