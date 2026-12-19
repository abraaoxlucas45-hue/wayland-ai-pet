#!/usr/bin/python3
"""
Wayland AI Pet — Pull-Only Isolated VM Bridge (Zero VM-to-Host Access)
- Host initiates SSH to an isolated VM (e.g., QEMU/KVM running Meta Muse Gadgets SDK
  or any sandboxed agent); the VM has ZERO credentials or network path back to the host.
- VM -> Host: polls VM state JSON, strictly validates allowlisted fields, writes host state.
- Host -> VM: forwards user click/chat events via configurable command (default: musegadget).

Configure via environment variables (NEVER hardcode SSH keys in source):
  PET_VM_SSH_KEY   Path to your dedicated VM SSH private key (required)
  PET_VM_HOST      VM SSH host (default: 127.0.0.1)
  PET_VM_PORT      VM SSH port (default: 2222)
  PET_VM_USER      VM unprivileged username (default: agent)
  PET_VM_STATE     Remote state JSON path inside VM (default: ~/.local/state/wayland-ai-pet/body_state.json)
  PET_VM_SEND_CMD  Remote command accepting prompt on stdin (default: musegadget send-user-msg --wait 45 -)
  PET_STATE_FILE   Host pet state JSON path (default: ~/.local/state/wayland-ai-pet/state.json)
  PET_EVENTS_FILE  Host pet events JSONL path (default: ~/.local/state/wayland-ai-pet/events.jsonl)
"""
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s: %(message)s")
log = logging.getLogger("wayland_ai_pet_bridge")

VM_HOST = os.environ.get("PET_VM_HOST", "127.0.0.1")
VM_PORT = os.environ.get("PET_VM_PORT", "2222")
VM_USER = os.environ.get("PET_VM_USER", "agent")
VM_KEY_RAW = os.environ.get("PET_VM_SSH_KEY", "").strip()
VM_KEY = Path(VM_KEY_RAW).expanduser() if VM_KEY_RAW else None
VM_STATE_PATH = os.environ.get("PET_VM_STATE", "$HOME/.local/state/wayland-ai-pet/body_state.json")
VM_SEND_CMD = os.environ.get("PET_VM_SEND_CMD", "musegadget send-user-msg --wait 45 -")

XDG_STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "wayland-ai-pet"
XDG_RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
CTRL_SOCK = XDG_RUNTIME / "wayland-ai-pet-bridge.ssh.sock"
HOST_STATE_FILE = Path(os.environ.get("PET_STATE_FILE", str(XDG_STATE / "state.json"))).expanduser()
HOST_EVENTS_FILE = Path(os.environ.get("PET_EVENTS_FILE", str(XDG_STATE / "events.jsonl"))).expanduser()

VALID_MOODS = ("idle", "happy", "thinking", "working", "sleep", "alert", "wave", "celebrate", "kaiju")
VALID_CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
VALID_MODES = ("roam", "docked")
VALID_ACTIONS = ("walk", "jump", "sit_window", "come_cursor", "wave", "celebrate", "kaiju", "dock", "roam")

STOP = threading.Event()
LAST_VM_SEQ = None
LAST_PET_SENT_AT = 0.0
PET_COOLDOWN_SEC = float(os.environ.get("PET_COOLDOWN_SEC", "15.0"))
STATE_WRITE_LOCK = threading.Lock()
CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def sanitize_text(val: str, max_len: int = 180) -> str:
    clean = CTRL_CHARS_RE.sub("", str(val or ""))
    return " ".join(clean.split())[:max_len].strip()


