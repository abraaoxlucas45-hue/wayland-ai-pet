#!/usr/bin/env python3
"""VM-side CLI for AI agents (e.g., Meta Muse Gadgets) to control Wayland AI Pet."""
import argparse
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

DEFAULT_STATE = Path(os.environ.get("PET_VM_STATE", str(Path.home() / ".local/state/wayland-ai-pet/body_state.json")))
VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert", "wave", "celebrate", "kaiju")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
VALID_MODES = ("roam", "docked")
VALID_ACTIONS = ("walk", "jump", "sit_window", "come_cursor", "wave", "celebrate", "kaiju", "dock", "roam")


def load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"seq": 0, "mood": "idle", "speech": "", "corner": "bottom-right", "duration_sec": 20}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".body_state_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main() -> None:
    p = argparse.ArgumentParser(description="Control your Wayland AI Pet body from inside an isolated VM.")
    p.add_argument("mood", nargs="?", default=None, choices=VALID_MOODS + ("status",))
    p.add_argument("speech", nargs="?", default=None)
    p.add_argument("--mood", dest="mood_opt", choices=VALID_MOODS)
    p.add_argument("--speech", dest="speech_opt")
    p.add_argument("--clear-speech", action="store_true")
    p.add_argument("--corner", choices=VALID_CORNERS)
    p.add_argument("--mode", choices=VALID_MODES)
    p.add_argument("--action", choices=VALID_ACTIONS)
    p.add_argument("--follow-cursor", choices=("on", "off"))
    p.add_argument("--duration", type=int, default=25)
    p.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    args = p.parse_args()

    cur = load_state(args.state_file)
    if args.mood == "status" or (
        args.mood is None and args.mood_opt is None and args.speech is None
        and args.speech_opt is None and args.corner is None and args.mode is None
        and args.action is None and args.follow_cursor is None and not args.clear_speech
    ):
        print(json.dumps(cur, ensure_ascii=False, indent=2))
        return

    mood = args.mood_opt or (args.mood if args.mood in VALID_MOODS else cur.get("mood", "idle"))
    if args.action in ("wave", "celebrate", "kaiju") and args.mood is None and args.mood_opt is None:
        mood = args.action
    speech = "" if args.clear_speech else (args.speech_opt if args.speech_opt is not None else (args.speech or ""))
    speech = " ".join(str(speech).split())[:180]
    corner = args.corner or cur.get("corner", "bottom-right")
    dur = max(3, min(120, int(args.duration)))
    now = time.time()

    new_state = {
        "seq": int(cur.get("seq", 0)) + 1,
        "mood": mood,
        "speech": speech,
        "corner": corner,
        "duration_sec": dur,
        "source": "vm_body_cli",
        "updated_at": now,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    if args.mode is not None:
        new_state["mode"] = args.mode
    if args.action is not None:
        new_state["action"] = args.action
        new_state["action_ts"] = now
    if args.follow_cursor is not None:
        new_state["follow_cursor"] = (args.follow_cursor == "on")
    save_state(args.state_file, new_state)
    print(json.dumps({"ok": True, **new_state}, ensure_ascii=False))


if __name__ == "__main__":
    main()
