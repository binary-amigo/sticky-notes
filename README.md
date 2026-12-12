# Sticky Notes

Desktop sticky notes for Ubuntu (GNOME) that can float above every other window, sit
behind them like a note on the desktop, or behave like a normal window.

![icon](sticky-notes.svg)

## Features

- **Float level per note:** On top, Normal, or Behind other windows. Change it with the
  pin button (on top on/off) or the ▲ / ▼ buttons.
- A note set **behind** other windows comes to the front while you use it (picked from the
  dock, Alt+Tab, or clicked) and goes back behind when you switch away.
- Several notes at once, each with its own level, colour, opacity, text size and position.
- Show a note on every workspace, or only one.
- Saves as you type. Text survives closing the note, logging out, a crash or a power cut.
- Optional start at login.

## Install

### Flatpak

Build and install locally (needs `flatpak-builder` and the Flathub remote):

```sh
flatpak-builder --user --install --install-deps-from=flathub --force-clean \
    build-dir io.github.binary_amigo.StickyNotes.yml
flatpak run io.github.binary_amigo.StickyNotes
```

The Flatpak keeps its notes in
`~/.var/app/io.github.binary_amigo.StickyNotes/data/sticky-notes/notes.json`. To bring over
notes from a script install, close Sticky Notes and copy
`~/.local/share/sticky-notes/notes.json` to that folder.

### From source

Needs Python 3 with GTK 3 bindings (already present on a standard Ubuntu desktop):

```sh
sudo apt install python3-gi gir1.2-gtk-3.0
```

Then:

```sh
git clone https://github.com/binary-amigo/sticky-notes.git
cd sticky-notes
./install.sh
```

This adds **Sticky Notes** to your app grid (for your user only, no sudo). Right-click its
dock icon for **New Note** and **Show All Notes**.

## Controls

| Button | Action | Shortcut |
|---|---|---|
| ＋ | New note | Ctrl+N |
| 📌 | Keep on top, on or off | Ctrl+T |
| ▲ / ▼ | Float one level higher / lower | Ctrl+↑ / Ctrl+↓ |
| ☰ | Float level, every workspace, colour, opacity, text size, show all notes, start at login, delete | |
| | Text bigger / smaller / default | Ctrl++ / Ctrl+- / Ctrl+0 |

The × button only closes a note; **☰ → Show all notes** brings it back. A note closed while
empty is discarded. **☰ → Delete note** removes one for good.

Notes are stored in `~/.local/share/sticky-notes/notes.json` (see above for the Flatpak).

## Why it runs on X11 (XWayland)

GNOME on Wayland gives apps no way to keep their own window above or below others. The app
therefore runs through XWayland, where GNOME honours the standard X11 "above", "below" and
"sticky" window hints. Nothing needs configuring: it sets this up itself.

## License

MIT. See [LICENSE](LICENSE).
