# Copyright (C) 2024, Apostrophe personal fork
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License version 3, as published
# by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranties of
# MERCHANTABILITY, SATISFACTORY QUALITY, or FITNESS FOR A PARTICULAR
# PURPOSE.  See the GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program.  If not, see <http://www.gnu.org/licenses/>.
# END LICENSE

"""fork change: minimalist ambient background sounds.

A single shared GStreamer playbin (looping) feeds four logical playlists
(instrument / nature / uploaded / break). Only one source ever plays — starting
one replaces whatever was playing. Three flat header-bar icon buttons drive the
first three; the Pomodoro break phase takes the player over with break music.

Isolated from the rendering/font/bionic code; it only *reads* the Pomodoro
phase-change signal.
"""

import logging
import os
import random
from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Gst', '1.0')
from gi.repository import Gio, GLib, GObject, Gst, Gtk

from apostrophe import config
from apostrophe.pomodoro import FOCUS, SHORT_BREAK, LONG_BREAK
from .settings import Settings

logger = logging.getLogger('apostrophe')

INSTRUMENT = "instrument"
NATURE = "nature"
UPLOADED = "uploaded"

_AUDIO_EXTS = (".wav", ".ogg", ".oga", ".mp3", ".flac", ".m4a", ".opus")


def _bundled_dir(name):
    return os.path.join(config.PKGDATA_DIR, "sounds", name)


def break_music_path():
    return os.path.join(config.PKGDATA_DIR, "sounds", "break-music.mp3")


def uploads_dir():
    """Writable folder for the user's own tracks (persists across restarts)."""
    path = os.path.join(GLib.get_user_data_dir(), "apostrophe", "uploaded-sounds")
    os.makedirs(path, exist_ok=True)
    return path


def _scan(folder):
    if not folder or not os.path.isdir(folder):
        return []
    return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                  if f.lower().endswith(_AUDIO_EXTS))


