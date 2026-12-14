#!/usr/bin/python3
"""CLI helper to control Wayland AI Pet Desktop Pet via its JSON state file."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_STATE_FILE = Path(os.environ.get("PET_STATE_FILE", str(Path.home() / ".local/state/wayland-ai-pet/state.json")))
VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


def load_existing(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_path = tempfile.mkstemp(
        prefix=".annabell_state_",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pet-ctl",
        description="Send mood, speech, and corner updates to Wayland AI Pet Desktop Pet.",
    )
    parser.add_argument(
        "--mood",
        choices=VALID_MOODS,
        help="Set pet mood.",
    )
    parser.add_argument(
        "--speech",
        default=None,
        help='Speech bubble text (pass "" to clear).',
    )
    parser.add_argument(
        "--clear-speech",
        action="store_true",
        help="Clear the speech bubble.",
    )
    parser.add_argument(
        "--corner",
        choices=VALID_CORNERS,
        help="Move pet to a screen corner.",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Duration in seconds before returning to idle/clearing speech (default: 25).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"Target state JSON file (default: {DEFAULT_STATE_FILE}).",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="Print current state JSON and exit.",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    existing = load_existing(args.state_file)

    if args.show:
        if not existing:
            print(f"(no state file at {args.state_file})")
        else:
            print(json.dumps(existing, ensure_ascii=False, indent=2))
        return 0

    if (
        args.mood is None
        and args.speech is None
        and not args.clear_speech
        and args.corner is None
        and args.duration is None
    ):
        parser.print_help()
        return 1

    mood = args.mood if args.mood is not None else existing.get("mood", "idle")
    if mood not in VALID_MOODS:
        mood = "idle"

    corner = args.corner if args.corner is not None else existing.get("corner", "bottom-right")
    if corner not in VALID_CORNERS:
        corner = "bottom-right"

    if args.clear_speech:
        speech = ""
    elif args.speech is not None:
        speech = args.speech
    elif args.mood is not None:
        # When switching mood explicitly without --speech, default to empty speech
        speech = ""
    else:
        speech = existing.get("speech", "")

    duration_sec = args.duration if args.duration is not None else existing.get("duration_sec", 25)

    payload: Dict[str, Any] = {
        "mood": mood,
        "speech": speech,
        "corner": corner,
        "duration_sec": duration_sec,
        "updated_at": round(time.time(), 3),
    }

    atomic_write_json(args.state_file, payload)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
