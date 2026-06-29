#!/usr/bin/env python3
# fork change: generate the GTK / GtkSourceView / web-preview assets for each
# custom palette defined in apostrophe/color_themes.py. Re-run after editing the
# palette colors. The generated files are committed as static assets (they mirror
# the existing sepia theme files).
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "apostrophe"))

from color_themes import PALETTES, shade  # noqa: E402

GTK_DIR = os.path.join(ROOT, "data", "media", "css", "gtk")
WEB_DIR = os.path.join(ROOT, "data", "media", "css", "web")
STYLES_DIR = os.path.join(ROOT, "data", "styles")

GTK_TEMPLATE = """\
/* fork change: generated from apostrophe/color_themes.py ({label}) */
:root {{
  --window-bg-color: {win_bg};
  --window-fg-color: {text};

  --view-bg-color: {bg};
  --view-fg-color: var(--window-fg-color);

  --preview-bg-color: {preview_bg};

  --card-bg-color: var(--view-bg-color);
  --card-fg-color: var(--view-fg-color);

  --popover-bg-color: var(--view-bg-color);
  --popover-fg-color: var(--view-fg-color);

  --headerbar-bg-color: var(--view-bg-color);
  --headerbar-fg-color: var(--view-fg-color);
  --headerbar-backdrop-color: var(--window-bg-color);

  --dialog-bg-color: var(--view-bg-color);
  --dialog-fg-color: var(--view-fg-color);

  --sidebar-bg-color: {sidebar_bg};
  --sidebar-backdrop-color: {sidebar_backdrop};
  --sidebar-fg-color: var(--window-fg-color);
}}

@define-color code_bg_color {code_bg};

@define-color link_fg_color {accent};
"""

STYLE_TEMPLATE = """\
<?xml version="1.0" encoding="UTF-8"?>
<!-- fork change: generated from apostrophe/color_themes.py ({label}). GPLv3. -->
<style-scheme id="{id}" name="Apostrophe {label}" parent-scheme="Adwaita" version="1.0">
  <author>Apostrophe personal fork</author>

  <color name="view_bg"        value="{bg}"/>
  <color name="view_fg"        value="{text}"/>

  <style name="bracket-match"  bold="true"/>
  <style name="text"           background="view_bg" foreground="view_fg"/>
</style-scheme>
"""

WEB_TEMPLATE = """\
/* fork change: generated from apostrophe/color_themes.py ({label}) */
@import url("base.css");

:root {{
  --text-color: {text};
  --background-color: {bg};
  --alt-background-color: {alt_bg};
  --link-color: {accent};
  --blockquote-text-color: {text};
  --blockquote-border-color: {border};
  --header-border-color: {accent};
  --hr-background-color: {accent};
  --table-tr-border-color: {border};
  --table-td-border-color: {border};
  --kbd-text-color: {text};
  --kbd-background-color: {border};
  --kbd-border-color: {alt_bg};
  --kbd-shadow-color: {shadow};
}}
"""


def write(path, content):
    with open(path, "w") as f:
        f.write(content)
    print("wrote", os.path.relpath(path, ROOT))


def main():
    for tid, p in PALETTES.items():
        bg, text, accent = p["bg"], p["text"], p["accent"]
        fmt = dict(
            id=tid, label=p["label"], bg=bg, text=text, accent=accent,
            win_bg=shade(bg, -0.04),
            preview_bg=shade(bg, -0.03),
            sidebar_bg=shade(bg, -0.08),
            sidebar_backdrop=shade(bg, -0.05),
            code_bg=shade(bg, -0.10),
            alt_bg=shade(bg, -0.05),
            border=shade(bg, -0.10),
            shadow=shade(bg, -0.15),
        )
        write(os.path.join(GTK_DIR, "style-%s.css" % tid), GTK_TEMPLATE.format(**fmt))
        write(os.path.join(STYLES_DIR, "%s.xml" % tid), STYLE_TEMPLATE.format(**fmt))
        write(os.path.join(WEB_DIR, "adwaita-%s.css" % tid), WEB_TEMPLATE.format(**fmt))


if __name__ == "__main__":
    main()
