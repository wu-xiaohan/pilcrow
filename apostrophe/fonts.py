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

"""fork change: per-script font registry shared by the editor and the preview.

One pair of settings (``font-latin`` / ``font-cjk``) drives both surfaces. The
bundled fonts (data/fonts, installed to <datadir>/fonts) are resolved by
fontconfig family name, so the same CSS/Pango font-family string works for both
Pango (editor) and WebKitGTK (preview).
"""

# (setting value, menu label, CSS/Pango family token). token=None means "Default"
# (use the theme's own family). "Source Han Sans" lists both the Adobe name and
# the Google name of the same typeface; we bundle the latter (Noto Sans SC).
LATIN_FONTS = [
    ("default", "Default", None),
    ("lora", "Lora", "'Lora'"),
    ("shantell-sans", "Shantell Sans", "'Shantell Sans'"),
]

CJK_FONTS = [
    ("default", "Default", None),
    ("source-han-sans", "Source Han Sans", "'Source Han Sans', 'Noto Sans SC'"),
    ("ma-shan-zheng", "Ma Shan Zheng", "'Ma Shan Zheng'"),
]


def _family(options, key):
    for value, _label, token in options:
        if value == key:
            return token
    return None


def font_stack(latin_key, cjk_key, primary, fallback):
    """Build a font-family value: Latin font first, then CJK, then the theme's
    own family and fallback.

    The Latin-first ordering is critical: CJK fonts ship their own Latin glyphs,
    so a CJK-first stack would steal all Latin text. ``primary`` is the theme's
    own first family (already quoted, e.g. ``"'Fira Mono'"``) and ``fallback`` is
    the generic family (e.g. ``"monospace"``).

    Returns None when both selections are Default, so callers can leave the
    surface exactly as it is today.
    """
    if latin_key == "default" and cjk_key == "default":
        return None

    latin = _family(LATIN_FONTS, latin_key)
    cjk = _family(CJK_FONTS, cjk_key)

    parts = [latin if latin else primary]
    if cjk:
        parts.append(cjk)
    if latin:
        # keep the theme's own Latin family as a secondary fallback
        parts.append(primary)
    return ", ".join(parts) + ", " + fallback
