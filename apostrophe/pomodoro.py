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

"""fork change: a minimalist Pomodoro timer.

Self-contained and isolated from the markdown/font/preview code. ``PomodoroTimer``
is a small state machine (Focus → break → …) driven by a monotonic clock;
``PomodoroButton`` is the only always-present UI: a compact MM:SS display in the
header bar whose popover holds all controls. Phase changes are signalled by a
quiet desktop notification. The timer is ephemeral — it resets to idle on launch.
"""

import math
from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Gio, GLib, GObject, Gtk

from .settings import Settings

FOCUS = "focus"
SHORT_BREAK = "short-break"
LONG_BREAK = "long-break"

_PHASE_LABEL = {
    FOCUS: _("Focus"),
    SHORT_BREAK: _("Short break"),
    LONG_BREAK: _("Long break"),
}
_PHASE_MINUTES_KEY = {
    FOCUS: "pomodoro-focus-minutes",
    SHORT_BREAK: "pomodoro-short-break-minutes",
    LONG_BREAK: "pomodoro-long-break-minutes",
}


class PomodoroTimer(GObject.Object):
    """The Pomodoro state machine. One instance lives on the application."""

    __gtype_name__ = "PomodoroTimer"

    # MM:SS for the header display
    label = GObject.Property(type=str, default="25:00")
    # current phase id and its translated label
    phase = GObject.Property(type=str, default=FOCUS)
    phase_label = GObject.Property(type=str, default=_PHASE_LABEL[FOCUS])
    running = GObject.Property(type=bool, default=False)
    # focus sessions completed in the current cycle (for the session dots)
    completed = GObject.Property(type=int, default=0)

    def __init__(self, app):
        super().__init__()
        self._app = app
        self._settings = Settings.new()

        self._source_id = None
        self._end_time = 0          # monotonic microseconds, when running
        self._remaining = 0.0       # seconds, authoritative when paused/idle

        # ephemeral: always start idle on the focus phase
        self._set_phase(FOCUS, reset_cycle=True)

        self._settings.connect("changed", self._on_setting_changed)

    # --- public controls --------------------------------------------------
    def toggle(self):
        self.pause() if self.running else self.start()

    def start(self):
        if self.running:
            return
        if self._remaining <= 0:
            self._remaining = self._phase_duration()
        self._end_time = GLib.get_monotonic_time() + int(self._remaining * 1_000_000)
        self._source_id = GLib.timeout_add_seconds(1, self._tick)
        self.running = True
        self._render(self._remaining)

    def pause(self):
        if not self.running:
            return
        self._remaining = max(0.0, self._remaining_now())
        self._teardown_source()
        self.running = False
        self._render(self._remaining)

    def reset(self):
        """Restart the current phase from full."""
        self._remaining = self._phase_duration()
        if self.running:
            self._end_time = (GLib.get_monotonic_time()
                              + int(self._remaining * 1_000_000))
        self._render(self._remaining)

    def skip(self):
        """End the current phase immediately and advance (no notification)."""
        self._teardown_source()
        self.running = False
        self._advance(notify=False)

    # --- internals --------------------------------------------------------
    def _remaining_now(self):
        return (self._end_time - GLib.get_monotonic_time()) / 1_000_000

    def _phase_duration(self):
        return max(1, self._settings.get_int(_PHASE_MINUTES_KEY[self.phase])) * 60

    def _cycle_length(self):
        return max(1, self._settings.get_int("pomodoro-cycle-length"))

    def _teardown_source(self):
        if self._source_id is not None:
            GLib.source_remove(self._source_id)
            self._source_id = None

    def _tick(self):
        remaining = self._remaining_now()
        if remaining <= 0:
            # this source ends here; _advance may create a new one
            self._source_id = None
            self.running = False
            self._complete()
            return GLib.SOURCE_REMOVE
        self._render(remaining)
        return GLib.SOURCE_CONTINUE

    def _complete(self):
        self._notify_phase_done()
        self._maybe_play_sound()
        self._advance(notify=False)

    def _advance(self, notify):
        current = self.phase
        if current == FOCUS:
            self.completed += 1
            nxt = LONG_BREAK if self.completed >= self._cycle_length() else SHORT_BREAK
        else:
            if current == LONG_BREAK:
                self.completed = 0
            nxt = FOCUS

        self._set_phase(nxt)
        if self._settings.get_boolean("pomodoro-auto-start-next"):
            self.start()
        else:
            self._render(self._remaining)

    def _set_phase(self, phase, reset_cycle=False):
        if reset_cycle:
            self.completed = 0
        self.phase = phase
        self.phase_label = _PHASE_LABEL[phase]
        self._remaining = self._phase_duration()
        self._end_time = 0
        self._render(self._remaining)

    def _render(self, remaining):
        secs = max(0, math.ceil(remaining))
        self.label = "%d:%02d" % (secs // 60, secs % 60)

    # --- notifications / sound -------------------------------------------
    def _notify_phase_done(self):
        if not self._settings.get_boolean("pomodoro-notifications"):
            return
        # self.phase is still the phase that just finished
        if self.phase == FOCUS:
            body = _("Focus done — time for a break")
        else:
            body = _("Break over — back to it")
        notification = Gio.Notification.new(_("Pomodoro"))
        notification.set_body(body)
        # withdraw the previous one so they don't stack
        self._app.withdraw_notification("pomodoro")
        self._app.send_notification("pomodoro", notification)

    def _maybe_play_sound(self):
        if not self._settings.get_boolean("pomodoro-sound"):
            return
        # Minimal, dependency-free audible cue. A gentler bundled chime could be
        # played here via Gtk.MediaFile if desired later.
        try:
            window = self._app.get_active_window()
            if window is not None and window.get_surface() is not None:
                window.get_surface().beep()
        except Exception:
            pass

    def _on_setting_changed(self, settings, key):
        if not key.startswith("pomodoro-"):
            return
        if key == "pomodoro-enabled" and not settings.get_boolean(key):
            self.pause()
            return
        # when idle, reflect duration / cycle edits immediately
        if not self.running and (key in _PHASE_MINUTES_KEY.values()
                                 or key == "pomodoro-cycle-length"):
            self._remaining = self._phase_duration()
            self._render(self._remaining)
            self.notify("completed")  # refresh dot count


class PomodoroButton(Gtk.MenuButton):
    """Compact header-bar countdown; all controls live in its popover.

    Note: the header bar auto-hides in focus/fullscreen mode, so this hides with
    it by design — the end-of-phase notification covers that case. If a floating
    overlay is ever wanted, it could attach to the editor overlay here.
    """

    __gtype_name__ = "PomodoroButton"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.timer = Gio.Application.get_default().pomodoro
        self.settings = Settings.new()

        self.add_css_class("flat")
        self.set_tooltip_text(_("Pomodoro Timer"))

        # header display: a subtle timer icon + the live MM:SS, nothing more
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.append(Gtk.Image.new_from_icon_name("alarm-symbolic"))
        self._time_label = Gtk.Label()
        box.append(self._time_label)
        self.set_child(box)

        self.set_popover(self._build_popover())

        self.timer.bind_property("label", self._time_label, "label",
                                 GObject.BindingFlags.SYNC_CREATE)
        # hide the whole widget when the feature is disabled
        self.settings.bind("pomodoro-enabled", self, "visible",
                           Gio.SettingsBindFlags.GET)

        for signal in ("notify::phase-label", "notify::running",
                       "notify::completed"):
            self.timer.connect(signal, self._sync)
        self.settings.connect("changed::pomodoro-cycle-length", self._sync)
        self._sync()

    def _build_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self._phase_label = Gtk.Label()
        self._phase_label.add_css_class("heading")
        box.append(self._phase_label)

        self._dots_label = Gtk.Label()
        self._dots_label.add_css_class("dim-label")
        box.append(self._dots_label)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        controls.set_homogeneous(True)
        self._toggle_button = Gtk.Button()
        self._toggle_button.add_css_class("suggested-action")
        self._toggle_button.connect("clicked", lambda *_: self.timer.toggle())
        reset_button = Gtk.Button(label=_("Reset"))
        reset_button.connect("clicked", lambda *_: self.timer.reset())
        skip_button = Gtk.Button(label=_("Skip"))
        skip_button.connect("clicked", lambda *_: self.timer.skip())
        controls.append(self._toggle_button)
        controls.append(reset_button)
        controls.append(skip_button)
        box.append(controls)

        popover.set_child(box)
        return popover

    def _sync(self, *args):
        self._phase_label.set_label(self.timer.phase_label)
        self._toggle_button.set_label(
            _("Pause") if self.timer.running else _("Start"))
        cycle = max(1, self.settings.get_int("pomodoro-cycle-length"))
        done = min(self.timer.completed, cycle)
        self._dots_label.set_label("●" * done + "○" * (cycle - done))
