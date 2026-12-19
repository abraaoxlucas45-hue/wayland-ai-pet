"""
Drop-in MCP (Model Context Protocol) tool handler for Wayland AI Pet v2.1.
Strictly validates allowlisted moods, corners, movement modes, and one-shot actions,
writing an atomic JSON state file — giving an external AI agent live desktop presence
with ZERO host shell access.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

_XDG_STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "wayland-ai-pet"
STATE_FILE = Path(
    os.environ.get("PET_STATE_FILE", str(_XDG_STATE / "state.json"))
).expanduser()
STATE_LOCK = threading.Lock()

VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert", "wave", "celebrate", "kaiju")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
VALID_MODES = ("roam", "docked")
VALID_ACTIONS = ("walk", "jump", "sit_window", "come_cursor", "wave", "celebrate", "kaiju", "dock", "roam")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

PET_BODY_TOOL_DEF: Dict[str, Any] = {
    "name": "pet_body_act",
    "description": (
        "Control the AI companion's Wayland desktop pet (pose/mood, speech bubble up to 180 chars, "
        "roam/docked mode, one-shot physical actions like walk/jump/sit_window/come_cursor/wave, "
        "and screen corner). Visual desktop control only — zero shell execution."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "mood": {"type": "string", "enum": list(VALID_MOODS)},
            "speech": {"type": "string", "description": "Optional short text (max 180 chars)"},
            "corner": {"type": "string", "enum": list(VALID_CORNERS)},
            "mode": {
                "type": "string",
                "enum": list(VALID_MODES),
                "description": "Movement mode: free screen roaming or docked to a corner",
            },
            "action": {
                "type": "string",
                "enum": list(VALID_ACTIONS),
                "description": "Optional one-shot physical action (e.g., walk, jump, sit_window, come_cursor, wave)",
            },
            "follow_cursor": {
                "type": "boolean",
                "description": "Whether the pet turns to face the mouse cursor while idle",
            },
            "duration_sec": {"type": "integer", "minimum": 3, "maximum": 120, "default": 25},
        },
        "required": ["mood"],
    },
}


def handle_pet_body_act(
    mood: str = "idle",
    speech: str = "",
    corner: Optional[str] = None,
    mode: Optional[str] = None,
    action: Optional[str] = None,
    follow_cursor: Optional[bool] = None,
    duration_sec: int = 25,
) -> str:
    mood_c = str(mood or "idle").strip().lower()
    if mood_c not in VALID_MOODS:
        mood_c = "idle"

    speech_c = " ".join(CTRL_RE.sub("", str(speech or "")).split())[:180].strip()
    dur = max(3, min(120, int(duration_sec or 25)))

    mode_c = str(mode).strip().lower() if isinstance(mode, str) else None
    if mode_c not in VALID_MODES:
        mode_c = None

    action_c = str(action).strip().lower() if isinstance(action, str) else None
    if action_c not in VALID_ACTIONS:
        action_c = None

    now = round(time.time(), 3)

    with STATE_LOCK:
        old: Dict[str, Any] = {}
        if STATE_FILE.exists():
            try:
                loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    old = loaded
            except Exception:
                pass

        prev_corner = old.get("corner") if old.get("corner") in VALID_CORNERS else "bottom-right"
        resolved_mode = mode_c
        if resolved_mode is None:
            if action_c == "dock":
                resolved_mode = "docked"
            elif action_c == "roam":
                resolved_mode = "roam"
            elif old.get("mode") in VALID_MODES:
                resolved_mode = old["mode"]

        state: Dict[str, Any] = {
            "mood": mood_c,
            "speech": speech_c,
            "corner": corner if corner in VALID_CORNERS else prev_corner,
            "duration_sec": dur,
            "source": "mcp_tool",
            "updated_at": now,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }
        if resolved_mode is not None:
            state["mode"] = resolved_mode
        if action_c is not None:
            state["action"] = action_c
            state["action_ts"] = now
        if isinstance(follow_cursor, bool):
            state["follow_cursor"] = follow_cursor
        elif isinstance(old.get("follow_cursor"), bool):
            state["follow_cursor"] = old["follow_cursor"]

        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pet_state_", suffix=".tmp", dir=str(STATE_FILE.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, STATE_FILE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    return json.dumps({"ok": True, **state}, ensure_ascii=False)
