#!/usr/bin/python3
"""Sticky Notes: desktop notes that float above (or below) your other windows.

Header buttons, next to minimise / maximise / close:
  +       new note                                   Ctrl+N
  pin     keep this note on top, on or off           Ctrl+T
  up      float one level higher                     Ctrl+Up
  down    float one level lower                      Ctrl+Down
          levels: Behind other windows < Normal < On top
  menu    float level, every workspace, colour, opacity,
          text size, start at login, delete note

A note set behind other windows comes to the front while you use it (picked
from the dock, Alt+Tab, or clicked) and goes back behind when you switch to
another window. Sent behind while in use, it drops behind your windows at once
and the dock or a click on it still brings it back.

Notes save as you type, to ~/.local/share/sticky-notes/notes.json.
The x button only closes a note: menu > Show all notes (or opening Sticky Notes
when no note is open) brings every note back. A note closed while empty is
thrown away.
"""

import ctypes
import ctypes.util
import json
import os
import signal
import sys
import uuid

# GNOME on Wayland gives apps no way to keep their own window on top. Under
# XWayland, GNOME honours the standard X11 above / below / sticky hints, so
# this app always runs on the X11 backend.
os.environ["GDK_BACKEND"] = "x11"

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk, Pango  # noqa: E402,F401  (GdkX11 adds get_xid)

APP_ID = "io.github.binary_amigo.StickyNotes"
LEGACY_APP_ID = "io.github.stickynotes.StickyNotes"  # used before 1.0
SCRIPT = os.path.abspath(__file__)
# Inside a Flatpak, GLib's user dirs point into ~/.var/app/<APP_ID>/, so notes live there.
IN_FLATPAK = os.path.exists("/.flatpak-info")
DATA_DIR = os.environ.get("STICKY_NOTES_DIR") or os.path.join(GLib.get_user_data_dir(), "sticky-notes")
DATA_FILE = os.path.join(DATA_DIR, "notes.json")
AUTOSTART_DIR = os.path.join(GLib.get_user_config_dir(), "autostart")
AUTOSTART_FILE = os.path.join(AUTOSTART_DIR, APP_ID + ".desktop")
LEGACY_AUTOSTART_FILE = os.path.join(AUTOSTART_DIR, LEGACY_APP_ID + ".desktop")
# A Flatpak cannot see the host's autostart folder: the Background portal writes the
# entry there, and this file remembers whether we asked it to.
FLATPAK_AUTOSTART_FLAG = os.path.join(GLib.get_user_config_dir(), "sticky-notes", "autostart")

LEVELS = ("below", "normal", "above")  # lowest first
LEVEL_NAMES = {"above": "On top", "normal": "Normal", "below": "Behind other windows"}
LEVEL_MARKS = {"above": "⬆", "normal": "•", "below": "⬇"}

# name: (note, header bar, text)
COLOURS = {
    "yellow": ("#fff7b0", "#fde96e", "#2d2a1e"),
    "green": ("#dcf5c4", "#bfe89b", "#1f2a17"),
    "blue": ("#d8ebff", "#b4d6fb", "#17222d"),
    "pink": ("#ffdcea", "#fbbcd4", "#2d1a22"),
    "purple": ("#e9e0ff", "#d2c2fb", "#221a2d"),
    "charcoal": ("#2f3238", "#24272c", "#e9e9e9"),
}
OPACITIES = (100, 90, 80, 70, 60, 50, 40)
FONT_MIN, FONT_MAX, FONT_DEFAULT = 8, 32, 12

DEFAULTS = {
    "text": "",
    "x": None,
    "y": None,
    "w": 320,
    "h": 280,
    "level": "above",
    "all_workspaces": True,
    "colour": "yellow",
    "opacity": 100,
    "font": FONT_DEFAULT,
}

ACCELS = {
    "win.new-note": ["<Control>n"],
    "win.pin": ["<Control>t"],
    "win.level-up": ["<Control>Up"],
    "win.level-down": ["<Control>Down"],
    "win.font-bigger": ["<Control>plus", "<Control>equal", "<Control>KP_Add"],
    "win.font-smaller": ["<Control>minus", "<Control>KP_Subtract"],
    "win.font-reset": ["<Control>0"],
}

