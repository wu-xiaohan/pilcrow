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

"""fork change: "Pick your color" dialog.

Presents the nine selectable color schemes (System, White, Dark and the six
custom palettes). Clicking a swatch applies it; the star toggle pins it to the
main menu as a favourite (at most two; pinning a third replaces the oldest).
"""

from gettext import gettext as _

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk

from . import color_themes
from .settings import Settings
from .theme_switcher import make_swatch


@Gtk.Template(resource_path='/org/gnome/gitlab/somas/Apostrophe/ui/ColorPicker.ui')
class ColorPicker(Adw.PreferencesDialog):

    __gtype_name__ = "ApostropheColorPicker"

    card_flow = Gtk.Template.Child()

    settings = Settings.new()

    def __init__(self):
        super().__init__()

        self._cards = {}
        self._updating = False

        for theme_id in color_themes.PICKER_ORDER:
            self.card_flow.append(self._make_card(theme_id))

        self.settings.connect("changed::color-scheme", lambda *_: self._refresh())
        self.settings.connect("changed::favourite-colors", lambda *_: self._refresh())
        self._refresh()

    def _make_card(self, theme_id):
        meta = color_themes.meta(theme_id)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("color-card")

        swatch = make_swatch(theme_id, self._on_apply)
        swatch.add_css_class("large")
        swatch.set_halign(Gtk.Align.CENTER)
        card.append(swatch)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        label = Gtk.Label(label=meta["label"], xalign=0)
        label.set_hexpand(True)
        row.append(label)

        star = Gtk.ToggleButton()
        star.add_css_class("flat")
        star.set_valign(Gtk.Align.CENTER)
        star.set_tooltip_text(_("Pin to menu"))
        star.connect("toggled", self._on_star_toggled, theme_id)
        row.append(star)
        card.append(row)

        self._cards[theme_id] = (swatch, star)
        return card

    def _refresh(self):
        self._updating = True
        active = self.settings.get_string("color-scheme")
        favourites = self.settings.get_strv("favourite-colors")
        for theme_id, (swatch, star) in self._cards.items():
            if theme_id == active:
                swatch.add_css_class("selected")
            else:
                swatch.remove_css_class("selected")
            favourite = theme_id in favourites
            star.set_active(favourite)
            star.set_icon_name(
                "starred-symbolic" if favourite else "non-starred-symbolic")
        self._updating = False

    def _on_apply(self, theme_id):
        self.settings.set_string("color-scheme", theme_id)

    def _on_star_toggled(self, button, theme_id):
        if self._updating:
            return
        favourites = list(self.settings.get_strv("favourite-colors"))
        if button.get_active():
            if theme_id not in favourites:
                favourites.append(theme_id)
                # replace the oldest favourite once over the limit
                while len(favourites) > color_themes.FAVOURITES_MAX:
                    favourites.pop(0)
        elif theme_id in favourites:
            favourites.remove(theme_id)
        self.settings.set_strv("favourite-colors", favourites)
