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

"""fork change: central registry of color themes.

Each custom palette is defined by three colors (background / text / accent).
From those, the GTK chrome+editor CSS, the GtkSourceView scheme and the
web-preview CSS are generated (see scripts/gen_palette_assets.py), and the
main-menu swatches and the color picker render their previews. This is the
single source of truth shared by all of the above.
"""

# Custom light palettes that get generated assets. Order is the picker order.
PALETTES = {
    "lavender-mist": {"label": "Lavender mist", "bg": "#E9E6F4", "text": "#514B70", "accent": "#7C6CA6"},
    "periwinkle":    {"label": "Periwinkle",    "bg": "#E4EAF6", "text": "#45506E", "accent": "#6477A8"},
    "soft-sky":      {"label": "Soft sky",      "bg": "#E3EDF6", "text": "#3C5267", "accent": "#5483A6"},
    "soft-apricot":  {"label": "Soft apricot",  "bg": "#F6E9DD", "text": "#6A4F44", "accent": "#BE8160"},
    "warm-sand":     {"label": "Warm sand",     "bg": "#F4ECDD", "text": "#5E5141", "accent": "#A37E50"},
    "sage":          {"label": "Sage",          "bg": "#E6EDE2", "text": "#4B5547", "accent": "#6F8A69"},
}

# Built-in schemes handled by libadwaita (no generated assets). "system" has no
# fixed colors; its swatch is drawn as a split light/dark circle.
BUILTINS = {
    "system": {"label": "System", "bg": None,      "text": None,      "accent": None},
    "light":  {"label": "White",  "bg": "#FFFFFF", "text": "#2D2D2D", "accent": "#3584E4"},
    "dark":   {"label": "Dark",   "bg": "#1E1E1E", "text": "#FFFFFF", "accent": "#3584E4"},
    "sepia":  {"label": "Sepia",  "bg": "#F0E8DD", "text": "#4F3915", "accent": "#A99C86"},
}

# Metadata for every selectable theme id.
ALL_META = {**BUILTINS, **PALETTES}

# The picker shows White, Dark, System and the six palettes (Sepia stays in the
# main menu as the default, so it is not repeated here).
PICKER_ORDER = ["system", "light", "dark", *PALETTES.keys()]

# Default theme and the one always pinned in the main menu.
DEFAULT_SCHEME = "sepia"

# At most this many favourites can be pinned to the main menu.
FAVOURITES_MAX = 2


def meta(theme_id):
    """Return the metadata dict for a theme id (falls back to sepia)."""
    return ALL_META.get(theme_id, ALL_META[DEFAULT_SCHEME])


def shade(hex_color, factor):
    """Lighten (factor > 0) or darken (factor < 0) a ``#rrggbb`` color.

    factor is a fraction in [-1, 1]; e.g. -0.10 darkens by 10%.
    """
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))

    def adj(c):
        if factor >= 0:
            return round(c + (255 - c) * factor)
        return round(c * (1 + factor))

    return "#{:02X}{:02X}{:02X}".format(adj(r), adj(g), adj(b))
