#!/usr/bin/env bash
# Adds Sticky Notes to the app grid for the current user (no sudo needed).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
app_id=io.github.binary_amigo.StickyNotes
legacy_id=io.github.stickynotes.StickyNotes
apps="$HOME/.local/share/applications"
icons="$HOME/.local/share/icons/hicolor/scalable/apps"

chmod +x "$here/sticky_notes.py"
install -Dm644 "$here/sticky-notes.svg" "$icons/$app_id.svg"
# Entries from before the app ID changed.
rm -f "$apps/$legacy_id.desktop" "$icons/sticky-notes.svg"
mkdir -p "$apps"
cat > "$apps/$app_id.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Sticky Notes
Comment=Notes that float above (or below) your other windows
Exec="$here/sticky_notes.py"
Icon=$app_id
Terminal=false
Categories=Utility;
Keywords=note;notes;sticky;memo;post-it;
StartupWMClass=StickyNotes
Actions=new-note;show-all;

[Desktop Action new-note]
Name=New Note
Exec="$here/sticky_notes.py" --new-note

[Desktop Action show-all]
Name=Show All Notes
Exec="$here/sticky_notes.py"
EOF

update-desktop-database "$apps" 2>/dev/null || true
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
echo "Installed. Find \"Sticky Notes\" in your app grid, or run: $here/sticky_notes.py"
