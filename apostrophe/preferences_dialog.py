# Copyright (C) 2022, Manuel Genovés <manuel.genoves@gmail.com>
#               2019, Wolf Vollprecht <w.vollprecht@gmail.com>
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

"""this dialog adjusts values in gsettings
"""
import webbrowser

import gi

from apostrophe import helpers

gi.require_version('Gtk', '4.0')
import logging

from gi.repository import Adw, Gio, GLib, GObject, Gtk

logger = logging.getLogger('apostrophe')

from gettext import gettext as _

import os
import shutil

from apostrophe.preview_security import PreviewSecurity
from apostrophe.settings import Settings
from apostrophe.fonts import LATIN_FONTS, CJK_FONTS
from apostrophe.background_sounds import uploads_dir, _AUDIO_EXTS


class InputFormat(GObject.Object):
    __gtype_name__ = "InputFormat"

    name = GObject.Property(type=str)
    format = GObject.Property(type=str)
    help = GObject.Property(type=str)

    def __init__(self, name, format, help, **kwargs):
        super().__init__(**kwargs)
        self.name: str = name
        self.format: str = format
        self.help: str = help

class SecurityFormat(GObject.Object):
    __gtype_name__ = "SecurityFormat"

    id = GObject.Property(type=int)
    name = GObject.Property(type=str)

    def __init__(self, id, name, **kwargs):
        super().__init__(**kwargs)
        self.id: int = id
        self.name: str = name