class BackgroundSounds(GObject.Object):
    """The shared audio controller. One instance lives on the application."""

    __gtype_name__ = "BackgroundSounds"

    # active source id ("" when nothing plays) and whether a Pomodoro break owns
    # the player. The header buttons bind their style/sensitivity to these.
    active = GObject.Property(type=str, default="")
    in_break = GObject.Property(type=bool, default=False)

    def __init__(self, app):
        super().__init__()
        self._app = app
        self._settings = Settings.new()

        # fork change: the GNOME runtime ships no GTK media backend
        # (gtk-4.0/.../media is absent), so Gtk.MediaFile silently no-ops. We use
        # one shared GStreamer playbin instead — same single-player design: only
        # one source plays, starting another replaces it. Looping is done by
        # seeking to 0 on EOS.
        Gst.init(None)
        self._player = (Gst.ElementFactory.make("playbin3", "apostrophe-bg")
                        or Gst.ElementFactory.make("playbin", "apostrophe-bg"))
        bus = self._player.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", self._on_eos)
        bus.connect("message::error", self._on_bus_error)

        self._index = {INSTRUMENT: 0, NATURE: 0, UPLOADED: 0}
        self._prebreak = None

        self._settings.connect("changed::background-sounds-volume",
                               lambda *_: self._apply_volume())
        self._settings.connect("changed::background-sounds-enabled",
                               self._on_enabled_changed)

        self._paused_by_timer = False

        # Pomodoro break takeover + pause-with-timer (only when that feature is on)
        if getattr(app, "pomodoro", None) is not None:
            app.pomodoro.connect("notify::phase", self._on_phase)
            app.pomodoro.connect("notify::running", self._on_running)
            self._settings.connect("changed::pomodoro-enabled",
                                   self._on_pomodoro_enabled_changed)

    # --- playlists --------------------------------------------------------
    def folder(self, source):
        if source == UPLOADED:
            return uploads_dir()
        return _bundled_dir(source)

    def tracks(self, source):
        return _scan(self.folder(source))

    # --- low-level player -------------------------------------------------
    def _apply_volume(self):
        vol = self._settings.get_int("background-sounds-volume") / 100.0
        vol = max(0.0, min(1.0, vol))
        self._player.set_property("mute", vol == 0.0)
        self._player.set_property("volume", vol)

    def _play_path(self, path):
        self._paused_by_timer = False
        try:
            self._player.set_state(Gst.State.NULL)
            self._player.set_property("uri", Gst.filename_to_uri(path))
            self._apply_volume()
            self._player.set_state(Gst.State.PLAYING)
        except Exception as exc:  # never crash on a bad file
            logger.warning("background sound failed to play %s: %s", path, exc)
            self._stop()

    def _stop(self):
        self._paused_by_timer = False
        self._player.set_state(Gst.State.NULL)
        self.active = ""

    def _on_eos(self, _bus, _message):
        # loop: seek back to the start and keep playing
        self._player.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH, 0)

    def _on_bus_error(self, _bus, message):
        err, _debug = message.parse_error()
        logger.warning("background sound error: %s", err.message if err else "?")
        self._stop()

    def _enabled(self):
        return self._settings.get_boolean("background-sounds-enabled")

    # --- public per-icon controls ----------------------------------------
    def toggle(self, source):
        """Single-click: stop if this source is active, else start it random."""
        if self.in_break or not self._enabled():
            return
        if self.active == source:
            self._stop()
        else:
            self.start(source)

    def start(self, source):
        tracks = self.tracks(source)
        if not tracks:
            return  # empty folder -> harmless no-op
        index = random.randrange(len(tracks))
        self._index[source] = index
        self._play_path(tracks[index])
        self.active = source

    def next(self, source):
        """Double-click: advance to the next track (activating the source)."""
        if self.in_break or not self._enabled():
            return
        tracks = self.tracks(source)
        if not tracks:
            return
        if self.active == source:
            index = (self._index[source] + 1) % len(tracks)
        else:
            index = self._index.get(source, 0) % len(tracks)
        self._index[source] = index
        self._play_path(tracks[index])
        self.active = source

    # --- Pomodoro break takeover -----------------------------------------
    def _on_phase(self, *args):
        if not self._settings.get_boolean("pomodoro-enabled"):
            self._leave_break()
            return
        phase = self._app.pomodoro.phase
        if phase in (SHORT_BREAK, LONG_BREAK):
            self._enter_break()
        elif phase == FOCUS:
            self._leave_break()

    def _on_running(self, *args):
        # fork change: pausing the Pomodoro timer (in focus OR break) pauses the
        # audio too; resuming the timer resumes it. Only while the feature is on.
        if not self._settings.get_boolean("pomodoro-enabled"):
            return
        if self._app.pomodoro.running:
            if self._paused_by_timer:
                self._paused_by_timer = False
                if self.active or self.in_break:
                    self._player.set_state(Gst.State.PLAYING)
        elif self.active or self.in_break:
            self._player.set_state(Gst.State.PAUSED)
            self._paused_by_timer = True

    def _on_pomodoro_enabled_changed(self, settings, _key):
        if not settings.get_boolean("pomodoro-enabled"):
            self._leave_break()

    def _enter_break(self):
        if self.in_break:
            return
        # save what was playing so we can restore it after the break
        self._prebreak = (self.active, self._index.get(self.active, 0)) \
            if self.active else (None, 0)
        self.in_break = True
        self.active = ""             # no icon highlighted; buttons go inert
        self._play_path(break_music_path())   # break music plays unconditionally

    def _leave_break(self):
        if not self.in_break:
            return
        self.in_break = False
        source, index = self._prebreak or (None, 0)
        self._prebreak = None
        if source:
            self._index[source] = index
            tracks = self.tracks(source)
            if tracks:
                index = index % len(tracks)
                self._index[source] = index
                self._play_path(tracks[index])
                self.active = source
                return
        self._stop()

    # --- settings reactions / shutdown -----------------------------------
    def _on_enabled_changed(self, settings, _key):
        if not settings.get_boolean("background-sounds-enabled"):
            self._stop()

    def teardown(self):
        # called on app shutdown; do not persist playback
        try:
            self._player.set_state(Gst.State.NULL)
        finally:
            self._player = None


