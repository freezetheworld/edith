#!/usr/bin/env bash
# Start Sanctuary Notch at login and add an app-menu entry. Undo: rm ~/.config/autostart/sanctuary-notch.desktop
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
ENTRY="[Desktop Entry]
Type=Application
Name=Sanctuary Notch
Comment=Dynamic-island style agent + media widget
Exec=$DIR/notch.py
Icon=audio-x-generic
Terminal=false
X-GNOME-Autostart-Delay=3"
mkdir -p ~/.config/autostart ~/.local/share/applications
echo "$ENTRY" > ~/.config/autostart/sanctuary-notch.desktop
echo "$ENTRY" > ~/.local/share/applications/sanctuary-notch.desktop
echo "Installed. It will start at next login (run $DIR/notch.py now to start it)."
echo "Hotkey: Cinnamon Settings > Keyboard > Shortcuts > Custom, command: $DIR/notch.py --toggle"
