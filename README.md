# 🦖 Wayland AI Pet — Native Hyprland / wlroots Living Desktop Companion for AI Agents

![Wayland AI Pet v2.1 Sprites](assets/preview.png)

A lightweight, native **Wayland living desktop pet** built with **Python + GTK4 + `gtk4-layer-shell` + Cairo + Hyprland IPC** — inspired by VPet/Shimeji, engineered specifically for **Hyprland / Sway / wlroots** compositors, and designed to be controlled safely by **AI agents** via **MCP (Model Context Protocol)**, local CLI, or an **isolated VM bridge** (such as Meta Muse Gadgets SDK).

---

## 🚀 What's New in v2.1.0 — Level 15 Armor & Expressive Presence

- **Level 15 Obsidian-Neon Sprite Upgrade (14 Built-in Hot-Reloadable Sprites):**
  - **9 Expressive Moods:** `idle.png`, `happy.png`, `thinking.png`, `working.png`, `sleep.png`, `alert.png`, plus **3 new v2.1 poses**: **`wave.png`** (friendly greeting), **`celebrate.png`** (victory hop & sparkles), and **`kaiju.png`** 🦖 (mini-kaiju form with neon magenta aura & stomp shake!).
  - **5 Living Desktop Physics Actions:** `walk_1.png`, `walk_2.png`, `jump.png`, `sit.png`, `grab.png`.
- **Smooth Walk-to-Corner (Zero Teleport in Roam Mode):** Requesting a corner change while in `roam` mode smoothly walks your companion across the screen (or jumps to a nearby window ledge) instead of teleporting.
- **Contextual DPMS Sleep & Wake-Up Greeting:** Automatically curls up to sleep when your Hyprland display powers off (`dpmsStatus: false`) or after shorter night inactivity (5 min between 23:30–06:30), then greets you with a cheerful **`wave`** when your monitor wakes back up.
- **Upgraded Pull-Only VM Bridge & CLI (`v2.1`):** `src/vm_bridge.py` and `src/vm_body_cli.py` now forward all 9 moods, 9 actions, `mode` (`roam`/`docked`), `follow_cursor`, and `pet`/`toss` events with zero VM-to-host privileges.
- **Core Living Desktop Engine (from v2.0):**
  - **Free Screen Roaming Without Click-Blocking:** Dynamic `LEFT + BOTTOM` `gtk4-layer-shell` margins — no fullscreen overlay, zero stolen clicks or focus.
  - **Hyprland Window Perching & Fullscreen Auto-Hide:** Native `.socket2.sock` + `.socket.sock` IPC to sit on top of open windows and auto-hide during fullscreen games/videos.
  - **Real Physics, Drag & Gravity Toss:** Pick up (`grab.png`), toss with gravity & squash-and-stretch landing, neon particle FX, and cursor awareness (`follow_cursor`).
  - **Ultra-Low CPU Architecture:** Pre-scaled `cairo.ImageSurface` cache + adaptive **30 / 10 / 4 / 0 FPS** loop.
- **Optional Linux Thermal Awareness:** Gently watches `/sys/class/thermal/thermal_zone*/temp` and pops an alert if CPU temperatures exceed `PET_THERMAL_ALERT_C` (default `85°C`; set `PET_THERMAL_ALERT_C=0` to disable).
- **Defense-in-Depth AI Control (Zero Shell Exposure):**
  - **MCP Tool v2.1 (`src/mcp_tool_example.py`):** Strict allowlist validation (`mood`, `mode`, `action`, `follow_cursor`, `corner`, sanitized `speech <= 180 chars`) writing an atomic JSON state file — your AI agent gets a living desktop body with zero host shell access.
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
