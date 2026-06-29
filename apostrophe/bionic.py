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

"""fork change: bionic-reading transform for the HTML preview.

Walks the text nodes of pandoc's generated HTML and wraps the leading fraction
of each word in ``<span class="bionic">…</span>`` to create fixation points
(the algorithm matches the MIT-licensed text-vide library). Tag names and
attribute values are never touched, and the contents of pre/code/kbd/script/
style and math (MathML or pandoc's ``class="math"`` spans) are left untouched so
code and formulas render identically.

This is a view-only transform applied to the rendered HTML; it never changes the
source markdown or the file on disk.
"""

import re
from html import escape
from html.parser import HTMLParser
from math import ceil

# A word is a run of (accented) Latin letters or digits, optionally joined by
# intra-word apostrophes or hyphens (e.g. "can't", "well-known", "café").
_WORD = re.compile(
    r"[0-9A-Za-zÀ-ɏ]+(?:['’\-][0-9A-Za-zÀ-ɏ]+)*")

# Elements whose textual content must be left untouched.
_SKIP_TAGS = {"pre", "code", "kbd", "script", "style", "math"}

# HTML void elements (no end tag, never opened on the stack).
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
         "link", "meta", "param", "source", "track", "wbr"}


def _has_math_class(attrs):
    for name, value in attrs:
        if name == "class" and value and "math" in value.split():
            return True
    return False


class _BionicParser(HTMLParser):
    def __init__(self, fixation):
        # keep entities as-is in attributes; convert in text (re-escaped on emit)
        super().__init__(convert_charrefs=True)
        self.fixation = fixation
        self.out = []
        # stack of (tag, is_skip_root); skip_count > 0 means "leave text alone"
        self.stack = []
        self.skip_count = 0

    # --- emitting helpers -------------------------------------------------
    def _emit_tag(self, tag, attrs, self_closing=False):
        parts = ["<", tag]
        for name, value in attrs:
            if value is None:
                parts.append(" " + name)
            else:
                parts.append(' %s="%s"' % (name, escape(value, quote=True)))
        parts.append(" />" if self_closing else ">")
        self.out.append("".join(parts))

    def _bionic_text(self, text):
        result = []
        last = 0
        for m in _WORD.finditer(text):
            result.append(escape(text[last:m.start()], quote=False))
            word = m.group()
            n = ceil(len(word) * self.fixation)
            result.append('<span class="bionic">')
            result.append(escape(word[:n], quote=False))
            result.append("</span>")
            result.append(escape(word[n:], quote=False))
            last = m.end()
        result.append(escape(text[last:], quote=False))
        return "".join(result)

    # --- parser events ----------------------------------------------------
    def handle_starttag(self, tag, attrs):
        self._emit_tag(tag, attrs)
        if tag in _VOID:
            return
        is_skip = tag in _SKIP_TAGS or _has_math_class(attrs)
        self.stack.append((tag, is_skip))
        if is_skip:
            self.skip_count += 1

    def handle_startendtag(self, tag, attrs):
        self._emit_tag(tag, attrs, self_closing=True)

    def handle_endtag(self, tag):
        self.out.append("</%s>" % tag)
        if tag in _VOID:
            return
        # pop down to the matching open tag (tolerates minor mis-nesting)
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for _ in range(len(self.stack) - i):
                    _t, is_skip = self.stack.pop()
                    if is_skip:
                        self.skip_count -= 1
                break

    def handle_data(self, data):
        if self.skip_count > 0:
            self.out.append(escape(data, quote=False))
        else:
            self.out.append(self._bionic_text(data))

    def handle_comment(self, data):
        self.out.append("<!--%s-->" % data)

    def handle_decl(self, decl):
        self.out.append("<!%s>" % decl)

    def handle_pi(self, data):
        self.out.append("<?%s>" % data)

    def unknown_decl(self, data):
        self.out.append("<![%s]>" % data)


def bionic(html, fixation=0.5):
    """Return ``html`` with each word's leading fraction wrapped for bionic
    reading. ``fixation`` is the fraction of each word to emphasize (0–1)."""
    parser = _BionicParser(fixation)
    parser.feed(html)
    parser.close()
    return "".join(parser.out)
