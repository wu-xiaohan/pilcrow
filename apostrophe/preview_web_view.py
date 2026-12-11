# Copyright (C) 2022, Manuel Genovés <manuel.genoves@gmail.com>
#               2019, Gonçalo Silva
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

import json
import math
import webbrowser
from pathlib import Path

import gi

from .fonts import font_stack
from .helpers import get_media_path
from .settings import Settings

gi.require_version('WebKit', '6.0')
from gi.repository import GObject, WebKit


class PreviewWebView(WebKit.WebView):
    """A WebView that provides read/write access to scroll.

    It does so using JavaScript, by continuously monitoring it while loaded.
    The alternative is using a WebExtension and C-bindings (see reference),
    but that is more complicated implementation-wise,
    as well as build-wise until we start building with Meson.

    Reference: https://github.com/aperezdc/webkit2gtk-python-webextension-example
    """

    __gsignals__ = {
        "rendered": (GObject.SIGNAL_RUN_LAST, None, ()),
    }

    scroll_scale_ = 0

    top_margin_ = 0

    @GObject.Property(type=float)
    def scroll_scale(self):
        return self.scroll_scale_

    @scroll_scale.setter
    def scroll_scale(self, value):
        if not math.isclose(value, self.scroll_scale_, rel_tol=1e-5):
            self.scroll_scale_ = value
            self.evaluate_javascript(f"observer.setScrollScale({value})", -1, None, None, None, None)
            self.notify("scroll_scale")

    @GObject.Property(type=float)
    def top_margin(self):
        return self.top_margin_

    @top_margin.setter
    def top_margin(self, value):
        if value != self.top_margin_:
            self.top_margin_ = value
        # sync the default 34px height with textview's
        self.evaluate_javascript(
            """
            (function() {
                let scale = observer.getScroll;
                document.documentElement.style.setProperty("--topbars-height", "%spx");
                observer.setScrollScale(scale);
            })();
            """ % (34 + value),
        -1, None, None, None, None
        )
        # fork change: re-apply the preview width and font after each (re)load,
        # since the document's inline styles are reset when new HTML is loaded.
        self._apply_preview_width()
        self._apply_preview_font()
        self.notify("top_margin")

    # fork change: per-script font stack on the preview body, mirroring the
    # editor. The preview's theme font is Fira Sans / sans-serif; Default+Default
    # leaves the variable unset so base.css keeps the original font.
    def _apply_preview_font(self, *args, **kwargs):
        stack = font_stack(self.settings.get_string("font-latin"),
                           self.settings.get_string("font-cjk"),
                           "'Fira Sans'", "sans-serif")
        if stack is None:
            js = ('document.documentElement.style'
                  '.removeProperty("--app-font-family");')
        else:
            js = ('document.documentElement.style.setProperty('
                  '"--app-font-family", %s);' % json.dumps(stack))
        self.evaluate_javascript(js, -1, None, None, None, None)

    # fork change: scale the preview column with the editor's
    # "characters-per-line" setting. The original default of 66 maps to the
    # original 980px width, so behaviour is unchanged at the default.
    def _preview_max_width(self):
        cpl = self.settings.get_int("characters-per-line")
        return round(980 * cpl / 66)

    def _apply_preview_width(self, *args, **kwargs):
        self.evaluate_javascript(
            'document.documentElement.style'
            '.setProperty("--app-max-width", "%spx");' % self._preview_max_width(),
            -1, None, None, None, None
        )

    # fork change: review comments from the preview. Reads the selected text,
    # the rendered text just before it and how far into the document it
    # starts, so the passage can be found in the Markdown source.
    SELECTION_JS = """
    (function() {
        const sel = window.getSelection();
        if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return "";
        const range = sel.getRangeAt(0);
        const ahead = document.createRange();
        ahead.setStart(document.body, 0);
        ahead.setEnd(range.startContainer, range.startOffset);
        const before = ahead.toString();
        const total = (document.body.textContent || "").length || 1;
        return JSON.stringify({text: sel.toString(),
                               before: before.slice(-400),
                               fraction: before.length / total});
    })();
    """

    def get_selection(self, callback):
        """Calls `callback(dict)` with the selection, or `callback(None)`."""
        def done(web_view, result):
            try:
                value = web_view.evaluate_javascript_finish(result)
                data = json.loads(value.to_string()) if value.is_string() and value.to_string() else None
            except Exception:
                data = None
            callback(data if data and data.get("text", "").strip() else None)
        self.evaluate_javascript(self.SELECTION_JS, -1, None, None, None, done)

    def __init__(self):
        super().__init__()

        # fork change: track the editor column-width setting so the preview
        # column can be widened to match, and update it live when it changes.
        self.settings = Settings.new()
        self.settings.connect("changed::characters-per-line",
                              self._apply_preview_width)

        self.connect("decide-policy", self.on_decide_policy)

        self.scroll_scale = 0

        script = WebKit.UserScript.new(
            Path(get_media_path("/media/js/scroll.js")).read_text(),
            WebKit.UserContentInjectedFrames.TOP_FRAME,
            WebKit.UserScriptInjectionTime.START,
            None, None
        )
        self.content_manager = self.get_user_content_manager()
        self.content_manager.add_script(script)
        self.content_manager.connect("script-message-received::scrollChanged", self.on_webview_scroll)
        self.content_manager.connect("script-message-received::rendered", self.on_rendered)
        self.content_manager.register_script_message_handler("scrollChanged", None)
        self.content_manager.register_script_message_handler("rendered", None)

    def on_webview_scroll(self, content_manager, value):
        if value.is_number():
            if not math.isclose(value.to_double(), self.scroll_scale_, rel_tol=1e-4):
                self.scroll_scale_ = value.to_double()
                self.notify("scroll_scale")

    def on_decide_policy(self, _web_view, decision, decision_type):
        if decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION and \
                decision.get_navigation_action().is_user_gesture():
            webbrowser.open(decision.get_navigation_action().get_request().get_uri())
            decision.ignore()       # Do not follow the link in the WebView
            return True
        return False

    def on_rendered(self, *args, **kwargs):
        self.emit("rendered")