BASE_CSS = """
window.sticky-note headerbar {
    min-height: 34px; padding: 0 4px;
    border: none; box-shadow: none; background-image: none;
}
window.sticky-note headerbar button {
    min-height: 24px; min-width: 24px; padding: 2px 6px;
    background: none; border-color: transparent; box-shadow: none;
}
window.sticky-note headerbar button:hover { background-color: alpha(currentColor, 0.12); }
window.sticky-note headerbar button:checked,
window.sticky-note headerbar button:active { background-color: alpha(currentColor, 0.24); }
window.sticky-note headerbar button:disabled { opacity: 0.35; }
window.sticky-note scrolledwindow,
window.sticky-note textview { background: transparent; }
window.sticky-note textview text selection { background-color: alpha(currentColor, 0.25); }
window.sticky-note .note-status { font-size: 0.8em; opacity: 0.6; padding: 2px 10px 5px; }
"""


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def clean_note(raw):
    """A note with every field present and valid, whatever was stored."""
    note = dict(DEFAULTS)
    note.update({k: v for k, v in raw.items() if k in DEFAULTS})
    note_id = str(raw.get("id", ""))
    # The id ends up in a CSS selector, so it must be plain letters and digits.
    note["id"] = note_id if note_id.isalnum() and note_id.isascii() else uuid.uuid4().hex[:8]
    note["text"] = str(note["text"] or "")
    note["x"], note["y"] = _int_or_none(note["x"]), _int_or_none(note["y"])
    note["w"] = max(_int_or_none(note["w"]) or DEFAULTS["w"], 120)
    note["h"] = max(_int_or_none(note["h"]) or DEFAULTS["h"], 80)
    if note["level"] not in LEVELS:
        note["level"] = DEFAULTS["level"]
    note["all_workspaces"] = bool(note["all_workspaces"])
    if note["colour"] not in COLOURS:
        note["colour"] = DEFAULTS["colour"]
    opacity = _int_or_none(note["opacity"]) or 100
    note["opacity"] = min(OPACITIES, key=lambda o: abs(o - opacity))
    note["font"] = min(max(_int_or_none(note["font"]) or FONT_DEFAULT, FONT_MIN), FONT_MAX)
    return note


class Store:
    """The notes, kept in one JSON file and written shortly after each change."""

    def __init__(self):
        self.notes = self._load()
        self._timer = 0

    def _load(self):
        try:
            with open(DATA_FILE, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as err:
            backup = DATA_FILE + ".broken"
            print(f"sticky-notes: cannot read {DATA_FILE} ({err}); moving it to {backup}", file=sys.stderr)
            try:
                os.replace(DATA_FILE, backup)
            except OSError:
                pass
            return []
        notes = raw.get("notes", []) if isinstance(raw, dict) else []
        return [clean_note(n) for n in notes if isinstance(n, dict)]

    def save_soon(self, write_now=False):
        """Save for good within 0.4 s. With write_now, also write the file at
        once, so typing survives even if the app is killed in that time."""
        if write_now:
            self._write(durable=False)
        if not self._timer:
            self._timer = GLib.timeout_add(400, self._save_from_timer)

    def _save_from_timer(self):
        self._timer = 0
        self.save()
        return False

    def save(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._write(durable=True)

    def _write(self, durable):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "notes": self.notes}, f, indent=2, ensure_ascii=False)
            if durable:
                # On the disk itself, not just in memory, so a sudden power
                # cut keeps what was typed.
                f.flush()
                os.fsync(f.fileno())
        # Replacing the whole file means it is always either the old or the
        # new version, never half written.
        os.replace(tmp, DATA_FILE)
        if durable:
            folder = os.open(DATA_DIR, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(folder)  # make the rename itself permanent
            finally:
                os.close(folder)


class WindowManagerState:
    """Which of above / below / sticky the window manager gave a window.

    GDK 3 stops tracking the above and below hints once a window is shown, so
    this reads _NET_WM_STATE straight from the X server, over its own
    connection. Only ever pass it the id of one of our own live windows: an X
    error on that connection would end the program.
    """

    XA_ATOM = 4

    def __init__(self):
        self.lib = None
        name = ctypes.util.find_library("X11")
        if not name:
            return
        lib = ctypes.CDLL(name)
        ulong_p = ctypes.POINTER(ctypes.c_ulong)
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int,
            ctypes.c_ulong, ulong_p, ctypes.POINTER(ctypes.c_int), ulong_p, ulong_p, ctypes.POINTER(ulong_p),
        ]
        lib.XFree.argtypes = [ctypes.c_void_p]
        self.display = lib.XOpenDisplay(None)
        if not self.display:
            return
        self.lib = lib
        self.net_wm_state = lib.XInternAtom(self.display, b"_NET_WM_STATE", False)
        self.names = {
            lib.XInternAtom(self.display, b"_NET_WM_STATE_" + flag.upper().encode(), False): flag
            for flag in ("above", "below", "sticky", "focused")
        }

    def read(self, xid):
        """A set drawn from {'above', 'below', 'sticky', 'focused'}, or None if it cannot tell."""
        if self.lib is None:
            return None
        kind, fmt = ctypes.c_ulong(), ctypes.c_int()
        count, left = ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ulong)()
        status = self.lib.XGetWindowProperty(
            self.display, xid, self.net_wm_state, 0, 64, False, self.XA_ATOM,
            ctypes.byref(kind), ctypes.byref(fmt), ctypes.byref(count), ctypes.byref(left), ctypes.byref(data),
        )
        if status != 0:
            return None
        try:
            if fmt.value != 32:  # no state at all yet
                return set()
            return {self.names[data[i]] for i in range(count.value) if data[i] in self.names}
        finally:
            if data:
                self.lib.XFree(data)


