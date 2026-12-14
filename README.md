# 🦖 Wayland AI Pet — Native Hyprland / wlroots Desktop Companion for AI Agents

![Wayland AI Pet Demo Sprites](assets/preview.png)

A lightweight, native **Wayland desktop pet** built with **Python + GTK4 + `gtk4-layer-shell`** — inspired by VPet, engineered specifically for **Hyprland / Sway / wlroots** compositors, and designed to be controlled safely by **AI agents** via **MCP (Model Context Protocol)**, local CLI, or an **isolated VM bridge** (such as Meta Muse Gadgets SDK).

---

## ✨ Features

- **Native Wayland Layer Shell (`gtk4-layer-shell`):** Floats cleanly above windows with zero tiling interference, true alpha transparency, `KeyboardMode.NONE` (never steals keyboard focus), and ~25 MB RAM footprint.
- **6 Expressive States + Smooth Animation:** `idle`, `happy`, `thinking`, `working`, `sleep`, and `alert` with ~24fps breathing bob, elastic bounce on interaction/mood changes, and automatic sleep after 10 minutes of inactivity.
- **Neon Translucent Speech Bubble:** Collapsible `Gtk.Revealer` speech bubble with automatic expiration timer.
- **Interactive Desktop Controls:**
  - **Left-click:** Pet your companion (immediate bounce + reaction + forwards event to your AI bridge).
  - **Right-click:** Context menu to move between 4 screen corners, test moods, open a quick chat dialog (`💬 Talk to AI Pet...`), toggle sleep, or quit.
- **Defense-in-Depth AI Control (Zero Shell Exposure):**
  - **MCP Tool (`src/mcp_tool_example.py`):** Strict allowlist validation (`mood`, `corner`, sanitized `speech <= 180 chars`) writing an atomic JSON state file — your AI agent gets a live desktop body with zero host shell access.
  - **Pull-Only Isolated VM Bridge (`src/vm_bridge.py` + `src/vm_body_cli.py`):** Host initiates SSH to an isolated QEMU/KVM VM (e.g. running `musegadget`); the VM has **zero credentials or network path back to the host**.

---

## 📦 Dependencies (Arch Linux)

```bash
sudo pacman -S --needed gtk4 gtk4-layer-shell python-gobject python-cairo
```

---

## 🚀 Quick Start

```bash
git clone https://github.com/abraaoxlucas45-hue/wayland-ai-pet.git
cd wayland-ai-pet
chmod +x install.sh
./install.sh
```

Run it directly or enable the user service:

```bash
wayland-ai-pet &
pet-ctl --mood happy --speech "Hello from Hyprland! ✨" --corner bottom-right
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

## 🧠 Connecting Your AI Agent

### Option A — Local CLI / Scripts / Cron
```bash
pet-ctl --mood working --speech "Compiling release build..." --duration 40
pet-ctl --mood alert --speech "Build finished!" --corner top-right
```

### Option B — MCP Server (`src/mcp_tool_example.py`)
Register `PET_BODY_TOOL_DEF` (`pet_body_act`) and `handle_pet_body_act` in your MCP server. Point `PET_STATE_FILE` to `~/.local/state/wayland-ai-pet/state.json`.

### Option C — Isolated VM Bridge (`src/vm_bridge.py` — e.g., Meta Muse Gadgets)
1. Copy `src/vm_body_cli.py` inside your isolated VM as `~/bin/body` (`chmod +x`).
2. On your host, configure `PET_VM_SSH_KEY`, `PET_VM_HOST`, `PET_VM_PORT`, and `PET_VM_USER` (see `systemd/wayland-ai-pet-bridge.service`).
3. Start `wayland-ai-pet-bridge`:
   - **VM → Host (< 1s):** Any `body happy "Hello!"` run by your agent inside the VM updates the Wayland pet on your desktop.
   - **Host → VM:** Clicking/petting or chatting via the pet forwards the event to your agent via `PET_VM_SEND_CMD` (default: `musegadget send-user-msg --wait 45 -`).

---

## 🎨 Customizing Sprites
Drop your own transparent PNGs (`idle.png`, `happy.png`, `thinking.png`, `working.png`, `sleep.png`, `alert.png`) into `~/.local/share/wayland-ai-pet/sprites/` or set `PET_SPRITES_DIR=/path/to/sprites` and `PET_NAME="YourPet"`. Sprites hot-reload automatically!

---

## ☕ Support

If you find this project useful, consider supporting my work on **Ko-fi**:

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/abraaolucas)

---

## 📄 Dual License

- **Source code, scripts & systemd units (`src/`, `systemd/`, `install.sh`):** Licensed under the **MIT License**.
- **Demo character sprites & artwork (`sprites/`, `assets/`):** Licensed under **Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0)** — free to share and remix with attribution, **non-commercial use only**.

See [LICENSE](LICENSE) for full details.
