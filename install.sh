#!/usr/bin/env bash
# install.sh — Install Wayland AI Pet into user-space (~/.local/bin & ~/.local/share)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/wayland-ai-pet"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

mkdir -p "$BIN_DIR" "$DATA_DIR/sprites" "$SYSTEMD_USER_DIR"

cp -f "$REPO_DIR/sprites/"*.png "$DATA_DIR/sprites/"
install -m 0755 "$REPO_DIR/src/wayland_ai_pet.py" "$BIN_DIR/wayland-ai-pet"
install -m 0755 "$REPO_DIR/src/pet_ctl.py" "$BIN_DIR/pet-ctl"
install -m 0755 "$REPO_DIR/src/vm_bridge.py" "$BIN_DIR/wayland-ai-pet-bridge"
cp -f "$REPO_DIR/systemd/wayland-ai-pet.service" "$SYSTEMD_USER_DIR/"

systemctl --user daemon-reload || true
echo "==> Installed! Test with: wayland-ai-pet"
echo "==> Send a test state:    pet-ctl --mood happy --speech 'Hello Wayland!'"
echo "==> Enable autostart:     systemctl --user enable --now wayland-ai-pet.service"