def make_button(icon, fallback, tooltip, action, toggle=False):
    button = (Gtk.ToggleButton if toggle else Gtk.Button)(action_name=action, tooltip_text=tooltip)
    if Gtk.IconTheme.get_default().has_icon(icon):
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
    else:
        button.set_label(fallback)
    button.set_focus_on_click(False)  # keep the cursor in the note
    return button


class NoteWindow(Gtk.ApplicationWindow):
    def __init__(self, app, note):
        super().__init__(application=app)
        self.app = app
        self.note = note
        # True while a "behind" note is kept out of the bottom layer because it
        # is in use; it goes back there when another window is used.
        self.lifted = False
        # Whether GNOME last reported this window as the one in use.
        self.wm_focused = False
        app.windows[note["id"]] = self

        self.set_name(f"note-{note['id']}")
        self.get_style_context().add_class("sticky-note")
        self.set_icon_name(APP_ID)
        self.set_default_size(note["w"], note["h"])
        if note["x"] is not None and note["y"] is not None:
            self.move(note["x"], note["y"])

        self._add_actions()
        self.set_titlebar(self._header())

        self.buffer = Gtk.TextBuffer()
        self.buffer.set_text(note["text"])
        self.buffer.connect("changed", self.on_text_changed)
        self.view = Gtk.TextView(
            buffer=self.buffer,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=12,
            right_margin=12,
            top_margin=8,
            bottom_margin=8,
        )
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.add(self.view)
        self.status = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.status.get_style_context().add_class("note-status")
        self.status.set_tooltip_text("Float level: Ctrl+Up / Ctrl+Down. Keep on top: Ctrl+T.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(scroller, True, True, 0)
        box.pack_start(self.status, False, False, 0)
        self.add(box)

        self.add_events(Gdk.EventMask.PROPERTY_CHANGE_MASK)
        self.connect("configure-event", self.on_configure)
        self.connect("property-notify-event", self.on_property_change)
        self.connect("delete-event", self.on_close)
        self.connect("destroy", self.on_destroy)

        self.set_level(note["level"])
        self.set_all_workspaces(note["all_workspaces"])
        self.update_title()
        self.show_all()
        Gtk.Widget.set_opacity(self, note["opacity"] / 100)
        self.view.grab_focus()

    # ---- building -------------------------------------------------------

    def _add_actions(self):
        def add(name, callback, state=None, param=None):
            if state is None:
                action = Gio.SimpleAction.new(name, param)
                action.connect("activate", callback)
            else:
                action = Gio.SimpleAction.new_stateful(name, param, state)
                action.connect("change-state", callback)
            self.add_action(action)
            return action

        text = GLib.VariantType.new("s")
        add("new-note", lambda *_: self.app.new_note(beside=self))
        self.pin_action = add(
            "pin", lambda _a, v: self.set_level("above" if v.get_boolean() else "normal"), GLib.Variant.new_boolean(False)
        )
        self.level_action = add(
            "level", lambda _a, v: self.set_level(v.get_string()), GLib.Variant.new_string("normal"), text
        )
        self.up_action = add("level-up", lambda *_: self.step_level(+1))
        self.down_action = add("level-down", lambda *_: self.step_level(-1))
        self.workspaces_action = add(
            "all-workspaces", lambda _a, v: self.set_all_workspaces(v.get_boolean()), GLib.Variant.new_boolean(False)
        )
        self.colour_action = add(
            "colour", lambda _a, v: self.set_colour(v.get_string()), GLib.Variant.new_string(self.note["colour"]), text
        )
        self.opacity_action = add(
            "opacity",
            lambda _a, v: self.set_note_opacity(int(v.get_string())),
            GLib.Variant.new_string(str(self.note["opacity"])),
            text,
        )
        add("font-bigger", lambda *_: self.set_font(self.note["font"] + 1))
        add("font-smaller", lambda *_: self.set_font(self.note["font"] - 1))
        add("font-reset", lambda *_: self.set_font(FONT_DEFAULT))
        add("delete", lambda *_: self.confirm_delete())

    def _header(self):
        bar = Gtk.HeaderBar(show_close_button=True)
        # No title in the bar, to leave room for the buttons. The window title
        # (the note's first line) still names the note in Alt+Tab and the dock.
        bar.set_custom_title(Gtk.Box())
        bar.pack_start(make_button("list-add-symbolic", "+", "New note (Ctrl+N)", "win.new-note"))
        bar.pack_start(make_button("view-pin-symbolic", "\U0001f4cc", "Keep on top (Ctrl+T)", "win.pin", toggle=True))
        updown = Gtk.Box()
        updown.get_style_context().add_class("linked")
        updown.add(make_button("go-up-symbolic", "▲", "Float higher (Ctrl+Up)", "win.level-up"))
        updown.add(make_button("go-down-symbolic", "▼", "Float lower (Ctrl+Down)", "win.level-down"))
        bar.pack_start(updown)

        menu_button = Gtk.MenuButton(menu_model=self._menu(), use_popover=False, tooltip_text="More options")
        child = menu_button.get_child()
        if child is not None:
            menu_button.remove(child)
        menu_button.add(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu_button.set_focus_on_click(False)
        bar.pack_end(menu_button)
        return bar

    def _menu(self):
        # A real menu rather than a popover: a GTK3 popover cannot reach past
        # the edge of its window, and a note is small.
        menu = Gio.Menu()

        levels = Gio.Menu()
        for level in reversed(LEVELS):
            levels.append(LEVEL_NAMES[level], f"win.level::{level}")
        menu.append_section("Float level", levels)

        where = Gio.Menu()
        where.append("Show on every workspace", "win.all-workspaces")
        menu.append_section(None, where)

        look = Gio.Menu()
        colours = Gio.Menu()
        for name in COLOURS:
            colours.append(name.title(), f"win.colour::{name}")
        look.append_submenu("Colour", colours)
        opacity = Gio.Menu()
        for pct in OPACITIES:
            opacity.append(f"{pct}%", f"win.opacity::{pct}")
        look.append_submenu("Opacity", opacity)
        size = Gio.Menu()
        size.append("Bigger", "win.font-bigger")
        size.append("Smaller", "win.font-smaller")
        size.append("Default size", "win.font-reset")
        look.append_submenu("Text size", size)
        menu.append_section(None, look)

        more = Gio.Menu()
        more.append("New note", "win.new-note")
        more.append("Show all notes", "app.show-all")
        more.append("Start when I log in", "app.autostart")
        menu.append_section(None, more)

        danger = Gio.Menu()
        danger.append("Delete note…", "win.delete")
        menu.append_section(None, danger)
        return menu

    # ---- changing the note -----------------------------------------------

    def set_level(self, level):
        if level not in LEVELS:
            return
        self.lifted = False  # an explicit choice ends any temporary lift
        self.note["level"] = level
        # Drop the hint no longer wanted before adding the new one, so the
        # window is never asked to be above and below at once.
        if level != "above":
            self.set_keep_above(False)
        if level != "below":
            self.set_keep_below(False)
        if level == "above":
            self.set_keep_above(True)
        if level == "below":
            gdk_window = self.get_window()
            if gdk_window is not None and self.wm_focused:
                # In use: drop behind the other windows now, but stay out of
                # the bottom layer until another window is used. GNOME raises a
                # window picked from the dock only within its layer, so from
                # the bottom layer the dock could not bring it back.
                self.lifted = True
                gdk_window.lower()
            else:
                self.set_keep_below(True)
        self.changed()

    def step_level(self, step):
        index = LEVELS.index(self.note["level"]) + step
        if 0 <= index < len(LEVELS):
            self.set_level(LEVELS[index])

    def set_all_workspaces(self, on):
        self.note["all_workspaces"] = on
        if on:
            self.stick()
        else:
            self.unstick()
        self.changed()

    def set_colour(self, name):
        if name in COLOURS:
            self.note["colour"] = name
            self.app.refresh_css()
            self.changed()

    def set_note_opacity(self, pct):
        if pct in OPACITIES:
            self.note["opacity"] = pct
            Gtk.Widget.set_opacity(self, pct / 100)
            self.changed()

    def set_font(self, size):
        self.note["font"] = min(max(size, FONT_MIN), FONT_MAX)
        self.app.refresh_css()
        self.changed()

    def changed(self):
        self.sync()
        self.app.store.save_soon()

    def sync(self):
        """Make buttons, menu ticks and the status line match the note."""
        note = self.note
        self.pin_action.set_state(GLib.Variant.new_boolean(note["level"] == "above"))
        self.level_action.set_state(GLib.Variant.new_string(note["level"]))
        self.up_action.set_enabled(note["level"] != "above")
        self.down_action.set_enabled(note["level"] != "below")
        self.workspaces_action.set_state(GLib.Variant.new_boolean(note["all_workspaces"]))
        self.colour_action.set_state(GLib.Variant.new_string(note["colour"]))
        self.opacity_action.set_state(GLib.Variant.new_string(str(note["opacity"])))
        parts = [f"{LEVEL_MARKS[note['level']]} {LEVEL_NAMES[note['level']]}"]
        if note["all_workspaces"]:
            parts.append("every workspace")
        if note["opacity"] < 100:
            parts.append(f"{note['opacity']}% opaque")
        self.status.set_text(" · ".join(parts))

    def update_title(self):
        lines = [line.strip() for line in self.note["text"].splitlines() if line.strip()]
        self.set_title(lines[0][:40] if lines else "Sticky note")

    def confirm_delete(self):
        if not self.note["text"].strip():
            self.delete_note()
            return
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="Delete this note?",
        )
        dialog.format_secondary_text("Its text cannot be brought back.")
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Delete", Gtk.ResponseType.ACCEPT)
        dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT).get_style_context().add_class("destructive-action")
        dialog.connect("response", self.on_delete_response)
        dialog.show()

    def on_delete_response(self, dialog, response):
        dialog.destroy()
        if response == Gtk.ResponseType.ACCEPT:
            self.delete_note()

    def delete_note(self):
        self.app.forget(self.note)
        self.app.store.save()
        self.destroy()

    # ---- signals ----------------------------------------------------------

    def on_text_changed(self, buffer):
        self.note["text"] = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        self.update_title()
        self.app.store.save_soon(write_now=True)

    def on_configure(self, _window, _event):
        if not self.is_maximized():
            x, y = self.get_position()
            w, h = self.get_size()
            note = self.note
            if (note["x"], note["y"], note["w"], note["h"]) != (x, y, w, h):
                note.update(x=x, y=y, w=w, h=h)
                self.app.store.save_soon()
        return False

    def on_property_change(self, _window, event):
        # Follow what the window manager actually did, which also covers
        # "Always on Top" chosen from the title bar's right-click menu.
        if event.atom.name() != "_NET_WM_STATE":
            return False
        flags = self.app.wm_state.read(self.get_window().get_xid())
        if flags is None:
            return False
        level = "above" if "above" in flags else "below" if "below" in flags else "normal"
        if self.lifted:
            # In front for now on purpose: still a "behind" note, unless the
            # window menu has just put it on top.
            if level == "above":
                self.lifted = False
            else:
                level = "below"
        workspaces = "sticky" in flags
        if (level, workspaces) != (self.note["level"], self.note["all_workspaces"]):
            self.note["level"], self.note["all_workspaces"] = level, workspaces
            self.changed()

        # GNOME raises a window picked from the dock or Alt+Tab only within its
        # layer, so a "behind" note would get the focus yet stay hidden. Lift
        # it out of that layer while it is in use, and put it back once another
        # window is. GNOME's focus flag is used rather than GTK's is-active,
        # which also goes off while the note's own menu or dialog is open.
        # Act only when the flag changes: every other state change (adding
        # BELOW, say) arrives with it still set.
        focused = "focused" in flags
        if focused != self.wm_focused:
            self.wm_focused = focused
            if focused and self.note["level"] == "below" and not self.lifted:
                self.lifted = True
                self.set_keep_below(False)
                self.get_window().raise_()
            elif not focused and self.lifted:
                self.lifted = False
                if self.note["level"] == "below":
                    self.set_keep_below(True)
        return False

    def on_close(self, *_):
        if not self.note["text"].strip():
            self.app.forget(self.note)
        self.app.store.save()
        return False

    def on_destroy(self, _window):
        if self.app.windows.get(self.note["id"]) is self:
            del self.app.windows[self.note["id"]]