@Gtk.Template(resource_path='/org/gnome/gitlab/somas/Apostrophe/ui/Preferences.ui')
class ApostrophePreferencesDialog(Adw.PreferencesDialog):

    __gtype_name__ = "ApostrophePreferencesDialog"

    formats = [
        {
            "name": "Pandoc's Markdown",
            "format": "markdown",
            "help": "https://pandoc.org/MANUAL.html#pandocs-markdown"
        },
        {
            "name": "CommonMark",
            "format": "commonmark",
            "help": "https://commonmark.org"
        },
        {
            "name": "GitHub Flavored Markdown",
            "format": "gfm",
            "help": "https://help.github.com/en/categories/writing-on-github"
        },
        {
            "name": "MultiMarkdown",
            "format": "markdown_mmd",
            "help": "https://fletcherpenney.net/multimarkdown"
        },
        {
            "name": "Plain Markdown",
            "format": "markdown_strict",
            "help": "https://daringfireball.net/projects/markdown"
        }
    ]

    security_levels = [
        {
            "id": PreviewSecurity.ASK,
            "name": _("Always Ask")
        },
        {
            "id": PreviewSecurity.RESTRICTED,
            "name": _("Always Use Restricted Preview")
        },
        {
            "id": PreviewSecurity.UNRESTRICTED,
            "name": _("Always Use Unrestricted Preview")
        },
    ]

    autohide_headerbar_row = Gtk.Template.Child()
    spellcheck_row = Gtk.Template.Child()
    input_format_comborow = Gtk.Template.Child()
    preview_security_comborow = Gtk.Template.Child()
    bigger_text_row = Gtk.Template.Child()
    characters_per_line_row = Gtk.Template.Child()  # fork change
    latin_font_comborow = Gtk.Template.Child()  # fork change
    cjk_font_comborow = Gtk.Template.Child()  # fork change
    # fork change: Pomodoro
    pomodoro_enabled_row = Gtk.Template.Child()
    pomodoro_focus_row = Gtk.Template.Child()
    pomodoro_short_row = Gtk.Template.Child()
    pomodoro_long_row = Gtk.Template.Child()
    pomodoro_cycle_row = Gtk.Template.Child()
    pomodoro_auto_start_row = Gtk.Template.Child()
    pomodoro_notifications_row = Gtk.Template.Child()
    pomodoro_sound_row = Gtk.Template.Child()
    # fork change: background sounds
    bg_sounds_enabled_row = Gtk.Template.Child()
    bg_sounds_volume_row = Gtk.Template.Child()
    uploaded_sounds_row = Gtk.Template.Child()

    settings = Settings.new()

    def __init__(self):
        super().__init__()
        input_formats = Gio.ListStore.new(InputFormat)

        for i, format in enumerate(self.formats):
            input_formats.append(InputFormat(format["name"],
                                             format["format"],
                                             format["help"]))
            if (format["format"] == self.settings.get_string("input-format")):
                current_format = i

        self.input_format_comborow.set_model(input_formats)

        if current_format:
            self.input_format_comborow.set_selected(current_format)

        security_levels = Gio.ListStore.new(SecurityFormat)

        for i, level in enumerate(self.security_levels):
            security_levels.append(SecurityFormat(level["id"],
                                             level["name"]))
            if (level["id"] == self.settings.get_enum("preview-security")):
                current_security_level = i

        self.preview_security_comborow.set_model(security_levels)

        if current_security_level:
            self.preview_security_comborow.set_selected(current_security_level)

        self.settings.bind("autohide-headerbar",
                           self.autohide_headerbar_row,
                           "active",
                           Gio.SettingsBindFlags.DEFAULT)

        self.settings.bind("spellcheck",
                           self.spellcheck_row,
                           "active",
                           Gio.SettingsBindFlags.DEFAULT)

        self.settings.bind("bigger-text",
                           self.bigger_text_row,
                           "active",
                           Gio.SettingsBindFlags.DEFAULT)

        # fork change: the AdwSpinRow value is a double while the
        # "characters-per-line" key is an integer, so we sync it manually
        # instead of using Gio.Settings.bind (which requires matching types).
        self.characters_per_line_row.set_value(
            self.settings.get_int("characters-per-line"))
        self.characters_per_line_row.connect(
            "notify::value", self.on_characters_per_line)

        # fork change: per-script font dropdowns (Latin + CJK). Guard the initial
        # population so setting the model/selection doesn't write back to gsettings.
        self._loading_fonts = True
        self._latin_ids = [value for value, _label, _token in LATIN_FONTS]
        self.latin_font_comborow.set_model(
            Gtk.StringList.new([label for _v, label, _t in LATIN_FONTS]))
        self.latin_font_comborow.set_selected(
            self._font_index(self._latin_ids, self.settings.get_string("font-latin")))

        self._cjk_ids = [value for value, _label, _token in CJK_FONTS]
        self.cjk_font_comborow.set_model(
            Gtk.StringList.new([label for _v, label, _t in CJK_FONTS]))
        self.cjk_font_comborow.set_selected(
            self._font_index(self._cjk_ids, self.settings.get_string("font-cjk")))
        self._loading_fonts = False

        # fork change: Pomodoro settings
        for key, row in (
            ("pomodoro-enabled", self.pomodoro_enabled_row),
            ("pomodoro-auto-start-next", self.pomodoro_auto_start_row),
            ("pomodoro-notifications", self.pomodoro_notifications_row),
            ("pomodoro-sound", self.pomodoro_sound_row),
        ):
            self.settings.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)

        for key, row in (
            ("pomodoro-focus-minutes", self.pomodoro_focus_row),
            ("pomodoro-short-break-minutes", self.pomodoro_short_row),
            ("pomodoro-long-break-minutes", self.pomodoro_long_row),
            ("pomodoro-cycle-length", self.pomodoro_cycle_row),
        ):
            self._bind_int_spin(key, row)

        # fork change: background sounds
        self.settings.bind("background-sounds-enabled",
                           self.bg_sounds_enabled_row, "active",
                           Gio.SettingsBindFlags.DEFAULT)
        self._bind_int_spin("background-sounds-volume", self.bg_sounds_volume_row)
        self._uploaded_rows = []
        self._refresh_uploaded_sounds()

    def _refresh_uploaded_sounds(self):
        for row in self._uploaded_rows:
            self.uploaded_sounds_row.remove(row)
        self._uploaded_rows = []
        folder = uploads_dir()
        files = sorted(f for f in os.listdir(folder)
                       if f.lower().endswith(_AUDIO_EXTS))
        for name in files:
            row = Adw.ActionRow(title=name)
            button = Gtk.Button(icon_name="user-trash-symbolic",
                                valign=Gtk.Align.CENTER)
            button.add_css_class("flat")
            button.connect("clicked", self._on_remove_sound, name)
            row.add_suffix(button)
            self.uploaded_sounds_row.add_row(row)
            self._uploaded_rows.append(row)

    def _on_remove_sound(self, _button, name):
        try:
            os.remove(os.path.join(uploads_dir(), name))
        except OSError as exc:
            logger.warning("could not remove uploaded sound: %s", exc)
        self._refresh_uploaded_sounds()

    @Gtk.Template.Callback()
    def on_add_sound(self, _button):
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Add Audio File"))
        audio_filter = Gtk.FileFilter()
        audio_filter.set_name(_("Audio"))
        audio_filter.add_mime_type("audio/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(audio_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(audio_filter)
        window = Gio.Application.get_default().get_active_window()
        dialog.open(window, None, self._on_add_sound_done)

    def _on_add_sound_done(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelled or failed; nothing to do
        if file is None or not file.get_path():
            return
        src = file.get_path()
        dest = os.path.join(uploads_dir(), os.path.basename(src))
        try:
            shutil.copy(src, dest)  # copy so it persists in the data folder
        except OSError as exc:
            logger.warning("could not add uploaded sound: %s", exc)
            return
        self._refresh_uploaded_sounds()

    def _bind_int_spin(self, key, row):
        # fork change: AdwSpinRow value is a double; the keys are ints, sync manually
        row.set_value(self.settings.get_int(key))
        row.connect("notify::value",
                    lambda r, _p, k=key: self.settings.set_int(k, int(r.get_value())))

    @staticmethod
    def _font_index(ids, value):
        return ids.index(value) if value in ids else 0

    @Gtk.Template.Callback()
    def on_input_format(self, _widget, _index):
        fmt = self.input_format_comborow.get_selected_item()
        self.settings.set_string("input-format", fmt.format)

    @Gtk.Template.Callback()
    def on_input_format_help(self, _):
        fmt = self.input_format_comborow.get_selected_item()
        webbrowser.open(fmt.help)

    def on_characters_per_line(self, row, _pspec):
        # fork change: persist the editor column width chosen in preferences
        self.settings.set_int("characters-per-line", int(row.get_value()))

    @Gtk.Template.Callback()
    def on_latin_font(self, _widget, _param):
        if getattr(self, "_loading_fonts", False):
            return
        self.settings.set_string(
            "font-latin", self._latin_ids[self.latin_font_comborow.get_selected()])

    @Gtk.Template.Callback()
    def on_cjk_font(self, _widget, _param):
        if getattr(self, "_loading_fonts", False):
            return
        self.settings.set_string(
            "font-cjk", self._cjk_ids[self.cjk_font_comborow.get_selected()])

    @Gtk.Template.Callback()
    def on_security(self, _widget, _index):
        fmt = self.preview_security_comborow.get_selected_item()
        self.settings.set_enum("preview-security", fmt.id)