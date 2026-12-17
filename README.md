# 🦖 Wayland AI Pet — Native Hyprland / wlroots Living Desktop Companion for AI Agents

![Wayland AI Pet v2.0 Sprites](assets/preview.png)

A lightweight, native **Wayland living desktop pet** built with **Python + GTK4 + `gtk4-layer-shell` + Cairo + Hyprland IPC** — inspired by VPet/Shimeji, engineered specifically for **Hyprland / Sway / wlroots** compositors, and designed to be controlled safely by **AI agents** via **MCP (Model Context Protocol)**, local CLI, or an **isolated VM bridge** (such as Meta Muse Gadgets SDK).

---

## 🚀 What's New in v2.0.0 — Living Desktop Engine

- **Free Screen Roaming Without Click-Blocking:** Moves across your entire monitor using dynamic `LEFT + BOTTOM` `gtk4-layer-shell` margins on a compact pet-sized window — **no fullscreen transparent overlay** and zero stolen clicks or keyboard focus (`KeyboardMode.NONE`). Switch anytime between **`roam`** (free patrol) and **`docked`** (classic 4-corner anchor) via `--mode`, context menu, CLI, or MCP.
- **Hyprland Window Perching & Fullscreen Auto-Hide:** Connects directly to Hyprland's async event socket (`.socket2.sock`) and JSON command socket (`.socket.sock`):
  - Leaps onto and perches along the top edges of active or visible windows (`sit.png`), walking along window borders and dropping smoothly with gravity if a perched window closes or moves.
  - **Auto-hides during fullscreen apps/games** and pauses its render loop until you exit fullscreen.
- **Real Physics, Drag & Gravity Toss:** Pick up your companion (`grab.png`), drag it anywhere across the desktop via Hyprland's global cursor position, snap it gently onto a window edge, or toss it across the screen with velocity tracking, soft wall bounces, real gravity, and squash-and-stretch landings.
- **11 Built-in Hot-Reloadable Sprites:**
  - **6 Expressive Moods:** `idle.png`, `happy.png`, `thinking.png`, `working.png`, `sleep.png`, `alert.png`
  - **5 Living Desktop Actions (new in v2.0):** `walk_1.png`, `walk_2.png`, `jump.png`, `sit.png`, `grab.png` (plus optional `fall.png` and `wave.png` with automatic sprite fallbacks)
- **Lightweight Particle FX & Cursor Awareness:** Floating hearts on pet, neon footstep dust while patrolling/landing, action sparks, and optional low-rate cursor tracking (`follow_cursor`) so your companion turns to face your pointer while idle.
- **Ultra-Low CPU Architecture:**
  - **Pre-scaled `cairo.ImageSurface` caching** (converts `GdkPixbuf` once per sprite/scale instead of every frame).
  - **Adaptive frame rate:** ~30 FPS during movement/physics/particles, ~10 FPS during calm idle breathing, ~4 FPS while sleeping, and 0 FPS while hidden for fullscreen.
- **Optional Linux Thermal Awareness:** Gently watches `/sys/class/thermal/thermal_zone*/temp` and pops an alert if CPU temperatures exceed `PET_THERMAL_ALERT_C` (default `85°C`; set `PET_THERMAL_ALERT_C=0` to disable).
- **Defense-in-Depth AI Control (Zero Shell Exposure):**
  - **MCP Tool v2 (`src/mcp_tool_example.py`):** Strict allowlist validation (`mood`, `mode`, `action`, `follow_cursor`, `corner`, sanitized `speech <= 180 chars`) writing an atomic JSON state file — your AI agent gets a living desktop body with zero host shell access.
  - **Pull-Only Isolated VM Bridge (`src/vm_bridge.py` + `src/vm_body_cli.py`):** Host initiates SSH to an isolated QEMU/KVM VM (e.g. running `musegadget`); the VM has **zero credentials or network path back to the host**.

---

## 📦 Dependencies (Arch Linux)

```bash
sudo pacman -S --needed gtk4 gtk4-layer-shell python-gobject python-cairo
```

---

## ⚡ Quick Start

```bash
git clone https://github.com/abraaoxlucas45-hue/wayland-ai-pet.git
cd wayland-ai-pet
chmod +x install.sh
./install.sh
```

Run it directly (defaults to `--mode roam`, or pass `--mode docked`):

```bash
wayland-ai-pet &
pet-ctl --mood happy --speech "Hello from Hyprland v2.0! ✨" --action jump
```

Enable autostart as a `systemd --user` service:

```bash
systemctl --user enable --now wayland-ai-pet.service
```

### Hyprland Layer Rule (Recommended)
Disable compositor blur behind the transparent overlay so the sprite silhouette stays razor-sharp:

```lua
-- Hyprland 0.57+ Lua (hyprland.lua)
hl.layer_rule({ name = "wayland-ai-pet", match = { namespace = "wayland-ai-pet" }, blur = false })
```

```ini
# Classic hyprland.conf
layerrule = no_blur on, match:namespace wayland-ai-pet
```

---

## 🖱️ Desktop Interactions

