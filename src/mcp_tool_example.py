"""
Drop-in MCP (Model Context Protocol) tool handler for Wayland AI Pet.
Strictly validates allowlisted moods/corners and writes an atomic JSON state file —
giving an external AI agent visual control over its desktop avatar with ZERO shell access.
"""
import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

STATE_FILE = Path(os.environ.get("PET_STATE_FILE", str(Path.home() / ".local/state/wayland-ai-pet/state.json")))
STATE_LOCK = threading.Lock()
VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

PET_BODY_TOOL_DEF = {
    "name": "pet_body_act",
    "description": "Control the AI companion's Wayland desktop pet (pose/mood, speech bubble up to 180 chars, screen corner). Visual control only.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "mood": {"type": "string", "enum": list(VALID_MOODS)},
            "speech": {"type": "string", "description": "Optional short text (max 180 chars)"},
            "corner": {"type": "string", "enum": list(VALID_CORNERS)},
            "duration_sec": {"type": "integer", "minimum": 3, "maximum": 120, "default": 25},
        },
        "required": ["mood"],
    },
}


def handle_pet_body_act(mood: str = "idle", speech: str = "", corner=None, duration_sec: int = 25) -> str:
    mood_c = str(mood or "idle").strip().lower()
    if mood_c not in VALID_MOODS:
        mood_c = "idle"
    speech_c = " ".join(CTRL_RE.sub("", str(speech or "")).split())[:180].strip()
    dur = max(3, min(120, int(duration_sec or 25)))

    with STATE_LOCK:
        prev_corner = "bottom-right"
        if STATE_FILE.exists():
            try:
                old = json.loads(STATE_FILE.read_text(encoding="utf-8"))
                if old.get("corner") in VALID_CORNERS:
                    prev_corner = old["corner"]
            except Exception:
                pass
        state = {
            "mood": mood_c,
            "speech": speech_c,
            "corner": corner if corner in VALID_CORNERS else prev_corner,
            "duration_sec": dur,
            "source": "mcp_tool",
            "updated_at": time.time(),
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pet_state_", suffix=".tmp", dir=str(STATE_FILE.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(tmp, STATE_FILE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    return json.dumps({"ok": True, **state}, ensure_ascii=False)