class BackgroundSoundButton(Gtk.Button):
    """Base for the three header-bar source buttons.

    Single click toggles the source (start random / stop); double click advances
    to the next track. The two are disambiguated with a GtkGestureClick + a
    pending timeout sized to the system double-click time, so a single click only
    fires if no second click arrives.
    """

    SOURCE = None
    ICON = None

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._controller = Gio.Application.get_default().background_sounds
        self._settings = Settings.new()
        self._pending = None
        self._vol_popover = None
        self._vol_scale = None

        self.set_icon_name(self.ICON)
        self.add_css_class("flat")
        self.add_css_class("circular")
        self.add_css_class("background-sound-button")

        gesture = Gtk.GestureClick.new()
        gesture.set_button(1)
        # Run in the CAPTURE phase so we see the click before GtkButton's own
        # gesture claims the press (which would cancel a bubble-phase gesture and
        # swallow our single/double detection).
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("released", self._on_released)
        self.add_controller(gesture)

        self._settings.bind("background-sounds-enabled", self, "visible",
                           Gio.SettingsBindFlags.GET)
        self._controller.connect("notify::active", self._sync)
        self._controller.connect("notify::in-break", self._sync)
        self._sync()

    def _cancel_pending(self):
        if self._pending is not None:
            GLib.source_remove(self._pending)
            self._pending = None

    def _on_released(self, _gesture, n_press, _x, _y):
        # 1 click = toggle, 2 = next, 3 = volume popover. Both the single and the
        # double action are deferred by the double-click time so a third click can
        # supersede them (see the disambiguation note in the class docstring).
        interval = Gtk.Settings.get_default().get_property("gtk-double-click-time")
        self._cancel_pending()
        if n_press == 1:
            self._pending = GLib.timeout_add(interval, self._do_single)
        elif n_press == 2:
            self._pending = GLib.timeout_add(interval, self._do_next)
        else:  # triple (or more): show the volume bar
            self._show_volume()

    def _do_single(self):
        self._pending = None
        self._controller.toggle(self.SOURCE)
        return GLib.SOURCE_REMOVE

    def _do_next(self):
        self._pending = None
        self._controller.next(self.SOURCE)
        return GLib.SOURCE_REMOVE

    def _show_volume(self):
        # fork change: triple-click pops a small volume slider for the (global)
        # background-sounds volume; changes apply live via the controller.
        if self._vol_popover is None:
            self._vol_popover = Gtk.Popover()
            self._vol_popover.set_parent(self)
            scale = Gtk.Scale.new_with_range(
                Gtk.Orientation.HORIZONTAL, 0, 100, 5)
            scale.set_size_request(160, -1)
            scale.set_draw_value(True)
            scale.connect("value-changed", lambda s: self._settings.set_int(
                "background-sounds-volume", int(s.get_value())))
            self._vol_scale = scale
            self._vol_popover.set_child(scale)
        self._vol_scale.set_value(
            self._settings.get_int("background-sounds-volume"))
        self._vol_popover.popup()

    def _sync(self, *args):
        # during a break the buttons are inert; break music owns the player
        self.set_sensitive(not self._controller.in_break)
        if self._controller.in_break:
            self._cancel_pending()
        active = (self._controller.active == self.SOURCE
                  and not self._controller.in_break)
        if active:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")


class InstrumentButton(BackgroundSoundButton):
    __gtype_name__ = "InstrumentButton"
    SOURCE = INSTRUMENT
    ICON = "piano-symbolic"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_tooltip_text(_("Instrument Sounds"))


class NatureButton(BackgroundSoundButton):
    __gtype_name__ = "NatureButton"
    SOURCE = NATURE
    ICON = "tree-symbolic"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_tooltip_text(_("Nature Sounds"))


class UploadedButton(BackgroundSoundButton):
    __gtype_name__ = "UploadedButton"
    SOURCE = UPLOADED
    ICON = "heart-symbolic"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_tooltip_text(_("Your Music"))