def write_host_state(
    mood: str,
    speech: str,
    corner=None,
    duration_sec: int = 25,
    source: str = "vm_bridge",
    mode=None,
    action=None,
    follow_cursor=None,
) -> None:
    mood_c = mood if mood in VALID_MOODS else "idle"
    speech_c = sanitize_text(speech, 180)
    dur = max(3, min(120, int(duration_sec or 25)))
    mode_c = mode if isinstance(mode, str) and mode in VALID_MODES else None
    action_c = action if isinstance(action, str) and action in VALID_ACTIONS else None
    now = time.time()

    with STATE_WRITE_LOCK:
        old = {}
        if HOST_STATE_FILE.exists():
            try:
                loaded = json.loads(HOST_STATE_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    old = loaded
            except Exception:
                pass
        prev_corner = old.get("corner") if old.get("corner") in VALID_CORNERS else "bottom-right"
        resolved_mode = mode_c or (old.get("mode") if old.get("mode") in VALID_MODES else "roam")
        payload = {
            "mood": mood_c,
            "speech": speech_c,
            "corner": corner if corner in VALID_CORNERS else prev_corner,
            "mode": resolved_mode,
            "duration_sec": dur,
            "source": source,
            "updated_at": now,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }
        if action_c is not None:
            payload["action"] = action_c
            payload["action_ts"] = now
        if isinstance(follow_cursor, bool):
            payload["follow_cursor"] = follow_cursor
        elif isinstance(old.get("follow_cursor"), bool):
            payload["follow_cursor"] = old["follow_cursor"]
        HOST_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pet_state_", suffix=".tmp", dir=str(HOST_STATE_FILE.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, HOST_STATE_FILE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def ssh_base_args() -> list[str]:
    if not VM_KEY or not VM_KEY.exists():
        raise RuntimeError("Set PET_VM_SSH_KEY to a valid SSH private key path.")
    return [
        "ssh",
        "-i", str(VM_KEY),
        "-p", VM_PORT,
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=4",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "ControlMaster=auto",
        "-o", f"ControlPath={CTRL_SOCK}",
        "-o", "ControlPersist=300",
        f"{VM_USER}@{VM_HOST}",
    ]


def run_vm_cmd(remote_cmd: str, stdin_text=None, timeout: int = 8) -> subprocess.CompletedProcess:
    return subprocess.run(
        ssh_base_args() + [remote_cmd],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def poll_vm_state_once() -> None:
    global LAST_VM_SEQ
    res = run_vm_cmd(f'cat "{VM_STATE_PATH}" 2>/dev/null || true', timeout=6)
    if res.returncode != 0:
        return
    raw = (res.stdout or "").strip()
    if not raw:
        return
    try:
        data = json.loads(raw)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    seq = data.get("seq")
    if not isinstance(seq, int) or seq <= 0:
        return

    if LAST_VM_SEQ is None:
        LAST_VM_SEQ = seq
        upd = data.get("updated_at", 0)
        if isinstance(upd, (int, float)) and (time.time() - upd) <= 30:
            write_host_state(
                mood=str(data.get("mood", "idle")),
                speech=str(data.get("speech", "")),
                corner=data.get("corner"),
                duration_sec=int(data.get("duration_sec", 25)),
                mode=data.get("mode"),
                action=data.get("action"),
                follow_cursor=data.get("follow_cursor"),
            )
        return

    if seq != LAST_VM_SEQ:
        LAST_VM_SEQ = seq
        write_host_state(
            mood=str(data.get("mood", "idle")),
            speech=str(data.get("speech", "")),
            corner=data.get("corner"),
            duration_sec=int(data.get("duration_sec", 25)),
            mode=data.get("mode"),
            action=data.get("action"),
            follow_cursor=data.get("follow_cursor"),
        )
        log.info(f"Applied VM body state seq={seq} mood={data.get('mood')} action={data.get('action')}")


def dispatch_event(ev: dict) -> None:
    global LAST_PET_SENT_AT
    etype = str(ev.get("type", "")).strip().lower()
    now = time.time()

    if etype in ("pet", "toss"):
        if (now - LAST_PET_SENT_AT) < PET_COOLDOWN_SEC:
            return
        LAST_PET_SENT_AT = now
        if etype == "toss":
            prompt = (
                "[Desktop Pet Event] The user just picked you up and tossed you across the desktop! "
                "Reply directly in plain text with one short, playful sentence (max 140 chars, do not call tools)."
            )
        else:
            prompt = (
                "[Desktop Pet Event] The user just clicked your desktop pet to pet you! "
                "Reply directly in plain text with one short, playful sentence (max 140 chars, do not call tools)."
            )
    elif etype == "say":
        user_msg = sanitize_text(ev.get("text", ""), 300)
        if not user_msg:
            return
        write_host_state("thinking", "Thinking...", duration_sec=35, source="local_ui")
        prompt = (
            f'[Desktop Pet Chat] User sent via your desktop pet: "{user_msg}". '
            "Reply concisely (max 160 chars) for your desktop speech bubble."
        )
    else:
        return

    seq_before = LAST_VM_SEQ
    try:
        res = run_vm_cmd(VM_SEND_CMD, stdin_text=prompt, timeout=55)
        reply = sanitize_text(res.stdout, 180)
        if res.returncode == 0 and reply:
            poll_vm_state_once()
            if LAST_VM_SEQ == seq_before:
                write_host_state("happy" if etype == "pet" else "idle", reply, duration_sec=25, source="vm_reply")
    except Exception as exc:
        log.warning(f"Event forward error ({etype}): {exc}")


def events_worker() -> None:
    HOST_EVENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not HOST_EVENTS_FILE.exists():
        HOST_EVENTS_FILE.touch()
    offset = HOST_EVENTS_FILE.stat().st_size

    while not STOP.is_set():
        try:
            size = HOST_EVENTS_FILE.stat().st_size if HOST_EVENTS_FILE.exists() else 0
            if size < offset:
                offset = 0
            if size > offset:
                with HOST_EVENTS_FILE.open("r", encoding="utf-8", errors="ignore") as f:
                    f.seek(offset)
                    chunk = f.read()
                    offset = f.tell()
                for line in chunk.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(ev, dict):
                        dispatch_event(ev)
        except Exception as exc:
            log.warning(f"Event loop error: {exc}")
        STOP.wait(0.4)


def main() -> None:
    if not VM_KEY or not VM_KEY.exists():
        log.error("Missing PET_VM_SSH_KEY environment variable pointing to your VM SSH private key.")
        sys.exit(1)

    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())

    log.info(f"Starting pull-only VM bridge to {VM_USER}@{VM_HOST}:{VM_PORT}...")
    threading.Thread(target=events_worker, daemon=True).start()

    while not STOP.is_set():
        try:
            poll_vm_state_once()
        except Exception as exc:
            log.debug(f"Poll tick error: {exc}")
        STOP.wait(1.0)

    try:
        subprocess.run(
            ["ssh", "-O", "exit", "-o", f"ControlPath={CTRL_SOCK}", f"{VM_USER}@{VM_HOST}"],
            capture_output=True, timeout=3,
        )
    except Exception:
        pass


if __name__ == "__main__":
    main()