class StickyNotes(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option(
            "new-note", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Open a new empty note", None
        )
        self.store = None
        self.wm_state = None
        self.windows = {}
        self.css = Gtk.CssProvider()

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.store = Store()
        self.wm_state = WindowManagerState()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.refresh_css()
        if IN_FLATPAK:
            autostart_on = os.path.exists(FLATPAK_AUTOSTART_FLAG)
        else:
            if os.path.exists(LEGACY_AUTOSTART_FILE):  # carry the setting over to the new app ID
                try:
                    write_autostart_file()
                    os.remove(LEGACY_AUTOSTART_FILE)
                except OSError as err:
                    print(f"sticky-notes: cannot move start at login entry: {err}", file=sys.stderr)
            autostart_on = os.path.exists(AUTOSTART_FILE)
        autostart = Gio.SimpleAction.new_stateful("autostart", None, GLib.Variant.new_boolean(autostart_on))
        autostart.connect("change-state", self.on_autostart)
        self.add_action(autostart)
        show_all = Gio.SimpleAction.new("show-all", None)
        show_all.connect("activate", lambda *_: self.activate())  # reopens closed notes too
        self.add_action(show_all)
        for action, keys in ACCELS.items():
            self.set_accels_for_action(action, keys)
        try:
            gi.require_version("GLibUnix", "2.0")
            from gi.repository import GLibUnix

            add_signal = GLibUnix.signal_add
        except (ImportError, ValueError):  # GLib older than 2.80
            add_signal = GLib.unix_signal_add
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            add_signal(GLib.PRIORITY_DEFAULT, sig, self.on_signal)

    def do_command_line(self, command_line):
        if command_line.get_options_dict().contains("new-note"):
            self.new_note()
        else:
            self.activate()
        return 0

    def do_activate(self):
        if not self.store.notes:
            self.new_note()
            return
        for note in self.store.notes:
            (self.windows.get(note["id"]) or NoteWindow(self, note)).present()

    def do_shutdown(self):
        if self.store is not None:
            self.store.save()
        Gtk.Application.do_shutdown(self)

    def on_signal(self):
        self.quit()
        return GLib.SOURCE_REMOVE

    def new_note(self, beside=None):
        note = clean_note({})
        if beside is not None:
            for key in ("level", "all_workspaces", "colour", "opacity", "font", "w", "h"):
                note[key] = beside.note[key]
            x, y = beside.get_position()
            note["x"], note["y"] = x + 40, y + 40
        self.store.notes.append(note)
        self.refresh_css()
        self.store.save_soon()
        NoteWindow(self, note).present()

    def forget(self, note):
        if note in self.store.notes:
            self.store.notes.remove(note)
            self.refresh_css()

    def refresh_css(self):
        css = [BASE_CSS]
        for note in self.store.notes:
            note_bg, bar_bg, fg = COLOURS[note["colour"]]
            w = f"window#note-{note['id']}"
            css.append(
                f"{w}, {w} textview text {{ background-color: {note_bg}; color: {fg}; }}\n"
                # The desktop theme's caret, selection and scrollbar colours suit
                # its own background (a dark theme draws a white caret), not the
                # note's, so take them from the note's text colour.
                f"{w} textview text {{ caret-color: {fg}; -gtk-secondary-caret-color: {fg}; }}\n"
                f"{w} textview text selection {{ background-color: alpha({fg}, 0.22); color: {fg}; }}\n"
                f"{w} scrollbar slider {{ background-color: alpha({fg}, 0.35); border-color: transparent; }}\n"
                f"{w} textview {{ font-size: {note['font']}pt; }}\n"
                f"{w} headerbar, {w} headerbar:backdrop {{ background: {bar_bg}; color: {fg}; }}\n"
                f"{w} headerbar button, {w} headerbar button:backdrop, {w} .note-status {{ color: {fg}; }}\n"
            )
        self.css.load_from_data("".join(css).encode())

    def on_autostart(self, action, value):
        if IN_FLATPAK:
            self.request_autostart(action, value)
            return
        try:
            if value.get_boolean():
                write_autostart_file()
            elif os.path.exists(AUTOSTART_FILE):
                os.remove(AUTOSTART_FILE)
        except OSError as err:
            print(f"sticky-notes: cannot change start at login: {err}", file=sys.stderr)
            return
        action.set_state(value)

    def request_autostart(self, action, value):
        """Ask the XDG Background portal to add or remove our login entry."""
        enable = value.get_boolean()
        bus = self.get_dbus_connection()
        token = "sticky_notes_" + uuid.uuid4().hex
        sender = bus.get_unique_name()[1:].replace(".", "_")
        request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        subscription = None

        def finish(ok):
            if not ok:
                return
            try:
                if enable:
                    os.makedirs(os.path.dirname(FLATPAK_AUTOSTART_FLAG), exist_ok=True)
                    open(FLATPAK_AUTOSTART_FLAG, "w").close()
                elif os.path.exists(FLATPAK_AUTOSTART_FLAG):
                    os.remove(FLATPAK_AUTOSTART_FLAG)
            except OSError as err:
                print(f"sticky-notes: cannot save start at login: {err}", file=sys.stderr)
            action.set_state(value)

        def on_response(conn, _sender, _path, _iface, _signal, params):
            conn.signal_unsubscribe(subscription)
            response, results = params.unpack()
            ok = response == 0 and (not enable or results.get("autostart", False))
            if not ok:
                print("sticky-notes: start at login was not allowed", file=sys.stderr)
            finish(ok)

        def on_called(conn, result):
            try:
                conn.call_finish(result)
            except GLib.Error as err:
                conn.signal_unsubscribe(subscription)
                print(f"sticky-notes: cannot change start at login: {err.message}", file=sys.stderr)
                finish(False)

        # Subscribe before calling, so a fast reply is not missed.
        subscription = bus.signal_subscribe(
            "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
            request_path, None, Gio.DBusSignalFlags.NONE, on_response,
        )
        parent = ""
        window = self.get_active_window()
        if window is not None and window.get_window() is not None:
            parent = f"x11:{window.get_window().get_xid():x}"
        options = {
            "handle_token": GLib.Variant("s", token),
            "reason": GLib.Variant("s", "Open your sticky notes when you log in"),
            "autostart": GLib.Variant("b", enable),
            "commandline": GLib.Variant("as", ["sticky-notes"]),
        }
        bus.call(
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Background", "RequestBackground",
            GLib.Variant("(sa{sv})", (parent, options)), None,
            Gio.DBusCallFlags.NONE, -1, None, on_called,
        )


def write_autostart_file():
    os.makedirs(AUTOSTART_DIR, exist_ok=True)
    with open(AUTOSTART_FILE, "w", encoding="utf-8") as f:
        f.write(
            "[Desktop Entry]\nType=Application\nName=Sticky Notes\n"
            f'Exec="{SCRIPT}"\nIcon={APP_ID}\nX-GNOME-Autostart-enabled=true\n'
        )


def main():
    GLib.set_prgname("sticky-notes")
    Gdk.set_program_class("StickyNotes")
    return StickyNotes().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