- **Left-click (tap):** Pet your companion (happy bounce + heart particles + speech bubble + emits `pet` event to `events.jsonl`).
- **Left-click & drag:** Pick up your companion (`grab.png`), drop it softly onto a window's top edge to perch, or toss it with gravity physics (emits `toss` event on landing).
- **Right-click:** Context menu v2 to toggle **Free Roam / Docked** mode, **Perch on Active Window**, toggle **Follow Cursor**, trigger **Quick Actions** (`Patrol Walk`, `Jump`, `Perch on Window`, `Come to Cursor`, `Wave`), move corners, test moods, open the quick chat dialog (`💬 Chat with ...`), toggle sleep, or quit.

---

## 🧠 Connecting Your AI Agent

### Option A — Local CLI (`pet-ctl`) / Scripts / Cron

```bash
# Mood + speech bubble
pet-ctl --mood working --speech "Compiling release build..." --duration 40

# v2.0 living desktop actions
pet-ctl --action sit_window --speech "Supervising this terminal! 👀"
pet-ctl --action come_cursor
pet-ctl --action walk
pet-ctl --action wave --mood happy --speech "Build finished!"

# Switch modes or cursor tracking
pet-ctl --mode docked --corner bottom-right
pet-ctl --mode roam --follow-cursor on
pet-ctl --show
```

#### Atomic State JSON v2 Schema (`~/.local/state/wayland-ai-pet/state.json`)

```json
{
  "mood": "happy",
  "speech": "All tests passed! ✨",
  "corner": "bottom-right",
  "mode": "roam",
  "action": "jump",
  "action_ts": 1765935600.123,
  "follow_cursor": true,
  "duration_sec": 25,
  "updated_at": 1765935600.123
}
```

- **`mood`:** `idle` | `happy` | `thinking` | `working` | `sleep` | `alert`
- **`mode`:** `roam` | `docked`
- **`action`:** `walk` | `jump` | `sit_window` | `come_cursor` | `wave` | `dock` | `roam` (deduplicated via `action_ts`)
- **`follow_cursor`:** `true` | `false`

### Option B — MCP Server (`src/mcp_tool_example.py`)
Register `PET_BODY_TOOL_DEF` (`pet_body_act`) and `handle_pet_body_act` in your MCP server. It validates `mood`, `mode`, `action`, `follow_cursor`, `corner`, `duration_sec`, and sanitized `speech` (<= 180 chars), writing atomically to `PET_STATE_FILE` (default `~/.local/state/wayland-ai-pet/state.json`).

### Option C — Isolated VM Bridge (`src/vm_bridge.py` — e.g., Meta Muse Gadgets)
1. Copy `src/vm_body_cli.py` inside your isolated VM as `~/bin/body` (`chmod +x`).
2. On your host, configure `PET_VM_SSH_KEY`, `PET_VM_HOST`, `PET_VM_PORT`, and `PET_VM_USER` (see `systemd/wayland-ai-pet-bridge.service`).
3. Start `wayland-ai-pet-bridge`:
   - **VM → Host (< 1s):** Any `body happy "Hello!"` run by your agent inside the VM updates the Wayland pet on your desktop.
   - **Host → VM:** Clicking/petting or chatting via the pet forwards the event to your agent via `PET_VM_SEND_CMD` (default: `musegadget send-user-msg --wait 45 -`).

---

## 🎨 Customizing Sprites & Environment Variables

Drop your own transparent PNGs into `~/.local/share/wayland-ai-pet/sprites/` (or point `PET_SPRITES_DIR` to any folder). Sprites hot-reload automatically when files change!

- **Core moods:** `idle.png`, `happy.png`, `thinking.png`, `working.png`, `sleep.png`, `alert.png`
- **Action sprites:** `walk_1.png`, `walk_2.png`, `jump.png`, `sit.png`, `grab.png` *(optional: `fall.png`, `wave.png` — missing action sprites fall back cleanly)*

| Environment Variable | Default | Purpose |
| :--- | :--- | :--- |
| `PET_NAME` | `Annabell` | Speech bubble header & dialog name |
| `PET_SPRITES_DIR` | `./sprites` or `$XDG_DATA_HOME/wayland-ai-pet/sprites` | Custom sprite directory |
| `PET_STATE_FILE` | `$XDG_STATE_HOME/wayland-ai-pet/state.json` | Atomic state JSON path |
| `PET_EVENTS_FILE` | `$XDG_STATE_HOME/wayland-ai-pet/events.jsonl` | Outbound desktop interaction log |
| `PET_THERMAL_ALERT_C` | `85` | Linux `/sys/class/thermal` alert threshold in °C (`0` disables) |

---

## ☕ Support

If you find this project useful, consider supporting my work on **Ko-fi**:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/abraaolucas)

---

## 📄 Dual License

- **Source code, scripts & systemd units (`src/`, `systemd/`, `install.sh`):** Licensed under the **MIT License**.
- **Demo character sprites & artwork (`sprites/`, `assets/`):** Licensed under **Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0)** — free to share and remix with attribution, **non-commercial use only**.

See [LICENSE](LICENSE) for full details.
