# BEGIN LICENSE
# Copyright 2020, Manuel Genovés <manuel.genoves@gmail.com>
#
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

import gi

gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk

from apostrophe.helpers import get_media_path

from . import color_themes
from .settings import Settings


class Theme:
    '''Abstracts getters for the current theme related
    resources'''

    settings = Settings.new()
    style_manager = Adw.StyleManager.get_default()

    def __init__(self, name, web_css):
        self.name    = name
        self.web_css = web_css

    @classmethod
    def get_current(cls):
        current_theme = themesById["light"]
        color_scheme = cls.settings.get_string("color-scheme")
        if color_scheme == "system":
            color_scheme = "dark" if cls.style_manager.get_dark() else "light"
        return themesById.get(color_scheme, current_theme)


# fork change: themes with a web-preview stylesheet. Each custom palette
# (color_themes.PALETTES) maps to its generated adwaita-<id>.css.
defaultThemes = [
    Theme('light', get_media_path('/media/css/web/adwaita.css')),
    Theme('dark',  get_media_path('/media/css/web/adwaita.css')),
    Theme('sepia', get_media_path('/media/css/web/adwaita-sepia.css')),
]
for _tid in color_themes.PALETTES:
    defaultThemes.append(
        Theme(_tid, get_media_path('/media/css/web/adwaita-%s.css' % _tid)))

themesById = {theme.name: theme for theme in defaultThemes}


def apply_adw_color_scheme(theme_id):
    """fork change: map a theme id to a libadwaita color scheme."""
    style_manager = Adw.StyleManager.get_default()
    if theme_id == "dark":
        style_manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    elif theme_id == "system":
        style_manager.set_color_scheme(Adw.ColorScheme.PREFER_LIGHT)
    else:
        # light, sepia and all custom palettes are light
        style_manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)


def make_swatch(theme_id, on_clicked):
    """fork change: build a round color swatch button for a theme id.

    `on_clicked` is called with the theme id when activated. Returns the button.
    """
    meta = color_themes.meta(theme_id)
    button = Gtk.Button()
    button.add_css_class("color-swatch")
    button.set_tooltip_text(meta["label"])
    button.connect("clicked", lambda *_: on_clicked(theme_id))

    provider = Gtk.CssProvider()
    if theme_id == "system" or not meta["bg"]:
        css = (".color-swatch.t-%s { background: "
               "linear-gradient(-45deg, #2d2d2d 49.99%%, #ffffff 50.01%%); }" % theme_id)
    else:
        css = (".color-swatch.t-%s { background-color: %s; }"
               % (theme_id, meta["bg"]))
    provider.load_from_data(css, -1)
    button.add_css_class("t-%s" % theme_id)
    button.get_style_context().add_provider(
        provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return button


@Gtk.Template(resource_path='/org/gnome/gitlab/somas/Apostrophe/ui/ThemeSwitcher.ui')
class ThemeSwitcher(Gtk.Box):
    __gtype_name__ = "ThemeSwitcher"

    swatch_box = Gtk.Template.Child()

    settings = Settings.new()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        # fork change: the menu row now shows the sepia default plus up to two
        # pinned favourites and a "Pick your color…" button. Rebuild it whenever
        # the favourites or the active scheme change.
        self.settings.connect("changed::favourite-colors", self._rebuild)
        self.settings.connect("changed::color-scheme", self._rebuild)
        self._rebuild()

    def _rebuild(self, *args):
        child = self.swatch_box.get_first_child()
        while child:
            self.swatch_box.remove(child)
            child = self.swatch_box.get_first_child()

        active = self.settings.get_string("color-scheme")
        favourites = list(self.settings.get_strv("favourite-colors"))
        # sepia is always offered; favourites follow (deduped, capped)
        shown = [color_themes.DEFAULT_SCHEME]
        for fav in favourites[:color_themes.FAVOURITES_MAX]:
            if fav not in shown:
                shown.append(fav)

        for theme_id in shown:
            swatch = make_swatch(theme_id, self._on_swatch_clicked)
            if theme_id == active:
                swatch.add_css_class("selected")
            self.swatch_box.append(swatch)

    def _on_swatch_clicked(self, theme_id):
        self.settings.set_string("color-scheme", theme_id)

    @Gtk.Template.Callback()
    def _on_pick_clicked(self, _button):
        self.get_root().get_application().activate_action("pick_color", None)
